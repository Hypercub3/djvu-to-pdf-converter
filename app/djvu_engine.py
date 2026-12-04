"""DjVuLibre discovery, IFF layer inspection, preview rendering, and PDF conversion engine."""

from __future__ import annotations

import concurrent.futures
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image

from .models import (
    ConflictPolicy,
    ConversionOptions,
    ConversionResult,
    DjVuFileInfo,
    PageLayerInfo,
    PageTextData,
    PreservedState,
    QualityPreset,
)
from .sexpr import (
    Symbol,
    bookmarks_to_pymupdf_toc,
    parse_djvu_outline,
    parse_djvu_page_text,
    parse_sexpr_all,
)

CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

CANDIDATE_DJVULIBRE_DIRS = [
    r"C:\Program Files (x86)\DjVuLibre",
    r"C:\Program Files\DjVuLibre",
    r"C:\Program Files (x86)\DjVuZone\DjVuLibre",
    r"C:\Program Files\DjVuZone\DjVuLibre",
]

_RE_FORM_PAGE = re.compile(
    r"^\s*FORM:(DJVU|BM44|PM44)\s*\[(\d+)\](?:\s*\{([^}]*)\})?(?:\s*\[P(\d+)\])?",
    re.IGNORECASE,
)
_RE_CHUNK = re.compile(r"^\s*([A-Za-z0-9]{4})\s*\[(\d+)\]\s*(.*)$")
_RE_DIMENSIONS = re.compile(r"(\d+)x(\d+)")
_RE_DPI = re.compile(r"(\d+)\s*dpi", re.IGNORECASE)
_RE_SIZE_LINE = re.compile(r"width=(\d+)\s+height=(\d+)", re.IGNORECASE)


class ConversionCancelledError(Exception):
    """Raised when the user stops an active conversion."""


def find_djvulibre_dir(preferred_dir: str = "") -> Optional[Path]:
    """Locate a valid DjVuLibre installation directory containing ddjvu, djvused, and djvudump."""
    exe_suffix = ".exe" if os.name == "nt" else ""
    required = [f"ddjvu{exe_suffix}", f"djvused{exe_suffix}", f"djvudump{exe_suffix}"]

    def is_valid_dir(candidate: Path) -> bool:
        return candidate.is_dir() and all((candidate / tool).is_file() for tool in required)

    if preferred_dir:
        p = Path(preferred_dir)
        if is_valid_dir(p):
            return p

    for raw in CANDIDATE_DJVULIBRE_DIRS:
        p = Path(raw)
        if is_valid_dir(p):
            return p

    which_ddjvu = shutil.which("ddjvu")
    if which_ddjvu:
        parent = Path(which_ddjvu).resolve().parent
        if is_valid_dir(parent):
            return parent

    return None


