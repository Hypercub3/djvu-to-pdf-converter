"""Shared detailed tooltip copy for conversion options, enums, codecs, and profiles."""

from __future__ import annotations

from typing import Dict

from .models import (
    BinarizeMethod,
    BitonalCodec,
    ColorMode,
    ConflictPolicy,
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
from .profiles import DEFAULT_PROFILE_ID
from .tooltips import format_tooltip

# ---------------------------------------------------------------------------
# Quality Presets
# ---------------------------------------------------------------------------

QUALITY_PRESET_TOOLTIPS: Dict[str, str] = {
    QualityPreset.MATCH_SOURCE.value: format_tooltip(
        "Match Source (Recommended)",
        "Preserves original bitonal clarity at native DPI using lossless 1-bit CCITT Group 4 (or lossless JBIG2 when jbig2enc is available).",
        details=[
            "Pure 1-bit B&W DjVu: Direct lossless 1-bit export at exact native DPI with zero softening.",
            "IW44 wavelet & MRC pages: Automatically falls back to High quality with 3-layer MRC preservation so color/gray pages stay crisp.",
            "Best for: Archival accuracy and crisp black-and-white technical books or journals.",
        ],
        note="Keep this selected when you want faithful 1:1 visual reproduction without manually tuning codecs.",
    ),
    QualityPreset.HIGH.value: format_tooltip(
        "High Quality (Best Fidelity)",
        "Renders at full native source resolution with high-quality continuous-tone encoding and lossless 1-bit text masks.",
        details=[
            "Resolution: Keeps native page DPI (MRC backgrounds capped conservatively at 150 DPI).",
            "Continuous-tone encoding: High-quality JPEG (Q=90) or JPEG 2000 when smaller.",
            "File size: Larger than Standard, prioritizing maximum visual detail in photos and diagrams.",
        ],
        note="Ideal for archival scans, illustrated plates, maps, and printing.",
    ),
    QualityPreset.STANDARD.value: format_tooltip(
        "Standard Quality (Balanced)",
        "Balances sharp readable text with substantially smaller PDF file sizes for everyday reading.",
        details=[
            "Resolution caps: Up to 240 DPI for 1-bit text masks, 200 DPI for full-page photos, and 100 DPI for MRC backgrounds.",
            "Continuous-tone encoding: JPEG (Q=74) or compact JPEG 2000 wavelets.",
            "Best for: Everyday desktop, laptop, and tablet reading.",
        ],
        note="A reliable all-purpose preset when Match Source or High produces oversized PDFs.",
    ),
    QualityPreset.COMPACT.value: format_tooltip(
        "Compact (Smaller File)",
        "Significantly reduces PDF size by downsampling backgrounds/photos and applying light paper cleanup.",
        details=[
            "Resolution caps: Up to 160–220 DPI for 1-bit masks, 130 DPI for photos, and 72 DPI for MRC backgrounds.",
            "Cleanup: Enables subtle paper whitening to reduce background noise and improve compression.",
            "Best for: Email attachments, cloud syncing, and mobile storage savings.",
        ],
        note="Text remains readable while continuous-tone backgrounds are compressed more aggressively.",
    ),
    QualityPreset.ULTRA_COMPACT.value: format_tooltip(
        "Ultra Compact (Maximum Compression)",
        "Targets the smallest practical PDF archive size using aggressive background scaling, cleanup, and high-ratio bitonal encoding.",
        details=[
            "Resolution caps: ~130–165 DPI masks, ~100 DPI full-page images, and ~50 DPI MRC backgrounds.",
            "Scan cleanup: Strong paper whitening and adaptive 1-bit cleanup on text-only wavelet scans.",
            "Codecs: Leverages JBIG2 symbol dictionaries (when installed) and compact JPX/JPEG streams.",
        ],
        note="Use Output Preview to verify fine print and illustrations before batch-converting.",
    ),
    QualityPreset.CUSTOM.value: format_tooltip(
        "Custom Quality (Profile / Customize…)",
        "Uses your custom resolution, codec, color mode, binarization, and cleanup parameters configured in Customize… or via a saved profile.",
        details=[
            "Base behavior: Falls back to Standard defaults for any parameter left at 'Preset / Auto'.",
            "Overrides: Honors custom DPI targets, layer DPI caps, JPEG quality, JP2 ratio, and B&W settings.",
        ],
        note="Click 'Customize...' to inspect or fine-tune every compression and layout setting.",
    ),
}

# ---------------------------------------------------------------------------
# Color Modes & Binarization
# ---------------------------------------------------------------------------

COLOR_MODE_TOOLTIPS: Dict[str, str] = {
    ColorMode.AUTO.value: format_tooltip(
        "Auto (Match Source Color)",
        "Automatically matches each DjVu page's native color space and layer structure.",
        details=[
            "Pure 1-bit JB2 pages: Exported as crisp 1-bit black & white.",
            "Grayscale / Color / MRC pages: Preserved as grayscale, RGB, or 3-layer MRC.",
        ],
        note="Recommended default for mixed books containing both B&W text pages and color plates.",
    ),
    ColorMode.COLOR.value: format_tooltip(
        "Force Color (24-bit RGB)",
        "Renders every page in full 24-bit RGB color space, even if a page appears grayscale or monochrome.",
        details=[
            "Use when: Preserving subtle warm paper tints, faint highlighter marks, or uniform RGB streams.",
            "Trade-off: Produces noticeably larger files than Auto or Grayscale on monochrome scans.",
        ],
    ),
    ColorMode.GRAYSCALE.value: format_tooltip(
        "Force Grayscale (8-bit)",
        "Converts all color pages and MRC backgrounds into clean 8-bit grayscale tones.",
        details=[
            "File size: Typically 30–35% smaller than color on continuous-tone scans.",
            "Visuals: Removes yellowing and color casts while preserving smooth shading in illustrations and photos.",
        ],
        note="Great middle ground for textbooks and scanned articles with black-and-white photos or figures.",
    ),
    ColorMode.BW_1BIT.value: format_tooltip(
        "Force Black & White (1-bit Bitonal)",
        "Converts every page into pure 1-bit black-and-white pixels (1 bit per pixel) using the selected B&W Binarization method.",
        details=[
            "File size: Massive reduction via lossless CCITT Group 4 or JBIG2 compression.",
            "Clarity: Produces razor-sharp high-contrast text ideal for e-ink readers and laser printing.",
            "Caution: Photographic halftones lose smooth gradients unless Smart Hybrid or Dithering is selected.",
        ],
        note="Pair with Adaptive Local binarization and Despeckle for yellowed or shadowed book scans.",
    ),
}

BINARIZE_METHOD_TOOLTIPS: Dict[str, str] = {
    BinarizeMethod.ADAPTIVE.value: format_tooltip(
        "Adaptive Local Thresholding",
        "Computes a local brightness threshold across neighborhoods of each page rather than one global cutoff.",
        details=[
            "Best for: Aged, yellowed, unevenly lit, or spine-shadowed book scans.",
            "Tuning: Adjust 'Adaptive Sensitivity' to control how aggressively faint ink vs. paper bleed-through is kept.",
        ],
        note="Recommended default when converting scanned books to crisp 1-bit B&W.",
    ),
    BinarizeMethod.OTSU.value: format_tooltip(
        "Otsu Automatic Global Threshold",
        "Analyzes the page's brightness histogram to automatically choose a single optimal black/white cutoff per page.",
        details=[
            "Best for: Clean, evenly illuminated flatbed scans with consistent white paper and dark ink.",
            "Limitation: Can darken page edges if heavy spine shadows or coffee stains are present.",
        ],
    ),
    BinarizeMethod.FIXED.value: format_tooltip(
        "Fixed Manual Threshold",
        "Applies the exact brightness cutoff (30–235) chosen on the 'Fixed Threshold' slider uniformly to every pixel.",
        details=[
            "Lower values (e.g. 90–130): Whiter background, thinner strokes; drops faint bleed-through.",
            "Higher values (e.g. 170–210): Darker, bolder strokes; rescues very faded pencil or light print.",
        ],
        note="Use Output Preview to dial in the exact cutoff on a representative page.",
    ),
    BinarizeMethod.DITHER.value: format_tooltip(
        "Floyd–Steinberg Error-Diffusion Dithering",
        "Simulates grayscale shading in 1-bit black & white using fine dot patterns.",
        details=[
            "Best for: Illustrated books, engravings, or photographs that must remain strictly 1-bit B&W.",
            "Trade-off: Dither dots compress roughly 2–2.5× larger in CCITT G4 / JBIG2 than clean text.",
        ],
    ),
    BinarizeMethod.SMART_HYBRID.value: format_tooltip(
        "Smart Hybrid (1-bit Text, Tonal Photos)",
        "Automatically detects each page's visual content: binarizes text-only pages to ultra-small 1-bit B&W while keeping illustrated or photo-heavy pages tonal.",
        details=[
            "Text pages: Converted with Adaptive Local 1-bit binarization for razor-sharp letters and tiny size.",
            "Photo / diagram pages: Kept as grayscale/color so photographs and shaded charts stay intact.",
        ],
        note="Ideal for books that mix hundreds of text pages with occasional photographic plates.",
    ),
}

# ---------------------------------------------------------------------------
# MRC Layer Modes & Paper Whitening
# ---------------------------------------------------------------------------

MRC_MODE_TOOLTIPS: Dict[str, str] = {
    MrcMode.PRESERVE.value: format_tooltip(
        "Reconstruct 3-Layer MRC (Recommended)",
        "Preserves DjVu's Mixed Raster Content architecture inside PDF by separating the crisp high-DPI 1-bit text mask from a smoothly compressed lower-DPI background/foreground layer.",
        details=[
            "Sharpness: Text stays crisp at native mask DPI (e.g. 300–600 DPI).",
            "Size: Background color/paper texture is downsampled and heavily compressed, mimicking DjVu's efficiency.",
        ],
        note="Applies to compound DjVu pages containing JB2 + IW44/JPEG layers when outputting PDF.",
    ),
    MrcMode.MASK_ONLY.value: format_tooltip(
        "Extract 1-Bit Text Mask Only (Drop Background)",
        "Exports ONLY the sharp 1-bit JB2 foreground mask from compound MRC DjVu pages and discards the background paper layer.",
        details=[
            "Result: Pure white background with spotless black text and ultra-small file size.",
            "Caution: Any illustrations, photos, or watermarks stored solely in the DjVu background layer will be omitted.",
        ],
        note="Preview a few pages in Output Preview first to confirm important figures are not in the background layer.",
    ),
    MrcMode.FLATTEN.value: format_tooltip(
        "Flatten to Single Image Layer",
        "Composites DjVu's foreground, mask, and background into one unified raster image per PDF page.",
        details=[
            "Compatibility: Avoids PDF stencil/image masks for maximum compatibility with very basic or quirky PDF viewers.",
            "Trade-off: Larger PDF files and softer text edges at lower DPIs compared to 3-layer MRC.",
        ],
    ),
}

PAPER_WHITENING_TOOLTIPS: Dict[str, str] = {
    "auto": format_tooltip(
        "Auto (Follow Quality Preset)",
        "Automatically chooses paper whitening based on the selected Quality Preset.",
        details=[
            "Match source / High / Standard: Keeps original paper tone intact.",
            "Compact / Ultra Compact: Applies whitening to brighten aged paper and shrink file size.",
        ],
    ),
    "off": format_tooltip(
        "Off (Keep Raw Paper Tone)",
        "Leaves the scanned page background completely unaltered without brightening highlights.",
        details=[
            "Best for: Archival fidelity, color plates, parchment/cream paper preservation, and PDF/A-2b archives.",
        ],
    ),
    "subtle": format_tooltip(
        "Subtle (Light Paper Bleaching)",
        "Gently pushes near-white light gray/cream paper tones to pure white while preserving faint shading and illustrations.",
        details=[
            "Benefit: Cleaner visual appearance and better JPEG/JP2 compression with minimal risk to delicate artwork.",
        ],
    ),
    "strong": format_tooltip(
        "Strong (Remove Aged / Show-Through Background)",
        "Aggressively whitens yellowed paper, scanner gray cast, and faint reverse-side bleed-through.",
        details=[
            "Benefit: Dramatically cleans aged scans and reduces background entropy for much smaller files.",
            "Caution: May wash out very light pastel highlights or faint pencil annotations.",
        ],
    ),
}

# ---------------------------------------------------------------------------
# Resolution, Codecs & Chroma Subsampling
# ---------------------------------------------------------------------------

RESOLUTION_MODE_TOOLTIPS: Dict[str, str] = {
    ResolutionMode.AUTO.value: format_tooltip(
        "Auto (Use Preset & Max Caps)",
        "Uses each page's native DjVu resolution constrained by the active Quality Preset and any optional Mask/Background Max DPI caps.",
        details=[
            "Behavior: Never artificially upscales pages; only downsamples when a page exceeds the preset or custom cap.",
        ],
    ),
    ResolutionMode.TARGET_DPI.value: format_tooltip(
        "Target DPI (Exact Resolution)",
        "Renders every page to an exact target dots-per-inch resolution (36–1200 DPI) while preserving physical page size.",
        details=[
            "Overrides: Replaces automatic preset resolution caps and the Mask/Background Max caps below.",
            "Tip: 150–200 DPI is compact for screens; 300 DPI is standard for crisp reading & printing; 400–600 DPI preserves tiny footnotes.",
        ],
    ),
    ResolutionMode.SCALE_PERCENT.value: format_tooltip(
        "Scale % of Source Resolution",
        "Scales each page's pixel dimensions proportionally (10%–400%) relative to its original DjVu resolution.",
        details=[
            "Example: 50% converts a 600 DPI scan to 300 DPI and a 300 DPI scan to 150 DPI proportionally.",
            "Overrides: Replaces automatic preset caps and the Mask/Background Max caps below.",
        ],
    ),
}

CONTINUOUS_CODEC_TOOLTIPS: Dict[str, str] = {
    ContinuousCodec.AUTO.value: format_tooltip(
        "Auto (Smallest of JPEG / JPEG 2000)",
        "Encodes continuous-tone images and MRC backgrounds with the most compact allowed PDF filter per page.",
        details=[
            "When JPX is enabled (PDF 1.5+ / PDF/A-2b): Compares JPEG and JPEG 2000 and keeps whichever stream is smaller.",
            "When Legacy PDF 1.4 is selected: Automatically uses universal JPEG (DCTDecode).",
        ],
    ),
    ContinuousCodec.JPEG.value: format_tooltip(
        "JPEG Only (DCTDecode — Universal)",
        "Always encodes continuous-tone layers using standard baseline JPEG compression.",
        details=[
            "Compatibility: Supported by every PDF viewer, browser, printer, and e-reader ever made.",
            "Speed: Fastest encoding and decoding speed.",
        ],
    ),
    ContinuousCodec.JPEG2000.value: format_tooltip(
        "JPEG 2000 (JPXDecode — Wavelet)",
        "Uses modern wavelet compression (similar to DjVu's IW44) for continuous-tone images and MRC backgrounds.",
        details=[
            "Efficiency: Often 20–40% smaller than JPEG at matching visual quality, with smoother gradients and fewer block artifacts.",
            "Compatibility: Requires PDF 1.5+ or PDF/A-2b (automatically falls back to JPEG if Legacy PDF 1.4 is chosen).",
        ],
    ),
    ContinuousCodec.LOSSLESS.value: format_tooltip(
        "Lossless (FlateDecode — Zero Artifacts)",
        "Stores continuous-tone pages using mathematically lossless zlib/Flate compression with zero JPEG/JP2 artifacts.",
        details=[
            "Best for: Line art, circuit schematics, sharp color plots, CAD drawings, and pixel-exact archival master copies.",
            "Trade-off: Significantly larger file sizes (~3× larger) than JPEG or JPEG 2000.",
        ],
    ),
}

JPEG_SUBSAMPLING_TOOLTIPS: Dict[str, str] = {
    "auto": format_tooltip(
        "Auto Chroma Subsampling",
        "Automatically selects 4:4:4 (full chroma resolution) when JPEG Quality is 90 or higher, and compact 4:2:0 below 90.",
        note="Recommended default balancing color sharpness with compact file sizes.",
    ),
    "4:2:0": format_tooltip(
        "4:2:0 Chroma Subsampling (Smaller)",
        "Subsamples color channels at half horizontal and vertical resolution while keeping full luminance sharpness.",
        details=[
            "Best for: Photographs and smooth scanned backgrounds where smaller size is preferred.",
            "Trade-off: Slight color softening around crisp red/blue colored text or thin colored diagram lines.",
        ],
    ),
    "4:4:4": format_tooltip(
        "4:4:4 Chroma Subsampling (Sharpest Color)",
        "Preserves full color resolution for every pixel with zero chroma subsampling.",
        details=[
            "Best for: Colored text, syntax-highlighted code, maps, scientific charts, and archival PDF/A-2b scans.",
            "Trade-off: Modestly larger JPEG streams (~10–20% bigger than 4:2:0).",
        ],
    ),
}

BITONAL_CODEC_TOOLTIPS: Dict[str, str] = {
    BitonalCodec.AUTO.value: format_tooltip(
        "Auto (JBIG2 when available, else CCITT G4)",
        "Automatically uses JBIG2 when the optional jbig2enc binary is installed (staying strictly lossless in Match Source), and falls back to built-in lossless CCITT Group 4 otherwise.",
        note="Recommended for best compression with zero configuration.",
    ),
    BitonalCodec.CCITT_G4.value: format_tooltip(
        "CCITT Group 4 (Lossless, Universal)",
        "Always uses built-in, mathematically lossless CCITT Fax Group 4 bitonal compression.",
        details=[
            "Compatibility: Universally supported by every PDF reader, PDF 1.4, and archival PDF/A-2b.",
            "Fidelity: 100% pixel-exact reproduction with zero risk of character substitution.",
        ],
    ),
    BitonalCodec.JBIG2_LOSSLESS.value: format_tooltip(
        "JBIG2 Lossless (Requires jbig2enc)",
        "Encodes 1-bit pages using mathematically lossless JBIG2 compression without lossy symbol substitution.",
        details=[
            "Compression: Typically 25–35% smaller than CCITT Group 4 while remaining 100% bit-exact.",
            "Fallback: Uses CCITT Group 4 automatically if jbig2enc is not installed or Legacy PDF 1.4 is chosen.",
        ],
    ),
    BitonalCodec.JBIG2_LOSSY.value: format_tooltip(
        "JBIG2 Symbol Dictionary (Smallest, Lossy)",
        "Builds shared cross-page symbol dictionaries (like DjVu's JB2) to achieve the smallest possible 1-bit PDFs.",
        details=[
            "Compression: Often 50–65% smaller than CCITT Group 4 on multi-page books.",
            "Caution: Very low similarity thresholds can occasionally substitute similar-looking digits (e.g. '6' vs '8'); keep threshold ≥ 0.90 for technical/financial documents.",
        ],
        note="Requires jbig2enc and PDF 1.5+ / PDF/A-2b.",
    ),
}

# ---------------------------------------------------------------------------
# Page Size, Spread Split, Output Split
# ---------------------------------------------------------------------------

PAGE_SIZE_TOOLTIPS: Dict[str, str] = {
    PageSizeMode.NATIVE.value: format_tooltip(
        "Match Source Physical Dimensions",
        "Preserves each DjVu page's true physical width and height (calculated from source pixels ÷ DPI).",
        details=[
            "Best for: Faithful book geometry, mixed plate sizes, and zero margin padding or rescaling.",
        ],
    ),
    PageSizeMode.LETTER.value: format_tooltip(
        "US Letter (8.5 × 11 in / 216 × 279 mm)",
        "Scales and centers every page proportionally to fit standard US Letter paper without distortion.",
        details=[
            "OCR alignment: Hidden searchable text coordinates are transformed automatically so text selection stays accurate.",
        ],
    ),
    PageSizeMode.A4.value: format_tooltip(
        "ISO A4 (210 × 297 mm / 8.27 × 11.69 in)",
        "Scales and centers every page proportionally to fit international standard A4 paper without distortion.",
        details=[
            "OCR alignment: Searchable text bounding boxes stay aligned after fitting.",
        ],
    ),
    PageSizeMode.LEGAL.value: format_tooltip(
        "US Legal (8.5 × 14 in / 216 × 356 mm)",
        "Scales and centers every page proportionally to fit US Legal sheets.",
    ),
    PageSizeMode.TRADE_6X9.value: format_tooltip(
        "6 × 9 in Trade Book (152 × 229 mm)",
        "Fits every page cleanly onto standard 6×9-inch paperback/monograph trim dimensions.",
        details=[
            "Best for: E-readers, tablets, and print-on-demand trade book layouts.",
        ],
    ),
    PageSizeMode.CUSTOM.value: format_tooltip(
        "Custom Page Size (mm)",
        "Fits and centers every page onto your exact custom width and height in millimeters.",
        note="Configure Custom W and Custom H (50–1000 mm) in Page Layout & Split.",
    ),
    "open_custom_pagesize": format_tooltip(
        "Configure Custom Page Size…",
        "Opens Customize → Page Layout & Split so you can enter exact millimeter dimensions, margins, cropping, and deskew options.",
    ),
}

SPREAD_SPLIT_TOOLTIPS: Dict[str, str] = {
    SpreadSplitMode.NONE.value: format_tooltip(
        "Keep Pages As-Is",
        "Does not split wide/landscape pages; each source DjVu page becomes one output page.",
    ),
    SpreadSplitMode.AUTO_LTR.value: format_tooltip(
        "Auto-Split Wide Spreads (Left → Right)",
        "Automatically detects 2-page landscape book spreads (significantly wider than tall) and splits them down the center gutter into Left page first, then Right page.",
        details=[
            "Best for: Western / Left-to-Right books scanned two facing pages at a time.",
            "Normal portrait pages: Left untouched.",
        ],
    ),
    SpreadSplitMode.AUTO_RTL.value: format_tooltip(
        "Auto-Split Wide Spreads (Right → Left)",
        "Automatically detects 2-page landscape spreads and splits them into Right page first, then Left page.",
        details=[
            "Best for: Manga, Arabic, Hebrew, and traditional vertical East Asian Right-to-Left books.",
            "Normal portrait pages: Left untouched.",
        ],
    ),
}

SPLIT_MODE_TOOLTIPS: Dict[str, str] = {
    SplitMode.NONE.value: format_tooltip(
        "Single Output File",
        "Writes the entire converted document into a single PDF file (default).",
    ),
    SplitMode.EVERY_N_PAGES.value: format_tooltip(
        "Split Every N Pages",
        "Divides large books into sequential numbered PDF volumes, each containing up to N pages (configured in 'Pages per File').",
        details=[
            "Bookmarks: Automatically filtered and remapped to each part's local page numbers.",
        ],
    ),
    SplitMode.MAX_SIZE_MB.value: format_tooltip(
        "Split by Max File Size (MB)",
        "Automatically starts a new PDF part whenever adding more pages would exceed the configured 'Max Size per File' megabyte ceiling.",
        details=[
            "Best for: Staying under strict email, LMS, or upload size limits (e.g. 25 MB per part) without lowering image quality.",
        ],
    ),
    SplitMode.TOP_BOOKMARKS.value: format_tooltip(
        "Split by Top-Level Bookmarks (Chapters)",
        "Splits the output PDF into one file per top-level chapter bookmark embedded in the source DjVu.",
        details=[
            "Fallback: If a DjVu file has no embedded bookmarks, exports a single complete PDF.",
        ],
    ),
}

# ---------------------------------------------------------------------------
# PDF Standards, Initial View, Output Formats
# ---------------------------------------------------------------------------

PDF_COMPAT_TOOLTIPS: Dict[str, str] = {
    PdfCompatibility.MODERN_1_5.value: format_tooltip(
        "Modern Compact (PDF 1.5+ Object Streams)",
        "Produces compact modern PDFs using compressed cross-reference & object streams, JPEG 2000, JBIG2, and 3-layer MRC.",
        details=[
            "Compatibility: Supported by all modern PDF readers, web browsers, macOS Preview, Adobe Acrobat, and mobile apps.",
            "Size: Smallest PDF structural overhead.",
        ],
    ),
    PdfCompatibility.LEGACY_1_4.value: format_tooltip(
        "Legacy Compatible (PDF 1.4 — Universal)",
        "Disables PDF 1.5+ object streams, JPEG 2000, and JBIG2—restricting streams to universally decoded JPEG and CCITT Group 4.",
        details=[
            "Best for: Older hardware e-readers, legacy industrial printers, and older PDF processing pipelines.",
            "Trade-off: Slightly larger file sizes than Modern PDF 1.5+.",
        ],
    ),
    PdfCompatibility.PDFA_2B.value: format_tooltip(
        "Archival (PDF/A-2b ISO 19005-2)",
        "Generates long-term archival PDF/A-2b documents with an embedded sRGB ICC OutputIntent, compliant XMP metadata, and self-contained streams.",
        details=[
            "Standards compliance: Automatically disables PDF encryption (prohibited by the PDF/A specification).",
            "Best for: Libraries, universities, legal records, and long-term digital preservation.",
        ],
    ),
}

INITIAL_LAYOUT_TOOLTIPS: Dict[str, str] = {
    InitialPageLayout.DEFAULT.value: format_tooltip(
        "Viewer Default Layout",
        "Does not force a page layout; lets the user's PDF reader apply its own preferred reading layout.",
    ),
    InitialPageLayout.SINGLE_PAGE.value: format_tooltip(
        "Single Page",
        "Instructs PDF viewers to display one page at a time without continuous vertical scrolling.",
    ),
    InitialPageLayout.ONE_COLUMN.value: format_tooltip(
        "Continuous Scroll (One Column)",
        "Instructs PDF viewers to display pages in a smooth, single-column continuous vertical scroll.",
    ),
    InitialPageLayout.TWO_PAGE_LEFT.value: format_tooltip(
        "Two-Page Spread (Odd Left)",
        "Displays two pages side-by-side with odd-numbered pages (1, 3, 5…) on the left.",
    ),
    InitialPageLayout.TWO_PAGE_RIGHT.value: format_tooltip(
        "Two-Page Book Spread (Cover Right)",
        "Displays page 1 alone as a cover on the right, then pairs facing pages (2–3, 4–5…) like a physical open book.",
    ),
}

INITIAL_MODE_TOOLTIPS: Dict[str, str] = {
    InitialPageMode.DEFAULT.value: format_tooltip(
        "Viewer Default Side Panel",
        "Lets the PDF reader decide whether to show or hide navigation side panels when opening the file.",
    ),
    InitialPageMode.USE_OUTLINES.value: format_tooltip(
        "Open Bookmarks Panel",
        "Automatically opens the Table of Contents / Bookmarks sidebar when the PDF is opened in a reader.",
        note="Great for reference books and textbooks with embedded DjVu bookmarks.",
    ),
    InitialPageMode.USE_THUMBS.value: format_tooltip(
        "Open Page Thumbnails Panel",
        "Automatically displays the page thumbnail sidebar on open for fast visual browsing.",
    ),
    InitialPageMode.FULL_SCREEN.value: format_tooltip(
        "Full Screen Mode",
        "Requests PDF viewers to open the document directly in distraction-free full-screen presentation mode.",
    ),
}

OUTPUT_FORMAT_TOOLTIPS: Dict[str, str] = {
    OutputFormat.PDF.value: format_tooltip(
        "PDF Document (.pdf)",
        "Standard multi-page PDF supporting 3-layer MRC, lossless CCITT G4 / JBIG2, JPEG/JP2, clickable bookmarks, searchable hidden OCR text, page labels, and optional encryption.",
        note="Default and most versatile format for reading, searching, printing, and archiving.",
    ),
    OutputFormat.TIFF.value: format_tooltip(
        "Multi-Page TIFF (.tif)",
        "Exports all selected pages into a single archival multi-page TIFF raster container.",
        details=[
            "Compression: Supports lossless CCITT Group 4 (1-bit), LZW (lossless tonal), or JPEG-in-TIFF.",
            "Note: TIFF does not store PDF bookmarks or hidden OCR text layers.",
        ],
    ),
    OutputFormat.CBZ.value: format_tooltip(
        "CBZ Image Archive (.cbz)",
        "Exports numbered page images packaged inside a standard ZIP comic/ebook archive (.cbz).",
        details=[
            "Image formats: Choose JPEG, lossless PNG, or compact WebP in Format & Naming.",
            "Best for: Comic readers, manga apps, and tablet image gallery viewers.",
        ],
    ),
    OutputFormat.TXT.value: format_tooltip(
        "Extracted Plain Text (.txt)",
        "Extracts the embedded DjVu hidden OCR text layer (TXTz/TXTa) cleanly into a UTF-8 plain text file without rendering page images.",
        details=[
            "Speed & size: Extremely fast and tiny (~2 KB per text page).",
            "Requirement: Source DjVu must contain an embedded OCR text layer.",
        ],
    ),
}

TIFF_COMP_TOOLTIPS: Dict[str, str] = {
    "auto": format_tooltip(
        "Auto TIFF Compression",
        "Automatically uses lossless CCITT Group 4 for 1-bit B&W pages and lossless LZW for grayscale/color pages.",
    ),
    "group4": format_tooltip(
        "CCITT Group 4 (1-bit Lossless)",
        "Forces 1-bit Fax Group 4 lossless compression across TIFF pages for ultra-compact monochrome archives.",
    ),
    "lzw": format_tooltip(
        "LZW (Lossless Grayscale / Color)",
        "Applies mathematically lossless LZW compression to preserve exact pixel tones without JPEG artifacts.",
    ),
    "jpeg": format_tooltip(
        "JPEG-in-TIFF (Compact Tonal)",
        "Embeds JPEG-compressed raster strips inside the TIFF container to significantly reduce color/grayscale TIFF size.",
    ),
}

CBZ_FMT_TOOLTIPS: Dict[str, str] = {
    "jpeg": format_tooltip(
        "JPEG (.jpg)",
        "Universal, fast, compact lossy image format supported by virtually every CBZ comic reader.",
    ),
    "png": format_tooltip(
        "PNG (.png — Lossless)",
        "Mathematically lossless image compression for pixel-perfect line art and schematics (larger archive size).",
    ),
    "webp": format_tooltip(
        "WebP (.webp — Compact)",
        "Modern image codec that typically produces 25–35% smaller CBZ archives than JPEG at comparable visual quality.",
    ),
}

CONFLICT_POLICY_TOOLTIPS: Dict[str, str] = {
    ConflictPolicy.RENAME.value: format_tooltip(
        "Auto-Rename New File (Recommended)",
        "Never overwrites an existing output file. If 'book.pdf' already exists, saves the new output as 'book (1).pdf', 'book (2).pdf', etc.",
        note="Safest option to prevent accidental data loss when re-running conversions with different profiles.",
    ),
    ConflictPolicy.OVERWRITE.value: format_tooltip(
        "Overwrite Existing PDF File",
        "Replaces any existing output file with the same filename in the destination folder.",
        note="Useful when iterating on quality/cleanup settings and wanting the newest result at the exact same filename.",
    ),
    ConflictPolicy.SKIP.value: format_tooltip(
        "Skip File If Target Already Exists",
        "Leaves existing output files untouched and marks matching queue items as 'Skipped'.",
        note="Handy for resuming large folders where most files were already converted.",
    ),
}

QUICK_DPI_TOOLTIPS: Dict[str, str] = {
    "auto": format_tooltip(
        "Auto (Preset / Layer Caps)",
        "Uses the active Quality Preset's built-in resolution rules and any custom Mask/Background Max DPI caps configured in Customize….",
        note="Recommended unless you want to enforce a uniform DPI across every page.",
    ),
    "dpi:150": format_tooltip(
        "150 DPI Target",
        "Renders pages at 150 dots per inch—compact files optimized for phone/tablet screens and fast web sharing.",
    ),
    "dpi:200": format_tooltip(
        "200 DPI Target",
        "Renders pages at 200 dots per inch—good balance of clean readability and reduced file size.",
    ),
    "dpi:300": format_tooltip(
        "300 DPI Target",
        "Renders pages at 300 dots per inch—standard print-grade clarity for crisp books, formulas, and footnotes.",
    ),
    "dpi:400": format_tooltip(
        "400 DPI Target",
        "Renders pages at 400 dots per inch—high detail for dense typography, fine scientific diagrams, and tiny subscripts.",
    ),
    "dpi:600": format_tooltip(
        "600 DPI Target",
        "Renders pages at 600 dots per inch—archival-grade ultra-sharp resolution for high-DPI bitonal scans and technical plates.",
        note="Produces noticeably larger files on continuous-tone color/grayscale scans.",
    ),
    "open_customize": format_tooltip(
        "More DPI & Scale Options…",
        "Opens Customize → Compression & Codecs to set any custom Target DPI (36–1200), Scale % (10%–400%), or separate Text Mask vs. Background DPI caps.",
    ),
}

FILENAME_TOKEN_TOOLTIPS: Dict[str, str] = {
    "{name}": format_tooltip(
        "Insert {name} Token",
        "Inserts the original DjVu filename stem (without the .djvu extension).",
        details=["Example: 'Linear_Algebra.djvu' → 'Linear_Algebra'"],
    ),
    "{profile}": format_tooltip(
        "Insert {profile} Token",
        "Inserts the active Output Profile name (sanitized for Windows filenames).",
        details=["Example: 'Crisp_Black_&_White_(E-Ink)'"],
    ),
    "{quality}": format_tooltip(
        "Insert {quality} Token",
        "Inserts the active quality preset identifier (e.g. 'match_source', 'high', 'standard', 'compact').",
    ),
    "{color}": format_tooltip(
        "Insert {color} Token",
        "Inserts the active color mode identifier ('auto', 'color', 'grayscale', or 'bw_1bit').",
    ),
    "{dpi}": format_tooltip(
        "Insert {dpi} Token",
        "Inserts the effective target/cap DPI number (e.g. '300', '200').",
    ),
    "{date}": format_tooltip(
        "Insert {date} Token",
        "Inserts today's conversion date in ISO format (YYYY-MM-DD).",
        details=["Example: '2026-12-08'"],
    ),
}


def describe_profile_tooltip(profile: OutputProfile) -> str:
    """Build a detailed hover tooltip describing a built-in or custom OutputProfile."""
    badge = "Built-in Default Profile" if profile.id == DEFAULT_PROFILE_ID else (
        "Built-in Profile" if profile.is_builtin else "Custom User Profile"
    )
    tags = profile.short_summary_tags()
    details = [
        f"Type: {badge}",
        f"Format & Quality: {profile.output_format.label}  •  {profile.quality.label}",
        f"Color & Layers: {profile.color_mode.label}  •  {profile.mrc_mode.label}",
        f"Preservation: Bookmarks {'On' if profile.preserve_bookmarks else 'Off'}  •  Searchable Text {'On' if profile.preserve_text else 'Off'}",
    ]
    if tags:
        details.append(f"Active Overrides: {', '.join(tags[:8])}")
    return format_tooltip(
        profile.name,
        profile.description or "Applies this saved combination of format, color, compression, layout, and PDF settings in bulk.",
        details=details,
        note="Selecting a profile switches all conversion options at once without modifying saved presets.",
    )


def describe_dynamic_dpi_tooltip(data_key: str) -> str:
    """Return a detailed tooltip for any Quick DPI dropdown key (including dynamic values)."""
    if data_key in QUICK_DPI_TOOLTIPS:
        return QUICK_DPI_TOOLTIPS[data_key]
    if data_key.startswith("dpi:"):
        val = data_key.split(":", 1)[1]
        return format_tooltip(
            f"{val} DPI Target",
            f"Renders every page at an exact target resolution of {val} dots per inch while keeping physical page size intact.",
        )
    if data_key.startswith("scale:"):
        pct = data_key.split(":", 1)[1]
        return format_tooltip(
            f"Scale {pct}% of Source Resolution",
            f"Scales each page's native pixel resolution to {pct}% of the original DjVu scan resolution.",
        )
    if data_key == "profile_layer_dpi":
        return format_tooltip(
            "Custom Layer DPI Caps",
            "Uses the separate Text/1-bit Mask Max DPI and Photo/Background Max DPI caps defined in the active profile.",
            note="Open Customize → Compression & Codecs to adjust individual layer DPI caps.",
        )
    return QUICK_DPI_TOOLTIPS["auto"]
