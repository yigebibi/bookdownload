from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from curl_cffi import requests

from czbooks.models import BookInfo, Chapter, DownloadFileAnalysis, DownloadResult, SearchResult
from czbooks.parser import (
    BASE_URL,
    is_cloudflare_challenge,
    parse_book_info,
    parse_chapter_content,
    parse_search_results,
)


class CzbooksError(Exception):
    pass


class DownloadCancelledError(CzbooksError):
    pass


ProgressCallback = Callable[[int, int, int], None]

FAILED_CHAPTER_PREFIX = "[本章下载失败"
SECTION_HEADER_RE = re.compile(r"^=== (?:\[#(\d+)\] )?(.+?) ===\s*$", re.MULTILINE)

_REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}


class CzbooksClient:
    def __init__(
        self,
        request_delay: float = 0.6,
        max_workers: int = 5,
        download_delay: float = 0.2,
    ) -> None:
        self.request_delay = request_delay
        self.max_workers = max_workers
        self.download_delay = download_delay
        self._local = threading.local()
        self._browse_lock = threading.Lock()
        self._last_browse_request_at = 0.0

    def _get_session(self) -> requests.Session:
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session(impersonate="chrome")
        return self._local.session

    def _get_local_last_request_at(self) -> float:
        if not hasattr(self._local, "last_request_at"):
            self._local.last_request_at = 0.0
        return self._local.last_request_at

    def _set_local_last_request_at(self, value: float) -> None:
        self._local.last_request_at = value

    def _throttle_browse(self) -> None:
        with self._browse_lock:
            now = time.monotonic()
            wait = self.request_delay - (now - self._last_browse_request_at)
            if wait > 0:
                time.sleep(wait)
            self._last_browse_request_at = time.monotonic()

    def _throttle_download(self, delay: float) -> None:
        now = time.monotonic()
        last_request_at = self._get_local_last_request_at()
        wait = delay - (now - last_request_at)
        if wait > 0:
            time.sleep(wait)
        self._set_local_last_request_at(time.monotonic())

    def _fetch_html(
        self,
        url: str,
        *,
        for_download: bool = False,
        download_delay: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> str:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError()

        if for_download:
            self._throttle_download(
                self.download_delay if download_delay is None else download_delay
            )
        else:
            self._throttle_browse()

        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError()

        response = self._get_session().get(
            url,
            headers=_REQUEST_HEADERS,
            timeout=45,
        )
        response.raise_for_status()
        html = response.text
        if is_cloudflare_challenge(html):
            raise CzbooksError("请求被 Cloudflare 拦截，请稍后重试。")
        return html

    def _get(self, url: str, cancel_event: threading.Event | None = None) -> str:
        return self._fetch_html(url, for_download=False, cancel_event=cancel_event)

    def _get_for_download(
        self,
        url: str,
        cancel_event: threading.Event | None = None,
        download_delay: float | None = None,
    ) -> str:
        return self._fetch_html(
            url,
            for_download=True,
            download_delay=download_delay,
            cancel_event=cancel_event,
        )

    def search(self, keyword: str) -> list[SearchResult]:
        keyword = keyword.strip()
        if not keyword:
            return []

        encoded = quote(keyword, safe="")
        url = f"{BASE_URL}/s/{encoded}?q={encoded}"
        html = self._get(url)
        return parse_search_results(html)

    def get_book(self, book_id: str) -> BookInfo:
        url = f"{BASE_URL}/n/{book_id}"
        html = self._get(url)
        book = parse_book_info(html, book_id)
        if not book.title:
            raise CzbooksError("无法解析书籍信息，网站结构可能已变更。")
        return book

    def get_chapter(self, chapter: Chapter, cancel_event: threading.Event | None = None) -> Chapter:
        html = self._get(chapter.url, cancel_event=cancel_event)
        title, content = parse_chapter_content(html)
        chapter.title = title or chapter.title
        chapter.content = content
        if not content:
            raise CzbooksError(f"章节内容为空：{chapter.title}")
        return chapter

    def _get_chapter_for_download(
        self,
        chapter: Chapter,
        cancel_event: threading.Event | None = None,
        download_delay: float | None = None,
    ) -> Chapter:
        html = self._get_for_download(
            chapter.url,
            cancel_event=cancel_event,
            download_delay=download_delay,
        )
        title, content = parse_chapter_content(html)
        chapter.title = title or chapter.title
        chapter.content = content
        if not content:
            raise CzbooksError(f"章节内容为空：{chapter.title}")
        return chapter

    def _fetch_chapter_for_download(
        self,
        chapter: Chapter,
        cancel_event: threading.Event | None = None,
        download_delay: float | None = None,
        max_retries: int = 3,
    ) -> tuple[int, str, str, bool]:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError()

        last_error = "未知错误"
        for attempt in range(max_retries):
            if cancel_event and cancel_event.is_set():
                raise DownloadCancelledError()
            try:
                loaded = self._get_chapter_for_download(
                    Chapter(
                        chapter_id=chapter.chapter_id,
                        chapter_number=chapter.chapter_number,
                        title=chapter.title,
                        url=chapter.url,
                    ),
                    cancel_event=cancel_event,
                    download_delay=download_delay,
                )
                return loaded.chapter_number, loaded.title, loaded.content or "", True
            except DownloadCancelledError:
                raise
            except Exception as error:  # noqa: BLE001
                last_error = str(error)
                if attempt < max_retries - 1:
                    time.sleep(1.5 * (attempt + 1))

        placeholder = f"[本章下载失败，已跳过：{chapter.title}]\n原因：{last_error}"
        return chapter.chapter_number, chapter.title, placeholder, False

    def _chapter_header(self, chapter_number: int, title: str) -> str:
        return f"=== [#{chapter_number}] {title} ==="

    def _is_failed_content(self, content: str) -> bool:
        return content.strip().startswith(FAILED_CHAPTER_PREFIX)

    def _parse_raw_sections(self, text: str) -> list[tuple[int | None, str, str]]:
        sections: list[tuple[int | None, str, str]] = []
        matches = list(SECTION_HEADER_RE.finditer(text))
        for index, match in enumerate(matches):
            number = int(match.group(1)) if match.group(1) is not None else None
            title = match.group(2).strip()
            start = match.end()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            sections.append((number, title, text[start:end].strip()))
        return sections

    def _map_file_chapters(
        self,
        book: BookInfo,
        output_file: Path,
    ) -> dict[int, tuple[str, str, bool]]:
        if not output_file.exists():
            raise CzbooksError(f"文件不存在：{output_file}")

        raw_sections = self._parse_raw_sections(output_file.read_text(encoding="utf-8"))
        by_number: dict[int, tuple[str, str]] = {}
        by_title: dict[str, tuple[str, str]] = {}
        ordered_unnumbered: list[tuple[str, str]] = []

        for number, title, content in raw_sections:
            if number is not None:
                by_number[number] = (title, content)
            else:
                ordered_unnumbered.append((title, content))
            by_title[title] = (title, content)

        sorted_chapters = sorted(book.chapters, key=lambda item: item.chapter_number)
        mapped: dict[int, tuple[str, str, bool]] = {}
        used_unnumbered: set[int] = set()

        for chapter in sorted_chapters:
            title = chapter.title
            content = ""
            found = False

            if chapter.chapter_number in by_number:
                title, content = by_number[chapter.chapter_number]
                found = True
            elif chapter.title in by_title:
                title, content = by_title[chapter.title]
                found = True
            else:
                for index, (section_title, section_content) in enumerate(ordered_unnumbered):
                    if index in used_unnumbered:
                        continue
                    if (
                        section_title == chapter.title
                        or chapter.title in section_title
                        or section_title in chapter.title
                    ):
                        title, content = section_title, section_content
                        used_unnumbered.add(index)
                        found = True
                        break

            if not found:
                mapped[chapter.chapter_number] = (chapter.title, "", False)
                continue

            mapped[chapter.chapter_number] = (
                title,
                content,
                bool(content) and not self._is_failed_content(content),
            )

        for index, (section_title, section_content) in enumerate(ordered_unnumbered):
            if index in used_unnumbered or index >= len(sorted_chapters):
                continue
            chapter = sorted_chapters[index]
            if chapter.chapter_number in mapped and mapped[chapter.chapter_number][2]:
                continue
            mapped[chapter.chapter_number] = (
                section_title,
                section_content,
                bool(section_content) and not self._is_failed_content(section_content),
            )

        return mapped

    def analyze_download_file(self, book: BookInfo, output_file: Path) -> DownloadFileAnalysis:
        mapped = self._map_file_chapters(book, output_file)
        chapters_to_fill: list[Chapter] = []
        present_ok = 0
        missing = 0
        failed = 0

        for chapter in book.chapters:
            info = mapped.get(chapter.chapter_number)
            if info is None or not info[1]:
                missing += 1
                chapters_to_fill.append(chapter)
            elif not info[2]:
                failed += 1
                chapters_to_fill.append(chapter)
            else:
                present_ok += 1

        return DownloadFileAnalysis(
            output_path=output_file,
            total_chapters=len(book.chapters),
            present_ok=present_ok,
            missing=missing,
            failed=failed,
            chapters_to_fill=chapters_to_fill,
        )

    def find_chapters_to_retry(self, book: BookInfo, output_file: Path) -> list[Chapter]:
        return self.analyze_download_file(book, output_file).chapters_to_fill

    def retry_failed_chapters(
        self,
        book: BookInfo,
        output_path: Path,
        progress_callback: ProgressCallback | None = None,
        max_workers: int | None = None,
        download_delay: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> DownloadResult:
        output_file = output_path
        analysis = self.analyze_download_file(book, output_file)
        chapters_to_retry = analysis.chapters_to_fill
        if not chapters_to_retry:
            raise CzbooksError("没有发现失败或缺失的章节，无需补缺。")

        existing = self._map_file_chapters(book, output_file)
        chapter_contents: dict[int, tuple[str, str]] = {
            chapter_number: (title, content)
            for chapter_number, (title, content, ok) in existing.items()
            if ok
        }

        workers = max_workers if max_workers is not None else self.max_workers
        delay = self.download_delay if download_delay is None else download_delay
        retries = 2 if workers >= 5 else 3
        total = len(chapters_to_retry)
        completed = 0
        failed = 0
        failed_chapters: list[str] = []
        cancelled = False

        def fetch(chapter: Chapter) -> tuple[int, str, str, bool]:
            return self._fetch_chapter_for_download(
                chapter,
                cancel_event=cancel_event,
                download_delay=delay,
                max_retries=retries,
            )

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(fetch, chapter): chapter for chapter in chapters_to_retry}
            try:
                for future in as_completed(futures):
                    if cancel_event and cancel_event.is_set():
                        cancelled = True
                        break
                    try:
                        chapter_number, title, content, ok = future.result(timeout=90)
                    except DownloadCancelledError:
                        cancelled = True
                        break

                    chapter_contents[chapter_number] = (title, content)
                    completed += 1
                    if not ok:
                        failed += 1
                        failed_chapters.append(title)
                    if progress_callback is not None:
                        progress_callback(completed, total, failed)
            finally:
                if cancelled:
                    for future in futures:
                        future.cancel()

        if not chapter_contents:
            raise DownloadCancelledError("补缺已取消，没有可保存的章节。")

        self._write_download_file(book, output_file, chapter_contents, failed_chapters, cancelled)

        return DownloadResult(
            output_path=output_file,
            total=total,
            succeeded=completed - failed,
            failed_chapters=failed_chapters,
            cancelled=cancelled,
        )

    def _write_download_file(
        self,
        book: BookInfo,
        output_file: Path,
        chapter_contents: dict[int, tuple[str, str]],
        failed_chapters: list[str],
        cancelled: bool,
    ) -> None:
        output_file.parent.mkdir(parents=True, exist_ok=True)

        with output_file.open("w", encoding="utf-8") as file:
            file.write(f"{book.title}\n")
            if book.author:
                file.write(f"作者：{book.author}\n")
            if cancelled:
                file.write(
                    f"下载已手动停止，已保存 {len(chapter_contents)}/{len(book.chapters)} 章。\n"
                )
            if failed_chapters:
                file.write(f"另有 {len(failed_chapters)} 章下载失败，请稍后重新下载补缺。\n")
            file.write("\n")

            for chapter in sorted(book.chapters, key=lambda item: item.chapter_number):
                if chapter.chapter_number not in chapter_contents:
                    continue
                title, content = chapter_contents[chapter.chapter_number]
                file.write(f"{self._chapter_header(chapter.chapter_number, title)}\n\n")
                file.write(content)
                file.write("\n\n")

    def download_book(
        self,
        book: BookInfo,
        output_path: Path,
        progress_callback: ProgressCallback | None = None,
        max_workers: int | None = None,
        download_delay: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> DownloadResult:
        if not book.chapters:
            raise CzbooksError("该书没有可下载的章节。")

        workers = max_workers if max_workers is not None else self.max_workers
        delay = self.download_delay if download_delay is None else download_delay
        retries = 2 if workers >= 5 else 3
        total = len(book.chapters)
        completed = 0
        failed = 0
        cancelled = False
        chapter_contents: dict[int, tuple[str, str]] = {}
        failed_chapters: list[str] = []

        safe_title = re.sub(r'[<>:"/\\|?*]', "_", book.title).strip() or book.book_id
        output_file = output_path / f"{safe_title}.txt" if output_path.is_dir() else output_path

        def fetch(chapter: Chapter) -> tuple[int, str, str, bool]:
            return self._fetch_chapter_for_download(
                chapter,
                cancel_event=cancel_event,
                download_delay=delay,
                max_retries=retries,
            )

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(fetch, chapter): chapter for chapter in book.chapters}
            try:
                for future in as_completed(futures):
                    if cancel_event and cancel_event.is_set():
                        cancelled = True
                        break

                    try:
                        chapter_number, title, content, ok = future.result(timeout=90)
                    except DownloadCancelledError:
                        cancelled = True
                        break

                    chapter_contents[chapter_number] = (title, content)
                    completed += 1
                    if not ok:
                        failed += 1
                        failed_chapters.append(title)
                    if progress_callback is not None:
                        progress_callback(completed, total, failed)
            finally:
                if cancelled:
                    for future in futures:
                        future.cancel()

        if not chapter_contents:
            raise DownloadCancelledError("下载已取消，没有可保存的章节。")

        self._write_download_file(book, output_file, chapter_contents, failed_chapters, cancelled)

        return DownloadResult(
            output_path=output_file,
            total=total,
            succeeded=len(chapter_contents) - failed,
            failed_chapters=failed_chapters,
            cancelled=cancelled,
        )
