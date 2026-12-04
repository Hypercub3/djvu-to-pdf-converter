"""Main window for the DjVu to PDF Batch Converter desktop application."""

from __future__ import annotations

import csv
import os
import subprocess
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QThreadPool, QTimer, Qt, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent, QIcon, QPixmap, QPainter, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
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
    ProgressCellDelegate,
    StatusIconDelegate,
)
from .djvu_engine import DjVuEngine
from .models import (
    AppSettings,
    ConversionOptions,
    ConversionResult,
    DjVuFileInfo,
    MrcMode,
    OutputFormat,
    OutputProfile,
    PreservedState,
    QualityPreset,
    QueueItem,
    QueueStatus,
    estimate_pdf_size_bytes,
    format_bytes,
    format_duration,
)
from .pdf_compression import find_jbig2_exe
from .preview_panel import PreviewPanel
from .profiles import DEFAULT_PROFILE_ID, ProfileManager
from .settings_panel import SettingsPanel
from .settings_store import load_app_settings, save_app_settings
from .workers import BatchConversionWorker, FileInspectorWorker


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


class MainWindow(QMainWindow):
    """Primary desktop window coordinating the Queue, Options, Preview Inspector, and Results."""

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

        # --- Top Navigation Bar (Batch Convert | Settings) ---
        top_bar = QFrame()
        top_bar.setObjectName("TopNavBar")
        top_lay = QHBoxLayout(top_bar)
        top_lay.setContentsMargins(16, 0, 16, 0)
        top_lay.setSpacing(6)

        self.btn_nav_batch = QPushButton("Batch Convert")
        self.btn_nav_settings = QPushButton("Settings")
        self._nav_buttons = [self.btn_nav_batch, self.btn_nav_settings]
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
        self.btn_engine_alert.clicked.connect(lambda: self._switch_top_tab(1))
        self.btn_engine_alert.setVisible(False)
        top_lay.addWidget(self.btn_engine_alert)

        self._nav_group.idClicked.connect(self._switch_top_tab)
        root_layout.addWidget(top_bar)

        # --- Main Stacked Pages ---
        self.main_stack = QStackedWidget()
        root_layout.addWidget(self.main_stack, 1)

        # Page 0: Batch Convert Workspace
        batch_page = QWidget()
        batch_lay = QVBoxLayout(batch_page)
        batch_lay.setContentsMargins(14, 12, 14, 12)
        batch_lay.setSpacing(10)

        self.v_splitter = QSplitter(Qt.Orientation.Vertical)
        self.v_splitter.setHandleWidth(8)
        self.v_splitter.setChildrenCollapsible(False)

        # Upper Horizontal Split: Left (Queue + Conversion Options) | Right (Selected File Preview)
        self.h_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.h_splitter.setHandleWidth(10)
        self.h_splitter.setChildrenCollapsible(False)

        left_col = QWidget()
        left_lay = QVBoxLayout(left_col)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(10)

        left_lay.addWidget(self._build_queue_card(), 3)
        left_lay.addWidget(self._build_options_card(), 0)

        self.h_splitter.addWidget(left_col)

        self.preview_panel = PreviewPanel(
            engine=self.engine,
            cache_limit=self.settings.thumbnail_cache_size,
        )
        self.h_splitter.addWidget(self.preview_panel)
        self.h_splitter.setStretchFactor(0, 63)
        self.h_splitter.setStretchFactor(1, 37)
        self.h_splitter.setSizes([850, 490])

        self.v_splitter.addWidget(self.h_splitter)
        self.v_splitter.addWidget(self._build_results_card())
        self.v_splitter.setStretchFactor(0, 68)
        self.v_splitter.setStretchFactor(1, 32)
        self.v_splitter.setSizes([565, 265])

        batch_lay.addWidget(self.v_splitter, 1)
        self.main_stack.addWidget(batch_page)

        # Page 1: Settings Tab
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
        self.btn_add_files.clicked.connect(self.prompt_add_files)
        toolbar.addWidget(self.btn_add_files)

        self.btn_add_folder = QPushButton("Add Folder...")
        self.btn_add_folder.setObjectName("SecondaryButton")
        self.btn_add_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_folder.clicked.connect(self.prompt_add_folder)
        toolbar.addWidget(self.btn_add_folder)

        self.btn_remove = QPushButton("Remove")
        self.btn_remove.setObjectName("SecondaryButton")
        self.btn_remove.setEnabled(False)
        self.btn_remove.clicked.connect(self.remove_selected_items)
        toolbar.addWidget(self.btn_remove)

        self.btn_clear = QPushButton("Clear All")
        self.btn_clear.setObjectName("SecondaryButton")
        self.btn_clear.setEnabled(False)
        self.btn_clear.clicked.connect(self.clear_all_items)
        toolbar.addWidget(self.btn_clear)

        toolbar.addStretch(1)

        lbl_drop_hint = QLabel("Drag & drop .djvu files or folders here")
        lbl_drop_hint.setObjectName("SubtleText")
        toolbar.addWidget(lbl_drop_hint)

        lay.addLayout(toolbar)

        # Queue Table
        self.tbl_queue = QTableWidget(0, 6)
        self.tbl_queue.setHorizontalHeaderLabels(
            ["", "File (DjVu)", "Pages", "Est. PDF Size", "Progress", "Status"]
        )
        self.queue_header = CheckableHeaderView(self.tbl_queue)
        self.tbl_queue.setHorizontalHeader(self.queue_header)
        self.queue_header.toggle_all_requested.connect(self._toggle_all_checked)

        hdr = self.tbl_queue.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.tbl_queue.setColumnWidth(0, 38)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.tbl_queue.setColumnWidth(2, 74)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.tbl_queue.setColumnWidth(3, 108)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.tbl_queue.setColumnWidth(4, 168)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.tbl_queue.setColumnWidth(5, 136)
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for right_col in (2, 3):
            hi = self.tbl_queue.horizontalHeaderItem(right_col)
            if hi is not None:
                hi.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.tbl_queue.verticalHeader().setVisible(False)
        self.tbl_queue.verticalHeader().setDefaultSectionSize(36)
        self.tbl_queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_queue.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_queue.setShowGrid(False)
        self.tbl_queue.setAlternatingRowColors(False)
        self.tbl_queue.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tbl_queue.customContextMenuRequested.connect(self._show_queue_context_menu)

        self.chk_delegate = CheckboxCellDelegate(self.tbl_queue)
        self.chk_delegate.toggled.connect(self._on_row_checkbox_toggled)
        self.tbl_queue.setItemDelegateForColumn(0, self.chk_delegate)

        self.prog_delegate = ProgressCellDelegate(self.tbl_queue)
        self.tbl_queue.setItemDelegateForColumn(4, self.prog_delegate)

        self.queue_status_delegate = StatusIconDelegate(self.tbl_queue, anim_provider=self._get_anim_angle)
        self.tbl_queue.setItemDelegateForColumn(5, self.queue_status_delegate)

        self.tbl_queue.itemSelectionChanged.connect(self._on_queue_selection_changed)
        lay.addWidget(self.tbl_queue, 1)

        # Queue Footer Summary Row
        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        self.lbl_queue_totals = QLabel("0 files • 0 pages • Est. total size: 0 B")
        self.lbl_queue_totals.setObjectName("SubtleText")
        footer.addWidget(self.lbl_queue_totals)

        footer.addStretch(1)

        self.lbl_queue_eta = QLabel("Ready")
        self.lbl_queue_eta.setObjectName("SubtleText")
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
        self.cmb_quick_profile.setToolTip(
            "Switch all output format, color/B&W, compression, layout, and PDF settings in bulk"
        )
        self.cmb_quick_profile.currentIndexChanged.connect(self._on_quick_profile_changed)
        hdr_row.addWidget(self.cmb_quick_profile)

        self.btn_customize_output = QPushButton("Customize...")
        self.btn_customize_output.setObjectName("SecondaryButton")
        self.btn_customize_output.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_customize_output.setToolTip(
            "Customize color/B&W, compression codecs, page size, cropping, PDF/A, security, formats, and saved profiles"
        )
        self.btn_customize_output.clicked.connect(self._open_customize_dialog)
        hdr_row.addWidget(self.btn_customize_output)

        self.btn_reset_default_profile = QPushButton("Reset Default")
        self.btn_reset_default_profile.setObjectName("IconNavButton")
        self.btn_reset_default_profile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_default_profile.setToolTip("Restore all conversion settings to the Default profile")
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
        lay.addWidget(self.lbl_active_custom_tags)

        # 3-Column Options Layout: Preserve Checkboxes | Output Quality Radios | Fallback Callout
        cols = QHBoxLayout()
        cols.setSpacing(18)

        # Col 1: Preserve existing bookmarks & text
        col_preserve = QVBoxLayout()
        col_preserve.setSpacing(10)
        self.chk_preserve_bookmarks = QCheckBox("Preserve existing bookmarks (if available)")
        self.chk_preserve_bookmarks.setChecked(True)
        self.chk_preserve_bookmarks.toggled.connect(self._on_main_control_changed)
        col_preserve.addWidget(self.chk_preserve_bookmarks)

        self.chk_preserve_text = QCheckBox("Preserve existing text / searchable content (if available)")
        self.chk_preserve_text.setChecked(True)
        self.chk_preserve_text.toggled.connect(self._on_main_control_changed)
        col_preserve.addWidget(self.chk_preserve_text)
        col_preserve.addStretch(1)
        cols.addLayout(col_preserve, 4)

        # Col 2: Output Quality Radio Group
        col_quality = QVBoxLayout()
        col_quality.setSpacing(3)

        q_hdr = QHBoxLayout()
        q_hdr.setSpacing(5)
        lbl_q = QLabel("Output Quality")
        lbl_q.setStyleSheet("font-weight: 600; color: #0F172A;")
        q_hdr.addWidget(lbl_q)

        lbl_q_info = QLabel("ⓘ")
        lbl_q_info.setStyleSheet("color: #64748B; font-size: 13px;")
        lbl_q_info.setToolTip(
            "• Match source: Preserves lossless 1-bit CCITT Group 4 (or lossless JBIG2) at native DPI.\n"
            "  Automatically falls back to High quality for IW44 wavelet / multi-layer MRC pages.\n"
            "• High: Native resolution with MRC layer preservation, JPX/JPEG (Q=90), and lossless masks.\n"
            "• Standard: Capped at 200 DPI (MRC + JPX/JPEG Q=74) for balanced size and visual clarity.\n"
            "• Compact: Capped at 130 DPI (MRC + paper whitening + G4/JBIG2) for compact sharing.\n"
            "• Ultra Compact: Aggressive MRC background scaling, adaptive 1-bit scan cleanup on text-only\n"
            "  wavelet pages, paper whitening, and JBIG2/JPX compression for minimum archive size.\n"
            "• Custom: Uses custom DPI, codec, color, or B&W parameters configured via Customize..."
        )
        q_hdr.addWidget(lbl_q_info)
        q_hdr.addStretch(1)
        col_quality.addLayout(q_hdr)

        self.quality_group = QButtonGroup(self)
        self.rad_match = QRadioButton("Match source (recommended)")
        self.rad_high = QRadioButton("High (larger file, best fidelity)")
        self.rad_standard = QRadioButton("Standard (balanced size and quality)")
        self.rad_compact = QRadioButton("Compact (smaller file)")
        self.rad_ultra_compact = QRadioButton("Ultra Compact (maximum compression)")
        self.rad_custom = QRadioButton("Custom (configured via Profile / Customize...)")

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

        self.quality_group.idClicked.connect(self._on_main_control_changed)
        cols.addLayout(col_quality, 4)

        # Col 3: Fallback Notification Callout Box (matches mockup)
        self.fallback_box = QFrame()
        self.fallback_box.setObjectName("InfoCallout")
        fb_lay = QVBoxLayout(self.fallback_box)
        fb_lay.setContentsMargins(12, 10, 12, 10)
        fb_lay.setSpacing(4)

        self.lbl_fallback_title = QLabel("ⓘ  If source quality cannot be matched")
        self.lbl_fallback_title.setStyleSheet("font-weight: 700; font-size: 12px; color: #1E3A8A;")
        fb_lay.addWidget(self.lbl_fallback_title)

        self.lbl_fallback_body = QLabel(
            "The converter will use the closest available quality (High) and notify you in the results."
        )
        self.lbl_fallback_body.setWordWrap(True)
        self.lbl_fallback_body.setStyleSheet("font-size: 12px; color: #334155;")
        fb_lay.addWidget(self.lbl_fallback_body)

        self.lbl_fallback_live = QLabel("")
        self.lbl_fallback_live.setWordWrap(True)
        self.lbl_fallback_live.setStyleSheet("font-size: 11px; color: #1D4ED8; font-weight: 600;")
        self.lbl_fallback_live.setVisible(False)
        fb_lay.addWidget(self.lbl_fallback_live)
        fb_lay.addStretch(1)

        cols.addWidget(self.fallback_box, 4)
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
            self.txt_output_folder.setText(self.settings.default_output_folder)
            self.txt_output_folder.setPlaceholderText("Select destination folder for converted PDFs...")
        out_row.addWidget(self.txt_output_folder, 1)

        self.btn_browse_output = QPushButton("Browse...")
        self.btn_browse_output.setObjectName("SecondaryButton")
        self.btn_browse_output.setEnabled(not self.settings.save_alongside_source)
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
        prog_left.addWidget(self.bar_overall)
        prog_row.addLayout(prog_left, 1)

        self.btn_start_pause = QPushButton("▶  Convert")
        self.btn_start_pause.setObjectName("PrimaryButton")
        self.btn_start_pause.setMinimumWidth(122)
        self.btn_start_pause.setMinimumHeight(34)
        self.btn_start_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start_pause.setEnabled(False)
        self.btn_start_pause.clicked.connect(self._on_start_or_pause_clicked)
        prog_row.addWidget(self.btn_start_pause)

        self.btn_stop = QPushButton("■  Stop")
        self.btn_stop.setObjectName("SecondaryButton")
        self.btn_stop.setMinimumWidth(98)
        self.btn_stop.setMinimumHeight(34)
        self.btn_stop.setEnabled(False)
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
        hdr_row.addWidget(self.lbl_results_counts)

        hdr_row.addSpacing(8)
        self.btn_open_folder = QPushButton("Open Output Folder")
        self.btn_open_folder.setObjectName("IconNavButton")
        self.btn_open_folder.clicked.connect(self._open_output_folder)
        hdr_row.addWidget(self.btn_open_folder)

        self.btn_export_csv = QPushButton("Export CSV")
        self.btn_export_csv.setObjectName("IconNavButton")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.clicked.connect(self._export_results_csv)
        hdr_row.addWidget(self.btn_export_csv)

        lay.addLayout(hdr_row)

        # Results Table (6 columns matching mockup)
        self.tbl_results = QTableWidget(0, 6)
        self.tbl_results.setHorizontalHeaderLabels(
            ["File", "Status", "PDF Size", "Text Preserved", "Bookmarks Preserved", "Notes"]
        )
        rh = self.tbl_results.horizontalHeader()
        rh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.tbl_results.setColumnWidth(0, 250)
        rh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tbl_results.setColumnWidth(1, 145)
        rh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.tbl_results.setColumnWidth(2, 105)
        rh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.tbl_results.setColumnWidth(3, 145)
        rh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.tbl_results.setColumnWidth(4, 160)
        rh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        rh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        r_size_hdr = self.tbl_results.horizontalHeaderItem(2)
        if r_size_hdr is not None:
            r_size_hdr.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.tbl_results.verticalHeader().setVisible(False)
        self.tbl_results.verticalHeader().setDefaultSectionSize(34)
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

    # --- Top Navigation & Settings ---

    def _switch_top_tab(self, idx: int) -> None:
        self.main_stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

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
            if not self.txt_output_folder.text().strip():
                self.txt_output_folder.setText(new_settings.default_output_folder)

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
                self.cmb_quick_profile.addItem(lbl, p.id)
            customs = self.profile_manager.custom_profiles()
            if customs:
                self.cmb_quick_profile.insertSeparator(self.cmb_quick_profile.count())
                for p in customs:
                    self.cmb_quick_profile.addItem(f"[Custom] {p.name}", p.id)
            target_id = select_id or self.active_profile.id
            idx = self.cmb_quick_profile.findData(target_id)
            self.cmb_quick_profile.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self._syncing_profile_ui = False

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
        finally:
            self._syncing_profile_ui = False
        self._refresh_active_custom_tags()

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
        self._apply_active_profile_to_main_controls()
        self._persist_profile_state()
        self._on_options_changed()

    def _restore_default_profile(self) -> None:
        if self._batch_worker is not None:
            return
        self.active_profile = self.profile_manager.get_default_profile()
        self.engine.set_jbig2_path(self.active_profile.jbig2_path)
        self._populate_quick_profile_combo(select_id=DEFAULT_PROFILE_ID)
        self._apply_active_profile_to_main_controls()
        self._persist_profile_state()
        self._on_options_changed()

    def _open_customize_dialog(self) -> None:
        if self._batch_worker is not None:
            return
        dlg = OutputCustomizationDialog(
            profile_manager=self.profile_manager,
            current_profile=self.active_profile,
            parent=self,
            jbig2_available=self.engine.is_jbig2_available(),
            djvulibre_dir=self.engine.djvulibre_dir,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        # Always persist any custom profile additions/deletions made in the dialog
        if accepted:
            self.active_profile = dlg.result_profile
            self.engine.set_jbig2_path(self.active_profile.jbig2_path)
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
        self._refresh_active_custom_tags()
        self._persist_profile_state()
        self._on_options_changed()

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

    def _show_queue_context_menu(self, pos) -> None:
        idx = self.tbl_queue.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        if row < 0 or row >= len(self.items):
            return
        item = self.items[row]
        is_idle = self._batch_worker is None
        menu = QMenu(self)

        prof_menu = menu.addMenu("Assign Profile Override")
        prof_menu.setEnabled(is_idle)

        act_global = QAction("Use Global Active Profile (No Override)", self)
        act_global.setCheckable(True)
        act_global.setChecked(item.profile_override is None)
        act_global.triggered.connect(lambda: self._set_item_profile_override(row, None))
        prof_menu.addAction(act_global)
        prof_menu.addSeparator()

        for p in self.profile_manager.all_profiles():
            lbl = f"[Custom] {p.name}" if not p.is_builtin else p.name
            act_p = QAction(lbl, self)
            act_p.setCheckable(True)
            act_p.setChecked(item.profile_override is not None and item.profile_override.id == p.id)
            act_p.triggered.connect(lambda _c=False, r=row, pr=p: self._set_item_profile_override(r, pr.clone()))
            prof_menu.addAction(act_p)

        act_custom = QAction("Customize Settings for This File...", self)
        act_custom.setEnabled(is_idle)
        act_custom.triggered.connect(lambda: self._customize_single_item(row))
        menu.addAction(act_custom)

        act_range = QAction("Set Custom Page Range...", self)
        act_range.setEnabled(is_idle)
        act_range.triggered.connect(lambda: self._set_item_page_range(row))
        menu.addAction(act_range)

        if item.has_override:
            menu.addSeparator()
            act_clear = QAction("Clear File Overrides", self)
            act_clear.setEnabled(is_idle)
            act_clear.triggered.connect(lambda: self._set_item_profile_override(row, None))
            menu.addAction(act_clear)

        menu.addSeparator()
        act_reveal = QAction("Show Source in Explorer", self)
        act_reveal.setEnabled(item.source_path.exists())
        act_reveal.triggered.connect(lambda: self._reveal_in_explorer(item.source_path))
        menu.addAction(act_reveal)

        menu.exec(self.tbl_queue.viewport().mapToGlobal(pos))

    def _set_item_profile_override(self, row: int, profile: Optional[OutputProfile]) -> None:
        if row < 0 or row >= len(self.items):
            return
        self.items[row].profile_override = profile.clone() if profile is not None else None
        self._update_row_widgets(row)
        if self.tbl_queue.currentRow() == row:
            self.preview_panel.refresh_metadata_only(self.options_for_item(self.items[row]))
        self._refresh_all_summaries()

    def _customize_single_item(self, row: int) -> None:
        if row < 0 or row >= len(self.items) or self._batch_worker is not None:
            return
        item = self.items[row]
        base = item.profile_override if item.profile_override is not None else self.active_profile
        dlg = OutputCustomizationDialog(
            profile_manager=self.profile_manager,
            current_profile=base,
            parent=self,
            per_file_name=item.filename,
            jbig2_available=self.engine.is_jbig2_available(),
            djvulibre_dir=self.engine.djvulibre_dir,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        self._populate_quick_profile_combo(select_id=self.active_profile.id)
        self._persist_profile_state()
        if accepted:
            item.profile_override = dlg.result_profile
            self._update_row_widgets(row)
            if self.tbl_queue.currentRow() == row:
                self.preview_panel.refresh_metadata_only(self.options_for_item(item))
            self._refresh_all_summaries()

    def _set_item_page_range(self, row: int) -> None:
        if row < 0 or row >= len(self.items) or self._batch_worker is not None:
            return
        item = self.items[row]
        cur_p = item.profile_override.clone() if item.profile_override is not None else self.active_profile.clone()
        txt, ok = QInputDialog.getText(
            self,
            f"Page Range — {item.filename}",
            f"Enter pages to convert out of {item.page_count or '?'} (leave blank for all):\n"
            "Examples: 1-20, 25, 30-end, odd, even",
            text=cur_p.page_range,
        )
        if not ok:
            return
        cur_p.page_range = txt.strip()
        if not cur_p.page_range and cur_p.matches_settings(self.active_profile):
            item.profile_override = None
        else:
            item.profile_override = cur_p
        self._update_row_widgets(row)
        if self.tbl_queue.currentRow() == row:
            self.preview_panel.refresh_metadata_only(self.options_for_item(item))
        self._refresh_all_summaries()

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

        sel_row = self.tbl_queue.currentRow()
        if sel_row >= 0 and sel_row < len(self.items) and self.items[sel_row].id == item_id:
            self.preview_panel.set_queue_item(item, self.options_for_item(item))

        self._stop_spinner_if_idle()
        self._refresh_all_summaries()

    def _stop_spinner_if_idle(self) -> None:
        any_spinning = any(
            it.status in (QueueStatus.INSPECTING, QueueStatus.CONVERTING) for it in self.items
        )
        if not any_spinning and self._batch_worker is None:
            self._anim_timer.stop()

    def remove_selected_items(self) -> None:
        if self._batch_worker is not None:
            return
        sel_row = self.tbl_queue.currentRow()
        if sel_row < 0 or sel_row >= len(self.items):
            return
        removed = self.items.pop(sel_row)
        self._item_by_id.pop(removed.id, None)
        self.tbl_queue.removeRow(sel_row)
        self.tbl_results.removeRow(sel_row)

        if self.items:
            next_row = min(sel_row, len(self.items) - 1)
            self.tbl_queue.selectRow(next_row)
        else:
            self.preview_panel.set_queue_item(None, self.current_conversion_options())

        self._update_header_checkbox()
        self._refresh_all_summaries()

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

        for col in range(6):
            q_cell = QTableWidgetItem()
            if col in (2, 3):
                q_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl_queue.setItem(row, col, q_cell)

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

        # --- Queue Table ---
        c0 = self.tbl_queue.item(row, 0)
        c0.setData(ROLE_CHECKED, item.checked)

        c1 = self.tbl_queue.item(row, 1)
        if item.has_override and item.profile_override is not None:
            ov_tag = item.profile_override.name
            if item.profile_override.page_range.strip():
                ov_tag += f", p.{item.profile_override.page_range.strip()}"
            c1.setText(f"{item.filename}  [{ov_tag}]")
            c1.setToolTip(f"{item.source_path}\nPer-file override: {ov_tag}")
        else:
            c1.setText(item.filename)
            c1.setToolTip(f"{item.source_path}\nRight-click to assign a per-file profile or page range")

        c2 = self.tbl_queue.item(row, 2)
        c2.setText(f"{item.page_count:,}" if item.info and item.page_count > 0 else "…")

        c3 = self.tbl_queue.item(row, 3)
        if item.info and item.page_count > 0:
            est_bytes = estimate_pdf_size_bytes(item.info, opts)
            c3.setText(format_bytes(est_bytes))
        else:
            c3.setText("…")

        c4 = self.tbl_queue.item(row, 4)
        c4.setData(ROLE_PROGRESS, item.progress)
        c4.setData(ROLE_STATUS, item.status.value)

        c5 = self.tbl_queue.item(row, 5)
        c5.setText(item.status.display_text)
        c5.setData(ROLE_STATUS, item.status.value)

        # --- Results Table ---
        r0 = self.tbl_results.item(row, 0)
        r0.setText(item.filename)
        r0.setToolTip(
            str(item.result.output_path) if item.result.output_path else str(item.source_path)
        )
        r0.setData(ROLE_STATUS, item.status.value)
        r0.setData(ROLE_IS_RESULTS_TABLE, True)

        r1 = self.tbl_results.item(row, 1)
        if item.status == QueueStatus.CONVERTING:
            r1.setText(f"Converting ({item.progress}%)")
        else:
            r1.setText(item.status.display_text)

        r2 = self.tbl_results.item(row, 2)
        if item.status == QueueStatus.COMPLETED and item.result.output_size_bytes > 0:
            r2.setText(format_bytes(item.result.output_size_bytes))
        else:
            r2.setText("—")

        r3 = self.tbl_results.item(row, 3)
        r3.setData(ROLE_PRESERVED, item.result.text_preserved.value)
        r3.setText("")
        if item.result.text_preserved == PreservedState.YES:
            r3.setToolTip(f"Preserved searchable text on {item.result.preserved_text_pages:,} page(s)")
        elif item.result.text_preserved == PreservedState.NONE_IN_SOURCE:
            r3.setToolTip("Source DjVu had no embedded searchable text layer")
        else:
            r3.setToolTip("")

        r4 = self.tbl_results.item(row, 4)
        r4.setData(ROLE_PRESERVED, item.result.bookmarks_preserved.value)
        r4.setText("")
        if item.result.bookmarks_preserved == PreservedState.YES:
            r4.setToolTip(f"Preserved {item.result.preserved_bookmark_count:,} bookmark(s)")
        elif item.result.bookmarks_preserved == PreservedState.NONE_IN_SOURCE:
            r4.setToolTip("Source DjVu had no embedded bookmarks")
        else:
            r4.setToolTip("")

        r5 = self.tbl_results.item(row, 5)
        if item.status == QueueStatus.CONVERTING:
            r5.setText("Converting...")
        elif item.result.notes:
            r5.setText(item.result.notes)
            r5.setToolTip(item.result.notes)
        else:
            r5.setText("—")
            r5.setToolTip("")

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
        row = self.tbl_queue.currentRow()
        is_idle = self._batch_worker is None
        self.btn_remove.setEnabled(is_idle and 0 <= row < len(self.items))
        if 0 <= row < len(self.items):
            if self.tbl_results.currentRow() != row:
                self.tbl_results.blockSignals(True)
                self.tbl_results.selectRow(row)
                self.tbl_results.blockSignals(False)
            self.preview_panel.set_queue_item(self.items[row], self.options_for_item(self.items[row]))
        else:
            self.preview_panel.set_queue_item(None, self.current_conversion_options())

    def _on_results_selection_changed(self) -> None:
        row = self.tbl_results.currentRow()
        if 0 <= row < len(self.items) and self.tbl_queue.currentRow() != row:
            self.tbl_queue.selectRow(row)

    def _on_options_changed(self, *_args) -> None:
        self._sync_all_table_rows()
        row = self.tbl_queue.currentRow()
        if 0 <= row < len(self.items):
            self.preview_panel.refresh_metadata_only(self.options_for_item(self.items[row]))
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
            self.txt_output_folder.setText(chosen)

    # --- Live Summary, Fallback Callout & Action Controls ---

    def _refresh_all_summaries(self) -> None:
        opts = self.current_conversion_options()
        checked_items = [it for it in self.items if it.checked]

        total_pages = sum(it.page_count for it in checked_items if it.info)
        total_est = sum(estimate_pdf_size_bytes(it.info, self.options_for_item(it)) for it in checked_items if it.info)

        if len(checked_items) == len(self.items):
            f_label = f"{len(self.items):,} file{'s' if len(self.items) != 1 else ''}"
        else:
            f_label = f"{len(checked_items):,} of {len(self.items):,} files selected"

        self.lbl_queue_totals.setText(
            f"{f_label}  •  {total_pages:,} pages  •  Est. total size: {format_bytes(total_est)}"
        )

        # Fallback Callout Box live status
        inspected_checked = [it for it in checked_items if it.info and it.page_count > 0]
        unmatched = [it for it in inspected_checked if not it.info.can_match_source]
        if opts.quality == QualityPreset.MATCH_SOURCE and inspected_checked:
            self.lbl_fallback_live.setVisible(True)
            if unmatched:
                self.lbl_fallback_live.setText(
                    f"↳ {len(unmatched)} of {len(inspected_checked)} selected file(s) use IW44/MRC layers "
                    f"and will fall back to High quality."
                )
                self.lbl_fallback_live.setStyleSheet("font-size: 11px; color: #B45309; font-weight: 600;")
            else:
                self.lbl_fallback_live.setText(
                    "↳ All selected files support direct lossless 1-bit source matching."
                )
                self.lbl_fallback_live.setStyleSheet("font-size: 11px; color: #15803D; font-weight: 600;")
        else:
            self.lbl_fallback_live.setVisible(False)

        # Button enablement when idle
        is_running = self._batch_worker is not None
        self.btn_add_files.setEnabled(not is_running)
        self.btn_add_folder.setEnabled(not is_running)
        self.btn_clear.setEnabled((not is_running) and len(self.items) > 0)
        self.btn_remove.setEnabled((not is_running) and 0 <= self.tbl_queue.currentRow() < len(self.items))

        if not is_running:
            ready_count = sum(
                1 for it in checked_items if it.status != QueueStatus.INSPECTING and it.page_count > 0
            )
            self.btn_start_pause.setText("▶  Convert")
            self.btn_start_pause.setEnabled(ready_count > 0 and self.engine.is_available())
            self.btn_stop.setEnabled(False)

            completed_checked = sum(1 for it in checked_items if it.status == QueueStatus.COMPLETED)
            if not checked_items:
                self.lbl_overall_progress.setText("Overall Progress: 0% (0 of 0 files)")
                self.bar_overall.setValue(0)
            elif completed_checked == len(checked_items) and completed_checked > 0:
                self.lbl_overall_progress.setText(
                    f"Overall Progress: 100% ({completed_checked} of {len(checked_items)} files)"
                )
                self.bar_overall.setValue(100)
            else:
                pct = int(round((completed_checked / max(1, len(checked_items))) * 100))
                self.lbl_overall_progress.setText(
                    f"Overall Progress: {pct}% ({completed_checked} of {len(checked_items)} files)"
                )

        # Results Header Counters & Bottom Summary Banner
        n_completed = sum(1 for it in self.items if it.status == QueueStatus.COMPLETED)
        n_in_prog = sum(1 for it in self.items if it.status in (QueueStatus.CONVERTING, QueueStatus.PAUSED))
        n_queued = sum(1 for it in self.items if it.status in (QueueStatus.QUEUED, QueueStatus.INSPECTING))
        n_failed = sum(1 for it in self.items if it.status == QueueStatus.FAILED)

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

        if not self.engine.is_available():
            QMessageBox.warning(
                self,
                "DjVuLibre Required",
                "DjVuLibre utilities were not found. Please open the Settings tab to configure DjVuLibre.",
            )
            self._switch_top_tab(1)
            return

        opts = self.current_conversion_options()
        if not opts.save_alongside_source and not opts.output_folder:
            QMessageBox.warning(
                self,
                "Output Folder Required",
                "Please choose an Output Folder before starting conversion.",
            )
            return

        checked_ready = [
            it for it in self.items if it.checked and it.info is not None and it.page_count > 0
        ]
        if not checked_ready:
            return

        # Prefer uncompleted items first; if all checked items are already completed, re-run all checked
        pending_items = [it for it in checked_ready if it.status != QueueStatus.COMPLETED]
        target_items = pending_items if pending_items else checked_ready

        for it in target_items:
            it.status = QueueStatus.QUEUED
            it.progress = 0
            it.result = ConversionResult()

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
                self._active_batch_done += 1
            row = self._row_index_for_id(item_id)
            if row >= 0:
                self._update_row_widgets(row)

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
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))

    def _show_results_context_menu(self, pos) -> None:
        idx = self.tbl_results.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        if row < 0 or row >= len(self.items):
            return
        item = self.items[row]
        menu = QMenu(self)

        act_open = QAction("Open Converted Output", self)
        has_pdf = bool(item.result.output_path and item.result.output_path.is_file())
        act_open.setEnabled(has_pdf)
        act_open.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.result.output_path)))
        )
        menu.addAction(act_open)

        act_reveal = QAction("Show in Explorer", self)
        target_reveal = item.result.output_path if has_pdf else item.source_path
        act_reveal.setEnabled(target_reveal.exists())
        act_reveal.triggered.connect(lambda: self._reveal_in_explorer(target_reveal))
        menu.addAction(act_reveal)

        menu.exec(self.tbl_results.viewport().mapToGlobal(pos))

    @staticmethod
    def _reveal_in_explorer(path: Path) -> None:
        if os.name == "nt" and path.exists():
            subprocess.Popen(["explorer.exe", f"/select,{path}"])
        elif path.parent.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _open_output_folder(self) -> None:
        if self.settings.save_alongside_source and self.items:
            folder = self.items[0].source_path.parent
        else:
            raw = self.txt_output_folder.text().strip() or self.settings.default_output_folder
            folder = Path(raw)
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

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
                    "Pages",
                    "Status",
                    "Output PDF",
                    "PDF Size",
                    "Effective Quality",
                    "Used Fallback",
                    "Text Preserved",
                    "Bookmarks Preserved",
                    "Notes",
                ])
                for it in self.items:
                    writer.writerow([
                        it.filename,
                        str(it.source_path),
                        it.page_count,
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

        super().closeEvent(event)
