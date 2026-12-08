"""Dedicated resizable Output Preview window with live conversion rendering, zoom/pan, and side-by-side compare."""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QPoint, Qt, QThreadPool, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QIcon,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .djvu_engine import DjVuEngine
from .models import ConversionOptions, QueueItem, format_bytes
from .tooltips import format_tooltip, set_combo_item_tooltips, set_paired_tooltip
from .workers import OutputPreviewWorker, ThumbnailRenderWorker


class _PannableScrollArea(QScrollArea):
    """Scroll area supporting click-and-drag panning and Ctrl+Wheel zoom."""

    wheel_zoom_requested = Signal(int)  # +1 zoom in, -1 zoom out
    viewport_resized = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panning = False
        self._pan_start = QPoint()
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            "QScrollArea { background-color: #E2E8F0; border: 1px solid #CBD5E1; border-radius: 7px; }"
        )

    def _has_scrollbars(self) -> bool:
        return self.horizontalScrollBar().maximum() > 0 or self.verticalScrollBar().maximum() > 0

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._has_scrollbars():
            self._panning = True
            self._pan_start = event.position().toPoint()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            cur = event.position().toPoint()
            delta = cur - self._pan_start
            self._pan_start = cur
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        if self._has_scrollbars():
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._panning:
            self._panning = False
            if self._has_scrollbars():
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.viewport().unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            dy = event.angleDelta().y()
            if dy > 0:
                self.wheel_zoom_requested.emit(1)
            elif dy < 0:
                self.wheel_zoom_requested.emit(-1)
            event.accept()
            return
        super().wheelEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.viewport_resized.emit()


