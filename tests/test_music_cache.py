"""Кэш каталога музыки и скачивание трека (без сети)."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app.music import download as music_download
from app.music import net
from app.music.cache import MusicCache
from app.music.models import Track


def sample(title: str = "Winner", slug: str = "winner") -> Track:
    return Track(
        title=title, slug=slug, page_url=f"https://www.ashamaluevmusic.com/tracks/{slug}",
        mp3_url=f"https://www.dropbox.com/scl/fi/x/0570.-{title}-AShamaluevMusic.mp3?dl=1",
        cover_url="https://static.wixstatic.com/media/b29e13_x~mv2.jpg",
        duration_s=205, genre="Cinematic", bpm=134,
    )


class TestMusicCache(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "music_cache.json"

    def test_put_get_roundtrip(self) -> None:
        cache = MusicCache(self.path)
        cache.put("popular", [sample()], total=5)
        fresh = MusicCache(self.path)
        tracks = fresh.get("popular")
        self.assertIsNotNone(tracks)
        self.assertEqual(tracks[0].title, "Winner")
        self.assertEqual(tracks[0].bpm, 134)
        self.assertEqual(tracks[0].duration_text, "3:25")
        self.assertEqual(fresh.total("popular"), 5)

    def test_missing_key(self) -> None:
        self.assertIsNone(MusicCache(self.path).get("tracks"))
        self.assertIsNone(MusicCache(self.path).age("tracks"))

    def test_expired(self) -> None:
        cache = MusicCache(self.path, ttl=24 * 3600)
        cache.put("popular", [sample()])
        old = time.time() - 25 * 3600
        with mock.patch("app.music.cache.time.time", return_value=old):
            cache.put("popular", [sample()])
        self.assertIsNone(MusicCache(self.path).get("popular"))
        self.assertIsNotNone(MusicCache(self.path, ttl=10 * 24 * 3600).get("popular"))

    def test_broken_file(self) -> None:
        self.path.write_text("{не json", "utf-8")
        cache = MusicCache(self.path)
        self.assertIsNone(cache.get("popular"))
        cache.put("popular", [sample()])
        self.assertEqual(len(cache.get("popular") or []), 1)

    def test_other_version_dropped(self) -> None:
        self.path.write_text('{"version": 0, "sections": {"popular": {}}}', "utf-8")
        self.assertIsNone(MusicCache(self.path).get("popular"))

    def test_clear(self) -> None:
        cache = MusicCache(self.path)
        cache.put("popular", [sample()])
        cache.clear()
        self.assertIsNone(cache.get("popular"))


class TestNames(unittest.TestCase):
    def test_safe_name(self) -> None:
        self.assertEqual(music_download.safe_name('a/b:c*?"<>|'), "a_b_c______")
        self.assertEqual(music_download.safe_name("   "), "track")
        self.assertEqual(len(music_download.safe_name("я" * 400)), 180)

    def test_filename_and_attribution(self) -> None:
        track = sample()
        self.assertEqual(track.filename, "AShamaluevMusic — Winner.mp3")
        text = music_download.attribution(track)
        self.assertIn("AShamaluevMusic", text)
        self.assertIn("Winner", text)
        self.assertIn("https://shop.ashamaluevmusic.com/collections/music", text)
        self.assertIn(track.page_url, text)


class _Response:
    def __init__(self, data: bytes, status: int = 200, ranged: bool = False) -> None:
        self.status_code = status
        self.headers = {"Content-Length": str(len(data)),
                        "Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}" if ranged else ""}
        self._data = data

    def iter_bytes(self, size: int):
        for start in range(0, len(self._data), size):
            yield self._data[start:start + size]


class _Stream:
    def __init__(self, response: _Response) -> None:
        self.response = response

    def __enter__(self) -> _Response:
        return self.response

    def __exit__(self, *exc) -> None:
        return None


class _Client:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls: list[dict] = []

    def stream(self, method: str, url: str, headers=None) -> _Stream:
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {})})
        return _Stream(self.response)


class TestDownload(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "Музыка"

    def test_download_writes_file_and_attribution(self) -> None:
        data = b"ID3" + b"x" * 9000
        client = _Client(_Response(data))
        reports = []
        with mock.patch.object(music_download.net, "client", return_value=client):
            path = music_download.download(sample(), self.folder, progress=reports.append)
        self.assertEqual(path.read_bytes(), data)
        self.assertTrue(path.with_suffix(".txt").exists())
        self.assertFalse(path.with_name(path.name + ".part").exists())
        self.assertEqual(reports[-1].done, len(data))
        self.assertEqual(reports[-1].percent, 100)
        self.assertEqual(client.calls[0]["method"], "GET")

    def test_resume_from_part(self) -> None:
        part = self.folder / "AShamaluevMusic — Winner.mp3.part"
        self.folder.mkdir(parents=True)
        part.write_bytes(b"ID3")
        client = _Client(_Response(b"rest", status=206, ranged=True))
        with mock.patch.object(music_download.net, "client", return_value=client):
            path = music_download.download(sample(), self.folder)
        self.assertEqual(path.read_bytes(), b"ID3rest")
        self.assertEqual(client.calls[0]["headers"].get("Range"), "bytes=3-")

    def test_fully_downloaded_part(self) -> None:
        self.folder.mkdir(parents=True)
        part = self.folder / "AShamaluevMusic — Winner.mp3.part"
        part.write_bytes(b"done")
        client = _Client(_Response(b"", status=416))
        with mock.patch.object(music_download.net, "client", return_value=client):
            path = music_download.download(sample(), self.folder)
        self.assertEqual(path.read_bytes(), b"done")

    def test_server_error(self) -> None:
        client = _Client(_Response(b"", status=500))
        with mock.patch.object(music_download.net, "client", return_value=client):
            with self.assertRaises(net.MusicError):
                music_download.download(sample(), self.folder)

    def test_cancel(self) -> None:
        cancel = threading.Event()
        client = _Client(_Response(b"x" * 10))
        cancel.set()
        with mock.patch.object(music_download.net, "client", return_value=client):
            with self.assertRaises(music_download.Cancelled):
                music_download.download(sample(), self.folder, cancel=cancel)

    def test_track_without_file(self) -> None:
        with self.assertRaises(net.MusicError):
            music_download.download(Track(title="Без файла"), self.folder)


if __name__ == "__main__":
    unittest.main()
