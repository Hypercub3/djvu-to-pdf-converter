"""Tabbed Output Format Customization & Bulk Profile Manager Dialog."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .models import (
    BinarizeMethod,
    BitonalCodec,
    ColorMode,
    ContinuousCodec,
    InitialPageLayout,
    InitialPageMode,
    MrcMode,
    OutputFormat,
    OutputProfile,
    PageSizeMode,
    PdfCompatibility,
    QualityPreset,
    ResolutionMode,
    SplitMode,
    SpreadSplitMode,
)
from .pdf_compression import find_jbig2_exe, find_qpdf_exe, get_jbig2_version
from .profiles import DEFAULT_PROFILE_ID, ProfileManager


def _wrap_scroll(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    widget.setStyleSheet("background: transparent;")
    scroll.setWidget(widget)
    return scroll


def _make_section_card(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("CardFrame")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(8)
    lbl = QLabel(title)
    lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #0F172A;")
    lay.addWidget(lbl)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("SubtleText")
        sub.setWordWrap(True)
        lay.addWidget(sub)
    return card, lay


def _set_combo_by_data(combo: QComboBox, value: str) -> None:
    idx = combo.findData(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)


class OutputCustomizationDialog(QDialog):
    """
    Comprehensive Output Format Customization & Profile Manager dialog.
    Supports switching built-in & custom profiles in bulk, restoring the Default profile,
    saving/renaming/deleting/importing/exporting custom profiles, and customizing every
    output parameter across 5 organized tabs.
    """

    def __init__(
        self,
        profile_manager: ProfileManager,
        current_profile: OutputProfile,
        parent: QWidget | None = None,
        per_file_name: Optional[str] = None,
        jbig2_available: bool = False,
        djvulibre_dir: Optional[Path] = None,
        initial_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.profile_manager = profile_manager
        self._working_profile = current_profile.clone()
        self._per_file_name = per_file_name
        self._jbig2_available = jbig2_available
        self._djvulibre_dir = djvulibre_dir
        self._loading_widgets = False

        if per_file_name:
            self.setWindowTitle(f"Customize Output for {per_file_name}")
        else:
            self.setWindowTitle("Customize Output Format & Profiles")
        self.resize(840, 680)
        self.setMinimumSize(740, 560)

        self._build_ui()
        self._populate_profile_combo(select_id=self._working_profile.id)
        self._load_profile_into_widgets(self._working_profile)
        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

    @property
    def result_profile(self) -> OutputProfile:
        return self._working_profile.clone()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # --- Top Bulk Profile Manager Card ---
        prof_card = QFrame()
        prof_card.setObjectName("CardFrame")
        p_lay = QVBoxLayout(prof_card)
        p_lay.setContentsMargins(14, 10, 14, 10)
        p_lay.setSpacing(8)

        p_top = QHBoxLayout()
        p_top.setSpacing(8)
        lbl_p = QLabel("Profile:")
        lbl_p.setStyleSheet("font-weight: 700; color: #0F172A;")
        p_top.addWidget(lbl_p)

        self.cmb_profile = QComboBox()
        self.cmb_profile.setMinimumWidth(260)
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_combo_changed)
        p_top.addWidget(self.cmb_profile, 1)

        self.btn_save_profile = QPushButton("Save")
        self.btn_save_profile.setObjectName("SecondaryButton")
        self.btn_save_profile.setToolTip("Update the currently selected custom profile")
        self.btn_save_profile.clicked.connect(self._save_current_custom_profile)
        p_top.addWidget(self.btn_save_profile)

        self.btn_save_as = QPushButton("Save As...")
        self.btn_save_as.setObjectName("SecondaryButton")
        self.btn_save_as.setToolTip("Save current settings as a new named custom profile")
        self.btn_save_as.clicked.connect(self._save_as_new_profile)
        p_top.addWidget(self.btn_save_as)

        self.btn_rename_profile = QPushButton("Rename")
        self.btn_rename_profile.setObjectName("SecondaryButton")
        self.btn_rename_profile.clicked.connect(self._rename_custom_profile)
        p_top.addWidget(self.btn_rename_profile)

        self.btn_delete_profile = QPushButton("Delete")
        self.btn_delete_profile.setObjectName("SecondaryButton")
        self.btn_delete_profile.clicked.connect(self._delete_custom_profile)
        p_top.addWidget(self.btn_delete_profile)

        self.btn_restore_default = QPushButton("Restore Default")
        self.btn_restore_default.setObjectName("SecondaryButton")
        self.btn_restore_default.setToolTip("Reset all settings to the built-in Default profile")
        self.btn_restore_default.clicked.connect(self._restore_default_profile)
        p_top.addWidget(self.btn_restore_default)

        p_lay.addLayout(p_top)

        p_sub = QHBoxLayout()
        p_sub.setSpacing(8)
        self.lbl_profile_desc = QLabel("")
        self.lbl_profile_desc.setObjectName("SubtleText")
        self.lbl_profile_desc.setWordWrap(True)
        p_sub.addWidget(self.lbl_profile_desc, 1)

        btn_import = QPushButton("Import...")
        btn_import.setObjectName("IconNavButton")
        btn_import.setToolTip("Import custom profiles from a JSON file")
        btn_import.clicked.connect(self._import_profiles)
        p_sub.addWidget(btn_import)

        btn_export = QPushButton("Export...")
        btn_export.setObjectName("IconNavButton")
        btn_export.setToolTip("Export custom profiles to a JSON file")
        btn_export.clicked.connect(self._export_profiles)
        p_sub.addWidget(btn_export)

        p_lay.addLayout(p_sub)
        root.addWidget(prof_card)

        # --- Main 5-Tab Customization Area ---
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: 1px solid #DCE3EE; border-radius: 7px; background: #F8FAFC; top: -1px; }"
            "QTabBar::tab { background: #E2E8F0; color: #334155; padding: 7px 14px; margin-right: 3px; "
            "border-top-left-radius: 6px; border-top-right-radius: 6px; font-weight: 600; font-size: 12px; }"
            "QTabBar::tab:selected { background: #FFFFFF; color: #1967D2; border: 1px solid #DCE3EE; border-bottom: none; }"
            "QTabBar::tab:hover:!selected { background: #EEF2F7; color: #0F172A; }"
        )
        self.tabs.addTab(self._build_tab_color(), "Color && Cleanup")
        self.tabs.addTab(self._build_tab_compression(), "Compression && Codecs")
        self.tabs.addTab(self._build_tab_layout(), "Page Layout && Split")
        self.tabs.addTab(self._build_tab_pdf_security(), "PDF, Metadata && Security")
        self.tabs.addTab(self._build_tab_format_naming(), "Format && Naming")
        root.addWidget(self.tabs, 1)

        # --- Footer: Active Summary + Apply / Cancel ---
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.lbl_active_summary = QLabel("")
        self.lbl_active_summary.setStyleSheet(
            "font-size: 12px; color: #1E3A8A; background: #EEF4FC; border: 1px solid #C8DDF8; "
            "border-radius: 5px; padding: 5px 10px;"
        )
        self.lbl_active_summary.setWordWrap(True)
        footer.addWidget(self.lbl_active_summary, 1)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.setObjectName("SecondaryButton")
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)

        apply_lbl = "Apply to File" if self._per_file_name else "Apply Settings"
        self.btn_apply = QPushButton(apply_lbl)
        self.btn_apply.setObjectName("PrimaryButton")
        self.btn_apply.setMinimumWidth(124)
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        footer.addWidget(self.btn_apply)

        root.addLayout(footer)

    # --- Tab 1: Color & Scan Cleanup ---
    def _build_tab_color(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        # Card: Color Mode & Black & White Conversion
        c1, c1_lay = _make_section_card(
            "Color Mode & Black & White Conversion",
            "Convert color/yellowed scans to Grayscale or crisp 1-bit Black & White for dramatic file size savings.",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)
        form1.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.cmb_color_mode = QComboBox()
        for cm in ColorMode:
            self.cmb_color_mode.addItem(cm.label, cm.value)
        self.cmb_color_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("Color Mode:", self.cmb_color_mode)

        self.cmb_binarize = QComboBox()
        for bm in BinarizeMethod:
            self.cmb_binarize.addItem(bm.label, bm.value)
        self.cmb_binarize.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("B&W Binarization:", self.cmb_binarize)

        # Fixed threshold slider
        thr_row = QHBoxLayout()
        self.sld_bw_thresh = QSlider(Qt.Orientation.Horizontal)
        self.sld_bw_thresh.setRange(30, 235)
        self.sld_bw_thresh.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_bw_thresh = QLabel("165")
        self.lbl_bw_thresh.setFixedWidth(42)
        thr_row.addWidget(self.sld_bw_thresh, 1)
        thr_row.addWidget(self.lbl_bw_thresh)
        form1.addRow("Fixed Threshold:", thr_row)

        # Adaptive offset slider
        ad_row = QHBoxLayout()
        self.sld_bw_adaptive = QSlider(Qt.Orientation.Horizontal)
        self.sld_bw_adaptive.setRange(4, 36)
        self.sld_bw_adaptive.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_bw_adaptive = QLabel("14")
        self.lbl_bw_adaptive.setFixedWidth(42)
        ad_row.addWidget(self.sld_bw_adaptive, 1)
        ad_row.addWidget(self.lbl_bw_adaptive)
        form1.addRow("Adaptive Sensitivity:", ad_row)

        c1_lay.addLayout(form1)
        lay.addWidget(c1)

        # Card: DjVu MRC Layer Handling
        c2, c2_lay = _make_section_card(
            "DjVu Compound Layer (MRC) Handling",
            "Control how multi-layer DjVu scans (separate 1-bit text mask + continuous-tone background) are exported.",
        )
        form2 = QFormLayout()
        form2.setSpacing(9)
        self.cmb_mrc_mode = QComboBox()
        for mm in MrcMode:
            self.cmb_mrc_mode.addItem(mm.label, mm.value)
        self.cmb_mrc_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        form2.addRow("MRC Layer Mode:", self.cmb_mrc_mode)
        c2_lay.addLayout(form2)
        lay.addWidget(c2)

        # Card: Scan Cleanup & Enhancement
        c3, c3_lay = _make_section_card(
            "Scan Cleanup & Tone Enhancement",
            "Clean yellowed paper, adjust ink contrast/gamma, remove 1-bit scanner dust, or invert for Dark Mode.",
        )
        form3 = QFormLayout()
        form3.setSpacing(9)

        self.cmb_whitening = QComboBox()
        self.cmb_whitening.addItem("Auto (Follow Quality Preset)", "auto")
        self.cmb_whitening.addItem("Off (Keep Raw Paper Tone)", "off")
        self.cmb_whitening.addItem("Subtle (Light Paper Bleaching)", "subtle")
        self.cmb_whitening.addItem("Strong (Remove Aged/Show-Through Background)", "strong")
        self.cmb_whitening.currentIndexChanged.connect(self._on_any_widget_changed)
        form3.addRow("Paper Whitening:", self.cmb_whitening)

        cg_row = QHBoxLayout()
        cg_row.setSpacing(14)
        self.spn_contrast = QDoubleSpinBox()
        self.spn_contrast.setRange(0.4, 2.2)
        self.spn_contrast.setSingleStep(0.1)
        self.spn_contrast.setDecimals(2)
        self.spn_contrast.valueChanged.connect(self._on_any_widget_changed)
        cg_row.addWidget(QLabel("Contrast:"))
        cg_row.addWidget(self.spn_contrast)

        self.spn_gamma = QDoubleSpinBox()
        self.spn_gamma.setRange(0.4, 2.2)
        self.spn_gamma.setSingleStep(0.1)
        self.spn_gamma.setDecimals(2)
        self.spn_gamma.valueChanged.connect(self._on_any_widget_changed)
        cg_row.addWidget(QLabel("Gamma:"))
        cg_row.addWidget(self.spn_gamma)
        cg_row.addStretch(1)
        form3.addRow("Tone Curve:", cg_row)
        c3_lay.addLayout(form3)

        self.chk_despeckle = QCheckBox("Despeckle 1-bit pages (remove isolated scanner dust dots; improves G4/JBIG2 ratio)")
        self.chk_despeckle.toggled.connect(self._on_any_widget_changed)
        c3_lay.addWidget(self.chk_despeckle)

        self.chk_invert = QCheckBox("Invert colors (Dark Mode output: white text on black background)")
        self.chk_invert.toggled.connect(self._on_any_widget_changed)
        c3_lay.addWidget(self.chk_invert)

        lay.addWidget(c3)
        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 2: Compression & Codecs ---
    def _build_tab_compression(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        c1, c1_lay = _make_section_card(
            "Base Quality & Output Resolution",
            "Choose a base quality preset, manually set output resolution by Target DPI or Scale % of source, or cap maximum layer DPI.",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_quality = QComboBox()
        for q in QualityPreset:
            self.cmb_quality.addItem(q.label, q.value)
        self.cmb_quality.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("Quality Preset:", self.cmb_quality)

        res_row = QHBoxLayout()
        res_row.setSpacing(10)
        self.cmb_res_mode = QComboBox()
        self.cmb_res_mode.setMinimumWidth(215)
        for rm in ResolutionMode:
            self.cmb_res_mode.addItem(rm.label, rm.value)
        self.cmb_res_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        res_row.addWidget(self.cmb_res_mode)

        self.spn_target_dpi = QSpinBox()
        self.spn_target_dpi.setRange(36, 1200)
        self.spn_target_dpi.setSingleStep(25)
        self.spn_target_dpi.setValue(300)
        self.spn_target_dpi.setSuffix(" DPI")
        self.spn_target_dpi.setFixedWidth(110)
        self.spn_target_dpi.setToolTip("Exact target output resolution in dots per inch (36–1200 DPI)")
        self.spn_target_dpi.valueChanged.connect(self._on_any_widget_changed)
        res_row.addWidget(self.spn_target_dpi)

        self.spn_res_scale = QSpinBox()
        self.spn_res_scale.setRange(10, 400)
        self.spn_res_scale.setSingleStep(10)
        self.spn_res_scale.setValue(100)
        self.spn_res_scale.setSuffix("%")
        self.spn_res_scale.setFixedWidth(100)
        self.spn_res_scale.setToolTip("Scale output pixel resolution as a percentage of source resolution (10%–400%)")
        self.spn_res_scale.valueChanged.connect(self._on_any_widget_changed)
        res_row.addWidget(self.spn_res_scale)

        self.lbl_res_hint = QLabel("")
        self.lbl_res_hint.setObjectName("SubtleText")
        res_row.addWidget(self.lbl_res_hint)
        res_row.addStretch(1)
        form1.addRow("Output Resolution:", res_row)

        dpi_row = QHBoxLayout()
        dpi_row.setSpacing(12)
        self.spn_mask_dpi = QSpinBox()
        self.spn_mask_dpi.setRange(0, 600)
        self.spn_mask_dpi.setSingleStep(20)
        self.spn_mask_dpi.setSpecialValueText("Preset / Native")
        self.spn_mask_dpi.setSuffix(" DPI")
        self.spn_mask_dpi.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_mask_dpi_cap = QLabel("Text / 1-bit Mask Max:")
        dpi_row.addWidget(self.lbl_mask_dpi_cap)
        dpi_row.addWidget(self.spn_mask_dpi)

        self.spn_bg_dpi = QSpinBox()
        self.spn_bg_dpi.setRange(0, 600)
        self.spn_bg_dpi.setSingleStep(20)
        self.spn_bg_dpi.setSpecialValueText("Preset / Native")
        self.spn_bg_dpi.setSuffix(" DPI")
        self.spn_bg_dpi.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_bg_dpi_cap = QLabel("Photo / Background Max:")
        dpi_row.addWidget(self.lbl_bg_dpi_cap)
        dpi_row.addWidget(self.spn_bg_dpi)
        dpi_row.addStretch(1)
        form1.addRow("Resolution Caps:", dpi_row)

        c1_lay.addLayout(form1)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Continuous-Tone & Bitonal Codecs",
            "Choose specific PDF image compression filters or leave on Auto to let the engine pick the smallest stream.",
        )
        form2 = QFormLayout()
        form2.setSpacing(9)

        self.cmb_cont_codec = QComboBox()
        for cc in ContinuousCodec:
            self.cmb_cont_codec.addItem(cc.label, cc.value)
        self.cmb_cont_codec.currentIndexChanged.connect(self._on_any_widget_changed)
        form2.addRow("Continuous-Tone Codec:", self.cmb_cont_codec)

        jq_row = QHBoxLayout()
        jq_row.setSpacing(12)
        self.spn_jpeg_q = QSpinBox()
        self.spn_jpeg_q.setRange(0, 96)
        self.spn_jpeg_q.setSpecialValueText("Preset Default")
        self.spn_jpeg_q.valueChanged.connect(self._on_any_widget_changed)
        jq_row.addWidget(QLabel("JPEG Quality (30–96):"))
        jq_row.addWidget(self.spn_jpeg_q)

        self.cmb_subsample = QComboBox()
        self.cmb_subsample.addItem("Auto (4:4:4 at Q≥90)", "auto")
        self.cmb_subsample.addItem("4:2:0 (Smaller)", "4:2:0")
        self.cmb_subsample.addItem("4:4:4 (Sharpest Color)", "4:4:4")
        self.cmb_subsample.currentIndexChanged.connect(self._on_any_widget_changed)
        jq_row.addWidget(QLabel("Chroma:"))
        jq_row.addWidget(self.cmb_subsample)

        self.spn_jpx_rate = QDoubleSpinBox()
        self.spn_jpx_rate.setRange(0.0, 200.0)
        self.spn_jpx_rate.setDecimals(1)
        self.spn_jpx_rate.setSingleStep(5.0)
        self.spn_jpx_rate.setSpecialValueText("Preset")
        self.spn_jpx_rate.setToolTip("JPEG 2000 target compression ratio (higher = smaller file, e.g. 48–120)")
        self.spn_jpx_rate.valueChanged.connect(self._on_any_widget_changed)
        jq_row.addWidget(QLabel("JP2 Ratio:"))
        jq_row.addWidget(self.spn_jpx_rate)
        jq_row.addStretch(1)
        form2.addRow("JPEG / JP2 Tuning:", jq_row)

        self.cmb_bitonal_codec = QComboBox()
        for bc in BitonalCodec:
            self.cmb_bitonal_codec.addItem(bc.label, bc.value)
        self.cmb_bitonal_codec.currentIndexChanged.connect(self._on_any_widget_changed)
        form2.addRow("Bitonal (1-bit) Codec:", self.cmb_bitonal_codec)

        jb_row = QHBoxLayout()
        jb_row.setSpacing(10)
        self.spn_jbig2_thr = QDoubleSpinBox()
        self.spn_jbig2_thr.setRange(0.70, 0.98)
        self.spn_jbig2_thr.setSingleStep(0.02)
        self.spn_jbig2_thr.setDecimals(2)
        self.spn_jbig2_thr.valueChanged.connect(self._on_any_widget_changed)
        jb_row.addWidget(self.spn_jbig2_thr)
        self.lbl_jb_hint = QLabel("")
        self.lbl_jb_hint.setObjectName("SubtleText")
        jb_row.addWidget(self.lbl_jb_hint, 1)
        form2.addRow("JBIG2 Similarity:", jb_row)

        c2_lay.addLayout(form2)
        lay.addWidget(c2)

        # Card: PDF Compression & Optional JBIG2 Encoder (moved from Settings tab into Profiles)
        c_adv, c_adv_lay = _make_section_card(
            "PDF Compression & Optional JBIG2 Encoder",
            "Advanced compression preserves DjVu's 3-layer Mixed Raster Content (sharp 1-bit text masks "
            "over compact backgrounds), uses JPEG 2000 (JPXDecode) when smaller than JPEG, and optionally "
            "applies jbig2enc symbol dictionaries across bitonal pages.",
        )

        self.chk_preserve_mrc = QCheckBox(
            "Reconstruct 3-layer MRC pages in PDF (sharp 1-bit text mask + downsampled background)"
        )
        self.chk_preserve_mrc.toggled.connect(self._on_preserve_mrc_toggled)
        c_adv_lay.addWidget(self.chk_preserve_mrc)

        self.chk_use_jpx = QCheckBox(
            "Allow JPEG 2000 (JPXDecode) for wavelet/continuous-tone layers when smaller than JPEG"
        )
        self.chk_use_jpx.toggled.connect(self._on_any_widget_changed)
        c_adv_lay.addWidget(self.chk_use_jpx)

        self.chk_jbig2_symbols = QCheckBox(
            "Use multi-page JBIG2 shared symbol dictionaries when jbig2enc is available (Match source stays lossless)"
        )
        self.chk_jbig2_symbols.toggled.connect(self._on_any_widget_changed)
        c_adv_lay.addWidget(self.chk_jbig2_symbols)

        jb2_row = QHBoxLayout()
        jb2_row.setSpacing(8)
        lbl_jb2 = QLabel("jbig2enc Binary:")
        lbl_jb2.setFixedWidth(115)
        jb2_row.addWidget(lbl_jb2)

        self.txt_jbig2_path = QLineEdit()
        self.txt_jbig2_path.setPlaceholderText("Optional — auto-detect jbig2.exe from PATH or tools/ folder...")
        self.txt_jbig2_path.textChanged.connect(self._on_jbig2_path_changed)
        jb2_row.addWidget(self.txt_jbig2_path, 1)

        btn_browse_jb2 = QPushButton("Browse...")
        btn_browse_jb2.setObjectName("SecondaryButton")
        btn_browse_jb2.clicked.connect(self._browse_jbig2_exe)
        jb2_row.addWidget(btn_browse_jb2)

        btn_detect_jb2 = QPushButton("Auto-Detect")
        btn_detect_jb2.setObjectName("SecondaryButton")
        btn_detect_jb2.clicked.connect(self._autodetect_jbig2)
        jb2_row.addWidget(btn_detect_jb2)
        c_adv_lay.addLayout(jb2_row)

        jb2_st_row = QHBoxLayout()
        jb2_st_row.setSpacing(10)
        lbl_jb2_st = QLabel("JBIG2 Status:")
        lbl_jb2_st.setFixedWidth(115)
        jb2_st_row.addWidget(lbl_jb2_st)

        self.lbl_jbig2_badge = QLabel("Checking...")
        jb2_st_row.addWidget(self.lbl_jbig2_badge)
        jb2_st_row.addStretch(1)
        c_adv_lay.addLayout(jb2_st_row)

        lay.addWidget(c_adv)

        c3, c3_lay = _make_section_card(
            "Target File Size Auto-Tuning",
            "Optionally specify a maximum target PDF size (e.g. 25 MB for email or Kindle). The engine will automatically step down DPI and quality when needed.",
        )
        t_row = QHBoxLayout()
        self.spn_target_mb = QDoubleSpinBox()
        self.spn_target_mb.setRange(0.0, 2000.0)
        self.spn_target_mb.setDecimals(1)
        self.spn_target_mb.setSingleStep(5.0)
        self.spn_target_mb.setSpecialValueText("Disabled (No Size Cap)")
        self.spn_target_mb.setSuffix(" MB")
        self.spn_target_mb.setMinimumWidth(180)
        self.spn_target_mb.valueChanged.connect(self._on_any_widget_changed)
        t_row.addWidget(QLabel("Target Max Size per PDF:"))
        t_row.addWidget(self.spn_target_mb)
        t_row.addStretch(1)
        c3_lay.addLayout(t_row)
        lay.addWidget(c3)

        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 3: Page Layout & Split ---
    def _build_tab_layout(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        c1, c1_lay = _make_section_card(
            "Page Size Normalization & Margins",
            "Keep native physical book dimensions or fit/center every page onto a standard paper size (searchable text coordinates stay aligned).",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_page_size = QComboBox()
        for ps in PageSizeMode:
            self.cmb_page_size.addItem(ps.label, ps.value)
        self.cmb_page_size.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("Page Size:", self.cmb_page_size)

        sz_row = QHBoxLayout()
        sz_row.setSpacing(10)
        self.spn_custom_w = QDoubleSpinBox()
        self.spn_custom_w.setRange(50.0, 1000.0)
        self.spn_custom_w.setSuffix(" mm")
        self.spn_custom_w.valueChanged.connect(self._on_any_widget_changed)
        self.spn_custom_h = QDoubleSpinBox()
        self.spn_custom_h.setRange(50.0, 1000.0)
        self.spn_custom_h.setSuffix(" mm")
        self.spn_custom_h.valueChanged.connect(self._on_any_widget_changed)
        self.spn_margin_mm = QDoubleSpinBox()
        self.spn_margin_mm.setRange(0.0, 50.0)
        self.spn_margin_mm.setSingleStep(1.0)
        self.spn_margin_mm.setDecimals(1)
        self.spn_margin_mm.setSuffix(" mm")
        self.spn_margin_mm.valueChanged.connect(self._on_any_widget_changed)
        sz_row.addWidget(QLabel("Custom W:"))
        sz_row.addWidget(self.spn_custom_w)
        sz_row.addWidget(QLabel("H:"))
        sz_row.addWidget(self.spn_custom_h)
        sz_row.addWidget(QLabel("Uniform Margin:"))
        sz_row.addWidget(self.spn_margin_mm)
        sz_row.addStretch(1)
        form1.addRow("Dimensions:", sz_row)

        self.chk_auto_rotate = QCheckBox("Auto-rotate target page orientation to match landscape source pages")
        self.chk_auto_rotate.toggled.connect(self._on_any_widget_changed)
        c1_lay.addLayout(form1)
        c1_lay.addWidget(self.chk_auto_rotate)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Border Repair, Deskew & Double-Page Spreads",
            "Automatically clean scanned edges, straighten crooked pages, or split 2-page book spreads down the gutter.",
        )
        self.chk_auto_crop = QCheckBox("Auto-crop black flatbed/overhead scanner borders")
        self.chk_auto_crop.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_auto_crop)

        self.chk_trim_ws = QCheckBox("Trim excessive blank whitespace margins around page content")
        self.chk_trim_ws.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_trim_ws)

        self.chk_auto_deskew = QCheckBox("Auto-deskew slightly crooked scanned pages (up to ±5°)")
        self.chk_auto_deskew.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_auto_deskew)

        sp_form = QFormLayout()
        self.cmb_spread_split = QComboBox()
        for sm in SpreadSplitMode:
            self.cmb_spread_split.addItem(sm.label, sm.value)
        self.cmb_spread_split.currentIndexChanged.connect(self._on_any_widget_changed)
        sp_form.addRow("Double-Page Spreads:", self.cmb_spread_split)
        c2_lay.addLayout(sp_form)
        lay.addWidget(c2)

        c3, c3_lay = _make_section_card(
            "Page Range & Output PDF Splitting",
            "Convert a subset of pages or split large books into separate PDFs by page count, size limit, or top-level chapters.",
        )
        form3 = QFormLayout()
        form3.setSpacing(9)

        self.txt_page_range = QLineEdit()
        self.txt_page_range.setPlaceholderText("All pages (examples: 1-20, 25, 30-end, odd, even)")
        self.txt_page_range.textChanged.connect(self._on_any_widget_changed)
        form3.addRow("Page Range:", self.txt_page_range)

        self.cmb_split_mode = QComboBox()
        for spm in SplitMode:
            self.cmb_split_mode.addItem(spm.label, spm.value)
        self.cmb_split_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        form3.addRow("Split Output PDF:", self.cmb_split_mode)

        sp_vals = QHBoxLayout()
        sp_vals.setSpacing(12)
        self.spn_split_pages = QSpinBox()
        self.spn_split_pages.setRange(1, 5000)
        self.spn_split_pages.setSuffix(" pages")
        self.spn_split_pages.valueChanged.connect(self._on_any_widget_changed)
        self.spn_split_mb = QDoubleSpinBox()
        self.spn_split_mb.setRange(1.0, 2000.0)
        self.spn_split_mb.setDecimals(1)
        self.spn_split_mb.setSuffix(" MB")
        self.spn_split_mb.valueChanged.connect(self._on_any_widget_changed)
        sp_vals.addWidget(QLabel("Pages per File:"))
        sp_vals.addWidget(self.spn_split_pages)
        sp_vals.addWidget(QLabel("Max Size per File:"))
        sp_vals.addWidget(self.spn_split_mb)
        sp_vals.addStretch(1)
        form3.addRow("Split Thresholds:", sp_vals)

        c3_lay.addLayout(form3)
        lay.addWidget(c3)

        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 4: PDF Standards, Metadata & Security ---
    def _build_tab_pdf_security(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        c1, c1_lay = _make_section_card(
            "PDF Standard, Compatibility & Viewer Behavior",
            "Choose modern compact PDF 1.5+, universal Legacy PDF 1.4, or archival PDF/A-2b with embedded sRGB OutputIntent.",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_pdf_compat = QComboBox()
        for pc in PdfCompatibility:
            self.cmb_pdf_compat.addItem(pc.label, pc.value)
        self.cmb_pdf_compat.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("PDF Compatibility:", self.cmb_pdf_compat)

        fwv_row = QHBoxLayout()
        self.chk_fast_web = QCheckBox("Fast Web View (Linearize via qpdf)")
        self.chk_fast_web.toggled.connect(self._on_any_widget_changed)
        qpdf_ok = find_qpdf_exe() is not None
        lbl_qpdf = QLabel("qpdf detected" if qpdf_ok else "optional: requires qpdf on PATH")
        lbl_qpdf.setObjectName("SubtleText")
        fwv_row.addWidget(self.chk_fast_web)
        fwv_row.addWidget(lbl_qpdf)
        fwv_row.addStretch(1)
        form1.addRow("Web Optimization:", fwv_row)

        vw_row = QHBoxLayout()
        vw_row.setSpacing(10)
        self.cmb_init_layout = QComboBox()
        for il in InitialPageLayout:
            self.cmb_init_layout.addItem(il.label, il.value)
        self.cmb_init_layout.currentIndexChanged.connect(self._on_any_widget_changed)
        self.cmb_init_mode = QComboBox()
        for im in InitialPageMode:
            self.cmb_init_mode.addItem(im.label, im.value)
        self.cmb_init_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        vw_row.addWidget(QLabel("Layout:"))
        vw_row.addWidget(self.cmb_init_layout, 1)
        vw_row.addWidget(QLabel("Panel:"))
        vw_row.addWidget(self.cmb_init_mode, 1)
        form1.addRow("Initial View:", vw_row)

        pl_row = QHBoxLayout()
        self.spn_roman_pages = QSpinBox()
        self.spn_roman_pages.setRange(0, 500)
        self.spn_roman_pages.setSpecialValueText("Off (Arabic 1, 2, 3...)")
        self.spn_roman_pages.setSuffix(" front pages (i, ii, ...)")
        self.spn_roman_pages.valueChanged.connect(self._on_any_widget_changed)
        pl_row.addWidget(self.spn_roman_pages)
        pl_row.addStretch(1)
        form1.addRow("Page Labels:", pl_row)

        c1_lay.addLayout(form1)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Bookmarks, Searchable Text & Document Metadata",
            "Control embedded DjVu navigation/text preservation and PDF document properties.",
        )
        pres_row = QHBoxLayout()
        self.chk_keep_bookmarks = QCheckBox("Preserve bookmarks")
        self.chk_keep_bookmarks.toggled.connect(self._on_any_widget_changed)
        self.chk_keep_text = QCheckBox("Preserve searchable OCR text")
        self.chk_keep_text.toggled.connect(self._on_any_widget_changed)
        self.chk_strip_meta = QCheckBox("Strip metadata (privacy)")
        self.chk_strip_meta.toggled.connect(self._on_any_widget_changed)
        pres_row.addWidget(self.chk_keep_bookmarks)
        pres_row.addWidget(self.chk_keep_text)
        pres_row.addWidget(self.chk_strip_meta)
        pres_row.addStretch(1)
        c2_lay.addLayout(pres_row)

        meta_grid = QGridLayout()
        meta_grid.setSpacing(8)
        self.txt_meta_title = QLineEdit()
        self.txt_meta_title.setPlaceholderText("Default: source filename")
        self.txt_meta_title.textChanged.connect(self._on_any_widget_changed)
        self.txt_meta_author = QLineEdit()
        self.txt_meta_author.setPlaceholderText("Optional author")
        self.txt_meta_author.textChanged.connect(self._on_any_widget_changed)
        self.txt_meta_subject = QLineEdit()
        self.txt_meta_subject.setPlaceholderText("Optional subject")
        self.txt_meta_subject.textChanged.connect(self._on_any_widget_changed)
        self.txt_meta_keywords = QLineEdit()
        self.txt_meta_keywords.setPlaceholderText("Optional comma-separated keywords")
        self.txt_meta_keywords.textChanged.connect(self._on_any_widget_changed)
        meta_grid.addWidget(QLabel("Title:"), 0, 0)
        meta_grid.addWidget(self.txt_meta_title, 0, 1)
        meta_grid.addWidget(QLabel("Author:"), 0, 2)
        meta_grid.addWidget(self.txt_meta_author, 0, 3)
        meta_grid.addWidget(QLabel("Subject:"), 1, 0)
        meta_grid.addWidget(self.txt_meta_subject, 1, 1)
        meta_grid.addWidget(QLabel("Keywords:"), 1, 2)
        meta_grid.addWidget(self.txt_meta_keywords, 1, 3)
        c2_lay.addLayout(meta_grid)
        lay.addWidget(c2)

        c3, c3_lay = _make_section_card(
            "PDF Security & Permissions (AES-256 Encryption)",
            "Protect output PDFs with open/owner passwords and fine-grained usage permissions (disabled in PDF/A-2b).",
        )
        self.chk_encrypt = QCheckBox("Encrypt output PDF with AES-256")
        self.chk_encrypt.toggled.connect(self._on_any_widget_changed)
        c3_lay.addWidget(self.chk_encrypt)

        pw_grid = QGridLayout()
        pw_grid.setSpacing(8)
        self.txt_user_pw = QLineEdit()
        self.txt_user_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_user_pw.setPlaceholderText("Required to open PDF (optional)")
        self.txt_user_pw.textChanged.connect(self._on_any_widget_changed)
        self.txt_owner_pw = QLineEdit()
        self.txt_owner_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_owner_pw.setPlaceholderText("Required to change permissions")
        self.txt_owner_pw.textChanged.connect(self._on_any_widget_changed)
        pw_grid.addWidget(QLabel("Open Password:"), 0, 0)
        pw_grid.addWidget(self.txt_user_pw, 0, 1)
        pw_grid.addWidget(QLabel("Owner Password:"), 0, 2)
        pw_grid.addWidget(self.txt_owner_pw, 0, 3)
        c3_lay.addLayout(pw_grid)

        perm_row = QHBoxLayout()
        self.chk_allow_print = QCheckBox("Allow Printing")
        self.chk_allow_print.toggled.connect(self._on_any_widget_changed)
        self.chk_allow_copy = QCheckBox("Allow Text / Image Copying")
        self.chk_allow_copy.toggled.connect(self._on_any_widget_changed)
        self.chk_allow_modify = QCheckBox("Allow Editing / Annotations")
        self.chk_allow_modify.toggled.connect(self._on_any_widget_changed)
        perm_row.addWidget(self.chk_allow_print)
        perm_row.addWidget(self.chk_allow_copy)
        perm_row.addWidget(self.chk_allow_modify)
        perm_row.addStretch(1)
        c3_lay.addLayout(perm_row)
        lay.addWidget(c3)

        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 5: Output Format & Naming ---
    def _build_tab_format_naming(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        c1, c1_lay = _make_section_card(
            "Target Output File Format",
            "Convert DjVu documents to PDF (default) or export as Multi-Page TIFF, CBZ image archive, or extracted Plain Text.",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_output_format = QComboBox()
        for fmt in OutputFormat:
            self.cmb_output_format.addItem(fmt.label, fmt.value)
        self.cmb_output_format.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("Output Format:", self.cmb_output_format)

        self.cmb_tiff_comp = QComboBox()
        self.cmb_tiff_comp.addItem("Auto (CCITT G4 for 1-bit, LZW for tonal)", "auto")
        self.cmb_tiff_comp.addItem("CCITT Group 4 (1-bit Lossless)", "group4")
        self.cmb_tiff_comp.addItem("LZW (Lossless Grayscale/Color)", "lzw")
        self.cmb_tiff_comp.addItem("JPEG-in-TIFF (Compact Tonal)", "jpeg")
        self.cmb_tiff_comp.currentIndexChanged.connect(self._on_any_widget_changed)
        form1.addRow("TIFF Compression:", self.cmb_tiff_comp)

        cbz_row = QHBoxLayout()
        self.cmb_cbz_fmt = QComboBox()
        self.cmb_cbz_fmt.addItem("JPEG (.jpg)", "jpeg")
        self.cmb_cbz_fmt.addItem("PNG (.png — Lossless)", "png")
        self.cmb_cbz_fmt.addItem("WebP (.webp — Compact)", "webp")
        self.cmb_cbz_fmt.currentIndexChanged.connect(self._on_any_widget_changed)
        self.spn_cbz_q = QSpinBox()
        self.spn_cbz_q.setRange(25, 96)
        self.spn_cbz_q.setPrefix("Quality ")
        self.spn_cbz_q.valueChanged.connect(self._on_any_widget_changed)
        cbz_row.addWidget(self.cmb_cbz_fmt)
        cbz_row.addWidget(self.spn_cbz_q)
        cbz_row.addStretch(1)
        form1.addRow("CBZ Image Format:", cbz_row)

        c1_lay.addLayout(form1)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Filename Template & Folder Structure",
            "Customize output filenames using dynamic tokens and optionally mirror subfolder hierarchies when adding folders.",
        )
        form2 = QFormLayout()
        form2.setSpacing(9)

        self.txt_name_template = QLineEdit()
        self.txt_name_template.setPlaceholderText("{name}")
        self.txt_name_template.textChanged.connect(self._on_any_widget_changed)
        form2.addRow("Filename Template:", self.txt_name_template)

        tok_row = QHBoxLayout()
        tok_row.setSpacing(6)
        for tok in ("{name}", "{profile}", "{quality}", "{color}", "{dpi}", "{date}"):
            btn_t = QPushButton(tok)
            btn_t.setObjectName("IconNavButton")
            btn_t.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_t.clicked.connect(lambda _c=False, t=tok: self._insert_filename_token(t))
            tok_row.addWidget(btn_t)
        tok_row.addStretch(1)
        form2.addRow("Insert Token:", tok_row)

        self.lbl_name_preview = QLabel("")
        self.lbl_name_preview.setObjectName("SubtleText")
        form2.addRow("Example Output:", self.lbl_name_preview)

        c2_lay.addLayout(form2)

        self.chk_preserve_folders = QCheckBox(
            "Mirror subfolder hierarchy inside Output Folder when converting folders recursively"
        )
        self.chk_preserve_folders.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_preserve_folders)

        lay.addWidget(c2)
        lay.addStretch(1)
        return _wrap_scroll(page)

    # ------------------------------------------------------------------
    # Profile Management
    # ------------------------------------------------------------------

    def _populate_profile_combo(self, select_id: Optional[str] = None) -> None:
        self._loading_widgets = True
        try:
            self.cmb_profile.clear()
            builtins = self.profile_manager.builtin_profiles()
            customs = self.profile_manager.custom_profiles()

            for p in builtins:
                label = f"★ {p.name} (Default)" if p.id == DEFAULT_PROFILE_ID else p.name
                self.cmb_profile.addItem(label, p.id)

            if customs:
                self.cmb_profile.insertSeparator(self.cmb_profile.count())
                hdr_idx = self.cmb_profile.count()
                self.cmb_profile.addItem("Custom", "")
                model = self.cmb_profile.model()
                hdr_item = model.item(hdr_idx) if hasattr(model, "item") else None
                if hdr_item is not None:
                    hdr_item.setFlags(Qt.ItemFlag.NoItemFlags)
                    hdr_font = QFont(self.cmb_profile.font())
                    hdr_font.setWeight(QFont.Weight.Bold)
                    hdr_item.setFont(hdr_font)
                    hdr_item.setForeground(QColor("#475569"))
                    hdr_item.setBackground(QColor("#F1F5F9"))
                for p in customs:
                    self.cmb_profile.addItem(p.name, p.id)

            if select_id:
                idx = self.cmb_profile.findData(select_id)
                if idx >= 0:
                    self.cmb_profile.setCurrentIndex(idx)
                else:
                    self.cmb_profile.setCurrentIndex(0)
        finally:
            self._loading_widgets = False
        self._update_profile_buttons()

    def _selected_combo_profile(self) -> Optional[OutputProfile]:
        pid = self.cmb_profile.currentData()
        if not pid:
            return None
        return self.profile_manager.get_by_id(str(pid))

    def _on_profile_combo_changed(self, _idx: int) -> None:
        if self._loading_widgets:
            return
        prof = self._selected_combo_profile()
        if prof is None:
            return
        self._working_profile = prof.clone()
        self._load_profile_into_widgets(self._working_profile)

    def _restore_default_profile(self) -> None:
        default_prof = self.profile_manager.get_default_profile()
        self._working_profile = default_prof.clone()
        self._populate_profile_combo(select_id=DEFAULT_PROFILE_ID)
        self._load_profile_into_widgets(self._working_profile)

    def _save_current_custom_profile(self) -> None:
        self._collect_widgets_into_profile()
        sel = self._selected_combo_profile()
        if sel is None or sel.is_builtin:
            self._save_as_new_profile()
            return
        self._working_profile.id = sel.id
        self._working_profile.name = sel.name
        self._working_profile.is_builtin = False
        saved = self.profile_manager.save_custom_profile(self._working_profile, overwrite_existing_id=True)
        self._working_profile = saved.clone()
        self._populate_profile_combo(select_id=saved.id)
        self._update_summary_and_states()

    def _save_as_new_profile(self) -> None:
        self._collect_widgets_into_profile()
        suggested = (
            f"{self._working_profile.name} (Copy)"
            if self._working_profile.is_builtin
            else self._working_profile.name
        )
        name, ok = QInputDialog.getText(
            self,
            "Save Custom Profile",
            "Enter a name for this output profile:",
            text=suggested,
        )
        if not ok or not name.strip():
            return
        desc, ok_d = QInputDialog.getText(
            self,
            "Profile Description (Optional)",
            "Short description for this profile:",
            text=self._working_profile.description if not self._working_profile.is_builtin else "",
        )
        if not ok_d:
            desc = ""

        new_prof = self._working_profile.clone(new_id="", new_name=name.strip(), is_builtin=False)
        new_prof.description = desc.strip() or "Custom user output profile."
        saved = self.profile_manager.save_custom_profile(new_prof, overwrite_existing_id=False)
        self._working_profile = saved.clone()
        self._populate_profile_combo(select_id=saved.id)
        self._update_summary_and_states()

    def _rename_custom_profile(self) -> None:
        sel = self._selected_combo_profile()
        if sel is None or sel.is_builtin:
            return
        new_name, ok = QInputDialog.getText(
            self,
            "Rename Custom Profile",
            "New profile name:",
            text=sel.name,
        )
        if not ok or not new_name.strip():
            return
        renamed = self.profile_manager.rename_custom_profile(sel.id, new_name.strip())
        if renamed:
            self._working_profile.name = renamed.name
            self._populate_profile_combo(select_id=renamed.id)
            self._update_summary_and_states()

    def _delete_custom_profile(self) -> None:
        sel = self._selected_combo_profile()
        if sel is None or sel.is_builtin:
            return
        ans = QMessageBox.question(
            self,
            "Delete Custom Profile",
            f"Delete custom profile '{sel.name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.profile_manager.delete_custom_profile(sel.id)
        self._restore_default_profile()

    def _import_profiles(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Import Profiles JSON",
            "",
            "JSON Files (*.json);;All Files (*.*)",
        )
        if not path_str:
            return
        try:
            imported = self.profile_manager.import_profiles_json(Path(path_str))
            if not imported:
                QMessageBox.information(self, "Import Profiles", "No profiles found in that JSON file.")
                return
            last = imported[-1]
            self._working_profile = last.clone()
            self._populate_profile_combo(select_id=last.id)
            self._load_profile_into_widgets(self._working_profile)
            QMessageBox.information(
                self,
                "Import Profiles",
                f"Imported {len(imported)} custom profile(s).",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Import Error", f"Could not import profiles:\n{exc}")

    def _export_profiles(self) -> None:
        customs = self.profile_manager.custom_profiles()
        include_all = len(customs) == 0
        if not include_all:
            ans = QMessageBox.question(
                self,
                "Export Profiles",
                f"Export only your {len(customs)} custom profile(s)?\n(Click 'No' to export all profiles including built-ins.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                return
            include_all = ans == QMessageBox.StandardButton.No

        save_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Profiles JSON",
            "djvu_converter_profiles.json",
            "JSON Files (*.json)",
        )
        if not save_str:
            return
        try:
            cnt = self.profile_manager.export_profiles_json(Path(save_str), include_builtins=include_all)
            QMessageBox.information(self, "Export Profiles", f"Exported {cnt} profile(s) to:\n{save_str}")
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", f"Could not export profiles:\n{exc}")

    def _insert_filename_token(self, token: str) -> None:
        cur = self.txt_name_template.text()
        if cur and not cur.endswith(("_", "-", " ")):
            self.txt_name_template.setText(f"{cur}_{token}")
        else:
            self.txt_name_template.setText(f"{cur}{token}")

    def _on_preserve_mrc_toggled(self, checked: bool) -> None:
        if self._loading_widgets:
            return
        self._loading_widgets = True
        try:
            target = MrcMode.PRESERVE.value if checked else MrcMode.FLATTEN.value
            _set_combo_by_data(self.cmb_mrc_mode, target)
        finally:
            self._loading_widgets = False
        self._on_any_widget_changed()

    def _on_jbig2_path_changed(self, _text: str) -> None:
        if self._loading_widgets:
            return
        self._refresh_jbig2_badge(self.txt_jbig2_path.text())
        self._on_any_widget_changed()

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

    def _autodetect_jbig2(self) -> None:
        detected = find_jbig2_exe("", extra_dirs=(self._djvulibre_dir,))
        if detected:
            self.txt_jbig2_path.setText(str(detected))
        else:
            self._refresh_jbig2_badge(self.txt_jbig2_path.text())

    def _refresh_jbig2_badge(self, preferred_jb2: str) -> None:
        resolved = find_jbig2_exe(preferred_jb2.strip(), extra_dirs=(self._djvulibre_dir,))
        self._jbig2_available = resolved is not None
        if resolved:
            ver = get_jbig2_version(resolved)
            self.lbl_jbig2_badge.setText(f"Ready — {ver} ({resolved})")
            self.lbl_jbig2_badge.setStyleSheet(
                "font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 10px; "
                "background: #DCFCE7; color: #15803D;"
            )
            self.lbl_jb_hint.setText(
                "jbig2enc detected — higher threshold (0.90–0.95) is safer against glyph substitution."
            )
        else:
            self.lbl_jbig2_badge.setText(
                "Optional — Not detected (using built-in lossless CCITT Group 4)"
            )
            self.lbl_jbig2_badge.setStyleSheet(
                "font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 10px; "
                "background: #F1F5F9; color: #475569;"
            )
            self.lbl_jb_hint.setText("jbig2enc not installed (falls back to lossless CCITT Group 4).")

    # ------------------------------------------------------------------
    # Data <-> Widget Synchronization
    # ------------------------------------------------------------------

    def _load_profile_into_widgets(self, p: OutputProfile) -> None:
        self._loading_widgets = True
        try:
            # Tab 1: Color & Cleanup
            _set_combo_by_data(self.cmb_color_mode, p.color_mode.value)
            _set_combo_by_data(self.cmb_binarize, p.binarize_method.value)
            self.sld_bw_thresh.setValue(max(30, min(235, p.bw_threshold)))
            self.sld_bw_adaptive.setValue(max(4, min(36, p.bw_adaptive_offset)))
            _set_combo_by_data(self.cmb_mrc_mode, p.mrc_mode.value)
            _set_combo_by_data(self.cmb_whitening, p.paper_whitening)
            self.spn_contrast.setValue(p.contrast)
            self.spn_gamma.setValue(p.gamma)
            self.chk_despeckle.setChecked(p.despeckle)
            self.chk_invert.setChecked(p.invert_colors)

            # Tab 2: Compression
            _set_combo_by_data(self.cmb_quality, p.quality.value)
            _set_combo_by_data(self.cmb_res_mode, p.resolution_mode.value)
            self.spn_target_dpi.setValue(max(36, min(1200, p.target_dpi)))
            self.spn_res_scale.setValue(max(10, min(400, p.resolution_scale_pct)))
            self.spn_mask_dpi.setValue(max(0, min(600, p.custom_mask_dpi)))
            self.spn_bg_dpi.setValue(max(0, min(600, p.custom_bg_dpi)))
            _set_combo_by_data(self.cmb_cont_codec, p.continuous_codec.value)
            self.spn_jpeg_q.setValue(max(0, min(96, p.jpeg_quality)))
            _set_combo_by_data(self.cmb_subsample, p.jpeg_subsampling)
            self.spn_jpx_rate.setValue(max(0.0, min(200.0, p.jpx_rate)))
            _set_combo_by_data(self.cmb_bitonal_codec, p.bitonal_codec.value)
            self.spn_jbig2_thr.setValue(max(0.70, min(0.98, p.jbig2_threshold)))
            self.chk_preserve_mrc.setChecked(p.mrc_mode == MrcMode.PRESERVE)
            self.chk_use_jpx.setChecked(p.use_jpeg2000)
            self.chk_jbig2_symbols.setChecked(p.jbig2_symbol_mode)
            self.txt_jbig2_path.setText(p.jbig2_path)
            self.spn_target_mb.setValue(max(0.0, min(2000.0, p.target_max_mb)))

            # Tab 3: Page Layout & Split
            _set_combo_by_data(self.cmb_page_size, p.page_size_mode.value)
            self.spn_custom_w.setValue(p.custom_page_width_mm)
            self.spn_custom_h.setValue(p.custom_page_height_mm)
            self.spn_margin_mm.setValue(p.margin_mm)
            self.chk_auto_rotate.setChecked(p.auto_rotate_landscape)
            self.chk_auto_crop.setChecked(p.auto_crop_borders)
            self.chk_trim_ws.setChecked(p.trim_whitespace)
            self.chk_auto_deskew.setChecked(p.auto_deskew)
            _set_combo_by_data(self.cmb_spread_split, p.spread_split_mode.value)
            self.txt_page_range.setText(p.page_range)
            _set_combo_by_data(self.cmb_split_mode, p.split_mode.value)
            self.spn_split_pages.setValue(max(1, p.split_every_n_pages))
            self.spn_split_mb.setValue(max(1.0, p.split_max_mb))

            # Tab 4: PDF, Metadata & Security
            _set_combo_by_data(self.cmb_pdf_compat, p.pdf_compatibility.value)
            self.chk_fast_web.setChecked(p.fast_web_view)
            _set_combo_by_data(self.cmb_init_layout, p.initial_page_layout.value)
            _set_combo_by_data(self.cmb_init_mode, p.initial_page_mode.value)
            self.spn_roman_pages.setValue(max(0, p.front_matter_roman_pages))
            self.chk_keep_bookmarks.setChecked(p.preserve_bookmarks)
            self.chk_keep_text.setChecked(p.preserve_text)
            self.chk_strip_meta.setChecked(p.strip_metadata)
            self.txt_meta_title.setText(p.meta_title)
            self.txt_meta_author.setText(p.meta_author)
            self.txt_meta_subject.setText(p.meta_subject)
            self.txt_meta_keywords.setText(p.meta_keywords)
            self.chk_encrypt.setChecked(p.encrypt_pdf)
            self.txt_user_pw.setText(p.user_password)
            self.txt_owner_pw.setText(p.owner_password)
            self.chk_allow_print.setChecked(p.allow_print)
            self.chk_allow_copy.setChecked(p.allow_copy)
            self.chk_allow_modify.setChecked(p.allow_modify)

            # Tab 5: Format & Naming
            _set_combo_by_data(self.cmb_output_format, p.output_format.value)
            _set_combo_by_data(self.cmb_tiff_comp, p.tiff_compression)
            _set_combo_by_data(self.cmb_cbz_fmt, p.cbz_image_format)
            self.spn_cbz_q.setValue(max(25, min(96, p.cbz_quality)))
            self.txt_name_template.setText(p.filename_template or "{name}")
            self.chk_preserve_folders.setChecked(p.preserve_folder_structure)
        finally:
            self._loading_widgets = False

        self._refresh_jbig2_badge(p.jbig2_path)
        self._update_profile_buttons()
        self._update_summary_and_states()

    def _collect_widgets_into_profile(self) -> OutputProfile:
        p = self._working_profile
        p.color_mode = ColorMode(self.cmb_color_mode.currentData())
        p.binarize_method = BinarizeMethod(self.cmb_binarize.currentData())
        p.bw_threshold = self.sld_bw_thresh.value()
        p.bw_adaptive_offset = self.sld_bw_adaptive.value()
        p.mrc_mode = MrcMode(self.cmb_mrc_mode.currentData())
        p.paper_whitening = str(self.cmb_whitening.currentData())
        p.contrast = float(self.spn_contrast.value())
        p.gamma = float(self.spn_gamma.value())
        p.despeckle = self.chk_despeckle.isChecked()
        p.invert_colors = self.chk_invert.isChecked()

        p.quality = QualityPreset(self.cmb_quality.currentData())
        p.resolution_mode = ResolutionMode(self.cmb_res_mode.currentData())
        p.target_dpi = self.spn_target_dpi.value()
        p.resolution_scale_pct = self.spn_res_scale.value()
        p.custom_mask_dpi = self.spn_mask_dpi.value()
        p.custom_bg_dpi = self.spn_bg_dpi.value()
        p.continuous_codec = ContinuousCodec(self.cmb_cont_codec.currentData())
        p.use_jpeg2000 = self.chk_use_jpx.isChecked()
        p.jpeg_quality = self.spn_jpeg_q.value()
        p.jpeg_subsampling = str(self.cmb_subsample.currentData())
        p.jpx_rate = float(self.spn_jpx_rate.value())
        p.bitonal_codec = BitonalCodec(self.cmb_bitonal_codec.currentData())
        p.jbig2_symbol_mode = self.chk_jbig2_symbols.isChecked()
        p.jbig2_path = self.txt_jbig2_path.text().strip()
        p.jbig2_threshold = float(self.spn_jbig2_thr.value())
        p.target_max_mb = float(self.spn_target_mb.value())

        p.page_size_mode = PageSizeMode(self.cmb_page_size.currentData())
        p.custom_page_width_mm = float(self.spn_custom_w.value())
        p.custom_page_height_mm = float(self.spn_custom_h.value())
        p.margin_mm = float(self.spn_margin_mm.value())
        p.auto_rotate_landscape = self.chk_auto_rotate.isChecked()
        p.auto_crop_borders = self.chk_auto_crop.isChecked()
        p.trim_whitespace = self.chk_trim_ws.isChecked()
        p.auto_deskew = self.chk_auto_deskew.isChecked()
        p.spread_split_mode = SpreadSplitMode(self.cmb_spread_split.currentData())
        p.page_range = self.txt_page_range.text().strip()
        p.split_mode = SplitMode(self.cmb_split_mode.currentData())
        p.split_every_n_pages = self.spn_split_pages.value()
        p.split_max_mb = float(self.spn_split_mb.value())

        p.pdf_compatibility = PdfCompatibility(self.cmb_pdf_compat.currentData())
        p.fast_web_view = self.chk_fast_web.isChecked()
        p.initial_page_layout = InitialPageLayout(self.cmb_init_layout.currentData())
        p.initial_page_mode = InitialPageMode(self.cmb_init_mode.currentData())
        p.front_matter_roman_pages = self.spn_roman_pages.value()
        p.preserve_bookmarks = self.chk_keep_bookmarks.isChecked()
        p.preserve_text = self.chk_keep_text.isChecked()
        p.strip_metadata = self.chk_strip_meta.isChecked()
        p.meta_title = self.txt_meta_title.text().strip()
        p.meta_author = self.txt_meta_author.text().strip()
        p.meta_subject = self.txt_meta_subject.text().strip()
        p.meta_keywords = self.txt_meta_keywords.text().strip()
        p.encrypt_pdf = self.chk_encrypt.isChecked()
        p.user_password = self.txt_user_pw.text()
        p.owner_password = self.txt_owner_pw.text()
        p.allow_print = self.chk_allow_print.isChecked()
        p.allow_copy = self.chk_allow_copy.isChecked()
        p.allow_modify = self.chk_allow_modify.isChecked()

        p.output_format = OutputFormat(self.cmb_output_format.currentData())
        p.tiff_compression = str(self.cmb_tiff_comp.currentData())
        p.cbz_image_format = str(self.cmb_cbz_fmt.currentData())
        p.cbz_quality = self.spn_cbz_q.value()
        p.filename_template = self.txt_name_template.text().strip() or "{name}"
        p.preserve_folder_structure = self.chk_preserve_folders.isChecked()
        return p

    def _on_any_widget_changed(self, *_args) -> None:
        if self._loading_widgets:
            return
        self._collect_widgets_into_profile()
        self._update_summary_and_states()

    def _update_profile_buttons(self) -> None:
        sel = self._selected_combo_profile()
        is_custom = sel is not None and not sel.is_builtin
        self.btn_save_profile.setEnabled(is_custom)
        self.btn_rename_profile.setEnabled(is_custom)
        self.btn_delete_profile.setEnabled(is_custom)

    def _update_summary_and_states(self) -> None:
        p = self._working_profile
        self.lbl_bw_thresh.setText(str(p.bw_threshold))
        self.lbl_bw_adaptive.setText(str(p.bw_adaptive_offset))

        # Resolution mode visibility & max-cap enablement
        self.spn_target_dpi.setVisible(p.resolution_mode == ResolutionMode.TARGET_DPI)
        self.spn_res_scale.setVisible(p.resolution_mode == ResolutionMode.SCALE_PERCENT)
        if p.resolution_mode == ResolutionMode.TARGET_DPI:
            self.lbl_res_hint.setText("Renders pages at exact DPI (overrides max caps below)")
        elif p.resolution_mode == ResolutionMode.SCALE_PERCENT:
            self.lbl_res_hint.setText("Scales native page pixel resolution (overrides max caps below)")
        else:
            self.lbl_res_hint.setText("Uses preset quality and optional max DPI caps below")

        caps_enabled = not p.has_manual_resolution
        self.lbl_mask_dpi_cap.setEnabled(caps_enabled)
        self.spn_mask_dpi.setEnabled(caps_enabled)
        self.lbl_bg_dpi_cap.setEnabled(caps_enabled)
        self.spn_bg_dpi.setEnabled(caps_enabled)

        # Contextual enablement
        is_bw = p.color_mode == ColorMode.BW_1BIT
        self.cmb_binarize.setEnabled(is_bw)
        self.sld_bw_thresh.setEnabled(is_bw and p.binarize_method == BinarizeMethod.FIXED)
        self.sld_bw_adaptive.setEnabled(
            is_bw and p.binarize_method in (BinarizeMethod.ADAPTIVE, BinarizeMethod.SMART_HYBRID)
        )

        is_custom_sz = p.page_size_mode == PageSizeMode.CUSTOM
        self.spn_custom_w.setEnabled(is_custom_sz)
        self.spn_custom_h.setEnabled(is_custom_sz)
        self.chk_auto_rotate.setEnabled(p.page_size_mode != PageSizeMode.NATIVE)

        self.spn_split_pages.setEnabled(p.split_mode == SplitMode.EVERY_N_PAGES)
        self.spn_split_mb.setEnabled(p.split_mode == SplitMode.MAX_SIZE_MB)

        is_pdf = p.output_format == OutputFormat.PDF
        is_pdfa = p.pdf_compatibility == PdfCompatibility.PDFA_2B
        is_legacy = p.pdf_compatibility == PdfCompatibility.LEGACY_1_4

        # Sync the 3-layer MRC checkbox with cmb_mrc_mode without looping
        self._loading_widgets = True
        try:
            self.chk_preserve_mrc.setChecked(p.mrc_mode == MrcMode.PRESERVE)
        finally:
            self._loading_widgets = False
        self.chk_preserve_mrc.setEnabled(is_pdf)
        self.chk_use_jpx.setEnabled(
            is_pdf and (not is_legacy) and p.continuous_codec in (ContinuousCodec.AUTO, ContinuousCodec.JPEG2000)
        )
        self.chk_jbig2_symbols.setEnabled(
            is_pdf and (not is_legacy) and p.bitonal_codec in (BitonalCodec.AUTO, BitonalCodec.JBIG2_LOSSY)
        )
        self.spn_jbig2_thr.setEnabled(
            is_pdf
            and (not is_legacy)
            and p.bitonal_codec in (BitonalCodec.AUTO, BitonalCodec.JBIG2_LOSSY)
            and (p.bitonal_codec == BitonalCodec.JBIG2_LOSSY or p.jbig2_symbol_mode)
        )

        meta_enabled = is_pdf and not p.strip_metadata
        for w in (self.txt_meta_title, self.txt_meta_author, self.txt_meta_subject, self.txt_meta_keywords):
            w.setEnabled(meta_enabled)

        enc_allowed = is_pdf and not is_pdfa
        self.chk_encrypt.setEnabled(enc_allowed)
        enc_on = enc_allowed and p.encrypt_pdf
        for w in (
            self.txt_user_pw,
            self.txt_owner_pw,
            self.chk_allow_print,
            self.chk_allow_copy,
            self.chk_allow_modify,
        ):
            w.setEnabled(enc_on)

        self.cmb_tiff_comp.setEnabled(p.output_format == OutputFormat.TIFF)
        self.cmb_cbz_fmt.setEnabled(p.output_format == OutputFormat.CBZ)
        self.spn_cbz_q.setEnabled(p.output_format == OutputFormat.CBZ and p.cbz_image_format != "png")

        # Profile description + modified indicator
        sel = self._selected_combo_profile()
        if sel is not None:
            modified = not p.matches_settings(sel)
            desc = sel.description or "Custom output profile."
            if modified:
                self.lbl_profile_desc.setText(f"Modified from '{sel.name}' (unsaved) — {desc}")
                self.lbl_profile_desc.setStyleSheet("font-size: 12px; color: #B45309;")
            else:
                self.lbl_profile_desc.setText(desc)
                self.lbl_profile_desc.setStyleSheet("font-size: 12px; color: #475569;")

        # Live filename example
        tmpl = p.filename_template or "{name}"
        sample_dpi = p.resolve_manual_dpi(300) or p.custom_bg_dpi or p.custom_mask_dpi or 300
        try:
            ex = tmpl.format(
                name="Sample_Book",
                profile=p.name.replace(" ", "_"),
                quality=p.quality.value,
                color=p.color_mode.value,
                dpi=str(sample_dpi),
                date=datetime.now().strftime("%Y-%m-%d"),
            )
        except Exception:
            ex = "Sample_Book"
        self.lbl_name_preview.setText(f"{ex}{p.output_format.extension}")

        # Active summary chips
        tags = p.short_summary_tags()
        if tags:
            self.lbl_active_summary.setText(f"Active customizations:  {'  •  '.join(tags[:8])}")
        else:
            self.lbl_active_summary.setText(
                f"Standard settings:  {p.quality.label} • Auto Color • 3-Layer MRC • Modern PDF 1.5+"
            )

    def _on_apply_clicked(self) -> None:
        self._collect_widgets_into_profile()
        self.accept()
