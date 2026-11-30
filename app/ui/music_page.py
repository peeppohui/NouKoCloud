"""Вкладка «Музыка»: бесплатная музыка для роликов.

Каталог открытых источников (сейчас AShamaluevMusic), прослушивание во
встроенном плеере и скачивание с файлом атрибуции. Музыка в программу не
входит и в облака не пишется: файл сохраняется туда, куда укажет пользователь.
"""

from __future__ import annotations

import itertools
import logging
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..music import ashamaluev, net
from ..music import download as music_download
from ..music.cache import MusicCache
from ..music.models import Track
from ..music.session import MusicSession
from ..preview.player import PreviewPlayer
from .widgets import StarsBackground, button, glass, icon_button, label, responsive_box

log = logging.getLogger(__name__)

HINT = ("Бесплатно для коротких видео — с указанием автора. "
        "Для рекламы и монетизации нужна лицензия автора.")


def human_size(size: float) -> str:
    value = float(size or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            return f"{value:.0f} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ"


class _Bridge(QObject):
    """Сигналы из рабочих потоков в интерфейс."""

    loaded = Signal(int, object)          # номер запроса, ("section", ключ, [Track]) | ("link", [Track])
    load_failed = Signal(int, str)
    preview_ready = Signal(int, object)   # номер запроса, MusicSession
    preview_failed = Signal(int, str)
    cover = Signal(str, object)           # адрес обложки, байты
    progress = Signal(int, object)        # номер загрузки, download.Progress
    done = Signal(int, str)
    failed = Signal(int, str)


class _JobRow(QFrame):
    """Строка скачивания: название, прогресс, «показать в папке», отмена."""

    def __init__(self, page: "MusicPage", job_id: int, title: str) -> None:
        super().__init__()
        self.setProperty("job", True)
        self.job_id = job_id
        self.path: Path | None = None
        self.cancel = threading.Event()
        self._page = page
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)
        middle = QVBoxLayout()
        middle.setSpacing(5)
        self.title = label(title, "name", self)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        middle.addWidget(self.title)
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        middle.addWidget(self.bar)
        self.status = label("Готовим скачивание…", "hint", self)
        middle.addWidget(self.status)
        lay.addLayout(middle, 1)
        self.btn_open = icon_button("folder", "Показать файл в папке", self, size=30, icon_size=15)
        self.btn_open.clicked.connect(self._reveal)
        self.btn_open.setVisible(False)
        self.btn_cancel = icon_button("close", "Отменить", self, size=30, icon_size=14)
        self.btn_cancel.clicked.connect(self._cancel)
        lay.addWidget(self.btn_open)
        lay.addWidget(self.btn_cancel)

    def _cancel(self) -> None:
        if self.path is not None or self.status.property("finished"):
            self._page.remove_job(self)
            return
        self.cancel.set()
        self.finish(None, "Отменено")

    def _reveal(self) -> None:
        if self.path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path.parent)))

    def set_progress(self, p: music_download.Progress) -> None:
        self.bar.setValue(min(1000, p.percent * 10))
        parts = [f"{p.percent}%"]
        if p.total:
            parts.append(f"{human_size(p.done)} из {human_size(p.total)}")
        self.status.setText(" · ".join(parts))

    def finish(self, path: Path | None, error: str = "") -> None:
        self.status.setProperty("finished", True)
        self.btn_cancel.setToolTip("Убрать из списка")
        if path is not None:
            self.path = path
            self.bar.setValue(1000)
            self.status.setText(f"Готово · {path.name}")
            self.status.setToolTip(str(path))
            self.btn_open.setVisible(True)
        else:
            self.bar.setValue(0)
            self.status.setText(error)
            self.status.setToolTip(error)
            self.status.setProperty("error", True)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)


