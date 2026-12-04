"""Data models, output customization profiles, size estimation, and conversion result types."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class QualityPreset(str, Enum):
    MATCH_SOURCE = "match_source"
    HIGH = "high"
    STANDARD = "standard"
    COMPACT = "compact"
    ULTRA_COMPACT = "ultra_compact"
    CUSTOM = "custom"

    @property
    def label(self) -> str:
        return {
            QualityPreset.MATCH_SOURCE: "Match source",
            QualityPreset.HIGH: "High",
            QualityPreset.STANDARD: "Standard",
            QualityPreset.COMPACT: "Compact",
            QualityPreset.ULTRA_COMPACT: "Ultra Compact",
            QualityPreset.CUSTOM: "Custom",
        }[self]


class OutputFormat(str, Enum):
    PDF = "pdf"
    TIFF = "tiff"
    CBZ = "cbz"
    TXT = "txt"

    @property
    def label(self) -> str:
        return {
            OutputFormat.PDF: "PDF Document (.pdf)",
            OutputFormat.TIFF: "Multi-Page TIFF (.tif)",
            OutputFormat.CBZ: "CBZ Image Archive (.cbz)",
            OutputFormat.TXT: "Extracted Plain Text (.txt)",
        }[self]

    @property
    def extension(self) -> str:
        return {
            OutputFormat.PDF: ".pdf",
            OutputFormat.TIFF: ".tif",
            OutputFormat.CBZ: ".cbz",
            OutputFormat.TXT: ".txt",
        }[self]


class ColorMode(str, Enum):
    AUTO = "auto"
    COLOR = "color"
    GRAYSCALE = "grayscale"
    BW_1BIT = "bw_1bit"

    @property
    def label(self) -> str:
        return {
            ColorMode.AUTO: "Auto (Match Source)",
            ColorMode.COLOR: "Force Color (RGB)",
            ColorMode.GRAYSCALE: "Force Grayscale (8-bit)",
            ColorMode.BW_1BIT: "Force Black & White (1-bit)",
        }[self]


class BinarizeMethod(str, Enum):
    ADAPTIVE = "adaptive"
    OTSU = "otsu"
    FIXED = "fixed"
    DITHER = "dither"
    SMART_HYBRID = "smart_hybrid"

    @property
    def label(self) -> str:
        return {
            BinarizeMethod.ADAPTIVE: "Adaptive Local (aged / uneven paper)",
            BinarizeMethod.OTSU: "Otsu Auto Threshold",
            BinarizeMethod.FIXED: "Fixed Manual Threshold",
            BinarizeMethod.DITHER: "Floyd–Steinberg Dithering (photos)",
            BinarizeMethod.SMART_HYBRID: "Smart Hybrid (1-bit text, tonal photos)",
        }[self]


class MrcMode(str, Enum):
    PRESERVE = "preserve"
    MASK_ONLY = "mask_only"
    FLATTEN = "flatten"

    @property
    def label(self) -> str:
        return {
            MrcMode.PRESERVE: "Reconstruct 3-Layer MRC (sharp mask + compact bg)",
            MrcMode.MASK_ONLY: "Extract 1-Bit Text Mask Only (drop background)",
            MrcMode.FLATTEN: "Flatten to Single Image Layer",
        }[self]


class ContinuousCodec(str, Enum):
    AUTO = "auto"
    JPEG = "jpeg"
    JPEG2000 = "jpeg2000"
    LOSSLESS = "lossless"

    @property
    def label(self) -> str:
        return {
            ContinuousCodec.AUTO: "Auto (Smallest of JPEG / JPEG 2000)",
            ContinuousCodec.JPEG: "JPEG Only (DCTDecode — universal)",
            ContinuousCodec.JPEG2000: "JPEG 2000 (JPXDecode)",
            ContinuousCodec.LOSSLESS: "Lossless (FlateDecode — schematics/plots)",
        }[self]


class BitonalCodec(str, Enum):
    AUTO = "auto"
    CCITT_G4 = "ccitt_g4"
    JBIG2_LOSSLESS = "jbig2_lossless"
    JBIG2_LOSSY = "jbig2_lossy"

    @property
    def label(self) -> str:
        return {
            BitonalCodec.AUTO: "Auto (JBIG2 when available, else CCITT G4)",
            BitonalCodec.CCITT_G4: "CCITT Group 4 (Lossless, universal)",
            BitonalCodec.JBIG2_LOSSLESS: "JBIG2 Lossless (requires jbig2enc)",
            BitonalCodec.JBIG2_LOSSY: "JBIG2 Symbol Dictionary (smallest, lossy)",
        }[self]


class PageSizeMode(str, Enum):
    NATIVE = "native"
    LETTER = "letter"
    A4 = "a4"
    LEGAL = "legal"
    TRADE_6X9 = "trade_6x9"
    CUSTOM = "custom"

    @property
    def label(self) -> str:
        return {
            PageSizeMode.NATIVE: "Match Source Physical Dimensions",
            PageSizeMode.LETTER: "US Letter (8.5 × 11 in)",
            PageSizeMode.A4: "A4 (210 × 297 mm)",
            PageSizeMode.LEGAL: "US Legal (8.5 × 14 in)",
            PageSizeMode.TRADE_6X9: "6 × 9 in Trade Book",
            PageSizeMode.CUSTOM: "Custom Size (mm)",
        }[self]


class PdfCompatibility(str, Enum):
    MODERN_1_5 = "modern_1_5"
    LEGACY_1_4 = "legacy_1_4"
    PDFA_2B = "pdfa_2b"

    @property
    def label(self) -> str:
        return {
            PdfCompatibility.MODERN_1_5: "Modern Compact (PDF 1.5+ Object Streams)",
            PdfCompatibility.LEGACY_1_4: "Legacy Compatible (PDF 1.4 — JPEG + G4 only)",
            PdfCompatibility.PDFA_2B: "Archival (PDF/A-2b with sRGB OutputIntent)",
        }[self]


class SplitMode(str, Enum):
    NONE = "none"
    EVERY_N_PAGES = "every_n_pages"
    MAX_SIZE_MB = "max_size_mb"
    TOP_BOOKMARKS = "top_bookmarks"

    @property
    def label(self) -> str:
        return {
            SplitMode.NONE: "Single Output File",
            SplitMode.EVERY_N_PAGES: "Split Every N Pages",
            SplitMode.MAX_SIZE_MB: "Split by Max File Size (MB)",
            SplitMode.TOP_BOOKMARKS: "Split by Top-Level Bookmarks (Chapters)",
        }[self]


class SpreadSplitMode(str, Enum):
    NONE = "none"
    AUTO_LTR = "auto_ltr"
    AUTO_RTL = "auto_rtl"

    @property
    def label(self) -> str:
        return {
            SpreadSplitMode.NONE: "Keep Pages As-Is",
            SpreadSplitMode.AUTO_LTR: "Auto-Split Wide Spreads (Left → Right)",
            SpreadSplitMode.AUTO_RTL: "Auto-Split Wide Spreads (Right → Left)",
        }[self]


class InitialPageLayout(str, Enum):
    DEFAULT = "default"
    SINGLE_PAGE = "SinglePage"
    ONE_COLUMN = "OneColumn"
    TWO_PAGE_LEFT = "TwoPageLeft"
    TWO_PAGE_RIGHT = "TwoPageRight"

    @property
    def label(self) -> str:
        return {
            InitialPageLayout.DEFAULT: "Viewer Default",
            InitialPageLayout.SINGLE_PAGE: "Single Page",
            InitialPageLayout.ONE_COLUMN: "Continuous Scroll",
            InitialPageLayout.TWO_PAGE_LEFT: "Two-Page Spread (Odd Left)",
            InitialPageLayout.TWO_PAGE_RIGHT: "Two-Page Book Spread (Cover Right)",
        }[self]


class InitialPageMode(str, Enum):
    DEFAULT = "default"
    USE_OUTLINES = "UseOutlines"
    USE_THUMBS = "UseThumbs"
    FULL_SCREEN = "FullScreen"

    @property
    def label(self) -> str:
        return {
            InitialPageMode.DEFAULT: "Viewer Default",
            InitialPageMode.USE_OUTLINES: "Open Bookmarks Panel",
            InitialPageMode.USE_THUMBS: "Open Page Thumbnails Panel",
            InitialPageMode.FULL_SCREEN: "Full Screen",
        }[self]


class QueueStatus(str, Enum):
    INSPECTING = "inspecting"
    QUEUED = "queued"
    CONVERTING = "converting"
    PAUSED = "paused"
    COMPLETED = "completed"
    STOPPED = "stopped"
    SKIPPED = "skipped"
    FAILED = "failed"

    @property
    def display_text(self) -> str:
        return {
            QueueStatus.INSPECTING: "Inspecting...",
            QueueStatus.QUEUED: "Queued",
            QueueStatus.CONVERTING: "Converting...",
            QueueStatus.PAUSED: "Paused",
            QueueStatus.COMPLETED: "Completed",
            QueueStatus.STOPPED: "Stopped",
            QueueStatus.SKIPPED: "Skipped",
            QueueStatus.FAILED: "Failed",
        }[self]


class ConflictPolicy(str, Enum):
    RENAME = "rename"
    OVERWRITE = "overwrite"
    SKIP = "skip"


class PreservedState(str, Enum):
    PENDING = "pending"
    YES = "yes"
    NONE_IN_SOURCE = "none_in_source"
    DISABLED = "disabled"
    NO = "no"


@dataclass
class OutputProfile:
    """Complete, serializable preset of all output format, color, compression, layout, and PDF settings."""

    id: str = "default"
    name: str = "Default"
    description: str = "Default lossless-first PDF conversion matching source quality with bookmarks and searchable text."
    is_builtin: bool = False

    # Core output format & preservation
    output_format: OutputFormat = OutputFormat.PDF
    quality: QualityPreset = QualityPreset.MATCH_SOURCE
    preserve_bookmarks: bool = True
    preserve_text: bool = True

    # Color & Scan Cleanup
    color_mode: ColorMode = ColorMode.AUTO
    binarize_method: BinarizeMethod = BinarizeMethod.ADAPTIVE
    bw_threshold: int = 165           # 0..255 for Fixed threshold
    bw_adaptive_offset: int = 14      # 4..36 for Adaptive Local sensitivity
    mrc_mode: MrcMode = MrcMode.PRESERVE
    paper_whitening: str = "auto"     # "auto", "off", "subtle", "strong"
    contrast: float = 1.0             # 0.5..2.0
    gamma: float = 1.0                # 0.5..2.0
    despeckle: bool = False
    invert_colors: bool = False

    # Granular Compression & Codecs
    custom_mask_dpi: int = 0          # 0 = use preset / native
    custom_bg_dpi: int = 0            # 0 = use preset / native
    continuous_codec: ContinuousCodec = ContinuousCodec.AUTO
    use_jpeg2000: bool = True         # Allow JPEG 2000 (JPXDecode) when smaller than JPEG
    jpeg_quality: int = 0             # 0 = use preset; else 30..96
    jpeg_subsampling: str = "auto"    # "auto", "4:2:0", "4:4:4"
    jpx_rate: float = 0.0             # 0.0 = use preset; else 10.0..200.0
    bitonal_codec: BitonalCodec = BitonalCodec.AUTO
    jbig2_symbol_mode: bool = True    # Multi-page JBIG2 shared symbol dictionaries (Match source stays lossless)
    jbig2_path: str = ""              # Optional jbig2enc binary path (auto-detected if blank)
    jbig2_threshold: float = 0.90     # 0.70..0.98
    target_max_mb: float = 0.0        # 0.0 = disabled

    # Page Geometry, Layout & Splitting
    page_size_mode: PageSizeMode = PageSizeMode.NATIVE
    custom_page_width_mm: float = 210.0
    custom_page_height_mm: float = 297.0
    auto_rotate_landscape: bool = True
    margin_mm: float = 0.0
    auto_crop_borders: bool = False
    trim_whitespace: bool = False
    auto_deskew: bool = False
    spread_split_mode: SpreadSplitMode = SpreadSplitMode.NONE
    page_range: str = ""              # "" = all pages; e.g. "1-20, 25, 30-end"
    split_mode: SplitMode = SplitMode.NONE
    split_every_n_pages: int = 100
    split_max_mb: float = 25.0

    # PDF Standards, Viewer, Metadata & Security
    pdf_compatibility: PdfCompatibility = PdfCompatibility.MODERN_1_5
    fast_web_view: bool = False
    initial_page_layout: InitialPageLayout = InitialPageLayout.DEFAULT
    initial_page_mode: InitialPageMode = InitialPageMode.DEFAULT
    front_matter_roman_pages: int = 0
    meta_title: str = ""              # "" = source filename stem
    meta_author: str = ""
    meta_subject: str = ""
    meta_keywords: str = ""
    strip_metadata: bool = False
    encrypt_pdf: bool = False
    user_password: str = ""
    owner_password: str = ""
    allow_print: bool = True
    allow_copy: bool = True
    allow_modify: bool = False

    # Naming & Alternative Formats
    filename_template: str = "{name}"
    preserve_folder_structure: bool = False
    tiff_compression: str = "auto"    # "auto", "group4", "lzw", "jpeg"
    cbz_image_format: str = "jpeg"    # "jpeg", "png", "webp"
    cbz_quality: int = 82

    def clone(
        self,
        new_id: Optional[str] = None,
        new_name: Optional[str] = None,
        is_builtin: Optional[bool] = None,
    ) -> "OutputProfile":
        data = self.to_dict()
        if new_id is not None:
            data["id"] = new_id
        if new_name is not None:
            data["name"] = new_name
        if is_builtin is not None:
            data["is_builtin"] = is_builtin
        return OutputProfile.from_dict(data)

    def to_dict(self) -> Dict[str, Any]:
        raw = asdict(self)
        for k, v in list(raw.items()):
            if isinstance(v, Enum):
                raw[k] = v.value
        return raw

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OutputProfile":
        if not isinstance(data, dict):
            return cls()
        enum_map = {
            "output_format": OutputFormat,
            "quality": QualityPreset,
            "color_mode": ColorMode,
            "binarize_method": BinarizeMethod,
            "mrc_mode": MrcMode,
            "continuous_codec": ContinuousCodec,
            "bitonal_codec": BitonalCodec,
            "page_size_mode": PageSizeMode,
            "pdf_compatibility": PdfCompatibility,
            "split_mode": SplitMode,
            "spread_split_mode": SpreadSplitMode,
            "initial_page_layout": InitialPageLayout,
            "initial_page_mode": InitialPageMode,
        }
        valid_names = {f.name for f in fields(cls)}
        kwargs: Dict[str, Any] = {}
        defaults = cls()
        for name in valid_names:
            if name not in data:
                continue
            val = data[name]
            if name in enum_map:
                enum_cls = enum_map[name]
                if isinstance(val, enum_cls):
                    kwargs[name] = val
                else:
                    try:
                        kwargs[name] = enum_cls(str(val))
                    except ValueError:
                        kwargs[name] = getattr(defaults, name)
            else:
                def_val = getattr(defaults, name)
                try:
                    if isinstance(def_val, bool):
                        kwargs[name] = bool(val)
                    elif isinstance(def_val, int):
                        kwargs[name] = int(val)
                    elif isinstance(def_val, float):
                        kwargs[name] = float(val)
                    else:
                        kwargs[name] = str(val) if val is not None else ""
                except (ValueError, TypeError):
                    kwargs[name] = def_val
        return cls(**kwargs)

    def settings_signature_dict(self) -> Dict[str, Any]:
        """Return all functional setting values (excluding id/name/description/is_builtin)."""
        d = self.to_dict()
        for meta_k in ("id", "name", "description", "is_builtin"):
            d.pop(meta_k, None)
        return d

    def matches_settings(self, other: "OutputProfile") -> bool:
        return self.settings_signature_dict() == other.settings_signature_dict()

    def short_summary_tags(self) -> List[str]:
        """Return compact human-readable tags describing active non-default customizations."""
        tags: List[str] = []
        if self.output_format != OutputFormat.PDF:
            tags.append(self.output_format.value.upper())
        if self.color_mode == ColorMode.BW_1BIT:
            m_short = {
                BinarizeMethod.ADAPTIVE: "Adaptive",
                BinarizeMethod.OTSU: "Otsu",
                BinarizeMethod.FIXED: f"T={self.bw_threshold}",
                BinarizeMethod.DITHER: "Dither",
                BinarizeMethod.SMART_HYBRID: "Hybrid",
            }[self.binarize_method]
            tags.append(f"1-bit B&W ({m_short})")
        elif self.color_mode == ColorMode.GRAYSCALE:
            tags.append("Grayscale")
        elif self.color_mode == ColorMode.COLOR:
            tags.append("Force RGB")

        if self.mrc_mode == MrcMode.MASK_ONLY:
            tags.append("Mask Only")
        elif self.mrc_mode == MrcMode.FLATTEN:
            tags.append("Flattened")

        if self.custom_mask_dpi > 0 or self.custom_bg_dpi > 0:
            dpi_parts = []
            if self.custom_mask_dpi > 0:
                dpi_parts.append(f"Mask {self.custom_mask_dpi}")
            if self.custom_bg_dpi > 0:
                dpi_parts.append(f"BG {self.custom_bg_dpi}")
            tags.append("/".join(dpi_parts) + " DPI")

        if self.continuous_codec != ContinuousCodec.AUTO:
            tags.append(self.continuous_codec.value.upper())
        elif not self.use_jpeg2000:
            tags.append("No JPX")
        if self.bitonal_codec != BitonalCodec.AUTO:
            tags.append(self.bitonal_codec.value.upper().replace("_", " "))
        elif not self.jbig2_symbol_mode:
            tags.append("JBIG2 Lossless")
        if self.jpeg_quality > 0:
            tags.append(f"Q={self.jpeg_quality}")
        if self.paper_whitening in ("subtle", "strong"):
            tags.append(f"Whiten ({self.paper_whitening})")
        elif self.paper_whitening == "off":
            tags.append("No Whitening")
        if self.despeckle:
            tags.append("Despeckle")
        if self.invert_colors:
            tags.append("Inverted")
        if abs(self.contrast - 1.0) > 0.04 or abs(self.gamma - 1.0) > 0.04:
            tags.append(f"C={self.contrast:.1f}/G={self.gamma:.1f}")
        if self.page_size_mode != PageSizeMode.NATIVE:
            tags.append(self.page_size_mode.value.upper().replace("_", " "))
        if self.auto_crop_borders:
            tags.append("Auto-Crop")
        if self.trim_whitespace:
            tags.append("Trim Margins")
        if self.auto_deskew:
            tags.append("Deskew")
        if self.spread_split_mode != SpreadSplitMode.NONE:
            tags.append("Split Spreads")
        if self.page_range.strip():
            tags.append(f"Pages: {self.page_range.strip()}")
        if self.split_mode != SplitMode.NONE:
            tags.append("Split Out")
        if self.output_format == OutputFormat.PDF:
            if self.pdf_compatibility == PdfCompatibility.LEGACY_1_4:
                tags.append("PDF 1.4")
            elif self.pdf_compatibility == PdfCompatibility.PDFA_2B:
                tags.append("PDF/A-2b")
            if self.encrypt_pdf:
                tags.append("Encrypted")
            if self.front_matter_roman_pages > 0:
                tags.append(f"Roman 1–{self.front_matter_roman_pages}")
        if self.target_max_mb > 0:
            tags.append(f"≤ {self.target_max_mb:g} MB")
        if self.filename_template.strip() and self.filename_template.strip() != "{name}":
            tags.append(f"Name: {self.filename_template.strip()}")
        return tags


@dataclass
class BookmarkNode:
    title: str
    page: int  # 1-based physical page number (0 if unresolved prior to normalization)
    raw_target: str = ""
    children: List["BookmarkNode"] = field(default_factory=list)

    def total_count(self) -> int:
        return 1 + sum(child.total_count() for child in self.children)


@dataclass
class TextSpan:
    xmin: int
    ymin: int
    xmax: int
    ymax: int
    text: str


@dataclass
class TextLine:
    xmin: int
    ymin: int
    xmax: int
    ymax: int
    words: List[TextSpan] = field(default_factory=list)


@dataclass
class PageTextData:
    page_number: int
    djvu_width: int
    djvu_height: int
    spans: List[TextSpan] = field(default_factory=list)
    lines: List[TextLine] = field(default_factory=list)
    plain_text: str = ""


@dataclass
class PageLayerInfo:
    page_number: int
    component_id: str = ""
    width: int = 2550
    height: int = 3300
    dpi: int = 300
    has_dpi_metadata: bool = True
    has_sjbz: bool = False       # JB2 1-bit bitonal mask
    has_iw44: bool = False       # BG44 / FG44 / PM44 / BM44 wavelet color/gray
    has_fg44: bool = False       # FG44 continuous-tone foreground layer
    has_fgbz: bool = False       # Foreground color palette for JB2 mask
    has_bgjp: bool = False       # Background JPEG
    has_fgjp: bool = False       # Foreground JPEG
    has_text: bool = False       # TXTz / TXTa hidden searchable text chunk
    is_grayscale_iw44: bool = False  # BM44 or gray IW44 background
    bg_width: int = 0            # Native background chunk pixel width (if reported)
    bg_height: int = 0           # Native background chunk pixel height (if reported)
    fg_palette_colors: int = 0   # Number of colors in FGbz palette (if reported)
    raw_bytes: int = 0           # Compressed DjVu page chunk byte total

    @property
    def is_pure_bitonal(self) -> bool:
        """True when the page is pure 1-bit JB2 bitonal with no color/wavelet layers."""
        return (
            self.has_sjbz
            and not self.has_iw44
            and not self.has_fgbz
            and not self.has_bgjp
            and not self.has_fgjp
        )

    @property
    def is_mrc_compound(self) -> bool:
        """True when the page combines a 1-bit JB2 mask with background/foreground color layers."""
        return self.has_sjbz and (
            self.has_iw44 or self.has_fgbz or self.has_bgjp or self.has_fgjp or self.has_fg44
        )

    @property
    def is_compound_or_wavelet(self) -> bool:
        """True when the page uses IW44 wavelets or multi-layer MRC compositing."""
        if self.has_iw44 or self.has_fgbz or self.has_fgjp or self.has_fg44:
            return True
        if self.has_sjbz and self.has_bgjp:
            return True
        return False

    @property
    def can_match_source_natively(self) -> bool:
        """
        True when PDF can represent this page's source encoding and native scale directly
        without lossy cross-codec re-encoding (e.g., lossless 1-bit CCITT Group 4 for pure
        JB2 bitonal pages or single-layer JPEG with valid DPI metadata).
        """
        if not self.has_dpi_metadata or self.dpi < 36 or self.dpi > 2400:
            return False
        if self.width <= 0 or self.height <= 0:
            return False
        if self.is_pure_bitonal:
            return True
        if self.has_bgjp and not self.has_sjbz and not self.has_iw44 and not self.has_fgbz and not self.has_fgjp:
            return True
        if not (self.has_sjbz or self.has_iw44 or self.has_fgbz or self.has_bgjp or self.has_fgjp):
            return True
        return False


@dataclass
class DjVuFileInfo:
    path: Path
    file_size_bytes: int = 0
    page_count: int = 0
    is_bundled: bool = True
    is_indirect: bool = False
    has_navm_chunk: bool = False
    pages: List[PageLayerInfo] = field(default_factory=list)
    bookmarks: List[BookmarkNode] = field(default_factory=list)
    text_page_count: int = 0
    can_match_source: bool = True
    match_fallback_reason: str = ""
    inspect_error: Optional[str] = None

    @property
    def filename(self) -> str:
        return self.path.name

    @property
    def bookmark_count(self) -> int:
        return sum(node.total_count() for node in self.bookmarks)

    @property
    def has_bookmarks(self) -> bool:
        return self.bookmark_count > 0

    @property
    def has_searchable_text(self) -> bool:
        return self.text_page_count > 0

    @property
    def bitonal_page_count(self) -> int:
        return sum(1 for p in self.pages if p.is_pure_bitonal)

    @property
    def color_or_wavelet_page_count(self) -> int:
        return sum(1 for p in self.pages if not p.is_pure_bitonal)

    @property
    def dominant_dpi(self) -> int:
        if not self.pages:
            return 300
        dpis = [p.dpi for p in self.pages if p.dpi > 0]
        if not dpis:
            return 300
        dpis_sorted = sorted(dpis)
        return dpis_sorted[len(dpis_sorted) // 2]

    @property
    def mrc_page_count(self) -> int:
        return sum(1 for p in self.pages if p.is_mrc_compound)

    @property
    def encoding_summary(self) -> str:
        if self.page_count == 0:
            return "Empty or unreadable"
        b_cnt = self.bitonal_page_count
        m_cnt = self.mrc_page_count
        c_cnt = self.page_count - b_cnt
        dpi = self.dominant_dpi
        if b_cnt == self.page_count:
            return f"Bitonal JB2 • {dpi} DPI"
        if m_cnt == self.page_count:
            return f"Compound MRC (JB2 + IW44) • {dpi} DPI"
        if c_cnt == self.page_count:
            return f"Color/Wavelet IW44 • {dpi} DPI"
        return f"Mixed ({b_cnt} bitonal, {c_cnt} color/MRC) • {dpi} DPI"


@dataclass
class ConversionOptions:
    preserve_bookmarks: bool = True
    preserve_text: bool = True
    quality: QualityPreset = QualityPreset.MATCH_SOURCE
    output_folder: str = ""
    save_alongside_source: bool = False
    conflict_policy: ConflictPolicy = ConflictPolicy.RENAME
    worker_threads: int = 4
    jbig2_path: str = ""
    jbig2_symbol_mode: bool = True
    use_jpeg2000: bool = True
    preserve_mrc_layers: bool = True
    has_jbig2_available: bool = False
    profile: OutputProfile = field(default_factory=OutputProfile)
    source_root: Optional[Path] = None


@dataclass
class ConversionResult:
    output_path: Optional[Path] = None
    output_paths: List[Path] = field(default_factory=list)
    output_size_bytes: int = 0
    effective_quality: QualityPreset = QualityPreset.MATCH_SOURCE
    used_quality_fallback: bool = False
    fallback_reason: str = ""
    text_preserved: PreservedState = PreservedState.PENDING
    bookmarks_preserved: PreservedState = PreservedState.PENDING
    preserved_bookmark_count: int = 0
    preserved_text_pages: int = 0
    mrc_pages_count: int = 0
    jbig2_pages_count: int = 0
    jpx_pages_count: int = 0
    binarized_pages_count: int = 0
    split_parts_count: int = 1
    output_page_count: int = 0
    notes: str = ""
    error_message: str = ""
    elapsed_seconds: float = 0.0


@dataclass
class QueueItem:
    id: str
    source_path: Path
    checked: bool = True
    status: QueueStatus = QueueStatus.INSPECTING
    progress: int = 0  # 0..100
    current_page: int = 0
    info: Optional[DjVuFileInfo] = None
    result: ConversionResult = field(default_factory=ConversionResult)
    profile_override: Optional[OutputProfile] = None
    source_root: Optional[Path] = None

    @property
    def filename(self) -> str:
        return self.source_path.name

    @property
    def page_count(self) -> int:
        return self.info.page_count if self.info else 0

    @property
    def has_override(self) -> bool:
        return self.profile_override is not None


@dataclass
class AppSettings:
    djvulibre_dir: str = ""
    default_output_folder: str = ""
    save_alongside_source: bool = False
    conflict_policy: ConflictPolicy = ConflictPolicy.RENAME
    worker_threads: int = 4
    thumbnail_cache_size: int = 160
    active_profile_id: str = "default"
    active_profile_data: Optional[Dict[str, Any]] = None
    custom_profiles: List[Dict[str, Any]] = field(default_factory=list)


def parse_page_range(range_str: str, total_pages: int) -> List[int]:
    """
    Parse a human-friendly page range string (e.g., '1-10, 15, 20-end', 'odd', 'even')
    into a sorted deduplicated list of 1-based page numbers within `1..total_pages`.
    Empty/blank string returns all pages `1..total_pages`.
    """
    if total_pages <= 0:
        return []
    raw = (range_str or "").strip().lower()
    if not raw or raw == "all":
        return list(range(1, total_pages + 1))

    selected: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        tok = part.strip()
        if not tok:
            continue
        if tok == "odd":
            selected.update(range(1, total_pages + 1, 2))
            continue
        if tok == "even":
            selected.update(range(2, total_pages + 1, 2))
            continue
        if "-" in tok:
            pieces = tok.split("-", 1)
            left = pieces[0].strip()
            right = pieces[1].strip()
            try:
                start = 1 if left in ("", "start", "first") else int(left)
                end = total_pages if right in ("", "end", "last") else int(right)
            except ValueError:
                continue
            if start > end:
                start, end = end, start
            start = max(1, min(total_pages, start))
            end = max(1, min(total_pages, end))
            selected.update(range(start, end + 1))
        else:
            try:
                p = int(tok)
                if 1 <= p <= total_pages:
                    selected.add(p)
            except ValueError:
                continue

    return sorted(selected) if selected else list(range(1, total_pages + 1))


def format_bytes(num_bytes: int | float) -> str:
    """Format byte counts into clean human-readable strings (e.g. '86.4 MB', '540 KB')."""
    if num_bytes <= 0:
        return "0 B"
    val = float(num_bytes)
    if val < 1024:
        return f"{int(val)} B"
    if val < 1024 * 1024:
        kb = val / 1024.0
        return f"{kb:.1f} KB" if kb < 100 else f"{kb:.0f} KB"
    if val < 1024 * 1024 * 1024:
        mb = val / (1024.0 * 1024.0)
        return f"{mb:.1f} MB"
    gb = val / (1024.0 * 1024.0 * 1024.0)
    return f"{gb:.2f} GB"


def format_duration(seconds: float) -> str:
    """Format remaining duration cleanly (e.g. '2 min 24 s', '18 s', '1 hr 05 min')."""
    secs = max(0, int(round(seconds)))
    if secs < 60:
        return f"{secs} s"
    minutes, rem_s = divmod(secs, 60)
    if minutes < 60:
        return f"{minutes} min {rem_s:02d} s" if rem_s else f"{minutes} min"
    hours, rem_m = divmod(minutes, 60)
    return f"{hours} hr {rem_m:02d} min"


def estimate_pdf_size_bytes(info: Optional[DjVuFileInfo], options: ConversionOptions) -> int:
    """
    Estimate output file size in bytes based on inspected per-page DjVu layer chunks,
    pixel dimensions, DPI, OutputProfile customizations (color mode, B&W, mask-only,
    DPI caps, codecs, page range, output format), and text/bookmark options.
    """
    if info is None or info.page_count <= 0:
        return 0

    prof = options.profile
    selected_pages = parse_page_range(prof.page_range, info.page_count)
    if not selected_pages:
        return 0
    selected_set = set(selected_pages)

    # Plain text export is tiny (~1.8 KB per text page)
    if prof.output_format == OutputFormat.TXT:
        txt_pages = sum(1 for p in info.pages if p.page_number in selected_set and p.has_text)
        return max(256, txt_pages * 1_900)

    requested = options.quality
    effective = requested
    if requested == QualityPreset.MATCH_SOURCE and not info.can_match_source:
        effective = QualityPreset.HIGH
    elif requested == QualityPreset.CUSTOM:
        effective = QualityPreset.STANDARD

    # PDF 1.5+ object streams vs PDF 1.4
    is_legacy = prof.pdf_compatibility == PdfCompatibility.LEGACY_1_4
    total = 2_400 if is_legacy else 1_150

    use_jbig2 = (
        prof.output_format == OutputFormat.PDF
        and not is_legacy
        and options.has_jbig2_available
        and prof.bitonal_codec != BitonalCodec.CCITT_G4
    )
    jbig2_factor = 1.0
    if use_jbig2:
        if prof.bitonal_codec == BitonalCodec.JBIG2_LOSSY:
            jbig2_factor = 0.40
        elif prof.bitonal_codec == BitonalCodec.JBIG2_LOSSLESS or effective == QualityPreset.MATCH_SOURCE or not options.jbig2_symbol_mode:
            jbig2_factor = 0.72
        else:
            jbig2_factor = 0.44

    allow_jpx = (
        prof.output_format == OutputFormat.PDF
        and not is_legacy
        and options.use_jpeg2000
        and prof.continuous_codec in (ContinuousCodec.AUTO, ContinuousCodec.JPEG2000)
    )
    if prof.continuous_codec == ContinuousCodec.LOSSLESS:
        codec_factor = 3.2
    elif allow_jpx:
        codec_factor = 0.62
    else:
        codec_factor = 0.85

    if prof.jpeg_quality > 0 and prof.continuous_codec != ContinuousCodec.LOSSLESS:
        q_norm = max(30, min(96, prof.jpeg_quality))
        codec_factor *= max(0.35, min(1.85, (q_norm / 74.0) ** 1.45))

    use_mrc = (
        prof.output_format == OutputFormat.PDF
        and options.preserve_mrc_layers
        and prof.mrc_mode == MrcMode.PRESERVE
    )
    force_bw = prof.color_mode == ColorMode.BW_1BIT
    force_gray = prof.color_mode == ColorMode.GRAYSCALE
    mask_only = prof.mrc_mode == MrcMode.MASK_ONLY

    if info.pages:
        has_unicode_or_text = (
            prof.output_format == OutputFormat.PDF
            and options.preserve_text
            and info.has_searchable_text
        )
        if has_unicode_or_text:
            total += 1_200

        for p in info.pages:
            if p.page_number not in selected_set:
                continue
            dpi = p.dpi if (p.dpi and 36 <= p.dpi <= 2400) else 300
            mpix = max(0.1, (p.width * p.height) / 1_000_000.0)
            raw_chunk = max(350, p.raw_bytes)

            is_bitonal_out = (
                p.is_pure_bitonal
                or (force_bw and prof.binarize_method != BinarizeMethod.SMART_HYBRID)
                or (mask_only and p.has_sjbz)
            )

            if is_bitonal_out:
                native_g4 = max(950.0, min(raw_chunk * 1.42 + 420.0, mpix * 14_500.0))
                if prof.binarize_method == BinarizeMethod.DITHER and force_bw and not p.is_pure_bitonal:
                    native_g4 *= 2.4
                if prof.despeckle:
                    native_g4 *= 0.88

                if prof.custom_mask_dpi > 0:
                    scale_ratio = min(1.0, prof.custom_mask_dpi / float(dpi))
                    img_est = native_g4 * (scale_ratio ** 1.2) * jbig2_factor
                elif effective in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    img_est = native_g4 * jbig2_factor
                elif effective == QualityPreset.STANDARD:
                    scale_ratio = min(1.0, 240.0 / dpi)
                    img_est = native_g4 * (scale_ratio ** 1.15) * jbig2_factor
                elif effective == QualityPreset.COMPACT:
                    scale_ratio = min(1.0, 160.0 / dpi)
                    img_est = native_g4 * (scale_ratio ** 1.25) * 0.85 * jbig2_factor
                else:
                    scale_ratio = min(1.0, 130.0 / dpi)
                    img_est = native_g4 * (scale_ratio ** 1.32) * 0.72 * jbig2_factor

            elif p.is_mrc_compound and use_mrc:
                mask_est = max(1_100.0, min(raw_chunk * 0.52 + 450.0, mpix * 11_500.0)) * jbig2_factor
                bg_base = max(1_800.0, min(raw_chunk * 0.95, mpix * 24_000.0)) * codec_factor
                if force_gray:
                    bg_base *= 0.68
                if prof.custom_bg_dpi > 0:
                    bg_scale = min(1.0, (prof.custom_bg_dpi / float(max(60, dpi // 2))) ** 1.5)
                    bg_base *= max(0.15, bg_scale)
                if effective in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    img_est = mask_est + bg_base * 0.95
                elif effective == QualityPreset.STANDARD:
                    img_est = mask_est * 0.92 + bg_base * 0.55
                elif effective == QualityPreset.COMPACT:
                    img_est = mask_est * 0.72 + bg_base * 0.32
                else:
                    img_est = mask_est * 0.56 + bg_base * 0.18

            else:
                gray_mult = 0.65 if (p.is_grayscale_iw44 or force_gray) else 1.0
                if prof.color_mode == ColorMode.COLOR:
                    gray_mult = 1.05
                base_high = (0.65 * (raw_chunk * 2.55) + 0.35 * (mpix * 60_000.0)) * gray_mult * codec_factor
                if prof.custom_bg_dpi > 0:
                    scale_factor = min(1.0, (prof.custom_bg_dpi / float(dpi)) ** 2)
                    img_est = base_high * max(0.08, scale_factor * 0.75)
                elif effective in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    img_est = base_high
                elif effective == QualityPreset.STANDARD:
                    scale_factor = min(1.0, (200.0 / dpi) ** 2)
                    img_est = base_high * max(0.24, scale_factor * 0.52)
                elif effective == QualityPreset.COMPACT:
                    scale_factor = min(1.0, (130.0 / dpi) ** 2)
                    img_est = base_high * max(0.11, scale_factor * 0.28)
                else:
                    scale_factor = min(1.0, (100.0 / dpi) ** 2)
                    img_est = min(base_high * max(0.06, scale_factor * 0.16), max(4_500.0, mpix * 9_500.0))

            if prof.output_format == OutputFormat.CBZ:
                if prof.cbz_image_format == "png":
                    img_est *= 2.4
                elif prof.cbz_image_format == "webp":
                    img_est *= 0.72
            elif prof.output_format == OutputFormat.TIFF:
                if not is_bitonal_out and prof.tiff_compression in ("auto", "lzw"):
                    img_est *= 2.2

            page_overhead = 150.0 if prof.output_format == OutputFormat.PDF else 80.0
            if prof.output_format == OutputFormat.PDF and options.preserve_text and p.has_text:
                page_overhead += 850.0
            total += int(img_est + page_overhead)
    else:
        ratio_pages = len(selected_pages) / float(max(1, info.page_count))
        mult = {
            QualityPreset.MATCH_SOURCE: 1.75,
            QualityPreset.HIGH: 1.85,
            QualityPreset.STANDARD: 0.95,
            QualityPreset.COMPACT: 0.48,
            QualityPreset.ULTRA_COMPACT: 0.28,
            QualityPreset.CUSTOM: 0.85,
        }[effective]
        if use_jbig2:
            mult *= 0.72
        if force_bw:
            mult *= 0.38
        elif force_gray:
            mult *= 0.72
        total += int(info.file_size_bytes * mult * ratio_pages)

    if prof.output_format == OutputFormat.PDF and options.preserve_bookmarks and info.bookmark_count > 0:
        total += info.bookmark_count * 55

    if prof.target_max_mb > 0 and prof.output_format == OutputFormat.PDF:
        cap_bytes = int(prof.target_max_mb * 1024 * 1024 * 0.95)
        total = min(total, max(4096, cap_bytes))

    return max(768, total)
