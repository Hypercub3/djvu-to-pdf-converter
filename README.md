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
  - **High**: Full native resolution with MRC layer preservation, JPX/JPEG (`Q=90`), and lossless bitonal masks.
  - **Standard**: Capped at 200 DPI (`Q=74`) with gentle paper whitening for balanced file size and clarity.
  - **Compact**: Capped at 130 DPI (`Q=52`) with paper whitening and genuine Group 4 / JBIG2 bitonal downsampling.
  - **Ultra Compact**: Aggressive MRC background scaling, adaptive local 1-bit binarization on text-only wavelet scans, paper whitening, and JBIG2/JPX compression for minimum archive size.
- **Verified Results & Summary**: Re-opens every generated PDF to verify page count, embedded text extraction, and PDF bookmarks, displaying pill badges (`Yes`, `None in source`, `Not requested`, `No`), active compression tags (`MRC`, `JPX`, `JBIG2`, `1-bit cleanup`), double-click PDF opening, CSV export, and a live completion summary banner.

## Requirements

1. **DjVuLibre** (`ddjvu`, `djvused`, `djvudump`) — auto-detected from `C:\Program Files (x86)\DjVuLibre`, `C:\Program Files\DjVuLibre`, or configurable in the **Settings** tab.
2. *(Optional)* **`jbig2enc`** (`jbig2.exe`) — auto-detected from `PATH`, `tools\jbig2.exe`, or configurable in **Settings** for multi-page JBIG2 symbol compression.
3. **Python 3.10+** with packages in `requirements.txt`:
   ```powershell
   pip install -r requirements.txt
   ```

## Running the App

- Double-click **`Run DjVu to PDF Converter.bat`** or **`DjVu to PDF Converter.pyw`**, or run:
  ```powershell
  python main.py
  ```