class _TrackRow(QFrame):
    """Плитка трека: обложка, название, длительность, «слушать» и «скачать»."""

    def __init__(self, page: "MusicPage", track: Track) -> None:
        super().__init__()
        self.setProperty("job", True)
        self.track = track
        self._page = page
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(12)
        self.cover = QLabel(self)
        self.cover.setProperty("jobIcon", True)
        self.cover.setFixedSize(48, 48)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setText("♪")
        lay.addWidget(self.cover)
        middle = QVBoxLayout()
        middle.setSpacing(3)
        self.title = label(track.title, "name", self)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        middle.addWidget(self.title)
        meta = [track.duration_text]
        if track.bpm:
            meta.append(f"{track.bpm} BPM")
        if track.genre:
            meta.append(track.genre)
        middle.addWidget(label(" · ".join(meta), "hint", self))
        if not track.link_ok:
            middle.addWidget(label(track.note or "Ссылка сайта ведёт на другой трек", "hint", self, wrap=True))
        lay.addLayout(middle, 1)
        self.btn_play = icon_button("play", "Слушать", self, size=34, icon_size=15)
        self.btn_play.clicked.connect(lambda: self._page.play_track(self.track))
        lay.addWidget(self.btn_play)
        self.btn_get = icon_button("download", "Скачать", self, size=34, icon_size=16)
        self.btn_get.clicked.connect(lambda: self._page.download_track(self.track))
        if not track.link_ok or not track.mp3_url:
            self.btn_get.setEnabled(False)
            self.btn_get.setToolTip("Сайт отдаёт для этого трека другой файл — откройте страницу трека")
            self.btn_play.setEnabled(False)
        lay.addWidget(self.btn_get)

    def set_cover(self, image: QPixmap) -> None:
        self.cover.setText("")
        self.cover.setPixmap(image.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                          Qt.TransformationMode.SmoothTransformation))

    def set_playing(self, active: bool) -> None:
        self.btn_play.setToolTip("Играет" if active else "Слушать")


