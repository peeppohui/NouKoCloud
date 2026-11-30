"""Скачивание трека на диск: поток, докачка, отмена, файл атрибуции.

Облачный движок (app.downloader.engine) заточен под провайдеров облаков и
сегментную докачку чанками, поэтому музыка качается отдельным простым
потоком: Dropbox отдаёт файл целиком, а нам нужны только прогресс, отмена и
возможность продолжить с места обрыва.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from . import net
from .models import Track

log = logging.getLogger(__name__)

CHUNK = 256 * 1024
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class Cancelled(Exception):
    """Скачивание отменил пользователь."""


@dataclass
class Progress:
    done: int = 0
    total: int = 0

    @property
    def percent(self) -> int:
        if self.total <= 0:
            return 0
        return min(100, int(self.done * 100 / self.total))


def safe_name(name: str) -> str:
    cleaned = _FORBIDDEN.sub("_", name or "").strip().rstrip(". ")
    return (cleaned or "track")[:180]


def attribution(track: Track) -> str:
    """Текст рядом с файлом: кто автор и на каких условиях можно использовать."""
    lines = [
        f"Трек: {track.title}",
        f"Автор: {track.artist}",
        "",
        "Источник: https://www.ashamaluevmusic.com",
    ]
    if track.page_url:
        lines.append(f"Страница трека: {track.page_url}")
    if track.duration_text:
        lines.append(f"Длительность: {track.duration_text}")
    lines += [
        "",
        "Условия использования (кратко):",
        "• В коротких видео (Shorts, Reels, TikTok, YouTube, Instagram, Facebook)",
        "  трек можно использовать бесплатно, если указать автора.",
        "• Для монетизации, рекламы и работы на клиента нужна платная лицензия:",
        "  https://shop.ashamaluevmusic.com/collections/music",
        "",
        "Пример подписи:",
        f'Музыка: {track.artist} — «{track.title}» (ashamaluevmusic.com)',
    ]
    return "\n".join(lines) + "\n"


def download(track: Track, folder: Path, progress=None, cancel: Event | None = None) -> Path:
    """Скачать трек в папку (с докачкой) и положить рядом файл атрибуции."""
    if not track.mp3_url:
        raise net.MusicError("У этого трека нет ссылки на файл.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / safe_name(track.filename)
    part = target.with_name(target.name + ".part")
    done = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": net.USER_AGENT, "Accept": "*/*"}
    if done:
        headers["Range"] = f"bytes={done}-"
    try:
        with net.client().stream("GET", track.mp3_url, headers=headers) as response:
            if response.status_code == 416:            # уже скачано целиком
                part.replace(target)
                _write_notes(target, track)
                return target
            if response.status_code >= 400:
                raise net.MusicError(f"Сервер отдал файл с ошибкой {response.status_code}.")
            if done and response.status_code != 206:
                done = 0                               # сервер не умеет Range — заново
            length = response.headers.get("Content-Length", "")
            total = done + int(length) if length.isdigit() else 0
            report = Progress(done=done, total=total)
            if progress:
                progress(report)
            with part.open("ab" if done else "wb") as stream:
                for piece in response.iter_bytes(CHUNK):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    stream.write(piece)
                    report.done += len(piece)
                    if progress:
                        progress(report)
    except net.MusicError:
        raise
    except Cancelled:
        raise
    except Exception as exc:                           # сеть, диск
        raise net.MusicError(f"Скачивание прервалось: {exc}") from exc
    part.replace(target)
    _write_notes(target, track)
    return target


def _write_notes(target: Path, track: Track) -> None:
    """Файл атрибуции рядом с треком: автор и условия использования."""
    notes = target.with_suffix(".txt")
    try:
        notes.write_text(attribution(track), "utf-8")
    except OSError as exc:
        log.warning("Музыка: не удалось записать файл атрибуции: %s", exc)
