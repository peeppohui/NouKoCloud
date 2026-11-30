"""Вкладка «Музыка»: кэш, поиск, скачивание (без сети)."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from app.music import download as music_download  # noqa: E402
from app.music.cache import MusicCache  # noqa: E402
from app.music.models import Track  # noqa: E402
from app.ui import music_page as page_module  # noqa: E402
from app.ui.music_page import MusicPage, human_size  # noqa: E402

_app = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])


def track(title: str = "Winner", slug: str = "winner", ok: bool = True) -> Track:
    return Track(
        title=title, slug=slug, page_url=f"https://www.ashamaluevmusic.com/tracks/{slug}",
        mp3_url=f"https://www.dropbox.com/scl/fi/x/0570.-{title}-AShamaluevMusic.mp3?dl=1",
        duration_s=205, genre="Cinematic", bpm=134, link_ok=ok,
        note="" if ok else "Сайт отдаёт для этого трека другой файл",
    )


class PageCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.page = MusicPage(lambda: self.root / "Загрузки")
        self.addCleanup(self.page.deleteLater)
        self.page._cache = MusicCache(self.root / "music_cache.json")

    def load(self, *tracks: Track) -> None:
        self.page._cache.put("popular", list(tracks))
        self.page._ensure_loaded()


class TestCatalog(PageCase):
    def test_loads_from_cache(self) -> None:
        self.load(track(), track("Spring", "spring"))
        self.assertEqual(len(self.page._rows), 2)
        self.assertIn("Треков: 2", self.page.status.text())

    def test_empty_cache_shows_hint(self) -> None:
        self.page._tracks[self.page._key] = []
        self.page.rebuild()
        self.assertEqual(self.page.status.text(), "Каталог пуст")

    def test_search_filters_rows(self) -> None:
        self.load(track(), track("Spring", "spring"))
        self.page.search.setText("winn")
        self.page.rebuild()
        self.assertEqual([r.track.title for r in self.page._rows], ["Winner"])

    def test_search_without_results(self) -> None:
        self.load(track())
        self.page.search.setText("джаз")
        self.page.rebuild()
        self.assertEqual(self.page._rows, [])
        self.assertEqual(self.page.status.text(), "Ничего не нашлось")

    def test_untrusted_track_cannot_be_played_or_downloaded(self) -> None:
        self.load(track(ok=False))
        row = self.page._rows[0]
        self.assertFalse(row.btn_get.isEnabled())
        self.assertFalse(row.btn_play.isEnabled())

    def test_link_payload_opens_track(self) -> None:
        found = [track("Fate", "fate")]
        with mock.patch.object(self.page, "play_track") as play:
            self.page._on_loaded(self.page._gen, ("link", "link", found))
        play.assert_called_once_with(found[0])
        self.assertEqual(self.page._key, "link")
        self.assertEqual(len(self.page._rows), 1)
        self.assertIn("Треков по ссылке: 1", self.page.status.text())

    def test_stale_generation_ignored(self) -> None:
        self.page._gen = 5
        self.page._on_loaded(4, ("section", "popular", [track()]))
        self.assertEqual(self.page._rows, [])

    def test_playing_does_not_cancel_catalog_load(self) -> None:
        self.page._gen = 3
        self.page._preview_gen += 1          # выбор трека не должен сбивать загрузку
        self.page._on_loaded(3, ("section", "popular", [track()]))
        self.assertEqual(len(self.page._rows), 1)

    def test_load_failure_shows_message(self) -> None:
        with mock.patch.object(self.page, "_gen", 1):
            self.page._on_load_failed(1, "Сайт недоступен")
        self.assertIn("Сайт недоступен", self.page.status.text())
        self.assertTrue(self.page.btn_refresh.isEnabled())


class TestDownload(PageCase):
    def test_asks_folder_every_time(self) -> None:
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value="") as ask:
            self.page.download_track(track())
            self.page.download_track(track())
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(self.page._jobs, {})

    def test_untrusted_track_is_refused(self) -> None:
        notices = []
        self.page.notice.connect(lambda level, text: notices.append((level, text)))
        with mock.patch.object(QFileDialog, "getExistingDirectory") as ask:
            self.page.download_track(track(ok=False))
        ask.assert_not_called()
        self.assertEqual(notices[0][0], "error")
        self.assertIn("другой файл", notices[0][1])

    def test_download_creates_job_and_finishes(self) -> None:
        folder = self.root / "Музыка"
        folder.mkdir()
        saved = folder / "AShamaluevMusic — Winner.mp3"
        saved.write_bytes(b"ID3")
        reports = []

        def fake(track_, dest, progress=None, cancel=None):
            if progress:
                progress(music_download.Progress(done=3, total=3))
            return saved

        notices = []
        self.page.notice.connect(lambda level, text: notices.append((level, text)))
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)), \
                mock.patch.object(page_module.music_download, "download", side_effect=fake):
            self.page.download_track(track())
            deadline = time.time() + 5
            while not notices and time.time() < deadline:
                _app.processEvents()
                time.sleep(0.01)
        self.assertEqual(len(self.page._jobs), 1)
        self.assertEqual(notices[0][0], "ok")
        self.assertIn("Трек сохранён", notices[0][1])
        row = next(iter(self.page._jobs.values()))
        self.assertEqual(row.path, saved)
        self.assertEqual(row.bar.value(), 1000)
        self.assertTrue(row.btn_open.isVisible() or row.btn_open.isHidden() is False)
        self.assertIn("Готово", row.status.text())

    def test_cancel_all_marks_jobs(self) -> None:
        self.page.download_track  # noqa: B018 - метод существует
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.root)):
            with mock.patch.object(page_module.music_download, "download",
                                   side_effect=lambda *a, **k: time.sleep(0.2)):
                self.page.download_track(track())
        row = next(iter(self.page._jobs.values()))
        self.page.cancel_all()
        self.assertTrue(row.cancel.is_set())


class TestHelpers(unittest.TestCase):
    def test_human_size(self) -> None:
        self.assertEqual(human_size(0), "0 Б")
        self.assertEqual(human_size(1024), "1.0 КБ")
        self.assertEqual(human_size(5 * 1024 * 1024), "5.0 МБ")


if __name__ == "__main__":
    unittest.main()
