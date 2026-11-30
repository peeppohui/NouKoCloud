"""Сетевой слой музыки: куски файла, ответы без Range, заглушка Cloudflare."""

from __future__ import annotations

import unittest
from unittest import mock

from app.music import net


class _Response:
    def __init__(self, status_code: int, content: bytes = b"", headers: dict | None = None) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self.text = content.decode("utf-8", errors="replace")


class _Client:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.requests: list[dict] = []

    def get(self, url: str, headers: dict | None = None, timeout=None):
        self.requests.append({"url": url, "headers": headers, "timeout": timeout})
        return self.response


class TestFetchRange(unittest.TestCase):
    def test_partial_content_is_returned_as_is(self) -> None:
        client = _Client(_Response(206, b"cdef"))
        with mock.patch.object(net, "client", return_value=client):
            self.assertEqual(net.fetch_range("https://x/y.mp3", None, 2, 5), b"cdef")
        self.assertEqual(client.requests[0]["headers"]["Range"], "bytes=2-5")

    def test_full_response_is_cut_to_requested_piece(self) -> None:
        client = _Client(_Response(200, b"0123456789"))
        with mock.patch.object(net, "client", return_value=client):
            self.assertEqual(net.fetch_range("https://x/y.mp3", None, 3, 5), b"345")

    def test_error_status_is_reported(self) -> None:
        with mock.patch.object(net, "client", return_value=_Client(_Response(403, b""))):
            with self.assertRaises(net.MusicError):
                net.fetch_range("https://x/y.mp3", None, 0, 10)


class TestChallenge(unittest.TestCase):
    def test_cloudflare_page_is_recognised(self) -> None:
        self.assertTrue(net.is_challenge("<html>_cf_chl_opt = {}; Checking Your Request</html>"))
        self.assertFalse(net.is_challenge("<html>AShamaluevMusic</html>"))


if __name__ == "__main__":
    unittest.main()
