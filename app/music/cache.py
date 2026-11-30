"""Кэш каталога музыки: JSON рядом с настройками, живёт сутки.

Сайт отдаёт страницу списка весом ~2,4 МБ, поэтому каталог сохраняется на
диск: вкладка открывается мгновенно и не дёргает сайт без нужды. Кнопка
«Обновить» просто выбрасывает старый кэш.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from ..core.paths import app_data_dir
from .models import Track

log = logging.getLogger(__name__)

TTL = 24 * 3600
VERSION = 1


def default_path() -> Path:
    return app_data_dir() / "music_cache.json"


class MusicCache:
    def __init__(self, path: Path | None = None, ttl: int = TTL) -> None:
        self.path = Path(path) if path else default_path()
        self.ttl = ttl
        self._data: dict | None = None

    # --- чтение/запись файла -------------------------------------------
    def _load(self) -> dict:
        if self._data is None:
            try:
                raw = json.loads(self.path.read_text("utf-8"))
            except (OSError, ValueError):
                raw = {}
            if not isinstance(raw, dict) or raw.get("version") != VERSION:
                raw = {"version": VERSION, "sections": {}}
            raw.setdefault("sections", {})
            self._data = raw
        return self._data

    def _save(self) -> None:
        data = self._load()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            temp.replace(self.path)
        except OSError as exc:
            log.warning("Музыка: не удалось сохранить кэш: %s", exc)

    # --- каталог --------------------------------------------------------
    def get(self, key: str) -> list[Track] | None:
        """Треки раздела или None, если кэша нет либо он устарел."""
        entry = self._load()["sections"].get(key)
        if not isinstance(entry, dict):
            return None
        if time.time() - float(entry.get("saved", 0)) > self.ttl:
            return None
        items = entry.get("tracks") or []
        try:
            return [Track.from_dict(item) for item in items]
        except (TypeError, ValueError):
            return None

    def put(self, key: str, tracks: list[Track], total: int = 0) -> None:
        self._load()["sections"][key] = {
            "saved": time.time(),
            "total": total,
            "tracks": [t.to_dict() for t in tracks],
        }
        self._save()

    def age(self, key: str) -> float | None:
        entry = self._load()["sections"].get(key)
        if not isinstance(entry, dict):
            return None
        return max(0.0, time.time() - float(entry.get("saved", 0)))

    def total(self, key: str) -> int:
        entry = self._load()["sections"].get(key)
        return int(entry.get("total", 0)) if isinstance(entry, dict) else 0

    def clear(self) -> None:
        self._data = {"version": VERSION, "sections": {}}
        self._save()
