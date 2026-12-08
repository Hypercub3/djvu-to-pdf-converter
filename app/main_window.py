"""Main window for the DjVu to PDF Batch Converter desktop application."""

from __future__ import annotations

import csv
import ctypes
import os
import subprocess
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QItemSelectionModel, QThreadPool, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSplitter,
    QSplitterHandle,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .customize_dialog import OutputCustomizationDialog
from .delegates import (
    ROLE_CHECKED,
    ROLE_IS_RESULTS_TABLE,
    ROLE_PRESERVED,
    ROLE_PROGRESS,
    ROLE_STATUS,
    CheckboxCellDelegate,
    CheckableHeaderView,
    PillBadgeDelegate,
    StatusIconDelegate,
)
from .djvu_engine import DjVuEngine
from .models import (
    AppSettings,
    ColorMode,
    ConversionOptions,
    ConversionResult,
    DjVuFileInfo,
    MrcMode,
    OutputFormat,
    OutputProfile,
    PageSizeMode,
    PreservedState,
    QualityPreset,
    QueueItem,
    QueueStatus,
    ResolutionMode,
    estimate_pdf_size_bytes,
    format_bytes,
    format_duration,
)
from .pdf_compression import find_jbig2_exe
from .preview_panel import PreviewPanel
from .profiles import DEFAULT_PROFILE_ID, ProfileManager
from .settings_panel import SettingsPanel
from .settings_store import load_app_settings, save_app_settings
from .tooltip_texts import (
    COLOR_MODE_TOOLTIPS,
    OUTPUT_FORMAT_TOOLTIPS,
    PAGE_SIZE_TOOLTIPS,
    QUALITY_PRESET_TOOLTIPS,
    QUICK_DPI_TOOLTIPS,
    describe_dynamic_dpi_tooltip,
    describe_profile_tooltip,
)
from .tooltips import (
    format_tooltip,
    set_action_tooltip,
    set_combo_item_tooltips,
    set_menu_tooltip,
    set_paired_tooltip,
)
from .workers import BatchConversionWorker, FileInspectorWorker


def _normalize_win_path(path: Path) -> str:
    """Return a clean Win32 path with native backslashes and standard DOS/UNC form when < 260 chars."""
    raw = os.path.normpath(os.path.abspath(str(path)))
    if raw.startswith("\\\\?\\UNC\\"):
        stripped = "\\\\" + raw[8:]
        if len(stripped) < 260:
            return stripped
    elif raw.startswith("\\\\?\\"):
        stripped = raw[4:]
        if len(stripped) < 260:
            return stripped
    return raw


