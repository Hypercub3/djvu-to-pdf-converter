"""Top-level 'Settings' tab for DjVuLibre engine, output file handling, and performance."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .djvu_engine import DjVuEngine, find_djvulibre_dir, get_djvulibre_version
from .models import AppSettings, ConflictPolicy
from .tooltip_texts import CONFLICT_POLICY_TOOLTIPS
from .tooltips import format_tooltip, set_combo_item_tooltips, set_paired_tooltip


class SettingsPanel(QWidget):
    """Settings tab allowing users to configure DjVuLibre, output handling, and worker performance."""

    settings_changed = Signal(object)  # AppSettings

    def __init__(
        self,
        engine: DjVuEngine,
        initial_settings: AppSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self._settings = initial_settings
        self._build_ui()
        self._load_into_widgets(initial_settings)

    def _build_ui(self) -> None:
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(16, 14, 16, 14)
        root_lay.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")

        content = QWidget()
        content.setStyleSheet("background: transparent;")
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 4, 0)
        outer.setSpacing(14)

        # Card 1: DjVuLibre Engine
        eng_card = QFrame()
        eng_card.setObjectName("CardFrame")
        eng_lay = QVBoxLayout(eng_card)
        eng_lay.setContentsMargins(18, 16, 18, 16)
        eng_lay.setSpacing(10)

        lbl_eng_title = QLabel("DjVuLibre Engine")
        lbl_eng_title.setObjectName("CardTitle")
        eng_lay.addWidget(lbl_eng_title)

        lbl_eng_desc = QLabel(
            "Page decoding, bookmark inspection, and hidden text extraction use DjVuLibre's "
            "ddjvu, djvused, and djvudump utilities combined with PyMuPDF."
        )
        lbl_eng_desc.setObjectName("SubtleText")
        lbl_eng_desc.setWordWrap(True)
        eng_lay.addWidget(lbl_eng_desc)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        lbl_dir = QLabel("DjVuLibre Folder:")
        lbl_dir.setFixedWidth(125)
        dir_row.addWidget(lbl_dir)

        self.txt_djvu_dir = QLineEdit()
        self.txt_djvu_dir.setPlaceholderText("Auto-detect from standard installation paths...")
        set_paired_tooltip(
            format_tooltip(
                "DjVuLibre Installation Folder",
                "Directory containing DjVuLibre's command-line executables (ddjvu.exe, djvused.exe, and djvudump.exe).",
                details=[
                    "Leave blank: Automatically searches standard Program Files paths, system PATH, and bundled tools/ folders.",
                    "Custom install: Enter or browse to a portable or custom DjVuLibre directory.",
                ],
            ),
            lbl_dir,
            self.txt_djvu_dir,
        )
        dir_row.addWidget(self.txt_djvu_dir, 1)

        btn_browse_djvu = QPushButton("Browse...")
        btn_browse_djvu.setObjectName("SecondaryButton")
        btn_browse_djvu.setToolTip(
            format_tooltip(
                "Browse for DjVuLibre Folder",
                "Open a folder browser to select the directory containing ddjvu.exe and djvused.exe.",
            )
        )
        btn_browse_djvu.clicked.connect(self._browse_djvu_dir)
        dir_row.addWidget(btn_browse_djvu)

        btn_autodetect = QPushButton("Auto-Detect")
        btn_autodetect.setObjectName("SecondaryButton")
        btn_autodetect.setToolTip(
            format_tooltip(
                "Auto-Detect DjVuLibre Installation",
                "Scans standard Windows installation folders, Program Files, and system PATH to locate DjVuLibre automatically.",
            )
        )
        btn_autodetect.clicked.connect(self._autodetect_djvu)
        dir_row.addWidget(btn_autodetect)
        eng_lay.addLayout(dir_row)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        lbl_st = QLabel("Engine Status:")
        lbl_st.setFixedWidth(125)
        status_row.addWidget(lbl_st)

        self.lbl_engine_badge = QLabel("Checking...")
        set_paired_tooltip(
            format_tooltip(
                "DjVuLibre Engine Verification Status",
                "Confirms whether DjVuLibre utilities are found and responsive, showing the detected version and resolved directory path.",
            ),
            lbl_st,
            self.lbl_engine_badge,
        )
        status_row.addWidget(self.lbl_engine_badge)
        status_row.addStretch(1)
        eng_lay.addLayout(status_row)

        outer.addWidget(eng_card)

        # Card 2: Output & File Handling
        out_card = QFrame()
        out_card.setObjectName("CardFrame")
        out_lay = QVBoxLayout(out_card)
        out_lay.setContentsMargins(18, 16, 18, 16)
        out_lay.setSpacing(12)

        lbl_out_title = QLabel("Output & Existing File Handling")
        lbl_out_title.setObjectName("CardTitle")
        out_lay.addWidget(lbl_out_title)

        self.chk_alongside = QCheckBox("Save converted PDFs in the same folder as each source DjVu file")
        self.chk_alongside.setToolTip(
            format_tooltip(
                "Save Converted Output Alongside Source Files",
                "Writes each converted PDF, TIFF, CBZ, or TXT directly into the same directory where its source .djvu file lives instead of into one central Output Folder.",
                details=[
                    "When checked: Disables the Default Output Folder field below and the Output Folder bar on the Batch Convert tab.",
                    "Great for: Converting files scattered across many project or library folders in place.",
                ],
            )
        )
        self.chk_alongside.toggled.connect(self._on_alongside_toggled)
        out_lay.addWidget(self.chk_alongside)

        def_dir_row = QHBoxLayout()
        def_dir_row.setSpacing(8)
        lbl_def_out = QLabel("Default Output:")
        lbl_def_out.setFixedWidth(125)
        def_dir_row.addWidget(lbl_def_out)

        self.txt_default_out = QLineEdit()
        set_paired_tooltip(
            format_tooltip(
                "Default Output Destination Folder",
                "Fallback destination directory pre-filled on the Batch Convert tab whenever 'Save in the same folder as source' is unchecked.",
                note="Disabled while 'Save converted PDFs in the same folder as each source DjVu file' is checked.",
            ),
            lbl_def_out,
            self.txt_default_out,
        )
        def_dir_row.addWidget(self.txt_default_out, 1)

        self.btn_browse_out = QPushButton("Browse...")
        self.btn_browse_out.setObjectName("SecondaryButton")
        self.btn_browse_out.setToolTip(
            format_tooltip(
                "Browse for Default Output Folder",
                "Select the default destination folder for converted output files.",
            )
        )
        self.btn_browse_out.clicked.connect(self._browse_default_out)
        def_dir_row.addWidget(self.btn_browse_out)
        out_lay.addLayout(def_dir_row)

        conflict_row = QHBoxLayout()
        conflict_row.setSpacing(8)
        lbl_conf = QLabel("If PDF Exists:")
        lbl_conf.setFixedWidth(125)
        conflict_row.addWidget(lbl_conf)

        self.cmb_conflict = QComboBox()
        self.cmb_conflict.addItem("Auto-rename new file — e.g. book (1).pdf (recommended)", ConflictPolicy.RENAME.value)
        self.cmb_conflict.addItem("Overwrite existing PDF file", ConflictPolicy.OVERWRITE.value)
        self.cmb_conflict.addItem("Skip file if target PDF already exists", ConflictPolicy.SKIP.value)
        set_combo_item_tooltips(self.cmb_conflict, CONFLICT_POLICY_TOOLTIPS)
        set_paired_tooltip(
            format_tooltip(
                "Existing File Conflict Policy",
                "Decides what happens when a converted output file with the exact same filename already exists in the destination folder.",
                note="Open the dropdown and hover over Auto-rename, Overwrite, or Skip to compare behaviors.",
            ),
            lbl_conf,
            self.cmb_conflict,
        )
        self.cmb_conflict.setMinimumWidth(360)
        conflict_row.addWidget(self.cmb_conflict)
        conflict_row.addStretch(1)
        out_lay.addLayout(conflict_row)

        outer.addWidget(out_card)

        # Card 4: Performance & Preview Cache
        perf_card = QFrame()
        perf_card.setObjectName("CardFrame")
        perf_lay = QVBoxLayout(perf_card)
        perf_lay.setContentsMargins(18, 16, 18, 16)
        perf_lay.setSpacing(12)

        lbl_perf_title = QLabel("Performance & Preview Cache")
        lbl_perf_title.setObjectName("CardTitle")
        perf_lay.addWidget(lbl_perf_title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)

        lbl_threads = QLabel("Parallel Page Workers:")
        lbl_threads.setFixedWidth(145)
        grid.addWidget(lbl_threads, 0, 0)

        self.spin_threads = QSpinBox()
        self.spin_threads.setRange(1, 8)
        self.spin_threads.setSuffix(" threads")
        self.spin_threads.setFixedWidth(130)
        grid.addWidget(self.spin_threads, 0, 1)

        lbl_th_hint = QLabel("Higher values speed up multi-page DjVu rendering on multi-core CPUs.")
        lbl_th_hint.setObjectName("SubtleText")
        set_paired_tooltip(
            format_tooltip(
                "Parallel Page Worker Threads (1–8)",
                "Number of concurrent page-decoding and compression workers spawned while converting each multi-page DjVu document.",
                details=[
                    "Recommended: 4 threads on most desktops, or up to 6–8 on high-core-count CPUs with ample RAM.",
                    "Lower values (1–2): Keeps CPU and RAM usage minimal when running conversions quietly in the background.",
                ],
            ),
            lbl_threads,
            self.spin_threads,
            lbl_th_hint,
        )
        grid.addWidget(lbl_th_hint, 0, 2)

        lbl_cache = QLabel("Thumbnail Cache Size:")
        grid.addWidget(lbl_cache, 1, 0)

        self.spin_cache = QSpinBox()
        self.spin_cache.setRange(32, 512)
        self.spin_cache.setSingleStep(32)
        self.spin_cache.setSuffix(" pages")
        self.spin_cache.setFixedWidth(130)
        grid.addWidget(self.spin_cache, 1, 1)

        lbl_ca_hint = QLabel("Maximum rendered page previews kept in memory while browsing.")
        lbl_ca_hint.setObjectName("SubtleText")
        set_paired_tooltip(
            format_tooltip(
                "In-Memory Page Preview LRU Cache (32–512 Pages)",
                "Maximum number of rendered thumbnail and single-page preview images retained in RAM for instant back-and-forth scrolling.",
                details=[
                    "Higher values (256–512): Smoother scrolling across huge books with less re-rendering.",
                    "Lower values (32–96): Reduces memory footprint on constrained systems.",
                ],
            ),
            lbl_cache,
            self.spin_cache,
            lbl_ca_hint,
        )
        grid.addWidget(lbl_ca_hint, 1, 2)
        grid.setColumnStretch(2, 1)

        perf_lay.addLayout(grid)
        outer.addWidget(perf_card)
        outer.addStretch(1)

        scroll.setWidget(content)
        root_lay.addWidget(scroll, 1)

        # Bottom Save Action Bar (pinned outside scroll area so always visible)
        act_row = QHBoxLayout()
        self.lbl_saved_status = QLabel("")
        self.lbl_saved_status.setStyleSheet("color: #15803D; font-weight: 600;")
        act_row.addWidget(self.lbl_saved_status)
        act_row.addStretch(1)

        btn_apply = QPushButton("Save && Apply Settings")
        btn_apply.setObjectName("PrimaryButton")
        btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_apply.setToolTip(
            format_tooltip(
                "Save & Apply Application Settings",
                "Persists all settings on this page to settings.json, updates the DjVuLibre engine path and preview cache limit immediately, and re-inspects any previously failed queue items if DjVuLibre just became available.",
            )
        )
        btn_apply.clicked.connect(self.apply_settings)
        act_row.addWidget(btn_apply)
        root_lay.addLayout(act_row)

    def _load_into_widgets(self, s: AppSettings) -> None:
        self.txt_djvu_dir.setText(os.path.normpath(s.djvulibre_dir) if s.djvulibre_dir else "")

        self.chk_alongside.setChecked(s.save_alongside_source)
        self.txt_default_out.setText(os.path.normpath(s.default_output_folder) if s.default_output_folder else "")
        self.txt_default_out.setEnabled(not s.save_alongside_source)
        self.btn_browse_out.setEnabled(not s.save_alongside_source)

        idx = self.cmb_conflict.findData(s.conflict_policy.value)
        if idx >= 0:
            self.cmb_conflict.setCurrentIndex(idx)

        self.spin_threads.setValue(s.worker_threads)
        self.spin_cache.setValue(s.thumbnail_cache_size)
        self._refresh_engine_badge(s.djvulibre_dir)

    def _on_alongside_toggled(self, checked: bool) -> None:
        self.txt_default_out.setEnabled(not checked)
        self.btn_browse_out.setEnabled(not checked)

    def _browse_djvu_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select DjVuLibre Folder (containing ddjvu.exe and djvused.exe)",
            self.txt_djvu_dir.text() or r"C:\Program Files (x86)",
        )
        if chosen:
            norm = os.path.normpath(chosen)
            self.txt_djvu_dir.setText(norm)
            self._refresh_engine_badge(norm)

    def _autodetect_djvu(self) -> None:
        detected = find_djvulibre_dir("")
        if detected:
            self.txt_djvu_dir.setText(str(detected))
            self._refresh_engine_badge(str(detected))
        else:
            self._refresh_engine_badge("")

    def _browse_default_out(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Default Output Folder",
            self.txt_default_out.text() or str(Path.home()),
        )
        if chosen:
            self.txt_default_out.setText(os.path.normpath(chosen))

    def _refresh_engine_badge(self, preferred: str) -> None:
        resolved = find_djvulibre_dir(preferred.strip())
        if resolved:
            ver = get_djvulibre_version(resolved)
            self.lbl_engine_badge.setText(f"Ready — {ver} ({resolved})")
            self.lbl_engine_badge.setStyleSheet(
                "font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 10px; "
                "background: #DCFCE7; color: #15803D;"
            )
        else:
            self.lbl_engine_badge.setText("Not Found — Install DjVuLibre or browse to its folder")
            self.lbl_engine_badge.setStyleSheet(
                "font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 10px; "
                "background: #FEE2E2; color: #B91C1C;"
            )

    def apply_settings(self) -> None:
        cp_val = str(self.cmb_conflict.currentData() or ConflictPolicy.RENAME.value)
        updated = AppSettings(
            djvulibre_dir=self.txt_djvu_dir.text().strip(),
            default_output_folder=self.txt_default_out.text().strip(),
            save_alongside_source=self.chk_alongside.isChecked(),
            conflict_policy=ConflictPolicy(cp_val),
            worker_threads=self.spin_threads.value(),
            thumbnail_cache_size=self.spin_cache.value(),
        )
        self._settings = updated
        self.engine.set_djvulibre_dir(updated.djvulibre_dir)
        self._refresh_engine_badge(updated.djvulibre_dir)
        self.lbl_saved_status.setText("✓ Settings saved")
        self.settings_changed.emit(updated)
