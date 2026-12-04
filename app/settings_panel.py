"""Top-level 'Settings' tab for DjVuLibre engine, PDF compression/JBIG2 options, conflict policy, and performance."""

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
from .pdf_compression import find_jbig2_exe, get_jbig2_version


class SettingsPanel(QWidget):
    """Settings tab allowing users to configure DjVuLibre, PDF compression/JBIG2, conflict policy, and workers."""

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
        dir_row.addWidget(self.txt_djvu_dir, 1)

        btn_browse_djvu = QPushButton("Browse...")
        btn_browse_djvu.setObjectName("SecondaryButton")
        btn_browse_djvu.clicked.connect(self._browse_djvu_dir)
        dir_row.addWidget(btn_browse_djvu)

        btn_autodetect = QPushButton("Auto-Detect")
        btn_autodetect.setObjectName("SecondaryButton")
        btn_autodetect.clicked.connect(self._autodetect_djvu)
        dir_row.addWidget(btn_autodetect)
        eng_lay.addLayout(dir_row)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        lbl_st = QLabel("Engine Status:")
        lbl_st.setFixedWidth(125)
        status_row.addWidget(lbl_st)

        self.lbl_engine_badge = QLabel("Checking...")
        status_row.addWidget(self.lbl_engine_badge)
        status_row.addStretch(1)
        eng_lay.addLayout(status_row)

        outer.addWidget(eng_card)

        # Card 2: PDF Compression & Optional JBIG2 Encoder
        comp_card = QFrame()
        comp_card.setObjectName("CardFrame")
        comp_lay = QVBoxLayout(comp_card)
        comp_lay.setContentsMargins(18, 16, 18, 16)
        comp_lay.setSpacing(10)

        lbl_comp_title = QLabel("PDF Compression & Optional JBIG2 Encoder")
        lbl_comp_title.setObjectName("CardTitle")
        comp_lay.addWidget(lbl_comp_title)

        lbl_comp_desc = QLabel(
            "Advanced compression preserves DjVu's 3-layer Mixed Raster Content (sharp 1-bit text masks "
            "over compact backgrounds), uses JPEG 2000 (JPXDecode) when smaller than JPEG, and optionally "
            "applies jbig2enc symbol dictionaries across bitonal pages."
        )
        lbl_comp_desc.setObjectName("SubtleText")
        lbl_comp_desc.setWordWrap(True)
        comp_lay.addWidget(lbl_comp_desc)

        self.chk_preserve_mrc = QCheckBox(
            "Reconstruct 3-layer MRC pages in PDF (sharp 1-bit text mask + downsampled background)"
        )
        comp_lay.addWidget(self.chk_preserve_mrc)

        self.chk_use_jpx = QCheckBox(
            "Allow JPEG 2000 (JPXDecode) for wavelet/continuous-tone layers when smaller than JPEG"
        )
        comp_lay.addWidget(self.chk_use_jpx)

        self.chk_jbig2_symbols = QCheckBox(
            "Use multi-page JBIG2 shared symbol dictionaries when jbig2enc is available (Match source stays lossless)"
        )
        comp_lay.addWidget(self.chk_jbig2_symbols)

        jb2_row = QHBoxLayout()
        jb2_row.setSpacing(8)
        lbl_jb2 = QLabel("jbig2enc Binary:")
        lbl_jb2.setFixedWidth(125)
        jb2_row.addWidget(lbl_jb2)

        self.txt_jbig2_path = QLineEdit()
        self.txt_jbig2_path.setPlaceholderText("Optional — auto-detect jbig2.exe from PATH or tools/ folder...")
        jb2_row.addWidget(self.txt_jbig2_path, 1)

        btn_browse_jb2 = QPushButton("Browse...")
        btn_browse_jb2.setObjectName("SecondaryButton")
        btn_browse_jb2.clicked.connect(self._browse_jbig2_exe)
        jb2_row.addWidget(btn_browse_jb2)

        btn_detect_jb2 = QPushButton("Auto-Detect")
        btn_detect_jb2.setObjectName("SecondaryButton")
        btn_detect_jb2.clicked.connect(self._autodetect_jbig2)
        jb2_row.addWidget(btn_detect_jb2)
        comp_lay.addLayout(jb2_row)

        jb2_st_row = QHBoxLayout()
        jb2_st_row.setSpacing(10)
        lbl_jb2_st = QLabel("JBIG2 Status:")
        lbl_jb2_st.setFixedWidth(125)
        jb2_st_row.addWidget(lbl_jb2_st)

        self.lbl_jbig2_badge = QLabel("Checking...")
        jb2_st_row.addWidget(self.lbl_jbig2_badge)
        jb2_st_row.addStretch(1)
        comp_lay.addLayout(jb2_st_row)

        outer.addWidget(comp_card)

        # Card 3: Output & File Handling
        out_card = QFrame()
        out_card.setObjectName("CardFrame")
        out_lay = QVBoxLayout(out_card)
        out_lay.setContentsMargins(18, 16, 18, 16)
        out_lay.setSpacing(12)

        lbl_out_title = QLabel("Output & Existing File Handling")
        lbl_out_title.setObjectName("CardTitle")
        out_lay.addWidget(lbl_out_title)

        self.chk_alongside = QCheckBox("Save converted PDFs in the same folder as each source DjVu file")
        self.chk_alongside.toggled.connect(self._on_alongside_toggled)
        out_lay.addWidget(self.chk_alongside)

        def_dir_row = QHBoxLayout()
        def_dir_row.setSpacing(8)
        lbl_def_out = QLabel("Default Output:")
        lbl_def_out.setFixedWidth(125)
        def_dir_row.addWidget(lbl_def_out)

        self.txt_default_out = QLineEdit()
        def_dir_row.addWidget(self.txt_default_out, 1)

        self.btn_browse_out = QPushButton("Browse...")
        self.btn_browse_out.setObjectName("SecondaryButton")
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
        btn_apply.clicked.connect(self.apply_settings)
        act_row.addWidget(btn_apply)
        root_lay.addLayout(act_row)

    def _load_into_widgets(self, s: AppSettings) -> None:
        self.txt_djvu_dir.setText(s.djvulibre_dir)
        self.txt_jbig2_path.setText(s.jbig2_path)
        self.chk_preserve_mrc.setChecked(s.preserve_mrc_layers)
        self.chk_use_jpx.setChecked(s.use_jpeg2000)
        self.chk_jbig2_symbols.setChecked(s.jbig2_symbol_mode)

        self.chk_alongside.setChecked(s.save_alongside_source)
        self.txt_default_out.setText(s.default_output_folder)
        self.txt_default_out.setEnabled(not s.save_alongside_source)
        self.btn_browse_out.setEnabled(not s.save_alongside_source)

        idx = self.cmb_conflict.findData(s.conflict_policy.value)
        if idx >= 0:
            self.cmb_conflict.setCurrentIndex(idx)

        self.spin_threads.setValue(s.worker_threads)
        self.spin_cache.setValue(s.thumbnail_cache_size)
        self._refresh_engine_badge(s.djvulibre_dir)
        self._refresh_jbig2_badge(s.jbig2_path, s.djvulibre_dir)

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
            self.txt_djvu_dir.setText(chosen)
            self._refresh_engine_badge(chosen)
            self._refresh_jbig2_badge(self.txt_jbig2_path.text(), chosen)

    def _autodetect_djvu(self) -> None:
        detected = find_djvulibre_dir("")
        if detected:
            self.txt_djvu_dir.setText(str(detected))
            self._refresh_engine_badge(str(detected))
            self._refresh_jbig2_badge(self.txt_jbig2_path.text(), str(detected))
        else:
            self._refresh_engine_badge("")

    def _browse_jbig2_exe(self) -> None:
        exe_filter = "JBIG2 Encoder (jbig2.exe);;Executables (*.exe);;All Files (*.*)" if os.name == "nt" else "All Files (*)"
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select jbig2enc Executable (jbig2.exe)",
            self.txt_jbig2_path.text() or r"C:\Program Files",
            exe_filter,
        )
        if chosen:
            self.txt_jbig2_path.setText(chosen)
            self._refresh_jbig2_badge(chosen, self.txt_djvu_dir.text())

    def _autodetect_jbig2(self) -> None:
        djvu_d = find_djvulibre_dir(self.txt_djvu_dir.text().strip())
        detected = find_jbig2_exe("", extra_dirs=(djvu_d,))
        if detected:
            self.txt_jbig2_path.setText(str(detected))
            self._refresh_jbig2_badge(str(detected), self.txt_djvu_dir.text())
        else:
            self._refresh_jbig2_badge("", self.txt_djvu_dir.text())

    def _browse_default_out(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Default Output Folder",
            self.txt_default_out.text() or str(Path.home()),
        )
        if chosen:
            self.txt_default_out.setText(chosen)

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

    def _refresh_jbig2_badge(self, preferred_jb2: str, preferred_djvu: str = "") -> None:
        djvu_d = find_djvulibre_dir(preferred_djvu.strip())
        resolved = find_jbig2_exe(preferred_jb2.strip(), extra_dirs=(djvu_d,))
        if resolved:
            ver = get_jbig2_version(resolved)
            self.lbl_jbig2_badge.setText(f"Ready — {ver} ({resolved})")
            self.lbl_jbig2_badge.setStyleSheet(
                "font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 10px; "
                "background: #DCFCE7; color: #15803D;"
            )
        else:
            self.lbl_jbig2_badge.setText(
                "Optional — Not detected (using built-in lossless CCITT Group 4)"
            )
            self.lbl_jbig2_badge.setStyleSheet(
                "font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 10px; "
                "background: #F1F5F9; color: #475569;"
            )

    def apply_settings(self) -> None:
        cp_val = str(self.cmb_conflict.currentData() or ConflictPolicy.RENAME.value)
        updated = AppSettings(
            djvulibre_dir=self.txt_djvu_dir.text().strip(),
            jbig2_path=self.txt_jbig2_path.text().strip(),
            default_output_folder=self.txt_default_out.text().strip(),
            save_alongside_source=self.chk_alongside.isChecked(),
            conflict_policy=ConflictPolicy(cp_val),
            worker_threads=self.spin_threads.value(),
            thumbnail_cache_size=self.spin_cache.value(),
            preserve_mrc_layers=self.chk_preserve_mrc.isChecked(),
            use_jpeg2000=self.chk_use_jpx.isChecked(),
            jbig2_symbol_mode=self.chk_jbig2_symbols.isChecked(),
        )
        self._settings = updated
        self.engine.set_djvulibre_dir(updated.djvulibre_dir)
        self.engine.set_jbig2_path(updated.jbig2_path)
        self._refresh_engine_badge(updated.djvulibre_dir)
        self._refresh_jbig2_badge(updated.jbig2_path, updated.djvulibre_dir)
        self.lbl_saved_status.setText("✓ Settings saved")
        self.settings_changed.emit(updated)
