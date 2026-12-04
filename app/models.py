"""Data models, quality presets, size estimation, and conversion result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import List, Optional


class QualityPreset(str, Enum):
    MATCH_SOURCE = "match_source"
    HIGH = "high"
    STANDARD = "standard"
    COMPACT = "compact"
    ULTRA_COMPACT = "ultra_compact"

    @property
    def label(self) -> str:
        return {
            QualityPreset.MATCH_SOURCE: "Match source",
            QualityPreset.HIGH: "High",
            QualityPreset.STANDARD: "Standard",
            QualityPreset.COMPACT: "Compact",
            QualityPreset.ULTRA_COMPACT: "Ultra Compact",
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
        # Blank page with no image chunks (only INFO/TXT) can also be matched cleanly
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
        # Return median-like common DPI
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


@dataclass
class ConversionResult:
    output_path: Optional[Path] = None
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

    @property
    def filename(self) -> str:
        return self.source_path.name

    @property
    def page_count(self) -> int:
        return self.info.page_count if self.info else 0


@dataclass
class AppSettings:
    djvulibre_dir: str = ""
    jbig2_path: str = ""
    default_output_folder: str = ""
    save_alongside_source: bool = False
    conflict_policy: ConflictPolicy = ConflictPolicy.RENAME
    worker_threads: int = 4
    thumbnail_cache_size: int = 160
    preserve_mrc_layers: bool = True
    use_jpeg2000: bool = True
    jbig2_symbol_mode: bool = True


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
    Estimate output PDF size in bytes based on inspected per-page DjVu layer chunks,
    pixel dimensions, DPI, selected Output Quality preset (including automatic High
    fallback when Match Source cannot be satisfied natively), MRC/JPX/JBIG2 settings,
    and text/bookmark options.
    """
    if info is None or info.page_count <= 0:
        return 0

    requested = options.quality
    effective = requested
    if requested == QualityPreset.MATCH_SOURCE and not info.can_match_source:
        effective = QualityPreset.HIGH

    # PDF 1.5+ object streams (`use_objstms=1`) keep base structure overhead very compact
    total = 1_150

    jbig2_factor = 1.0
    if options.has_jbig2_available:
        if effective == QualityPreset.MATCH_SOURCE or not options.jbig2_symbol_mode:
            jbig2_factor = 0.72
        else:
            jbig2_factor = 0.42

    jpx_factor = 0.62 if options.use_jpeg2000 else 0.85

    if info.pages:
        has_unicode_or_text = options.preserve_text and info.has_searchable_text
        if has_unicode_or_text:
            # Dynamic glyphless TrueType font adds only ~1.1 KB compressed across the whole file
            total += 1_200

        for p in info.pages:
            dpi = p.dpi if (p.dpi and 36 <= p.dpi <= 2400) else 300
            mpix = max(0.1, (p.width * p.height) / 1_000_000.0)
            raw_chunk = max(350, p.raw_bytes)

            if p.is_pure_bitonal:
                native_g4 = max(950.0, min(raw_chunk * 1.48 + 420.0, mpix * 15_000.0))
                if effective in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    img_est = native_g4 * jbig2_factor
                elif effective == QualityPreset.STANDARD:
                    scale_ratio = min(1.0, 240.0 / dpi)
                    img_est = native_g4 * (scale_ratio ** 1.15) * jbig2_factor
                elif effective == QualityPreset.COMPACT:
                    scale_ratio = min(1.0, 160.0 / dpi)
                    img_est = native_g4 * (scale_ratio ** 1.25) * 0.85 * jbig2_factor
                else:  # ULTRA_COMPACT
                    scale_ratio = min(1.0, 130.0 / dpi)
                    img_est = native_g4 * (scale_ratio ** 1.32) * 0.72 * jbig2_factor

            elif p.is_mrc_compound and options.preserve_mrc_layers:
                # Reconstructed 2/3-layer MRC: crisp 1-bit mask + heavily downsampled background
                mask_est = max(1_100.0, min(raw_chunk * 0.52 + 450.0, mpix * 11_500.0)) * jbig2_factor
                bg_base = max(1_800.0, min(raw_chunk * 0.95, mpix * 24_000.0)) * jpx_factor
                if effective in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    img_est = mask_est + bg_base * 0.95
                elif effective == QualityPreset.STANDARD:
                    img_est = mask_est * 0.92 + bg_base * 0.55
                elif effective == QualityPreset.COMPACT:
                    img_est = mask_est * 0.72 + bg_base * 0.32
                else:  # ULTRA_COMPACT
                    img_est = mask_est * 0.56 + bg_base * 0.18

            else:
                # Single-layer IW44 Wavelet or JPEG continuous-tone page
                gray_mult = 0.66 if p.is_grayscale_iw44 else 1.0
                base_high = (0.65 * (raw_chunk * 2.55) + 0.35 * (mpix * 60_000.0)) * gray_mult * jpx_factor
                if effective in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    img_est = base_high
                elif effective == QualityPreset.STANDARD:
                    scale_factor = min(1.0, (200.0 / dpi) ** 2)
                    img_est = base_high * max(0.24, scale_factor * 0.52)
                elif effective == QualityPreset.COMPACT:
                    scale_factor = min(1.0, (130.0 / dpi) ** 2)
                    img_est = base_high * max(0.11, scale_factor * 0.28)
                else:  # ULTRA_COMPACT (paper whitening + adaptive binarization on text pages)
                    scale_factor = min(1.0, (100.0 / dpi) ** 2)
                    img_est = min(base_high * max(0.06, scale_factor * 0.16), max(4_500.0, mpix * 9_500.0))

            page_overhead = 150.0
            if options.preserve_text and p.has_text:
                page_overhead += 850.0
            total += int(img_est + page_overhead)
    else:
        mult = {
            QualityPreset.MATCH_SOURCE: 1.75,
            QualityPreset.HIGH: 1.85,
            QualityPreset.STANDARD: 0.95,
            QualityPreset.COMPACT: 0.48,
            QualityPreset.ULTRA_COMPACT: 0.28,
        }[effective]
        if options.has_jbig2_available:
            mult *= 0.72
        total += int(info.file_size_bytes * mult)

    if options.preserve_bookmarks and info.bookmark_count > 0:
        total += info.bookmark_count * 55

    return max(768, total)
