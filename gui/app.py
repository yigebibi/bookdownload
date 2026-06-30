from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from czbooks.client import CzbooksClient, DownloadCancelledError
from czbooks.models import BookInfo, Chapter, SearchResult


def _format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds == float("inf"):
        return "计算中"
    total_seconds = int(seconds)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}小时{minutes}分"
    if minutes > 0:
        return f"{minutes}分{secs}秒"
    return f"{secs}秒"

class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("czbooks 小说搜索阅读下载工具")
        self.geometry("1200x720")
        self.minsize(960, 600)

        self.client = CzbooksClient()
        self.search_results: list[SearchResult] = []
        self.current_book: BookInfo | None = None
        self._busy = False
        self._downloading = False
        self._download_cancel_event: threading.Event | None = None
        self._download_started_at: float | None = None
        self._last_download_path: Path | None = None

        self._build_layout()
        self._bind_events()

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        toolbar = ctk.CTkFrame(self)
        toolbar.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        toolbar.grid_columnconfigure(0, weight=1)

        self.search_entry = ctk.CTkEntry(toolbar, placeholder_text="输入书名搜索...")
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(10, 8), pady=10)

        self.search_button = ctk.CTkButton(toolbar, text="搜索", width=90, command=self._on_search)
        self.search_button.grid(row=0, column=1, padx=(0, 8), pady=10)

        self.download_button = ctk.CTkButton(
            toolbar,
            text="下载全书",
            width=100,
            command=self._on_download,
            state="disabled",
        )
        self.download_button.grid(row=0, column=2, padx=(0, 8), pady=10)

        self.cancel_download_button = ctk.CTkButton(
            toolbar,
            text="停止下载",
            width=100,
            command=self._on_cancel_download,
            state="disabled",
            fg_color="#8b1e1e",
            hover_color="#a82828",
        )
        self.cancel_download_button.grid(row=0, column=3, padx=(0, 8), pady=10)

        self.retry_download_button = ctk.CTkButton(
            toolbar,
            text="补缺下载",
            width=100,
            command=self._on_retry_download,
            state="disabled",
        )
        self.retry_download_button.grid(row=0, column=4, padx=(0, 10), pady=10)

        speed_bar = ctk.CTkFrame(self)
        speed_bar.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        speed_bar.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(speed_bar, text="并发", width=40).grid(row=0, column=0, padx=(12, 4), pady=8)
        self.workers_slider = ctk.CTkSlider(
            speed_bar,
            from_=1,
            to=10,
            number_of_steps=9,
            command=self._on_workers_slider,
            width=180,
        )
        self.workers_slider.set(5)
        self.workers_slider.grid(row=0, column=1, padx=(0, 8), pady=8)
        self.workers_label = ctk.CTkLabel(speed_bar, text="5", width=24)
        self.workers_label.grid(row=0, column=2, padx=(0, 16), pady=8)

        ctk.CTkLabel(speed_bar, text="间隔", width=40).grid(row=0, column=3, padx=(0, 4), pady=8, sticky="e")
        self.delay_slider = ctk.CTkSlider(
            speed_bar,
            from_=0,
            to=100,
            number_of_steps=20,
            command=self._on_delay_slider,
            width=180,
        )
        self.delay_slider.set(20)
        self.delay_slider.grid(row=0, column=4, padx=(0, 8), pady=8)
        self.delay_label = ctk.CTkLabel(speed_bar, text="0.2s", width=48)
        self.delay_label.grid(row=0, column=5, padx=(0, 12), pady=8)

        body = ctk.CTkFrame(self)
        body.grid(row=2, column=0, sticky="nsew", padx=12, pady=6)
        body.grid_columnconfigure(0, weight=2)
        body.grid_columnconfigure(1, weight=2)
        body.grid_columnconfigure(2, weight=5)
        body.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(body, text="搜索结果", anchor="w").grid(
            row=0, column=0, sticky="ew", padx=10, pady=(10, 4)
        )
        ctk.CTkLabel(body, text="章节列表", anchor="w").grid(
            row=0, column=1, sticky="ew", padx=10, pady=(10, 4)
        )
        ctk.CTkLabel(body, text="正文阅读", anchor="w").grid(
            row=0, column=2, sticky="ew", padx=10, pady=(10, 4)
        )

        self.results_listbox = tk.Listbox(
            body,
            activestyle="none",
            exportselection=False,
            bg="#2b2b2b",
            fg="#f0f0f0",
            selectbackground="#1f6aa5",
            selectforeground="#ffffff",
            highlightthickness=0,
            borderwidth=0,
        )
        self.results_listbox.grid(row=1, column=0, sticky="nsew", padx=(10, 5), pady=(0, 10))

        self.chapters_listbox = tk.Listbox(
            body,
            activestyle="none",
            exportselection=False,
            bg="#2b2b2b",
            fg="#f0f0f0",
            selectbackground="#1f6aa5",
            selectforeground="#ffffff",
            highlightthickness=0,
            borderwidth=0,
        )
        self.chapters_listbox.grid(row=1, column=1, sticky="nsew", padx=5, pady=(0, 10))

        self.reader_text = ctk.CTkTextbox(body, wrap="word", activate_scrollbars=True)
        self.reader_text.grid(row=1, column=2, sticky="nsew", padx=(5, 10), pady=(0, 10))
        self.reader_text.configure(state="disabled")

        self.status_label = ctk.CTkLabel(self, text="就绪", anchor="w")
        self.status_label.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 12))

    def _get_workers(self) -> int:
        return int(round(self.workers_slider.get()))

    def _get_download_delay(self) -> float:
        return round(self.delay_slider.get() / 100, 2)

    def _on_workers_slider(self, value: float) -> None:
        self.workers_label.configure(text=str(int(round(value))))

    def _on_delay_slider(self, value: float) -> None:
        self.delay_label.configure(text=f"{value / 100:.2f}s")

    def _set_speed_sliders_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.workers_slider.configure(state=state)
        self.delay_slider.configure(state=state)

    def _bind_events(self) -> None:
        self.search_entry.bind("<Return>", lambda _event: self._on_search())
        self.results_listbox.bind("<<ListboxSelect>>", self._on_book_selected)
        self.chapters_listbox.bind("<<ListboxSelect>>", self._on_chapter_selected)

    def _set_status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if not self._downloading:
            self.search_button.configure(state="disabled" if busy else "normal")
            self._update_download_buttons()

    def _set_downloading(self, downloading: bool) -> None:
        self._downloading = downloading
        self._busy = downloading
        self.search_button.configure(state="disabled" if downloading else "normal")
        self._set_speed_sliders_enabled(not downloading)
        self._update_download_buttons()
        if not downloading:
            self._download_started_at = None

    def _update_download_buttons(self) -> None:
        if self._downloading:
            self.download_button.configure(state="disabled")
            self.retry_download_button.configure(state="disabled")
            self.cancel_download_button.configure(state="normal")
            return

        self.cancel_download_button.configure(state="disabled")
        can_download = self.current_book is not None and not self._busy
        self.download_button.configure(state="normal" if can_download else "disabled")
        self.retry_download_button.configure(state="normal" if can_download else "disabled")

    def _on_cancel_download(self) -> None:
        if self._download_cancel_event is not None:
            self._download_cancel_event.set()
            self.cancel_download_button.configure(state="disabled")
            self._set_status("正在停止下载，请稍候...")

    def _run_in_background(self, task, on_success, on_error, *, manage_busy: bool = True) -> None:
        if manage_busy:
            if self._busy:
                return
            self._set_busy(True)

        def worker() -> None:
            try:
                result = task()
            except Exception as error:  # noqa: BLE001
                self.after(0, lambda: self._handle_error(error, on_error, manage_busy))
            else:
                self.after(0, lambda: on_success(result))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_error(self, error: Exception, on_error, manage_busy: bool = True) -> None:
        if manage_busy:
            self._set_busy(False)
        on_error(error)

    def _on_search(self) -> None:
        keyword = self.search_entry.get().strip()
        if not keyword:
            messagebox.showwarning("提示", "请输入书名后再搜索。")
            return

        self._set_status(f"正在搜索：{keyword}")

        def task():
            return self.client.search(keyword)

        def on_success(results: list[SearchResult]) -> None:
            self._set_busy(False)
            self.search_results = results
            self.current_book = None
            self._update_download_buttons()

            self.results_listbox.delete(0, tk.END)
            self.chapters_listbox.delete(0, tk.END)
            self._set_reader_text("")

            if not results:
                self._set_status("未找到相关小说。")
                return

            for item in results:
                display = f"{item.title} | {item.author}"
                if item.latest_chapter:
                    display += f" | {item.latest_chapter}"
                self.results_listbox.insert(tk.END, display)

            self._set_status(f"找到 {len(results)} 本相关小说。")

        def on_error(error: Exception) -> None:
            messagebox.showerror("搜索失败", str(error))
            self._set_status("搜索失败。")

        self._run_in_background(task, on_success, on_error)

    def _on_book_selected(self, _event=None) -> None:
        selection = self.results_listbox.curselection()
        if not selection:
            return

        index = selection[0]
        if index >= len(self.search_results):
            return

        selected = self.search_results[index]
        self._set_status(f"正在加载：{selected.title}")

        def task():
            return self.client.get_book(selected.book_id)

        def on_success(book: BookInfo) -> None:
            self._set_busy(False)
            self.current_book = book
            self._update_download_buttons()

            self.chapters_listbox.delete(0, tk.END)
            for chapter in book.chapters:
                self.chapters_listbox.insert(tk.END, chapter.title)

            header = f"{book.title}\n"
            if book.author:
                header += f"作者：{book.author}\n"
            if book.status:
                header += f"状态：{book.status}\n"
            if book.description:
                header += f"\n{book.description}\n"
            header += f"\n共 {len(book.chapters)} 章，请选择章节阅读。"
            self._set_reader_text(header)
            self._set_status(f"已加载《{book.title}》，共 {len(book.chapters)} 章。")

        def on_error(error: Exception) -> None:
            messagebox.showerror("加载失败", str(error))
            self._set_status("加载书籍失败。")

        self._run_in_background(task, on_success, on_error)

    def _on_chapter_selected(self, _event=None) -> None:
        if self.current_book is None:
            return

        selection = self.chapters_listbox.curselection()
        if not selection:
            return

        index = selection[0]
        if index >= len(self.current_book.chapters):
            return

        chapter = self.current_book.chapters[index]
        self._set_status(f"正在加载章节：{chapter.title}")

        def task():
            return self.client.get_chapter(chapter)

        def on_success(loaded: Chapter) -> None:
            self._set_busy(False)
            self.current_book.chapters[index] = loaded
            self._set_reader_text(f"{loaded.title}\n\n{loaded.content or ''}")
            self._set_status(f"已加载：{loaded.title}")

        def on_error(error: Exception) -> None:
            messagebox.showerror("加载章节失败", str(error))
            self._set_status("加载章节失败。")

        self._run_in_background(task, on_success, on_error)

    def _start_download_task(
        self,
        *,
        title: str,
        output_path: Path,
        download_callable,
        success_title: str,
        progress_label: str = "下载中",
    ) -> None:
        self._download_cancel_event = threading.Event()
        self._download_started_at = time.monotonic()
        self._set_downloading(True)
        self._set_status(title)

        def task():
            workers = self._get_workers()
            download_delay = self._get_download_delay()

            def progress(done: int, count: int, failed: int) -> None:
                started_at = self._download_started_at or time.monotonic()
                elapsed = max(time.monotonic() - started_at, 0.001)
                rate_per_min = done / elapsed * 60
                remaining = count - done
                eta = _format_eta(remaining / (done / elapsed)) if done > 0 else "计算中"

                status = f"{progress_label}：{done}/{count}（约 {rate_per_min:.0f} 章/分钟，剩余 {eta}）"
                if failed:
                    status += f"，失败 {failed} 章"
                self.after(0, lambda s=status: self._set_status(s))

            return download_callable(
                progress,
                workers,
                download_delay,
                self._download_cancel_event,
            )

        def on_success(result) -> None:
            self._download_cancel_event = None
            self._last_download_path = result.output_path
            self._set_downloading(False)
            if result.cancelled:
                self._set_status(f"下载已停止：{result.output_path}")
                messagebox.showinfo(
                    "下载已停止",
                    f"已保存已下载的 {result.succeeded} 章到：\n{result.output_path}",
                )
                return

            self._set_status(f"{success_title}：{result.output_path}")
            if result.failed_chapters:
                preview = "\n".join(result.failed_chapters[:5])
                if len(result.failed_chapters) > 5:
                    preview += f"\n... 等共 {len(result.failed_chapters)} 章"
                messagebox.showwarning(
                    f"{success_title}（部分失败）",
                    f"已保存到：\n{result.output_path}\n\n"
                    f"成功 {result.succeeded}/{result.total} 章，"
                    f"失败 {len(result.failed_chapters)} 章。\n\n"
                    f"失败章节：\n{preview}\n\n"
                    f"可点击「补缺下载」重试失败章节。",
                )
            else:
                messagebox.showinfo(success_title, f"已保存到：\n{result.output_path}")

        def on_error(error: Exception) -> None:
            self._download_cancel_event = None
            self._set_downloading(False)
            if isinstance(error, DownloadCancelledError):
                self._set_status("下载已取消。")
                messagebox.showinfo("下载已取消", str(error))
                return
            messagebox.showerror("下载失败", str(error))
            self._set_status("下载失败。")

        self._run_in_background(task, on_success, on_error, manage_busy=False)

    def _on_download(self) -> None:
        if self.current_book is None:
            messagebox.showwarning("提示", "请先选择一本小说。")
            return

        output_path = filedialog.asksaveasfilename(
            title="保存全书",
            defaultextension=".txt",
            initialfile=f"{self.current_book.title}.txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not output_path:
            return

        book = self.current_book
        total = len(book.chapters)
        workers = self._get_workers()
        download_delay = self._get_download_delay()

        def download_callable(progress, worker_count, delay, cancel_event):
            return self.client.download_book(
                book,
                Path(output_path),
                progress_callback=progress,
                max_workers=worker_count,
                download_delay=delay,
                cancel_event=cancel_event,
            )

        self._start_download_task(
            title=(
                f"开始下载《{book.title}》，共 {total} 章"
                f"（{workers} 并发，间隔 {download_delay}s）..."
            ),
            output_path=Path(output_path),
            download_callable=download_callable,
            success_title="下载完成",
        )

    def _on_retry_download(self) -> None:
        if self.current_book is None:
            messagebox.showwarning("提示", "请先选择一本小说。")
            return

        initial_dir = None
        initial_file = None
        if self._last_download_path is not None:
            initial_dir = str(self._last_download_path.parent)
            initial_file = self._last_download_path.name

        output_path = filedialog.askopenfilename(
            title="选择要补缺的 TXT 文件",
            initialdir=initial_dir,
            initialfile=initial_file,
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not output_path:
            return

        book = self.current_book
        workers = self._get_workers()
        download_delay = self._get_download_delay()

        try:
            analysis = self.client.analyze_download_file(book, Path(output_path))
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("补缺失败", str(error))
            return

        retry_count = len(analysis.chapters_to_fill)
        if retry_count == 0:
            messagebox.showinfo(
                "无需补缺",
                f"该文件已完整。\n\n"
                f"全书 {analysis.total_chapters} 章，"
                f"已成功 {analysis.present_ok} 章。",
            )
            return

        if not messagebox.askyesno(
            "确认补缺",
            f"文件分析结果：\n"
            f"• 全书 {analysis.total_chapters} 章\n"
            f"• 已完成 {analysis.present_ok} 章\n"
            f"• 缺失 {analysis.missing} 章\n"
            f"• 失败 {analysis.failed} 章\n\n"
            f"将只补缺 {retry_count} 章，不会重新下载已完成章节。\n\n"
            f"建议先把并发调低、间隔调高，以提高成功率。\n是否继续？",
        ):
            return

        def download_callable(progress, worker_count, delay, cancel_event):
            return self.client.retry_failed_chapters(
                book,
                Path(output_path),
                progress_callback=progress,
                max_workers=worker_count,
                download_delay=delay,
                cancel_event=cancel_event,
            )

        self._start_download_task(
            title=(
                f"开始补缺《{book.title}》，仅下载缺失/失败共 {retry_count} 章"
                f"（{workers} 并发，间隔 {download_delay}s）..."
            ),
            output_path=Path(output_path),
            download_callable=download_callable,
            success_title="补缺完成",
            progress_label="补缺中",
        )

    def _set_reader_text(self, text: str) -> None:
        self.reader_text.configure(state="normal")
        self.reader_text.delete("1.0", tk.END)
        self.reader_text.insert("1.0", text)
        self.reader_text.configure(state="disabled")
