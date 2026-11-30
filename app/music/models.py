"""Модель трека — то, что показывает вкладка «Музыка»."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Track:
    title: str
    artist: str = "AShamaluevMusic"
    slug: str = ""
    page_url: str = ""
    mp3_url: str = ""
    cover_url: str = ""
    duration_s: int = 0
    genre: str = ""
    bpm: int = 0
    source: str = "ashamaluev"
    #: false — ссылка на скачивание с сайта ведёт на другой трек
    link_ok: bool = True
    note: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def duration_text(self) -> str:
        total = max(0, int(self.duration_s))
        return f"{total // 60}:{total % 60:02d}"

    @property
    def filename(self) -> str:
        return f"{self.artist} — {self.title}.mp3"

    @property
    def search_text(self) -> str:
        return " ".join((self.title, self.artist, self.genre)).lower()

    def to_dict(self) -> dict:
        data = {
            "title": self.title, "artist": self.artist, "slug": self.slug,
            "page_url": self.page_url, "mp3_url": self.mp3_url,
            "cover_url": self.cover_url, "duration_s": self.duration_s,
            "genre": self.genre, "bpm": self.bpm, "source": self.source,
            "link_ok": self.link_ok, "note": self.note, "extra": self.extra,
        }
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Track":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})