def get_djvulibre_version(djvu_dir: Optional[Path]) -> str:
    """Return human-readable DjVuLibre version string if available."""
    if not djvu_dir:
        return "Not found"
    exe = djvu_dir / ("djvused.exe" if os.name == "nt" else "djvused")
    if not exe.is_file():
        return "Not found"
    try:
        proc = subprocess.run(
            [str(exe), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=CREATE_NO_WINDOW,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        for line in combined.splitlines():
            if "DjVuLibre" in line:
                m = re.search(r"(DjVuLibre[- ]?[0-9.]+)", line)
                if m:
                    return m.group(1)
        return "DjVuLibre (verified)"
    except Exception:
        return "Unavailable"


def _select_unicode_font_path() -> Optional[str]:
    """Pick an installed system TrueType font with broad Unicode coverage for invisible OCR text."""
    candidates = [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


class DjVuEngine:
    """Thread-safe wrapper around DjVuLibre CLI utilities and PyMuPDF PDF assembly."""

    def __init__(self, djvulibre_dir: str = "") -> None:
        self._preferred_dir = djvulibre_dir
        self._resolved_dir: Optional[Path] = find_djvulibre_dir(djvulibre_dir)

    def set_djvulibre_dir(self, djvulibre_dir: str) -> Optional[Path]:
        self._preferred_dir = djvulibre_dir
        self._resolved_dir = find_djvulibre_dir(djvulibre_dir)
        return self._resolved_dir

    @property
    def djvulibre_dir(self) -> Optional[Path]:
        if self._resolved_dir is None or not self._resolved_dir.is_dir():
            self._resolved_dir = find_djvulibre_dir(self._preferred_dir)
        return self._resolved_dir

    def is_available(self) -> bool:
        return self.djvulibre_dir is not None

    def _tool(self, name: str) -> str:
        d = self.djvulibre_dir
        if d is None:
            raise RuntimeError(
                "DjVuLibre utilities (ddjvu, djvused, djvudump) were not found. "
                "Please configure the DjVuLibre folder in Settings."
            )
        suffix = ".exe" if os.name == "nt" else ""
        return str(d / f"{name}{suffix}")

    def _run_bytes(self, cmd: List[str], timeout: float = 120.0) -> bytes:
        d = self.djvulibre_dir
        env = os.environ.copy()
        if d is not None:
            env["PATH"] = str(d) + os.pathsep + env.get("PATH", "")
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            env=env,
            creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or f"Command failed with code {proc.returncode}: {cmd[0]}")
        return proc.stdout

    def _run_text(self, cmd: List[str], timeout: float = 120.0) -> str:
        raw = self._run_bytes(cmd, timeout=timeout)
        return raw.decode("utf-8-sig", errors="replace")

    def inspect_file(self, djvu_path: Path) -> DjVuFileInfo:
        """
        Inspect a DjVu file's structure, per-page chunks/encodings, dimensions, DPI,
        bookmarks, searchable text presence, and whether 'Match source' is achievable.
        """
        path = Path(djvu_path)
        info = DjVuFileInfo(path=path)
        if not path.is_file():
            info.inspect_error = "File does not exist."
            info.can_match_source = False
            info.match_fallback_reason = "Source file is missing"
            return info

        info.file_size_bytes = path.stat().st_size

        try:
            dump_out = self._run_text([self._tool("djvudump"), str(path)], timeout=45.0)
        except Exception as exc:
            info.inspect_error = str(exc)
            info.can_match_source = False
            info.match_fallback_reason = "Could not inspect DjVu chunk structure"
            return info

        component_to_page: Dict[str, int] = {}
        pages: List[PageLayerInfo] = []
        current_page: Optional[PageLayerInfo] = None
        current_indent: int = -1
        in_djvm = False

        for line in dump_out.splitlines():
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            stripped = line.strip()

            if stripped.startswith("FORM:DJVM"):
                in_djvm = True
                info.is_bundled = True
                continue

            if current_page is not None and indent <= current_indent:
                pages.append(current_page)
                current_page = None
                current_indent = -1

            m_form = _RE_FORM_PAGE.match(line)
            if m_form:
                form_kind = m_form.group(1).upper()
                form_bytes = int(m_form.group(2))
                comp_name = (m_form.group(3) or "").strip()
                p_tag = m_form.group(4)

                # Inside FORM:DJVM, shared components (like Djbz dictionaries) have no [Pn] tag
                if in_djvm and p_tag is None and info.page_count == 0 and "shared" in comp_name.lower():
                    continue
                if in_djvm and p_tag is None:
                    # Shared resource form, not a page
                    continue

                p_num = int(p_tag) if p_tag else (len(pages) + 1)
                current_page = PageLayerInfo(
                    page_number=p_num,
                    component_id=comp_name,
                    raw_bytes=form_bytes,
                    has_iw44=(form_kind in ("BM44", "PM44")),
                )
                current_indent = indent
                if comp_name:
                    component_to_page[comp_name] = p_num
                    component_to_page[comp_name.lower()] = p_num
                continue

            m_chunk = _RE_CHUNK.match(line)
            if m_chunk:
                cid = m_chunk.group(1)
                cbytes = int(m_chunk.group(2))
                cdesc = m_chunk.group(3)

                if cid == "DIRM":
                    low = cdesc.lower()
                    if "indirect" in low:
                        info.is_indirect = True
                        info.is_bundled = False
                    m_pages = re.search(r"(\d+)\s+pages?", low)
                    if m_pages:
                        info.page_count = int(m_pages.group(1))
                elif cid == "NAVM":
                    info.has_navm_chunk = True

                if current_page is not None:
                    if cid == "INFO":
                        m_dim = _RE_DIMENSIONS.search(cdesc)
                        if m_dim:
                            current_page.width = int(m_dim.group(1))
                            current_page.height = int(m_dim.group(2))
                        m_dpi = _RE_DPI.search(cdesc)
                        if m_dpi:
                            current_page.dpi = int(m_dpi.group(1))
                            current_page.has_dpi_metadata = True
                        else:
                            current_page.has_dpi_metadata = False
                    elif cid == "Sjbz":
                        current_page.has_sjbz = True
                    elif cid in ("BG44", "FG44", "BM44", "PM44"):
                        current_page.has_iw44 = True
                        m_dim = _RE_DIMENSIONS.search(cdesc)
                        if m_dim and current_page.width == 2550 and current_page.height == 3300:
                            current_page.width = int(m_dim.group(1))
                            current_page.height = int(m_dim.group(2))
                    elif cid == "FGbz":
                        current_page.has_fgbz = True
                    elif cid == "BGjp":
                        current_page.has_bgjp = True
                    elif cid == "FGjp":
                        current_page.has_fgjp = True
                    elif cid in ("TXTz", "TXTa"):
                        current_page.has_text = True

        if current_page is not None:
            pages.append(current_page)

        # Query djvused for authoritative page count and embedded outline (bookmarks)
        try:
            sed_out = self._run_text(
                [self._tool("djvused"), "-u", "-e", "n; print-outline", str(path)],
                timeout=30.0,
            )
            lines = sed_out.splitlines()
            if lines and lines[0].strip().isdigit():
                info.page_count = int(lines[0].strip())
                outline_part = "\n".join(lines[1:])
            else:
                outline_part = sed_out

            # For indirect DjVu files where page chunks live in external files, populate page stubs if needed
            if info.page_count > 0 and not pages:
                avg_bytes = max(1024, info.file_size_bytes // max(1, info.page_count))
                pages = [
                    PageLayerInfo(page_number=i + 1, raw_bytes=avg_bytes, has_iw44=True)
                    for i in range(info.page_count)
                ]
            elif pages and info.page_count == 0:
                info.page_count = len(pages)

            if outline_part.strip():
                info.bookmarks = parse_djvu_outline(outline_part, info.page_count, component_to_page)
        except Exception:
            if pages and info.page_count == 0:
                info.page_count = len(pages)

        info.pages = pages
        info.text_page_count = sum(1 for p in pages if p.has_text)

        # If indirect DjVu has external pages not shown in root djvudump, check page 1 text if needed
        if info.is_indirect and info.text_page_count == 0 and info.page_count > 0:
            try:
                sample_txt = self._run_text(
                    [self._tool("djvused"), "-u", "-e", "select 1; print-txt", str(path)],
                    timeout=10.0,
                ).strip()
                if sample_txt and sample_txt != '(page 0 0 0 0 "")':
                    info.text_page_count = 1
            except Exception:
                pass

        # Determine whether 'Match source' quality can be achieved natively in PDF
        if info.page_count <= 0:
            info.can_match_source = False
            info.match_fallback_reason = "Document contains no readable pages"
        elif any(p.is_compound_or_wavelet for p in pages):
            info.can_match_source = False
            iw_count = sum(1 for p in pages if p.is_compound_or_wavelet)
            info.match_fallback_reason = (
                f"{iw_count} of {info.page_count} page(s) use DjVu IW44 wavelet or multi-layer MRC "
                f"compression not natively supported by PDF"
            )
        elif any(not p.can_match_source_natively for p in pages):
            info.can_match_source = False
            info.match_fallback_reason = (
                "One or more pages have missing or out-of-range source DPI metadata"
            )
        elif info.is_indirect:
            info.can_match_source = False
            info.match_fallback_reason = (
                "Indirect multi-file DjVu container requires composite rendering"
            )
        else:
            info.can_match_source = True
            info.match_fallback_reason = ""

        return info

    def render_page_image(
        self,
        djvu_path: Path,
        page_number: int,
        max_width: int = 260,
        max_height: int = 360,
    ) -> Image.Image:
        """
        Render a 1-based DjVu page into a PIL Image scaled smoothly inside `max_width x max_height`
        using `ddjvu -format=pnm` (anti-aliased grayscale for bitonal, RGB for color).
        """
        w = max(32, int(max_width))
        h = max(32, int(max_height))
        raw_pnm = self._run_bytes(
            [
                self._tool("ddjvu"),
                f"-page={page_number}",
                f"-size={w}x{h}",
                "-format=pnm",
                str(djvu_path),
            ],
            timeout=30.0,
        )
        img = Image.open(io.BytesIO(raw_pnm))
        img.load()
        return img

    def extract_page_text(
        self,
        djvu_path: Path,
        page_number: int,
        fallback_width: int = 0,
        fallback_height: int = 0,
    ) -> PageTextData:
        """Extract structured spans and readable plain text for a single 1-based DjVu page."""
        script = f"select {page_number}; size; print-txt"
        out = self._run_text(
            [self._tool("djvused"), "-u", "-e", script, str(djvu_path)],
            timeout=20.0,
        )
        w, h = fallback_width, fallback_height
        lines = out.splitlines()
        sexpr_body = out
        if lines:
            m = _RE_SIZE_LINE.search(lines[0])
            if m:
                w = int(m.group(1))
                h = int(m.group(2))
                sexpr_body = "\n".join(lines[1:])

        exprs = parse_sexpr_all(sexpr_body)
        if exprs:
            return parse_djvu_page_text(exprs[0], page_number=page_number, fallback_width=w, fallback_height=h)
        return PageTextData(page_number=page_number, djvu_width=w, djvu_height=h)

    def extract_text_map(
        self,
        djvu_path: Path,
        page_numbers: List[int],
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[int, PageTextData]:
        """Batch-extract positioned text spans for a list of 1-based pages using chunked djvused calls."""
        result: Dict[int, PageTextData] = {}
        if not page_numbers:
            return result

        batch_size = 50
        for start in range(0, len(page_numbers), batch_size):
            if cancel_event and cancel_event.is_set():
                raise ConversionCancelledError()
            chunk = page_numbers[start : start + batch_size]
            commands = "; ".join(f"select {p}; size; print-txt" for p in chunk)
            raw_out = self._run_text(
                [self._tool("djvused"), "-u", "-e", commands, str(djvu_path)],
                timeout=60.0,
            )

            # Split sections on `width=W height=H` lines emitted in exact chunk order
            sections: List[Tuple[int, int, List[str]]] = []
            cur_w, cur_h = 0, 0
            cur_lines: List[str] = []
            started = False

            for ln in raw_out.splitlines():
                m = _RE_SIZE_LINE.match(ln.strip())
                if m:
                    if started:
                        sections.append((cur_w, cur_h, cur_lines))
                    cur_w = int(m.group(1))
                    cur_h = int(m.group(2))
                    cur_lines = []
                    started = True
                elif started:
                    cur_lines.append(ln)

            if started:
                sections.append((cur_w, cur_h, cur_lines))

            for p_num, (pw, ph, body_lines) in zip(chunk, sections):
                body = "\n".join(body_lines).strip()
                if not body:
                    continue
                exprs = parse_sexpr_all(body)
                if exprs:
                    pdata = parse_djvu_page_text(exprs[0], page_number=p_num, fallback_width=pw, fallback_height=ph)
                    if pdata.spans:
                        result[p_num] = pdata

        return result

    @staticmethod
    def resolve_output_pdf_path(
        source_path: Path,
        options: ConversionOptions,
    ) -> Tuple[Path, bool]:
        """
        Determine target PDF file path based on output folder and conflict policy.
        Returns `(target_path, should_skip)`.
        """
        if options.save_alongside_source or not options.output_folder.strip():
            out_dir = source_path.parent
        else:
            out_dir = Path(options.output_folder.strip())

        out_dir.mkdir(parents=True, exist_ok=True)
        stem = source_path.stem
        candidate = out_dir / f"{stem}.pdf"

        if not candidate.exists():
            return candidate, False

        if options.conflict_policy == ConflictPolicy.OVERWRITE:
            return candidate, False
        if options.conflict_policy == ConflictPolicy.SKIP:
            return candidate, True

        # ConflictPolicy.RENAME
        counter = 1
        while True:
            numbered = out_dir / f"{stem} ({counter}).pdf"
            if not numbered.exists():
                return numbered, False
            counter += 1

    def _render_single_page_pdf_bytes(
        self,
        djvu_path: Path,
        page_info: PageLayerInfo,
        effective_quality: QualityPreset,
    ) -> Tuple[bytes, bool]:
        """
        Render one DjVu page into a single-page PDF byte stream.
        Returns `(pdf_bytes, required_page_fallback)`.
        """
        pno = page_info.page_number
        dpi = page_info.dpi if (page_info.has_dpi_metadata and 36 <= page_info.dpi <= 2400) else 300
        w_px = max(1, page_info.width)
        h_px = max(1, page_info.height)
        w_pt = w_px * 72.0 / dpi
        h_pt = h_px * 72.0 / dpi

        ddjvu_exe = self._tool("ddjvu")

        with tempfile.TemporaryDirectory(prefix="djvu2pdf_p_") as tmpdir:
            tmp_pdf = os.path.join(tmpdir, f"p{pno}.pdf")

            # Helper to invoke ddjvu -> pdf
            def run_ddjvu_pdf(extra_args: List[str]) -> Optional[bytes]:
                cmd = [ddjvu_exe, f"-page={pno}", "-format=pdf"] + extra_args + [str(djvu_path), tmp_pdf]
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=90.0,
                    creationflags=CREATE_NO_WINDOW,
                )
                if proc.returncode == 0 and os.path.isfile(tmp_pdf) and os.path.getsize(tmp_pdf) > 0:
                    with open(tmp_pdf, "rb") as f:
                        return f.read()
                return None

            if page_info.is_pure_bitonal and page_info.has_dpi_metadata:
                if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                    native_bytes = run_ddjvu_pdf([])
                    if native_bytes:
                        return native_bytes, False

                elif effective_quality == QualityPreset.STANDARD:
                    native_bytes = run_ddjvu_pdf([])
                    if dpi <= 260 and native_bytes:
                        return native_bytes, False
                    # Downsample high-DPI bitonal to 240 DPI 1-bit PNG and keep whichever is smaller
                    compact_bytes = self._render_thresholded_1bit_pdf(djvu_path, pno, w_px, h_px, dpi, 240, w_pt, h_pt)
                    if native_bytes and compact_bytes:
                        return (compact_bytes if len(compact_bytes) < len(native_bytes) else native_bytes), False
                    if native_bytes or compact_bytes:
                        return (native_bytes or compact_bytes), False

                else:  # COMPACT
                    native_bytes = run_ddjvu_pdf([])
                    compact_bytes = self._render_thresholded_1bit_pdf(djvu_path, pno, w_px, h_px, dpi, 150, w_pt, h_pt)
                    if native_bytes and compact_bytes:
                        return (compact_bytes if len(compact_bytes) < len(native_bytes) else native_bytes), False
                    if compact_bytes or native_bytes:
                        return (compact_bytes or native_bytes), False

            else:
                # Color, Grayscale, IW44 Wavelet, or Compound MRC page (or missing DPI metadata)
                if page_info.has_dpi_metadata:
                    if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                        pdf_b = run_ddjvu_pdf(["-quality=92"])
                        if pdf_b:
                            return pdf_b, False
                    elif effective_quality == QualityPreset.STANDARD:
                        scale_args = ["-scale=200"] if dpi > 200 else []
                        pdf_b = run_ddjvu_pdf(scale_args + ["-quality=75"])
                        if pdf_b:
                            return pdf_b, False
                    else:  # COMPACT
                        scale_args = ["-scale=130"] if dpi > 130 else []
                        pdf_b = run_ddjvu_pdf(scale_args + ["-quality=50"])
                        if pdf_b:
                            return pdf_b, False

            # Fallback rasterization via PNM + Pillow -> PyMuPDF if ddjvu direct PDF failed or lacked DPI
            target_dpi = {
                QualityPreset.MATCH_SOURCE: min(dpi, 300),
                QualityPreset.HIGH: min(dpi, 300),
                QualityPreset.STANDARD: min(dpi, 200),
                QualityPreset.COMPACT: min(dpi, 130),
            }[effective_quality]
            jpeg_q = {
                QualityPreset.MATCH_SOURCE: 92,
                QualityPreset.HIGH: 92,
                QualityPreset.STANDARD: 75,
                QualityPreset.COMPACT: 50,
            }[effective_quality]

            rw = max(64, int(round(w_px * (target_dpi / dpi))))
            rh = max(64, int(round(h_px * (target_dpi / dpi))))
            pil_img = self.render_page_image(djvu_path, pno, max_width=rw, max_height=rh)
            if pil_img.mode not in ("RGB", "L"):
                pil_img = pil_img.convert("RGB")

            img_buf = io.BytesIO()
            pil_img.save(img_buf, format="JPEG", quality=jpeg_q, optimize=True)

            single = fitz.open()
            pg = single.new_page(width=w_pt, height=h_pt)
            pg.insert_image(pg.rect, stream=img_buf.getvalue())
            out_b = single.tobytes(deflate=True)
            single.close()
            return out_b, True

    def _render_thresholded_1bit_pdf(
        self,
        djvu_path: Path,
        page_number: int,
        w_px: int,
        h_px: int,
        source_dpi: int,
        target_dpi: int,
        w_pt: float,
        h_pt: float,
    ) -> Optional[bytes]:
        """Render a downsampled 1-bit FlateDecode PDF page while preserving exact physical page size."""
        try:
            ratio = min(1.0, target_dpi / max(1, source_dpi))
            rw = max(64, int(round(w_px * ratio)))
            rh = max(64, int(round(h_px * ratio)))
            pil_img = self.render_page_image(djvu_path, page_number, max_width=rw, max_height=rh)
            gray = pil_img.convert("L")
            bw = gray.point(lambda x: 255 if x > 180 else 0, mode="1")
            png_buf = io.BytesIO()
            bw.save(png_buf, format="PNG", optimize=True)
            single = fitz.open()
            pg = single.new_page(width=w_pt, height=h_pt)
            pg.insert_image(pg.rect, stream=png_buf.getvalue())
            data = single.tobytes(deflate=True)
            single.close()
            return data
        except Exception:
            return None

    def convert_file(
        self,
        info: DjVuFileInfo,
        options: ConversionOptions,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        pause_event: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ConversionResult:
        """
        Convert a single inspected DjVu file to PDF, preserving bookmarks and invisible
        searchable text as configured, handling 'Match source' fallback transparently,
        and verifying the resulting PDF on disk.

        `pause_event`: when CLEAR (`not pause_event.is_set()`), conversion pauses cleanly.
        `cancel_event`: when SET (`cancel_event.is_set()`), conversion aborts cleanly.
        """
        t0 = time.perf_counter()
        res = ConversionResult()

        if info.page_count <= 0:
            res.error_message = info.inspect_error or "DjVu file has zero readable pages."
            res.notes = f"Failed: {res.error_message}"
            return res

        out_path, should_skip = self.resolve_output_pdf_path(info.path, options)
        res.output_path = out_path
        if should_skip:
            res.output_size_bytes = out_path.stat().st_size if out_path.exists() else 0
            res.notes = "Skipped (output PDF already exists)"
            return res

        # Determine effective quality & Match Source fallback
        requested_q = options.quality
        if requested_q == QualityPreset.MATCH_SOURCE:
            if info.can_match_source:
                effective_q = QualityPreset.MATCH_SOURCE
            else:
                effective_q = QualityPreset.HIGH
                res.used_quality_fallback = True
                res.fallback_reason = (
                    info.match_fallback_reason
                    or "Source encoding cannot be matched losslessly in PDF"
                )
        else:
            effective_q = requested_q

        res.effective_quality = effective_q

        def wait_if_paused_or_cancelled() -> None:
            if cancel_event and cancel_event.is_set():
                raise ConversionCancelledError()
            if pause_event is not None:
                while not pause_event.is_set():
                    if cancel_event and cancel_event.is_set():
                        raise ConversionCancelledError()
                    pause_event.wait(timeout=0.15)
            if cancel_event and cancel_event.is_set():
                raise ConversionCancelledError()

        wait_if_paused_or_cancelled()

        # Pre-extract searchable text spans if requested and available
        text_map: Dict[int, PageTextData] = {}
        if options.preserve_text and info.has_searchable_text:
            text_pages = [p.page_number for p in info.pages if p.has_text]
            if not text_pages and info.is_indirect:
                text_pages = list(range(1, info.page_count + 1))
            text_map = self.extract_text_map(info.path, text_pages, cancel_event=cancel_event)

        # Check whether any extracted text requires a TrueType Unicode font instead of Latin-1 Helvetica
        needs_unicode_font = False
        for pdata in text_map.values():
            for sp in pdata.spans:
                if any(ord(ch) > 255 for ch in sp.text):
                    needs_unicode_font = True
                    break
            if needs_unicode_font:
                break

        helv_font = fitz.Font("helv")
        unicode_font: Optional[fitz.Font] = None
        if needs_unicode_font:
            ttf_path = _select_unicode_font_path()
            if ttf_path:
                try:
                    unicode_font = fitz.Font(fontfile=ttf_path)
                except Exception:
                    unicode_font = None

        active_font = unicode_font if unicode_font is not None else helv_font

        # Ensure page list covers 1..page_count
        page_infos = info.pages
        if len(page_infos) < info.page_count:
            by_num = {p.page_number: p for p in page_infos}
            page_infos = [
                by_num.get(i, PageLayerInfo(page_number=i, has_iw44=True))
                for i in range(1, info.page_count + 1)
            ]

        doc = fitz.open()
        embedded_text_pages = 0
        workers = max(1, min(8, int(options.worker_threads or 4)))

        def render_page_task(p_item: PageLayerInfo) -> Tuple[bytes, bool]:
            wait_if_paused_or_cancelled()
            return self._render_single_page_pdf_bytes(info.path, p_item, effective_q)

        try:
            chunk_span = workers * 2
            completed_idx = 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                for start_i in range(0, len(page_infos), chunk_span):
                    wait_if_paused_or_cancelled()
                    batch = page_infos[start_i : start_i + chunk_span]
                    futures = [pool.submit(render_page_task, p_inf) for p_inf in batch]

                    for p_info, fut in zip(batch, futures):
                        wait_if_paused_or_cancelled()
                        page_pdf_bytes, page_fell_back = fut.result()
                        if (
                            page_fell_back
                            and requested_q == QualityPreset.MATCH_SOURCE
                            and not res.used_quality_fallback
                        ):
                            res.used_quality_fallback = True
                            res.effective_quality = QualityPreset.HIGH
                            res.fallback_reason = "Page required raster fallback during decoding"

                        src_page_doc = fitz.open("pdf", page_pdf_bytes)
                        doc.insert_pdf(src_page_doc)
                        src_page_doc.close()

                        pdf_page = doc[-1]

                        # Overlay invisible searchable text layer (`render_mode=3`) if present
                        pdata = text_map.get(p_info.page_number)
                        if options.preserve_text and pdata and pdata.spans:
                            dj_w = max(1, pdata.djvu_width or p_info.width)
                            dj_h = max(1, pdata.djvu_height or p_info.height)
                            sx = pdf_page.rect.width / float(dj_w)
                            sy = pdf_page.rect.height / float(dj_h)

                            tw = fitz.TextWriter(pdf_page.rect)
                            wrote_any = False
                            for sp in pdata.spans:
                                txt = sp.text.strip()
                                if not txt:
                                    continue
                                x0 = sp.xmin * sx
                                x1 = sp.xmax * sx
                                y0 = (dj_h - sp.ymax) * sy
                                y1 = (dj_h - sp.ymin) * sy
                                box_w = max(1.0, x1 - x0)
                                box_h = max(1.0, y1 - y0)

                                fsize = max(2.0, box_h * 0.84)
                                adv = active_font.text_length(txt, fontsize=fsize)
                                if adv > 0:
                                    fsize = min(box_h * 0.96, fsize * (box_w / adv))
                                fsize = max(1.5, fsize)

                                baseline_y = y1 - box_h * 0.14
                                try:
                                    tw.append(
                                        fitz.Point(x0, baseline_y),
                                        txt,
                                        font=active_font,
                                        fontsize=fsize,
                                    )
                                    wrote_any = True
                                except Exception:
                                    continue

                            if wrote_any:
                                tw.write_text(pdf_page, render_mode=3)
                                embedded_text_pages += 1

                        completed_idx += 1
                        if progress_callback:
                            progress_callback(completed_idx, info.page_count)

            wait_if_paused_or_cancelled()

            # Embed hierarchical bookmarks (outline) if requested and available
            toc_entries_count = 0
            if options.preserve_bookmarks and info.bookmarks:
                toc = bookmarks_to_pymupdf_toc(info.bookmarks, len(doc))
                if toc:
                    doc.set_toc(toc)
                    toc_entries_count = len(toc)

            if unicode_font is not None and embedded_text_pages > 0:
                try:
                    doc.subset_fonts()
                except Exception:
                    pass

            doc.set_metadata({
                "producer": "DjVu to PDF Converter (DjVuLibre + PyMuPDF)",
                "creator": "DjVu to PDF Converter",
                "title": info.path.stem,
            })

            # Atomic write via temporary file in destination folder
            out_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_out_str = tempfile.mkstemp(
                prefix=f".{out_path.stem}_",
                suffix=".tmp.pdf",
                dir=str(out_path.parent),
            )
            os.close(fd)
            tmp_out = Path(tmp_out_str)

            try:
                doc.save(str(tmp_out), garbage=4, deflate=True)
                doc.close()
                os.replace(str(tmp_out), str(out_path))
            except Exception:
                doc.close()
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except OSError:
                        pass
                raise

        except ConversionCancelledError:
            doc.close()
            raise
        except Exception as exc:
            doc.close()
            res.error_message = str(exc)
            res.notes = f"Failed: {exc}"
            res.text_preserved = PreservedState.NO
            res.bookmarks_preserved = PreservedState.NO
            res.elapsed_seconds = time.perf_counter() - t0
            return res

        # Re-open saved PDF to verify page count, bookmarks, and searchable text
        res.output_size_bytes = out_path.stat().st_size
        verified_has_text = False
        verified_toc_count = 0

        try:
            vdoc = fitz.open(str(out_path))
            verified_toc_count = len(vdoc.get_toc())
            if options.preserve_text and embedded_text_pages > 0:
                for p_idx in range(len(vdoc)):
                    if vdoc[p_idx].get_text("text").strip():
                        verified_has_text = True
                        break
            vdoc.close()
        except Exception as exc:
            res.error_message = f"Saved PDF verification failed: {exc}"
            res.notes = res.error_message
            res.elapsed_seconds = time.perf_counter() - t0
            return res

        # Populate Text Preserved status
        if not options.preserve_text:
            res.text_preserved = PreservedState.DISABLED
        elif not info.has_searchable_text or not text_map:
            res.text_preserved = PreservedState.NONE_IN_SOURCE
        elif verified_has_text:
            res.text_preserved = PreservedState.YES
            res.preserved_text_pages = embedded_text_pages
        else:
            res.text_preserved = PreservedState.NO

        # Populate Bookmarks Preserved status
        if not options.preserve_bookmarks:
            res.bookmarks_preserved = PreservedState.DISABLED
        elif not info.has_bookmarks:
            res.bookmarks_preserved = PreservedState.NONE_IN_SOURCE
        elif verified_toc_count > 0:
            res.bookmarks_preserved = PreservedState.YES
            res.preserved_bookmark_count = verified_toc_count
        else:
            res.bookmarks_preserved = PreservedState.NO

        # Build clear human-readable Notes
        notes_parts: List[str] = []
        if res.used_quality_fallback:
            notes_parts.append(
                "Fallback to High quality (source IW44/MRC layers cannot be matched losslessly)"
                if "IW44" in res.fallback_reason or "MRC" in res.fallback_reason
                else f"Fallback to High quality ({res.fallback_reason})"
            )
        else:
            q_note_map = {
                QualityPreset.MATCH_SOURCE: "Converted (match source)",
                QualityPreset.HIGH: "Converted (High quality)",
                QualityPreset.STANDARD: "Converted (Standard quality)",
                QualityPreset.COMPACT: "Converted (Compact quality)",
            }
            notes_parts.append(q_note_map[res.effective_quality])

        missing_layers: List[str] = []
        if options.preserve_text and res.text_preserved == PreservedState.NONE_IN_SOURCE:
            missing_layers.append("no source text")
        if options.preserve_bookmarks and res.bookmarks_preserved == PreservedState.NONE_IN_SOURCE:
            missing_layers.append("no source bookmarks")
        if missing_layers:
            notes_parts.append(", ".join(missing_layers))

        res.notes = " • ".join(notes_parts)
        res.elapsed_seconds = time.perf_counter() - t0
        return res