def create_app_icon() -> QIcon:
    """Generate a clean vector window icon ('DjVu -> PDF') in memory."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#1967D2"))
    p.drawRoundedRect(4, 4, 56, 56, 13, 13)
    p.setPen(QColor("#FFFFFF"))
    f = QFont("Segoe UI", 14, QFont.Weight.Bold)
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "PDF")
    p.end()
    return QIcon(pix)


class _CollapsibleSplitterHandle(QSplitterHandle):
    """Splitter partition handle with a subtle grip indicator that collapses/restores on double-click."""

    double_clicked = Signal()

    def __init__(self, orientation: Qt.Orientation, parent: QSplitter) -> None:
        super().__init__(orientation, parent)
        self._hovered: bool = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setToolTip(
            format_tooltip(
                "Resize or Toggle Selected File Panel",
                "Drag left or right to adjust how much horizontal space is given to the conversion queue versus the Selected File preview inspector.",
                note="Double-click this divider handle to collapse or restore the Selected File panel.",
            )
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        h = self.height()

        if self._hovered:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#E2E8F0"))
            p.drawRoundedRect(2, 4, max(2, w - 4), max(8, h - 8), 3.0, 3.0)

        # Subtle centered grip pill
        pill_w = 4
        pill_h = min(42, max(18, h // 12))
        px = (w - pill_w) // 2
        py = (h - pill_h) // 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#1967D2") if self._hovered else QColor("#CBD5E1"))
        p.drawRoundedRect(px, py, pill_w, pill_h, 2.0, 2.0)
        p.end()


class _CollapsibleSplitter(QSplitter):
    """Horizontal QSplitter whose partition handle emits `handle_double_clicked` on double-click."""

    handle_double_clicked = Signal()

    def createHandle(self) -> QSplitterHandle:
        handle = _CollapsibleSplitterHandle(self.orientation(), self)
        handle.double_clicked.connect(self.handle_double_clicked.emit)
        return handle
class MainWindow(QMainWindow):
    """Primary desktop window coordinating the Queue, Options, Preview Inspector, and Results."""

    DEFAULT_QUEUE_COL_WIDTHS = (34, 340, 56, 98, 138, 54, 82, 134)
    DEFAULT_RESULTS_COL_WIDTHS = (320, 145, 105, 145, 160, 420)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("DjVu to PDF Converter")
        self.setWindowIcon(create_app_icon())
        self.resize(1380, 900)
        self.setMinimumSize(1080, 740)
        self.setAcceptDrops(True)

        self.settings: AppSettings = load_app_settings()
        self.profile_manager = ProfileManager(self.settings.custom_profiles)
        if self.settings.active_profile_data:
            self.active_profile: OutputProfile = OutputProfile.from_dict(self.settings.active_profile_data)
        else:
            found = self.profile_manager.get_by_id(self.settings.active_profile_id)
            self.active_profile = found if found is not None else self.profile_manager.get_default_profile()
        self.engine = DjVuEngine(self.settings.djvulibre_dir, self.active_profile.jbig2_path)
        self._syncing_profile_ui: bool = False

        self.items: List[QueueItem] = []
        self._item_by_id: Dict[str, QueueItem] = {}
        self._copied_override_profile: Optional[OutputProfile] = None
        self._saved_h_splitter_sizes: List[int] = [885, 455]

        self._inspect_pool = QThreadPool(self)
        self._inspect_pool.setMaxThreadCount(3)

        self._batch_worker: Optional[BatchConversionWorker] = None
        self._active_batch_total: int = 0
        self._active_batch_done: int = 0
        self._active_batch_current_idx: int = 0
        self._last_eta_seconds: float = -1.0

        # Spinner animation timer for active rows
        self._anim_angle: int = 0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(80)
        self._anim_timer.timeout.connect(self._tick_spinner)

        self._build_ui()
        self._populate_quick_profile_combo(select_id=self.active_profile.id)
        self._apply_active_profile_to_main_controls()
        self._refresh_engine_warning()
        self._refresh_all_summaries()

    def _get_anim_angle(self) -> int:
        return self._anim_angle

    def _tick_spinner(self) -> None:
        self._anim_angle = (self._anim_angle + 28) % 360
        self.tbl_queue.viewport().update()
        self.tbl_results.viewport().update()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("RootCentral")
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # --- Top Navigation Bar (Batch Convert | Results | Settings) ---
        top_bar = QFrame()
        top_bar.setObjectName("TopNavBar")
        top_lay = QHBoxLayout(top_bar)
        top_lay.setContentsMargins(16, 0, 16, 0)
        top_lay.setSpacing(6)

        self.btn_nav_batch = QPushButton("Batch Convert")
        self.btn_nav_batch.setToolTip(
            format_tooltip(
                "Batch Convert Workspace",
                "Manage your DjVu conversion queue, choose output profiles and quality options, preview pages/bookmarks/text, and run batch conversions.",
                note="Drag and drop .djvu/.djv files or entire folders anywhere onto this window to add them.",
            )
        )
        self.btn_nav_results = QPushButton("Results")
        self.btn_nav_results.setToolTip(
            format_tooltip(
                "Conversion Results & Audit Log",
                "View completed, failed, and queued conversion results—including final PDF sizes, searchable text preservation, bookmark preservation, and detailed conversion notes.",
                note="Double-click any completed row to open the generated file, or export the full batch log as CSV.",
            )
        )
        self.btn_nav_settings = QPushButton("Settings")
        self.btn_nav_settings.setToolTip(
            format_tooltip(
                "Application Settings",
                "Configure the DjVuLibre engine folder, default output destination, existing-file conflict policy, parallel worker threads, and thumbnail preview cache size.",
            )
        )
        self._nav_buttons = [self.btn_nav_batch, self.btn_nav_results, self.btn_nav_settings]
        self._nav_group = QButtonGroup(self)

        for idx, btn in enumerate(self._nav_buttons):
            btn.setProperty("class", "TopNavTab")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._nav_group.addButton(btn, idx)
            top_lay.addWidget(btn)

        top_lay.addStretch(1)

        self.btn_engine_alert = QPushButton("⚠ DjVuLibre Not Found — Configure in Settings")
        self.btn_engine_alert.setStyleSheet(
            "background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; "
            "border-radius: 5px; padding: 4px 10px; font-size: 12px; font-weight: 600;"
        )
        self.btn_engine_alert.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_engine_alert.setToolTip(
            format_tooltip(
                "DjVuLibre Engine Missing",
                "DjVuLibre's ddjvu, djvused, and djvudump command-line utilities could not be detected on this system.",
                note="Click to open Settings and browse to your DjVuLibre installation folder or run Auto-Detect.",
            )
        )
        self.btn_engine_alert.clicked.connect(lambda: self._switch_top_tab(2))
        self.btn_engine_alert.setVisible(False)
        top_lay.addWidget(self.btn_engine_alert)

        self.btn_toggle_preview = QPushButton("Hide Selected File »")
        self.btn_toggle_preview.setObjectName("IconNavButton")
        self.btn_toggle_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_preview.setToolTip(
            format_tooltip(
                "Toggle Selected File Preview Panel",
                "Collapse or expand the right-hand Selected File inspector (4-up page thumbnails, bookmarks tree, searchable text view, and Output Preview launcher).",
                note="You can also double-click the vertical splitter handle between the queue and preview panel.",
            )
        )
        self.btn_toggle_preview.clicked.connect(self._toggle_preview_panel)
        top_lay.addWidget(self.btn_toggle_preview)

        self._nav_group.idClicked.connect(self._switch_top_tab)
        root_layout.addWidget(top_bar)

        # --- Main Stacked Pages ---
        self.main_stack = QStackedWidget()
        root_layout.addWidget(self.main_stack, 1)

        # Page 0: Batch Convert Workspace (Full Vertical Height)
        batch_page = QWidget()
        batch_lay = QVBoxLayout(batch_page)
        batch_lay.setContentsMargins(14, 12, 14, 12)
        batch_lay.setSpacing(10)

        # Horizontal Split: Left (Queue + Conversion Options) | Right (Selected File Preview)
        self.h_splitter = _CollapsibleSplitter(Qt.Orientation.Horizontal)
        self.h_splitter.setHandleWidth(11)
        self.h_splitter.handle_double_clicked.connect(self._toggle_preview_panel)

        left_col = QWidget()
        left_lay = QVBoxLayout(left_col)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(10)

        left_lay.addWidget(self._build_queue_card(), 1)
        left_lay.addWidget(self._build_options_card(), 0)

        self.h_splitter.addWidget(left_col)

        self.preview_panel = PreviewPanel(
            engine=self.engine,
            cache_limit=self.settings.thumbnail_cache_size,
        )
        self.h_splitter.addWidget(self.preview_panel)
        self.h_splitter.setCollapsible(0, False)
        self.h_splitter.setCollapsible(1, True)
        self.h_splitter.setStretchFactor(0, 65)
        self.h_splitter.setStretchFactor(1, 35)
        self.h_splitter.setSizes([885, 455])
        self.h_splitter.splitterMoved.connect(self._on_h_splitter_moved)

        batch_lay.addWidget(self.h_splitter, 1)
        self.main_stack.addWidget(batch_page)

        # Page 1: Dedicated Full-Height Results Tab
        results_page = QWidget()
        results_lay = QVBoxLayout(results_page)
        results_lay.setContentsMargins(14, 12, 14, 12)
        results_lay.setSpacing(0)
        results_lay.addWidget(self._build_results_card(), 1)
        self.main_stack.addWidget(results_page)

        # Page 2: Settings Tab
        self.settings_panel = SettingsPanel(self.engine, self.settings)
        self.settings_panel.settings_changed.connect(self._on_settings_updated)
        self.main_stack.addWidget(self.settings_panel)

        self._switch_top_tab(0)

    def _build_queue_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("CardFrame")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(9)

        # Toolbar buttons
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.btn_add_files = QPushButton("Add Files...")
        self.btn_add_files.setObjectName("PrimaryButton")
        self.btn_add_files.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_files.setToolTip(
            format_tooltip(
                "Add DjVu Files to Queue",
                "Open a file picker to add one or more .djvu or .djv documents to the conversion queue.",
                details=[
                    "Auto-inspection: Newly added files are inspected automatically in the background for page count, physical size, color layers, DPI, bookmarks, and OCR text.",
                    "Deduplication: Files already present in the queue are skipped automatically.",
                ],
                note="Disabled while a batch conversion is actively running.",
            )
        )
        self.btn_add_files.clicked.connect(self.prompt_add_files)
        toolbar.addWidget(self.btn_add_files)

        self.btn_add_folder = QPushButton("Add Folder...")
        self.btn_add_folder.setObjectName("SecondaryButton")
        self.btn_add_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_folder.setToolTip(
            format_tooltip(
                "Add Folder Recursively",
                "Select a folder to recursively scan all subfolders and enqueue every .djvu and .djv document found inside.",
                details=[
                    "Folder mirroring: Records the chosen root folder so 'Mirror subfolder hierarchy' in Customize → Format & Naming can preserve your folder tree in the output folder.",
                ],
                note="Disabled while a batch conversion is actively running.",
            )
        )
        self.btn_add_folder.clicked.connect(self.prompt_add_folder)
        toolbar.addWidget(self.btn_add_folder)

        self.btn_remove = QPushButton("Remove")
        self.btn_remove.setObjectName("SecondaryButton")
        self.btn_remove.setEnabled(False)
        self.btn_remove.setToolTip(
            format_tooltip(
                "Remove Selected Files from Queue",
                "Removes the currently highlighted row(s) from the conversion queue and Results table.",
                details=[
                    "Safe action: Only removes items from the queue list—original DjVu files on disk are never deleted.",
                ],
                note="Shortcut: Delete key while the queue table has focus. Enabled when at least one row is selected and idle.",
            )
        )
        self.btn_remove.clicked.connect(self.remove_selected_items)
        toolbar.addWidget(self.btn_remove)

        self.btn_clear = QPushButton("Clear All")
        self.btn_clear.setObjectName("SecondaryButton")
        self.btn_clear.setEnabled(False)
        self.btn_clear.setToolTip(
            format_tooltip(
                "Clear Entire Conversion Queue",
                "Removes all files from the queue and clears the Results table and preview pane.",
                details=[
                    "Safe action: Original DjVu files and any already-converted output PDFs on disk remain untouched.",
                ],
                note="Enabled when the queue is non-empty and no conversion is running.",
            )
        )
        self.btn_clear.clicked.connect(self.clear_all_items)
        toolbar.addWidget(self.btn_clear)

        toolbar.addStretch(1)

        lbl_drop_hint = QLabel("Drag & drop .djvu files or folders here")
        lbl_drop_hint.setObjectName("SubtleText")
        lbl_drop_hint.setToolTip(
            format_tooltip(
                "Drag & Drop Import",
                "Drop .djvu/.djv files or folders from Windows File Explorer anywhere onto this window to add them to the queue.",
                note="Dropped folders are scanned recursively for DjVu files.",
            )
        )
        toolbar.addWidget(lbl_drop_hint)

        lay.addLayout(toolbar)

        # Queue Table (8 columns with combined Status + inline active progress)
        self.tbl_queue = QTableWidget(0, 8)
        self.tbl_queue.setHorizontalHeaderLabels(
            ["", "File (DjVu)", "Pages", "Page Size", "Color", "DPI", "Est. Size", "Status"]
        )
        queue_header_tips = [
            format_tooltip(
                "Select / Deselect All Files",
                "Toggle inclusion of every file in the queue for batch conversion.",
                note="Click to check all or uncheck all rows. Only checked files are processed when clicking Convert.",
            ),
            format_tooltip(
                "File (DjVu) Column",
                "Source DjVu filename and any active per-file profile or page-range override tag shown in brackets.",
                note="Right-click any row for per-file conversion, profile overrides, quick settings, ordering, and Explorer shortcuts. Right-click header to resize columns.",
            ),
            format_tooltip(
                "Pages Column",
                "Total number of pages detected in the source DjVu document.",
                note="Double-click the column divider or right-click this header to auto-fit column width.",
            ),
            format_tooltip(
                "Page Size Column",
                "Dominant physical page dimensions of the source DjVu (computed from pixels ÷ DPI). An asterisk (*) marks documents with mixed page sizes.",
                note="Hover an individual cell for exact inch/millimeter/pixel measurements.",
            ),
            format_tooltip(
                "Color / Layers Column",
                "Detected DjVu page encoding and color layers: 1-bit B&W (JB2), Grayscale, Color, or compound multi-layer MRC.",
                note="Hover an individual cell for the full per-page layer breakdown.",
            ),
            format_tooltip(
                "DPI Column",
                "Source scan resolution in dots per inch (median or min–max range; '~' indicates assumed 300 DPI when metadata is absent).",
            ),
            format_tooltip(
                "Estimated / Actual Output Size",
                "Predicted output size ('~') based on inspected DjVu layers and active options, or exact size after conversion completes.",
                note="Updates live as you switch profiles, quality presets, color modes, or resolution settings.",
            ),
            format_tooltip(
                "Conversion Status & Progress",
                "Shows each file's current queue state (Inspecting, Queued, live progress bar while Converting, Paused, Completed, Stopped, Skipped, or Failed).",
            ),
        ]
        for col_i, tip_txt in enumerate(queue_header_tips):
            h_item = self.tbl_queue.horizontalHeaderItem(col_i)
            if h_item is not None:
                h_item.setToolTip(tip_txt)
        self.tbl_queue.setToolTip(
            format_tooltip(
                "Batch Conversion Queue",
                "Lists all queued DjVu documents with inspected page count, dimensions, color layers, DPI, estimated output size, and conversion status.",
                details=[
                    "Add files: Click 'Add Files...', 'Add Folder...', or drag and drop .djvu files/folders here.",
                    "Multi-select: Ctrl+Click or Shift+Click rows, then right-click for bulk overrides or removal.",
                    "Per-file menu: Right-click any row to convert immediately, assign a profile, set a page range, or open Output Preview.",
                ],
            )
        )
        self.queue_header = CheckableHeaderView(self.tbl_queue)
        self.tbl_queue.setHorizontalHeader(self.queue_header)
        self.queue_header.toggle_all_requested.connect(self._toggle_all_checked)

        hdr = self.tbl_queue.horizontalHeader()
        hdr.setMinimumSectionSize(34)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.tbl_queue.setColumnWidth(0, self.DEFAULT_QUEUE_COL_WIDTHS[0])
        for col_idx in range(1, 8):
            hdr.setSectionResizeMode(col_idx, QHeaderView.ResizeMode.Interactive)
            self.tbl_queue.setColumnWidth(col_idx, self.DEFAULT_QUEUE_COL_WIDTHS[col_idx])
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for right_col in (2, 5, 6):
            hi = self.tbl_queue.horizontalHeaderItem(right_col)
            if hi is not None:
                hi.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hdr.sectionHandleDoubleClicked.connect(
            lambda col: self._auto_fit_table_column(self.tbl_queue, col, min_col=1)
        )
        hdr.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hdr.customContextMenuRequested.connect(
            lambda pos: self._show_header_resize_menu(
                self.tbl_queue, pos, self.DEFAULT_QUEUE_COL_WIDTHS, min_col=1
            )
        )

        self.tbl_queue.verticalHeader().setVisible(False)
        self.tbl_queue.verticalHeader().setDefaultSectionSize(34)
        self.tbl_queue.setWordWrap(False)
        self.tbl_queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tbl_queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_queue.setShowGrid(False)
        self.tbl_queue.setAlternatingRowColors(False)
        self.tbl_queue.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tbl_queue.customContextMenuRequested.connect(self._show_queue_context_menu)

        self.del_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.tbl_queue)
        self.del_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.del_shortcut.activated.connect(self.remove_selected_items)

        self.chk_delegate = CheckboxCellDelegate(self.tbl_queue)
        self.chk_delegate.toggled.connect(self._on_row_checkbox_toggled)
        self.tbl_queue.setItemDelegateForColumn(0, self.chk_delegate)

        self.queue_status_delegate = StatusIconDelegate(self.tbl_queue, anim_provider=self._get_anim_angle)
        self.tbl_queue.setItemDelegateForColumn(7, self.queue_status_delegate)

        self.tbl_queue.itemSelectionChanged.connect(self._on_queue_selection_changed)
        lay.addWidget(self.tbl_queue, 1)

        # Queue Footer Summary Row
        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        self.lbl_queue_totals = QLabel("0 files • 0 pages • Est. total size: 0 B")
        self.lbl_queue_totals.setObjectName("SubtleText")
        self.lbl_queue_totals.setToolTip(
            format_tooltip(
                "Checked Batch Totals",
                "Aggregate count of checked valid files, total pages, combined source DjVu size, and estimated (or actual completed) total output size.",
                note="Updates live whenever you check/uncheck files or change profiles and conversion options.",
            )
        )
        footer.addWidget(self.lbl_queue_totals)

        footer.addStretch(1)

        self.lbl_queue_eta = QLabel("Ready")
        self.lbl_queue_eta.setObjectName("SubtleText")
        self.lbl_queue_eta.setToolTip(
            format_tooltip(
                "Batch Status & Time Remaining",
                "Displays current batch conversion progress, active file index, pause/stop state, and estimated remaining duration.",
            )
        )
        footer.addWidget(self.lbl_queue_eta)
        lay.addLayout(footer)

        return card

    def _build_options_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("CardFrame")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(8)

        # Header + Bulk Profile Selector Bar
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        lbl_title = QLabel("Conversion Options")
        lbl_title.setObjectName("CardTitle")
        hdr_row.addWidget(lbl_title)

        hdr_row.addStretch(1)

        lbl_prof = QLabel("Profile:")
        lbl_prof.setStyleSheet("font-weight: 600; color: #334155; font-size: 12px;")
        hdr_row.addWidget(lbl_prof)

        self.cmb_quick_profile = QComboBox()
        self.cmb_quick_profile.setMinimumWidth(215)
        set_paired_tooltip(
            format_tooltip(
                "Active Output Profile",
                "Switch all output format, quality preset, color/B&W mode, compression codecs, page layout, PDF standard, and naming settings in bulk.",
                details=[
                    "Built-in profiles: Ready-to-use presets for Default, E-Ink B&W, Mask Only, Grayscale, Archival PDF/A-2b, Legacy PDF 1.4, Tablet Reader, Ultra Compact, CBZ, and TIFF.",
                    "Custom profiles: Any custom presets you save in 'Customize...' appear below the separator.",
                    "Per-file exceptions: Files with per-file overrides keep their own override until cleared.",
                ],
                note="Open the dropdown and hover over any profile to read its full configuration.",
            ),
            lbl_prof,
            self.cmb_quick_profile,
        )
        self.cmb_quick_profile.currentIndexChanged.connect(self._on_quick_profile_changed)
        hdr_row.addWidget(self.cmb_quick_profile)

        self.btn_customize_output = QPushButton("Customize...")
        self.btn_customize_output.setObjectName("SecondaryButton")
        self.btn_customize_output.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_customize_output.setToolTip(
            format_tooltip(
                "Customize Output Format & Profiles",
                "Opens the full 5-tab customization dialog to fine-tune every conversion parameter and manage saved custom profiles.",
                details=[
                    "Color & Cleanup: Color mode, B&W binarization, MRC layers, paper whitening, contrast/gamma, despeckle, dark-mode invert.",
                    "Compression & Codecs: Target DPI/Scale %, layer DPI caps, JPEG/JP2/JBIG2 tuning, max PDF MB cap.",
                    "Page Layout & Split: Standard/custom paper sizes, margins, auto-crop, trim whitespace, deskew, spread splitting, page ranges, and multi-file splitting.",
                    "PDF, Metadata & Security: PDF 1.5+/1.4/PDF/A-2b, Fast Web View, initial view, Roman page labels, metadata, and AES-256 encryption.",
                    "Format & Naming: PDF, TIFF, CBZ, or TXT export, filename templates, and subfolder mirroring.",
                ],
            )
        )
        self.btn_customize_output.clicked.connect(self._open_customize_dialog)
        hdr_row.addWidget(self.btn_customize_output)

        self.btn_reset_default_profile = QPushButton("Reset Default")
        self.btn_reset_default_profile.setObjectName("IconNavButton")
        self.btn_reset_default_profile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_default_profile.setToolTip(
            format_tooltip(
                "Reset to Factory Default Profile",
                "Immediately restores all global conversion options to the built-in Default profile (Match source quality, Auto color, 3-layer MRC, preserve bookmarks & text, native page size, modern PDF 1.5+).",
                note="Does not delete your saved custom profiles or remove per-file overrides already assigned in the queue.",
            )
        )
        self.btn_reset_default_profile.clicked.connect(self._restore_default_profile)
        hdr_row.addWidget(self.btn_reset_default_profile)

        lay.addLayout(hdr_row)

        # Active Customizations Summary Strip (shown when non-default customizations are active)
        self.lbl_active_custom_tags = QLabel("")
        self.lbl_active_custom_tags.setStyleSheet(
            "font-size: 11px; font-weight: 600; color: #1E40AF; background: #EFF6FF; "
            "border: 1px solid #BFDBFE; border-radius: 5px; padding: 3px 9px;"
        )
        self.lbl_active_custom_tags.setWordWrap(True)
        self.lbl_active_custom_tags.setVisible(False)
        self.lbl_active_custom_tags.setToolTip(
            format_tooltip(
                "Active Profile & Customizations Summary",
                "Highlights every non-default setting currently active in your global conversion profile.",
                note="Click 'Customize...' to inspect or modify these settings, or 'Reset Default' to return to standard defaults.",
            )
        )
        lay.addWidget(self.lbl_active_custom_tags)

        # 3-Column Options Layout: Preserve Checkboxes | Output Quality Radios | Quick Overrides & Impact
        cols = QHBoxLayout()
        cols.setSpacing(14)

        # Col 1: Preserve existing bookmarks & text
        col_preserve = QVBoxLayout()
        col_preserve.setSpacing(8)
        lbl_pres_hdr = QLabel("Content Preservation")
        lbl_pres_hdr.setStyleSheet("font-weight: 600; color: #0F172A;")
        lbl_pres_hdr.setToolTip(
            format_tooltip(
                "Content Preservation Options",
                "Controls whether non-visual structural layers embedded inside source DjVu files (clickable outline bookmarks and hidden OCR text) are carried over into output PDFs.",
            )
        )
        col_preserve.addWidget(lbl_pres_hdr)

        self.chk_preserve_bookmarks = QCheckBox("Preserve bookmarks (if available)")
        self.chk_preserve_bookmarks.setToolTip(
            format_tooltip(
                "Preserve Embedded Bookmarks (Table of Contents)",
                "Transfers the DjVu document's hierarchical outline/bookmarks (NAVM chunk) into native clickable PDF bookmarks.",
                details=[
                    "Page remapping: Automatically remaps bookmark targets when custom page ranges, spread splitting, or PDF volume splitting are used.",
                    "If none in source: Gracefully skipped and reported as 'None in source' in Results.",
                ],
                note="Applies to PDF output; ignored for TIFF, CBZ, and Plain Text formats.",
            )
        )
        self.chk_preserve_bookmarks.setChecked(True)
        self.chk_preserve_bookmarks.toggled.connect(self._on_main_control_changed)
        col_preserve.addWidget(self.chk_preserve_bookmarks)

        self.chk_preserve_text = QCheckBox("Preserve searchable text (if available)")
        self.chk_preserve_text.setToolTip(
            format_tooltip(
                "Preserve Embedded Searchable OCR Text",
                "Embeds each DjVu page's hidden text layer (TXTz/TXTa chunks) as an invisible, accurately aligned PDF text layer for Ctrl+F searching and copy/paste.",
                details=[
                    "Zero font bloat: Uses a compact dynamically synthesized glyphless TrueType font (~1 KB) supporting full BMP Unicode scripts, math symbols, and accents.",
                    "Geometry sync: Automatically transforms word coordinates if page size normalization, cropping, or margins are applied.",
                ],
                note="Does not perform new OCR on image-only DjVu files that have no embedded text layer.",
            )
        )
        self.chk_preserve_text.setChecked(True)
        self.chk_preserve_text.toggled.connect(self._on_main_control_changed)
        col_preserve.addWidget(self.chk_preserve_text)
        col_preserve.addStretch(1)
        cols.addLayout(col_preserve, 3)

        # Col 2: Output Quality Radio Group
        col_quality = QVBoxLayout()
        col_quality.setSpacing(2)

        q_hdr = QHBoxLayout()
        q_hdr.setSpacing(5)
        lbl_q = QLabel("Output Quality")
        lbl_q.setStyleSheet("font-weight: 600; color: #0F172A;")
        q_hdr.addWidget(lbl_q)

        lbl_q_info = QLabel("ⓘ")
        lbl_q_info.setStyleSheet("color: #64748B; font-size: 13px;")
        quality_overview_tip = format_tooltip(
            "Output Quality Presets Overview",
            "Controls resolution caps, MRC layer compression, paper cleanup, and continuous-tone quality across converted pages.",
            details=[
                "Match source: Lossless 1-bit CCITT G4 / lossless JBIG2 at native DPI; falls back to High on IW44/MRC pages.",
                "High: Native resolution with 3-layer MRC, JPEG Q=90 / JPX, and lossless text masks.",
                "Standard: Balanced 200 DPI photo / 240 DPI mask cap (JPEG Q=74 / JPX).",
                "Compact: 130 DPI photo / 160–220 DPI mask cap with light paper whitening.",
                "Ultra Compact: Aggressive background scaling, scan cleanup, and JBIG2/JPX compression.",
                "Custom: Uses fine-tuned settings from Customize… or a custom profile.",
            ],
            note="Hover any individual radio button below for detailed codec and DPI specifications.",
        )
        set_paired_tooltip(quality_overview_tip, lbl_q, lbl_q_info)
        q_hdr.addWidget(lbl_q_info)
        q_hdr.addStretch(1)
        col_quality.addLayout(q_hdr)

        self.quality_group = QButtonGroup(self)
        self.rad_match = QRadioButton("Match source (recommended)")
        self.rad_match.setToolTip(QUALITY_PRESET_TOOLTIPS[QualityPreset.MATCH_SOURCE.value])
        self.rad_high = QRadioButton("High (larger file, best fidelity)")
        self.rad_high.setToolTip(QUALITY_PRESET_TOOLTIPS[QualityPreset.HIGH.value])
        self.rad_standard = QRadioButton("Standard (balanced size and quality)")
        self.rad_standard.setToolTip(QUALITY_PRESET_TOOLTIPS[QualityPreset.STANDARD.value])
        self.rad_compact = QRadioButton("Compact (smaller file)")
        self.rad_compact.setToolTip(QUALITY_PRESET_TOOLTIPS[QualityPreset.COMPACT.value])
        self.rad_ultra_compact = QRadioButton("Ultra Compact (max compression)")
        self.rad_ultra_compact.setToolTip(QUALITY_PRESET_TOOLTIPS[QualityPreset.ULTRA_COMPACT.value])
        self.rad_custom = QRadioButton("Custom (via Profile / Customize…)")
        self.rad_custom.setToolTip(QUALITY_PRESET_TOOLTIPS[QualityPreset.CUSTOM.value])

        self.rad_match.setChecked(True)
        for idx, rad in enumerate([
            self.rad_match,
            self.rad_high,
            self.rad_standard,
            self.rad_compact,
            self.rad_ultra_compact,
            self.rad_custom,
        ]):
            self.quality_group.addButton(rad, idx)
            col_quality.addWidget(rad)
        col_quality.addStretch(1)

        self.quality_group.idClicked.connect(self._on_main_control_changed)
        cols.addLayout(col_quality, 4)

        # Col 3: Quick Overrides (2x2 compact grid) + Live Size/Pipeline Impact Panel
        self.quick_overrides_box = QFrame()
        self.quick_overrides_box.setObjectName("QuickOverridesBox")
        self.quick_overrides_box.setStyleSheet(
            "QFrame#QuickOverridesBox { background-color: #F8FAFC; border: 1px solid #DCE3EE; border-radius: 7px; }"
            "QFrame#QuickOverridesBox QComboBox { padding: 2px 22px 2px 6px; font-size: 11.5px; min-height: 21px; }"
        )
        qo_lay = QVBoxLayout(self.quick_overrides_box)
        qo_lay.setContentsMargins(10, 7, 10, 7)
        qo_lay.setSpacing(5)

        qo_hdr = QHBoxLayout()
        qo_hdr.setSpacing(6)
        lbl_qo_title = QLabel("Quick Overrides")
        lbl_qo_title.setStyleSheet("font-weight: 700; font-size: 12px; color: #0F172A; border: none;")
        lbl_qo_title.setToolTip(
            format_tooltip(
                "Quick Global Overrides",
                "Rapidly adjust the four most common output parameters—Color Mode, Format, Page Size, and Resolution—directly on the main screen without opening Customize….",
                note="Changes update the active profile immediately and refresh live size estimates and Output Preview.",
            )
        )
        qo_hdr.addWidget(lbl_qo_title)
        qo_hdr.addStretch(1)

        self.lbl_impact_badge = QLabel("Ready")
        self.lbl_impact_badge.setStyleSheet(
            "font-size: 10.5px; font-weight: 600; padding: 1px 7px; border-radius: 8px; "
            "background: #E2E8F0; color: #334155; border: none;"
        )
        self.lbl_impact_badge.setToolTip(
            format_tooltip(
                "Estimated Size Impact Indicator",
                "Shows the projected percentage size change of the converted output compared against the source DjVu file(s) for the current settings.",
                note="Green indicates smaller output than DjVu; blue indicates roughly 1:1 lossless parity; amber indicates larger output.",
            )
        )
        qo_hdr.addWidget(self.lbl_impact_badge)
        qo_lay.addLayout(qo_hdr)

        qo_grid = QGridLayout()
        qo_grid.setContentsMargins(0, 0, 0, 0)
        qo_grid.setHorizontalSpacing(8)
        qo_grid.setVerticalSpacing(4)

        def _make_qo_field(caption: str, combo: QComboBox) -> QWidget:
            box = QWidget()
            box.setStyleSheet("background: transparent; border: none;")
            vl = QVBoxLayout(box)
            vl.setContentsMargins(0, 0, 0, 0)
            vl.setSpacing(1)
            lbl = QLabel(caption)
            lbl.setStyleSheet("font-size: 10.5px; font-weight: 600; color: #475569; border: none;")
            lbl.setToolTip(combo.toolTip())
            vl.addWidget(lbl)
            vl.addWidget(combo)
            return box

        self.cmb_quick_color = QComboBox()
        self.cmb_quick_color.addItem("Auto (Source)", ColorMode.AUTO.value)
        self.cmb_quick_color.addItem("Force Color", ColorMode.COLOR.value)
        self.cmb_quick_color.addItem("Grayscale", ColorMode.GRAYSCALE.value)
        self.cmb_quick_color.addItem("1-bit B&W", ColorMode.BW_1BIT.value)
        self.cmb_quick_color.setToolTip(
            format_tooltip(
                "Quick Override: Color Mode",
                "Choose whether pages keep their native DjVu color space or are converted to 24-bit RGB Color, 8-bit Grayscale, or crisp 1-bit Black & White.",
                note="Open the dropdown and hover any option to inspect its trade-offs, or use Customize → Color & Cleanup for B&W binarization thresholds.",
            )
        )
        set_combo_item_tooltips(self.cmb_quick_color, COLOR_MODE_TOOLTIPS)
        self.cmb_quick_color.currentIndexChanged.connect(self._on_quick_override_changed)

        self.cmb_quick_format = QComboBox()
        self.cmb_quick_format.addItem("PDF (.pdf)", OutputFormat.PDF.value)
        self.cmb_quick_format.addItem("TIFF (.tif)", OutputFormat.TIFF.value)
        self.cmb_quick_format.addItem("CBZ (.cbz)", OutputFormat.CBZ.value)
        self.cmb_quick_format.addItem("Text (.txt)", OutputFormat.TXT.value)
        self.cmb_quick_format.setToolTip(
            format_tooltip(
                "Quick Override: Output Format",
                "Choose the target container format for converted files: searchable PDF (default), archival Multi-Page TIFF, CBZ image archive, or extracted Plain Text.",
                note="Open the dropdown and hover any format for details, or open Customize → Format & Naming for TIFF/CBZ codec tuning.",
            )
        )
        set_combo_item_tooltips(self.cmb_quick_format, OUTPUT_FORMAT_TOOLTIPS)
        self.cmb_quick_format.currentIndexChanged.connect(self._on_quick_override_changed)

        self.cmb_quick_pagesize = QComboBox()
        self.cmb_quick_pagesize.addItem("Match Source", PageSizeMode.NATIVE.value)
        self.cmb_quick_pagesize.addItem("US Letter", PageSizeMode.LETTER.value)
        self.cmb_quick_pagesize.addItem("A4", PageSizeMode.A4.value)
        self.cmb_quick_pagesize.addItem("US Legal", PageSizeMode.LEGAL.value)
        self.cmb_quick_pagesize.addItem("6 × 9 in Trade", PageSizeMode.TRADE_6X9.value)
        self.cmb_quick_pagesize.addItem("Custom…", "open_custom_pagesize")
        self.cmb_quick_pagesize.setToolTip(
            format_tooltip(
                "Quick Override: Page Size",
                "Preserve each page's physical book dimensions or scale and center every page onto a standard paper sheet (US Letter, A4, US Legal, 6×9 Trade Book, or Custom mm).",
                note="Hidden searchable OCR text coordinates automatically scale to stay aligned with the page image.",
            )
        )
        set_combo_item_tooltips(self.cmb_quick_pagesize, PAGE_SIZE_TOOLTIPS)
        self.cmb_quick_pagesize.currentIndexChanged.connect(self._on_quick_override_changed)

        self.cmb_quick_dpi = QComboBox()
        self._populate_quick_dpi_combo(self.active_profile)
        self.cmb_quick_dpi.setToolTip(
            format_tooltip(
                "Quick Override: Output Resolution (DPI)",
                "Keep automatic quality-preset resolution caps or enforce an exact target output DPI (150–600 DPI) across all pages.",
                note="Choose 'More DPI Options…' for any custom DPI (36–1200), Scale %, or independent Text Mask vs. Background caps.",
            )
        )
        self.cmb_quick_dpi.currentIndexChanged.connect(self._on_quick_override_changed)

        qo_grid.addWidget(_make_qo_field("Color Mode", self.cmb_quick_color), 0, 0)
        qo_grid.addWidget(_make_qo_field("Format", self.cmb_quick_format), 0, 1)
        qo_grid.addWidget(_make_qo_field("Page Size", self.cmb_quick_pagesize), 1, 0)
        qo_grid.addWidget(_make_qo_field("Resolution", self.cmb_quick_dpi), 1, 1)
        qo_grid.setColumnStretch(0, 1)
        qo_grid.setColumnStretch(1, 1)
        qo_lay.addLayout(qo_grid)

        sep_line = QFrame()
        sep_line.setFrameShape(QFrame.Shape.HLine)
        sep_line.setStyleSheet("background-color: #E2E8F0; border: none; max-height: 1px;")
        qo_lay.addWidget(sep_line)

        self.lbl_impact_primary = QLabel("Select or add DjVu files to preview size impact")
        self.lbl_impact_primary.setStyleSheet("font-size: 11px; font-weight: 700; color: #0F172A; border: none;")
        self.lbl_impact_primary.setWordWrap(True)
        qo_lay.addWidget(self.lbl_impact_primary)

        self.lbl_impact_secondary = QLabel("")
        self.lbl_impact_secondary.setStyleSheet("font-size: 10.5px; color: #475569; border: none;")
        self.lbl_impact_secondary.setWordWrap(True)
        qo_lay.addWidget(self.lbl_impact_secondary)
        set_paired_tooltip(
            format_tooltip(
                "Live Size & Pipeline Impact Preview",
                "Summarizes the incoming DjVu size versus estimated (or completed) output size and the exact encoding pipeline (codec, DPI, color, MRC layers) that will be used for the selected file(s) or batch.",
            ),
            self.lbl_impact_primary,
            self.lbl_impact_secondary,
        )
        qo_lay.addStretch(1)

        cols.addWidget(self.quick_overrides_box, 5)
        lay.addLayout(cols)

        # Output Folder Row
        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        lbl_out = QLabel("Output Folder:")
        lbl_out.setStyleSheet("font-weight: 600; color: #1E293B;")
        out_row.addWidget(lbl_out)

        self.txt_output_folder = QLineEdit()
        if self.settings.save_alongside_source:
            self.txt_output_folder.setText("")
            self.txt_output_folder.setPlaceholderText("Same folder as each source DjVu file (configured in Settings)")
            self.txt_output_folder.setEnabled(False)
        else:
            def_out = os.path.normpath(self.settings.default_output_folder) if self.settings.default_output_folder else ""
            self.txt_output_folder.setText(def_out)
            self.txt_output_folder.setPlaceholderText("Select destination folder for converted PDFs...")
        set_paired_tooltip(
            format_tooltip(
                "Destination Output Folder",
                "Directory where converted PDF, TIFF, CBZ, or TXT files will be written.",
                details=[
                    "Auto-created: If the folder does not yet exist, it will be created automatically when conversion starts.",
                    "When disabled: 'Save converted PDFs in the same folder as each source DjVu file' is enabled in Settings.",
                ],
                note="Remembered automatically across sessions when saving to a dedicated output folder.",
            ),
            lbl_out,
            self.txt_output_folder,
        )
        out_row.addWidget(self.txt_output_folder, 1)

        self.btn_browse_output = QPushButton("Browse...")
        self.btn_browse_output.setObjectName("SecondaryButton")
        self.btn_browse_output.setEnabled(not self.settings.save_alongside_source)
        self.btn_browse_output.setToolTip(
            format_tooltip(
                "Browse for Output Folder",
                "Open a folder picker to choose where converted output files should be saved.",
                note="Disabled when 'Save converted PDFs in the same folder as each source DjVu file' is enabled in Settings.",
            )
        )
        self.btn_browse_output.clicked.connect(self._browse_output_folder)
        out_row.addWidget(self.btn_browse_output)
        lay.addLayout(out_row)

        # Overall Progress & Start/Pause/Stop Action Row
        prog_row = QHBoxLayout()
        prog_row.setSpacing(14)

        prog_left = QVBoxLayout()
        prog_left.setSpacing(5)
        self.lbl_overall_progress = QLabel("Overall Progress: 0% (0 of 0 files)")
        self.lbl_overall_progress.setStyleSheet("font-size: 12px; font-weight: 600; color: #1E293B;")
        prog_left.addWidget(self.lbl_overall_progress)

        self.bar_overall = QProgressBar()
        self.bar_overall.setObjectName("OverallProgressBar")
        self.bar_overall.setRange(0, 100)
        self.bar_overall.setValue(0)
        self.bar_overall.setTextVisible(False)
        set_paired_tooltip(
            format_tooltip(
                "Overall Batch Conversion Progress",
                "Tracks aggregate completion across all files in the active conversion batch, weighted page-by-page.",
            ),
            self.lbl_overall_progress,
            self.bar_overall,
        )
        prog_left.addWidget(self.bar_overall)
        prog_row.addLayout(prog_left, 1)

        self.btn_start_pause = QPushButton("▶  Convert")
        self.btn_start_pause.setObjectName("PrimaryButton")
        self.btn_start_pause.setMinimumWidth(122)
        self.btn_start_pause.setMinimumHeight(34)
        self.btn_start_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start_pause.setEnabled(False)
        self.btn_start_pause.setToolTip(
            format_tooltip(
                "Start / Pause / Resume Batch Conversion",
                "Converts all checked, valid DjVu files in the queue using the active profile (plus any per-file overrides).",
                details=[
                    "Smart re-run: Converts pending/uncompleted checked files first; if all checked files are already completed, re-converts all checked files.",
                    "While running: Click to cleanly pause after in-flight pages finish, then click again to resume.",
                ],
                note="Requires at least one checked, successfully inspected DjVu file and a configured DjVuLibre engine.",
            )
        )
        self.btn_start_pause.clicked.connect(self._on_start_or_pause_clicked)
        prog_row.addWidget(self.btn_start_pause)

        self.btn_stop = QPushButton("■  Stop")
        self.btn_stop.setObjectName("SecondaryButton")
        self.btn_stop.setMinimumWidth(98)
        self.btn_stop.setMinimumHeight(34)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setToolTip(
            format_tooltip(
                "Stop Active Conversion",
                "Safely cancels the running batch conversion as soon as current worker pages finish.",
                details=[
                    "Already completed files: Kept intact on disk and in the Results log.",
                    "In-progress file: Partial temporary output is discarded cleanly and marked 'Stopped'.",
                ],
                note="Enabled only while a conversion batch is running or paused.",
            )
        )
        self.btn_stop.clicked.connect(self._on_stop_clicked)
        prog_row.addWidget(self.btn_stop)

        lay.addLayout(prog_row)
        return card

    def _build_results_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("CardFrame")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(8)

        # Header Row
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(10)
        lbl_res = QLabel("Results")
        lbl_res.setObjectName("CardTitle")
        hdr_row.addWidget(lbl_res)

        hdr_row.addStretch(1)

        self.lbl_results_counts = QLabel("Completed: 0   |   In progress: 0   |   Queued: 0")
        self.lbl_results_counts.setObjectName("SubtleText")
        self.lbl_results_counts.setToolTip(
            format_tooltip(
                "Batch Status Counters",
                "Live breakdown of completed, currently converting/paused, queued, and failed files across the entire queue.",
            )
        )
        hdr_row.addWidget(self.lbl_results_counts)

        hdr_row.addSpacing(8)
        self.btn_open_folder = QPushButton("Open Output Folder")
        self.btn_open_folder.setObjectName("IconNavButton")
        self.btn_open_folder.setToolTip(
            format_tooltip(
                "Open Output Folder in File Explorer",
                "Opens the destination output directory in Windows Explorer (or reveals the selected file's converted output when 'Save alongside source' is enabled).",
            )
        )
        self.btn_open_folder.clicked.connect(self._open_output_folder)
        hdr_row.addWidget(self.btn_open_folder)

        self.btn_export_csv = QPushButton("Export CSV")
        self.btn_export_csv.setObjectName("IconNavButton")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.setToolTip(
            format_tooltip(
                "Export Results Log as CSV",
                "Saves a UTF-8 spreadsheet report (.csv) containing source paths, sizes, page counts, dimensions, codecs, output paths, final sizes, preservation status, and notes.",
                note="Enabled once at least one file has completed or failed conversion.",
            )
        )
        self.btn_export_csv.clicked.connect(self._export_results_csv)
        hdr_row.addWidget(self.btn_export_csv)

        lay.addLayout(hdr_row)

        # Results Table (6 columns matching mockup)
        self.tbl_results = QTableWidget(0, 6)
        self.tbl_results.setHorizontalHeaderLabels(
            ["File", "Status", "PDF Size", "Text Preserved", "Bookmarks Preserved", "Notes"]
        )
        results_header_tips = [
            format_tooltip(
                "File Column",
                "Source filename with its status icon. Double-click any completed row to open the converted output file directly.",
                note="Right-click any row to open the converted file or reveal it in File Explorer.",
            ),
            format_tooltip(
                "Conversion Status",
                "Final or live conversion state for each queued item (Queued, Converting %, Paused, Completed, Stopped, Skipped, or Failed).",
            ),
            format_tooltip(
                "Output File Size",
                "Exact final file size on disk of the generated PDF, TIFF, CBZ, or TXT output after conversion finishes.",
            ),
            format_tooltip(
                "Searchable Text Preserved",
                "Indicates whether embedded DjVu OCR text was written into the output PDF ('Yes', 'None in source', 'Not requested', or 'No').",
            ),
            format_tooltip(
                "Bookmarks Preserved",
                "Indicates whether embedded DjVu outline bookmarks were copied into the output PDF ('Yes', 'None in source', 'Not requested', or 'No').",
            ),
            format_tooltip(
                "Conversion Notes & Diagnostics",
                "Summarizes active codecs, MRC/JBIG2/JPX counts, quality fallbacks, split parts, elapsed duration, or any error message.",
            ),
        ]
        for col_i, tip_txt in enumerate(results_header_tips):
            rh_item = self.tbl_results.horizontalHeaderItem(col_i)
            if rh_item is not None:
                rh_item.setToolTip(tip_txt)
        self.tbl_results.setToolTip(
            format_tooltip(
                "Conversion Results Table",
                "Audit table tracking every file's conversion outcome, final size, OCR text preservation, bookmark preservation, and detailed encoder notes.",
                note="Double-click a completed row to open the output file, or right-click to reveal it in Windows Explorer.",
            )
        )
        rh = self.tbl_results.horizontalHeader()
        rh.setMinimumSectionSize(44)
        rh.setStretchLastSection(False)
        for col_idx in range(6):
            rh.setSectionResizeMode(col_idx, QHeaderView.ResizeMode.Interactive)
            self.tbl_results.setColumnWidth(col_idx, self.DEFAULT_RESULTS_COL_WIDTHS[col_idx])
        rh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        r_size_hdr = self.tbl_results.horizontalHeaderItem(2)
        if r_size_hdr is not None:
            r_size_hdr.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        rh.sectionHandleDoubleClicked.connect(
            lambda col: self._auto_fit_table_column(self.tbl_results, col, min_col=0)
        )
        rh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        rh.customContextMenuRequested.connect(
            lambda pos: self._show_header_resize_menu(
                self.tbl_results, pos, self.DEFAULT_RESULTS_COL_WIDTHS, min_col=0
            )
        )

        self.tbl_results.verticalHeader().setVisible(False)
        self.tbl_results.verticalHeader().setDefaultSectionSize(34)
        self.tbl_results.setWordWrap(False)
        self.tbl_results.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_results.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_results.setShowGrid(False)
        self.tbl_results.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tbl_results.customContextMenuRequested.connect(self._show_results_context_menu)
        self.tbl_results.cellDoubleClicked.connect(self._on_result_row_double_clicked)
        self.tbl_results.itemSelectionChanged.connect(self._on_results_selection_changed)

        self.res_file_delegate = StatusIconDelegate(self.tbl_results, anim_provider=self._get_anim_angle)
        self.tbl_results.setItemDelegateForColumn(0, self.res_file_delegate)

        self.pill_text_delegate = PillBadgeDelegate(self.tbl_results)
        self.tbl_results.setItemDelegateForColumn(3, self.pill_text_delegate)

        self.pill_bm_delegate = PillBadgeDelegate(self.tbl_results)
        self.tbl_results.setItemDelegateForColumn(4, self.pill_bm_delegate)

        lay.addWidget(self.tbl_results, 1)

        # Bottom Summary Info Banner (matches mockup)
        self.summary_banner = QFrame()
        self.summary_banner.setObjectName("SummaryBanner")
        self.summary_banner.setToolTip(
            format_tooltip(
                "Batch Conversion Summary",
                "Aggregates total completed files, percentage of files with preserved searchable text and bookmarks, quality fallback counts, and any failures.",
            )
        )
        sb_lay = QHBoxLayout(self.summary_banner)
        sb_lay.setContentsMargins(12, 7, 12, 7)
        sb_lay.setSpacing(8)

        lbl_info_icon = QLabel("ⓘ")
        lbl_info_icon.setStyleSheet("color: #1967D2; font-size: 14px; font-weight: 700;")
        sb_lay.addWidget(lbl_info_icon)

        self.lbl_summary_text = QLabel("Summary: No files converted yet. Add DjVu files to the queue to begin.")
        self.lbl_summary_text.setWordWrap(True)
        self.lbl_summary_text.setStyleSheet("font-size: 12px; color: #0F172A;")
        sb_lay.addWidget(self.lbl_summary_text, 1)

        lay.addWidget(self.summary_banner)
        return card

    # --- Column Auto-Fit & Header Context Menu ---

    @staticmethod
    def _auto_fit_table_column(table: QTableWidget, col: int, min_col: int = 0) -> None:
        if col < min_col or col >= table.columnCount():
            return
        table.resizeColumnToContents(col)
        hdr_item = table.horizontalHeaderItem(col)
        hdr_txt = hdr_item.text() if hdr_item is not None else ""
        hdr_font = QFont(table.horizontalHeader().font())
        hdr_font.setPixelSize(12)
        hdr_font.setWeight(QFont.Weight.DemiBold)
        min_hdr_w = QFontMetrics(hdr_font).horizontalAdvance(hdr_txt) + 22
        fitted_w = max(min_hdr_w, table.columnWidth(col) + 10)
        table.setColumnWidth(col, fitted_w)

    def _show_header_resize_menu(
        self,
        table: QTableWidget,
        pos,
        default_widths: tuple[int, ...],
        min_col: int = 0,
    ) -> None:
        hdr = table.horizontalHeader()
        col = hdr.logicalIndexAt(pos)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        if col >= min_col:
            col_item = table.horizontalHeaderItem(col)
            col_name = col_item.text() if col_item is not None and col_item.text() else "Column"
            act_fit_one = QAction(f"Size '{col_name}' to Fit", self)
            set_action_tooltip(
                act_fit_one,
                format_tooltip(
                    f"Size '{col_name}' to Fit",
                    f"Automatically resizes the '{col_name}' column so its header text and longest visible cell value fit cleanly without clipping.",
                    note="Shortcut: Double-click the right edge divider of any column header.",
                ),
            )
            act_fit_one.triggered.connect(
                lambda: self._auto_fit_table_column(table, col, min_col=min_col)
            )
            menu.addAction(act_fit_one)

        act_fit_all = QAction("Size All Columns to Fit", self)
        set_action_tooltip(
            act_fit_all,
            format_tooltip(
                "Size All Columns to Fit",
                "Automatically resizes every resizable column in this table to fit its header and current cell contents.",
            ),
        )
        act_fit_all.triggered.connect(
            lambda: [
                self._auto_fit_table_column(table, c, min_col=min_col)
                for c in range(min_col, table.columnCount())
            ]
        )
        menu.addAction(act_fit_all)

        menu.addSeparator()
        act_reset = QAction("Reset Default Column Widths", self)
        set_action_tooltip(
            act_reset,
            format_tooltip(
                "Reset Default Column Widths",
                "Restores all column widths in this table back to their standard balanced default layout.",
            ),
        )
        act_reset.triggered.connect(
            lambda: [
                table.setColumnWidth(c, default_widths[c])
                for c in range(min_col, min(len(default_widths), table.columnCount()))
            ]
        )
        menu.addAction(act_reset)

        menu.exec(hdr.viewport().mapToGlobal(pos))

    # --- Top Navigation & Settings ---

    def _switch_top_tab(self, idx: int) -> None:
        self.main_stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if hasattr(self, "btn_toggle_preview"):
            self.btn_toggle_preview.setVisible(idx == 0)

    def _is_preview_collapsed(self) -> bool:
        sizes = self.h_splitter.sizes()
        return len(sizes) == 2 and sizes[1] == 0

    def _toggle_preview_panel(self) -> None:
        self._set_preview_collapsed(not self._is_preview_collapsed())

    def _set_preview_collapsed(self, collapsed: bool) -> None:
        total_w = max(900, sum(self.h_splitter.sizes()) or self.h_splitter.width())
        if collapsed:
            sizes = self.h_splitter.sizes()
            if len(sizes) == 2 and sizes[1] > 120:
                self._saved_h_splitter_sizes = list(sizes)
            self.h_splitter.setSizes([total_w, 0])
            self.btn_toggle_preview.setText("« Show Selected File")
        else:
            s0, s1 = self._saved_h_splitter_sizes
            ratio_right = max(0.24, min(0.55, s1 / float(max(1, s0 + s1))))
            right_w = max(300, int(round(total_w * ratio_right)))
            self.h_splitter.setSizes([max(400, total_w - right_w), right_w])
            self.btn_toggle_preview.setText("Hide Selected File »")

    def _on_h_splitter_moved(self, _pos: int, _index: int) -> None:
        sizes = self.h_splitter.sizes()
        if len(sizes) == 2:
            if sizes[1] == 0:
                self.btn_toggle_preview.setText("« Show Selected File")
            else:
                self.btn_toggle_preview.setText("Hide Selected File »")
                if sizes[1] > 120:
                    self._saved_h_splitter_sizes = list(sizes)

    def _refresh_engine_warning(self) -> None:
        self.btn_engine_alert.setVisible(not self.engine.is_available())

    def _on_settings_updated(self, new_settings: AppSettings) -> None:
        new_settings.active_profile_id = self.active_profile.id
        new_settings.active_profile_data = self.active_profile.to_dict()
        new_settings.custom_profiles = self.profile_manager.to_custom_dicts()
        self.settings = new_settings
        save_app_settings(new_settings)
        self.preview_panel.set_cache_limit(new_settings.thumbnail_cache_size)
        self._refresh_engine_warning()

        if new_settings.save_alongside_source:
            self.txt_output_folder.setText("")
            self.txt_output_folder.setPlaceholderText("Same folder as each source DjVu file (configured in Settings)")
            self.txt_output_folder.setEnabled(False)
            self.btn_browse_output.setEnabled(False)
        else:
            self.txt_output_folder.setEnabled(True)
            self.btn_browse_output.setEnabled(True)
            if not self.txt_output_folder.text().strip() and new_settings.default_output_folder:
                self.txt_output_folder.setText(os.path.normpath(new_settings.default_output_folder))

        # Re-inspect any previously errored items if DjVuLibre was just configured
        if self.engine.is_available():
            for item in self.items:
                if item.info is None or item.info.inspect_error:
                    item.status = QueueStatus.INSPECTING
                    self._start_inspection(item)
        self._on_options_changed()

    # --- Bulk Profiles, Customizations & Options Builder ---

    def _persist_profile_state(self) -> None:
        self.settings.active_profile_id = self.active_profile.id
        self.settings.active_profile_data = self.active_profile.to_dict()
        self.settings.custom_profiles = self.profile_manager.to_custom_dicts()
        save_app_settings(self.settings)

    def _populate_quick_profile_combo(self, select_id: Optional[str] = None) -> None:
        self._syncing_profile_ui = True
        try:
            self.cmb_quick_profile.clear()
            for p in self.profile_manager.builtin_profiles():
                lbl = f"★ {p.name}" if p.id == DEFAULT_PROFILE_ID else p.name
                idx_p = self.cmb_quick_profile.count()
                self.cmb_quick_profile.addItem(lbl, p.id)
                self.cmb_quick_profile.setItemData(
                    idx_p, describe_profile_tooltip(p), Qt.ItemDataRole.ToolTipRole
                )
            customs = self.profile_manager.custom_profiles()
            if customs:
                self.cmb_quick_profile.insertSeparator(self.cmb_quick_profile.count())
                hdr_idx = self.cmb_quick_profile.count()
                self.cmb_quick_profile.addItem("Custom", "")
                model = self.cmb_quick_profile.model()
                hdr_item = model.item(hdr_idx) if hasattr(model, "item") else None
                if hdr_item is not None:
                    hdr_item.setFlags(Qt.ItemFlag.NoItemFlags)
                    hdr_font = QFont(self.cmb_quick_profile.font())
                    hdr_font.setWeight(QFont.Weight.Bold)
                    hdr_item.setFont(hdr_font)
                    hdr_item.setForeground(QColor("#475569"))
                    hdr_item.setBackground(QColor("#F1F5F9"))
                for p in customs:
                    idx_c = self.cmb_quick_profile.count()
                    self.cmb_quick_profile.addItem(p.name, p.id)
                    self.cmb_quick_profile.setItemData(
                        idx_c, describe_profile_tooltip(p), Qt.ItemDataRole.ToolTipRole
                    )
            target_id = select_id or self.active_profile.id
            idx = self.cmb_quick_profile.findData(target_id)
            self.cmb_quick_profile.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self._syncing_profile_ui = False

    def _populate_quick_dpi_combo(self, p: OutputProfile) -> None:
        self.cmb_quick_dpi.blockSignals(True)
        try:
            self.cmb_quick_dpi.clear()
            self.cmb_quick_dpi.addItem("Auto (Preset Caps)", "auto")
            standard_dpis = (150, 200, 300, 400, 600)
            for d in standard_dpis:
                self.cmb_quick_dpi.addItem(f"{d} DPI Target", f"dpi:{d}")

            selected_key = "auto"
            if p.resolution_mode == ResolutionMode.TARGET_DPI:
                td = max(36, min(1200, int(p.target_dpi or 300)))
                selected_key = f"dpi:{td}"
                if td not in standard_dpis:
                    self.cmb_quick_dpi.addItem(f"{td} DPI Target", selected_key)
            elif p.resolution_mode == ResolutionMode.SCALE_PERCENT:
                pct = max(10, min(400, int(p.resolution_scale_pct or 100)))
                selected_key = f"scale:{pct}"
                self.cmb_quick_dpi.addItem(f"Scale {pct}% of Source", selected_key)
            elif p.custom_mask_dpi > 0 or p.custom_bg_dpi > 0:
                parts = []
                if p.custom_mask_dpi > 0:
                    parts.append(f"Mask {p.custom_mask_dpi}")
                if p.custom_bg_dpi > 0:
                    parts.append(f"BG {p.custom_bg_dpi}")
                selected_key = "profile_layer_dpi"
                self.cmb_quick_dpi.addItem(f"Layer Cap ({'/'.join(parts)} DPI)", selected_key)

            self.cmb_quick_dpi.addItem("More DPI Options…", "open_customize")
            for i in range(self.cmb_quick_dpi.count()):
                dk = str(self.cmb_quick_dpi.itemData(i) or "auto")
                self.cmb_quick_dpi.setItemData(
                    i, describe_dynamic_dpi_tooltip(dk), Qt.ItemDataRole.ToolTipRole
                )
            idx = self.cmb_quick_dpi.findData(selected_key)
            self.cmb_quick_dpi.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmb_quick_dpi.blockSignals(False)

    def _populate_quick_pagesize_combo(self, p: OutputProfile) -> None:
        self.cmb_quick_pagesize.blockSignals(True)
        try:
            # Remove any dynamic active-custom item before re-evaluating
            existing_custom_idx = self.cmb_quick_pagesize.findData(PageSizeMode.CUSTOM.value)
            if existing_custom_idx >= 0:
                self.cmb_quick_pagesize.removeItem(existing_custom_idx)

            if p.page_size_mode == PageSizeMode.CUSTOM:
                insert_at = max(0, self.cmb_quick_pagesize.count() - 1)
                self.cmb_quick_pagesize.insertItem(
                    insert_at,
                    f"Custom ({p.custom_page_width_mm:g} × {p.custom_page_height_mm:g} mm)",
                    PageSizeMode.CUSTOM.value,
                )
                self.cmb_quick_pagesize.setItemData(
                    insert_at,
                    format_tooltip(
                        f"Active Custom Size ({p.custom_page_width_mm:g} × {p.custom_page_height_mm:g} mm)",
                        "Fits and centers every page proportionally onto your custom physical paper dimensions.",
                        note="Select 'Custom…' to edit these millimeter dimensions.",
                    ),
                    Qt.ItemDataRole.ToolTipRole,
                )
            set_combo_item_tooltips(self.cmb_quick_pagesize, PAGE_SIZE_TOOLTIPS)
            if p.page_size_mode == PageSizeMode.CUSTOM:
                c_idx = self.cmb_quick_pagesize.findData(PageSizeMode.CUSTOM.value)
                if c_idx >= 0:
                    self.cmb_quick_pagesize.setItemData(
                        c_idx,
                        format_tooltip(
                            f"Active Custom Size ({p.custom_page_width_mm:g} × {p.custom_page_height_mm:g} mm)",
                            "Fits and centers every page proportionally onto your custom physical paper dimensions.",
                            note="Select 'Custom…' to edit these millimeter dimensions.",
                        ),
                        Qt.ItemDataRole.ToolTipRole,
                    )
            idx = self.cmb_quick_pagesize.findData(p.page_size_mode.value)
            self.cmb_quick_pagesize.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmb_quick_pagesize.blockSignals(False)

    def _apply_active_profile_to_main_controls(self) -> None:
        self._syncing_profile_ui = True
        try:
            p = self.active_profile
            self.chk_preserve_bookmarks.setChecked(p.preserve_bookmarks)
            self.chk_preserve_text.setChecked(p.preserve_text)
            q_to_id = {
                QualityPreset.MATCH_SOURCE: 0,
                QualityPreset.HIGH: 1,
                QualityPreset.STANDARD: 2,
                QualityPreset.COMPACT: 3,
                QualityPreset.ULTRA_COMPACT: 4,
                QualityPreset.CUSTOM: 5,
            }
            btn = self.quality_group.button(q_to_id.get(p.quality, 0))
            if btn is not None:
                btn.setChecked(True)

            idx_col = self.cmb_quick_color.findData(p.color_mode.value)
            if idx_col >= 0:
                self.cmb_quick_color.setCurrentIndex(idx_col)

            idx_fmt = self.cmb_quick_format.findData(p.output_format.value)
            if idx_fmt >= 0:
                self.cmb_quick_format.setCurrentIndex(idx_fmt)

            self._populate_quick_pagesize_combo(p)
            self._populate_quick_dpi_combo(p)
        finally:
            self._syncing_profile_ui = False
        self._refresh_active_custom_tags()

    def _on_quick_override_changed(self, _idx: int = -1) -> None:
        if self._syncing_profile_ui:
            return
        ps_data = str(self.cmb_quick_pagesize.currentData() or PageSizeMode.NATIVE.value)
        dpi_data = str(self.cmb_quick_dpi.currentData() or "auto")
        if ps_data == "open_custom_pagesize" or dpi_data == "open_customize":
            # Restore combo display first in case the user cancels the dialog
            self._apply_active_profile_to_main_controls()
            target_tab = 1 if dpi_data == "open_customize" else 2
            self._open_customize_dialog(initial_tab=target_tab)
            return

        p = self.active_profile
        col_data = str(self.cmb_quick_color.currentData() or ColorMode.AUTO.value)
        fmt_data = str(self.cmb_quick_format.currentData() or OutputFormat.PDF.value)
        try:
            p.color_mode = ColorMode(col_data)
        except ValueError:
            p.color_mode = ColorMode.AUTO
        try:
            p.output_format = OutputFormat(fmt_data)
        except ValueError:
            p.output_format = OutputFormat.PDF
        try:
            p.page_size_mode = PageSizeMode(ps_data)
        except ValueError:
            p.page_size_mode = PageSizeMode.NATIVE

        if dpi_data == "auto":
            p.resolution_mode = ResolutionMode.AUTO
            p.custom_mask_dpi = 0
            p.custom_bg_dpi = 0
        elif dpi_data.startswith("dpi:"):
            p.resolution_mode = ResolutionMode.TARGET_DPI
            p.target_dpi = int(dpi_data.split(":", 1)[1])
        elif dpi_data.startswith("scale:"):
            p.resolution_mode = ResolutionMode.SCALE_PERCENT
            p.resolution_scale_pct = int(dpi_data.split(":", 1)[1])

        self._mark_global_items_dirty()
        self._refresh_active_custom_tags()
        self._persist_profile_state()
        self._on_options_changed()

    def _refresh_active_custom_tags(self) -> None:
        tags = self.active_profile.short_summary_tags()
        base_prof = self.profile_manager.get_by_id(self.active_profile.id)
        is_modified = base_prof is not None and not self.active_profile.matches_settings(base_prof)
        if tags or is_modified:
            prefix = f"Profile: {self.active_profile.name}{' (modified)' if is_modified else ''}"
            detail = "  •  ".join(tags[:7]) if tags else f"{self.active_profile.quality.label}"
            self.lbl_active_custom_tags.setText(f"{prefix}  —  {detail}")
            self.lbl_active_custom_tags.setVisible(True)
        else:
            self.lbl_active_custom_tags.setVisible(False)

    def _on_quick_profile_changed(self, _idx: int) -> None:
        if self._syncing_profile_ui:
            return
        pid = self.cmb_quick_profile.currentData()
        if not pid:
            return
        prof = self.profile_manager.get_by_id(str(pid))
        if prof is None:
            return
        self.active_profile = prof.clone()
        self.engine.set_jbig2_path(self.active_profile.jbig2_path)
        self._mark_global_items_dirty()
        self._apply_active_profile_to_main_controls()
        self._persist_profile_state()
        self._on_options_changed()

    def _restore_default_profile(self) -> None:
        if self._batch_worker is not None:
            return
        self.active_profile = self.profile_manager.get_default_profile()
        self.engine.set_jbig2_path(self.active_profile.jbig2_path)
        self._mark_global_items_dirty()
        self._populate_quick_profile_combo(select_id=DEFAULT_PROFILE_ID)
        self._apply_active_profile_to_main_controls()
        self._persist_profile_state()
        self._on_options_changed()

    def _open_customize_dialog(self, initial_tab: int = 0) -> None:
        if self._batch_worker is not None:
            return
        tab_idx = initial_tab if isinstance(initial_tab, int) and not isinstance(initial_tab, bool) else 0
        dlg = OutputCustomizationDialog(
            profile_manager=self.profile_manager,
            current_profile=self.active_profile,
            parent=self,
            jbig2_available=self.engine.is_jbig2_available(),
            djvulibre_dir=self.engine.djvulibre_dir,
            initial_tab=tab_idx,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        # Always persist any custom profile additions/deletions made in the dialog
        if accepted:
            self.active_profile = dlg.result_profile
            self.engine.set_jbig2_path(self.active_profile.jbig2_path)
            self._mark_global_items_dirty()
        self._populate_quick_profile_combo(select_id=self.active_profile.id)
        self._apply_active_profile_to_main_controls()
        self._persist_profile_state()
        self._on_options_changed()

    def _on_main_control_changed(self, *_args) -> None:
        if self._syncing_profile_ui:
            return
        q_map = {
            0: QualityPreset.MATCH_SOURCE,
            1: QualityPreset.HIGH,
            2: QualityPreset.STANDARD,
            3: QualityPreset.COMPACT,
            4: QualityPreset.ULTRA_COMPACT,
            5: QualityPreset.CUSTOM,
        }
        self.active_profile.preserve_bookmarks = self.chk_preserve_bookmarks.isChecked()
        self.active_profile.preserve_text = self.chk_preserve_text.isChecked()
        self.active_profile.quality = q_map.get(self.quality_group.checkedId(), QualityPreset.MATCH_SOURCE)
        self._mark_global_items_dirty()
        self._refresh_active_custom_tags()
        self._persist_profile_state()
        self._on_options_changed()

    def _mark_global_items_dirty(self) -> None:
        for it in self.items:
            if not it.has_override:
                it.options_dirty = True

    def _build_options_from_profile(
        self,
        prof: OutputProfile,
        source_root: Optional[Path] = None,
    ) -> ConversionOptions:
        has_jb2 = find_jbig2_exe(prof.jbig2_path, extra_dirs=(self.engine.djvulibre_dir,)) is not None
        return ConversionOptions(
            preserve_bookmarks=prof.preserve_bookmarks,
            preserve_text=prof.preserve_text,
            quality=prof.quality,
            output_folder=self.txt_output_folder.text().strip(),
            save_alongside_source=self.settings.save_alongside_source,
            conflict_policy=self.settings.conflict_policy,
            worker_threads=self.settings.worker_threads,
            jbig2_path=prof.jbig2_path,
            jbig2_symbol_mode=prof.jbig2_symbol_mode,
            use_jpeg2000=prof.use_jpeg2000,
            preserve_mrc_layers=(prof.mrc_mode == MrcMode.PRESERVE),
            has_jbig2_available=has_jb2,
            profile=prof.clone(),
            source_root=source_root,
        )

    def current_conversion_options(self) -> ConversionOptions:
        return self._build_options_from_profile(self.active_profile)

    def options_for_item(self, item: QueueItem) -> ConversionOptions:
        prof = item.profile_override if item.profile_override is not None else self.active_profile
        return self._build_options_from_profile(prof, source_root=item.source_root)

    # --- File Queue Management, Drag-and-Drop & Per-File Overrides ---

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        added_any = False
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.is_dir():
                    found = self._scan_folder_for_djvu(p)
                    if found:
                        self.add_djvu_paths(found, source_root=p)
                        added_any = True
                elif p.is_file() and p.suffix.lower() in (".djvu", ".djv"):
                    self.add_djvu_paths([p])
                    added_any = True
        if added_any:
            event.acceptProposedAction()

    @staticmethod
    def _scan_folder_for_djvu(folder: Path) -> List[Path]:
        found: List[Path] = []
        try:
            for root, _dirs, files in os.walk(folder):
                for fname in sorted(files):
                    if fname.lower().endswith((".djvu", ".djv")):
                        found.append(Path(root) / fname)
        except Exception:
            pass
        return found

    def prompt_add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select DjVu Files",
            "",
            "DjVu Documents (*.djvu *.djv);;All Files (*.*)",
        )
        if files:
            self.add_djvu_paths([Path(f) for f in files])

    def prompt_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder Containing DjVu Files", "")
        if not folder:
            return
        folder_p = Path(folder)
        found = self._scan_folder_for_djvu(folder_p)
        if not found:
            QMessageBox.information(
                self,
                "No DjVu Files Found",
                f"No .djvu or .djv files were found inside:\n{folder}",
            )
            return
        self.add_djvu_paths(found, source_root=folder_p)

    def add_djvu_paths(self, paths: List[Path], source_root: Optional[Path] = None) -> None:
        existing_norm = {os.path.normcase(str(it.source_path.resolve())) for it in self.items}
        added_any = False

        for raw_p in paths:
            try:
                resolved = raw_p.resolve()
            except Exception:
                resolved = raw_p
            norm = os.path.normcase(str(resolved))
            if norm in existing_norm:
                continue
            existing_norm.add(norm)

            item_id = uuid.uuid4().hex
            item = QueueItem(
                id=item_id,
                source_path=resolved,
                checked=True,
                status=QueueStatus.INSPECTING,
                progress=0,
                source_root=source_root,
            )
            self.items.append(item)
            self._item_by_id[item_id] = item
            self._append_table_rows_for_item(item)
            self._start_inspection(item)
            added_any = True

        if added_any:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
            if self.tbl_queue.currentRow() < 0 and self.items:
                self.tbl_queue.selectRow(0)
            self._update_header_checkbox()
            self._refresh_all_summaries()

    def _selected_queue_rows(self) -> List[int]:
        sel_model = self.tbl_queue.selectionModel()
        if sel_model is not None:
            rows = sorted(
                {idx.row() for idx in sel_model.selectedRows() if 0 <= idx.row() < len(self.items)}
            )
            if rows:
                return rows
        cur = self.tbl_queue.currentRow()
        return [cur] if 0 <= cur < len(self.items) else []

    def _active_preview_row(self) -> int:
        sel_rows = self._selected_queue_rows()
        cur = self.tbl_queue.currentRow()
        if cur in sel_rows:
            return cur
        return sel_rows[0] if sel_rows else -1

    def _select_queue_rows_by_ids(
        self, selected_ids: List[str], current_id: Optional[str] = None
    ) -> None:
        id_set = set(selected_ids)
        sel_model = self.tbl_queue.selectionModel()
        self.tbl_queue.blockSignals(True)
        try:
            self.tbl_queue.clearSelection()
            first_match = -1
            cur_row = -1
            for r, it in enumerate(self.items):
                if it.id in id_set:
                    if first_match < 0:
                        first_match = r
                    if sel_model is not None:
                        idx = self.tbl_queue.model().index(r, 0)
                        sel_model.select(
                            idx,
                            QItemSelectionModel.SelectionFlag.Select
                            | QItemSelectionModel.SelectionFlag.Rows,
                        )
                if current_id and it.id == current_id:
                    cur_row = r
            target_cur = cur_row if cur_row >= 0 else first_match
            if target_cur >= 0 and sel_model is not None:
                c_idx = self.tbl_queue.model().index(target_cur, 1)
                sel_model.setCurrentIndex(c_idx, QItemSelectionModel.SelectionFlag.NoUpdate)
        finally:
            self.tbl_queue.blockSignals(False)
        self._on_queue_selection_changed()

    def _show_queue_context_menu(self, pos) -> None:
        if not self.items:
            return
        clicked_idx = self.tbl_queue.indexAt(pos)
        sel_rows = self._selected_queue_rows()
        if clicked_idx.isValid():
            clicked_row = clicked_idx.row()
            if 0 <= clicked_row < len(self.items) and clicked_row not in sel_rows:
                self.tbl_queue.selectRow(clicked_row)
                sel_rows = [clicked_row]
        else:
            clicked_row = -1

        sel_items = [self.items[r] for r in sel_rows]
        n_sel = len(sel_rows)
        primary_row = (
            clicked_row
            if 0 <= clicked_row < len(self.items)
            else (sel_rows[0] if sel_rows else -1)
        )
        primary_item = self.items[primary_row] if primary_row >= 0 else None
        is_idle = self._batch_worker is None
        target_sfx = f" ({n_sel} files)" if n_sel > 1 else ""

        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        # --- 1. Convert Selected Now & Output Preview ---
        if n_sel > 0:
            conv_lbl = (
                f"▶  Convert {n_sel} Selected Files Now"
                if n_sel > 1
                else "▶  Convert This File Now"
            )
            act_conv_now = QAction(conv_lbl, self)
            f_bold = QFont(menu.font())
            f_bold.setWeight(QFont.Weight.DemiBold)
            act_conv_now.setFont(f_bold)
            can_conv_sel = (
                is_idle
                and self.engine.is_available()
                and any(
                    it.info is not None and not it.info.inspect_error and it.page_count > 0
                    for it in sel_items
                )
            )
            act_conv_now.setEnabled(can_conv_sel)
            set_action_tooltip(
                act_conv_now,
                format_tooltip(
                    "Convert Selected Immediately",
                    f"Immediately runs conversion on only the {'selected ' + str(n_sel) + ' files' if n_sel > 1 else 'clicked file'}, without changing other rows' checkboxes.",
                    details=[
                        "Overrides honored: Each selected file uses its own per-file override if set, or the global active profile otherwise.",
                    ],
                    note="Disabled if a batch is already running, DjVuLibre is missing, or selected files have not finished inspection.",
                ),
            )
            act_conv_now.triggered.connect(lambda: self._convert_selected_rows_now(list(sel_rows)))
            menu.addAction(act_conv_now)

            act_out_prev = QAction("Open in Output Preview", self)
            can_prev = (
                primary_item is not None
                and primary_item.info is not None
                and not primary_item.info.inspect_error
                and primary_item.page_count > 0
            )
            act_out_prev.setEnabled(can_prev)
            set_action_tooltip(
                act_out_prev,
                format_tooltip(
                    "Open Live Output Preview",
                    "Opens the resizable WYSIWYG Output Preview window for this file, rendering a real converted page with exact encoded byte size, active codec/DPI tags, zoom/pan, and side-by-side comparison.",
                    note="Reflects any per-file override assigned to this file.",
                ),
            )
            act_out_prev.triggered.connect(lambda: self._open_row_in_output_preview(primary_row))
            menu.addAction(act_out_prev)
            menu.addSeparator()

            # --- 2. Bulk Profile Overrides, Quick Overrides & Copy/Paste ---
            prof_menu = menu.addMenu(f"Assign Profile Override{target_sfx}")
            prof_menu.setEnabled(is_idle)
            set_menu_tooltip(
                prof_menu,
                format_tooltip(
                    "Assign Per-File Profile Override",
                    f"Assign a specific built-in or custom Output Profile to {'these ' + str(n_sel) + ' selected files' if n_sel > 1 else 'this file'} independently of the global active profile.",
                    note="Overridden files display their active override badge in brackets next to their filename.",
                ),
            )

            act_global = QAction("Use Global Active Profile (No Override)", self)
            act_global.setCheckable(True)
            act_global.setChecked(all(it.profile_override is None for it in sel_items))
            set_action_tooltip(
                act_global,
                format_tooltip(
                    "Use Global Active Profile",
                    "Clears any per-file profile override so the selected file(s) automatically follow the main global Profile and Quick Overrides.",
                ),
            )
            act_global.triggered.connect(lambda: self._set_rows_profile_override(list(sel_rows), None))
            prof_menu.addAction(act_global)
            prof_menu.addSeparator()

            for p in self.profile_manager.builtin_profiles():
                act_p = QAction(p.name, self)
                act_p.setCheckable(True)
                act_p.setChecked(
                    all(it.profile_override is not None and it.profile_override.id == p.id for it in sel_items)
                )
                set_action_tooltip(act_p, describe_profile_tooltip(p))
                act_p.triggered.connect(
                    lambda _c=False, rs=list(sel_rows), pr=p: self._set_rows_profile_override(rs, pr.clone())
                )
                prof_menu.addAction(act_p)

            custom_profs = self.profile_manager.custom_profiles()
            if custom_profs:
                prof_menu.addSeparator()
                act_hdr = QAction("Custom", self)
                act_hdr.setEnabled(False)
                hdr_f = QFont(prof_menu.font())
                hdr_f.setWeight(QFont.Weight.Bold)
                act_hdr.setFont(hdr_f)
                prof_menu.addAction(act_hdr)
                for p in custom_profs:
                    act_p = QAction(p.name, self)
                    act_p.setCheckable(True)
                    act_p.setChecked(
                        all(it.profile_override is not None and it.profile_override.id == p.id for it in sel_items)
                    )
                    set_action_tooltip(act_p, describe_profile_tooltip(p))
                    act_p.triggered.connect(
                        lambda _c=False, rs=list(sel_rows), pr=p: self._set_rows_profile_override(rs, pr.clone())
                    )
                    prof_menu.addAction(act_p)

            # Quick Override Submenu (per-file Quality, Color Mode, Page Size, Resolution, Format)
            quick_menu = menu.addMenu(f"Quick Override{target_sfx}")
            quick_menu.setEnabled(is_idle)
            set_menu_tooltip(
                quick_menu,
                format_tooltip(
                    "Quick Per-File Field Override",
                    "Override an individual setting (Output Quality, Color Mode, Page Size, Resolution, or Output Format) on only the selected file(s) without affecting the rest of the queue.",
                ),
            )

            qm_qual = quick_menu.addMenu("Output Quality")
            set_menu_tooltip(
                qm_qual,
                format_tooltip(
                    "Override Output Quality",
                    "Set a specific compression/quality preset for the selected file(s) only.",
                ),
            )
            for qp in (
                QualityPreset.MATCH_SOURCE,
                QualityPreset.HIGH,
                QualityPreset.STANDARD,
                QualityPreset.COMPACT,
                QualityPreset.ULTRA_COMPACT,
            ):
                aq = QAction(qp.label, self)
                set_action_tooltip(aq, QUALITY_PRESET_TOOLTIPS[qp.value])
                aq.triggered.connect(
                    lambda _c=False, rs=list(sel_rows), val=qp: self._apply_quick_field_override(
                        rs, quality=val
                    )
                )
                qm_qual.addAction(aq)

            qm_col = quick_menu.addMenu("Color Mode")
            set_menu_tooltip(
                qm_col,
                format_tooltip(
                    "Override Color Mode",
                    "Force Auto, 24-bit RGB Color, 8-bit Grayscale, or 1-bit Black & White on only the selected file(s).",
                ),
            )
            for cm in (ColorMode.AUTO, ColorMode.COLOR, ColorMode.GRAYSCALE, ColorMode.BW_1BIT):
                ac = QAction(cm.label, self)
                set_action_tooltip(ac, COLOR_MODE_TOOLTIPS[cm.value])
                ac.triggered.connect(
                    lambda _c=False, rs=list(sel_rows), val=cm: self._apply_quick_field_override(
                        rs, color_mode=val
                    )
                )
                qm_col.addAction(ac)

            qm_ps = quick_menu.addMenu("Page Size")
            set_menu_tooltip(
                qm_ps,
                format_tooltip(
                    "Override Page Size",
                    "Keep native physical page dimensions or fit every page onto US Letter, A4, US Legal, or 6×9 Trade Book for only the selected file(s).",
                ),
            )
            for pm in (
                PageSizeMode.NATIVE,
                PageSizeMode.LETTER,
                PageSizeMode.A4,
                PageSizeMode.LEGAL,
                PageSizeMode.TRADE_6X9,
            ):
                ap = QAction(pm.label, self)
                set_action_tooltip(ap, PAGE_SIZE_TOOLTIPS[pm.value])
                ap.triggered.connect(
                    lambda _c=False, rs=list(sel_rows), val=pm: self._apply_quick_field_override(
                        rs, page_size_mode=val
                    )
                )
                qm_ps.addAction(ap)

            qm_dpi = quick_menu.addMenu("Resolution")
            set_menu_tooltip(
                qm_dpi,
                format_tooltip(
                    "Override Output Resolution (DPI)",
                    "Use automatic preset resolution caps or force an exact target DPI (150–600 DPI) for only the selected file(s).",
                ),
            )
            act_dpi_auto = QAction("Auto (Use Preset Caps)", self)
            set_action_tooltip(act_dpi_auto, QUICK_DPI_TOOLTIPS["auto"])
            act_dpi_auto.triggered.connect(
                lambda _c=False, rs=list(sel_rows): self._apply_quick_field_override(rs, target_dpi=0)
            )
            qm_dpi.addAction(act_dpi_auto)
            qm_dpi.addSeparator()
            for dpi_v in (150, 200, 300, 400, 600):
                ad = QAction(f"{dpi_v} DPI Target", self)
                set_action_tooltip(ad, QUICK_DPI_TOOLTIPS[f"dpi:{dpi_v}"])
                ad.triggered.connect(
                    lambda _c=False, rs=list(sel_rows), val=dpi_v: self._apply_quick_field_override(
                        rs, target_dpi=val
                    )
                )
                qm_dpi.addAction(ad)

            qm_fmt = quick_menu.addMenu("Output Format")
            set_menu_tooltip(
                qm_fmt,
                format_tooltip(
                    "Override Output Format",
                    "Choose PDF, Multi-Page TIFF, CBZ image archive, or Extracted Plain Text for only the selected file(s).",
                ),
            )
            for ofmt in (OutputFormat.PDF, OutputFormat.TIFF, OutputFormat.CBZ, OutputFormat.TXT):
                af = QAction(ofmt.label, self)
                set_action_tooltip(af, OUTPUT_FORMAT_TOOLTIPS[ofmt.value])
                af.triggered.connect(
                    lambda _c=False, rs=list(sel_rows), val=ofmt: self._apply_quick_field_override(
                        rs, output_format=val
                    )
                )
                qm_fmt.addAction(af)

            cust_lbl = (
                f"Customize Settings for {n_sel} Selected Files..."
                if n_sel > 1
                else "Customize Settings for This File..."
            )
            act_custom = QAction(cust_lbl, self)
            act_custom.setEnabled(is_idle)
            set_action_tooltip(
                act_custom,
                format_tooltip(
                    "Full Per-File Output Customization",
                    f"Opens the complete 5-tab customization dialog to configure bespoke color, codec, layout, PDF/A, security, or naming overrides exclusively for {'these ' + str(n_sel) + ' selected files' if n_sel > 1 else 'this file'}.",
                    note="Changes apply only to the selected file(s) and do not alter your global active profile.",
                ),
            )
            act_custom.triggered.connect(lambda: self._customize_rows(list(sel_rows)))
            menu.addAction(act_custom)

            act_range = QAction(f"Set Custom Page Range{target_sfx}...", self)
            act_range.setEnabled(is_idle)
            set_action_tooltip(
                act_range,
                format_tooltip(
                    "Set Custom Page Range",
                    "Convert only a specific subset of pages for the selected file(s) instead of the entire document.",
                    details=[
                        "Supported syntax: Single pages ('5'), ranges ('1-20', '30-end'), comma-separated combinations ('1-5, 12, 40-60'), and 'odd' / 'even'.",
                        "Reset: Leave the input blank to restore converting all pages.",
                    ],
                ),
            )
            act_range.triggered.connect(lambda: self._set_rows_page_range(list(sel_rows)))
            menu.addAction(act_range)

            act_copy_ov = QAction("Copy Override Settings", self)
            act_copy_ov.setEnabled(
                primary_item is not None and primary_item.profile_override is not None
            )
            set_action_tooltip(
                act_copy_ov,
                format_tooltip(
                    "Copy Per-File Override Settings",
                    "Copies this file's custom profile override (including any custom page range) into an internal clipboard so you can paste it onto other queue rows.",
                    note="Enabled when the clicked file currently has a per-file override.",
                ),
            )
            act_copy_ov.triggered.connect(lambda: self._copy_override_from_row(primary_row))
            menu.addAction(act_copy_ov)

            paste_name = (
                f" ({self._copied_override_profile.name})"
                if self._copied_override_profile is not None
                else ""
            )
            act_paste_ov = QAction(f"Paste Override Settings{paste_name}{target_sfx}", self)
            act_paste_ov.setEnabled(is_idle and self._copied_override_profile is not None)
            set_action_tooltip(
                act_paste_ov,
                format_tooltip(
                    "Paste Copied Override Settings",
                    "Applies the previously copied per-file override settings onto all currently selected queue row(s).",
                    note="First choose 'Copy Override Settings' on a file with an override to enable this action.",
                ),
            )
            act_paste_ov.triggered.connect(lambda: self._paste_override_to_rows(list(sel_rows)))
            menu.addAction(act_paste_ov)

            if any(it.has_override for it in sel_items):
                act_clear_ov = QAction(f"Clear File Overrides{target_sfx}", self)
                act_clear_ov.setEnabled(is_idle)
                set_action_tooltip(
                    act_clear_ov,
                    format_tooltip(
                        "Clear Per-File Overrides",
                        "Removes per-file profile and page-range overrides from the selected row(s) so they revert to the global active profile.",
                    ),
                )
                act_clear_ov.triggered.connect(lambda: self._set_rows_profile_override(list(sel_rows), None))
                menu.addAction(act_clear_ov)

            menu.addSeparator()

            # --- 3. Checkboxes, Queue Reordering & Re-inspection ---
            act_chk_on = QAction(f"Check Selected{target_sfx}", self)
            act_chk_on.setEnabled(any(not it.checked for it in sel_items))
            set_action_tooltip(
                act_chk_on,
                format_tooltip(
                    "Check Selected Files",
                    "Marks the selected row(s) as checked so they will be included when you click Convert.",
                ),
            )
            act_chk_on.triggered.connect(lambda: self._set_rows_checked(list(sel_rows), True))
            menu.addAction(act_chk_on)

            act_chk_off = QAction(f"Uncheck Selected{target_sfx}", self)
            act_chk_off.setEnabled(any(it.checked for it in sel_items))
            set_action_tooltip(
                act_chk_off,
                format_tooltip(
                    "Uncheck Selected Files",
                    "Unchecks the selected row(s) so they remain in the queue for previewing but are skipped when clicking Convert.",
                ),
            )
            act_chk_off.triggered.connect(lambda: self._set_rows_checked(list(sel_rows), False))
            menu.addAction(act_chk_off)

            act_chk_only = QAction(f"Check Only Selected{target_sfx}", self)
            act_chk_only.setEnabled(len(self.items) > n_sel or any(not it.checked for it in sel_items))
            set_action_tooltip(
                act_chk_only,
                format_tooltip(
                    "Check Only Selected Files",
                    "Checks the selected row(s) and unchecks every other file in the queue for quick focused batch runs.",
                ),
            )
            act_chk_only.triggered.connect(lambda: self._check_only_rows(list(sel_rows)))
            menu.addAction(act_chk_only)

            move_menu = menu.addMenu(f"Move in Queue{target_sfx}")
            move_menu.setEnabled(is_idle and len(self.items) > 1)
            set_menu_tooltip(
                move_menu,
                format_tooltip(
                    "Reorder Files in Queue",
                    "Changes the processing order in which checked files will be converted during a batch run.",
                ),
            )
            can_move_up = is_idle and any(r > idx_i for idx_i, r in enumerate(sel_rows))
            can_move_down = is_idle and any(
                r < len(self.items) - (n_sel - idx_i) for idx_i, r in enumerate(sel_rows)
            )

            act_mv_top = QAction("Move to Top", self)
            act_mv_top.setEnabled(can_move_up)
            set_action_tooltip(
                act_mv_top,
                format_tooltip(
                    "Move to Top of Queue",
                    "Moves the selected file(s) to the very beginning of the conversion queue so they are converted first.",
                ),
            )
            act_mv_top.triggered.connect(lambda: self._move_rows_in_queue(list(sel_rows), "top"))
            move_menu.addAction(act_mv_top)

            act_mv_up = QAction("Move Up", self)
            act_mv_up.setEnabled(can_move_up)
            set_action_tooltip(
                act_mv_up,
                format_tooltip(
                    "Move Up One Position",
                    "Shifts the selected file(s) one row higher in the conversion queue.",
                ),
            )
            act_mv_up.triggered.connect(lambda: self._move_rows_in_queue(list(sel_rows), "up"))
            move_menu.addAction(act_mv_up)

            act_mv_down = QAction("Move Down", self)
            act_mv_down.setEnabled(can_move_down)
            set_action_tooltip(
                act_mv_down,
                format_tooltip(
                    "Move Down One Position",
                    "Shifts the selected file(s) one row lower in the conversion queue.",
                ),
            )
            act_mv_down.triggered.connect(lambda: self._move_rows_in_queue(list(sel_rows), "down"))
            move_menu.addAction(act_mv_down)

            act_mv_bot = QAction("Move to Bottom", self)
            act_mv_bot.setEnabled(can_move_down)
            set_action_tooltip(
                act_mv_bot,
                format_tooltip(
                    "Move to Bottom of Queue",
                    "Moves the selected file(s) to the very end of the conversion queue so they are converted last.",
                ),
            )
            act_mv_bot.triggered.connect(lambda: self._move_rows_in_queue(list(sel_rows), "bottom"))
            move_menu.addAction(act_mv_bot)

            act_reinspect = QAction(f"Re-inspect Selected{target_sfx}", self)
            act_reinspect.setEnabled(is_idle and self.engine.is_available())
            set_action_tooltip(
                act_reinspect,
                format_tooltip(
                    "Re-inspect Source DjVu Metadata",
                    "Re-runs DjVuLibre structural inspection (page count, dimensions, color/MRC chunks, DPI, bookmarks, and OCR text availability) for the selected file(s).",
                    note="Useful if the source file was modified on disk or previously failed inspection before DjVuLibre was configured.",
                ),
            )
            act_reinspect.triggered.connect(lambda: self._reinspect_rows(list(sel_rows)))
            menu.addAction(act_reinspect)

            menu.addSeparator()

            # --- 4. Open, Explorer & Clipboard Utilities ---
            act_open_src = QAction("Open Source DjVu", self)
            act_open_src.setEnabled(primary_item is not None and primary_item.source_path.is_file())
            set_action_tooltip(
                act_open_src,
                format_tooltip(
                    "Open Source DjVu File",
                    "Launches the original .djvu/.djv document in your system's default DjVu viewer application.",
                ),
            )
            act_open_src.triggered.connect(
                lambda: self._open_file(primary_item.source_path) if primary_item else None
            )
            menu.addAction(act_open_src)

            act_reveal_src = QAction("Show Source in Explorer", self)
            act_reveal_src.setEnabled(primary_item is not None and primary_item.source_path.exists())
            set_action_tooltip(
                act_reveal_src,
                format_tooltip(
                    "Show Source File in File Explorer",
                    "Opens Windows File Explorer to the folder containing the original DjVu file and highlights it.",
                ),
            )
            act_reveal_src.triggered.connect(
                lambda: self._reveal_in_explorer(primary_item.source_path) if primary_item else None
            )
            menu.addAction(act_reveal_src)

            has_out = bool(
                primary_item is not None
                and primary_item.result.output_path is not None
                and primary_item.result.output_path.is_file()
            )
            if has_out and primary_item is not None and primary_item.result.output_path is not None:
                out_p = primary_item.result.output_path
                act_open_out = QAction("Open Converted Output", self)
                set_action_tooltip(
                    act_open_out,
                    format_tooltip(
                        "Open Converted Output File",
                        f"Opens the newly converted file ({out_p.name}) in your default system viewer.",
                    ),
                )
                act_open_out.triggered.connect(lambda _c=False, p=out_p: self._open_file(p))
                menu.addAction(act_open_out)

                act_reveal_out = QAction("Show Output in Explorer", self)
                set_action_tooltip(
                    act_reveal_out,
                    format_tooltip(
                        "Show Converted Output in File Explorer",
                        f"Opens Windows File Explorer directly to {out_p.parent} and selects {out_p.name}.",
                    ),
                )
                act_reveal_out.triggered.connect(lambda _c=False, p=out_p: self._reveal_in_explorer(p))
                menu.addAction(act_reveal_out)

            copy_path_lbl = f"Copy File Paths ({n_sel})" if n_sel > 1 else "Copy File Path"
            act_copy_paths = QAction(copy_path_lbl, self)
            set_action_tooltip(
                act_copy_paths,
                format_tooltip(
                    "Copy Source File Path(s)",
                    f"Copies the full Windows file path{'s (one per line)' if n_sel > 1 else ''} of the selected DjVu file{'s' if n_sel > 1 else ''} to the system clipboard.",
                ),
            )
            act_copy_paths.triggered.connect(lambda: self._copy_paths_for_rows(list(sel_rows)))
            menu.addAction(act_copy_paths)

            menu.addSeparator()

        # --- 5. Remove Selected & Queue Cleanup ---
        if n_sel > 0:
            rem_lbl = f"Remove Selected ({n_sel})" if n_sel > 1 else "Remove from Queue"
            act_rem_sel = QAction(rem_lbl, self)
            act_rem_sel.setShortcut(QKeySequence(Qt.Key.Key_Delete))
            act_rem_sel.setEnabled(is_idle)
            set_action_tooltip(
                act_rem_sel,
                format_tooltip(
                    "Remove from Conversion Queue",
                    f"Removes the selected {'files (' + str(n_sel) + ')' if n_sel > 1 else 'file'} from the queue list without deleting any files on disk.",
                    note="Shortcut: Delete key.",
                ),
            )
            act_rem_sel.triggered.connect(lambda: self._remove_rows(list(sel_rows)))
            menu.addAction(act_rem_sel)

        failed_rows = [
            i for i, it in enumerate(self.items)
            if it.status == QueueStatus.FAILED
            or (it.info is not None and (it.info.inspect_error or it.page_count <= 0))
        ]
        completed_rows = [
            i for i, it in enumerate(self.items) if it.status == QueueStatus.COMPLETED
        ]

        act_rem_failed = QAction(
            f"Remove Failed Files ({len(failed_rows)})" if failed_rows else "Remove Failed Files",
            self,
        )
        act_rem_failed.setEnabled(is_idle and len(failed_rows) > 0)
        set_action_tooltip(
            act_rem_failed,
            format_tooltip(
                "Remove All Failed Files",
                "Clears every file in the queue that failed inspection or conversion (original files on disk are not deleted).",
                note="Enabled when at least one failed row exists and conversion is idle.",
            ),
        )
        act_rem_failed.triggered.connect(lambda: self._remove_rows(failed_rows))
        menu.addAction(act_rem_failed)

        act_rem_comp = QAction(
            f"Remove Completed Files ({len(completed_rows)})"
            if completed_rows
            else "Remove Completed Files",
            self,
        )
        act_rem_comp.setEnabled(is_idle and len(completed_rows) > 0)
        set_action_tooltip(
            act_rem_comp,
            format_tooltip(
                "Remove All Completed Files",
                "Removes already-completed rows from the queue and Results tables so only pending or failed files remain.",
                note="Output files already saved on disk remain untouched.",
            ),
        )
        act_rem_comp.triggered.connect(lambda: self._remove_rows(completed_rows))
        menu.addAction(act_rem_comp)

        menu.exec(self.tbl_queue.viewport().mapToGlobal(pos))

    # --- Bulk & Per-File Context Menu Handlers ---

    def _refresh_after_rows_override_change(self, rows: List[int]) -> None:
        for r in rows:
            if 0 <= r < len(self.items):
                self._update_row_widgets(r)
        prev_row = self._active_preview_row()
        if prev_row in rows and 0 <= prev_row < len(self.items):
            self.preview_panel.refresh_metadata_only(self.options_for_item(self.items[prev_row]))
        self._refresh_all_summaries()

    def _set_rows_profile_override(
        self, rows: List[int], profile: Optional[OutputProfile]
    ) -> None:
        if self._batch_worker is not None or not rows:
            return
        for r in rows:
            if 0 <= r < len(self.items):
                self.items[r].profile_override = profile.clone() if profile is not None else None
                self.items[r].options_dirty = True
        self._refresh_after_rows_override_change(rows)

    def _apply_quick_field_override(
        self,
        rows: List[int],
        quality: Optional[QualityPreset] = None,
        color_mode: Optional[ColorMode] = None,
        page_size_mode: Optional[PageSizeMode] = None,
        target_dpi: Optional[int] = None,
        output_format: Optional[OutputFormat] = None,
    ) -> None:
        if self._batch_worker is not None or not rows:
            return
        for r in rows:
            if not (0 <= r < len(self.items)):
                continue
            it = self.items[r]
            ov = (
                it.profile_override.clone()
                if it.profile_override is not None
                else self.active_profile.clone(
                    new_id="quick_override", new_name="Quick Override", is_builtin=False
                )
            )
            ov.is_builtin = False
            if ov.id == DEFAULT_PROFILE_ID or any(
                b.id == ov.id for b in self.profile_manager.builtin_profiles()
            ):
                ov.id = "quick_override"

            if quality is not None:
                ov.quality = quality
            if color_mode is not None:
                ov.color_mode = color_mode
            if page_size_mode is not None:
                ov.page_size_mode = page_size_mode
            if target_dpi is not None:
                if target_dpi <= 0:
                    ov.resolution_mode = ResolutionMode.AUTO
                    ov.custom_mask_dpi = 0
                    ov.custom_bg_dpi = 0
                else:
                    ov.resolution_mode = ResolutionMode.TARGET_DPI
                    ov.target_dpi = target_dpi
            if output_format is not None:
                ov.output_format = output_format

            if not ov.page_range.strip() and ov.matches_settings(self.active_profile):
                it.profile_override = None
            else:
                if ov.id == "quick_override":
                    tags = [t for t in ov.short_summary_tags() if not t.startswith("Pages:")]
                    if ov.quality != self.active_profile.quality:
                        tags.insert(0, ov.quality.label)
                    ov.name = " • ".join(tags[:3]) if tags else ov.quality.label
                it.profile_override = ov
            it.options_dirty = True
        self._refresh_after_rows_override_change(rows)

    def _customize_rows(self, rows: List[int]) -> None:
        valid_rows = [r for r in rows if 0 <= r < len(self.items)]
        if not valid_rows or self._batch_worker is not None:
            return
        first_item = self.items[valid_rows[0]]
        base = (
            first_item.profile_override
            if first_item.profile_override is not None
            else self.active_profile
        )
        title_label = (
            first_item.filename
            if len(valid_rows) == 1
            else f"{len(valid_rows)} Selected Files"
        )
        dlg = OutputCustomizationDialog(
            profile_manager=self.profile_manager,
            current_profile=base,
            parent=self,
            per_file_name=title_label,
            jbig2_available=self.engine.is_jbig2_available(),
            djvulibre_dir=self.engine.djvulibre_dir,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        self._populate_quick_profile_combo(select_id=self.active_profile.id)
        self._persist_profile_state()
        if accepted:
            res_prof = dlg.result_profile
            # If user tweaked a built-in profile without saving as custom, summarize its active tags
            matched_saved = self.profile_manager.get_by_id(res_prof.id)
            if matched_saved is not None and not res_prof.matches_settings(matched_saved):
                tags = [t for t in res_prof.short_summary_tags() if not t.startswith("Pages:")]
                res_prof = res_prof.clone(
                    new_id="custom_override",
                    new_name=f"{res_prof.name} ({', '.join(tags[:2])})" if tags else f"{res_prof.name}*",
                    is_builtin=False,
                )
            for r in valid_rows:
                self.items[r].profile_override = res_prof.clone()
                self.items[r].options_dirty = True
            self._refresh_after_rows_override_change(valid_rows)

    def _set_rows_page_range(self, rows: List[int]) -> None:
        valid_rows = [r for r in rows if 0 <= r < len(self.items)]
        if not valid_rows or self._batch_worker is not None:
            return
        first_item = self.items[valid_rows[0]]
        cur_range = (
            first_item.profile_override.page_range
            if first_item.profile_override is not None
            else self.active_profile.page_range
        )
        hdr_title = (
            f"Page Range — {first_item.filename}"
            if len(valid_rows) == 1
            else f"Page Range — {len(valid_rows)} Selected Files"
        )
        page_hint = (
            f"out of {first_item.page_count or '?'}"
            if len(valid_rows) == 1
            else f"for {len(valid_rows)} selected files"
        )
        txt, ok = QInputDialog.getText(
            self,
            hdr_title,
            f"Enter pages to convert {page_hint} (leave blank for all):\n"
            "Examples: 1-20, 25, 30-end, odd, even",
            text=cur_range,
        )
        if not ok:
            return
        clean_range = txt.strip()
        for r in valid_rows:
            it = self.items[r]
            cur_p = (
                it.profile_override.clone()
                if it.profile_override is not None
                else self.active_profile.clone()
            )
            cur_p.page_range = clean_range
            if not cur_p.page_range and cur_p.matches_settings(self.active_profile):
                it.profile_override = None
            else:
                it.profile_override = cur_p
            it.options_dirty = True
        self._refresh_after_rows_override_change(valid_rows)

    def _copy_override_from_row(self, row: int) -> None:
        if 0 <= row < len(self.items) and self.items[row].profile_override is not None:
            self._copied_override_profile = self.items[row].profile_override.clone()

    def _paste_override_to_rows(self, rows: List[int]) -> None:
        if self._copied_override_profile is None or self._batch_worker is not None:
            return
        self._set_rows_profile_override(rows, self._copied_override_profile.clone())

    def _set_rows_checked(self, rows: List[int], checked: bool) -> None:
        for r in rows:
            if 0 <= r < len(self.items):
                self.items[r].checked = checked
                cell = self.tbl_queue.item(r, 0)
                if cell is not None:
                    cell.setData(ROLE_CHECKED, checked)
        self.tbl_queue.viewport().update()
        self._update_header_checkbox()
        self._refresh_all_summaries()

    def _check_only_rows(self, rows: List[int]) -> None:
        target_set = set(rows)
        for i, it in enumerate(self.items):
            it.checked = i in target_set
            cell = self.tbl_queue.item(i, 0)
            if cell is not None:
                cell.setData(ROLE_CHECKED, it.checked)
        self.tbl_queue.viewport().update()
        self._update_header_checkbox()
        self._refresh_all_summaries()

    def _move_rows_in_queue(self, rows: List[int], direction: str) -> None:
        if self._batch_worker is not None or not rows or len(self.items) <= 1:
            return
        sel_set = {r for r in rows if 0 <= r < len(self.items)}
        if not sel_set:
            return
        selected_ids = [self.items[r].id for r in sorted(sel_set)]
        cur_row = self.tbl_queue.currentRow()
        cur_id = self.items[cur_row].id if 0 <= cur_row < len(self.items) else selected_ids[0]

        n = len(self.items)
        if direction == "top":
            moved = [self.items[i] for i in range(n) if i in sel_set]
            rest = [self.items[i] for i in range(n) if i not in sel_set]
            self.items = moved + rest
        elif direction == "bottom":
            moved = [self.items[i] for i in range(n) if i in sel_set]
            rest = [self.items[i] for i in range(n) if i not in sel_set]
            self.items = rest + moved
        elif direction == "up":
            for i in range(1, n):
                if i in sel_set and (i - 1) not in sel_set:
                    self.items[i - 1], self.items[i] = self.items[i], self.items[i - 1]
                    sel_set.remove(i)
                    sel_set.add(i - 1)
        elif direction == "down":
            for i in range(n - 2, -1, -1):
                if i in sel_set and (i + 1) not in sel_set:
                    self.items[i + 1], self.items[i] = self.items[i], self.items[i + 1]
                    sel_set.remove(i)
                    sel_set.add(i + 1)

        self._sync_all_table_rows()
        self._select_queue_rows_by_ids(selected_ids, current_id=cur_id)
        self._refresh_all_summaries()

    def _reinspect_rows(self, rows: List[int]) -> None:
        if self._batch_worker is not None or not self.engine.is_available():
            return
        started_any = False
        for r in rows:
            if 0 <= r < len(self.items):
                it = self.items[r]
                it.status = QueueStatus.INSPECTING
                it.info = None
                it.result = ConversionResult()
                self._update_row_widgets(r)
                self._start_inspection(it)
                started_any = True
        if started_any:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
            prev_row = self._active_preview_row()
            if prev_row in rows and 0 <= prev_row < len(self.items):
                self.preview_panel.set_queue_item(
                    self.items[prev_row], self.options_for_item(self.items[prev_row])
                )
            self._refresh_all_summaries()

    def _open_row_in_output_preview(self, row: int) -> None:
        if not (0 <= row < len(self.items)):
            return
        if self.tbl_queue.currentRow() != row:
            self.tbl_queue.selectRow(row)
        else:
            self.preview_panel.set_queue_item(
                self.items[row], self.options_for_item(self.items[row])
            )
        self.preview_panel.open_output_preview()

    def _copy_paths_for_rows(self, rows: List[int]) -> None:
        paths = [
            _normalize_win_path(self.items[r].source_path)
            for r in rows
            if 0 <= r < len(self.items)
        ]
        if paths:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText("\n".join(paths))

    def _convert_selected_rows_now(self, rows: List[int]) -> None:
        if self._batch_worker is not None:
            return
        target_items = [
            self.items[r]
            for r in rows
            if 0 <= r < len(self.items)
            and self.items[r].info is not None
            and not self.items[r].info.inspect_error
            and self.items[r].page_count > 0
        ]
        if target_items:
            self._start_conversion_for_items(target_items)

    def _start_inspection(self, item: QueueItem) -> None:
        worker = FileInspectorWorker(self.engine, item.id, item.source_path)
        worker.signals.inspected.connect(self._on_file_inspected)
        self._inspect_pool.start(worker)

    def _on_file_inspected(self, item_id: str, info: DjVuFileInfo) -> None:
        item = self._item_by_id.get(item_id)
        if item is None:
            return
        item.info = info
        if item.status == QueueStatus.INSPECTING:
            if info.inspect_error or info.page_count <= 0:
                item.status = QueueStatus.FAILED
                item.result.error_message = info.inspect_error or "Unreadable DjVu file"
                item.result.notes = f"Failed inspection: {item.result.error_message}"
            else:
                item.status = QueueStatus.QUEUED

        row = self._row_index_for_id(item_id)
        if row >= 0:
            self._update_row_widgets(row)

        prev_row = self._active_preview_row()
        if prev_row >= 0 and prev_row < len(self.items) and self.items[prev_row].id == item_id:
            self.preview_panel.set_queue_item(item, self.options_for_item(item))

        self._stop_spinner_if_idle()
        self._refresh_all_summaries()

    def _stop_spinner_if_idle(self) -> None:
        any_spinning = any(
            it.status in (QueueStatus.INSPECTING, QueueStatus.CONVERTING) for it in self.items
        )
        if not any_spinning and self._batch_worker is None:
            self._anim_timer.stop()

    def _remove_rows(self, rows_to_remove: List[int]) -> None:
        if self._batch_worker is not None or not rows_to_remove:
            return
        unique_desc = sorted({r for r in rows_to_remove if 0 <= r < len(self.items)}, reverse=True)
        if not unique_desc:
            return
        anchor = unique_desc[-1]

        self.tbl_queue.blockSignals(True)
        self.tbl_results.blockSignals(True)
        try:
            for r in unique_desc:
                removed = self.items.pop(r)
                self._item_by_id.pop(removed.id, None)
                self.tbl_queue.removeRow(r)
                self.tbl_results.removeRow(r)
        finally:
            self.tbl_queue.blockSignals(False)
            self.tbl_results.blockSignals(False)

        if self.items:
            next_row = min(anchor, len(self.items) - 1)
            self.tbl_queue.selectRow(next_row)
        else:
            self.preview_panel.set_queue_item(None, self.current_conversion_options())

        self._stop_spinner_if_idle()
        self._update_header_checkbox()
        self._refresh_all_summaries()

    def remove_selected_items(self) -> None:
        if self._batch_worker is not None:
            return
        self._remove_rows(self._selected_queue_rows())

    def clear_all_items(self) -> None:
        if self._batch_worker is not None:
            return
        self.items.clear()
        self._item_by_id.clear()
        self.tbl_queue.setRowCount(0)
        self.tbl_results.setRowCount(0)
        self.preview_panel.set_queue_item(None, self.current_conversion_options())
        self.bar_overall.setValue(0)
        self._update_header_checkbox()
        self._refresh_all_summaries()

    # --- Table Row Creation & Synchronization ---

    def _row_index_for_id(self, item_id: str) -> int:
        for i, it in enumerate(self.items):
            if it.id == item_id:
                return i
        return -1

    def _append_table_rows_for_item(self, item: QueueItem) -> None:
        row = self.tbl_queue.rowCount()
        self.tbl_queue.insertRow(row)
        self.tbl_results.insertRow(row)

        for col in range(8):
            q_cell = QTableWidgetItem()
            if col in (2, 5, 6):
                q_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl_queue.setItem(row, col, q_cell)

        for col in range(6):
            r_cell = QTableWidgetItem()
            if col == 2:
                r_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl_results.setItem(row, col, r_cell)

        self._update_row_widgets(row)

    def _sync_all_table_rows(self) -> None:
        for r in range(len(self.items)):
            self._update_row_widgets(r)

    def _update_row_widgets(self, row: int) -> None:
        if row < 0 or row >= len(self.items):
            return
        item = self.items[row]
        opts = self.options_for_item(item)
        info = item.info

        # --- Queue Table (8 columns) ---
        c0 = self.tbl_queue.item(row, 0)
        c0.setData(ROLE_CHECKED, item.checked)
        c0.setToolTip(
            format_tooltip(
                "Included in Batch" if item.checked else "Excluded from Batch",
                f"Click to {'uncheck and skip' if item.checked else 'check and include'} '{item.filename}' when clicking Convert.",
            )
        )

        c1 = self.tbl_queue.item(row, 1)
        tip_lines = [str(item.source_path)]
        if info and item.page_count > 0:
            tip_lines.append(
                f"Incoming DjVu: {format_bytes(info.file_size_bytes)}  •  {info.page_count:,} pages"
            )
            tip_lines.append(f"Page Size: {info.page_size_detailed}")
            tip_lines.append(f"Color / Layers: {info.color_detailed}  •  {info.dpi_detailed}")
        if item.has_override and item.profile_override is not None:
            ov_tag = item.profile_override.name
            if item.profile_override.page_range.strip():
                ov_tag += f", p.{item.profile_override.page_range.strip()}"
            c1.setText(f"{item.filename}  [{ov_tag}]")
            tip_lines.append(f"Per-file override: {ov_tag}")
        else:
            c1.setText(item.filename)
            tip_lines.append("Right-click to assign a per-file profile or page range")
        c1.setToolTip("\n".join(tip_lines))

        c2 = self.tbl_queue.item(row, 2)
        if info and item.page_count > 0:
            c2.setText(f"{item.page_count:,}")
            range_str = opts.profile.page_range.strip()
            range_note = f"Active page range filter: {range_str}" if range_str else "All pages will be converted."
            c2.setToolTip(
                format_tooltip(
                    f"{item.page_count:,} Total Page{'s' if item.page_count != 1 else ''}",
                    range_note,
                    details=[
                        f"Searchable OCR text: {info.text_page_count:,} of {info.page_count:,} pages",
                        f"Embedded bookmarks: {info.bookmark_count:,}",
                    ],
                )
            )
        else:
            c2.setText("…")
            c2.setToolTip("Inspecting page count…")

        c3 = self.tbl_queue.item(row, 3)
        if info and item.page_count > 0:
            c3.setText(info.page_size_compact)
            c3.setToolTip(info.page_size_detailed)
        else:
            c3.setText("…")
            c3.setToolTip("Inspecting page dimensions…")

        c4 = self.tbl_queue.item(row, 4)
        if info and item.page_count > 0:
            c4.setText(info.color_table_cell)
            c4.setToolTip(info.color_detailed)
        else:
            c4.setText("…")
            c4.setToolTip("Inspecting color & layer encoding…")

        c5 = self.tbl_queue.item(row, 5)
        if info and item.page_count > 0:
            c5.setText(info.dpi_table_cell)
            c5.setToolTip(info.dpi_detailed)
        else:
            c5.setText("…")
            c5.setToolTip("Inspecting scan DPI…")

        c6 = self.tbl_queue.item(row, 6)
        if info and not info.inspect_error and item.page_count > 0:
            out_bytes, is_exact = item.effective_output_bytes(opts)
            c6.setText(format_bytes(out_bytes) if is_exact else f"~{format_bytes(out_bytes)}")
            fmt_lbl = opts.profile.output_format.value.upper()
            kind_lbl = f"Actual {fmt_lbl}" if is_exact else f"Estimated {fmt_lbl}"
            c6.setToolTip(
                f"Incoming DjVu: {format_bytes(info.file_size_bytes)}\n"
                f"{kind_lbl}: {format_bytes(out_bytes)}"
            )
        elif info and (info.inspect_error or item.page_count <= 0):
            c6.setText("—")
            c6.setToolTip(info.inspect_error or "Unreadable DjVu file")
        else:
            c6.setText("…")
            c6.setToolTip("Estimating output size…")

        c7 = self.tbl_queue.item(row, 7)
        c7.setText(item.status.display_text)
        c7.setData(ROLE_STATUS, item.status.value)
        c7.setData(ROLE_PROGRESS, item.progress)
        status_tip_detail = item.result.notes or item.result.error_message or ""
        if item.status == QueueStatus.CONVERTING:
            c7.setToolTip(f"Converting: {item.progress}% complete")
        elif item.status == QueueStatus.PAUSED:
            c7.setToolTip(f"Paused at {item.progress}% — click Resume to continue")
        elif status_tip_detail:
            c7.setToolTip(f"Status: {item.status.display_text}\n{status_tip_detail}")
        else:
            c7.setToolTip(f"Status: {item.status.display_text}")

        # --- Results Table ---
        r0 = self.tbl_results.item(row, 0)
        r0.setText(item.filename)
        r0.setToolTip(
            f"Output: {item.result.output_path}\nDouble-click to open, or right-click for Explorer options."
            if item.result.output_path
            else f"Source: {item.source_path}"
        )
        r0.setData(ROLE_STATUS, item.status.value)
        r0.setData(ROLE_IS_RESULTS_TABLE, True)

        r1 = self.tbl_results.item(row, 1)
        if item.status == QueueStatus.CONVERTING:
            r1.setText(f"Converting ({item.progress}%)")
            r1.setToolTip(f"Actively converting ({item.progress}% complete)")
        else:
            r1.setText(item.status.display_text)
            r1.setToolTip(
                f"Status: {item.status.display_text}\n{item.result.error_message}"
                if item.result.error_message
                else f"Status: {item.status.display_text}"
            )

        r2 = self.tbl_results.item(row, 2)
        if item.status == QueueStatus.COMPLETED and item.result.output_size_bytes > 0:
            r2.setText(format_bytes(item.result.output_size_bytes))
            if info and info.file_size_bytes > 0:
                delta = int(
                    round(
                        ((item.result.output_size_bytes - info.file_size_bytes) / float(info.file_size_bytes))
                        * 100
                    )
                )
                sign = "+" if delta > 0 else ""
                r2.setToolTip(
                    f"Final Output Size: {format_bytes(item.result.output_size_bytes)} ({item.result.output_size_bytes:,} bytes)\n"
                    f"Source DjVu Size: {format_bytes(info.file_size_bytes)} ({sign}{delta}%)"
                )
            else:
                r2.setToolTip(
                    f"Final Output Size: {format_bytes(item.result.output_size_bytes)} ({item.result.output_size_bytes:,} bytes)"
                )
        else:
            r2.setText("—")
            r2.setToolTip("Final output size will appear here after conversion completes.")

        r3 = self.tbl_results.item(row, 3)
        r3.setData(ROLE_PRESERVED, item.result.text_preserved.value)
        r3.setText("")
        if item.result.text_preserved == PreservedState.YES:
            r3.setToolTip(f"Preserved searchable text on {item.result.preserved_text_pages:,} page(s)")
        elif item.result.text_preserved == PreservedState.NONE_IN_SOURCE:
            r3.setToolTip("Source DjVu had no embedded searchable text layer")
        elif item.result.text_preserved == PreservedState.DISABLED:
            r3.setToolTip("Searchable text preservation was unchecked or unsupported for this output format")
        elif item.result.text_preserved == PreservedState.NO:
            r3.setToolTip("Embedded text could not be preserved for this document")
        else:
            r3.setToolTip("Pending conversion")

        r4 = self.tbl_results.item(row, 4)
        r4.setData(ROLE_PRESERVED, item.result.bookmarks_preserved.value)
        r4.setText("")
        if item.result.bookmarks_preserved == PreservedState.YES:
            r4.setToolTip(f"Preserved {item.result.preserved_bookmark_count:,} bookmark(s)")
        elif item.result.bookmarks_preserved == PreservedState.NONE_IN_SOURCE:
            r4.setToolTip("Source DjVu had no embedded bookmarks")
        elif item.result.bookmarks_preserved == PreservedState.DISABLED:
            r4.setToolTip("Bookmark preservation was unchecked or unsupported for this output format")
        elif item.result.bookmarks_preserved == PreservedState.NO:
            r4.setToolTip("Embedded bookmarks could not be preserved for this document")
        else:
            r4.setToolTip("Pending conversion")

        r5 = self.tbl_results.item(row, 5)
        if item.status == QueueStatus.CONVERTING:
            r5.setText("Converting...")
            r5.setToolTip("Conversion is currently in progress.")
        elif item.result.notes:
            r5.setText(item.result.notes)
            r5.setToolTip(item.result.notes)
        else:
            r5.setText("—")
            r5.setToolTip("Conversion diagnostics, codecs, and elapsed time will appear here once finished.")

    # --- Checkbox & Selection Events ---

    def _on_row_checkbox_toggled(self, row: int, checked: bool) -> None:
        if 0 <= row < len(self.items):
            self.items[row].checked = checked
            self._update_header_checkbox()
            self._refresh_all_summaries()

    def _toggle_all_checked(self, checked: bool) -> None:
        for i, it in enumerate(self.items):
            it.checked = checked
            cell = self.tbl_queue.item(i, 0)
            if cell is not None:
                cell.setData(ROLE_CHECKED, checked)
        self.tbl_queue.viewport().update()
        self._update_header_checkbox()
        self._refresh_all_summaries()

    def _update_header_checkbox(self) -> None:
        if not self.items:
            self.queue_header.set_check_state(False, False)
            return
        checked_cnt = sum(1 for it in self.items if it.checked)
        if checked_cnt == 0:
            self.queue_header.set_check_state(False, False)
        elif checked_cnt == len(self.items):
            self.queue_header.set_check_state(True, False)
        else:
            self.queue_header.set_check_state(False, True)

    def _on_queue_selection_changed(self) -> None:
        sel_rows = self._selected_queue_rows()
        prev_row = self._active_preview_row()
        is_idle = self._batch_worker is None
        self.btn_remove.setEnabled(is_idle and len(sel_rows) > 0)
        if 0 <= prev_row < len(self.items):
            if self.tbl_results.currentRow() != prev_row:
                self.tbl_results.blockSignals(True)
                self.tbl_results.selectRow(prev_row)
                self.tbl_results.blockSignals(False)
            self.preview_panel.set_queue_item(
                self.items[prev_row], self.options_for_item(self.items[prev_row])
            )
        else:
            self.preview_panel.set_queue_item(None, self.current_conversion_options())
        self._refresh_live_impact_panel()

    def _on_results_selection_changed(self) -> None:
        row = self.tbl_results.currentRow()
        if 0 <= row < len(self.items) and self._active_preview_row() != row:
            self.tbl_queue.selectRow(row)

    def _on_options_changed(self, *_args) -> None:
        self._sync_all_table_rows()
        prev_row = self._active_preview_row()
        if 0 <= prev_row < len(self.items):
            self.preview_panel.refresh_metadata_only(self.options_for_item(self.items[prev_row]))
        else:
            self.preview_panel.refresh_metadata_only(self.current_conversion_options())
        self._refresh_all_summaries()

    def _browse_output_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Output Folder for PDFs",
            self.txt_output_folder.text().strip() or str(Path.home()),
        )
        if chosen:
            self.txt_output_folder.setText(os.path.normpath(chosen))

    # --- Live Summary, Quick Overrides Impact & Action Controls ---

    def _refresh_live_impact_panel(self) -> None:
        opts = self.current_conversion_options()
        prof = opts.profile
        fmt_upper = prof.output_format.value.upper()

        sel_rows = self._selected_queue_rows()
        valid_sel_items = [
            self.items[r]
            for r in sel_rows
            if self.items[r].info is not None
            and not self.items[r].info.inspect_error
            and self.items[r].page_count > 0
        ]
        prev_row = self._active_preview_row()
        sel_item = self.items[prev_row] if 0 <= prev_row < len(self.items) else None
        checked_inspected = [
            it for it in self.items
            if it.checked and it.info and not it.info.inspect_error and it.page_count > 0
        ]

        if len(valid_sel_items) > 1:
            src_tot = max(1, sum(it.info.file_size_bytes for it in valid_sel_items if it.info))
            out_pairs = [it.effective_output_bytes(self.options_for_item(it)) for it in valid_sel_items]
            out_tot = sum(b for b, _ in out_pairs)
            all_exact = all(ex for _, ex in out_pairs)
            approx_prefix = "" if all_exact else "~"
            delta_pct = int(round(((out_tot - src_tot) / float(src_tot)) * 100))
            self.lbl_impact_primary.setText(
                f"Selected ({len(valid_sel_items)} files): {format_bytes(src_tot)} DjVu  →  {approx_prefix}{format_bytes(out_tot)} {fmt_upper}"
            )
            all_lossless = all(
                self.options_for_item(it).quality == QualityPreset.MATCH_SOURCE
                and bool(it.info and it.info.can_match_source)
                for it in valid_sel_items
            )
            self._set_impact_delta_badge(delta_pct, all_lossless)
            ov_cnt = sum(1 for it in valid_sel_items if it.has_override)
            if ov_cnt > 0:
                self.lbl_impact_secondary.setText(
                    f"{ov_cnt} of {len(valid_sel_items)} selected file(s) have per-file overrides • Right-click to edit"
                )
            else:
                self.lbl_impact_secondary.setText(
                    f"{prof.quality.label}  •  {prof.color_mode.label}  •  Right-click to bulk override"
                )
        elif sel_item is not None and sel_item.info is not None and not sel_item.info.inspect_error and sel_item.page_count > 0:
            item_opts = self.options_for_item(sel_item)
            item_fmt = item_opts.profile.output_format.value.upper()
            src_b = max(1, sel_item.info.file_size_bytes)
            out_b, is_exact = sel_item.effective_output_bytes(item_opts)
            delta_pct = int(round(((out_b - src_b) / float(src_b)) * 100))
            scope_prefix = "Selected" if not sel_item.has_override else "Selected (override)"
            approx_prefix = "" if is_exact else "~"
            self.lbl_impact_primary.setText(
                f"{scope_prefix}: {format_bytes(src_b)} DjVu  →  {approx_prefix}{format_bytes(out_b)} {item_fmt}"
            )
            self._set_impact_delta_badge(delta_pct, item_opts.quality == QualityPreset.MATCH_SOURCE and sel_item.info.can_match_source)
            self.lbl_impact_secondary.setText(
                self._describe_effective_pipeline(sel_item.info, item_opts)
            )
        elif checked_inspected:
            src_tot = max(1, sum(it.info.file_size_bytes for it in checked_inspected if it.info))
            out_pairs = [it.effective_output_bytes(self.options_for_item(it)) for it in checked_inspected]
            est_tot = sum(b for b, _ in out_pairs)
            all_exact = all(ex for _, ex in out_pairs)
            approx_prefix = "" if all_exact else "~"
            delta_pct = int(round(((est_tot - src_tot) / float(src_tot)) * 100))
            self.lbl_impact_primary.setText(
                f"Batch ({len(checked_inspected)}): {format_bytes(src_tot)} DjVu  →  {approx_prefix}{format_bytes(est_tot)} {fmt_upper}"
            )
            all_lossless = opts.quality == QualityPreset.MATCH_SOURCE and all(
                it.info.can_match_source for it in checked_inspected if it.info
            )
            self._set_impact_delta_badge(delta_pct, all_lossless)
            unmatched = sum(1 for it in checked_inspected if it.info and not it.info.can_match_source)
            if opts.quality == QualityPreset.MATCH_SOURCE and unmatched > 0:
                self.lbl_impact_secondary.setText(
                    f"{unmatched}/{len(checked_inspected)} file(s) use IW44/MRC layers → High quality fallback."
                )
            else:
                self.lbl_impact_secondary.setText(
                    f"{prof.quality.label}  •  {prof.color_mode.label}  •  {prof.page_size_mode.label}"
                )
        elif sel_item is not None and sel_item.info is not None and (sel_item.info.inspect_error or sel_item.page_count <= 0):
            self.lbl_impact_badge.setText("Failed")
            self.lbl_impact_badge.setStyleSheet(
                "font-size: 10.5px; font-weight: 600; padding: 1px 7px; border-radius: 8px; "
                "background: #FEE2E2; color: #B91C1C; border: none;"
            )
            self.lbl_impact_primary.setText("Selected file failed inspection")
            self.lbl_impact_secondary.setText(sel_item.info.inspect_error or "Unreadable DjVu file")
        elif self.items:
            self.lbl_impact_badge.setText("Inspecting…")
            self.lbl_impact_badge.setStyleSheet(
                "font-size: 10.5px; font-weight: 600; padding: 1px 7px; border-radius: 8px; "
                "background: #EFF6FF; color: #1D4ED8; border: none;"
            )
            self.lbl_impact_primary.setText("Inspecting incoming DjVu structure…")
            self.lbl_impact_secondary.setText("Page dimensions, DPI, and layer codecs will appear shortly.")
        else:
            self.lbl_impact_badge.setText(fmt_upper)
            self.lbl_impact_badge.setStyleSheet(
                "font-size: 10.5px; font-weight: 600; padding: 1px 7px; border-radius: 8px; "
                "background: #E2E8F0; color: #334155; border: none;"
            )
            self.lbl_impact_primary.setText("Add DjVu files to preview live size & codec impact")
            self.lbl_impact_secondary.setText(
                f"Active: {prof.quality.label}  •  {prof.color_mode.label}"
            )

    def _set_impact_delta_badge(self, delta_pct: int, is_lossless_match: bool) -> None:
        if delta_pct <= -5:
            txt = f"{abs(delta_pct)}% smaller"
            bg, fg = "#DCFCE7", "#15803D"
        elif abs(delta_pct) < 5:
            txt = "Lossless ~1:1" if is_lossless_match else "~Same size"
            bg, fg = "#DBEAFE", "#1D4ED8"
        else:
            txt = f"+{delta_pct}% vs DjVu"
            bg, fg = ("#DBEAFE", "#1E40AF") if is_lossless_match else ("#FEF3C7", "#B45309")
        self.lbl_impact_badge.setText(txt)
        self.lbl_impact_badge.setStyleSheet(
            f"font-size: 10.5px; font-weight: 600; padding: 1px 7px; border-radius: 8px; "
            f"background: {bg}; color: {fg}; border: none;"
        )

    @staticmethod
    def _describe_effective_pipeline(info: DjVuFileInfo, opts: ConversionOptions) -> str:
        prof = opts.profile
        parts: List[str] = []

        if prof.output_format != OutputFormat.PDF:
            parts.append(prof.output_format.label)
        elif opts.quality == QualityPreset.MATCH_SOURCE:
            if info.can_match_source:
                codec = "JBIG2 lossless" if opts.has_jbig2_available else "CCITT G4 lossless"
                parts.append(f"Direct {codec} @ {info.dpi_compact}")
            else:
                parts.append("IW44/MRC source → High quality fallback")
        else:
            if prof.resolution_mode == ResolutionMode.TARGET_DPI:
                parts.append(f"Target {prof.target_dpi} DPI")
            elif prof.resolution_mode == ResolutionMode.SCALE_PERCENT:
                parts.append(f"Scale {prof.resolution_scale_pct}%")
            elif opts.quality == QualityPreset.HIGH:
                parts.append(f"Native {info.dpi_compact}")
            elif opts.quality == QualityPreset.STANDARD:
                parts.append("≤200 DPI balanced")
            elif opts.quality == QualityPreset.COMPACT:
                parts.append("≤130 DPI compact")
            elif opts.quality == QualityPreset.ULTRA_COMPACT:
                parts.append("Ultra-compact MRC/1-bit")
            else:
                parts.append("Custom preset")

        if prof.color_mode == ColorMode.BW_1BIT:
            parts.append("1-bit B&W")
        elif prof.color_mode == ColorMode.GRAYSCALE:
            parts.append("8-bit Grayscale")
        elif prof.color_mode == ColorMode.COLOR:
            parts.append("Force RGB")
        elif info.mrc_page_count > 0 and prof.output_format == OutputFormat.PDF:
            if prof.mrc_mode == MrcMode.PRESERVE:
                parts.append("3-Layer MRC")
            elif prof.mrc_mode == MrcMode.MASK_ONLY:
                parts.append("Mask Only")

        if prof.page_size_mode != PageSizeMode.NATIVE:
            parts.append(prof.page_size_mode.value.upper().replace("_", " "))

        return "  •  ".join(parts[:3])

    def _refresh_all_summaries(self) -> None:
        checked_items = [it for it in self.items if it.checked]
        valid_checked = [
            it for it in checked_items
            if it.info is not None and not it.info.inspect_error and it.page_count > 0
        ]
        failed_checked_cnt = sum(
            1 for it in checked_items
            if it.status == QueueStatus.FAILED or (it.info is not None and (it.info.inspect_error or it.page_count <= 0))
        )
        inspecting_checked_cnt = sum(1 for it in checked_items if it.status == QueueStatus.INSPECTING)

        total_pages = sum(it.page_count for it in valid_checked)
        total_src = sum(it.info.file_size_bytes for it in valid_checked if it.info)
        out_pairs = [it.effective_output_bytes(self.options_for_item(it)) for it in valid_checked]
        total_out = sum(b for b, _ in out_pairs)
        all_exact = bool(out_pairs) and all(ex for _, ex in out_pairs)

        if not self.items:
            f_label = "0 files"
        elif len(checked_items) == len(self.items) and failed_checked_cnt == 0:
            f_label = f"{len(valid_checked):,} file{'s' if len(valid_checked) != 1 else ''}" if not inspecting_checked_cnt else f"{len(self.items):,} file{'s' if len(self.items) != 1 else ''}"
        elif failed_checked_cnt > 0:
            f_label = f"{len(valid_checked):,} valid ({failed_checked_cnt} failed)"
        else:
            f_label = f"{len(valid_checked):,} of {len(self.items):,} files selected"

        if total_src > 0:
            out_lbl = "Actual output" if all_exact else "Est. output"
            approx_p = "" if all_exact else "~"
            self.lbl_queue_totals.setText(
                f"{f_label}  •  {total_pages:,} pages  •  Source: {format_bytes(total_src)}  →  {out_lbl}: {approx_p}{format_bytes(total_out)}"
            )
        else:
            self.lbl_queue_totals.setText(
                f"{f_label}  •  {total_pages:,} pages  •  Est. total size: {format_bytes(total_out)}"
            )

        self._refresh_live_impact_panel()

        # Button enablement when idle
        is_running = self._batch_worker is not None
        self.btn_add_files.setEnabled(not is_running)
        self.btn_add_folder.setEnabled(not is_running)
        self.btn_clear.setEnabled((not is_running) and len(self.items) > 0)
        self.btn_remove.setEnabled((not is_running) and len(self._selected_queue_rows()) > 0)

        if not is_running:
            ready_count = len(valid_checked)
            self.btn_start_pause.setText("▶  Convert")
            self.btn_start_pause.setEnabled(ready_count > 0 and self.engine.is_available())
            self.btn_stop.setEnabled(False)

            completed_checked = sum(1 for it in valid_checked if it.status == QueueStatus.COMPLETED)
            if not valid_checked:
                self.lbl_overall_progress.setText("Overall Progress: 0% (0 of 0 files)")
                self.bar_overall.setValue(0)
            elif completed_checked == len(valid_checked) and completed_checked > 0:
                self.lbl_overall_progress.setText(
                    f"Overall Progress: 100% ({completed_checked} of {len(valid_checked)} files)"
                )
                self.bar_overall.setValue(100)
            else:
                pct = int(round((completed_checked / max(1, len(valid_checked))) * 100))
                self.lbl_overall_progress.setText(
                    f"Overall Progress: {pct}% ({completed_checked} of {len(valid_checked)} files)"
                )

        # Results Header Counters, Top Nav Badge & Bottom Summary Banner
        n_completed = sum(1 for it in self.items if it.status == QueueStatus.COMPLETED)
        n_in_prog = sum(1 for it in self.items if it.status in (QueueStatus.CONVERTING, QueueStatus.PAUSED))
        n_queued = sum(1 for it in self.items if it.status in (QueueStatus.QUEUED, QueueStatus.INSPECTING))
        n_failed = sum(1 for it in self.items if it.status == QueueStatus.FAILED)

        if n_completed > 0 and n_failed > 0:
            self.btn_nav_results.setText(f"Results ({n_completed} • {n_failed} ⚠)")
        elif n_completed > 0:
            self.btn_nav_results.setText(f"Results ({n_completed})")
        elif n_failed > 0:
            self.btn_nav_results.setText(f"Results ({n_failed} ⚠)")
        else:
            self.btn_nav_results.setText("Results")

        counts_str = f"Completed: {n_completed}   |   In progress: {n_in_prog}   |   Queued: {n_queued}"
        if n_failed > 0:
            counts_str += f"   |   Failed: {n_failed}"
        self.lbl_results_counts.setText(counts_str)
        self.btn_export_csv.setEnabled(n_completed > 0 or n_failed > 0)

        completed_items = [it for it in self.items if it.status == QueueStatus.COMPLETED]
        if not completed_items:
            if n_failed > 0 and n_in_prog == 0:
                self.lbl_summary_text.setText(
                    f"Summary: 0 files completed, {n_failed} failed. Check the Notes column for details."
                )
            elif n_in_prog > 0:
                self.lbl_summary_text.setText("Summary: Batch conversion in progress…")
            else:
                self.lbl_summary_text.setText(
                    "Summary: No files completed yet. Configure options and click Convert to start."
                )
        else:
            c_tot = len(completed_items)
            txt_yes = sum(1 for it in completed_items if it.result.text_preserved == PreservedState.YES)
            bm_yes = sum(1 for it in completed_items if it.result.bookmarks_preserved == PreservedState.YES)
            fallbacks = sum(1 for it in completed_items if it.result.used_quality_fallback)

            txt_pct = int(round((txt_yes / c_tot) * 100))
            bm_pct = int(round((bm_yes / c_tot) * 100))

            f_word = "file" if c_tot == 1 else "files"
            summary = (
                f"<b>Summary:</b>  {c_tot} {f_word} completed. "
                f"Text preserved in {txt_yes}/{c_tot} ({txt_pct}%) of completed files. "
                f"Bookmarks preserved in {bm_yes}/{c_tot} ({bm_pct}%) of completed files."
            )
            if fallbacks > 0:
                fb_word = "file" if fallbacks == 1 else "files"
                summary += f" {fallbacks} {fb_word} used High quality fallback."
            if n_failed > 0:
                summary += f" ({n_failed} failed.)"
            self.lbl_summary_text.setText(summary)

    # --- Batch Conversion Execution, Pause/Resume, and Stop ---

    def _on_start_or_pause_clicked(self) -> None:
        if self._batch_worker is not None:
            if self._batch_worker.is_paused:
                self._batch_worker.resume()
            else:
                self._batch_worker.pause()
            return

        checked_ready = [
            it
            for it in self.items
            if it.checked and it.info is not None and not it.info.inspect_error and it.page_count > 0
        ]
        if not checked_ready:
            return

        # Prefer uncompleted items first; if all checked items are already completed, re-run all checked
        pending_items = [it for it in checked_ready if it.status != QueueStatus.COMPLETED]
        target_items = pending_items if pending_items else checked_ready
        self._start_conversion_for_items(target_items)

    def _start_conversion_for_items(self, target_items: List[QueueItem]) -> None:
        if self._batch_worker is not None or not target_items:
            return
        if not self.engine.is_available():
            QMessageBox.warning(
                self,
                "DjVuLibre Required",
                "DjVuLibre utilities were not found. Please open the Settings tab to configure DjVuLibre.",
            )
            self._switch_top_tab(2)
            return

        opts = self.current_conversion_options()
        if not opts.save_alongside_source and not opts.output_folder:
            QMessageBox.warning(
                self,
                "Output Folder Required",
                "Please choose an Output Folder before starting conversion.",
            )
            return

        for it in target_items:
            it.status = QueueStatus.QUEUED
            it.progress = 0
            it.result = ConversionResult()
            it.options_dirty = False

        self._sync_all_table_rows()

        jobs = [(it.id, it.source_path, it.info, self.options_for_item(it)) for it in target_items]
        self._active_batch_total = len(jobs)
        self._active_batch_done = 0
        self._active_batch_current_idx = 0
        self._last_eta_seconds = -1.0

        self.bar_overall.setValue(0)
        self.lbl_overall_progress.setText(f"Overall Progress: 0% (0 of {self._active_batch_total} files)")
        self.lbl_queue_eta.setText(f"Converting 1 of {self._active_batch_total}...")

        self.btn_start_pause.setText("❚❚  Pause")
        self.btn_stop.setEnabled(True)
        self.cmb_quick_profile.setEnabled(False)
        self.btn_customize_output.setEnabled(False)
        self.btn_reset_default_profile.setEnabled(False)
        self.chk_preserve_bookmarks.setEnabled(False)
        self.chk_preserve_text.setEnabled(False)
        self.cmb_quick_color.setEnabled(False)
        self.cmb_quick_pagesize.setEnabled(False)
        self.cmb_quick_dpi.setEnabled(False)
        self.cmb_quick_format.setEnabled(False)
        for btn in self.quality_group.buttons():
            btn.setEnabled(False)
        self.txt_output_folder.setEnabled(False)
        self.btn_browse_output.setEnabled(False)

        if not self._anim_timer.isActive():
            self._anim_timer.start()

        self._batch_worker = BatchConversionWorker(self.engine, jobs, opts, self)
        self._batch_worker.item_started.connect(self._on_batch_item_started)
        self._batch_worker.item_progress.connect(self._on_batch_item_progress)
        self._batch_worker.item_finished.connect(self._on_batch_item_finished)
        self._batch_worker.pause_changed.connect(self._on_batch_pause_changed)
        self._batch_worker.batch_finished.connect(self._on_batch_finished)
        self._batch_worker.start()

        self._refresh_all_summaries()

    def _on_stop_clicked(self) -> None:
        if self._batch_worker is not None:
            self.btn_stop.setEnabled(False)
            self.lbl_queue_eta.setText("Stopping conversion...")
            self._batch_worker.stop()

    def _on_batch_item_started(self, item_id: str, idx_1based: int, total_files: int) -> None:
        self._active_batch_current_idx = idx_1based
        item = self._item_by_id.get(item_id)
        if item:
            item.status = QueueStatus.CONVERTING
            item.progress = 0
            row = self._row_index_for_id(item_id)
            if row >= 0:
                self._update_row_widgets(row)
        eta_part = (
            f"   Est. time remaining: {format_duration(self._last_eta_seconds)}"
            if self._last_eta_seconds >= 0
            else ""
        )
        self.lbl_queue_eta.setText(f"Converting {idx_1based} of {total_files}...{eta_part}")
        self._refresh_all_summaries()

    def _on_batch_item_progress(
        self,
        item_id: str,
        _page_done: int,
        _page_total: int,
        file_pct: int,
        overall_pct: int,
        eta_seconds: float,
    ) -> None:
        self._last_eta_seconds = eta_seconds
        item = self._item_by_id.get(item_id)
        if item:
            item.progress = file_pct
            if self._batch_worker and not self._batch_worker.is_paused:
                item.status = QueueStatus.CONVERTING
            row = self._row_index_for_id(item_id)
            if row >= 0:
                self._update_row_widgets(row)

        self.bar_overall.setValue(overall_pct)
        self.lbl_overall_progress.setText(
            f"Overall Progress: {overall_pct}% ({self._active_batch_done} of {self._active_batch_total} files)"
        )
        if self._batch_worker and not self._batch_worker.is_paused:
            eta_str = (
                f"   Est. time remaining: {format_duration(eta_seconds)}"
                if eta_seconds >= 0
                else ""
            )
            self.lbl_queue_eta.setText(
                f"Converting {self._active_batch_current_idx} of {self._active_batch_total}...{eta_str}"
            )

    def _on_batch_item_finished(self, item_id: str, status_val: str, result: ConversionResult) -> None:
        item = self._item_by_id.get(item_id)
        if item:
            item.status = QueueStatus(status_val)
            item.result = result
            if item.status == QueueStatus.COMPLETED:
                item.progress = 100
                item.options_dirty = False
                self._active_batch_done += 1
            row = self._row_index_for_id(item_id)
            if row >= 0:
                self._update_row_widgets(row)
                if self._active_preview_row() == row:
                    self.preview_panel.refresh_metadata_only(self.options_for_item(item))

        self.lbl_overall_progress.setText(
            f"Overall Progress: {self.bar_overall.value()}% "
            f"({self._active_batch_done} of {self._active_batch_total} files)"
        )
        self._refresh_all_summaries()

    def _on_batch_pause_changed(self, is_paused: bool) -> None:
        if is_paused:
            self.btn_start_pause.setText("▶  Resume")
            self.lbl_queue_eta.setText(
                f"Paused ({self._active_batch_done} of {self._active_batch_total} completed)"
            )
            for it in self.items:
                if it.status == QueueStatus.CONVERTING:
                    it.status = QueueStatus.PAUSED
        else:
            self.btn_start_pause.setText("❚❚  Pause")
            for it in self.items:
                if it.status == QueueStatus.PAUSED:
                    it.status = QueueStatus.CONVERTING
            self.lbl_queue_eta.setText(
                f"Converting {self._active_batch_current_idx} of {self._active_batch_total}..."
            )
        self._sync_all_table_rows()
        self._refresh_all_summaries()

    def _on_batch_finished(self, was_cancelled: bool) -> None:
        if self._batch_worker is not None:
            self._batch_worker.wait(2000)
            self._batch_worker.deleteLater()
            self._batch_worker = None

        self._stop_spinner_if_idle()

        # Re-enable option controls
        self.cmb_quick_profile.setEnabled(True)
        self.btn_customize_output.setEnabled(True)
        self.btn_reset_default_profile.setEnabled(True)
        self.chk_preserve_bookmarks.setEnabled(True)
        self.chk_preserve_text.setEnabled(True)
        self.cmb_quick_color.setEnabled(True)
        self.cmb_quick_pagesize.setEnabled(True)
        self.cmb_quick_dpi.setEnabled(True)
        self.cmb_quick_format.setEnabled(True)
        for btn in self.quality_group.buttons():
            btn.setEnabled(True)
        if not self.settings.save_alongside_source:
            self.txt_output_folder.setEnabled(True)
            self.btn_browse_output.setEnabled(True)

        if was_cancelled:
            self.lbl_queue_eta.setText("Conversion stopped")
        else:
            self.bar_overall.setValue(100)
            self.lbl_overall_progress.setText(
                f"Overall Progress: 100% ({self._active_batch_done} of {self._active_batch_total} files)"
            )
            self.lbl_queue_eta.setText(
                f"Completed {self._active_batch_done} of {self._active_batch_total} file(s)"
            )

        self._sync_all_table_rows()
        self._refresh_all_summaries()

    # --- Results Interactions (Open PDF, Reveal in Explorer, Export CSV) ---

    def _on_result_row_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self.items):
            out = self.items[row].result.output_path
            if out and out.is_file():
                self._open_file(out)

    def _show_results_context_menu(self, pos) -> None:
        idx = self.tbl_results.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        if row < 0 or row >= len(self.items):
            return
        item = self.items[row]
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        act_open = QAction("Open Converted Output", self)
        has_output = bool(item.result.output_path and item.result.output_path.is_file())
        act_open.setEnabled(has_output)
        set_action_tooltip(
            act_open,
            format_tooltip(
                "Open Converted Output",
                f"Opens '{item.result.output_path.name}' in your system's default viewer."
                if (has_output and item.result.output_path)
                else "Opens the converted output file once conversion has completed.",
                note="Shortcut: Double-click any completed row in the Results table.",
            ),
        )
        act_open.triggered.connect(
            lambda _c=False, p=item.result.output_path: self._open_file(p) if p else None
        )
        menu.addAction(act_open)

        reveal_label = "Show in Explorer" if has_output else "Show Source in Explorer"
        act_reveal = QAction(reveal_label, self)
        target_reveal = item.result.output_path if has_output else item.source_path
        act_reveal.setEnabled(target_reveal is not None and target_reveal.exists())
        set_action_tooltip(
            act_reveal,
            format_tooltip(
                reveal_label,
                f"Opens Windows File Explorer and highlights '{target_reveal.name}' in its folder."
                if target_reveal
                else "Opens Windows File Explorer to the file's directory.",
            ),
        )
        act_reveal.triggered.connect(
            lambda _c=False, p=target_reveal: self._reveal_in_explorer(p) if p else None
        )
        menu.addAction(act_reveal)

        menu.exec(self.tbl_results.viewport().mapToGlobal(pos))

    @staticmethod
    def _open_file(path: Path) -> None:
        if os.name == "nt":
            try:
                os.startfile(_normalize_win_path(path))
                return
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @staticmethod
    def _open_folder(folder: Path) -> None:
        if os.name == "nt":
            try:
                os.startfile(_normalize_win_path(folder))
                return
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    @staticmethod
    def _reveal_in_explorer(path: Path) -> None:
        if os.name == "nt":
            if path.exists():
                norm_path = _normalize_win_path(path)
                # Use Win32 SHOpenFolderAndSelectItems via PIDL so paths with spaces,
                # commas, ampersands, parentheses, or Unicode never trip explorer.exe CLI parsing.
                try:
                    ole32 = ctypes.windll.ole32
                    shell32 = ctypes.windll.shell32

                    ole32.CoInitialize.argtypes = [ctypes.c_void_p]
                    ole32.CoInitialize.restype = ctypes.c_long
                    ole32.CoUninitialize.argtypes = []
                    ole32.CoUninitialize.restype = None

                    shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
                    shell32.ILCreateFromPathW.restype = ctypes.c_void_p
                    shell32.ILFree.argtypes = [ctypes.c_void_p]
                    shell32.ILFree.restype = None
                    shell32.SHOpenFolderAndSelectItems.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_uint,
                        ctypes.c_void_p,
                        ctypes.c_ulong,
                    ]
                    shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long

                    co_hr = ole32.CoInitialize(None)
                    should_uninit = co_hr in (0, 1)  # S_OK or S_FALSE
                    try:
                        pidl = shell32.ILCreateFromPathW(norm_path)
                        if pidl:
                            try:
                                hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
                                if hr >= 0:
                                    return
                            finally:
                                shell32.ILFree(pidl)
                    finally:
                        if should_uninit:
                            ole32.CoUninitialize()
                except Exception:
                    pass

                # Fallback: pass raw command string so subprocess does NOT wrap "/select,..." inside quotes
                subprocess.Popen(f'explorer.exe /select,"{norm_path}"')
                return

            if path.parent.exists():
                MainWindow._open_folder(path.parent)
            return

        if path.parent.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _open_output_folder(self) -> None:
        if self.settings.save_alongside_source and self.items:
            sel_row = self.tbl_results.currentRow()
            if sel_row < 0 or sel_row >= len(self.items):
                sel_row = self.tbl_queue.currentRow()
            target_item = self.items[sel_row] if 0 <= sel_row < len(self.items) else self.items[0]
            if target_item.result.output_path and target_item.result.output_path.exists():
                self._reveal_in_explorer(target_item.result.output_path)
                return
            folder = target_item.source_path.parent
        else:
            raw = self.txt_output_folder.text().strip() or self.settings.default_output_folder
            folder = Path(raw)
        folder.mkdir(parents=True, exist_ok=True)
        self._open_folder(folder)

    def _export_results_csv(self) -> None:
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Conversion Results CSV",
            "djvu_to_pdf_results.csv",
            "CSV Files (*.csv)",
        )
        if not save_path:
            return
        try:
            with open(save_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "Source File",
                    "Source Path",
                    "Source DjVu Size",
                    "Pages",
                    "Page Size",
                    "Color / Layers",
                    "Resolution",
                    "Status",
                    "Output File",
                    "Output Size",
                    "Effective Quality",
                    "Used Fallback",
                    "Text Preserved",
                    "Bookmarks Preserved",
                    "Notes",
                ])
                for it in self.items:
                    inf = it.info
                    writer.writerow([
                        it.filename,
                        str(it.source_path),
                        format_bytes(inf.file_size_bytes) if inf and inf.file_size_bytes else "",
                        it.page_count,
                        inf.page_size_compact if inf else "",
                        inf.color_detailed if inf else "",
                        inf.dpi_compact if inf else "",
                        it.status.display_text,
                        str(it.result.output_path or ""),
                        format_bytes(it.result.output_size_bytes) if it.result.output_size_bytes else "",
                        it.result.effective_quality.label if it.status == QueueStatus.COMPLETED else "",
                        "Yes" if it.result.used_quality_fallback else "No",
                        it.result.text_preserved.value,
                        it.result.bookmarks_preserved.value,
                        it.result.notes,
                    ])
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", f"Could not write CSV:\n{exc}")

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._batch_worker is not None:
            ans = QMessageBox.question(
                self,
                "Conversion in Progress",
                "A batch conversion is currently running. Stop conversion and exit?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._batch_worker.stop()
            self._batch_worker.wait(3000)

        # Persist current output folder and active/custom profiles on exit
        if not self.settings.save_alongside_source and self.txt_output_folder.text().strip():
            self.settings.default_output_folder = self.txt_output_folder.text().strip()
        self._persist_profile_state()
        self.preview_panel.close_preview_window()

        super().closeEvent(event)