class OutputPreviewWindow(QWidget):
    """
    Separate top-level window displaying a live WYSIWYG preview of the converted output page
    (with exact encoded byte size, active codec/DPI tags, zoom/pan, and optional side-by-side
    comparison against the original DjVu page).
    """

    page_changed = Signal(int)   # 1-based page number chosen inside this window
    window_closed = Signal()     # emitted when the user closes this window

    ZOOM_PRESETS = [
        ("Fit Page", "fit_page"),
        ("Fit Width", "fit_width"),
        ("75%", 0.75),
        ("100%", 1.00),
        ("125%", 1.25),
        ("150%", 1.50),
        ("200%", 2.00),
    ]
    RENDER_MAX_PX = 2200

    def __init__(self, engine: DjVuEngine, window_icon: Optional[QIcon] = None) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.engine = engine
        if window_icon is not None and not window_icon.isNull():
            self.setWindowIcon(window_icon)
        self.setWindowTitle("Output Preview")
        self.resize(960, 820)
        self.setMinimumSize(620, 480)
        self.setStyleSheet("QWidget#OutputPreviewRoot { background-color: #F3F5F8; }")
        self.setObjectName("OutputPreviewRoot")

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

        self._item: Optional[QueueItem] = None
        self._options: Optional[ConversionOptions] = None
        self._current_page: int = 1
        self._token: int = 0
        self._cancel_flag: List[bool] = [False]
        self._syncing_spin: bool = False

        self._output_pixmap: Optional[QPixmap] = None
        self._source_pixmap: Optional[QPixmap] = None

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # --- Top Header Card ---
        hdr_card = QFrame()
        hdr_card.setObjectName("CardFrame")
        hdr_lay = QVBoxLayout(hdr_card)
        hdr_lay.setContentsMargins(14, 10, 14, 10)
        hdr_lay.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.lbl_title = QLabel("No file selected")
        self.lbl_title.setObjectName("SelectedFileName")
        top_row.addWidget(self.lbl_title, 1)

        self.chk_compare = QCheckBox("Compare Side-by-Side with Original")
        self.chk_compare.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_compare.setToolTip(
            format_tooltip(
                "Compare Side-by-Side with Original DjVu",
                "Displays the unmodified original DjVu page on the left next to the converted output page on the right at matched zoom scale.",
                note="Ideal for evaluating 1-bit B&W binarization thresholds, paper whitening, auto-crop, deskew, and JPEG/JP2 quality.",
            )
        )
        self.chk_compare.toggled.connect(self._on_compare_toggled)
        top_row.addWidget(self.chk_compare)

        hdr_lay.addLayout(top_row)

        self.lbl_metrics = QLabel("Select a DjVu file in the main window to preview converted output.")
        self.lbl_metrics.setStyleSheet(
            "font-size: 12px; font-weight: 600; color: #1E3A8A; background: #EEF4FC; "
            "border: 1px solid #C8DDF8; border-radius: 5px; padding: 5px 10px;"
        )
        self.lbl_metrics.setWordWrap(True)
        self.lbl_metrics.setToolTip(
            format_tooltip(
                "Live Converted Page Telemetry",
                "Displays the actual encoded single-page byte size and the exact compression codecs, color mode, and effective DPI produced by your active conversion settings.",
            )
        )
        hdr_lay.addWidget(self.lbl_metrics)

        root.addWidget(hdr_card)

        # --- Center Scrollable / Pannable Page Canvas ---
        self.scroll_area = _PannableScrollArea()
        self.scroll_area.wheel_zoom_requested.connect(self._step_zoom)
        self.scroll_area.viewport_resized.connect(self._apply_scaled_pixmaps)

        self.canvas = QWidget()
        self.canvas.setStyleSheet("background: transparent;")
        canvas_lay = QHBoxLayout(self.canvas)
        canvas_lay.setContentsMargins(18, 18, 18, 18)
        canvas_lay.setSpacing(18)
        canvas_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Left pane (Original DjVu — visible only when Compare Side-by-Side is checked)
        self.src_pane = QWidget()
        self.src_pane.setStyleSheet("background: transparent;")
        src_lay = QVBoxLayout(self.src_pane)
        src_lay.setContentsMargins(0, 0, 0, 0)
        src_lay.setSpacing(6)
        src_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_src_hdr = QLabel("Original DjVu")
        lbl_src_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_src_hdr.setStyleSheet(
            "font-size: 11px; font-weight: 700; color: #334155; background: #FFFFFF; "
            "border: 1px solid #CBD5E1; border-radius: 4px; padding: 2px 10px;"
        )
        lbl_src_hdr.setToolTip(
            format_tooltip(
                "Original Source DjVu Page",
                "Unmodified raster rendering decoded directly from the source DjVu document for side-by-side visual comparison.",
            )
        )
        src_lay.addWidget(lbl_src_hdr, 0, Qt.AlignmentFlag.AlignHCenter)

        self.lbl_source_img = QLabel("Rendering original…")
        self.lbl_source_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_source_img.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #CBD5E1; padding: 4px; color: #475569;"
        )
        self.lbl_source_img.setToolTip(
            format_tooltip(
                "Original Source DjVu Preview",
                "Use Ctrl + Mouse Wheel to zoom in/out, and click-and-drag to pan when zoomed beyond the window viewport.",
            )
        )
        src_lay.addWidget(self.lbl_source_img, 0, Qt.AlignmentFlag.AlignCenter)
        self.src_pane.setVisible(False)
        canvas_lay.addWidget(self.src_pane)

        # Right / Primary pane (Converted Output)
        self.out_pane = QWidget()
        self.out_pane.setStyleSheet("background: transparent;")
        out_lay = QVBoxLayout(self.out_pane)
        out_lay.setContentsMargins(0, 0, 0, 0)
        out_lay.setSpacing(6)
        out_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_out_hdr = QLabel("Converted Output")
        self.lbl_out_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_out_hdr.setStyleSheet(
            "font-size: 11px; font-weight: 700; color: #1967D2; background: #EFF6FF; "
            "border: 1px solid #BFDBFE; border-radius: 4px; padding: 2px 10px;"
        )
        self.lbl_out_hdr.setToolTip(
            format_tooltip(
                "Live Converted Output Page",
                "True WYSIWYG rendering decoded back from the actual compressed output stream generated by your active settings.",
            )
        )
        self.lbl_out_hdr.setVisible(False)
        out_lay.addWidget(self.lbl_out_hdr, 0, Qt.AlignmentFlag.AlignHCenter)

        self.lbl_output_img = QLabel("No page to display.")
        self.lbl_output_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_output_img.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #CBD5E1; padding: 4px; color: #475569;"
        )
        self.lbl_output_img.setToolTip(
            format_tooltip(
                "Converted Output Page Preview",
                "Reflects active quality, DPI, color/B&W binarization, MRC layers, whitening, cropping, deskew, and margins.",
                note="Use Ctrl + Mouse Wheel to zoom, click-and-drag to pan, and Left/Right or PageUp/PageDown keys to flip pages.",
            )
        )
        out_lay.addWidget(self.lbl_output_img, 0, Qt.AlignmentFlag.AlignCenter)
        canvas_lay.addWidget(self.out_pane)

        self.scroll_area.setWidget(self.canvas)
        root.addWidget(self.scroll_area, 1)

        # --- Bottom Navigation & Zoom Toolbar ---
        bot_card = QFrame()
        bot_card.setObjectName("CardFrame")
        bot_lay = QHBoxLayout(bot_card)
        bot_lay.setContentsMargins(12, 8, 12, 8)
        bot_lay.setSpacing(8)

        self.btn_prev = QPushButton("‹  Prev")
        self.btn_prev.setObjectName("SecondaryButton")
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev.setToolTip(
            format_tooltip(
                "Previous Page",
                "Render the previous page in Output Preview (stays synced with the main window's Selected File panel).",
                note="Shortcuts: Left Arrow or Page Up.",
            )
        )
        self.btn_prev.clicked.connect(lambda: self.step_page(-1))
        bot_lay.addWidget(self.btn_prev)

        lbl_page = QLabel("Page")
        lbl_page.setStyleSheet("color: #334155; font-weight: 600;")
        bot_lay.addWidget(lbl_page)

        self.spin_page = QSpinBox()
        self.spin_page.setRange(1, 1)
        self.spin_page.setFixedWidth(72)
        self.spin_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin_page.valueChanged.connect(self._on_spin_page_changed)
        bot_lay.addWidget(self.spin_page)

        self.lbl_page_total = QLabel("of 0")
        self.lbl_page_total.setStyleSheet("color: #334155; font-weight: 600;")
        set_paired_tooltip(
            format_tooltip(
                "Jump to Page Number",
                "Enter or step to any 1-based page number to inspect how that specific page converts.",
                note="Shortcuts: Home jumps to page 1; End jumps to the last page.",
            ),
            lbl_page,
            self.spin_page,
            self.lbl_page_total,
        )
        bot_lay.addWidget(self.lbl_page_total)

        self.btn_next = QPushButton("Next  ›")
        self.btn_next.setObjectName("SecondaryButton")
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.setToolTip(
            format_tooltip(
                "Next Page",
                "Render the next page in Output Preview (stays synced with the main window's Selected File panel).",
                note="Shortcuts: Right Arrow or Page Down.",
            )
        )
        self.btn_next.clicked.connect(lambda: self.step_page(1))
        bot_lay.addWidget(self.btn_next)

        bot_lay.addStretch(1)

        lbl_zoom = QLabel("Zoom:")
        lbl_zoom.setStyleSheet("color: #334155; font-weight: 600;")
        bot_lay.addWidget(lbl_zoom)

        self.btn_zoom_out = QPushButton("−")
        self.btn_zoom_out.setObjectName("IconNavButton")
        self.btn_zoom_out.setFixedWidth(30)
        self.btn_zoom_out.setToolTip(
            format_tooltip(
                "Zoom Out",
                "Step down to the next lower zoom preset.",
                note="Shortcut: Ctrl + Mouse Wheel Down.",
            )
        )
        self.btn_zoom_out.clicked.connect(lambda: self._step_zoom(-1))
        bot_lay.addWidget(self.btn_zoom_out)

        self.cmb_zoom = QComboBox()
        for label, data in self.ZOOM_PRESETS:
            self.cmb_zoom.addItem(label, data)
        set_combo_item_tooltips(
            self.cmb_zoom,
            {
                "fit_page": format_tooltip(
                    "Fit Whole Page",
                    "Scales the page cleanly so the entire page fits vertically and horizontally inside the preview window.",
                ),
                "fit_width": format_tooltip(
                    "Fit Window Width",
                    "Scales the page to fill the full available horizontal width—scroll vertically to read down the page.",
                ),
                0.75: format_tooltip("75% Zoom", "Displays the page at 75% nominal reading scale."),
                1.00: format_tooltip("100% Zoom", "Displays the page at 100% nominal reading scale."),
                1.25: format_tooltip("125% Zoom", "Displays the page at 125% reading scale for easier text inspection."),
                1.50: format_tooltip("150% Zoom", "Displays the page at 150% magnification to inspect sharpness and compression."),
                2.00: format_tooltip("200% Zoom", "Displays the page at 200% high magnification for pixel-level inspection of ink and artifacts."),
            },
        )
        set_paired_tooltip(
            format_tooltip(
                "Output Preview Zoom Level",
                "Select Fit Page, Fit Width, or a fixed magnification percentage (75%–200%).",
                note="When zoomed beyond the viewport, click and drag anywhere on the page to pan.",
            ),
            lbl_zoom,
            self.cmb_zoom,
        )
        self.cmb_zoom.setFixedWidth(112)
        self.cmb_zoom.currentIndexChanged.connect(lambda _i: self._apply_scaled_pixmaps())
        bot_lay.addWidget(self.cmb_zoom)

        self.btn_zoom_in = QPushButton("+")
        self.btn_zoom_in.setObjectName("IconNavButton")
        self.btn_zoom_in.setFixedWidth(30)
        self.btn_zoom_in.setToolTip(
            format_tooltip(
                "Zoom In",
                "Step up to the next higher zoom preset for closer visual inspection.",
                note="Shortcut: Ctrl + Mouse Wheel Up.",
            )
        )
        self.btn_zoom_in.clicked.connect(lambda: self._step_zoom(1))
        bot_lay.addWidget(self.btn_zoom_in)

        bot_lay.addSpacing(10)

        btn_close = QPushButton("Close")
        btn_close.setObjectName("SecondaryButton")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setToolTip(
            format_tooltip(
                "Close Output Preview Window",
                "Closes this detached live preview window and untoggles the 'Output Preview' button in the main window.",
                note="Shortcut: Escape key.",
            )
        )
        btn_close.clicked.connect(self.close)
        bot_lay.addWidget(btn_close)

        root.addWidget(bot_card)
        self._update_nav_controls()

    # --- Public Synchronization API ---

    def set_context(
        self,
        item: Optional[QueueItem],
        page_number: int,
        options: Optional[ConversionOptions],
    ) -> None:
        """Update the displayed file, page number, and active conversion options."""
        self._item = item
        self._options = options

        if item is None or item.info is None or item.info.page_count <= 0 or options is None:
            self._cancel_pending()
            self._output_pixmap = None
            self._source_pixmap = None
            self.setWindowTitle("Output Preview")
            self.lbl_title.setText(item.filename if item else "No file selected")
            msg = (
                "Inspecting DjVu structure…"
                if (item is not None and item.info is None)
                else "Select a DjVu file in the queue to preview its converted output."
            )
            self.lbl_metrics.setText(msg)
            self.lbl_output_img.setPixmap(QPixmap())
            self.lbl_output_img.setText(msg)
            self.lbl_source_img.setPixmap(QPixmap())
            self.lbl_source_img.setText(msg)
            self._current_page = 1
            self._update_nav_controls()
            return

        total = item.info.page_count
        self._current_page = max(1, min(total, page_number))
        self.setWindowTitle(f"Output Preview — {item.filename}")
        self.lbl_title.setText(item.filename)
        self.lbl_title.setToolTip(str(item.source_path))
        self._update_nav_controls()
        self._start_render()

    def set_page(self, page_number: int) -> None:
        """Sync to a page selected in the main window without re-emitting page_changed."""
        if self._item is None or self._item.info is None or self._item.info.page_count <= 0:
            return
        clamped = max(1, min(self._item.info.page_count, page_number))
        if clamped == self._current_page and self._output_pixmap is not None:
            return
        self._current_page = clamped
        self._update_nav_controls()
        self._start_render()

    def refresh_options(self, options: ConversionOptions) -> None:
        """Re-render current page when conversion options/profile change in the main window."""
        self._options = options
        if self.isVisible() and self._item is not None and self._item.info is not None:
            self._start_render(keep_source=True)

    # --- Navigation & Zoom ---

    def step_page(self, delta: int) -> None:
        if self._item is None or self._item.info is None or self._item.info.page_count <= 0:
            return
        total = self._item.info.page_count
        new_p = max(1, min(total, self._current_page + delta))
        if new_p != self._current_page:
            self._current_page = new_p
            self._update_nav_controls()
            self._start_render()
            self.page_changed.emit(self._current_page)

    def _on_spin_page_changed(self, val: int) -> None:
        if self._syncing_spin:
            return
        if self._item is None or self._item.info is None:
            return
        clamped = max(1, min(self._item.info.page_count, val))
        if clamped != self._current_page:
            self._current_page = clamped
            self._update_nav_controls()
            self._start_render()
            self.page_changed.emit(self._current_page)

    def _step_zoom(self, direction: int) -> None:
        cur = self.cmb_zoom.currentIndex()
        nxt = max(0, min(self.cmb_zoom.count() - 1, cur + direction))
        if nxt != cur:
            self.cmb_zoom.setCurrentIndex(nxt)

    def _on_compare_toggled(self, checked: bool) -> None:
        self.src_pane.setVisible(checked)
        self.lbl_out_hdr.setVisible(checked)
        if checked and self._source_pixmap is None and self._item and self._item.info:
            self._start_source_render(self._token)
        self._apply_scaled_pixmaps()

    def _update_nav_controls(self) -> None:
        total = self._item.info.page_count if (self._item and self._item.info) else 0
        self._syncing_spin = True
        try:
            if total <= 0:
                self.spin_page.setRange(1, 1)
                self.spin_page.setValue(1)
                self.spin_page.setEnabled(False)
                self.lbl_page_total.setText("of 0")
                self.btn_prev.setEnabled(False)
                self.btn_next.setEnabled(False)
            else:
                self.spin_page.setRange(1, total)
                self.spin_page.setValue(self._current_page)
                self.spin_page.setEnabled(True)
                self.lbl_page_total.setText(f"of {total:,}")
                self.btn_prev.setEnabled(self._current_page > 1)
                self.btn_next.setEnabled(self._current_page < total)
        finally:
            self._syncing_spin = False

    # --- Asynchronous Rendering ---

    def _cancel_pending(self) -> None:
        self._cancel_flag[0] = True
        self._cancel_flag = [False]
        self._token += 1

    def _start_render(self, keep_source: bool = False) -> None:
        if self._item is None or self._item.info is None or self._options is None:
            return
        self._cancel_pending()
        tok = self._token
        pno = self._current_page
        total = self._item.info.page_count

        self._output_pixmap = None
        if not keep_source:
            self._source_pixmap = None

        self.lbl_metrics.setText(f"Rendering live Output Preview for Page {pno:,} of {total:,}…")
        if self.lbl_output_img.pixmap().isNull():
            self.lbl_output_img.setText(f"Rendering live output preview for Page {pno:,}…")

        worker = OutputPreviewWorker(
            engine=self.engine,
            info=self._item.info,
            page_number=pno,
            options=self._options,
            max_display_px=self.RENDER_MAX_PX,
            token=tok,
            cancel_flag=self._cancel_flag,
        )
        worker.signals.rendered.connect(self._on_output_rendered)
        worker.signals.failed.connect(self._on_output_failed)
        self._pool.start(worker)

        if self.chk_compare.isChecked() and self._source_pixmap is None:
            self._start_source_render(tok)

    def _start_source_render(self, tok: int) -> None:
        if self._item is None or self._item.info is None:
            return
        if self.lbl_source_img.pixmap().isNull():
            self.lbl_source_img.setText(f"Rendering original Page {self._current_page:,}…")
        s_worker = ThumbnailRenderWorker(
            engine=self.engine,
            djvu_path=self._item.source_path,
            page_number=self._current_page,
            max_width=self.RENDER_MAX_PX,
            max_height=self.RENDER_MAX_PX,
            token=tok,
            cancel_flag=self._cancel_flag,
        )
        s_worker.signals.rendered.connect(self._on_source_rendered)
        s_worker.signals.failed.connect(self._on_source_failed)
        self._pool.start(s_worker)

    def _on_output_rendered(
        self, path_str: str, page_number: int, qimage: QImage, byte_len: int, tag: str, token: int
    ) -> None:
        if token != self._token or self._item is None or self._item.info is None:
            return
        if str(self._item.source_path) != path_str or page_number != self._current_page:
            return
        self._output_pixmap = QPixmap.fromImage(qimage)
        total = self._item.info.page_count
        self.lbl_metrics.setText(
            f"Live Output Preview (Page {page_number:,} of {total:,})   •   "
            f"Exact page size: {format_bytes(byte_len)}   •   {tag}"
        )
        self._apply_scaled_pixmaps()

    def _on_output_failed(self, _path_str: str, page_number: int, err: str, token: int) -> None:
        if token != self._token:
            return
        self._output_pixmap = None
        self.lbl_metrics.setText(f"Output Preview error on Page {page_number:,}")
        self.lbl_output_img.setPixmap(QPixmap())
        self.lbl_output_img.setText(f"Could not render output preview for page {page_number:,}:\n{err}")

    def _on_source_rendered(
        self, path_str: str, page_number: int, _max_w: int, qimage: QImage, token: int
    ) -> None:
        if token != self._token or self._item is None:
            return
        if str(self._item.source_path) != path_str or page_number != self._current_page:
            return
        self._source_pixmap = QPixmap.fromImage(qimage)
        self._apply_scaled_pixmaps()

    def _on_source_failed(self, _path_str: str, page_number: int, err: str, token: int) -> None:
        if token != self._token:
            return
        self._source_pixmap = None
        self.lbl_source_img.setPixmap(QPixmap())
        self.lbl_source_img.setText(f"Could not render source page {page_number:,}:\n{err}")

    def _scale_for_viewport(self, pix: QPixmap, side_by_side: bool) -> QPixmap:
        if pix.isNull():
            return pix
        mode = self.cmb_zoom.currentData()
        vp_w = max(240, self.scroll_area.viewport().width() - 48)
        vp_h = max(240, self.scroll_area.viewport().height() - (76 if side_by_side else 48))
        pane_w = max(180, (vp_w - 22) // 2) if side_by_side else vp_w

        if mode == "fit_page":
            return pix.scaled(
                pane_w,
                vp_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        if mode == "fit_width":
            target_w = pane_w
            target_h = max(1, int(round(pix.height() * (target_w / max(1, pix.width())))))
            return pix.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        # Percentage zoom relative to standard ~900px nominal page height at 100%
        factor = float(mode) if isinstance(mode, (int, float)) else 1.0
        base_h = 920.0
        scale = (base_h * factor) / max(1.0, float(max(pix.width(), pix.height())))
        target_w = max(80, int(round(pix.width() * scale)))
        target_h = max(80, int(round(pix.height() * scale)))
        return pix.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    def _apply_scaled_pixmaps(self) -> None:
        compare = self.chk_compare.isChecked()
        if self._output_pixmap is not None and not self._output_pixmap.isNull():
            scaled_out = self._scale_for_viewport(self._output_pixmap, compare)
            self.lbl_output_img.setText("")
            self.lbl_output_img.setPixmap(scaled_out)
        if compare and self._source_pixmap is not None and not self._source_pixmap.isNull():
            scaled_src = self._scale_for_viewport(self._source_pixmap, True)
            self.lbl_source_img.setText("")
            self.lbl_source_img.setPixmap(scaled_src)

    # --- Keyboard Shortcuts & Lifecycle ---

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        if key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.step_page(-1)
            event.accept()
            return
        if key in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            self.step_page(1)
            event.accept()
            return
        if key == Qt.Key.Key_Home and self._item and self._item.info and self._item.info.page_count > 0:
            self.set_page(1)
            self.page_changed.emit(1)
            event.accept()
            return
        if key == Qt.Key.Key_End and self._item and self._item.info and self._item.info.page_count > 0:
            last_p = self._item.info.page_count
            self.set_page(last_p)
            self.page_changed.emit(last_p)
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._cancel_pending()
        super().closeEvent(event)
        self.window_closed.emit()
