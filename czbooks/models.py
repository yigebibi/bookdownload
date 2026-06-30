from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SearchResult:
    book_id: str
    title: str
    author: str
    cover_url: str
    latest_chapter: str
    book_url: str


@dataclass
class Chapter:
    chapter_id: str
    chapter_number: int
    title: str
    url: str
    content: str | None = None


@dataclass
class BookInfo:
    book_id: str
    title: str
    author: str
    status: str
    description: str
    chapters: list[Chapter] = field(default_factory=list)


@dataclass
class DownloadResult:
    output_path: Path
    total: int
    succeeded: int
    failed_chapters: list[str] = field(default_factory=list)
    cancelled: bool = False


@dataclass
class DownloadFileAnalysis:
    output_path: Path
    total_chapters: int
    present_ok: int
    missing: int
    failed: int
    chapters_to_fill: list[Chapter] = field(default_factory=list)
