"""Прослушивание трека: локальный посредник + размер файла.

Плеер ждёт обычный адрес с поддержкой Range, а Dropbox отдаёт файл одним
потоком и с редиректами. Поэтому трек отдаётся через тот же локальный
посредник, что и видео из соцсетей (app.social.range_proxy).
"""

from __future__ import annotations

import logging

from ..social.range_proxy import RangeProxy
from . import net
from .models import Track

log = logging.getLogger(__name__)


class MusicSession:
    """Подготовленный к прослушиванию трек: локальный адрес и размер."""

    def __init__(self, track: Track) -> None:
        if not track.mp3_url:
            raise net.MusicError("У этого трека нет ссылки на файл.")
        self.track = track
        self.size = net.probe_size(track.mp3_url)
        self._proxy = RangeProxy(net.fetch_range)
        self.url = self._proxy.add(track.mp3_url, {}, self.size)

    def close(self) -> None:
        self._proxy.close()
