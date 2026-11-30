"""Источник AShamaluevMusic: списки треков и страница трека.

Страницы отдаются готовым HTML (Wix SSR), поэтому хватает обычного разбора
текста — без браузера. Разметка Wix меняется, поэтому парсер ищет не
«точные» классы, а устойчивые признаки: ссылки на трек, подписи кнопок,
JSON-LD. Тесты гоняются на сохранённых фрагментах страниц.
"""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import Track
from .net import MusicError, absolute, fetch_text, unescape

log = logging.getLogger(__name__)

NAME = "AShamaluevMusic"
BASE = "https://www.ashamaluevmusic.com"
ARTIST = "AShamaluevMusic"
LICENSE_URL = "https://shop.ashamaluevmusic.com/collections/music"

#: разделы каталога: ключ, подпись, адрес
SECTIONS = (
    ("popular", "Популярное", "/popular-music"),
    ("tracks", "Все треки", "/tracks"),
)

PAGE_PARAM = "comp-m3951dhd_page"
MAX_PAGES = 3          # 3 страницы «Все треки» ≈ 84 трека + 28 популярных

_TRACK_HREF = re.compile(r'href="' + re.escape(BASE) + r'/tracks/([a-z0-9\-]+)"')
_MP3 = re.compile(r'https://www\.dropbox\.com/[^"\\\s]+?\.mp3[^"\\\s]*')
_COVER = re.compile(r'https://static\.wixstatic\.com/media/[^"\\\s&]+?~mv2\.(?:jpg|jpeg|png|webp)')
_DURATION = re.compile(r'(\d{2}:\d{2})\s*/\s*(\d{2}:\d{2})')
_ARIA = re.compile(r'aria-label="([^"]{1,120})"')
_SKIP_LABELS = {"play", "pause", "download", "free download", "get license", "buy license",
                "prev", "next", "close", "menu", "search"}


def section_url(key: str, page: int = 1) -> str:
    path = dict((k, p) for k, _, p in SECTIONS).get(key, "/tracks")
    url = BASE + path
    if page > 1:
        url += "?" + urlencode({PAGE_PARAM: page})
    return url


def page_param(html: str) -> str:
    """Имя параметра постраничного перехода (у Wix у него свой номер)."""
    found = re.search(r'([a-z0-9\-]+_page)=2', html)
    return found.group(1) if found else PAGE_PARAM


def with_page(url: str, param: str, page: int) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != param]
    if page > 1:
        query.append((param, str(page)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def total_pages(html: str) -> int:
    values = [int(n) for n in re.findall(r'"totalPages"\s*:\s*(\d+)', html)]
    return max(values) if values else 1


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", text.lower()) if t]


def _norm(text: str) -> str:
    return "".join(_tokens(text))


def link_matches(slug: str, title: str, mp3_url: str) -> bool:
    """Совпадает ли имя файла со ссылкой на трек.

    На сайте бывает, что несколько карточек ведут на один и тот же файл
    (у пяти первых треков так и есть) — такой трек нельзя скачивать молча.
    """
    name = _norm(mp3_url.rsplit("/", 1)[-1].split("?")[0].removesuffix(".mp3"))
    tokens = [t for t in _tokens(slug) + _tokens(title) if len(t) >= 4]
    if not tokens:
        return True
    return any(t in name for t in tokens)


def _title(labels: list[str]) -> str:
    for text in labels:
        clean = unescape(text).strip()
        if clean and clean.lower() not in _SKIP_LABELS:
            return clean
    return ""


def _seconds(text: str) -> int:
    parts = text.split(":")
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except (IndexError, ValueError):
        return 0


def parse_cards(html: str, page_url: str = "") -> list[Track]:
    """Треки со страницы списка (популярное, все треки, альбом, подборка)."""
    hits = [(m.start(), m.group(1)) for m in _TRACK_HREF.finditer(html)]
    cards: list[tuple[int, str]] = []
    for pos, slug in hits:
        if not cards or cards[-1][1] != slug:
            cards.append((pos, slug))
    tracks: list[Track] = []
    for index, (pos, slug) in enumerate(cards):
        end = cards[index + 1][0] if index + 1 < len(cards) else len(html)
        segment = html[pos:end]
        labels = _ARIA.findall(segment)
        title = _title(labels) or slug.replace("-", " ").title()
        duration = 0
        found = _DURATION.search(segment)
        if found:
            duration = _seconds(found.group(2))
        cover = _COVER.search(segment)
        mp3 = _MP3.search(segment)
        mp3_url = unescape(mp3.group(0)) if mp3 else ""
        ok = bool(mp3_url) and link_matches(slug, title, mp3_url)
        tracks.append(Track(
            title=title, artist=ARTIST, slug=slug,
            page_url=f"{BASE}/tracks/{slug}",
            mp3_url=mp3_url, cover_url=cover.group(0) if cover else "",
            duration_s=duration, source="ashamaluev", link_ok=ok,
            note="" if ok or not mp3_url else "Сайт отдаёт для этого трека другой файл",
            extra={"listing": page_url} if page_url else {},
        ))
    return tracks


def _walk(node, kind: str):
    if isinstance(node, dict):
        if node.get("@type") == kind:
            yield node
        for value in node.values():
            yield from _walk(value, kind)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value, kind)


def _iso_seconds(text: str) -> int:
    found = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", text or "")
    if not found:
        return 0
    hours, minutes, seconds = (int(v or 0) for v in found.groups())
    return hours * 3600 + minutes * 60 + seconds


def parse_track_page(html: str, url: str) -> Track:
    """Полные сведения о треке со его страницы (JSON-LD + og:image)."""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    data: dict = {}
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            payload = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        for item in _walk(payload, "AudioObject"):
            data = item
            break
        if data:
            break
    name = str(data.get("name", ""))
    title = name.split("|")[0].strip() or slug.replace("-", " ").title()
    bpm = 0
    found = re.search(r"(\d{2,3})\s*BPM", name)
    if found:
        bpm = int(found.group(1))
    cover = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html)
    mp3 = _MP3.search(html)
    mp3_url = unescape(mp3.group(0)) if mp3 else ""
    ok = bool(mp3_url) and link_matches(slug, title, mp3_url)
    track = Track(
        title=title, artist=ARTIST, slug=slug, page_url=url,
        mp3_url=mp3_url,
        cover_url=unescape(cover.group(1)) if cover else "",
        duration_s=_iso_seconds(str(data.get("duration", ""))),
        genre=str(data.get("genre", "")), bpm=bpm, source="ashamaluev",
        link_ok=ok,
        note="" if ok or not mp3_url else "Сайт отдаёт для этого трека другой файл",
        extra={"released": str(data.get("datePublished", ""))},
    )
    return track


