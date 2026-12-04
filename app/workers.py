"""Background Qt workers for non-blocking DjVu inspection, page previews, and batch conversion."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import List, Tuple

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, QThread, Signal
from PySide6.QtGui import QImage

from .djvu_engine import ConversionCancelledError, DjVuEngine
from .models import (
    ConversionOptions,
    ConversionResult,
    DjVuFileInfo,
    PageTextData,
    QueueStatus,
)


def pil_to_qimage(pil_img: Image.Image) -> QImage:
    """Convert a PIL Image into a deep-copied QImage safe across threads and GC."""
    if pil_img.mode == "RGB":
        data = pil_img.tobytes("raw", "RGB")
        bpl = pil_img.width * 3
        qimg = QImage(data, pil_img.width, pil_img.height, bpl, QImage.Format.Format_RGB888)
        return qimg.copy()
    if pil_img.mode == "L":
        data = pil_img.tobytes("raw", "L")
        bpl = pil_img.width
        qimg = QImage(data, pil_img.width, pil_img.height, bpl, QImage.Format.Format_Grayscale8)
        return qimg.copy()
    rgba = pil_img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    bpl = rgba.width * 4
    qimg = QImage(data, rgba.width, rgba.height, bpl, QImage.Format.Format_RGBA8888)
    return qimg.copy()


class InspectorSignals(QObject):
    inspected = Signal(str, object)  # (item_id, DjVuFileInfo)


class FileInspectorWorker(QRunnable):
    """Inspect a queued DjVu file's chunks, pages, bookmarks, and text off the UI thread."""

    def __init__(self, engine: DjVuEngine, item_id: str, path: Path) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.engine = engine
        self.item_id = item_id
        self.path = path
        self.signals = InspectorSignals()

    def run(self) -> None:
        try:
            info = self.engine.inspect_file(self.path)
        except Exception as exc:
            info = DjVuFileInfo(
                path=self.path,
                inspect_error=str(exc),
                can_match_source=False,
                match_fallback_reason="Inspection error",
            )
        self.signals.inspected.emit(self.item_id, info)


class ThumbnailSignals(QObject):
    rendered = Signal(str, int, int, QImage, int)  # (path_str, page_num, max_w, qimage, token)
    failed = Signal(str, int, str, int)            # (path_str, page_num, error_str, token)


