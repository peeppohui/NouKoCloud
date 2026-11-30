"""Разбор каталога AShamaluevMusic: списки треков и страница трека (офлайн)."""

from __future__ import annotations

import unittest

from app.music import ashamaluev
from app.music.net import MusicError

BASE = ashamaluev.BASE
COVER = "https://static.wixstatic.com/media/b29e13_efe0c0d59a2f4bdcbdb729d273329163~mv2.jpg"
FOUNDATION = ("https://www.dropbox.com/scl/fi/aaa/13-Foundation-AShamaluevMusic.mp3"
              "?rlkey=key1&amp;st=abc&amp;dl=1")
WINNER = ("https://www.dropbox.com/scl/fi/bbb/0570.-Winner-AShamaluevMusic.mp3"
          "?rlkey=key2&amp;dl=1")


def card(slug: str, title: str, duration: str, mp3: str) -> str:
    return (
        f'<div class="card"><a href="{BASE}/tracks/{slug}">'
        f'<img src="{COVER}"/></a>'
        f'<span class="time">00:00 / {duration}</span>'
        f'<button aria-label="Play"></button>'
        f'<button aria-label="{title}"></button>'
        f'<button aria-label="Free Download"></button>'
        f'<a href="{mp3}" aria-label="Download">Download</a></div>'
    )


LISTING = (
    card("winner", "Winner", "03:25", FOUNDATION)
    + card("spring", "Spring", "02:10", FOUNDATION)
    + card("foundation", "Foundation", "04:01", FOUNDATION)
    + card("fate", "Fate", "02:58", WINNER)
    + '"totalPages":27'
)


class TestParseCards(unittest.TestCase):
    def setUp(self) -> None:
        self.tracks = ashamaluev.parse_cards(LISTING, f"{BASE}/tracks")

    def test_titles_and_slugs(self) -> None:
        self.assertEqual([t.slug for t in self.tracks], ["winner", "spring", "foundation", "fate"])
        self.assertEqual([t.title for t in self.tracks], ["Winner", "Spring", "Foundation", "Fate"])

    def test_durations(self) -> None:
        self.assertEqual([t.duration_s for t in self.tracks], [205, 130, 241, 178])
        self.assertEqual(self.tracks[0].duration_text, "3:25")

    def test_cover_and_page(self) -> None:
        self.assertEqual(self.tracks[3].cover_url, COVER)
        self.assertEqual(self.tracks[0].page_url, f"{BASE}/tracks/winner")

    def test_share_link_is_marked_untrusted(self) -> None:
        # Сайт отдаёт пять первых карточек с одним и тем же файлом Foundation.
        self.assertFalse(self.tracks[0].link_ok)
        self.assertFalse(self.tracks[1].link_ok)
        self.assertTrue(self.tracks[2].link_ok)
        self.assertEqual(self.tracks[0].note, "Сайт отдаёт для этого трека другой файл")

    def test_mp3_is_unescaped(self) -> None:
        self.assertIn("&dl=1", self.tracks[2].mp3_url)
        self.assertTrue(self.tracks[2].mp3_url.endswith(".mp3?rlkey=key1&st=abc&dl=1"))

    def test_listing_recorded(self) -> None:
        self.assertEqual(self.tracks[0].extra.get("listing"), f"{BASE}/tracks")

    def test_empty_html(self) -> None:
        self.assertEqual(ashamaluev.parse_cards("<html></html>"), [])


class TestLinkMatches(unittest.TestCase):
    def test_matching_slug(self) -> None:
        self.assertTrue(ashamaluev.link_matches("foundation", "Foundation", FOUNDATION))

    def test_other_file(self) -> None:
        self.assertFalse(ashamaluev.link_matches("winner", "Winner", FOUNDATION))

    def test_short_tokens_ignored(self) -> None:
        self.assertTrue(ashamaluev.link_matches("up", "Up", FOUNDATION))


