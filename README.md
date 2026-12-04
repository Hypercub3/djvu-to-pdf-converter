# DjVu to PDF Converter

A Windows desktop batch utility for converting `.djvu` and `.djv` documents to highly compressed PDFs while inspecting and preserving embedded navigation bookmarks and searchable OCR text layers.

## Key Features

- **Batch Queue & Live Progress**: Add individual files, scan folders recursively, or drag-and-drop `.djvu`/`.djv` files onto the window. View per-file page counts, dynamic estimated PDF sizes, inline progress bars, overall batch progress, active conversion throughput ETA, and **Pause / Resume / Stop** controls.
- **Per-File Inspector (`Selected File`)**:
  - **Pages**: Virtualized 4-column thumbnail grid (`Fit`) for fast browsing even on 1,000+ page books, plus single-page zoom modes (`Single Page`, `100%`, `150%`, `200%`).
  - **Bookmarks**: Expandable tree view of embedded `NAVM` outlines with instant filtering and click-to-jump page navigation.
  - **Text**: Per-page preview of embedded `TXTz`/`TXTa` searchable text layers with coverage stats and on-page keyword highlighting.
- **Preservation Controls**:
  - **Preserve existing bookmarks**: Maps DjVu `NAVM` hierarchies (`#N` and component IDs) to verified PDF outlines (`TOC`).
  - **Preserve existing text / searchable content**: Extracts positioned DjVu word/line bounding boxes and writes an invisible (`render_mode=3`) searchable PDF text layer backed by a synthesized ~1 KB glyphless TrueType font covering full Unicode BMP without font bloat.
- **High-Ratio PDF Compression Architecture**:
  - **3-Layer MRC Reconstruction**: Separates compound DjVu pages (`Sjbz` + `BG44`/`FG44`/`FGbz`) into a sharp 1-bit `/ImageMask` stencil over a low-DPI continuous-tone background instead of flattening to a bulky full-page JPEG.
  - **JPEG 2000 (`JPXDecode`) & Progressive `4:2:0` JPEG**: Automatically selects whichever stream is smaller on wavelet/continuous-tone layers and converts near-grayscale scans to `DeviceGray`.
  - **Native `CCITTFaxDecode` Group 4 & Optional `jbig2enc` (`JBIG2Decode`)**: Encodes bitonal pages and downsampled masks as single-strip Group 4, and optionally upgrades them to multi-page shared symbol dictionaries (`/JBIG2Globals`) when `jbig2.exe` is available.
  - **Compressed PDF 1.5+ Object Streams (`use_objstms=1`)**: Compresses page dictionaries, bookmark trees, and font metadata.
- **Output Quality Presets & Transparent Fallback**:
  - **Match source (recommended)**: Preserves native pixel dimensions and lossless 1-bit Group 4 (or lossless JBIG2) encoding on compatible bitonal JB2 sources. Automatically falls back to **High** quality on IW44/MRC pages and records the fallback in **Results**.
  - **High / Standard / Compact / Ultra Compact / Custom**: Five built-in quality tiers plus a **Custom** tier driven by granular overrides.
- **Bulk Profiles & Output Format Customization (`Customize...`)**:
  - **10 Built-In Profiles + Unlimited Custom Profiles**: Switch all output settings in bulk from the main `Conversion Options` bar, restore factory settings anytime with the **`Default`** profile (**`Reset Default`**), or create, rename, delete, import, and export custom JSON profiles.
  - **Per-File Overrides**: Right-click any queued file to assign a file-specific profile, custom settings, or page range within the same batch.
  - **Live WYSIWYG Output Preview**: Toggle **`Output Preview`** in the `Selected File` inspector to inspect the real converted page image (B&W threshold, whitening, margins, compression) and exact encoded KB size before converting.
  - **Color & Scan Cleanup**: Auto, Force RGB, Force Grayscale (8-bit), or Force 1-bit Black & White (`Adaptive Local`, `Otsu`, `Fixed Threshold`, `Floyd–Steinberg Dither`, `Smart Hybrid`), MRC layer handling (`Reconstruct 3-Layer`, `Extract 1-Bit Mask Only`, `Flatten`), Paper Whitening (`Auto/Off/Subtle/Strong`), Contrast/Gamma, Despeckle, and Dark Mode Inversion.
  - **Granular Compression & Codecs**: Independent Text/Mask and Background/Photo max DPI caps, Continuous-tone codec (`Auto`, `JPEG`, `JPEG 2000`, `Lossless FlateDecode`), JPEG quality & chroma subsampling (`4:2:0`/`4:4:4`), JP2 rate, Bitonal codec (`Auto`, `CCITT G4`, `JBIG2 Lossless`, `JBIG2 Symbol Dictionary` + similarity threshold), and Target Max File Size (MB) auto-tuning.
  - **Page Geometry, Layout & Splitting**: Normalize pages to Letter/A4/Legal/6×9/Custom (mm) with uniform margins and auto-rotation, Auto-crop dark borders, Trim whitespace, Auto-deskew, Auto-split 2-page spreads (LTR/RTL) with aligned OCR text remapping, Page range filtering (`1-20, 25, 30-end, odd, even`), and Output PDF splitting (every N pages, max MB, or by top-level bookmark chapters).
  - **PDF Standards, Metadata & Security**: Modern PDF 1.5+, Legacy PDF 1.4, and Archival **PDF/A-2b** (XMP + embedded sRGB OutputIntent), optional `qpdf` Fast Web View linearization, initial viewer layout/panel mode, Roman front-matter page labels, custom/stripped metadata, and AES-256 password encryption with granular permissions.
  - **Alternative Output Formats & Naming**: Export as `.pdf`, Multi-Page `.tif` (G4/LZW/JPEG), `.cbz` image archive (JPEG/PNG/WebP), or extracted plain text (`.txt`), with filename token templates (`{name}`, `{profile}`, `{quality}`, `{color}`, `{dpi}`, `{date}`) and subfolder structure mirroring.
- **Verified Results & Summary**: Re-opens every generated PDF to verify page count, embedded text extraction, and PDF bookmarks, displaying pill badges (`Yes`, `None in source`, `Not requested`, `No`), active compression tags (`MRC`, `JPX`, `JBIG2`, `1-bit cleanup`), double-click PDF opening, CSV export, and a live completion summary banner.

## Requirements

1. **DjVuLibre** (`ddjvu`, `djvused`, `djvudump`) — auto-detected from `C:\Program Files (x86)\DjVuLibre`, `C:\Program Files\DjVuLibre`, or configurable in the **Settings** tab.
2. *(Optional)* **`jbig2enc`** (`jbig2.exe`) — auto-detected from `PATH`, `tools\jbig2.exe`, or configurable per profile in **Customize... → Compression & Codecs** for multi-page JBIG2 symbol compression.
3. **Python 3.10+** with packages in `requirements.txt`:
   ```powershell
   pip install -r requirements.txt
   ```

## Running the App

- Double-click **`Run DjVu to PDF Converter.bat`** or **`DjVu to PDF Converter.pyw`**, or run:
  ```powershell
  python main.py
  ```
