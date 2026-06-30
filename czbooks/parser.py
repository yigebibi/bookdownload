from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from czbooks.models import BookInfo, Chapter, SearchResult

BASE_URL = "https://czbooks.net"
CHAPTER_LINK_RE = re.compile(
    r"/n/(?P<book_id>[a-z0-9]+)/(?P<chapter_id>[a-z0-9]+)(?:\?chapterNumber=(?P<number>\d+))?",
    re.IGNORECASE,
)
BOOK_LINK_RE = re.compile(r"/n/(?P<book_id>[a-z0-9]+)", re.IGNORECASE)


def _normalize_url(url: str) -> str:
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return urljoin(BASE_URL, url)
    return url


def _extract_book_id(url: str) -> str | None:
    match = BOOK_LINK_RE.search(url)
    return match.group("book_id") if match else None


def _text(element) -> str:
    if element is None:
        return ""
    return element.get_text(strip=True)


def _table_value(soup: BeautifulSoup, label: str) -> str:
    for row in soup.select("div.state table tr"):
        cells = row.find_all("td")
        if len(cells) >= 2 and label in _text(cells[0]):
            return _text(cells[1])
    return ""


def parse_search_results(html: str) -> list[SearchResult]:
    soup = BeautifulSoup(html, "lxml")
    results: list[SearchResult] = []
    seen: set[str] = set()

    for item in soup.select("ul.novel-list li.novel-item-wrapper"):
        link = item.select_one("div.novel-item-cover-wrapper a, a[href*='/n/']")
        if link is None:
            continue

        href = link.get("href", "")
        book_id = _extract_book_id(href)
        if not book_id or book_id in seen:
            continue
        seen.add(book_id)

        title_el = item.select_one("div.novel-item-title")
        author_el = item.select_one("div.novel-item-author a, div.novel-item-author")
        latest_el = item.select_one("div.novel-item-newest-chapter a, div.novel-item-newest-chapter")
        cover_el = item.select_one("div.novel-item-thumbnail img, img")

        cover_url = ""
        if cover_el is not None:
            cover_url = _normalize_url(cover_el.get("src", ""))

        results.append(
            SearchResult(
                book_id=book_id,
                title=_text(title_el),
                author=_text(author_el),
                cover_url=cover_url,
                latest_chapter=_text(latest_el),
                book_url=_normalize_url(href),
            )
        )

    return results


def parse_book_info(html: str, book_id: str) -> BookInfo:
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one("div.info span.title, div.novel-detail span.title")
    author_el = soup.select_one("div.info span.author a, div.info span.author")
    description_el = soup.select_one("div.description")

    chapters: list[Chapter] = []
    for link in soup.select("ul#chapter-list a"):
        href = link.get("href", "")
        match = CHAPTER_LINK_RE.search(href)
        if match is None:
            continue

        chapter_id = match.group("chapter_id")
        chapter_number = int(match.group("number") or "0")
        chapter_url = _normalize_url(href)
        if "chapterNumber=" not in chapter_url:
            separator = "&" if "?" in chapter_url else "?"
            chapter_url = f"{chapter_url}{separator}chapterNumber={chapter_number}"

        chapters.append(
            Chapter(
                chapter_id=chapter_id,
                chapter_number=chapter_number,
                title=_text(link),
                url=chapter_url,
            )
        )

    chapters.sort(key=lambda chapter: chapter.chapter_number)

    return BookInfo(
        book_id=book_id,
        title=_text(title_el),
        author=_text(author_el),
        status=_table_value(soup, "連載狀態") or _table_value(soup, "连载状态"),
        description=_text(description_el),
        chapters=chapters,
    )


def parse_chapter_content(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    title_el = soup.select_one("div.name")
    content_el = soup.select_one("div.content")

    title = _text(title_el)
    if content_el is None:
        return title, ""

    paragraphs = [line.strip() for line in content_el.get_text("\n", strip=True).splitlines()]
    content = "\n".join(line for line in paragraphs if line)
    return title, content


def is_cloudflare_challenge(html: str) -> bool:
    lowered = html.lower()
    return (
        "just a moment" in lowered
        or "cf-browser-verification" in lowered
        or "challenge-platform" in lowered
    )
