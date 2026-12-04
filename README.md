# DjVu to PDF Converter

A Windows desktop batch utility for converting `.djvu` and `.djv` documents to PDF while inspecting and preserving embedded navigation bookmarks and searchable OCR text layers.

## Key Features

- **Batch Queue & Live Progress**: Add individual files, scan folders recursively, or drag-and-drop `.djvu`/`.djv` files onto the window. View per-file page counts, dynamic estimated PDF sizes, inline progress bars, overall batch progress, active conversion throughput ETA, and **Pause / Resume / Stop** controls.
- **Per-File Inspector (`Selected File`)**:
  - **Pages**: Virtualized 4-column thumbnail grid (`Fit`) for fast browsing even on 1,000+ page books, plus single-page zoom modes (`Single Page`, `100%`, `150%`, `200%`).
  - **Bookmarks**: Expandable tree view of embedded `NAVM` outlines with instant filtering and click-to-jump page navigation.
  - **Text**: Per-page preview of embedded `TXTz`/`TXTa` searchable text layers with coverage stats and on-page keyword highlighting.
- **Preservation Controls**:
  - **Preserve existing bookmarks**: Maps DjVu `NAVM` hierarchies (`#N` and component IDs) to verified PDF outlines (`TOC`).
  - **Preserve existing text / searchable content**: Extracts positioned DjVu word/line bounding boxes and writes an invisible (`render_mode=3`) searchable PDF text layer with automatic Unicode TrueType font subsetting when non-Latin glyphs are present.
- **Output Quality Presets & Transparent Fallback**:
  - **Match source (recommended)**: Preserves native pixel dimensions and lossless 1-bit CCITT Group 4 encoding on compatible bitonal JB2 sources. When a source uses DjVu IW44 wavelet or multi-layer MRC compression that PDF cannot store natively without re-encoding (or lacks valid DPI metadata), the converter automatically falls back to **High** quality and records the fallback in **Results**.
  - **High**: Full native resolution with high-fidelity DCT (`Q=92`) and lossless bitonal masks.
  - **Standard**: Capped at 200 DPI (`Q=75`) for balanced file size and visual clarity.
  - **Compact**: Capped at 130 DPI (`Q=50`) with 1-bit size-optimal thresholding for smaller archives.
- **Verified Results & Summary**: Re-opens every generated PDF to verify page count, embedded text extraction, and PDF bookmarks, displaying pill badges (`Yes`, `None in source`, `Not requested`, `No`), quality/fallback notes, double-click PDF opening, CSV export, and a live completion summary banner.

## Requirements

1. **DjVuLibre** (`ddjvu`, `djvused`, `djvudump`) — auto-detected from `C:\Program Files (x86)\DjVuLibre`, `C:\Program Files\DjVuLibre`, or configurable in the **Settings** tab.
2. **Python 3.10+** with packages in `requirements.txt`:
   ```powershell
   pip install -r requirements.txt
   ```

## Running the App

- Double-click **`Run DjVu to PDF Converter.bat`** or **`DjVu to PDF Converter.pyw`**, or run:
  ```powershell
  python main.py
  ```
