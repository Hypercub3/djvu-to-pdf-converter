"""Right-hand 'Selected File' inspector panel: virtualized 4-up page grid, single-page zoom, bookmarks, and text."""

from __future__ import annotations

from collections import OrderedDict
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QThreadPool, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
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
    PageTextData,
    QueueItem,
    estimate_pdf_size_bytes,
    format_bytes,
)
from .workers import OutputPreviewWorker, PageTextWorker, ThumbnailRenderWorker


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
    ) -> None:
        self._page_count = max(0, page_count)
        self._selected_page = max(1, min(max(1, page_count), initial_page))
        self._empty_message = empty_message if empty_message is not None else self.DEFAULT_EMPTY_MESSAGE
        self._pixmaps.clear()
        self._update_scrollbars()
        self.verticalScrollBar().setValue(0)
        self.viewport().update()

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
        self._preview_token: int = 0
        self._output_preview_enabled: bool = False
        self._cancel_flag: List[bool] = [False]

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

        # Sub-tabs row (Pages | Bookmarks | Text)
        tab_bar = QFrame()
        tab_bar.setStyleSheet("border-bottom: 1px solid #E2E8F0;")
        tab_row = QHBoxLayout(tab_bar)
        tab_row.setContentsMargins(0, 2, 0, 0)
        tab_row.setSpacing(6)

        self.btn_tab_pages = QPushButton("Pages (0)")
        self.btn_tab_bookmarks = QPushButton("Bookmarks (0)")
        self.btn_tab_text = QPushButton("Text")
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
            "Preview the actual converted output (color mode, 1-bit B&W, compression, margins, and page size in KB)"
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

        self.lbl_output_preview_bar = QLabel("")
        self.lbl_output_preview_bar.setStyleSheet(
            "font-size: 11px; font-weight: 600; color: #1E3A8A; background: #EEF4FC; "
            "border: 1px solid #C8DDF8; border-radius: 5px; padding: 4px 8px;"
        )
        self.lbl_output_preview_bar.setVisible(False)
        pages_layout.addWidget(self.lbl_output_preview_bar)

        self.pages_mode_stack = QStackedWidget()

        # Mode 0: 4-column thumbnail grid (matches mockup 'Fit' view)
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

        # Mode 1: Single-page zoomable preview
        self.single_scroll = QScrollArea()
        self.single_scroll.setWidgetResizable(True)
        self.single_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_single_image = QLabel("Rendering page...")
        self.lbl_single_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_single_image.setStyleSheet("background: #F8FAFC; padding: 10px; color: #475569;")
        self.single_scroll.setWidget(self.lbl_single_image)
        self.pages_mode_stack.addWidget(self.single_scroll)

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
        self.txt_bm_filter.textChanged.connect(self._filter_bookmarks)
        bm_tools.addWidget(self.txt_bm_filter, 1)

        btn_expand = QPushButton("Expand")
        btn_expand.setObjectName("IconNavButton")
        btn_expand.clicked.connect(lambda: self.tree_bookmarks.expandAll())
        bm_tools.addWidget(btn_expand)

        btn_collapse = QPushButton("Collapse")
        btn_collapse.setObjectName("IconNavButton")
        btn_collapse.clicked.connect(lambda: self.tree_bookmarks.collapseAll())
        bm_tools.addWidget(btn_collapse)
        bm_layout.addLayout(bm_tools)

        self.bm_stack = QStackedWidget()
        self.tree_bookmarks = QTreeWidget()
        self.tree_bookmarks.setHeaderLabels(["Bookmark", "Page"])
        self.tree_bookmarks.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree_bookmarks.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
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
        txt_top.addWidget(self.lbl_text_badge)
        txt_top.addStretch(1)

        self.txt_search_page = QLineEdit()
        self.txt_search_page.setPlaceholderText("Find on page...")
        self.txt_search_page.setMaximumWidth(165)
        self.txt_search_page.textChanged.connect(self._highlight_page_text)
        txt_top.addWidget(self.txt_search_page)
        txt_layout.addLayout(txt_top)

        self.edit_page_text = QTextEdit()
        self.edit_page_text.setReadOnly(True)
        self.edit_page_text.setPlaceholderText("No searchable text on this page.")
        txt_layout.addWidget(self.edit_page_text, 1)
        self.stack.addWidget(txt_page)

        # Bottom Navigation & Zoom Bar (matches mockup: [<]  Page 1 of 540  [>]   [Fit v])
        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(0, 4, 0, 0)
        nav_row.setSpacing(8)

        self.btn_prev_page = QPushButton("‹")
        self.btn_prev_page.setObjectName("IconNavButton")
        self.btn_prev_page.setFixedWidth(30)
        self.btn_prev_page.setToolTip("Previous page")
        self.btn_prev_page.clicked.connect(lambda: self.step_page(-1))
        nav_row.addWidget(self.btn_prev_page)

        nav_row.addStretch(1)
        self.lbl_page_indicator = QLabel("Page 0 of 0")
        self.lbl_page_indicator.setStyleSheet("font-size: 12px; color: #334155; font-weight: 500;")
        nav_row.addWidget(self.lbl_page_indicator)
        nav_row.addStretch(1)

        self.btn_next_page = QPushButton("›")
        self.btn_next_page.setObjectName("IconNavButton")
        self.btn_next_page.setFixedWidth(30)
        self.btn_next_page.setToolTip("Next page")
        self.btn_next_page.clicked.connect(lambda: self.step_page(1))
        nav_row.addWidget(self.btn_next_page)

        nav_row.addSpacing(8)
        self.cmb_zoom = QComboBox()
        self.cmb_zoom.addItems(["Fit", "Single Page", "100%", "150%", "200%"])
        self.cmb_zoom.setFixedWidth(104)
        self.cmb_zoom.setToolTip("Switch between 4-up Thumbnail Grid ('Fit') and Single-Page Zoom")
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
            self.btn_tab_pages.setText("Pages (0)")
            self.btn_tab_bookmarks.setText("Bookmarks (0)")
            self.btn_tab_text.setText("Text")
            self.grid_view.set_document(0)
            self.lbl_single_image.setPixmap(QPixmap())
            self.lbl_single_image.setText("No page to display.")
            self.lbl_output_preview_bar.setText("")
            self.tree_bookmarks.clear()
            self.lbl_bm_empty.setText("No embedded bookmarks found in this DjVu file.")
            self.bm_stack.setCurrentIndex(1)
            self.edit_page_text.clear()
            self.edit_page_text.setPlaceholderText("No searchable text on this page.")
            self._set_neutral_text_badge("No file selected")
            self._current_page = 1
            self._update_nav_controls()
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
            self.btn_tab_pages.setText("Pages (…)")
            self.btn_tab_bookmarks.setText("Bookmarks (…)")
            self.grid_view.set_document(0, empty_message="Inspecting DjVu structure...")
            self.lbl_single_image.setPixmap(QPixmap())
            self.lbl_single_image.setText("Inspecting DjVu structure...")
            self.lbl_output_preview_bar.setText("")
            self.tree_bookmarks.clear()
            self.lbl_bm_empty.setText("Inspecting DjVu structure...")
            self.bm_stack.setCurrentIndex(1)
            self.edit_page_text.clear()
            self.edit_page_text.setPlaceholderText("Inspecting DjVu structure...")
            self._set_neutral_text_badge("Inspecting...")
            self._update_nav_controls()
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
            self.grid_view.set_document(info.page_count, initial_page=1, empty_message=empty_msg)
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

    def refresh_metadata_only(self, options: ConversionOptions) -> None:
        """Refresh estimated output size, encoding metadata, and live Output Preview when options change."""
        self._current_options = options
        item = self._current_item
        if item is None or item.info is None:
            return
        info = item.info
        est = estimate_pdf_size_bytes(info, options)
        fmt_ext = options.profile.output_format.value.upper()
        meta = f"Pages: {info.page_count:,}   |   Est. {fmt_ext} size: {format_bytes(est)}"
        if info.page_count > 0:
            meta += f"   •   {info.encoding_summary}"
        if item.has_override and item.profile_override is not None:
            meta += f"   •   Override: {item.profile_override.name}"
        self.lbl_meta.setText(meta)
        self.btn_tab_pages.setText(f"Pages ({info.page_count:,})")
        self.btn_tab_bookmarks.setText(f"Bookmarks ({info.bookmark_count:,})")
        if self._output_preview_enabled and self.stack.currentIndex() == 0:
            self._render_single_page_zoom()

    def _on_output_preview_toggled(self, checked: bool) -> None:
        self._output_preview_enabled = checked
        self.lbl_output_preview_bar.setVisible(checked)
        if checked:
            if self.stack.currentIndex() != 0:
                self._switch_subtab(0)
            if self.cmb_zoom.currentIndex() == 0:
                self.cmb_zoom.setCurrentIndex(1)
            else:
                self._render_single_page_zoom()
        else:
            self._refresh_current_page_visual()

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

    def _on_grid_page_double_clicked(self, page_num: int) -> None:
        self._current_page = page_num
        # Switch zoom dropdown from 'Fit' (grid) to 'Single Page'
        if self.cmb_zoom.currentIndex() == 0:
            self.cmb_zoom.setCurrentIndex(1)
        self._update_nav_controls()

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

    def _update_nav_controls(self) -> None:
        info = self._current_item.info if self._current_item else None
        total = info.page_count if info else 0
        if total <= 0:
            self.lbl_page_indicator.setText("Page 0 of 0")
            self.btn_prev_page.setEnabled(False)
            self.btn_next_page.setEnabled(False)
            return
        self.lbl_page_indicator.setText(f"Page {self._current_page:,} of {total:,}")
        self.btn_prev_page.setEnabled(self._current_page > 1)
        self.btn_next_page.setEnabled(self._current_page < total)

    def _on_zoom_mode_changed(self, idx: int) -> None:
        if idx == 0:
            if self._output_preview_enabled:
                self.btn_output_preview.blockSignals(True)
                self.btn_output_preview.setChecked(False)
                self.btn_output_preview.blockSignals(False)
                self._output_preview_enabled = False
                self.lbl_output_preview_bar.setVisible(False)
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

        if self._output_preview_enabled and self._current_options is not None:
            self._preview_token += 1
            ptok = self._preview_token
            self.lbl_output_preview_bar.setVisible(True)
            self.lbl_output_preview_bar.setText(f"Rendering Output Preview for Page {pno}…")
            self.lbl_single_image.setPixmap(QPixmap())
            self.lbl_single_image.setText(f"Rendering live output preview for Page {pno}…")
            max_disp = max(req_w, req_h)
            worker = OutputPreviewWorker(
                engine=self.engine,
                info=item.info,
                page_number=pno,
                options=self._current_options,
                max_display_px=min(1500, max(500, max_disp)),
                token=ptok,
                cancel_flag=self._cancel_flag,
            )
            worker.signals.rendered.connect(self._on_output_preview_rendered)
            worker.signals.failed.connect(self._on_output_preview_failed)
            self._pool.start(worker)
            return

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

    def _on_output_preview_rendered(
        self, path_str: str, page_number: int, qimage: QImage, byte_len: int, tag: str, token: int
    ) -> None:
        if token != self._preview_token or not self._output_preview_enabled or self._current_item is None:
            return
        if str(self._current_item.source_path) != path_str or page_number != self._current_page:
            return
        pix = QPixmap.fromImage(qimage)
        if self.cmb_zoom.currentText() == "Single Page":
            vp_w = max(280, self.single_scroll.viewport().width() - 28)
            vp_h = max(320, self.single_scroll.viewport().height() - 28)
            if pix.width() > vp_w or pix.height() > vp_h:
                pix = pix.scaled(
                    vp_w,
                    vp_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        self.lbl_single_image.setText("")
        self.lbl_single_image.setPixmap(pix)
        self.lbl_output_preview_bar.setText(
            f"Live Output Preview (Page {page_number})  •  Exact size: {format_bytes(byte_len)}  •  {tag}"
        )

    def _on_output_preview_failed(self, path_str: str, page_number: int, err: str, token: int) -> None:
        if token != self._preview_token or not self._output_preview_enabled:
            return
        self.lbl_output_preview_bar.setText(f"Output Preview error on Page {page_number}")
        self.lbl_single_image.setText(f"Could not render output preview for page {page_number}:\n{err}")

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