def track_from_file(url: str) -> Track:
    """Прямая ссылка на mp3: название берём из имени файла."""
    name = unescape(url).split("?")[0].rsplit("/", 1)[-1].removesuffix(".mp3")
    title = re.sub(r"^\d+[.\-_ ]*", "", name)
    title = re.sub(r"[-_ ]*AShamaluevMusic$", "", title, flags=re.I)
    title = title.replace("-", " ").replace("_", " ").strip() or "Трек"
    return Track(title=title, artist=ARTIST, mp3_url=url, source="ashamaluev",
                 note="Прямая ссылка на файл")


def is_ashamaluev(url: str) -> bool:
    host = urlsplit(url).netloc.lower()
    return host.endswith("ashamaluevmusic.com")


def is_mp3(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return path.endswith(".mp3") or "dropbox.com" in urlsplit(url).netloc.lower() and ".mp3" in url.lower()


def resolve(url: str) -> list[Track]:
    """Любая ссылка сайта -> треки: страница трека, альбом, подборка, mp3."""
    url = unescape(url)
    if not url.startswith("http"):
        raise MusicError("Нужна полная ссылка, например https://www.ashamaluevmusic.com/tracks/winner")
    if is_mp3(url):
        return [track_from_file(url)]
    parts = urlsplit(url)
    if "/tracks/" in parts.path and not parts.path.rstrip("/").endswith("/tracks"):
        return [parse_track_page(fetch_text(url), url)]
    html = fetch_text(url)
    tracks = parse_cards(html, url)
    if not tracks:
        raise MusicError("На этой странице не нашлось треков. Откройте её в браузере "
                         "и скопируйте ссылку на конкретный трек.")
    return tracks


def fetch_section(key: str, pages: int = 1) -> tuple[list[Track], int]:
    """Раздел каталога: треки и сколько всего страниц у сайта."""
    first = section_url(key, 1)
    html = fetch_text(first)
    param = page_param(html)
    total = total_pages(html)
    tracks = parse_cards(html, first)
    seen = {t.slug for t in tracks}
    for page in range(2, max(1, pages) + 1):
        try:
            more_html = fetch_text(with_page(first, param, page))
        except MusicError as exc:
            log.warning("Музыка: страница %d не открылась: %s", page, exc)
            break
        more = parse_cards(more_html, with_page(first, param, page))
        if not more:
            break
        fresh = [t for t in more if t.slug not in seen]
        if not fresh:
            break
        seen.update(t.slug for t in fresh)
        tracks.extend(fresh)
    return tracks, total


def absolute_url(url: str) -> str:
    return absolute(url, BASE)