class TestPagination(unittest.TestCase):
    def test_total_pages_takes_max(self) -> None:
        self.assertEqual(ashamaluev.total_pages('"totalPages":3 "totalPages":27'), 27)
        self.assertEqual(ashamaluev.total_pages("нет разметки"), 1)

    def test_page_param_from_html(self) -> None:
        html = '<a href="/tracks?comp-abc_page=2">2</a>'
        self.assertEqual(ashamaluev.page_param(html), "comp-abc_page")
        self.assertEqual(ashamaluev.page_param(""), ashamaluev.PAGE_PARAM)

    def test_with_page(self) -> None:
        url = ashamaluev.with_page(f"{BASE}/tracks", "p_page", 2)
        self.assertEqual(url, f"{BASE}/tracks?p_page=2")
        self.assertEqual(ashamaluev.with_page(url, "p_page", 1), f"{BASE}/tracks")

    def test_section_url(self) -> None:
        self.assertEqual(ashamaluev.section_url("popular"), f"{BASE}/popular-music")
        self.assertEqual(ashamaluev.section_url("tracks", 2), f"{BASE}/tracks?comp-m3951dhd_page=2")


TRACK_PAGE = """<html><head>
<meta property="og:image" content="https://static.wixstatic.com/media/b29e13_winner~mv2.jpg"/>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[
 {"@type":"AudioObject","@id":"https://www.ashamaluevmusic.com/tracks/winner",
  "url":"https://www.ashamaluevmusic.com/tracks/winner",
  "name":"Winner | Cinematic Soundtrack | 134 BPM | Free Download | AShamaluevMusic",
  "description":"Tempo: 134 BPM. Duration: 3:25.",
  "author":{"@type":"Person","name":"AShamaluevMusic"},
  "encodingFormat":"audio/mpeg","bitrate":"320kbps","genre":"Cinematic",
  "duration":"PT3M25S","datePublished":"Aug 04, 2024","isAccessibleForFree":"True"}]}
</script></head><body>
<a href="https://www.dropbox.com/scl/fi/bbb/0570.-Winner-AShamaluevMusic.mp3?rlkey=k&amp;dl=1">Free Download</a>
</body></html>"""


class TestTrackPage(unittest.TestCase):
    def setUp(self) -> None:
        self.track = ashamaluev.parse_track_page(TRACK_PAGE, f"{BASE}/tracks/winner")

    def test_main_fields(self) -> None:
        self.assertEqual(self.track.title, "Winner")
        self.assertEqual(self.track.slug, "winner")
        self.assertEqual(self.track.duration_s, 205)
        self.assertEqual(self.track.bpm, 134)
        self.assertEqual(self.track.genre, "Cinematic")
        self.assertTrue(self.track.link_ok)

    def test_cover_and_mp3(self) -> None:
        self.assertTrue(self.track.cover_url.endswith("b29e13_winner~mv2.jpg"))
        self.assertIn("0570.-Winner-AShamaluevMusic.mp3", self.track.mp3_url)
        self.assertEqual(self.track.extra.get("released"), "Aug 04, 2024")

    def test_page_without_json_ld(self) -> None:
        track = ashamaluev.parse_track_page("<html></html>", f"{BASE}/tracks/unknown-track")
        self.assertEqual(track.title, "Unknown Track")
        self.assertEqual(track.duration_s, 0)


class TestFileLinks(unittest.TestCase):
    def test_track_from_file(self) -> None:
        track = ashamaluev.track_from_file(WINNER)
        self.assertEqual(track.title, "Winner")
        self.assertEqual(track.artist, "AShamaluevMusic")
        self.assertEqual(track.filename, "AShamaluevMusic — Winner.mp3")

    def test_is_mp3(self) -> None:
        self.assertTrue(ashamaluev.is_mp3(WINNER))
        self.assertTrue(ashamaluev.is_mp3("https://example.com/song.mp3"))
        self.assertFalse(ashamaluev.is_mp3("https://example.com/video.mp4"))

    def test_is_ashamaluev(self) -> None:
        self.assertTrue(ashamaluev.is_ashamaluev(f"{BASE}/tracks/winner"))
        self.assertFalse(ashamaluev.is_ashamaluev("https://example.com"))


class TestResolve(unittest.TestCase):
    def test_mp3_without_network(self) -> None:
        tracks = ashamaluev.resolve(WINNER)
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0].title, "Winner")

    def test_requires_full_url(self) -> None:
        with self.assertRaises(MusicError):
            ashamaluev.resolve("ashamaluevmusic.com/tracks/winner")


if __name__ == "__main__":
    unittest.main()
