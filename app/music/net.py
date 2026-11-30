"""Сеть для вкладки «Музыка»: страницы каталога, размер файла, куски файла.

Сайты на Wix (и подобные) стоят за защитой Cloudflare: без «браузерных»
заголовков вместо страницы приходит проверка «Checking Your Request».
Поэтому заголовки здесь всегда браузерные, а проверку мы распознаём и
показываем понятным текстом, а не пытаемся обойти.
"""

from __future__ import annotations

import html as htmllib
import logging
import threading

import httpx

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(25.0, connect=10.0)
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

#: Заголовки обычного браузера: без них Cloudflare отдаёт проверку.
BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

_media_headers = {
    "User-Agent": USER_AGENT,
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

_lock = threading.Lock()
_client: httpx.Client | None = None


class MusicError(RuntimeError):
    """Понятная пользователю ошибка музыки."""


class BlockedError(MusicError):
    """Сайт показал проверку браузера вместо страницы."""


def client() -> httpx.Client:
    global _client
    with _lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(follow_redirects=True, timeout=TIMEOUT,
                                   headers=BROWSER_HEADERS)
        return _client


def close() -> None:
    global _client
    with _lock:
        if _client is not None and not _client.is_closed:
            _client.close()
        _client = None


def is_challenge(text: str) -> bool:
    sample = (text or "")[:4000]
    return "_cf_chl_opt" in sample or "Checking Your Request" in sample or "cf_chl_" in sample


def fetch_text(url: str, timeout: float | None = None) -> str:
    try:
        response = client().get(url, timeout=timeout)
    except httpx.HTTPError as exc:
        raise MusicError("Не удалось открыть страницу — проверьте подключение к интернету.") from exc
    text = response.text
    if is_challenge(text):
        raise BlockedError("Сайт просит подтвердить, что запросы шлёт человек. "
                           "Откройте сайт в браузере и повторите попытку через минуту.")
    if response.status_code >= 400:
        raise MusicError(f"Сайт ответил ошибкой {response.status_code}.")
    return text


def fetch_range(url: str, headers: dict | None, start: int, end: int) -> bytes:
    """Кусок файла (end включительно) — для предпросмотра и докачки."""
    merged = dict(_media_headers)
    merged.update(headers or {})
    merged["Range"] = f"bytes={start}-{end}"
    try:
        response = client().get(url, headers=merged)
    except httpx.HTTPError as exc:
        raise MusicError("Не удалось прочитать файл трека.") from exc
    if response.status_code not in (200, 206):
        raise MusicError(f"Сервер отдал файл с ошибкой {response.status_code}.")
    data = response.content
    if response.status_code == 200:      # сервер проигнорировал Range и отдал весь файл
        data = data[start:end + 1]
    return data


def probe_size(url: str) -> int:
    """Размер файла в байтах (нужен локальному посреднику для прослушивания)."""
    try:
        response = client().get(url, headers=dict(_media_headers, Range="bytes=0-0"))
    except httpx.HTTPError as exc:
        raise MusicError("Не удалось получить трек — проверьте подключение.") from exc
    if response.status_code == 206:
        total = response.headers.get("Content-Range", "").rpartition("/")[2].strip()
        if total.isdigit():
            return int(total)
    length = response.headers.get("Content-Length", "")
    if length.isdigit() and int(length) > 1:
        return int(length)
    raise MusicError("Сервер не сообщил размер файла — прослушать его нельзя.")


def unescape(url: str) -> str:
    return htmllib.unescape(url or "").strip()


def absolute(url: str, base: str) -> str:
    url = unescape(url)
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if url.startswith("//"):
        return "https:" + url
    return base.rstrip("/") + "/" + url.lstrip("/")