class ThumbnailRenderWorker(QRunnable):
    """Render a DjVu page thumbnail or zoomed single-page image asynchronously."""

    def __init__(
        self,
        engine: DjVuEngine,
        djvu_path: Path,
        page_number: int,
        max_width: int,
        max_height: int,
        token: int,
        cancel_flag: List[bool] | None = None,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.engine = engine
        self.djvu_path = djvu_path
        self.page_number = page_number
        self.max_width = max_width
        self.max_height = max_height
        self.token = token
        self.cancel_flag = cancel_flag
        self.signals = ThumbnailSignals()

    def run(self) -> None:
        if self.cancel_flag and self.cancel_flag[0]:
            return
        try:
            pil_img = self.engine.render_page_image(
                self.djvu_path,
                self.page_number,
                max_width=self.max_width,
                max_height=self.max_height,
            )
            if self.cancel_flag and self.cancel_flag[0]:
                return
            qimg = pil_to_qimage(pil_img)
            self.signals.rendered.emit(
                str(self.djvu_path), self.page_number, self.max_width, qimg, self.token
            )
        except Exception as exc:
            self.signals.failed.emit(str(self.djvu_path), self.page_number, str(exc), self.token)


class PageTextSignals(QObject):
    extracted = Signal(str, int, object, int)  # (path_str, page_num, PageTextData, token)
    failed = Signal(str, int, str, int)


class PageTextWorker(QRunnable):
    """Extract searchable text for a single page in the preview panel."""

    def __init__(
        self,
        engine: DjVuEngine,
        djvu_path: Path,
        page_number: int,
        token: int,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.engine = engine
        self.djvu_path = djvu_path
        self.page_number = page_number
        self.token = token
        self.signals = PageTextSignals()

    def run(self) -> None:
        try:
            pdata = self.engine.extract_page_text(self.djvu_path, self.page_number)
            self.signals.extracted.emit(str(self.djvu_path), self.page_number, pdata, self.token)
        except Exception as exc:
            self.signals.failed.emit(str(self.djvu_path), self.page_number, str(exc), self.token)


class OutputPreviewSignals(QObject):
    rendered = Signal(str, int, QImage, int, str, int)  # (path_str, page_num, qimg, size_bytes, tag, token)
    failed = Signal(str, int, str, int)


class OutputPreviewWorker(QRunnable):
    """Render a live WYSIWYG single-page output preview through the active conversion pipeline."""

    def __init__(
        self,
        engine: DjVuEngine,
        info: DjVuFileInfo,
        page_number: int,
        options: ConversionOptions,
        max_display_px: int,
        token: int,
        cancel_flag: List[bool] | None = None,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.engine = engine
        self.info = info
        self.page_number = page_number
        self.options = options
        self.max_display_px = max_display_px
        self.token = token
        self.cancel_flag = cancel_flag
        self.signals = OutputPreviewSignals()

    def run(self) -> None:
        if self.cancel_flag and self.cancel_flag[0]:
            return
        try:
            pil_img, byte_len, tag = self.engine.render_output_preview_page(
                self.info,
                self.page_number,
                self.options,
                max_display_px=self.max_display_px,
            )
            if self.cancel_flag and self.cancel_flag[0]:
                return
            qimg = pil_to_qimage(pil_img)
            self.signals.rendered.emit(
                str(self.info.path), self.page_number, qimg, byte_len, tag, self.token
            )
        except Exception as exc:
            self.signals.failed.emit(str(self.info.path), self.page_number, str(exc), self.token)


class BatchConversionWorker(QThread):
    """
    Dedicated QThread managing sequential multi-file DjVu-to-PDF conversion with
    per-page progress, ETA calculation (excluding paused intervals), Pause/Resume, and Stop.
    """

    item_started = Signal(str, int, int)                  # (item_id, idx_1based, total_files)
    item_progress = Signal(str, int, int, int, int, float)  # (item_id, p_done, p_total, file_pct, overall_pct, eta_s)
    item_finished = Signal(str, str, object)              # (item_id, QueueStatus.value, ConversionResult)
    pause_changed = Signal(bool)                          # is_paused
    batch_finished = Signal(bool)                         # was_cancelled

    def __init__(
        self,
        engine: DjVuEngine,
        jobs: List[Tuple],
        options: ConversionOptions,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.jobs = jobs
        self.options = options

        self._pause_event = threading.Event()
        self._pause_event.set()  # Set = running; Clear = paused
        self._cancel_event = threading.Event()

        self._paused_lock = threading.Lock()
        self._pause_started_at: float | None = None
        self._total_paused_seconds: float = 0.0

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def pause(self) -> None:
        with self._paused_lock:
            if self._pause_event.is_set():
                self._pause_event.clear()
                self._pause_started_at = time.perf_counter()
                self.pause_changed.emit(True)

    def resume(self) -> None:
        with self._paused_lock:
            if not self._pause_event.is_set():
                if self._pause_started_at is not None:
                    self._total_paused_seconds += time.perf_counter() - self._pause_started_at
                    self._pause_started_at = None
                self._pause_event.set()
                self.pause_changed.emit(False)

    def stop(self) -> None:
        self._cancel_event.set()
        self._pause_event.set()

    def _active_elapsed(self, start_time: float) -> float:
        with self._paused_lock:
            paused = self._total_paused_seconds
            if self._pause_started_at is not None:
                paused += time.perf_counter() - self._pause_started_at
        return max(0.001, (time.perf_counter() - start_time) - paused)

    def run(self) -> None:
        total_files = len(self.jobs)
        if total_files == 0:
            self.batch_finished.emit(False)
            return

        # Ensure every job has DjVuFileInfo and resolved ConversionOptions before starting
        resolved_jobs: List[Tuple[str, DjVuFileInfo, ConversionOptions]] = []
        for raw_job in self.jobs:
            if self._cancel_event.is_set():
                self.batch_finished.emit(True)
                return
            item_id = raw_job[0]
            src_path = raw_job[1]
            maybe_info = raw_job[2]
            item_opts = raw_job[3] if len(raw_job) >= 4 and raw_job[3] is not None else self.options
            info = maybe_info if maybe_info is not None else self.engine.inspect_file(src_path)
            resolved_jobs.append((item_id, info, item_opts))

        total_batch_pages = max(1, sum(max(1, inf.page_count) for _, inf, _ in resolved_jobs))
        completed_batch_pages = 0
        start_clock = time.perf_counter()

        was_cancelled = False

        for file_idx, (item_id, info, item_opts) in enumerate(resolved_jobs, start=1):
            if self._cancel_event.is_set():
                was_cancelled = True
                break

            self.item_started.emit(item_id, file_idx, total_files)
            file_pages = max(1, info.page_count)

            def on_page_progress(
                page_done: int,
                page_total: int,
                _id: str = item_id,
                _base_pages: int = completed_batch_pages,
            ) -> None:
                p_tot = max(1, page_total)
                file_pct = min(100, int(round((page_done / p_tot) * 100)))
                done_global = _base_pages + page_done
                overall_pct = min(100, int(round((done_global / total_batch_pages) * 100)))

                elapsed = self._active_elapsed(start_clock)
                if done_global > 0:
                    pages_per_sec = done_global / elapsed
                    remaining_pages = max(0, total_batch_pages - done_global)
                    eta = remaining_pages / max(0.05, pages_per_sec)
                else:
                    eta = -1.0

                self.item_progress.emit(_id, page_done, p_tot, file_pct, overall_pct, eta)

            try:
                result = self.engine.convert_file(
                    info=info,
                    options=item_opts,
                    progress_callback=on_page_progress,
                    pause_event=self._pause_event,
                    cancel_event=self._cancel_event,
                )
                completed_batch_pages += file_pages

                if result.error_message:
                    status = QueueStatus.FAILED
                elif result.notes.startswith("Skipped"):
                    status = QueueStatus.SKIPPED
                else:
                    status = QueueStatus.COMPLETED

                overall_now = min(100, int(round((completed_batch_pages / total_batch_pages) * 100)))
                rem_pages = max(0, total_batch_pages - completed_batch_pages)
                elapsed_now = self._active_elapsed(start_clock)
                eta_now = (
                    rem_pages / max(0.05, completed_batch_pages / elapsed_now)
                    if completed_batch_pages > 0
                    else 0.0
                )
                if status == QueueStatus.COMPLETED:
                    self.item_progress.emit(item_id, file_pages, file_pages, 100, overall_now, eta_now)

                self.item_finished.emit(item_id, status.value, result)

            except ConversionCancelledError:
                was_cancelled = True
                cancelled_res = ConversionResult(notes="Stopped by user")
                self.item_finished.emit(item_id, QueueStatus.STOPPED.value, cancelled_res)
                break
            except Exception as exc:
                completed_batch_pages += file_pages
                err_res = ConversionResult(
                    error_message=str(exc),
                    notes=f"Failed: {exc}",
                )
                self.item_finished.emit(item_id, QueueStatus.FAILED.value, err_res)

        self.batch_finished.emit(was_cancelled)