class MusicPage(StarsBackground):
    """Каталог музыки: подборки, поиск, прослушивание, скачивание."""

    notice = Signal(str, str)        # уровень, текст — в строку состояния окна

    def __init__(self, dest_dir, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dest_dir = dest_dir              # функция -> Path (папка загрузок из настроек)
        self._cache = MusicCache()
        self._bridge = _Bridge(self)
        self._bridge.loaded.connect(self._on_loaded)
        self._bridge.load_failed.connect(self._on_load_failed)
        self._bridge.preview_ready.connect(self._on_preview_ready)
        self._bridge.preview_failed.connect(self._on_preview_failed)
        self._bridge.cover.connect(self._on_cover)
        self._bridge.progress.connect(self._on_progress)
        self._bridge.done.connect(self._on_done)
        self._bridge.failed.connect(self._on_failed)
        self._ids = itertools.count(1)
        self._gen = 0
        self._preview_gen = 0
        self._key = ashamaluev.SECTIONS[0][0]
        self._tracks: dict[str, list[Track]] = {}
        self._rows: list[_TrackRow] = []
        self._jobs: dict[int, _JobRow] = {}
        self._covers: dict[str, QPixmap] = {}
        self._cover_busy: set[str] = set()
        self._session: MusicSession | None = None
        self._track: Track | None = None
        self._last_dir = ""
        self._loading = False

        outer = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(16)

        # --- каталог ---------------------------------------------------
        left = glass(self)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(20, 18, 20, 18)
        left_lay.setSpacing(12)
        left_lay.addWidget(label("Музыка для роликов", "h2", left))
        left_lay.addWidget(label(HINT, "hint", left, wrap=True))
        top = QHBoxLayout()
        top.setSpacing(8)
        self._section_buttons: dict[str, object] = {}
        for key, title, _ in ashamaluev.SECTIONS:
            btn = button(title, "soft" if key != self._key else "primary", left, size="s")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, k=key: self.choose_section(k))
            self._section_buttons[key] = btn
            top.addWidget(btn)
        top.addStretch(1)
        self.btn_refresh = button("Обновить", "ghost", left, size="s")
        self.btn_refresh.clicked.connect(lambda: self.refresh(self._key, force=True))
        top.addWidget(self.btn_refresh)
        left_lay.addLayout(top)
        self.search = QLineEdit(left)
        self.search.setPlaceholderText("Поиск по названию и жанру")
        self.search.setClearButtonEnabled(True)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self.rebuild)
        self.search.textChanged.connect(lambda _=None: self._filter_timer.start())
        left_lay.addWidget(self.search)
        self.status = label("", "hint", left, wrap=True)
        left_lay.addWidget(self.status)
        scroll = QScrollArea(left)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        content = QWidget()
        self._list_lay = QVBoxLayout(content)
        self._list_lay.setContentsMargins(0, 0, 0, 0)
        self._list_lay.setSpacing(8)
        self._list_lay.addStretch(1)
        scroll.setWidget(content)
        left_lay.addWidget(scroll, 1)

        # --- проигрыватель и скачивание --------------------------------
        right = glass(self)
        right.setFixedWidth(360)
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(18, 18, 18, 18)
        right_lay.setSpacing(10)
        right_lay.addWidget(label("Сейчас играет", "h3", right))
        self.player = PreviewPlayer(right)
        right_lay.addWidget(self.player)
        self.now_title = label("Ничего не выбрано", "name", right, wrap=True)
        right_lay.addWidget(self.now_title)
        self.now_meta = label("Выберите трек в списке слева", "hint", right, wrap=True)
        right_lay.addWidget(self.now_meta)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_get = button("Скачать трек", "primary", right, icon_name="download", size="s")
        self.btn_get.clicked.connect(self._download_current)
        self.btn_get.setEnabled(False)
        actions.addWidget(self.btn_get)
        self.btn_page = button("Страница трека", "outline", right, icon_name="link", size="s")
        self.btn_page.clicked.connect(self._open_page)
        self.btn_page.setEnabled(False)
        actions.addWidget(self.btn_page)
        right_lay.addLayout(actions)
        right_lay.addWidget(label(HINT, "hint", right, wrap=True))

        link_row = QHBoxLayout()
        link_row.setSpacing(8)
        self.link_field = QLineEdit(right)
        self.link_field.setPlaceholderText("Ссылка на трек, альбом или mp3")
        self.link_field.returnPressed.connect(self.open_link)
        link_row.addWidget(self.link_field, 1)
        self.btn_link = button("Открыть", "soft", right, size="s")
        self.btn_link.clicked.connect(self.open_link)
        link_row.addWidget(self.btn_link)
        right_lay.addLayout(link_row)
        self.jobs_lay = QVBoxLayout()
        self.jobs_lay.setSpacing(8)
        right_lay.addLayout(self.jobs_lay)
        right_lay.addStretch(1)

        outer.addWidget(left, 1)
        outer.addWidget(right)
        self._outer = outer
        responsive_box(outer, self, 900)

    # --- каталог ------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._ensure_loaded()

    def _ensure_loaded(self) -> None:
        if self._tracks.get(self._key):
            return
        cached = self._cache.get(self._key)
        if cached:
            self._tracks[self._key] = cached
            self.rebuild()
            age = self._cache.age(self._key) or 0
            hours = int(age // 3600)
            self.status.setText(f"Треков: {len(cached)}" + (f" · обновлено {hours} ч назад" if hours else ""))
            return
        self.refresh(self._key)

    def choose_section(self, key: str) -> None:
        self._key = key
        for name, btn in self._section_buttons.items():
            btn.setProperty("kind", "primary" if name == key else "soft")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        cached = self._tracks.get(key) or self._cache.get(key)
        if cached:
            self._tracks[key] = cached
            self.rebuild()
        else:
            self.refresh(key)

    def refresh(self, key: str | None = None, force: bool = False) -> None:
        key = key or self._key
        if self._loading:
            return
        if force:
            self._cache = MusicCache()
        self._loading = True
        self.btn_refresh.setEnabled(False)
        self.status.setText("Загружаем каталог…")
        self._gen += 1
        gen = self._gen
        pages = ashamaluev.MAX_PAGES if key == "tracks" else 1

        def work() -> None:
            try:
                tracks, total = ashamaluev.fetch_section(key, pages)
                self._cache.put(key, tracks, total)
                self._bridge.loaded.emit(gen, ("section", key, tracks))
            except net.MusicError as exc:
                self._bridge.load_failed.emit(gen, str(exc))
            except Exception as exc:                      # разметка сайта изменилась
                log.exception("Музыка: разбор каталога не удался")
                self._bridge.load_failed.emit(gen, f"Не удалось разобрать каталог: {exc}")

        threading.Thread(target=work, name="music-catalog", daemon=True).start()

    def _on_load_failed(self, gen: int, message: str) -> None:
        if gen != self._gen:
            return
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.status.setText(message)
        self.notice.emit("error", f"Музыка: {message}")

    def _matches(self, track: Track) -> bool:
        query = self.search.text().strip().lower()
        return not query or all(word in track.search_text for word in query.split())

    def rebuild(self) -> None:
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        tracks = [t for t in self._tracks.get(self._key, []) if self._matches(t)]
        if not tracks and not self._loading:
            self.status.setText("Ничего не нашлось" if self.search.text().strip() else "Каталог пуст")
        for track in tracks:
            row = _TrackRow(self, track)
            self._rows.append(row)
            self._list_lay.insertWidget(self._list_lay.count() - 1, row)
            if track.cover_url:
                if track.cover_url in self._covers:
                    row.set_cover(self._covers[track.cover_url])
                else:
                    self._request_cover(track.cover_url)

    # --- обложки ------------------------------------------------------
    def _request_cover(self, url: str) -> None:
        if url in self._cover_busy:
            return
        self._cover_busy.add(url)

        def work() -> None:
            try:
                data = net.fetch_range(url, {"Accept": "image/*"}, 0, 200_000)
            except Exception:
                return
            self._bridge.cover.emit(url, data)

        threading.Thread(target=work, name="music-cover", daemon=True).start()

    def _on_cover(self, url: str, data) -> None:
        self._cover_busy.discard(url)
        image = QPixmap()
        if not image.loadFromData(data):
            return
        self._covers[url] = image
        for row in self._rows:
            if row.track.cover_url == url:
                row.set_cover(image)

    # --- прослушивание ------------------------------------------------
    def play_track(self, track: Track) -> None:
        if not track.mp3_url:
            self.notice.emit("error", "У трека нет ссылки на файл")
            return
        self._track = track
        self.now_title.setText(track.title)
        self.now_meta.setText("Готовим прослушивание…")
        self.btn_get.setEnabled(track.link_ok)
        self.btn_page.setEnabled(bool(track.page_url))
        self._preview_gen += 1
        gen = self._preview_gen
        self._close_preview()

        def work() -> None:
            try:
                session = MusicSession(track)
                self._bridge.preview_ready.emit(gen, session)
            except net.MusicError as exc:
                self._bridge.preview_failed.emit(gen, str(exc))
            except Exception as exc:
                log.exception("Музыка: предпросмотр не подготовился")
                self._bridge.preview_failed.emit(gen, f"Не удалось включить трек: {exc}")

        threading.Thread(target=work, name="music-preview", daemon=True).start()

    def _on_preview_ready(self, gen: int, session: MusicSession) -> None:
        if gen != self._preview_gen:
            threading.Thread(target=session.close, name="music-preview-close", daemon=True).start()
            return
        self._session = session
        track = self._track
        if track is None:
            return
        self.player.play(session.url, "audio", track.title, autoplay=True)
        meta = [track.duration_text]
        if track.bpm:
            meta.append(f"{track.bpm} BPM")
        if track.genre:
            meta.append(track.genre)
        self.now_meta.setText(" · ".join(meta))
        for row in self._rows:
            row.set_playing(row.track is track)

    def _on_preview_failed(self, gen: int, message: str) -> None:
        if gen != self._preview_gen:
            return
        self.now_meta.setText(message)
        self.notice.emit("error", f"Музыка: {message}")

    def _close_preview(self) -> None:
        self.player.stop()
        if self._session is not None:
            session, self._session = self._session, None
            threading.Thread(target=session.close, name="music-preview-close", daemon=True).start()

    def _open_page(self) -> None:
        if self._track is not None and self._track.page_url:
            QDesktopServices.openUrl(QUrl(self._track.page_url))

    # --- ссылка -------------------------------------------------------
    def open_link(self) -> None:
        url = self.link_field.text().strip()
        if not url:
            return
        self._gen += 1
        gen = self._gen
        self.btn_link.setEnabled(False)
        self.status.setText("Открываем ссылку…")

        def work() -> None:
            try:
                tracks = ashamaluev.resolve(url)
                self._bridge.loaded.emit(gen, ("link", "link", tracks))
            except net.MusicError as exc:
                self._bridge.load_failed.emit(gen, str(exc))
            except Exception as exc:
                log.exception("Музыка: ссылка не разобралась")
                self._bridge.load_failed.emit(gen, f"Не удалось разобрать ссылку: {exc}")

        threading.Thread(target=work, name="music-link", daemon=True).start()

    def _on_loaded(self, gen: int, payload) -> None:
        if gen != self._gen:
            return
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.btn_link.setEnabled(True)
        kind, key, tracks = payload
        self._tracks[key] = list(tracks)
        if kind == "link":
            if tracks:
                self.play_track(tracks[0])
                self.status.setText(f"Треков по ссылке: {len(tracks)}")
            self._show_link_tracks(tracks)
            return
        if key == self._key:
            self.rebuild()
        self.status.setText(f"Треков: {len(tracks)}")

    def _show_link_tracks(self, tracks: list[Track]) -> None:
        """Показать найденное по ссылке: один трек — в плеер, список — в каталог."""
        self._tracks["link"] = list(tracks)
        self._key = "link"
        for name, btn in self._section_buttons.items():
            btn.setProperty("kind", "soft")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.search.setText("")
        self.rebuild()

    # --- скачивание ---------------------------------------------------
    def _download_current(self) -> None:
        if self._track is not None:
            self.download_track(self._track)

    def download_track(self, track: Track) -> None:
        if not track.mp3_url or not track.link_ok:
            self.notice.emit("error", "Сайт отдаёт для этого трека другой файл — скачайте с его страницы")
            return
        start = self._last_dir or str(self._dest_dir() or Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Куда сохранить трек", start)
        if not folder:
            return
        self._last_dir = folder
        job_id = next(self._ids)
        row = _JobRow(self, job_id, track.filename)
        self._jobs[job_id] = row
        self.jobs_lay.addWidget(row)
        cancel = row.cancel

        def progress(p) -> None:
            self._bridge.progress.emit(job_id, p)

        def work() -> None:
            try:
                path = music_download.download(track, Path(folder), progress=progress, cancel=cancel)
                self._bridge.done.emit(job_id, str(path))
            except music_download.Cancelled:
                pass
            except net.MusicError as exc:
                self._bridge.failed.emit(job_id, str(exc))
            except Exception as exc:
                log.exception("Музыка: скачивание не удалось")
                self._bridge.failed.emit(job_id, f"Скачивание не удалось: {exc}")

        threading.Thread(target=work, name="music-download", daemon=True).start()

    def _on_progress(self, job_id: int, p) -> None:
        row = self._jobs.get(job_id)
        if row is not None:
            row.set_progress(p)

    def _on_done(self, job_id: int, path: str) -> None:
        row = self._jobs.get(job_id)
        if row is not None:
            row.finish(Path(path))
        self.notice.emit("ok", f"Трек сохранён: {Path(path).name}")

    def _on_failed(self, job_id: int, message: str) -> None:
        row = self._jobs.get(job_id)
        if row is not None:
            row.finish(None, message)
        self.notice.emit("error", f"Музыка: {message}")

    def remove_job(self, row: _JobRow) -> None:
        row.cancel.set()
        self._jobs.pop(row.job_id, None)
        row.setParent(None)
        row.deleteLater()

    # --- остановка ----------------------------------------------------
    def cancel_all(self) -> None:
        for row in list(self._jobs.values()):
            row.cancel.set()
        self._close_preview()
