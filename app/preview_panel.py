"""Right-hand 'Selected File' inspector panel: virtualized 4-up page grid, single-page zoom, bookmarks, and text."""

from __future__ import annotations

from collections import OrderedDict
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QThreadPool, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QShowEvent,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .djvu_engine import DjVuEngine
from .models import (
    BookmarkNode,
    ConversionOptions,
    DjVuFileInfo,
    PageLayerInfo,
    PageSizeMode,
    PageTextData,
    QueueItem,
    ResolutionMode,
    format_bytes,
)
from .output_preview_window import OutputPreviewWindow
from .tooltips import format_tooltip, set_combo_item_tooltips_by_text
from .workers import PageTextWorker, ThumbnailRenderWorker


class VirtualThumbnailGrid(QAbstractScrollArea):
    """
    Virtualized 4-column page thumbnail grid that renders only visible DjVu pages
    on background worker threads and caches QPixmaps in an LRU cache.
    """

    DEFAULT_EMPTY_MESSAGE = (
        "Select a DjVu file in the queue to preview its pages, bookmarks, and searchable text."
    )

    page_clicked = Signal(int)         # 1-based page number
    page_double_clicked = Signal(int)  # 1-based page number

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._page_count: int = 0
        self._selected_page: int = 1
        self._empty_message: str = self.DEFAULT_EMPTY_MESSAGE
        self._cols: int = 4
        self._pad_x: int = 12
        self._pad_y: int = 12
        self._gap_x: int = 12
        self._gap_y: int = 14
        self._label_h: int = 20

        self._pixmaps: Dict[int, QPixmap] = {}
        self._pages_info: List[PageLayerInfo] = []
        self.request_visible_renders = Signal()
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setStyleSheet("background-color: #FFFFFF;")

    scroll_changed = Signal()

    def _on_scroll(self, _val: int) -> None:
        self.viewport().update()
        self.scroll_changed.emit()

    def set_document(
        self,
        page_count: int,
        initial_page: int = 1,
        empty_message: str | None = None,
        pages_info: Optional[List[PageLayerInfo]] = None,
    ) -> None:
        self._page_count = max(0, page_count)
        self._selected_page = max(1, min(max(1, page_count), initial_page))
        self._empty_message = empty_message if empty_message is not None else self.DEFAULT_EMPTY_MESSAGE
        self._pages_info = list(pages_info) if pages_info else []
        self._pixmaps.clear()
        self._update_scrollbars()
        self.verticalScrollBar().setValue(0)
        self.viewport().update()

    def tooltip_at(self, local_pos: QPoint) -> Optional[Tuple[str, int]]:
        """Return per-page detailed hover tooltip for the thumbnail under `local_pos`."""
        vp_pos = self.viewport().mapFrom(self, local_pos)
        pno = self._page_at_pos(vp_pos)
        if pno <= 0:
            return None
        details: List[str] = []
        if 1 <= pno <= len(self._pages_info):
            pg = self._pages_info[pno - 1]
            dpi_txt = f"{pg.dpi} DPI" if pg.has_dpi_metadata else f"~{pg.effective_dpi} DPI (assumed)"
            details.extend([
                f"Encoding: {pg.color_detail}",
                f"Dimensions: {pg.page_size_detailed}",
                f"Resolution: {dpi_txt}",
                f"Searchable OCR text: {'Embedded' if pg.has_text else 'None'}",
                f"Compressed DjVu chunk: {format_bytes(pg.raw_bytes)}",
            ])
        tip = format_tooltip(
            f"Page {pno:,} of {self._page_count:,}",
            "Click to select this page (syncs with Text tab and Output Preview). Double-click to zoom into Single Page view.",
            details=details,
        )
        return (tip, pno)

    def set_selected_page(self, page_number: int, ensure_visible: bool = True) -> None:
        if self._page_count <= 0:
            return
        p = max(1, min(self._page_count, page_number))
        if self._selected_page != p:
            self._selected_page = p
            self.viewport().update()
        if ensure_visible:
            self.scroll_to_page(p)

    def put_thumbnail(self, page_number: int, pixmap: QPixmap) -> None:
        self._pixmaps[page_number] = pixmap
        self.viewport().update()

    def _cell_metrics(self) -> Tuple[int, float, float, float]:
        vw = max(180, self.viewport().width())
        cols = 4 if vw >= 310 else (3 if vw >= 230 else 2)
        avail_w = max(80.0, vw - 2 * self._pad_x - (cols - 1) * self._gap_x)
        thumb_w = avail_w / cols
        thumb_h = thumb_w * 1.34
        row_h = thumb_h + self._label_h + self._gap_y
        return cols, thumb_w, thumb_h, row_h

    def _update_scrollbars(self) -> None:
        if self._page_count <= 0:
            self.verticalScrollBar().setRange(0, 0)
            return
        cols, _, thumb_h, row_h = self._cell_metrics()
        rows = (self._page_count + cols - 1) // cols
        total_h = int(2 * self._pad_y + rows * row_h - self._gap_y)
        vh = self.viewport().height()
        self.verticalScrollBar().setPageStep(vh)
        self.verticalScrollBar().setSingleStep(max(24, int(thumb_h / 3)))
        self.verticalScrollBar().setRange(0, max(0, total_h - vh))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_scrollbars()
        self.scroll_changed.emit()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._update_scrollbars()
        self.scroll_changed.emit()

    def visible_page_range(self) -> Tuple[int, int, int, int]:
        """Return `(first_page, last_page, target_px_w, target_px_h)` for visible cells."""
        if self._page_count <= 0:
            return (0, 0, 160, 220)
        cols, thumb_w, thumb_h, row_h = self._cell_metrics()
        scroll_y = self.verticalScrollBar().value()
        vh = self.viewport().height()

        first_row = max(0, int((scroll_y - self._pad_y) // row_h))
        last_row = max(first_row, int((scroll_y + vh + row_h) // row_h))

        first_page = max(1, first_row * cols + 1)
        last_page = min(self._page_count, (last_row + 1) * cols)
        # Render slightly sharper for crisp HiDPI display
        req_w = max(120, int(thumb_w * 1.6))
        req_h = max(160, int(thumb_h * 1.6))
        return (first_page, last_page, req_w, req_h)

    def scroll_to_page(self, page_number: int) -> None:
        if self._page_count <= 0:
            return
        cols, _, thumb_h, row_h = self._cell_metrics()
        row = (page_number - 1) // cols
        top_y = int(self._pad_y + row * row_h)
        bot_y = int(top_y + thumb_h + self._label_h)
        cur_y = self.verticalScrollBar().value()
        vh = self.viewport().height()
        if top_y < cur_y:
            self.verticalScrollBar().setValue(max(0, top_y - 8))
        elif bot_y > cur_y + vh:
            self.verticalScrollBar().setValue(bot_y - vh + 10)

    def _page_at_pos(self, pos: QPoint) -> int:
        if self._page_count <= 0:
            return 0
        cols, thumb_w, thumb_h, row_h = self._cell_metrics()
        scroll_y = self.verticalScrollBar().value()
        y_doc = pos.y() + scroll_y - self._pad_y
        x_doc = pos.x() - self._pad_x
        if y_doc < 0 or x_doc < 0:
            return 0
        row = int(y_doc // row_h)
        col = int(x_doc // (thumb_w + self._gap_x))
        if col < 0 or col >= cols:
            return 0
        # Verify click is inside cell width/height
        in_cell_x = x_doc - col * (thumb_w + self._gap_x)
        in_cell_y = y_doc - row * row_h
        if in_cell_x > thumb_w or in_cell_y > (thumb_h + self._label_h):
            return 0
        pno = row * cols + col + 1
        return pno if 1 <= pno <= self._page_count else 0

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pno = self._page_at_pos(event.position().toPoint())
            if pno > 0:
                self._selected_page = pno
                self.viewport().update()
                self.page_clicked.emit(pno)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pno = self._page_at_pos(event.position().toPoint())
            if pno > 0:
                self._selected_page = pno
                self.viewport().update()
                self.page_double_clicked.emit(pno)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(self.viewport().rect(), QColor("#FFFFFF"))

        if self._page_count <= 0:
            painter.setPen(QColor("#64748B"))
            f = QFont(self.font())
            f.setPointSize(10)
            painter.setFont(f)
            painter.drawText(
                self.viewport().rect().adjusted(20, 20, -20, -20),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._empty_message,
            )
            painter.end()
            return

        cols, thumb_w, thumb_h, row_h = self._cell_metrics()
        scroll_y = self.verticalScrollBar().value()
        vh = self.viewport().height()

        first_row = max(0, int((scroll_y - self._pad_y) // row_h))
        last_row = int((scroll_y + vh + row_h) // row_h)

        num_font = QFont(self.font())
        num_font.setPointSize(9)

        for row in range(first_row, last_row + 1):
            for col in range(cols):
                pno = row * cols + col + 1
                if pno > self._page_count:
                    break
                x = self._pad_x + col * (thumb_w + self._gap_x)
                y = self._pad_y + row * row_h - scroll_y
                card_rect = QRectF(x, y, thumb_w, thumb_h)
                is_sel = pno == self._selected_page

                # Subtle shadow/background card
                if is_sel:
                    glow = card_rect.adjusted(-2.0, -2.0, 2.0, 2.0)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor("#DBEAFE"))
                    painter.drawRoundedRect(glow, 5.0, 5.0)

                painter.setBrush(QColor("#F8FAFC"))
                painter.setPen(
                    QPen(QColor("#1967D2"), 2.0) if is_sel else QPen(QColor("#CBD5E1"), 1.0)
                )
                painter.drawRoundedRect(card_rect, 3.5, 3.5)

                pix = self._pixmaps.get(pno)
                inner = card_rect.adjusted(3.0, 3.0, -3.0, -3.0)
                if pix and not pix.isNull():
                    scaled = pix.scaled(
                        int(inner.width()),
                        int(inner.height()),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    px = inner.center().x() - scaled.width() / 2.0
                    py = inner.center().y() - scaled.height() / 2.0
                    painter.drawPixmap(int(round(px)), int(round(py)), scaled)
                else:
                    # Subtle skeleton lines while rendering
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor("#E2E8F0"))
                    line_w = inner.width() * 0.68
                    lx = inner.left() + (inner.width() - line_w) / 2.0
                    for k in range(5):
                        ly = inner.top() + inner.height() * (0.24 + k * 0.12)
                        painter.drawRoundedRect(QRectF(lx, ly, line_w, 4.0), 2.0, 2.0)

                # Page number label underneath thumbnail
                lbl_rect = QRectF(x, card_rect.bottom() + 3.0, thumb_w, self._label_h)
                num_font.setWeight(QFont.Weight.Bold if is_sel else QFont.Weight.Normal)
                painter.setFont(num_font)
                painter.setPen(QColor("#1967D2") if is_sel else QColor("#334155"))
                painter.drawText(lbl_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, str(pno))

        painter.end()


class PreviewPanel(QFrame):
    """Right-hand 'Selected File' inspector card with Pages, Bookmarks, and Text sub-tabs."""

    def __init__(
        self,
        engine: DjVuEngine,
        cache_limit: int = 160,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CardFrame")
        self.engine = engine
        self._cache_limit = max(32, cache_limit)

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)

        self._current_item: Optional[QueueItem] = None
        self._loaded_item_id: Optional[str] = None
        self._loaded_info: Optional[DjVuFileInfo] = None
        self._current_options: Optional[ConversionOptions] = None
        self._current_page: int = 1
        self._token: int = 0
        self._cancel_flag: List[bool] = [False]
        self._preview_window: Optional[OutputPreviewWindow] = None

        self._thumb_lru: OrderedDict[Tuple[str, int, int], QPixmap] = OrderedDict()
        self._pending_thumbs: Set[Tuple[str, int, int]] = set()
        self._text_cache: OrderedDict[Tuple[str, int], PageTextData] = OrderedDict()

        self._build_ui()

    def set_cache_limit(self, limit: int) -> None:
        self._cache_limit = max(32, limit)
        while len(self._thumb_lru) > self._cache_limit:
            self._thumb_lru.popitem(last=False)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Header
        lbl_section = QLabel("Selected File")
        lbl_section.setObjectName("CardTitle")
        root.addWidget(lbl_section)

        self.lbl_filename = QLabel("No file selected")
        self.lbl_filename.setObjectName("SelectedFileName")
        self.lbl_filename.setWordWrap(False)
        root.addWidget(self.lbl_filename)

        self.lbl_meta = QLabel("Add DjVu files to inspect pages, bookmarks, and text")
        self.lbl_meta.setObjectName("SubtleText")
        root.addWidget(self.lbl_meta)

        # Structured Incoming File Spec Card (shown when an inspected file is selected)
        self.spec_card = QFrame()
        self.spec_card.setObjectName("FileSpecCard")
        self.spec_card.setStyleSheet(
            "QFrame#FileSpecCard { background-color: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 6px; }"
        )
        sc_grid = QGridLayout(self.spec_card)
        sc_grid.setContentsMargins(9, 6, 9, 6)
        sc_grid.setHorizontalSpacing(12)
        sc_grid.setVerticalSpacing(4)

        def _make_spec_cell(key_text: str) -> tuple[QWidget, QLabel]:
            cell = QWidget()
            cell.setStyleSheet("background: transparent; border: none;")
            h = QHBoxLayout(cell)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            k_lbl = QLabel(f"{key_text}:")
            k_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #64748B;")
            v_lbl = QLabel("—")
            v_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600; color: #0F172A;")
            h.addWidget(k_lbl)
            h.addWidget(v_lbl, 1)
            return cell, v_lbl

        self.c_spec_size, self.lbl_spec_size = _make_spec_cell("Size")
        self.c_spec_pagesize, self.lbl_spec_pagesize = _make_spec_cell("Page Size")
        self.c_spec_color, self.lbl_spec_color = _make_spec_cell("Color")
        self.c_spec_dpi, self.lbl_spec_dpi = _make_spec_cell("DPI")
        self.c_spec_ocr, self.lbl_spec_ocr = _make_spec_cell("Text")
        self.c_spec_struct, self.lbl_spec_struct = _make_spec_cell("Info")

        sc_grid.addWidget(self.c_spec_size, 0, 0)
        sc_grid.addWidget(self.c_spec_pagesize, 0, 1)
        sc_grid.addWidget(self.c_spec_color, 1, 0)
        sc_grid.addWidget(self.c_spec_dpi, 1, 1)
        sc_grid.addWidget(self.c_spec_ocr, 2, 0)
        sc_grid.addWidget(self.c_spec_struct, 2, 1)
        sc_grid.setColumnStretch(0, 1)
        sc_grid.setColumnStretch(1, 1)

        self.spec_card.setVisible(False)
        root.addWidget(self.spec_card)

        # Sub-tabs row (Pages | Bookmarks | Text)
        tab_bar = QFrame()
        tab_bar.setStyleSheet("border-bottom: 1px solid #E2E8F0;")
        tab_row = QHBoxLayout(tab_bar)
        tab_row.setContentsMargins(0, 2, 0, 0)
        tab_row.setSpacing(6)

        self.btn_tab_pages = QPushButton("Pages (0)")
        self.btn_tab_pages.setToolTip(
            format_tooltip(
                "Pages Preview Tab",
                "Browse a virtualized 4-column thumbnail grid or switch to zoomed Single-Page view of the selected DjVu document.",
                note="Double-click any thumbnail to zoom in; press Escape or click 'Back to Thumbnails' to return.",
            )
        )
        self.btn_tab_bookmarks = QPushButton("Bookmarks (0)")
        self.btn_tab_bookmarks.setToolTip(
            format_tooltip(
                "Embedded Bookmarks (Outline) Tab",
                "Inspect and filter the hierarchical Table of Contents embedded inside the selected DjVu file.",
                note="Click a bookmark to jump to its page; double-click to switch directly to the Pages preview at that page.",
            )
        )
        self.btn_tab_text = QPushButton("Text")
        self.btn_tab_text.setToolTip(
            format_tooltip(
                "Searchable OCR Text Tab",
                "Inspect and search the embedded DjVu hidden OCR text layer (TXTz/TXTa) for the currently selected page.",
                note="Helps verify whether searchable text is present and accurate before converting to PDF or TXT.",
            )
        )
        self._subtab_buttons = [self.btn_tab_pages, self.btn_tab_bookmarks, self.btn_tab_text]

        self._tab_group = QButtonGroup(self)
        for idx, btn in enumerate(self._subtab_buttons):
            btn.setProperty("class", "SubTabBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._tab_group.addButton(btn, idx)
            tab_row.addWidget(btn)
        tab_row.addStretch(1)

        self.btn_output_preview = QPushButton("Output Preview")
        self.btn_output_preview.setCheckable(True)
        self.btn_output_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_output_preview.setToolTip(
            format_tooltip(
                "Toggle Live Output Preview Window",
                "Opens a separate resizable WYSIWYG window that runs the real conversion pipeline on the current page—showing exact compressed byte size, active codecs/DPI, zoom/pan, and optional Side-by-Side comparison against the original DjVu.",
                note="Updates live whenever you change quality presets, color/B&W settings, profiles, or pages.",
            )
        )
        self.btn_output_preview.setStyleSheet(
            "QPushButton { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; border-radius: 5px; "
            "padding: 3px 9px; font-size: 11px; font-weight: 600; margin-bottom: 4px; }"
            "QPushButton:hover { background: #E2E8F0; color: #0F172A; }"
            "QPushButton:checked { background: #1967D2; color: #FFFFFF; border-color: #1557B0; }"
        )
        self.btn_output_preview.toggled.connect(self._on_output_preview_toggled)
        tab_row.addWidget(self.btn_output_preview)

        self._tab_group.idClicked.connect(self._switch_subtab)
        root.addWidget(tab_bar)

        # Main stacked area
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # --- Sub-tab 0: Pages (Grid + Single-Page Zoom) ---
        pages_page = QWidget()
        pages_layout = QVBoxLayout(pages_page)
        pages_layout.setContentsMargins(0, 2, 0, 0)
        pages_layout.setSpacing(4)

        self.pages_mode_stack = QStackedWidget()

        # Mode 0: 4-column thumbnail grid
        grid_frame = QFrame()
        grid_frame.setStyleSheet("QFrame { border: 1px solid #E2E8F0; border-radius: 6px; background: #FFFFFF; }")
        gf_lay = QVBoxLayout(grid_frame)
        gf_lay.setContentsMargins(1, 1, 1, 1)
        self.grid_view = VirtualThumbnailGrid()
        self.grid_view.page_clicked.connect(self._on_grid_page_clicked)
        self.grid_view.page_double_clicked.connect(self._on_grid_page_double_clicked)
        self.grid_view.scroll_changed.connect(self._schedule_visible_thumbnails)
        gf_lay.addWidget(self.grid_view)
        self.pages_mode_stack.addWidget(grid_frame)

        # Mode 1: Single-page zoomable preview (with quick return bar to thumbnails)
        single_container = QWidget()
        single_lay = QVBoxLayout(single_container)
        single_lay.setContentsMargins(0, 0, 0, 0)
        single_lay.setSpacing(4)

        single_top_bar = QHBoxLayout()
        single_top_bar.setContentsMargins(0, 0, 0, 0)
        btn_back_thumbs = QPushButton("← Back to Thumbnails")
        btn_back_thumbs.setObjectName("IconNavButton")
        btn_back_thumbs.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_back_thumbs.setToolTip(
            format_tooltip(
                "Return to 4-Up Thumbnail Grid",
                "Switches the Pages preview back from Single-Page zoom to the multi-column thumbnail browser.",
                note="Shortcut: Press Escape while in Single-Page view.",
            )
        )
        btn_back_thumbs.clicked.connect(lambda: self.cmb_zoom.setCurrentIndex(0))
        single_top_bar.addWidget(btn_back_thumbs)
        single_top_bar.addStretch(1)
        single_lay.addLayout(single_top_bar)

        self.single_scroll = QScrollArea()
        self.single_scroll.setWidgetResizable(True)
        self.single_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_single_image = QLabel("Rendering page...")
        self.lbl_single_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_single_image.setStyleSheet("background: #F8FAFC; padding: 10px; color: #475569;")
        self.lbl_single_image.setToolTip(
            format_tooltip(
                "Original DjVu Single-Page Preview",
                "Displays the rendered source DjVu page at the selected zoom level. Use Output Preview to inspect the converted output with active codecs and cleanup applied.",
            )
        )
        self.single_scroll.setWidget(self.lbl_single_image)
        single_lay.addWidget(self.single_scroll, 1)
        self.pages_mode_stack.addWidget(single_container)

        pages_layout.addWidget(self.pages_mode_stack, 1)
        self.stack.addWidget(pages_page)

        # --- Sub-tab 1: Bookmarks ---
        bm_page = QWidget()
        bm_layout = QVBoxLayout(bm_page)
        bm_layout.setContentsMargins(0, 4, 0, 0)
        bm_layout.setSpacing(6)

        bm_tools = QHBoxLayout()
        bm_tools.setSpacing(6)
        self.txt_bm_filter = QLineEdit()
        self.txt_bm_filter.setPlaceholderText("Filter bookmarks...")
        self.txt_bm_filter.setToolTip(
            format_tooltip(
                "Filter Embedded Bookmarks",
                "Type any chapter title or page number to live-filter the DjVu bookmark tree (matching branches expand automatically).",
            )
        )
        self.txt_bm_filter.textChanged.connect(self._filter_bookmarks)
        bm_tools.addWidget(self.txt_bm_filter, 1)

        btn_expand = QPushButton("Expand")
        btn_expand.setObjectName("IconNavButton")
        btn_expand.setToolTip(
            format_tooltip(
                "Expand All Bookmarks",
                "Expands every chapter and sub-section node in the embedded DjVu bookmark tree.",
            )
        )
        btn_expand.clicked.connect(lambda: self.tree_bookmarks.expandAll())
        bm_tools.addWidget(btn_expand)

        btn_collapse = QPushButton("Collapse")
        btn_collapse.setObjectName("IconNavButton")
        btn_collapse.setToolTip(
            format_tooltip(
                "Collapse All Bookmarks",
                "Collapses all nested bookmark sub-sections back to top-level chapters.",
            )
        )
        btn_collapse.clicked.connect(lambda: self.tree_bookmarks.collapseAll())
        bm_tools.addWidget(btn_collapse)
        bm_layout.addLayout(bm_tools)

        self.bm_stack = QStackedWidget()
        self.tree_bookmarks = QTreeWidget()
        self.tree_bookmarks.setHeaderLabels(["Bookmark", "Page"])
        bm_hdr_item = self.tree_bookmarks.headerItem()
        if bm_hdr_item is not None:
            bm_hdr_item.setToolTip(
                0,
                format_tooltip(
                    "Bookmark Title",
                    "Embedded DjVu outline entry title. Click to select its target page; double-click to jump straight to the Pages preview.",
                ),
            )
            bm_hdr_item.setToolTip(
                1,
                format_tooltip(
                    "Target Physical Page",
                    "1-based physical page number inside the source DjVu document that this bookmark jumps to.",
                ),
            )
        bm_hdr = self.tree_bookmarks.header()
        bm_hdr.setStretchLastSection(False)
        bm_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        bm_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.tree_bookmarks.setColumnWidth(0, 290)
        self.tree_bookmarks.setColumnWidth(1, 68)
        bm_hdr.sectionHandleDoubleClicked.connect(self.tree_bookmarks.resizeColumnToContents)
        self.tree_bookmarks.itemClicked.connect(self._on_bookmark_clicked)
        self.tree_bookmarks.itemDoubleClicked.connect(self._on_bookmark_double_clicked)
        self.bm_stack.addWidget(self.tree_bookmarks)

        self.lbl_bm_empty = QLabel("No embedded bookmarks found in this DjVu file.")
        self.lbl_bm_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_bm_empty.setWordWrap(True)
        self.lbl_bm_empty.setStyleSheet(
            "background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 6px; color: #64748B; padding: 24px;"
        )
        self.bm_stack.addWidget(self.lbl_bm_empty)
        bm_layout.addWidget(self.bm_stack, 1)
        self.stack.addWidget(bm_page)

        # --- Sub-tab 2: Searchable Text ---
        txt_page = QWidget()
        txt_layout = QVBoxLayout(txt_page)
        txt_layout.setContentsMargins(0, 4, 0, 0)
        txt_layout.setSpacing(6)

        txt_top = QHBoxLayout()
        txt_top.setSpacing(6)
        self.lbl_text_badge = QLabel("No file selected")
        self.lbl_text_badge.setStyleSheet(
            "font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 9px; "
            "background: #F1F5F9; color: #475569;"
        )
        self.lbl_text_badge.setToolTip(
            format_tooltip(
                "Embedded OCR Text Coverage",
                "Reports how many pages in the selected DjVu file contain embedded hidden text chunks (TXTz/TXTa) that can be carried into the output PDF or extracted as .txt.",
            )
        )
        txt_top.addWidget(self.lbl_text_badge)
        txt_top.addStretch(1)

        self.txt_search_page = QLineEdit()
        self.txt_search_page.setPlaceholderText("Find on page...")
        self.txt_search_page.setMaximumWidth(165)
        self.txt_search_page.setToolTip(
            format_tooltip(
                "Find Text on Current Page",
                "Highlights all occurrences of your search query inside the extracted OCR text of the currently selected page.",
            )
        )
        self.txt_search_page.textChanged.connect(self._highlight_page_text)
        txt_top.addWidget(self.txt_search_page)
        txt_layout.addLayout(txt_top)

        self.edit_page_text = QTextEdit()
        self.edit_page_text.setReadOnly(True)
        self.edit_page_text.setPlaceholderText("No searchable text on this page.")
        self.edit_page_text.setToolTip(
            format_tooltip(
                "Extracted Page Text (Read-Only)",
                "Shows the raw searchable OCR text embedded in the currently selected DjVu page. Select and copy text here to verify OCR quality.",
            )
        )
        txt_layout.addWidget(self.edit_page_text, 1)
        self.stack.addWidget(txt_page)

        # Selected Page Live Metadata Strip
        self.lbl_page_specs = QLabel("")
        self.lbl_page_specs.setStyleSheet(
            "font-size: 11px; color: #475569; background: #F8FAFC; border: 1px solid #E2E8F0; "
            "border-radius: 5px; padding: 3px 8px;"
        )
        self.lbl_page_specs.setVisible(False)
        root.addWidget(self.lbl_page_specs)

        # Bottom Navigation & Zoom Bar (matches mockup: [<]  Page 1 of 540  [>]   [Fit v])
        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(0, 4, 0, 0)
        nav_row.setSpacing(8)

        self.btn_prev_page = QPushButton("‹")
        self.btn_prev_page.setObjectName("IconNavButton")
        self.btn_prev_page.setFixedWidth(30)
        self.btn_prev_page.setToolTip(
            format_tooltip(
                "Previous Page",
                "Step backward by one page in the preview grid, single-page view, text viewer, and open Output Preview window.",
            )
        )
        self.btn_prev_page.clicked.connect(lambda: self.step_page(-1))
        nav_row.addWidget(self.btn_prev_page)

        nav_row.addStretch(1)
        self.lbl_page_indicator = QLabel("Page 0 of 0")
        self.lbl_page_indicator.setStyleSheet("font-size: 12px; color: #334155; font-weight: 500;")
        self.lbl_page_indicator.setToolTip(
            format_tooltip(
                "Current Preview Page Indicator",
                "Shows the active 1-based page number and total page count of the selected DjVu document.",
            )
        )
        nav_row.addWidget(self.lbl_page_indicator)
        nav_row.addStretch(1)

        self.btn_next_page = QPushButton("›")
        self.btn_next_page.setObjectName("IconNavButton")
        self.btn_next_page.setFixedWidth(30)
        self.btn_next_page.setToolTip(
            format_tooltip(
                "Next Page",
                "Advance forward by one page in the preview grid, single-page view, text viewer, and open Output Preview window.",
            )
        )
        self.btn_next_page.clicked.connect(lambda: self.step_page(1))
        nav_row.addWidget(self.btn_next_page)

        nav_row.addSpacing(8)
        self.cmb_zoom = QComboBox()
        self.cmb_zoom.addItems(["Thumbnails", "Single Page", "100%", "150%", "200%"])
        self.cmb_zoom.setFixedWidth(112)
        self.cmb_zoom.setToolTip(
            format_tooltip(
                "Preview Display & Zoom Mode",
                "Switch between the 4-up Page Thumbnail Grid and zoomed Single-Page inspection of the source DjVu.",
                note="Open the dropdown to choose Thumbnails, Fit Single Page, 100%, 150%, or 200%.",
            )
        )
        set_combo_item_tooltips_by_text(
            self.cmb_zoom,
            {
                "Thumbnails": format_tooltip(
                    "4-Up Thumbnail Grid",
                    "Displays a fast virtualized grid of page thumbnails so you can browse long documents quickly.",
                ),
                "Single Page": format_tooltip(
                    "Single Page (Fit to Panel)",
                    "Fits the entire selected DjVu page neatly inside the preview pane.",
                ),
                "100%": format_tooltip(
                    "100% Zoom",
                    "Renders the selected source page at ~850×1150 px nominal reading scale with scrollbars.",
                ),
                "150%": format_tooltip(
                    "150% Zoom",
                    "Enlarges the selected source page to 1.5× for inspecting fine text, subscripts, and scan grain.",
                ),
                "200%": format_tooltip(
                    "200% Zoom",
                    "Renders high-magnification 2× detail of the selected source page.",
                ),
            },
        )
        self.cmb_zoom.currentIndexChanged.connect(self._on_zoom_mode_changed)
        nav_row.addWidget(self.cmb_zoom)

        root.addLayout(nav_row)

        self._switch_subtab(0)
        self._update_nav_controls()

    def _switch_subtab(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._subtab_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if idx == 0:
            self._refresh_current_page_visual()
        elif idx == 2:
            self._load_current_page_text()

    def set_queue_item(self, item: Optional[QueueItem], options: ConversionOptions) -> None:
        """Display a selected QueueItem (or clear when None)."""
        self._current_item = item
        self._current_options = options

        if item is None:
            self._loaded_item_id = None
            self._loaded_info = None
            self._cancel_pending()
            self.lbl_filename.setText("No file selected")
            self.lbl_filename.setToolTip("")
            self.lbl_meta.setText("Add DjVu files to inspect pages, bookmarks, and text")
            self.lbl_meta.setVisible(True)
            self.spec_card.setVisible(False)
            self.btn_tab_pages.setText("Pages (0)")
            self.btn_tab_bookmarks.setText("Bookmarks (0)")
            self.btn_tab_text.setText("Text")
            self.grid_view.set_document(0)
            self.lbl_single_image.setPixmap(QPixmap())
            self.lbl_single_image.setText("No page to display.")
            self.tree_bookmarks.clear()
            self.lbl_bm_empty.setText("No embedded bookmarks found in this DjVu file.")
            self.bm_stack.setCurrentIndex(1)
            self.edit_page_text.clear()
            self.edit_page_text.setPlaceholderText("No searchable text on this page.")
            self._set_neutral_text_badge("No file selected")
            self._current_page = 1
            self._update_nav_controls()
            self._sync_preview_window_context()
            return

        self.lbl_filename.setText(item.filename)
        self.lbl_filename.setToolTip(str(item.source_path))

        info = item.info
        if info is None:
            self._loaded_item_id = None
            self._loaded_info = None
            self._cancel_pending()
            self._current_page = 1
            self.lbl_meta.setText("Inspecting DjVu structure...")
            self.lbl_meta.setVisible(True)
            self.spec_card.setVisible(False)
            self.btn_tab_pages.setText("Pages (…)")
            self.btn_tab_bookmarks.setText("Bookmarks (…)")
            self.grid_view.set_document(0, empty_message="Inspecting DjVu structure...")
            self.lbl_single_image.setPixmap(QPixmap())
            self.lbl_single_image.setText("Inspecting DjVu structure...")
            self.tree_bookmarks.clear()
            self.lbl_bm_empty.setText("Inspecting DjVu structure...")
            self.bm_stack.setCurrentIndex(1)
            self.edit_page_text.clear()
            self.edit_page_text.setPlaceholderText("Inspecting DjVu structure...")
            self._set_neutral_text_badge("Inspecting...")
            self._update_nav_controls()
            self._sync_preview_window_context()
            return

        already_loaded = (
            self._loaded_item_id == item.id
            and self._loaded_info is info
        )
        self._loaded_item_id = item.id
        self._loaded_info = info

        self.refresh_metadata_only(options)

        if not already_loaded:
            self._cancel_pending()
            self._current_page = 1
            empty_msg = (
                f"Unable to preview pages: {info.inspect_error}"
                if info.inspect_error
                else "This DjVu file contains no pages."
            )
            self.grid_view.set_document(
                info.page_count,
                initial_page=1,
                empty_message=empty_msg,
                pages_info=info.pages,
            )
            self.lbl_bm_empty.setText(
                f"Unable to read bookmarks: {info.inspect_error}"
                if info.inspect_error
                else "No embedded bookmarks found in this DjVu file."
            )
            self._populate_bookmarks(info)
            self.edit_page_text.clear()
            self._update_text_badge(info)
            self._update_nav_controls()
            self._refresh_current_page_visual()
            if self.stack.currentIndex() == 2:
                self._load_current_page_text()
            self._sync_preview_window_context()

    def refresh_metadata_only(self, options: ConversionOptions) -> None:
        """Refresh estimated output size, incoming file spec card, and live Output Preview window when options change."""
        self._current_options = options
        item = self._current_item
        if item is None or item.info is None:
            return
        info = item.info
        if info.inspect_error or info.page_count <= 0:
            self.lbl_meta.setText(info.inspect_error or "Empty or unreadable DjVu file")
            self.lbl_meta.setVisible(True)
            self.spec_card.setVisible(False)
        else:
            self.lbl_meta.setVisible(False)
            self.spec_card.setVisible(True)

            out_bytes, is_exact = item.effective_output_bytes(options)
            fmt_ext = options.profile.output_format.value.upper()
            src_str = format_bytes(info.file_size_bytes)
            out_str = format_bytes(out_bytes)
            approx_prefix = "" if is_exact else "~"
            self.lbl_spec_size.setText(f"{src_str} → {approx_prefix}{out_str} {fmt_ext}")
            kind_lbl = f"Actual {fmt_ext} output" if is_exact else f"Estimated {fmt_ext} output"
            size_tip = (
                f"Incoming DjVu size: {src_str} ({info.file_size_bytes:,} bytes)\n"
                f"{kind_lbl}: {out_str} ({out_bytes:,} bytes)"
            )
            self.lbl_spec_size.setToolTip(size_tip)
            self.c_spec_size.setToolTip(size_tip)

            prof = options.profile
            if prof.page_size_mode != PageSizeMode.NATIVE:
                out_ps = prof.page_size_mode.value.upper().replace("_", " ")
                self.lbl_spec_pagesize.setText(f"{info.page_size_compact} → {out_ps}")
                ps_tip = (
                    f"Source page size: {info.page_size_detailed}\nOutput override: {prof.page_size_mode.label}"
                )
            else:
                self.lbl_spec_pagesize.setText(info.page_size_compact)
                ps_tip = info.page_size_detailed
            self.lbl_spec_pagesize.setToolTip(ps_tip)
            self.c_spec_pagesize.setToolTip(ps_tip)

            self.lbl_spec_color.setText(info.color_compact)
            self.lbl_spec_color.setToolTip(info.color_detailed)
            self.c_spec_color.setToolTip(info.color_detailed)

            rep_page, _ = info._dominant_page_sample()
            px_part = f" ({rep_page.width}×{rep_page.height})" if rep_page else ""
            if prof.resolution_mode == ResolutionMode.TARGET_DPI:
                self.lbl_spec_dpi.setText(f"{info.dpi_compact} → {prof.target_dpi} DPI")
                dpi_tip = (
                    f"Source resolution: {info.dpi_detailed}{px_part}\nTarget output override: {prof.target_dpi} DPI"
                )
            elif prof.resolution_mode == ResolutionMode.SCALE_PERCENT:
                self.lbl_spec_dpi.setText(f"{info.dpi_compact} ({prof.resolution_scale_pct}%)")
                dpi_tip = (
                    f"Source resolution: {info.dpi_detailed}{px_part}\nOutput scale override: {prof.resolution_scale_pct}%"
                )
            else:
                self.lbl_spec_dpi.setText(f"{info.dpi_compact}{px_part}")
                dpi_tip = info.dpi_detailed
            self.lbl_spec_dpi.setToolTip(dpi_tip)
            self.c_spec_dpi.setToolTip(dpi_tip)

            if info.has_searchable_text:
                self.lbl_spec_ocr.setText(f"OCR {info.text_page_count:,}/{info.page_count:,} pp")
                ocr_tip = (
                    f"Embedded searchable text layer on {info.text_page_count:,} of {info.page_count:,} page(s)"
                )
            else:
                self.lbl_spec_ocr.setText("No OCR layer")
                ocr_tip = "No embedded TXTz/TXTa text chunks in source DjVu"
            self.lbl_spec_ocr.setToolTip(ocr_tip)
            self.c_spec_ocr.setToolTip(ocr_tip)

            container_lbl = "Indirect" if info.is_indirect else "Bundled"
            if item.has_override and item.profile_override is not None:
                self.lbl_spec_struct.setText(f"Override: {item.profile_override.name}")
                self.lbl_spec_struct.setStyleSheet("font-size: 11.5px; font-weight: 600; color: #1D4ED8;")
                struct_tip = (
                    f"Per-file profile override active: {item.profile_override.name}\n"
                    f"Source container: {container_lbl} DjVu ({info.bookmark_count:,} bookmarks)"
                )
            else:
                self.lbl_spec_struct.setText(f"{info.page_count:,} pp • {container_lbl}")
                self.lbl_spec_struct.setStyleSheet("font-size: 11.5px; font-weight: 600; color: #0F172A;")
                struct_tip = (
                    f"{info.page_count:,} pages • {container_lbl} DjVu container • {info.bookmark_count:,} bookmarks"
                )
            self.lbl_spec_struct.setToolTip(struct_tip)
            self.c_spec_struct.setToolTip(struct_tip)

        self.btn_tab_pages.setText(f"Pages ({info.page_count:,})")
        self.btn_tab_bookmarks.setText(f"Bookmarks ({info.bookmark_count:,})")
        self._update_nav_controls()
        if self._preview_window is not None and self._preview_window.isVisible():
            self._preview_window.refresh_options(options)

    def _ensure_preview_window(self) -> OutputPreviewWindow:
        if self._preview_window is None:
            top_win = self.window()
            icon = top_win.windowIcon() if top_win is not None else None
            self._preview_window = OutputPreviewWindow(self.engine, window_icon=icon)
            self._preview_window.page_changed.connect(self._on_preview_window_page_changed)
            self._preview_window.window_closed.connect(self._on_preview_window_closed)
        return self._preview_window

    def _sync_preview_window_context(self) -> None:
        if self._preview_window is not None and self._preview_window.isVisible():
            self._preview_window.set_context(
                self._current_item, self._current_page, self._current_options
            )

    def open_output_preview(self) -> None:
        """Open (or raise) the live Output Preview window for the currently loaded queue item."""
        if not self.btn_output_preview.isChecked():
            self.btn_output_preview.setChecked(True)
        else:
            self._on_output_preview_toggled(True)

    def _on_output_preview_toggled(self, checked: bool) -> None:
        if checked:
            win = self._ensure_preview_window()
            win.set_context(self._current_item, self._current_page, self._current_options)
            win.show()
            win.raise_()
            win.activateWindow()
        else:
            if self._preview_window is not None and self._preview_window.isVisible():
                self._preview_window.close()

    def _on_preview_window_page_changed(self, page_num: int) -> None:
        self.set_current_page(page_num)

    def _on_preview_window_closed(self) -> None:
        if self.btn_output_preview.isChecked():
            self.btn_output_preview.blockSignals(True)
            self.btn_output_preview.setChecked(False)
            self.btn_output_preview.blockSignals(False)

    def close_preview_window(self) -> None:
        """Close the detached Output Preview window when the main application exits."""
        if self._preview_window is not None:
            self._preview_window.close()

    def _cancel_pending(self) -> None:
        self._cancel_flag[0] = True
        self._cancel_flag = [False]
        self._token += 1
        self._pending_thumbs.clear()

    def _populate_bookmarks(self, info: DjVuFileInfo) -> None:
        self.tree_bookmarks.clear()
        if not info.bookmarks:
            self.bm_stack.setCurrentIndex(1)
            return

        self.bm_stack.setCurrentIndex(0)

        def add_nodes(nodes: List[BookmarkNode], parent_item: QTreeWidgetItem | None) -> None:
            for node in nodes:
                row = QTreeWidgetItem([node.title, f"p. {node.page}"])
                row.setData(0, Qt.ItemDataRole.UserRole, node.page)
                row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                row.setForeground(1, QColor("#475569"))
                bm_tip = format_tooltip(
                    node.title,
                    f"Jumps to physical Page {node.page:,} of {info.page_count:,}.",
                    note="Click to select this page; double-click to switch to Pages preview.",
                )
                row.setToolTip(0, bm_tip)
                row.setToolTip(1, bm_tip)
                if parent_item is None:
                    self.tree_bookmarks.addTopLevelItem(row)
                else:
                    parent_item.addChild(row)
                if node.children:
                    add_nodes(node.children, row)

        add_nodes(info.bookmarks, None)
        self.tree_bookmarks.expandToDepth(1)
        if self.txt_bm_filter.text().strip():
            self._filter_bookmarks(self.txt_bm_filter.text())

    def _filter_bookmarks(self, query: str) -> None:
        q = query.strip().lower()

        def match_item(item: QTreeWidgetItem) -> bool:
            own = (not q) or (q in item.text(0).lower()) or (q in item.text(1).lower())
            any_child = False
            for i in range(item.childCount()):
                if match_item(item.child(i)):
                    any_child = True
            visible = own or any_child
            item.setHidden(not visible)
            if q and any_child:
                item.setExpanded(True)
            return visible

        for i in range(self.tree_bookmarks.topLevelItemCount()):
            match_item(self.tree_bookmarks.topLevelItem(i))

    def _set_neutral_text_badge(self, text: str) -> None:
        self.lbl_text_badge.setText(text)
        self.lbl_text_badge.setStyleSheet(
            "font-size: 11px; font-weight: 600; padding: 3px 9px; border-radius: 9px; "
            "background: #F1F5F9; color: #475569;"
        )

    def _update_text_badge(self, info: DjVuFileInfo) -> None:
        if info.has_searchable_text:
            self.lbl_text_badge.setText(
                f"Searchable text on {info.text_page_count:,} of {info.page_count:,} page(s)"
            )
            self.lbl_text_badge.setStyleSheet(
                "font-size: 11px; font-weight: 600; padding: 3px 9px; border-radius: 9px; "
                "background: #DCFCE7; color: #15803D;"
            )
        else:
            self._set_neutral_text_badge("No embedded searchable text in source")

    def _on_grid_page_clicked(self, page_num: int) -> None:
        self._current_page = page_num
        self._update_nav_controls()
        if self.stack.currentIndex() == 2:
            self._load_current_page_text()
        if self._preview_window is not None and self._preview_window.isVisible():
            self._preview_window.set_page(page_num)

    def _on_grid_page_double_clicked(self, page_num: int) -> None:
        self._current_page = page_num
        # Switch zoom dropdown from 'Thumbnails' (grid) to 'Single Page'
        if self.cmb_zoom.currentIndex() == 0:
            self.cmb_zoom.setCurrentIndex(1)
        self._update_nav_controls()
        if self._preview_window is not None and self._preview_window.isVisible():
            self._preview_window.set_page(page_num)

    def _on_bookmark_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        p = int(item.data(0, Qt.ItemDataRole.UserRole) or 1)
        self.set_current_page(p)

    def _on_bookmark_double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        p = int(item.data(0, Qt.ItemDataRole.UserRole) or 1)
        self.set_current_page(p)
        self._switch_subtab(0)

    def step_page(self, delta: int) -> None:
        if self._current_item is None or self._current_item.info is None:
            return
        total = self._current_item.info.page_count
        if total <= 0:
            return
        self.set_current_page(max(1, min(total, self._current_page + delta)))

    def set_current_page(self, page_num: int) -> None:
        if self._current_item is None or self._current_item.info is None:
            return
        total = self._current_item.info.page_count
        if total <= 0:
            return
        self._current_page = max(1, min(total, page_num))
        self.grid_view.set_selected_page(self._current_page, ensure_visible=True)
        self._update_nav_controls()
        if self.stack.currentIndex() == 0:
            self._refresh_current_page_visual()
        elif self.stack.currentIndex() == 2:
            self._load_current_page_text()
        if self._preview_window is not None and self._preview_window.isVisible():
            self._preview_window.set_page(self._current_page)

    def _update_nav_controls(self) -> None:
        info = self._current_item.info if self._current_item else None
        total = info.page_count if info else 0
        if total <= 0 or info is None:
            self.lbl_page_indicator.setText("Page 0 of 0")
            self.lbl_page_specs.setVisible(False)
            self.btn_prev_page.setEnabled(False)
            self.btn_next_page.setEnabled(False)
            return
        self.lbl_page_indicator.setText(f"Page {self._current_page:,} of {total:,}")
        self.btn_prev_page.setEnabled(self._current_page > 1)
        self.btn_next_page.setEnabled(self._current_page < total)

        if 1 <= self._current_page <= len(info.pages):
            pg = info.pages[self._current_page - 1]
            self.lbl_page_specs.setText(f"Page {self._current_page:,}:  {pg.page_spec_summary}")
            self.lbl_page_specs.setToolTip(
                f"Page {self._current_page:,} of {total:,}\n"
                f"Encoding: {pg.color_detail}\n"
                f"Dimensions: {pg.page_size_detailed}\n"
                f"Compressed chunk size: {format_bytes(pg.raw_bytes)}"
            )
            self.lbl_page_specs.setVisible(True)
        else:
            self.lbl_page_specs.setVisible(False)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self.cmb_zoom.currentIndex() > 0:
            self.cmb_zoom.setCurrentIndex(0)
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_zoom_mode_changed(self, idx: int) -> None:
        if idx == 0:
            self.pages_mode_stack.setCurrentIndex(0)
            self.grid_view.set_selected_page(self._current_page, ensure_visible=True)
            self._schedule_visible_thumbnails()
        else:
            self.pages_mode_stack.setCurrentIndex(1)
            self._render_single_page_zoom()

    def _refresh_current_page_visual(self) -> None:
        if self.cmb_zoom.currentIndex() == 0:
            self.pages_mode_stack.setCurrentIndex(0)
            self._schedule_visible_thumbnails()
        else:
            self.pages_mode_stack.setCurrentIndex(1)
            self._render_single_page_zoom()

    def _schedule_visible_thumbnails(self) -> None:
        item = self._current_item
        if item is None or item.info is None or item.info.page_count <= 0:
            return
        if self.cmb_zoom.currentIndex() != 0:
            return

        first_p, last_p, req_w, req_h = self.grid_view.visible_page_range()
        if first_p <= 0 or last_p <= 0:
            return

        path_str = str(item.source_path)
        bucket_w = 220  # Canonical thumbnail cache width bucket

        for pno in range(first_p, min(item.info.page_count, last_p + 4) + 1):
            key = (path_str, pno, bucket_w)
            cached = self._thumb_lru.get(key)
            if cached is not None:
                self._thumb_lru.move_to_end(key)
                self.grid_view.put_thumbnail(pno, cached)
                continue
            if key in self._pending_thumbs:
                continue

            self._pending_thumbs.add(key)
            worker = ThumbnailRenderWorker(
                engine=self.engine,
                djvu_path=item.source_path,
                page_number=pno,
                max_width=bucket_w,
                max_height=int(bucket_w * 1.38),
                token=self._token,
                cancel_flag=self._cancel_flag,
            )
            worker.signals.rendered.connect(self._on_thumbnail_rendered)
            worker.signals.failed.connect(self._on_thumbnail_failed)
            self._pool.start(worker)

    def _render_single_page_zoom(self) -> None:
        item = self._current_item
        if item is None or item.info is None or item.info.page_count <= 0:
            self.lbl_single_image.setPixmap(QPixmap())
            self.lbl_single_image.setText("No page to display.")
            return

        mode_txt = self.cmb_zoom.currentText()
        vp_w = max(320, self.single_scroll.viewport().width() - 28)
        vp_h = max(380, self.single_scroll.viewport().height() - 28)

        if mode_txt == "Single Page":
            req_w, req_h = vp_w, vp_h
        elif mode_txt == "100%":
            req_w, req_h = 850, 1150
        elif mode_txt == "150%":
            req_w, req_h = 1275, 1725
        else:  # 200%
            req_w, req_h = 1700, 2300

        path_str = str(item.source_path)
        pno = self._current_page

        key = (path_str, pno, req_w)
        cached = self._thumb_lru.get(key)
        if cached is not None:
            self._thumb_lru.move_to_end(key)
            self.lbl_single_image.setText("")
            self.lbl_single_image.setPixmap(cached)
            return

        self.lbl_single_image.setPixmap(QPixmap())
        self.lbl_single_image.setText(f"Rendering Page {pno}…")
        if key in self._pending_thumbs:
            return

        self._pending_thumbs.add(key)
        worker = ThumbnailRenderWorker(
            engine=self.engine,
            djvu_path=item.source_path,
            page_number=pno,
            max_width=req_w,
            max_height=req_h,
            token=self._token,
            cancel_flag=self._cancel_flag,
        )
        worker.signals.rendered.connect(self._on_thumbnail_rendered)
        worker.signals.failed.connect(self._on_thumbnail_failed)
        self._pool.start(worker)

    def _on_thumbnail_rendered(
        self, path_str: str, page_number: int, max_w: int, qimage: QImage, token: int
    ) -> None:
        key = (path_str, page_number, max_w)
        self._pending_thumbs.discard(key)
        pix = QPixmap.fromImage(qimage)
        self._thumb_lru[key] = pix
        while len(self._thumb_lru) > self._cache_limit:
            self._thumb_lru.popitem(last=False)

        if token != self._token or self._current_item is None:
            return
        if str(self._current_item.source_path) != path_str:
            return

        if max_w == 220:
            self.grid_view.put_thumbnail(page_number, pix)
        elif self.cmb_zoom.currentIndex() > 0 and page_number == self._current_page:
            self.lbl_single_image.setText("")
            self.lbl_single_image.setPixmap(pix)

    def _on_thumbnail_failed(self, path_str: str, page_number: int, err: str, token: int) -> None:
        for k in list(self._pending_thumbs):
            if k[0] == path_str and k[1] == page_number:
                self._pending_thumbs.discard(k)
        if token == self._token and self.cmb_zoom.currentIndex() > 0 and page_number == self._current_page:
            self.lbl_single_image.setText(f"Could not render page {page_number}:\n{err}")

    def _load_current_page_text(self) -> None:
        item = self._current_item
        if item is None or item.info is None or item.info.page_count <= 0:
            self.edit_page_text.clear()
            return

        info = item.info
        if not info.has_searchable_text:
            self.edit_page_text.setPlainText("")
            self.edit_page_text.setPlaceholderText(
                "This DjVu file does not contain an embedded searchable text layer (TXTz/TXTa)."
            )
            return

        key = (str(item.source_path), self._current_page)
        cached = self._text_cache.get(key)
        if cached is not None:
            self._text_cache.move_to_end(key)
            self._display_page_text(cached)
            return

        self.edit_page_text.setPlainText("")
        self.edit_page_text.setPlaceholderText(f"Extracting text for page {self._current_page}…")
        worker = PageTextWorker(
            engine=self.engine,
            djvu_path=item.source_path,
            page_number=self._current_page,
            token=self._token,
        )
        worker.signals.extracted.connect(self._on_page_text_extracted)
        worker.signals.failed.connect(self._on_page_text_failed)
        self._pool.start(worker)

    def _on_page_text_extracted(
        self, path_str: str, page_number: int, pdata: PageTextData, token: int
    ) -> None:
        key = (path_str, page_number)
        self._text_cache[key] = pdata
        while len(self._text_cache) > 120:
            self._text_cache.popitem(last=False)

        if token != self._token or self._current_item is None:
            return
        if str(self._current_item.source_path) == path_str and page_number == self._current_page:
            self._display_page_text(pdata)

    def _on_page_text_failed(self, _path_str: str, page_number: int, err: str, token: int) -> None:
        if token == self._token and page_number == self._current_page:
            self.edit_page_text.setPlaceholderText(f"Could not extract text for page {page_number}: {err}")

    def _display_page_text(self, pdata: PageTextData) -> None:
        if pdata.plain_text.strip():
            self.edit_page_text.setPlainText(pdata.plain_text)
        else:
            self.edit_page_text.setPlainText("")
            self.edit_page_text.setPlaceholderText(
                f"Page {pdata.page_number} contains no searchable text (image-only or blank page)."
            )
        if self.txt_search_page.text().strip():
            self._highlight_page_text(self.txt_search_page.text())

    def _highlight_page_text(self, query: str) -> None:
        selections = []
        q = query.strip()
        if q and self.edit_page_text.toPlainText():
            doc = self.edit_page_text.document()
            cursor = QTextCursor(doc)
            fmt = QTextCharFormat()
            fmt.setBackground(QColor("#FEF08A"))
            fmt.setForeground(QColor("#0F172A"))
            while True:
                cursor = doc.find(q, cursor)
                if cursor.isNull():
                    break
                sel = QTextEdit.ExtraSelection()
                sel.cursor = cursor
                sel.format = fmt
                selections.append(sel)
        self.edit_page_text.setExtraSelections(selections)
