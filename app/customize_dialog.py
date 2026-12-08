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
from .tooltip_texts import (
    BINARIZE_METHOD_TOOLTIPS,
    BITONAL_CODEC_TOOLTIPS,
    CBZ_FMT_TOOLTIPS,
    COLOR_MODE_TOOLTIPS,
    CONTINUOUS_CODEC_TOOLTIPS,
    FILENAME_TOKEN_TOOLTIPS,
    INITIAL_LAYOUT_TOOLTIPS,
    INITIAL_MODE_TOOLTIPS,
    JPEG_SUBSAMPLING_TOOLTIPS,
    MRC_MODE_TOOLTIPS,
    OUTPUT_FORMAT_TOOLTIPS,
    PAGE_SIZE_TOOLTIPS,
    PAPER_WHITENING_TOOLTIPS,
    PDF_COMPAT_TOOLTIPS,
    QUALITY_PRESET_TOOLTIPS,
    RESOLUTION_MODE_TOOLTIPS,
    SPLIT_MODE_TOOLTIPS,
    SPREAD_SPLIT_TOOLTIPS,
    TIFF_COMP_TOOLTIPS,
    describe_profile_tooltip,
)
from .tooltips import format_tooltip, set_combo_item_tooltips, set_paired_tooltip


def _add_tip_row(form: QFormLayout, label_text: str, field, tip: str) -> QLabel:
    lbl = QLabel(label_text)
    lbl.setToolTip(tip)
    if isinstance(field, QWidget):
        field.setToolTip(tip)
    form.addRow(lbl, field)
    return lbl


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
    lay.setContentsMargins(14, 9, 14, 9)
    lay.setSpacing(6)
    lbl = QLabel(title)
    lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #0F172A;")
    lay.addWidget(lbl)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setStyleSheet("font-size: 11.5px; color: #64748B;")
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
        self.resize(980, 800)
        self.setMinimumSize(820, 620)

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
        set_paired_tooltip(
            format_tooltip(
                "Output Profile Selector",
                "Switch between built-in factory presets and your saved custom profiles to load all 5 tabs of settings at once.",
                note="Open the dropdown and hover over any profile to inspect its exact settings.",
            ),
            lbl_p,
            self.cmb_profile,
        )
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_combo_changed)
        p_top.addWidget(self.cmb_profile, 1)

        self.btn_save_profile = QPushButton("Save")
        self.btn_save_profile.setObjectName("SecondaryButton")
        self.btn_save_profile.setToolTip(
            format_tooltip(
                "Save Changes to Selected Custom Profile",
                "Overwrites the currently selected custom user profile with your latest changes across all 5 tabs.",
                note="Disabled for read-only built-in profiles—use 'Save As...' to create a custom copy.",
            )
        )
        self.btn_save_profile.clicked.connect(self._save_current_custom_profile)
        p_top.addWidget(self.btn_save_profile)

        self.btn_save_as = QPushButton("Save As...")
        self.btn_save_as.setObjectName("SecondaryButton")
        self.btn_save_as.setToolTip(
            format_tooltip(
                "Save Current Settings as New Custom Profile",
                "Creates a new named reusable profile containing every option currently configured across all 5 tabs.",
                note="Saved profiles appear in both the main window's Profile selector and the queue right-click menu.",
            )
        )
        self.btn_save_as.clicked.connect(self._save_as_new_profile)
        p_top.addWidget(self.btn_save_as)

        self.btn_rename_profile = QPushButton("Rename")
        self.btn_rename_profile.setObjectName("SecondaryButton")
        self.btn_rename_profile.setToolTip(
            format_tooltip(
                "Rename Selected Custom Profile",
                "Changes the display name of the currently selected custom profile.",
                note="Available only for user-created custom profiles (built-in profiles cannot be renamed).",
            )
        )
        self.btn_rename_profile.clicked.connect(self._rename_custom_profile)
        p_top.addWidget(self.btn_rename_profile)

        self.btn_delete_profile = QPushButton("Delete")
        self.btn_delete_profile.setObjectName("SecondaryButton")
        self.btn_delete_profile.setToolTip(
            format_tooltip(
                "Delete Selected Custom Profile",
                "Permanently deletes the currently selected custom user profile after confirmation and switches back to the Default profile.",
                note="Built-in profiles (including Default) cannot be deleted.",
            )
        )
        self.btn_delete_profile.clicked.connect(self._delete_custom_profile)
        p_top.addWidget(self.btn_delete_profile)

        self.btn_restore_default = QPushButton("Restore Default")
        self.btn_restore_default.setObjectName("SecondaryButton")
        self.btn_restore_default.setToolTip(
            format_tooltip(
                "Restore Built-in Default Profile",
                "Resets every control across all 5 tabs back to the standard factory Default profile settings.",
                note="Does not modify or delete any of your saved custom profiles.",
            )
        )
        self.btn_restore_default.clicked.connect(self._restore_default_profile)
        p_top.addWidget(self.btn_restore_default)

        p_lay.addLayout(p_top)

        p_sub = QHBoxLayout()
        p_sub.setSpacing(8)
        self.lbl_profile_desc = QLabel("")
        self.lbl_profile_desc.setObjectName("SubtleText")
        self.lbl_profile_desc.setWordWrap(True)
        self.lbl_profile_desc.setToolTip(
            format_tooltip(
                "Profile Description & Modified Status",
                "Describes the currently selected profile and highlights in amber when you have unsaved edits compared to the stored profile.",
            )
        )
        p_sub.addWidget(self.lbl_profile_desc, 1)

        btn_import = QPushButton("Import...")
        btn_import.setObjectName("IconNavButton")
        btn_import.setToolTip(
            format_tooltip(
                "Import Custom Profiles from JSON",
                "Loads one or more exported custom output profiles from a .json file into your profile library.",
                note="Imported profiles with names matching built-in presets are automatically suffixed with '(Imported)'.",
            )
        )
        btn_import.clicked.connect(self._import_profiles)
        p_sub.addWidget(btn_import)

        btn_export = QPushButton("Export...")
        btn_export.setObjectName("IconNavButton")
        btn_export.setToolTip(
            format_tooltip(
                "Export Profiles to JSON",
                "Saves your custom profiles (or all profiles including built-ins) to a portable .json file for backup or sharing across machines.",
            )
        )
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
        tab_tips = [
            format_tooltip(
                "Color & Scan Cleanup",
                "Configure color space conversion (Auto, RGB, Grayscale, 1-bit B&W), binarization algorithms, DjVu MRC layer handling, paper whitening, contrast/gamma, despeckle, and color inversion.",
            ),
            format_tooltip(
                "Compression & Codecs",
                "Tune Quality Preset, maximum PDF size ceiling, Target DPI / Scale %, layer DPI caps, JPEG/JPEG 2000/Lossless encoders, CCITT G4 vs. JBIG2, and optional jbig2enc binary path.",
            ),
            format_tooltip(
                "Page Layout & Split",
                "Normalize paper sizes (Letter, A4, Legal, 6×9, Custom mm), uniform margins, landscape auto-rotation, scanner border cropping, whitespace trimming, auto-deskew, spread splitting, page ranges, and multi-file PDF splitting.",
            ),
            format_tooltip(
                "PDF Standards, Metadata & Security",
                "Choose PDF 1.5+, Legacy PDF 1.4, or archival PDF/A-2b, Fast Web View linearization, viewer initial layout/panel, Roman front-matter page labels, bookmark/OCR toggles, document metadata, and AES-256 encryption.",
            ),
            format_tooltip(
                "Output Format & Naming",
                "Switch between PDF, Multi-Page TIFF, CBZ image archive, or Extracted Plain Text, configure TIFF/CBZ compression, dynamic filename templates, and recursive subfolder mirroring.",
            ),
        ]
        for ti, tt in enumerate(tab_tips):
            self.tabs.setTabToolTip(ti, tt)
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
        self.lbl_active_summary.setToolTip(
            format_tooltip(
                "Live Active Customizations Summary",
                "Lists all non-default options currently selected across the 5 tabs before you apply them.",
            )
        )
        footer.addWidget(self.lbl_active_summary, 1)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.setObjectName("SecondaryButton")
        btn_cancel.setToolTip(
            format_tooltip(
                "Cancel Changes",
                "Closes this dialog without applying unsaved edits to your active conversion settings.",
                note="Any custom profiles explicitly saved, renamed, deleted, or imported remain persisted.",
            )
        )
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)

        apply_lbl = "Apply to File" if self._per_file_name else "Apply Settings"
        self.btn_apply = QPushButton(apply_lbl)
        self.btn_apply.setObjectName("PrimaryButton")
        self.btn_apply.setMinimumWidth(124)
        self.btn_apply.setToolTip(
            format_tooltip(
                f"Apply Settings to {self._per_file_name}" if self._per_file_name else "Apply Global Conversion Settings",
                f"Saves all changes across the 5 tabs as a per-file override for {self._per_file_name} and refreshes live size estimates and Output Preview."
                if self._per_file_name
                else "Applies all changes across the 5 tabs to your active global profile and refreshes queue estimates and Output Preview.",
            )
        )
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        footer.addWidget(self.btn_apply)

        root.addLayout(footer)

    # --- Tab 1: Color & Scan Cleanup ---
    def _build_tab_color(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(9)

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
        set_combo_item_tooltips(self.cmb_color_mode, COLOR_MODE_TOOLTIPS)
        self.cmb_color_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form1,
            "Color Mode:",
            self.cmb_color_mode,
            format_tooltip(
                "Output Color Mode",
                "Controls whether converted pages retain their native DjVu color space or are converted to 24-bit Color, 8-bit Grayscale, or 1-bit Black & White.",
                note="Open the dropdown and hover over each mode to see its file-size and visual trade-offs.",
            ),
        )

        self.cmb_binarize = QComboBox()
        for bm in BinarizeMethod:
            self.cmb_binarize.addItem(bm.label, bm.value)
        set_combo_item_tooltips(self.cmb_binarize, BINARIZE_METHOD_TOOLTIPS)
        self.cmb_binarize.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form1,
            "B&W Binarization:",
            self.cmb_binarize,
            format_tooltip(
                "Black & White Binarization Algorithm",
                "Selects how grayscale or color pages are converted into pure 1-bit black-and-white pixels.",
                note="Active only when Color Mode is set to 'Force Black & White (1-bit)'. Hover each dropdown option for details.",
            ),
        )

        # Fixed threshold slider
        thr_row = QHBoxLayout()
        self.sld_bw_thresh = QSlider(Qt.Orientation.Horizontal)
        self.sld_bw_thresh.setRange(30, 235)
        self.sld_bw_thresh.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_bw_thresh = QLabel("165")
        self.lbl_bw_thresh.setFixedWidth(42)
        thr_row.addWidget(self.sld_bw_thresh, 1)
        thr_row.addWidget(self.lbl_bw_thresh)
        tip_fixed_thr = format_tooltip(
            "Fixed B&W Cutoff Threshold (30–235)",
            "Pixels darker than this luminance value become solid black; brighter pixels become pure white.",
            details=[
                "Lower (30–130): Cleaner white paper, thinner text; drops faint bleed-through and background smudges.",
                "Default (165): Balanced everyday cutoff for standard book scans.",
                "Higher (180–235): Darker, heavier strokes; rescues very faded ink or pencil notes.",
            ],
            note="Active only when Color Mode is 1-bit B&W and Binarization is 'Fixed Manual Threshold'.",
        )
        lbl_thr_row = _add_tip_row(form1, "Fixed Threshold:", thr_row, tip_fixed_thr)
        set_paired_tooltip(tip_fixed_thr, lbl_thr_row, self.sld_bw_thresh, self.lbl_bw_thresh)

        # Adaptive offset slider
        ad_row = QHBoxLayout()
        self.sld_bw_adaptive = QSlider(Qt.Orientation.Horizontal)
        self.sld_bw_adaptive.setRange(4, 36)
        self.sld_bw_adaptive.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_bw_adaptive = QLabel("14")
        self.lbl_bw_adaptive.setFixedWidth(42)
        ad_row.addWidget(self.sld_bw_adaptive, 1)
        ad_row.addWidget(self.lbl_bw_adaptive)
        tip_ad_sens = format_tooltip(
            "Adaptive Local Sensitivity Offset (4–36)",
            "Controls how much darker than the surrounding local paper neighborhood a pixel must be to become black ink.",
            details=[
                "Lower values (4–12): Picks up very faint ink and thin serifs, but may keep minor paper speckles.",
                "Default (14): Clean balance for aged or unevenly lit book pages.",
                "Higher values (18–36): Suppresses heavy yellowing, stains, and show-through from the reverse page.",
            ],
            note="Active when Color Mode is 1-bit B&W with 'Adaptive Local' or 'Smart Hybrid' binarization.",
        )
        lbl_ad_row = _add_tip_row(form1, "Adaptive Sensitivity:", ad_row, tip_ad_sens)
        set_paired_tooltip(tip_ad_sens, lbl_ad_row, self.sld_bw_adaptive, self.lbl_bw_adaptive)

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
        set_combo_item_tooltips(self.cmb_mrc_mode, MRC_MODE_TOOLTIPS)
        self.cmb_mrc_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form2,
            "MRC Layer Mode:",
            self.cmb_mrc_mode,
            format_tooltip(
                "Mixed Raster Content (MRC) Layer Strategy",
                "Determines how compound DjVu pages containing a high-DPI 1-bit JB2 foreground mask plus a color/gray background layer are encoded in PDF.",
                note="Open the dropdown and hover each option to compare 3-Layer MRC, Mask Only, and Flattened output.",
            ),
        )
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
        set_combo_item_tooltips(self.cmb_whitening, PAPER_WHITENING_TOOLTIPS)
        self.cmb_whitening.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form3,
            "Paper Whitening:",
            self.cmb_whitening,
            format_tooltip(
                "Paper Background Whitening",
                "Brightens dull gray, cream, or yellowed scan backgrounds toward clean white to improve readability and reduce JPEG/JP2 file sizes.",
                note="Open the dropdown to inspect Auto, Off, Subtle, and Strong levels.",
            ),
        )

        cg_row = QHBoxLayout()
        cg_row.setSpacing(14)
        self.spn_contrast = QDoubleSpinBox()
        self.spn_contrast.setRange(0.4, 2.2)
        self.spn_contrast.setSingleStep(0.1)
        self.spn_contrast.setDecimals(2)
        self.spn_contrast.valueChanged.connect(self._on_any_widget_changed)
        lbl_contrast = QLabel("Contrast:")
        set_paired_tooltip(
            format_tooltip(
                "Ink & Tone Contrast (0.40 – 2.20)",
                "Adjusts tonal separation between dark ink and light paper before encoding or binarization.",
                details=[
                    "1.00 (Default): Original untouched contrast.",
                    "> 1.00 (e.g. 1.20–1.50): Makes faded text darker and paper crisper.",
                    "< 1.00 (e.g. 0.70–0.90): Softens overly harsh high-contrast scans.",
                ],
            ),
            lbl_contrast,
            self.spn_contrast,
        )
        cg_row.addWidget(lbl_contrast)
        cg_row.addWidget(self.spn_contrast)

        self.spn_gamma = QDoubleSpinBox()
        self.spn_gamma.setRange(0.4, 2.2)
        self.spn_gamma.setSingleStep(0.1)
        self.spn_gamma.setDecimals(2)
        self.spn_gamma.valueChanged.connect(self._on_any_widget_changed)
        lbl_gamma = QLabel("Gamma:")
        set_paired_tooltip(
            format_tooltip(
                "Midtone Gamma Correction (0.40 – 2.20)",
                "Adjusts midtone brightness curve without clipping pure black or pure white.",
                details=[
                    "1.00 (Default): Linear / unchanged midtones.",
                    "< 1.00 (e.g. 0.70–0.85): Darkens midtones to thicken washed-out text and fine pencil lines.",
                    "> 1.00 (e.g. 1.15–1.50): Brightens midtones to lighten dark shaded backgrounds or dense photos.",
                ],
            ),
            lbl_gamma,
            self.spn_gamma,
        )
        cg_row.addWidget(lbl_gamma)
        cg_row.addWidget(self.spn_gamma)
        cg_row.addStretch(1)
        _add_tip_row(
            form3,
            "Tone Curve:",
            cg_row,
            format_tooltip(
                "Tone Curve Adjustments (Contrast & Gamma)",
                "Fine-tune page contrast and midtone gamma before compression or 1-bit binarization. Set both to 1.00 for untouched tones.",
            ),
        )
        c3_lay.addLayout(form3)

        self.chk_despeckle = QCheckBox("Despeckle 1-bit pages (remove isolated scanner dust dots; improves G4/JBIG2 ratio)")
        self.chk_despeckle.setToolTip(
            format_tooltip(
                "Despeckle 1-Bit Pages",
                "Removes stray isolated 1–2 pixel black scanner dust specks from bitonal pages and 1-bit MRC text masks.",
                details=[
                    "Visual cleanup: Eliminates 'salt-and-pepper' noise on aged microfiche and photocopied scans.",
                    "Compression gain: Typically trims 10–15% off CCITT Group 4 and JBIG2 stream sizes.",
                ],
                note="Safe for standard text; preview mathematical pages with tiny dots/periods in Output Preview if unsure.",
            )
        )
        self.chk_despeckle.toggled.connect(self._on_any_widget_changed)
        c3_lay.addWidget(self.chk_despeckle)

        self.chk_invert = QCheckBox("Invert colors (Dark Mode output: white text on black background)")
        self.chk_invert.setToolTip(
            format_tooltip(
                "Invert Output Colors (Dark Mode)",
                "Inverts luminance and RGB channels across every page, turning black-on-white documents into light text on a dark background.",
                details=[
                    "Best for: Nighttime reading on OLED tablets or viewers without built-in dark mode.",
                    "Note: Reverses photographs as well; also useful for fixing negative-polarity microfiche scans.",
                ],
            )
        )
        self.chk_invert.toggled.connect(self._on_any_widget_changed)
        c3_lay.addWidget(self.chk_invert)

        lay.addWidget(c3)
        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 2: Compression & Codecs ---
    def _build_tab_compression(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(9)

        c1, c1_lay = _make_section_card(
            "Base Quality, Output Resolution & Size Target",
            "Choose a base quality preset, set Target DPI or Scale %, cap layer DPIs, or set an automatic PDF size ceiling.",
        )
        form1 = QFormLayout()
        form1.setSpacing(7)

        q_cap_row = QHBoxLayout()
        q_cap_row.setSpacing(14)
        self.cmb_quality = QComboBox()
        for q in QualityPreset:
            self.cmb_quality.addItem(q.label, q.value)
        set_combo_item_tooltips(self.cmb_quality, QUALITY_PRESET_TOOLTIPS)
        self.cmb_quality.currentIndexChanged.connect(self._on_any_widget_changed)
        tip_qual = format_tooltip(
            "Base Quality Preset",
            "Sets default DPI caps, MRC background scaling, JPEG/JP2 compression ratios, and paper whitening unless overridden individually below.",
            note="Open the dropdown and hover over any preset for full technical details.",
        )
        self.cmb_quality.setToolTip(tip_qual)
        q_cap_row.addWidget(self.cmb_quality, 1)

        lbl_target_mb = QLabel("Target Max Size per PDF:")
        self.spn_target_mb = QDoubleSpinBox()
        self.spn_target_mb.setRange(0.0, 2000.0)
        self.spn_target_mb.setDecimals(1)
        self.spn_target_mb.setSingleStep(5.0)
        self.spn_target_mb.setSpecialValueText("Disabled (No Cap)")
        self.spn_target_mb.setSuffix(" MB")
        self.spn_target_mb.setMinimumWidth(165)
        set_paired_tooltip(
            format_tooltip(
                "Target Maximum File Size per PDF (MB)",
                "Automatically enforces a megabyte size ceiling on each generated PDF (e.g. 25 MB for email or portal uploads).",
                details=[
                    "How it works: If the first pass exceeds your cap, the engine automatically steps down background DPI and continuous-tone quality to fit under the ceiling.",
                    "0.0 (Disabled): No automatic size cap applied.",
                ],
                note="If you prefer keeping full quality and splitting across multiple smaller files instead, see 'Split by Max File Size' in Page Layout & Split.",
            ),
            lbl_target_mb,
            self.spn_target_mb,
        )
        self.spn_target_mb.valueChanged.connect(self._on_any_widget_changed)
        q_cap_row.addWidget(lbl_target_mb)
        q_cap_row.addWidget(self.spn_target_mb)
        _add_tip_row(form1, "Quality Preset:", q_cap_row, tip_qual)

        res_row = QHBoxLayout()
        res_row.setSpacing(10)
        self.cmb_res_mode = QComboBox()
        self.cmb_res_mode.setMinimumWidth(215)
        for rm in ResolutionMode:
            self.cmb_res_mode.addItem(rm.label, rm.value)
        set_combo_item_tooltips(self.cmb_res_mode, RESOLUTION_MODE_TOOLTIPS)
        tip_res_mode = format_tooltip(
            "Output Resolution Strategy",
            "Choose whether output pixel resolution is determined automatically by the Quality Preset & layer caps, forced to an exact Target DPI, or scaled by a percentage of source resolution.",
            note="Setting Target DPI or Scale % overrides the separate Text Mask and Background Max DPI caps below.",
        )
        self.cmb_res_mode.setToolTip(tip_res_mode)
        self.cmb_res_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        res_row.addWidget(self.cmb_res_mode)

        self.spn_target_dpi = QSpinBox()
        self.spn_target_dpi.setRange(36, 1200)
        self.spn_target_dpi.setSingleStep(25)
        self.spn_target_dpi.setValue(300)
        self.spn_target_dpi.setSuffix(" DPI")
        self.spn_target_dpi.setFixedWidth(110)
        self.spn_target_dpi.setToolTip(
            format_tooltip(
                "Exact Target Output DPI (36–1200)",
                "Renders every page to this exact dots-per-inch resolution while preserving physical book dimensions.",
                details=[
                    "150–200 DPI: Lightweight screen reading.",
                    "300 DPI: Crisp general reading and laser printing.",
                    "400–600 DPI: Fine technical schematics, dense footnotes, and high-DPI archives.",
                ],
            )
        )
        self.spn_target_dpi.valueChanged.connect(self._on_any_widget_changed)
        res_row.addWidget(self.spn_target_dpi)

        self.spn_res_scale = QSpinBox()
        self.spn_res_scale.setRange(10, 400)
        self.spn_res_scale.setSingleStep(10)
        self.spn_res_scale.setValue(100)
        self.spn_res_scale.setSuffix("%")
        self.spn_res_scale.setFixedWidth(100)
        self.spn_res_scale.setToolTip(
            format_tooltip(
                "Source Resolution Scale Factor (10%–400%)",
                "Scales each page's native pixel dimensions proportionally relative to its source DjVu DPI.",
                details=[
                    "50%: Halves pixel width and height (1/4 pixel area), dramatically shrinking file size.",
                    "100%: Native source pixel resolution.",
                    "> 100%: Upscales pixels (rarely needed except for specific downstream raster workflows).",
                ],
            )
        )
        self.spn_res_scale.valueChanged.connect(self._on_any_widget_changed)
        res_row.addWidget(self.spn_res_scale)

        self.lbl_res_hint = QLabel("")
        self.lbl_res_hint.setObjectName("SubtleText")
        res_row.addWidget(self.lbl_res_hint)
        res_row.addStretch(1)
        _add_tip_row(form1, "Output Resolution:", res_row, tip_res_mode)

        dpi_row = QHBoxLayout()
        dpi_row.setSpacing(12)
        self.spn_mask_dpi = QSpinBox()
        self.spn_mask_dpi.setRange(0, 600)
        self.spn_mask_dpi.setSingleStep(20)
        self.spn_mask_dpi.setSpecialValueText("Preset / Native")
        self.spn_mask_dpi.setSuffix(" DPI")
        self.spn_mask_dpi.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_mask_dpi_cap = QLabel("Text / 1-bit Mask Max:")
        set_paired_tooltip(
            format_tooltip(
                "Maximum 1-Bit Text Mask DPI Cap (0–600)",
                "Caps the upper resolution of pure 1-bit bitonal pages and 1-bit MRC text masks without upscaling lower-DPI sources.",
                details=[
                    "Preset / Native (0): Uses the active Quality Preset's built-in cap.",
                    "Recommended range: 240–300 DPI keeps text razor sharp while capping huge 600 DPI scans.",
                ],
                note="Disabled when Output Resolution is set to manual Target DPI or Scale %.",
            ),
            self.lbl_mask_dpi_cap,
            self.spn_mask_dpi,
        )
        dpi_row.addWidget(self.lbl_mask_dpi_cap)
        dpi_row.addWidget(self.spn_mask_dpi)

        self.spn_bg_dpi = QSpinBox()
        self.spn_bg_dpi.setRange(0, 600)
        self.spn_bg_dpi.setSingleStep(20)
        self.spn_bg_dpi.setSpecialValueText("Preset / Native")
        self.spn_bg_dpi.setSuffix(" DPI")
        self.spn_bg_dpi.valueChanged.connect(self._on_any_widget_changed)
        self.lbl_bg_dpi_cap = QLabel("Photo / Background Max:")
        set_paired_tooltip(
            format_tooltip(
                "Maximum Photo & MRC Background DPI Cap (0–600)",
                "Caps the resolution of continuous-tone color/grayscale pages and MRC background layers.",
                details=[
                    "Preset / Native (0): Follows the active Quality Preset's cap.",
                    "Sizing impact: Background DPI has the single biggest impact on continuous-tone PDF size (halving DPI cuts area by 4×).",
                ],
                note="Disabled when Output Resolution is set to manual Target DPI or Scale %.",
            ),
            self.lbl_bg_dpi_cap,
            self.spn_bg_dpi,
        )
        dpi_row.addWidget(self.lbl_bg_dpi_cap)
        dpi_row.addWidget(self.spn_bg_dpi)
        dpi_row.addStretch(1)
        _add_tip_row(
            form1,
            "Resolution Caps:",
            dpi_row,
            format_tooltip(
                "Independent Layer Resolution Caps",
                "Optionally cap 1-bit text masks and continuous-tone photo/background layers independently when Output Resolution is set to Auto.",
            ),
        )

        c1_lay.addLayout(form1)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Continuous-Tone & Bitonal Codecs",
            "Select PDF image compression filters or keep Auto to pick the smallest stream per page.",
        )
        form2 = QFormLayout()
        form2.setSpacing(7)

        self.cmb_cont_codec = QComboBox()
        for cc in ContinuousCodec:
            self.cmb_cont_codec.addItem(cc.label, cc.value)
        set_combo_item_tooltips(self.cmb_cont_codec, CONTINUOUS_CODEC_TOOLTIPS)
        self.cmb_cont_codec.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form2,
            "Continuous-Tone Codec:",
            self.cmb_cont_codec,
            format_tooltip(
                "Continuous-Tone Image Codec",
                "Selects the PDF compression filter used for grayscale/color pages and MRC backgrounds (Auto, JPEG, JPEG 2000, or Lossless Flate).",
                note="Open the dropdown and hover over each codec to inspect size, visual quality, and compatibility.",
            ),
        )

        jq_row = QHBoxLayout()
        jq_row.setSpacing(12)
        self.spn_jpeg_q = QSpinBox()
        self.spn_jpeg_q.setRange(0, 96)
        self.spn_jpeg_q.setSpecialValueText("Preset Default")
        self.spn_jpeg_q.valueChanged.connect(self._on_any_widget_changed)
        lbl_jq = QLabel("JPEG Quality (30–96):")
        set_paired_tooltip(
            format_tooltip(
                "JPEG Compression Quality (30–96)",
                "Controls visual fidelity vs. file size for JPEG (DCTDecode) continuous-tone streams.",
                details=[
                    "Preset Default (0): Follows the active Quality Preset (e.g. 90 for High, 74 for Standard).",
                    "60–75: Compact everyday quality with small files.",
                    "85–95: High archival fidelity with minimal ringing around sharp text/lines.",
                ],
            ),
            lbl_jq,
            self.spn_jpeg_q,
        )
        jq_row.addWidget(lbl_jq)
        jq_row.addWidget(self.spn_jpeg_q)

        self.cmb_subsample = QComboBox()
        self.cmb_subsample.addItem("Auto (4:4:4 at Q≥90)", "auto")
        self.cmb_subsample.addItem("4:2:0 (Smaller)", "4:2:0")
        self.cmb_subsample.addItem("4:4:4 (Sharpest Color)", "4:4:4")
        set_combo_item_tooltips(self.cmb_subsample, JPEG_SUBSAMPLING_TOOLTIPS)
        self.cmb_subsample.currentIndexChanged.connect(self._on_any_widget_changed)
        lbl_chroma = QLabel("Chroma:")
        set_paired_tooltip(
            format_tooltip(
                "JPEG Chroma Subsampling",
                "Controls whether color channels are subsampled (4:2:0 for smaller size) or kept at full resolution (4:4:4 for sharpest colored text and charts).",
            ),
            lbl_chroma,
            self.cmb_subsample,
        )
        jq_row.addWidget(lbl_chroma)
        jq_row.addWidget(self.cmb_subsample)

        self.spn_jpx_rate = QDoubleSpinBox()
        self.spn_jpx_rate.setRange(0.0, 200.0)
        self.spn_jpx_rate.setDecimals(1)
        self.spn_jpx_rate.setSingleStep(5.0)
        self.spn_jpx_rate.setSpecialValueText("Preset")
        self.spn_jpx_rate.valueChanged.connect(self._on_any_widget_changed)
        lbl_jp2 = QLabel("JP2 Ratio:")
        set_paired_tooltip(
            format_tooltip(
                "JPEG 2000 Target Compression Ratio (10–200)",
                "Sets the target compression ratio (uncompressed ÷ compressed) for JPEG 2000 (JPXDecode) wavelet streams.",
                details=[
                    "Preset (0.0): Uses the active Quality Preset's tuned wavelet ratio.",
                    "Lower values (15–40): Higher visual fidelity and larger files.",
                    "Higher values (50–120): Smaller files with stronger wavelet smoothing.",
                ],
            ),
            lbl_jp2,
            self.spn_jpx_rate,
        )
        jq_row.addWidget(lbl_jp2)
        jq_row.addWidget(self.spn_jpx_rate)
        jq_row.addStretch(1)
        _add_tip_row(
            form2,
            "JPEG / JP2 Tuning:",
            jq_row,
            format_tooltip(
                "Fine-Grained JPEG & JPEG 2000 Parameters",
                "Override the active Quality Preset's default JPEG quality, chroma subsampling, and JPEG 2000 compression ratio.",
            ),
        )

        self.cmb_bitonal_codec = QComboBox()
        for bc in BitonalCodec:
            self.cmb_bitonal_codec.addItem(bc.label, bc.value)
        set_combo_item_tooltips(self.cmb_bitonal_codec, BITONAL_CODEC_TOOLTIPS)
        self.cmb_bitonal_codec.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form2,
            "Bitonal (1-bit) Codec:",
            self.cmb_bitonal_codec,
            format_tooltip(
                "Bitonal (1-Bit) Image Codec",
                "Controls how pure 1-bit black-and-white pages and 1-bit MRC text masks are compressed inside PDF.",
                note="Open the dropdown to compare Auto, universal lossless CCITT Group 4, JBIG2 Lossless, and JBIG2 Symbol Dictionary.",
            ),
        )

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
        tip_jb_thr = format_tooltip(
            "JBIG2 Symbol Similarity Threshold (0.70 – 0.98)",
            "Controls how closely two 1-bit glyphs must match before jbig2enc reuses a shared symbol dictionary bitmap.",
            details=[
                "0.90–0.96 (Recommended): High accuracy; avoids substituting similar digits or math symbols.",
                "0.75–0.88: Maximum compression, but slightly higher risk of visual glyph substitution on noisy scans.",
            ],
            note="Active only for PDF 1.5+/PDF/A-2b when JBIG2 symbol-dictionary compression is enabled and jbig2enc is available.",
        )
        lbl_jb_row = _add_tip_row(form2, "JBIG2 Similarity:", jb_row, tip_jb_thr)
        set_paired_tooltip(tip_jb_thr, lbl_jb_row, self.spn_jbig2_thr, self.lbl_jb_hint)

        c2_lay.addLayout(form2)
        lay.addWidget(c2)

        c_adv, c_adv_lay = _make_section_card(
            "MRC Reconstruction & Optional JBIG2 Encoder",
            "Preserve 3-layer MRC sharp masks, JPEG 2000 wavelets, and optional jbig2enc multi-page symbol dictionaries.",
        )

        self.chk_preserve_mrc = QCheckBox(
            "Reconstruct 3-layer MRC pages in PDF (sharp 1-bit text mask + downsampled background)"
        )
        self.chk_preserve_mrc.setToolTip(
            format_tooltip(
                "Reconstruct 3-Layer MRC Pages in PDF",
                "Keeps DjVu's compound layer separation inside PDF: a high-DPI 1-bit stencil text mask layered over a compactly compressed background image.",
                details=[
                    "Checked: Sets MRC Layer Mode to 'Reconstruct 3-Layer MRC'.",
                    "Unchecked: Switches MRC Layer Mode to 'Flatten to Single Image Layer'.",
                ],
                note="Applies to PDF output; synchronized directly with 'MRC Layer Mode' on the Color & Cleanup tab.",
            )
        )
        self.chk_preserve_mrc.toggled.connect(self._on_preserve_mrc_toggled)
        c_adv_lay.addWidget(self.chk_preserve_mrc)

        self.chk_use_jpx = QCheckBox(
            "Allow JPEG 2000 (JPXDecode) for wavelet/continuous-tone layers when smaller than JPEG"
        )
        self.chk_use_jpx.setToolTip(
            format_tooltip(
                "Allow JPEG 2000 (JPXDecode) Streams",
                "Permits the Auto continuous-tone encoder to choose JPEG 2000 wavelets whenever they compress smaller than equivalent-quality JPEG.",
                details=[
                    "Advantage: Often 20–40% smaller on scanned backgrounds and smooth color pages.",
                    "Uncheck if: Targeting older viewers or pipelines that only support standard DCTDecode JPEG.",
                ],
                note="Automatically disabled when Legacy PDF 1.4 or non-JPX continuous codecs are chosen.",
            )
        )
        self.chk_use_jpx.toggled.connect(self._on_any_widget_changed)
        c_adv_lay.addWidget(self.chk_use_jpx)

        self.chk_jbig2_symbols = QCheckBox(
            "Use multi-page JBIG2 shared symbol dictionaries when jbig2enc is available (Match source stays lossless)"
        )
        self.chk_jbig2_symbols.setToolTip(
            format_tooltip(
                "Multi-Page JBIG2 Shared Symbol Dictionaries",
                "When the optional jbig2enc binary is installed and Bitonal Codec is Auto, shares repeating character shapes across batches of pages for DjVu-like file sizes.",
                details=[
                    "Safety rule: 'Match source' quality always remains strictly lossless JBIG2 even when this box is checked.",
                    "When unchecked: Uses lossless single-page JBIG2 (or CCITT G4) with zero symbol substitution.",
                ],
            )
        )
        self.chk_jbig2_symbols.toggled.connect(self._on_any_widget_changed)
        c_adv_lay.addWidget(self.chk_jbig2_symbols)

        jb2_row = QHBoxLayout()
        jb2_row.setSpacing(8)
        lbl_jb2 = QLabel("jbig2enc Binary:")
        jb2_row.addWidget(lbl_jb2)

        self.txt_jbig2_path = QLineEdit()
        self.txt_jbig2_path.setPlaceholderText("Optional — auto-detect jbig2.exe from PATH or tools/ folder...")
        set_paired_tooltip(
            format_tooltip(
                "Optional jbig2enc Executable Path",
                "Path to an optional external 'jbig2.exe' (jbig2enc) encoder binary for JBIG2 PDF bitonal compression.",
                details=[
                    "Leave blank: Automatically searches tools/, DjVuLibre folder, system PATH, Scoop, Chocolatey, and Program Files.",
                    "If not installed: The converter seamlessly uses built-in lossless CCITT Group 4 with zero errors.",
                ],
            ),
            lbl_jb2,
            self.txt_jbig2_path,
        )
        self.txt_jbig2_path.textChanged.connect(self._on_jbig2_path_changed)
        jb2_row.addWidget(self.txt_jbig2_path, 1)

        btn_browse_jb2 = QPushButton("Browse...")
        btn_browse_jb2.setObjectName("SecondaryButton")
        btn_browse_jb2.setToolTip(
            format_tooltip(
                "Browse for jbig2.exe",
                "Select the jbig2enc executable file (jbig2.exe) manually on your computer.",
            )
        )
        btn_browse_jb2.clicked.connect(self._browse_jbig2_exe)
        jb2_row.addWidget(btn_browse_jb2)

        btn_detect_jb2 = QPushButton("Auto-Detect")
        btn_detect_jb2.setObjectName("SecondaryButton")
        btn_detect_jb2.setToolTip(
            format_tooltip(
                "Auto-Detect jbig2enc",
                "Scans the local tools/ directory, DjVuLibre directory, system PATH, and standard Windows install locations for jbig2.exe.",
            )
        )
        btn_detect_jb2.clicked.connect(self._autodetect_jbig2)
        jb2_row.addWidget(btn_detect_jb2)

        self.lbl_jbig2_badge = QLabel("Checking...")
        self.lbl_jbig2_badge.setToolTip(
            format_tooltip(
                "jbig2enc Detection Status",
                "Shows whether an external jbig2enc binary was found and verified, or whether built-in lossless CCITT Group 4 will be used.",
            )
        )
        jb2_row.addWidget(self.lbl_jbig2_badge)
        c_adv_lay.addLayout(jb2_row)

        lay.addWidget(c_adv)
        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 3: Page Layout & Split ---
    def _build_tab_layout(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(9)

        c1, c1_lay = _make_section_card(
            "Page Size Normalization & Margins",
            "Keep native physical book dimensions or fit/center every page onto a standard paper size (searchable text coordinates stay aligned).",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_page_size = QComboBox()
        for ps in PageSizeMode:
            self.cmb_page_size.addItem(ps.label, ps.value)
        set_combo_item_tooltips(self.cmb_page_size, PAGE_SIZE_TOOLTIPS)
        self.cmb_page_size.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form1,
            "Page Size:",
            self.cmb_page_size,
            format_tooltip(
                "Target Page Size Normalization",
                "Keep each DjVu page's true physical dimensions or fit and center every page onto a standard or custom sheet size.",
                note="Open the dropdown to inspect each size. Hidden OCR text coordinates stay aligned automatically.",
            ),
        )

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
        lbl_cw = QLabel("Custom W:")
        lbl_ch = QLabel("H:")
        lbl_mg = QLabel("Uniform Margin:")
        set_paired_tooltip(
            format_tooltip(
                "Custom Page Width (50–1000 mm)",
                "Target physical page width in millimeters when Page Size is set to 'Custom Size (mm)'.",
                note="Reference: A4 is 210 × 297 mm; US Letter is 215.9 × 279.4 mm.",
            ),
            lbl_cw,
            self.spn_custom_w,
        )
        set_paired_tooltip(
            format_tooltip(
                "Custom Page Height (50–1000 mm)",
                "Target physical page height in millimeters when Page Size is set to 'Custom Size (mm)'.",
                note="Reference: A4 is 210 × 297 mm; US Letter is 215.9 × 279.4 mm.",
            ),
            lbl_ch,
            self.spn_custom_h,
        )
        set_paired_tooltip(
            format_tooltip(
                "Uniform White Margin (0–50 mm)",
                "Adds clean white breathing room around all four edges of every page.",
                details=[
                    "0.0 mm: No extra margin added.",
                    "4–8 mm: Pleasant reading border—especially helpful when combined with 'Trim excessive blank whitespace'.",
                ],
            ),
            lbl_mg,
            self.spn_margin_mm,
        )
        sz_row.addWidget(lbl_cw)
        sz_row.addWidget(self.spn_custom_w)
        sz_row.addWidget(lbl_ch)
        sz_row.addWidget(self.spn_custom_h)
        sz_row.addWidget(lbl_mg)
        sz_row.addWidget(self.spn_margin_mm)
        sz_row.addStretch(1)
        _add_tip_row(
            form1,
            "Dimensions:",
            sz_row,
            format_tooltip(
                "Custom Dimensions & Uniform Margins",
                "Configure custom sheet width/height (when Custom Size is selected) and optional uniform white margin padding in millimeters.",
            ),
        )

        self.chk_auto_rotate = QCheckBox("Auto-rotate target page orientation to match landscape source pages")
        self.chk_auto_rotate.setToolTip(
            format_tooltip(
                "Auto-Rotate Target Sheet for Landscape Pages",
                "When fitting pages onto a fixed sheet size (e.g. Letter or A4), automatically swaps the sheet to landscape orientation whenever a source DjVu page is wider than tall.",
                note="Active when Page Size is set to any fixed/custom sheet rather than Match Source.",
            )
        )
        self.chk_auto_rotate.toggled.connect(self._on_any_widget_changed)
        c1_lay.addLayout(form1)
        c1_lay.addWidget(self.chk_auto_rotate)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Border Repair, Deskew & Double-Page Spreads",
            "Automatically clean scanned edges, straighten crooked pages, or split 2-page book spreads down the gutter.",
        )
        self.chk_auto_crop = QCheckBox("Auto-crop black flatbed/overhead scanner borders")
        self.chk_auto_crop.setToolTip(
            format_tooltip(
                "Auto-Crop Black Scanner Borders",
                "Detects and trims dark outer bands left by flatbed lids, book cradles, or overhead camera scanners around the page perimeter.",
                note="OCR text positions are remapped to stay aligned after cropping.",
            )
        )
        self.chk_auto_crop.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_auto_crop)

        self.chk_trim_ws = QCheckBox("Trim excessive blank whitespace margins around page content")
        self.chk_trim_ws.setToolTip(
            format_tooltip(
                "Trim Excess Blank Margins",
                "Computes the bounding box of ink on each page and crops away oversized blank outer margins so text fills e-reader and tablet screens better.",
                note="Combine with a 4–6 mm Uniform Margin above to keep comfortable breathing room around the cropped text.",
            )
        )
        self.chk_trim_ws.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_trim_ws)

        self.chk_auto_deskew = QCheckBox("Auto-deskew slightly crooked scanned pages (up to ±5°)")
        self.chk_auto_deskew.setToolTip(
            format_tooltip(
                "Auto-Deskew Crooked Scans (±5°)",
                "Estimates text-line skew angle on each scanned page and rotates slightly tilted pages straight so paragraphs sit level.",
                note="Adds a small per-page analysis cost during conversion; ideal for tilted book or magazine scans.",
            )
        )
        self.chk_auto_deskew.toggled.connect(self._on_any_widget_changed)
        c2_lay.addWidget(self.chk_auto_deskew)

        sp_form = QFormLayout()
        self.cmb_spread_split = QComboBox()
        for sm in SpreadSplitMode:
            self.cmb_spread_split.addItem(sm.label, sm.value)
        set_combo_item_tooltips(self.cmb_spread_split, SPREAD_SPLIT_TOOLTIPS)
        self.cmb_spread_split.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            sp_form,
            "Double-Page Spreads:",
            self.cmb_spread_split,
            format_tooltip(
                "Double-Page Spread Splitting",
                "Automatically detects wide 2-page facing book spreads and slices them down the center gutter into individual pages in Left→Right or Right→Left reading order.",
                note="Normal single portrait pages are left untouched.",
            ),
        )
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
        _add_tip_row(
            form3,
            "Page Range:",
            self.txt_page_range,
            format_tooltip(
                "Page Selection Filter",
                "Optional list of 1-based source pages to include in the output. Leave blank to convert every page.",
                details=[
                    "Ranges: '1-20', '30-end', 'start-10'",
                    "Individual pages: '1, 5, 12, 18'",
                    "Keywords: 'odd', 'even', or 'all'",
                    "Bookmarks: Automatically filtered and remapped to the selected page subset.",
                ],
            ),
        )

        self.cmb_split_mode = QComboBox()
        for spm in SplitMode:
            self.cmb_split_mode.addItem(spm.label, spm.value)
        set_combo_item_tooltips(self.cmb_split_mode, SPLIT_MODE_TOOLTIPS)
        self.cmb_split_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form3,
            "Split Output PDF:",
            self.cmb_split_mode,
            format_tooltip(
                "Multi-Volume Output PDF Splitting",
                "Export a single unified PDF (default) or automatically split large books into multiple numbered PDF files by page count, megabyte limit, or top-level chapter bookmarks.",
                note="Open the dropdown to inspect each splitting strategy.",
            ),
        )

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
        lbl_sp_p = QLabel("Pages per File:")
        lbl_sp_mb = QLabel("Max Size per File:")
        set_paired_tooltip(
            format_tooltip(
                "Pages per Split PDF Volume (1–5000)",
                "Maximum number of pages placed into each output PDF part when 'Split Every N Pages' is selected.",
            ),
            lbl_sp_p,
            self.spn_split_pages,
        )
        set_paired_tooltip(
            format_tooltip(
                "Maximum Size per Split PDF Volume (1–2000 MB)",
                "Starts a new numbered PDF part before exceeding this megabyte threshold when 'Split by Max File Size (MB)' is selected.",
            ),
            lbl_sp_mb,
            self.spn_split_mb,
        )
        sp_vals.addWidget(lbl_sp_p)
        sp_vals.addWidget(self.spn_split_pages)
        sp_vals.addWidget(lbl_sp_mb)
        sp_vals.addWidget(self.spn_split_mb)
        sp_vals.addStretch(1)
        _add_tip_row(
            form3,
            "Split Thresholds:",
            sp_vals,
            format_tooltip(
                "Output Splitting Thresholds",
                "Configure the page-count ceiling or megabyte ceiling used when splitting a single DjVu into multiple PDF volumes.",
            ),
        )

        c3_lay.addLayout(form3)
        lay.addWidget(c3)

        lay.addStretch(1)
        return _wrap_scroll(page)

    # --- Tab 4: PDF Standards, Metadata & Security ---
    def _build_tab_pdf_security(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(9)

        c1, c1_lay = _make_section_card(
            "PDF Standard, Compatibility & Viewer Behavior",
            "Choose modern compact PDF 1.5+, universal Legacy PDF 1.4, or archival PDF/A-2b with embedded sRGB OutputIntent.",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_pdf_compat = QComboBox()
        for pc in PdfCompatibility:
            self.cmb_pdf_compat.addItem(pc.label, pc.value)
        set_combo_item_tooltips(self.cmb_pdf_compat, PDF_COMPAT_TOOLTIPS)
        self.cmb_pdf_compat.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form1,
            "PDF Compatibility:",
            self.cmb_pdf_compat,
            format_tooltip(
                "PDF Specification & Archival Standard",
                "Controls PDF version features, stream compression compatibility, and PDF/A-2b archival conformance.",
                note="Open the dropdown and hover over each standard for compatibility and archival details.",
            ),
        )

        fwv_row = QHBoxLayout()
        self.chk_fast_web = QCheckBox("Fast Web View (Linearize via qpdf)")
        self.chk_fast_web.toggled.connect(self._on_any_widget_changed)
        qpdf_ok = find_qpdf_exe() is not None
        lbl_qpdf = QLabel("qpdf detected" if qpdf_ok else "optional: requires qpdf on PATH")
        lbl_qpdf.setObjectName("SubtleText")
        tip_fwv = format_tooltip(
            "Fast Web View (PDF Linearization)",
            "Reorders PDF internal objects via qpdf so web browsers and cloud PDF viewers can display page 1 immediately while streaming the rest of a large book.",
            details=[
                f"Status: {'qpdf executable detected and ready.' if qpdf_ok else 'qpdf was not found on PATH—linearization will be skipped gracefully until qpdf is installed.'}",
            ],
        )
        fwv_row.addWidget(self.chk_fast_web)
        fwv_row.addWidget(lbl_qpdf)
        fwv_row.addStretch(1)
        lbl_fwv_row = _add_tip_row(form1, "Web Optimization:", fwv_row, tip_fwv)
        set_paired_tooltip(tip_fwv, lbl_fwv_row, self.chk_fast_web, lbl_qpdf)

        vw_row = QHBoxLayout()
        vw_row.setSpacing(10)
        self.cmb_init_layout = QComboBox()
        for il in InitialPageLayout:
            self.cmb_init_layout.addItem(il.label, il.value)
        set_combo_item_tooltips(self.cmb_init_layout, INITIAL_LAYOUT_TOOLTIPS)
        self.cmb_init_layout.currentIndexChanged.connect(self._on_any_widget_changed)
        self.cmb_init_mode = QComboBox()
        for im in InitialPageMode:
            self.cmb_init_mode.addItem(im.label, im.value)
        set_combo_item_tooltips(self.cmb_init_mode, INITIAL_MODE_TOOLTIPS)
        self.cmb_init_mode.currentIndexChanged.connect(self._on_any_widget_changed)
        lbl_il = QLabel("Layout:")
        lbl_im = QLabel("Panel:")
        set_paired_tooltip(
            format_tooltip(
                "Initial PDF Page Layout",
                "Sets the PDF catalog /PageLayout hint controlling how readers arrange pages upon opening (Single Page, Continuous Scroll, or Two-Page Book Spread).",
            ),
            lbl_il,
            self.cmb_init_layout,
        )
        set_paired_tooltip(
            format_tooltip(
                "Initial PDF Side Panel Mode",
                "Sets the PDF catalog /PageMode hint controlling whether the Bookmarks panel, Page Thumbnails panel, or Full Screen opens automatically.",
            ),
            lbl_im,
            self.cmb_init_mode,
        )
        vw_row.addWidget(lbl_il)
        vw_row.addWidget(self.cmb_init_layout, 1)
        vw_row.addWidget(lbl_im)
        vw_row.addWidget(self.cmb_init_mode, 1)
        _add_tip_row(
            form1,
            "Initial View:",
            vw_row,
            format_tooltip(
                "PDF Viewer Initial Display Hints",
                "Embeds standard PDF viewer preferences for initial page layout and navigation panel visibility.",
            ),
        )

        pl_row = QHBoxLayout()
        self.spn_roman_pages = QSpinBox()
        self.spn_roman_pages.setRange(0, 500)
        self.spn_roman_pages.setSpecialValueText("Off (Arabic 1, 2, 3...)")
        self.spn_roman_pages.setSuffix(" front pages (i, ii, ...)")
        self.spn_roman_pages.valueChanged.connect(self._on_any_widget_changed)
        pl_row.addWidget(self.spn_roman_pages)
        pl_row.addStretch(1)
        tip_roman = format_tooltip(
            "PDF Logical Page Labels (Roman Front Matter)",
            "Numbers the first N front-matter pages with lowercase Roman numerals (i, ii, iii…) and restarts Arabic numbering at page 1 right after them.",
            details=[
                "Example: Setting 12 labels pages 1–12 as i–xii and physical page 13 as printed page '1' in your PDF reader's page box.",
                "0 (Off): Uses standard Arabic numbering (1, 2, 3…) from the first page.",
            ],
        )
        lbl_pl_row = _add_tip_row(form1, "Page Labels:", pl_row, tip_roman)
        set_paired_tooltip(tip_roman, lbl_pl_row, self.spn_roman_pages)

        c1_lay.addLayout(form1)
        lay.addWidget(c1)

        c2, c2_lay = _make_section_card(
            "Bookmarks, Searchable Text & Document Metadata",
            "Control embedded DjVu navigation/text preservation and PDF document properties.",
        )
        pres_row = QHBoxLayout()
        self.chk_keep_bookmarks = QCheckBox("Preserve bookmarks")
        self.chk_keep_bookmarks.setToolTip(
            format_tooltip(
                "Preserve Embedded Bookmarks",
                "Copies the source DjVu file's hierarchical Table of Contents (NAVM outline) into clickable PDF bookmarks.",
            )
        )
        self.chk_keep_bookmarks.toggled.connect(self._on_any_widget_changed)
        self.chk_keep_text = QCheckBox("Preserve searchable OCR text")
        self.chk_keep_text.setToolTip(
            format_tooltip(
                "Preserve Searchable OCR Text",
                "Embeds the source DjVu hidden text layer (TXTz/TXTa) as invisible searchable/selectable PDF text aligned to each page.",
            )
        )
        self.chk_keep_text.toggled.connect(self._on_any_widget_changed)
        self.chk_strip_meta = QCheckBox("Strip metadata (privacy)")
        self.chk_strip_meta.setToolTip(
            format_tooltip(
                "Strip PDF Document Metadata",
                "Omits Title, Author, Subject, Keywords, Creator, and Producer metadata fields from the output PDF for privacy.",
                note="Disables the custom metadata fields below while checked.",
            )
        )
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
        lbl_mt = QLabel("Title:")
        lbl_ma = QLabel("Author:")
        lbl_ms = QLabel("Subject:")
        lbl_mk = QLabel("Keywords:")
        set_paired_tooltip(
            format_tooltip(
                "PDF Document Title",
                "Sets the Title property shown in PDF reader title bars and File Explorer properties. Leave blank to use each source DjVu filename stem.",
            ),
            lbl_mt,
            self.txt_meta_title,
        )
        set_paired_tooltip(
            format_tooltip(
                "PDF Document Author",
                "Optional Author metadata written into the output PDF Info dictionary and XMP metadata.",
            ),
            lbl_ma,
            self.txt_meta_author,
        )
        set_paired_tooltip(
            format_tooltip(
                "PDF Document Subject",
                "Optional Subject/Description metadata embedded in the output PDF.",
            ),
            lbl_ms,
            self.txt_meta_subject,
        )
        set_paired_tooltip(
            format_tooltip(
                "PDF Document Keywords",
                "Optional comma-separated indexing keywords embedded in the output PDF for desktop and library search.",
            ),
            lbl_mk,
            self.txt_meta_keywords,
        )
        meta_grid.addWidget(lbl_mt, 0, 0)
        meta_grid.addWidget(self.txt_meta_title, 0, 1)
        meta_grid.addWidget(lbl_ma, 0, 2)
        meta_grid.addWidget(self.txt_meta_author, 0, 3)
        meta_grid.addWidget(lbl_ms, 1, 0)
        meta_grid.addWidget(self.txt_meta_subject, 1, 1)
        meta_grid.addWidget(lbl_mk, 1, 2)
        meta_grid.addWidget(self.txt_meta_keywords, 1, 3)
        c2_lay.addLayout(meta_grid)
        lay.addWidget(c2)

        c3, c3_lay = _make_section_card(
            "PDF Security & Permissions (AES-256 Encryption)",
            "Protect output PDFs with open/owner passwords and fine-grained usage permissions (disabled in PDF/A-2b).",
        )
        self.chk_encrypt = QCheckBox("Encrypt output PDF with AES-256")
        self.chk_encrypt.setToolTip(
            format_tooltip(
                "Enable AES-256 PDF Encryption",
                "Protects generated PDF files with strong 256-bit AES encryption, optional document-open password, and owner permission restrictions.",
                note="Automatically unavailable when Archival PDF/A-2b is selected (the PDF/A standard forbids encryption).",
            )
        )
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
        lbl_upw = QLabel("Open Password:")
        lbl_opw = QLabel("Owner Password:")
        set_paired_tooltip(
            format_tooltip(
                "Document Open (User) Password",
                "Password required by viewers before anyone can open or read the encrypted PDF. Leave blank to allow viewing without a password while still enforcing permission restrictions.",
            ),
            lbl_upw,
            self.txt_user_pw,
        )
        set_paired_tooltip(
            format_tooltip(
                "Permissions (Owner) Password",
                "Administrative password required to modify security restrictions, printing/copying rights, or remove encryption from the PDF.",
            ),
            lbl_opw,
            self.txt_owner_pw,
        )
        pw_grid.addWidget(lbl_upw, 0, 0)
        pw_grid.addWidget(self.txt_user_pw, 0, 1)
        pw_grid.addWidget(lbl_opw, 0, 2)
        pw_grid.addWidget(self.txt_owner_pw, 0, 3)
        c3_lay.addLayout(pw_grid)

        perm_row = QHBoxLayout()
        self.chk_allow_print = QCheckBox("Allow Printing")
        self.chk_allow_print.setToolTip(
            format_tooltip(
                "Allow Printing Permission",
                "Permits readers to print the encrypted PDF. Uncheck to block printing in compliant PDF viewers.",
            )
        )
        self.chk_allow_print.toggled.connect(self._on_any_widget_changed)
        self.chk_allow_copy = QCheckBox("Allow Text / Image Copying")
        self.chk_allow_copy.setToolTip(
            format_tooltip(
                "Allow Text & Image Extraction",
                "Permits copying searchable OCR text and images out of the encrypted PDF. Uncheck to restrict clipboard copying.",
            )
        )
        self.chk_allow_copy.toggled.connect(self._on_any_widget_changed)
        self.chk_allow_modify = QCheckBox("Allow Editing / Annotations")
        self.chk_allow_modify.setToolTip(
            format_tooltip(
                "Allow Document Editing & Annotations",
                "Permits users to add highlights, sticky notes, comments, or modify pages in the encrypted PDF.",
            )
        )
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
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(9)

        c1, c1_lay = _make_section_card(
            "Target Output File Format",
            "Convert DjVu documents to PDF (default) or export as Multi-Page TIFF, CBZ image archive, or extracted Plain Text.",
        )
        form1 = QFormLayout()
        form1.setSpacing(9)

        self.cmb_output_format = QComboBox()
        for fmt in OutputFormat:
            self.cmb_output_format.addItem(fmt.label, fmt.value)
        set_combo_item_tooltips(self.cmb_output_format, OUTPUT_FORMAT_TOOLTIPS)
        self.cmb_output_format.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form1,
            "Output Format:",
            self.cmb_output_format,
            format_tooltip(
                "Target Output File Format",
                "Choose whether DjVu files are converted to searchable PDF (default), archival Multi-Page TIFF, CBZ image archive, or extracted Plain Text (.txt).",
                note="Open the dropdown and hover over each format for details.",
            ),
        )

        self.cmb_tiff_comp = QComboBox()
        self.cmb_tiff_comp.addItem("Auto (CCITT G4 for 1-bit, LZW for tonal)", "auto")
        self.cmb_tiff_comp.addItem("CCITT Group 4 (1-bit Lossless)", "group4")
        self.cmb_tiff_comp.addItem("LZW (Lossless Grayscale/Color)", "lzw")
        self.cmb_tiff_comp.addItem("JPEG-in-TIFF (Compact Tonal)", "jpeg")
        set_combo_item_tooltips(self.cmb_tiff_comp, TIFF_COMP_TOOLTIPS)
        self.cmb_tiff_comp.currentIndexChanged.connect(self._on_any_widget_changed)
        _add_tip_row(
            form1,
            "TIFF Compression:",
            self.cmb_tiff_comp,
            format_tooltip(
                "Multi-Page TIFF Compression Codec",
                "Selects the compression scheme used inside exported .tif files (active only when Output Format is Multi-Page TIFF).",
            ),
        )

        cbz_row = QHBoxLayout()
        self.cmb_cbz_fmt = QComboBox()
        self.cmb_cbz_fmt.addItem("JPEG (.jpg)", "jpeg")
        self.cmb_cbz_fmt.addItem("PNG (.png — Lossless)", "png")
        self.cmb_cbz_fmt.addItem("WebP (.webp — Compact)", "webp")
        set_combo_item_tooltips(self.cmb_cbz_fmt, CBZ_FMT_TOOLTIPS)
        self.cmb_cbz_fmt.currentIndexChanged.connect(self._on_any_widget_changed)
        self.spn_cbz_q = QSpinBox()
        self.spn_cbz_q.setRange(25, 96)
        self.spn_cbz_q.setPrefix("Quality ")
        self.spn_cbz_q.setToolTip(
            format_tooltip(
                "CBZ Page Image Quality (25–96)",
                "Controls visual quality vs. archive size for lossy JPEG or WebP page images inside exported .cbz archives.",
                note="Disabled when lossless PNG is selected or when Output Format is not CBZ.",
            )
        )
        self.spn_cbz_q.valueChanged.connect(self._on_any_widget_changed)
        cbz_row.addWidget(self.cmb_cbz_fmt)
        cbz_row.addWidget(self.spn_cbz_q)
        cbz_row.addStretch(1)
        tip_cbz = format_tooltip(
            "CBZ Archive Image Format & Quality",
            "Choose the per-page image format (JPEG, lossless PNG, or compact WebP) and compression quality stored inside exported .cbz comic archives.",
            note="Active only when Output Format is 'CBZ Image Archive (.cbz)'.",
        )
        lbl_cbz_row = _add_tip_row(form1, "CBZ Image Format:", cbz_row, tip_cbz)
        set_paired_tooltip(tip_cbz, lbl_cbz_row, self.cmb_cbz_fmt)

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
        _add_tip_row(
            form2,
            "Filename Template:",
            self.txt_name_template,
            format_tooltip(
                "Dynamic Output Filename Template",
                "Controls how converted output files are named (file extension is appended automatically). Leave as '{name}' to preserve original filenames.",
                details=[
                    "Available tokens: {name}, {profile}, {quality}, {color}, {dpi}, {date}",
                    "Example: '{name}_{color}_{dpi}dpi' → 'Sample_Book_bw_1bit_300dpi.pdf'",
                ],
                note="Characters invalid in Windows filenames are automatically sanitized.",
            ),
        )

        tok_row = QHBoxLayout()
        tok_row.setSpacing(6)
        for tok in ("{name}", "{profile}", "{quality}", "{color}", "{dpi}", "{date}"):
            btn_t = QPushButton(tok)
            btn_t.setObjectName("IconNavButton")
            btn_t.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_t.setToolTip(FILENAME_TOKEN_TOOLTIPS[tok])
            btn_t.clicked.connect(lambda _c=False, t=tok: self._insert_filename_token(t))
            tok_row.addWidget(btn_t)
        tok_row.addStretch(1)
        _add_tip_row(
            form2,
            "Insert Token:",
            tok_row,
            format_tooltip(
                "Quick Token Insertion Buttons",
                "Click any token chip to append it to your Filename Template above. Hover each button to see what it expands to.",
            ),
        )

        self.lbl_name_preview = QLabel("")
        self.lbl_name_preview.setObjectName("SubtleText")
        _add_tip_row(
            form2,
            "Example Output:",
            self.lbl_name_preview,
            format_tooltip(
                "Live Filename Preview",
                "Demonstrates how a sample document ('Sample_Book.djvu') will be named using your current Filename Template and Output Format.",
            ),
        )

        c2_lay.addLayout(form2)

        self.chk_preserve_folders = QCheckBox(
            "Mirror subfolder hierarchy inside Output Folder when converting folders recursively"
        )
        self.chk_preserve_folders.setToolTip(
            format_tooltip(
                "Mirror Subfolder Directory Tree",
                "When you add or drag-and-drop a folder containing nested subdirectories, recreates that same relative subfolder structure inside your Output Folder instead of placing every output file flat in one directory.",
                note="Ignored when 'Save converted PDFs in the same folder as each source DjVu file' is enabled in Settings.",
            )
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
                idx_b = self.cmb_profile.count()
                self.cmb_profile.addItem(label, p.id)
                self.cmb_profile.setItemData(
                    idx_b, describe_profile_tooltip(p), Qt.ItemDataRole.ToolTipRole
                )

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
                    idx_c = self.cmb_profile.count()
                    self.cmb_profile.addItem(p.name, p.id)
                    self.cmb_profile.setItemData(
                        idx_c, describe_profile_tooltip(p), Qt.ItemDataRole.ToolTipRole
                    )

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
