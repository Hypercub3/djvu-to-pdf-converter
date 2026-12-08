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
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

import fitz  # PyMuPDF
from PIL import Image

from .models import (
    BinarizeMethod,
    BitonalCodec,
    BookmarkNode,
    ColorMode,
    ConflictPolicy,
    ContinuousCodec,
    ConversionOptions,
    ConversionResult,
    DjVuFileInfo,
    InitialPageLayout,
    InitialPageMode,
    MrcMode,
    OutputFormat,
    OutputProfile,
    PageLayerInfo,
    PageSizeMode,
    PageTextData,
    PdfCompatibility,
    PreservedState,
    QualityPreset,
    ResolutionMode,
    SplitMode,
    SpreadSplitMode,
    estimate_pdf_size_bytes,
    parse_page_range,
)
from .pdf_compression import (
    adaptive_binarize_pil,
    adjust_contrast_gamma,
    analyze_mrc_foreground,
    apply_jbig2_to_document,
    apply_pdfa_2b_metadata,
    auto_crop_black_borders,
    auto_deskew_image,
    binarize_image,
    build_1bit_g4_pdf_bytes,
    build_continuous_tone_pdf_bytes,
    build_glyphless_ttf_bmp,
    build_mrc_page_pdf_bytes,
    despeckle_1bit,
    encode_continuous_tone_stream,
    find_jbig2_exe,
    invert_image,
    is_text_like_wavelet_page,
    linearize_pdf_with_qpdf,
    resolve_target_page_box,
    sanitize_ocr_text_bmp,
    split_double_spread,
    trim_whitespace_margins,
    whiten_paper_background,
)
from .sexpr import (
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
_RE_COLORS = re.compile(r"(\d+)\s*colors?", re.IGNORECASE)
_RE_SIZE_LINE = re.compile(r"width=(\d+)\s+height=(\d+)", re.IGNORECASE)


class ConversionCancelledError(Exception):
    """Raised when the user stops an active conversion."""


_BASELINE_ANCHORS = frozenset("ABCDEFGHIJKLMNOPRSTUVWXYZabcdefhiklmnorstuvwxz0123456789")
_DESCENDER_CHARS = frozenset("gjpqyQ,;()[]{}")
_ASCENDER_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZbdfhklt0123456789!?()[]{}")
_XHEIGHT_CHARS = frozenset("acemnorsuvwxz")


def _build_tounicode_cmap_bytes(gid_to_char: Dict[int, str]) -> bytes:
    """
    Build a compact, standards-compliant Adobe /ToUnicode CMap stream mapping each used
    TrueType glyph ID (`Identity-H`) to its exact UTF-16BE Unicode string.
    """
    items = sorted(gid_to_char.items(), key=lambda kv: kv[0])
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo <</Registry (Adobe) /Ordering (UCS) /Supplement 0>> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    for start in range(0, len(items), 100):
        chunk = items[start : start + 100]
        lines.append(f"{len(chunk)} beginbfchar")
        for gid, ch in chunk:
            u_hex = ch.encode("utf-16-be").hex().upper()
            lines.append(f"<{gid:04X}> <{u_hex}>")
        lines.append("endbfchar")

    lines.extend([
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
        "",
    ])
    return "\n".join(lines).encode("ascii")


def _write_continuous_ocr_page(
    doc: fitz.Document,
    pdf_page: fitz.Page,
    pdata: PageTextData,
    fallback_djvu_w: int,
    fallback_djvu_h: int,
    ocr_font: fitz.Font,
    used_gid_map: Dict[int, str],
    crop_norm: Tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    draw_box: Optional[Tuple[float, float, float, float]] = None,
) -> bool:
    """
    Write a continuous, line-aligned invisible PDF text layer (`3 Tr`) onto `pdf_page`.
    Supports exact coordinate remapping through `crop_norm` (top-down normalized crop/spread box)
    and `draw_box` (PDF bottom-left `(dx, dy, dw, dh)` placement box inside MediaBox).
    """
    tlines = pdata.lines
    if not tlines:
        return False

    dj_w = max(1, pdata.djvu_width or fallback_djvu_w)
    dj_h = max(1, pdata.djvu_height or fallback_djvu_h)
    mb = pdf_page.mediabox
    w_pt = mb.width
    h_pt = mb.height

    cx0, cy0, cx1, cy1 = crop_norm
    c_span_x = max(1e-5, cx1 - cx0)
    c_span_y = max(1e-5, cy1 - cy0)
    dx, dy, dw, dh = draw_box if draw_box is not None else (0.0, 0.0, w_pt, h_pt)
    draw_top_td = h_pt - (dy + dh)

    def map_djvu_box(xmin: int, ymin: int, xmax: int, ymax: int) -> Optional[Tuple[float, float, float, float]]:
        fx0 = xmin / float(dj_w)
        fx1 = xmax / float(dj_w)
        fy0_td = (dj_h - ymax) / float(dj_h)
        fy1_td = (dj_h - ymin) / float(dj_h)
        mid_x = 0.5 * (fx0 + fx1)
        mid_y = 0.5 * (fy0_td + fy1_td)
        if mid_x < cx0 or mid_x > cx1 or mid_y < cy0 or mid_y > cy1:
            return None
        ux0 = max(0.0, min(1.0, (fx0 - cx0) / c_span_x))
        ux1 = max(0.0, min(1.0, (fx1 - cx0) / c_span_x))
        uy0 = max(0.0, min(1.0, (fy0_td - cy0) / c_span_y))
        uy1 = max(0.0, min(1.0, (fy1_td - cy0) / c_span_y))
        wx0 = dx + ux0 * dw
        wx1 = dx + ux1 * dw
        wy0 = draw_top_td + uy0 * dh
        wy1 = draw_top_td + uy1 * dh
        if wx1 <= wx0 or wy1 <= wy0:
            return None
        return (wx0, wy0, wx1, wy1)

    # Gather all sanitized characters used on this page so TextWriter registers exact /W glyph widths
    page_chars = {" ", "?"}
    valid_lines_raw = []
    for ln in tlines:
        clean_words: List[Tuple[float, float, float, float, str]] = []
        for w in ln.words:
            s_txt = sanitize_ocr_text_bmp(w.text.strip()).strip()
            if not s_txt:
                continue
            mapped = map_djvu_box(w.xmin, w.ymin, w.xmax, w.ymax)
            if mapped is not None:
                clean_words.append((mapped[0], mapped[1], mapped[2], mapped[3], s_txt))
                page_chars.update(s_txt)
        if clean_words:
            valid_lines_raw.append((ln, clean_words))

    if not valid_lines_raw:
        return False

    before_xrefs = set(pdf_page.get_contents())
    tw = fitz.TextWriter(pdf_page.rect)
    tw.append(fitz.Point(2.0, 12.0), "".join(sorted(page_chars)), font=ocr_font, fontsize=8.0)
    tw.write_text(pdf_page, render_mode=3)

    new_xrefs = [x for x in pdf_page.get_contents() if x not in before_xrefs]
    if not new_xrefs:
        return True

    tw_xref = new_xrefs[0]
    raw_tw_stream = (doc.xref_stream(tw_xref) or b"").decode("latin1", errors="replace")
    m_fn = re.search(r"/(F\d+)\s+[\d.]+\s+Tf", raw_tw_stream)
    if not m_fn:
        return True
    pdf_font_name = m_fn.group(1)

    gid_space = ocr_font.has_glyph(ord(" ")) or 1
    gid_qmark = ocr_font.has_glyph(ord("?")) or gid_space
    used_gid_map[gid_space] = " "
    if gid_qmark != gid_space:
        used_gid_map.setdefault(gid_qmark, "?")

    def encode_word_gids(word_str: str) -> str:
        hex_parts: List[str] = []
        for ch in word_str:
            gid = ocr_font.has_glyph(ord(ch))
            if not gid:
                gid = gid_qmark
            else:
                existing_ch = used_gid_map.get(gid)
                if existing_ch is None:
                    used_gid_map[gid] = ch
                elif not (32 <= ord(existing_ch) <= 126) and (32 <= ord(ch) <= 126):
                    used_gid_map[gid] = ch
            hex_parts.append(f"{gid:04x}")
        return "<" + "".join(hex_parts) + ">"

    # First pass: compute uniform line baseline & font size in top-down PDF points
    prepared_lines: List[Dict[str, object]] = []
    for ln, pdf_words in valid_lines_raw:
        if not pdf_words:
            continue

        ly0 = min(w[1] for w in pdf_words)
        ly1 = max(w[3] for w in pdf_words)
        line_h = max(1.5, ly1 - ly0)

        # Baseline from words sitting squarely on the baseline without descenders
        anchor_bottoms = sorted(
            wy1
            for (_wx0, _wy0, _wx1, wy1, txt) in pdf_words
            if any(c in _BASELINE_ANCHORS for c in txt) and not any(c in _DESCENDER_CHARS for c in txt)
        )
        if anchor_bottoms:
            baseline_td = anchor_bottoms[len(anchor_bottoms) // 2]
        else:
            baseline_td = ly1 - line_h * 0.18

        # Font size from cap/ascender height above baseline (or x-height if lowercase-only line)
        asc_tops = sorted(
            wy0
            for (_wx0, wy0, _wx1, _wy1, txt) in pdf_words
            if any(c in _ASCENDER_CHARS for c in txt)
        )
        if asc_tops:
            asc_top = asc_tops[len(asc_tops) // 2]
            asc_span = max(1.5, baseline_td - asc_top)
            fontsize = asc_span / 0.72
        else:
            xh_tops = sorted(
                wy0
                for (_wx0, wy0, _wx1, _wy1, txt) in pdf_words
                if any(c in _XHEIGHT_CHARS for c in txt)
            )
            if xh_tops:
                xh_top = xh_tops[len(xh_tops) // 2]
                xh_span = max(1.2, baseline_td - xh_top)
                fontsize = xh_span / 0.50
            else:
                fontsize = line_h / 0.92

        fontsize = max(2.5, min(fontsize, line_h * 1.55))

        prepared_lines.append({
            "x0": pdf_words[0][0],
            "x1": pdf_words[-1][2],
            "baseline_td": baseline_td,
            "fontsize": fontsize,
            "words": pdf_words,
        })

    if not prepared_lines:
        return False

    # Second pass: prevent vertical selection-box overlap on tightly leaded consecutive lines
    font_vspan_factor = max(1.0, float(ocr_font.ascender - ocr_font.descender))
    for i in range(len(prepared_lines) - 1):
        cur_ln = prepared_lines[i]
        nxt_ln = prepared_lines[i + 1]
        horiz_overlap = min(float(cur_ln["x1"]), float(nxt_ln["x1"])) - max(
            float(cur_ln["x0"]), float(nxt_ln["x0"])
        )
        if horiz_overlap > 8.0:
            pitch = float(nxt_ln["baseline_td"]) - float(cur_ln["baseline_td"])
            cur_fs = float(cur_ln["fontsize"])
            if 2.0 < pitch < cur_fs * font_vspan_factor:
                cur_ln["fontsize"] = max(2.5, pitch / font_vspan_factor)

    # Third pass: emit continuous per-line PDF text stream (`BT 3 Tr ... ET`)
    cmds: List[str] = ["q", "BT", "3 Tr"]
    for pl in prepared_lines:
        p_words = pl["words"]  # type: ignore[assignment]
        fontsize = float(pl["fontsize"])
        baseline_td = float(pl["baseline_td"])
        first_x0 = float(p_words[0][0])
        pdf_y = mb.y1 - baseline_td

        cmds.append(f"/{pdf_font_name} {fontsize:.3f} Tf")
        cmds.append("100 Tz")
        cmds.append(f"1 0 0 1 {mb.x0 + first_x0:.3f} {pdf_y:.3f} Tm")

        space_nat = max(0.01, ocr_font.text_length(" ", fontsize=fontsize))
        cur_x = first_x0
        n_words = len(p_words)

        for idx_w, (wx0, _wy0, wx1, _wy1, txt) in enumerate(p_words):
            has_next = (idx_w + 1) < n_words
            next_wx0 = float(p_words[idx_w + 1][0]) if has_next else 0.0

            if has_next and (next_wx0 - wx1) > 4.5 * fontsize:
                # Wide multi-column / table gap: render word, emit normal space, reposition cleanly
                target_w = max(0.35, wx1 - cur_x)
                nat_w = max(0.05, ocr_font.text_length(txt, fontsize=fontsize))
                tz = max(15.0, min(800.0, (target_w / nat_w) * 100.0))
                cmds.append(f"{tz:.3f} Tz {encode_word_gids(txt)} Tj")
                cmds.append(f"100 Tz <{gid_space:04x}> Tj")
                cmds.append(f"1 0 0 1 {mb.x0 + next_wx0:.3f} {pdf_y:.3f} Tm")
                cur_x = next_wx0
                continue

            eff_wx1 = wx1
            if has_next and eff_wx1 >= next_wx0 - 0.25 and next_wx0 > cur_x + 0.8:
                eff_wx1 = next_wx0 - 0.25

            target_w = max(0.35, eff_wx1 - cur_x)
            nat_w = max(0.05, ocr_font.text_length(txt, fontsize=fontsize))
            tz = max(15.0, min(800.0, (target_w / nat_w) * 100.0))
            cmds.append(f"{tz:.3f} Tz {encode_word_gids(txt)} Tj")
            cur_x += nat_w * (tz / 100.0)

            if has_next:
                gap = max(0.15, next_wx0 - cur_x)
                sp_tz = max(5.0, min(2500.0, (gap / space_nat) * 100.0))
                cmds.append(f"{sp_tz:.3f} Tz <{gid_space:04x}> Tj")
                cur_x += space_nat * (sp_tz / 100.0)

    cmds.extend(["ET", "Q", ""])
    doc.update_stream(tw_xref, "\n".join(cmds).encode("ascii"))
    return True


@dataclass
class _SubPageResult:
    pdf_bytes: bytes
    crop_norm: Tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    draw_box: Optional[Tuple[float, float, float, float]] = None
    raster_img: Optional[Image.Image] = None
    dpi: int = 300


@dataclass
class _PageRenderOutcome:
    subpages: List[_SubPageResult] = field(default_factory=list)
    fell_back: bool = False
    used_mrc: bool = False
    used_jpx: bool = False
    used_binarized: bool = False
    tags: List[str] = field(default_factory=list)

    @property
    def pdf_bytes(self) -> bytes:
        return self.subpages[0].pdf_bytes if self.subpages else b""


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

    from .settings_store import get_app_base_dir, get_resource_dir

    for base in (get_app_base_dir(), get_resource_dir()):
        for rel in (("tools", "djvulibre"), ("tools",)):
            cand = base.joinpath(*rel)
            if is_valid_dir(cand):
                return cand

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


class DjVuEngine:
    """Thread-safe wrapper around DjVuLibre CLI utilities and high-compression PyMuPDF assembly."""

    def __init__(self, djvulibre_dir: str = "", jbig2_path: str = "") -> None:
        self._preferred_dir = djvulibre_dir
        self._resolved_dir: Optional[Path] = find_djvulibre_dir(djvulibre_dir)
        self._preferred_jbig2 = jbig2_path
        self._resolved_jbig2: Optional[Path] = find_jbig2_exe(
            jbig2_path, extra_dirs=(self._resolved_dir,)
        )

    def set_djvulibre_dir(self, djvulibre_dir: str) -> Optional[Path]:
        self._preferred_dir = djvulibre_dir
        self._resolved_dir = find_djvulibre_dir(djvulibre_dir)
        self._resolved_jbig2 = find_jbig2_exe(
            self._preferred_jbig2, extra_dirs=(self._resolved_dir,)
        )
        return self._resolved_dir

    def set_jbig2_path(self, jbig2_path: str) -> Optional[Path]:
        self._preferred_jbig2 = jbig2_path
        self._resolved_jbig2 = find_jbig2_exe(
            jbig2_path, extra_dirs=(self.djvulibre_dir,)
        )
        return self._resolved_jbig2

    @property
    def djvulibre_dir(self) -> Optional[Path]:
        if self._resolved_dir is None or not self._resolved_dir.is_dir():
            self._resolved_dir = find_djvulibre_dir(self._preferred_dir)
        return self._resolved_dir

    @property
    def jbig2_exe(self) -> Optional[Path]:
        if self._resolved_jbig2 is None or not self._resolved_jbig2.is_file():
            self._resolved_jbig2 = find_jbig2_exe(
                self._preferred_jbig2, extra_dirs=(self.djvulibre_dir,)
            )
        return self._resolved_jbig2

    def is_available(self) -> bool:
        return self.djvulibre_dir is not None

    def is_jbig2_available(self) -> bool:
        return self.jbig2_exe is not None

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
        has_explicit_info_dims = False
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
                has_explicit_info_dims = False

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
                    continue

                p_num = int(p_tag) if p_tag else (len(pages) + 1)
                current_page = PageLayerInfo(
                    page_number=p_num,
                    component_id=comp_name,
                    raw_bytes=form_bytes,
                    has_iw44=(form_kind in ("BM44", "PM44")),
                    is_grayscale_iw44=(form_kind == "BM44"),
                )
                current_indent = indent
                has_explicit_info_dims = False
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
                elif cid == "Djbz" and current_page is None:
                    info.shared_dict_bytes += cbytes

                if current_page is not None:
                    if cid == "INFO":
                        m_dim = _RE_DIMENSIONS.search(cdesc)
                        if m_dim:
                            current_page.width = int(m_dim.group(1))
                            current_page.height = int(m_dim.group(2))
                            has_explicit_info_dims = True
                        m_dpi = _RE_DPI.search(cdesc)
                        if m_dpi:
                            current_page.dpi = int(m_dpi.group(1))
                            current_page.has_dpi_metadata = True
                        else:
                            current_page.has_dpi_metadata = False
                    elif cid == "INCL":
                        current_page.has_incl = True
                    elif cid == "Sjbz":
                        current_page.has_sjbz = True
                        current_page.sjbz_bytes += cbytes
                    elif cid in ("BG44", "FG44", "BM44", "PM44"):
                        current_page.has_iw44 = True
                        if cid == "FG44":
                            current_page.has_fg44 = True
                            current_page.fg_bytes += cbytes
                        else:
                            current_page.bg_bytes += cbytes
                        if cid == "BM44" or "(gray)" in cdesc.lower() or "b&w" in cdesc.lower():
                            current_page.is_grayscale_iw44 = True
                        m_dim = _RE_DIMENSIONS.search(cdesc)
                        if m_dim:
                            cw, ch = int(m_dim.group(1)), int(m_dim.group(2))
                            if cid in ("BG44", "BM44", "PM44") and current_page.bg_width == 0:
                                current_page.bg_width = cw
                                current_page.bg_height = ch
                            if not has_explicit_info_dims and current_page.width == 2550 and current_page.height == 3300:
                                current_page.width = cw
                                current_page.height = ch
                    elif cid == "FGbz":
                        current_page.has_fgbz = True
                        current_page.fg_bytes += cbytes
                        m_col = _RE_COLORS.search(cdesc)
                        if m_col:
                            current_page.fg_palette_colors = int(m_col.group(1))
                    elif cid == "BGjp":
                        current_page.has_bgjp = True
                        current_page.bg_bytes += cbytes
                    elif cid == "FGjp":
                        current_page.has_fgjp = True
                        current_page.fg_bytes += cbytes
                    elif cid in ("TXTz", "TXTa"):
                        current_page.has_text = True
                        current_page.text_bytes += cbytes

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
        mode: Optional[str] = None,
        fmt: str = "pnm",
    ) -> Image.Image:
        """
        Render a 1-based DjVu page (or isolated layer when `mode` is `'mask'`, `'background'`,
        `'foreground'`, or `'black'`) into a PIL Image scaled inside `max_width x max_height`.
        """
        cmd = [self._tool("ddjvu"), f"-page={page_number}"]
        if mode:
            cmd.append(f"-mode={mode}")
        if max_width > 0 and max_height > 0:
            w = max(16, int(max_width))
            h = max(16, int(max_height))
            cmd.append(f"-size={w}x{h}")
        cmd.extend([f"-format={fmt}", str(djvu_path)])

        raw_img = self._run_bytes(cmd, timeout=45.0)
        img = Image.open(io.BytesIO(raw_img))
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
    def _sanitize_filename_part(raw: str) -> str:
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw or "")
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
        return cleaned[:80] or "output"

    @classmethod
    def resolve_output_pdf_path(
        cls,
        source_path: Path,
        options: ConversionOptions,
        info: Optional[DjVuFileInfo] = None,
        suffix_part: str = "",
    ) -> Tuple[Path, bool]:
        """
        Determine target output file path honoring OutputFormat extension, filename template
        tokens (`{name}`, `{profile}`, `{quality}`, `{color}`, `{dpi}`, `{date}`), subfolder
        structure preservation, and conflict policy. Returns `(target_path, should_skip)`.
        """
        prof = options.profile
        if options.save_alongside_source or not options.output_folder.strip():
            out_dir = source_path.parent
        else:
            out_dir = Path(options.output_folder.strip())
            if prof.preserve_folder_structure and options.source_root is not None:
                try:
                    rel_parent = source_path.parent.resolve().relative_to(options.source_root.resolve())
                    if str(rel_parent) not in ("", "."):
                        out_dir = out_dir / rel_parent
                except Exception:
                    pass

        out_dir.mkdir(parents=True, exist_ok=True)

        tmpl = (prof.filename_template or "{name}").strip() or "{name}"
        src_dom_dpi = info.dominant_dpi if info and info.page_count > 0 else 300
        eff_dpi = (
            prof.resolve_manual_dpi(src_dom_dpi)
            or prof.custom_bg_dpi
            or prof.custom_mask_dpi
            or src_dom_dpi
        )
        tokens = {
            "name": source_path.stem,
            "profile": cls._sanitize_filename_part(prof.name),
            "quality": options.quality.value,
            "color": prof.color_mode.value,
            "dpi": str(eff_dpi),
            "date": datetime.now().strftime("%Y-%m-%d"),
        }
        try:
            stem = tmpl.format(**tokens)
        except Exception:
            stem = source_path.stem
        stem = cls._sanitize_filename_part(stem)
        if suffix_part:
            stem = f"{stem}{suffix_part}"

        ext = prof.output_format.extension
        candidate = out_dir / f"{stem}{ext}"

        if not candidate.exists():
            return candidate, False

        if options.conflict_policy == ConflictPolicy.OVERWRITE:
            return candidate, False
        if options.conflict_policy == ConflictPolicy.SKIP:
            return candidate, True

        counter = 1
        while True:
            numbered = out_dir / f"{stem} ({counter}){ext}"
            if not numbered.exists():
                return numbered, False
            counter += 1

    @staticmethod
    def _resolve_whiten_params(
        prof: OutputProfile,
        effective_quality: QualityPreset,
        is_mrc_bg: bool = False,
    ) -> Optional[Tuple[int, int]]:
        mode = (prof.paper_whitening or "auto").lower()
        if mode == "off":
            return None
        if mode == "subtle":
            return (248, 224)
        if mode == "strong":
            return (232, 194)
        # "auto" -> preset default
        if is_mrc_bg:
            return {
                QualityPreset.MATCH_SOURCE: None,
                QualityPreset.HIGH: None,
                QualityPreset.STANDARD: (248, 224),
                QualityPreset.COMPACT: (242, 212),
                QualityPreset.ULTRA_COMPACT: (232, 196),
                QualityPreset.CUSTOM: (248, 224),
            }.get(effective_quality)
        return {
            QualityPreset.MATCH_SOURCE: None,
            QualityPreset.HIGH: None,
            QualityPreset.STANDARD: (248, 224),
            QualityPreset.COMPACT: (240, 208),
            QualityPreset.ULTRA_COMPACT: (234, 198),
            QualityPreset.CUSTOM: (248, 224),
        }.get(effective_quality)

    @staticmethod
    def _clamp_scaled_dims(
        w_px: int,
        h_px: int,
        ratio: float,
        min_px: int = 24,
        max_px: int = 16000,
    ) -> Tuple[int, int]:
        r = max(0.02, float(ratio))
        max_src = max(1, max(w_px, h_px))
        if max_src * r > max_px:
            r = max_px / float(max_src)
        return max(min_px, int(round(w_px * r))), max(min_px, int(round(h_px * r)))

    @staticmethod
    def _needs_geometry_pipeline(prof: OutputProfile) -> bool:
        return (
            prof.auto_crop_borders
            or prof.trim_whitespace
            or prof.auto_deskew
            or prof.spread_split_mode != SpreadSplitMode.NONE
        )

    @staticmethod
    def _needs_page_box_transform(prof: OutputProfile) -> bool:
        return prof.page_size_mode != PageSizeMode.NATIVE or prof.margin_mm > 0.01

    @staticmethod
    def _apply_geometry_and_spread(
        pil_img: Image.Image,
        prof: OutputProfile,
    ) -> Tuple[List[Tuple[Image.Image, Tuple[float, float, float, float]]], List[str]]:
        """
        Apply optional auto-crop borders, auto-deskew, whitespace trimming, and double-page
        spread splitting. Returns `([(sub_img, crop_norm), ...], tags)`.
        """
        tags: List[str] = []
        work = pil_img
        cx0, cy0, cx1, cy1 = 0.0, 0.0, 1.0, 1.0

        def compose_crop(sub_box: Tuple[float, float, float, float]) -> None:
            nonlocal cx0, cy0, cx1, cy1
            sx0, sy0, sx1, sy1 = sub_box
            span_x = cx1 - cx0
            span_y = cy1 - cy0
            nx0 = cx0 + sx0 * span_x
            ny0 = cy0 + sy0 * span_y
            nx1 = cx0 + sx1 * span_x
            ny1 = cy0 + sy1 * span_y
            cx0, cy0, cx1, cy1 = nx0, ny0, nx1, ny1

        if prof.auto_crop_borders:
            cropped, box = auto_crop_black_borders(work)
            if box != (0.0, 0.0, 1.0, 1.0):
                work = cropped
                compose_crop(box)
                tags.append("Auto-crop")

        if prof.auto_deskew:
            deskewed, deg = auto_deskew_image(work)
            if abs(deg) >= 0.35:
                work = deskewed
                tags.append("Deskew")

        if prof.trim_whitespace:
            trimmed, box = trim_whitespace_margins(work)
            if box != (0.0, 0.0, 1.0, 1.0):
                work = trimmed
                compose_crop(box)
                tags.append("Trimmed")

        if prof.spread_split_mode != SpreadSplitMode.NONE:
            rtl = prof.spread_split_mode == SpreadSplitMode.AUTO_RTL
            parts = split_double_spread(work, rtl=rtl)
            if len(parts) > 1:
                tags.append("Split spread")
            results: List[Tuple[Image.Image, Tuple[float, float, float, float]]] = []
            span_x = cx1 - cx0
            span_y = cy1 - cy0
            for p_img, (sx0, sy0, sx1, sy1) in parts:
                results.append(
                    (p_img, (cx0 + sx0 * span_x, cy0 + sy0 * span_y, cx0 + sx1 * span_x, cy0 + sy1 * span_y))
                )
            return results, tags

        return [(work, (cx0, cy0, cx1, cy1))], tags

    def _tune_options_for_target_size(
        self,
        info: DjVuFileInfo,
        options: ConversionOptions,
    ) -> Tuple[ConversionOptions, Optional[str]]:
        """
        When `target_max_mb > 0`, iteratively step down DPI / JPEG quality on a cloned profile
        so the estimated PDF size fits below the target ceiling.
        """
        prof = options.profile
        if prof.target_max_mb <= 0 or prof.output_format != OutputFormat.PDF:
            return options, None

        limit_bytes = int(prof.target_max_mb * 1024 * 1024)
        # Measure without artificial capping by temporarily zeroing target_max_mb
        probe_prof = prof.clone()
        probe_prof.target_max_mb = 0.0
        probe_opts = ConversionOptions(**{**options.__dict__, "profile": probe_prof})

        if estimate_pdf_size_bytes(info, probe_opts) <= limit_bytes:
            return options, None

        # Step down background DPI, JPEG quality, and mask DPI progressively
        steps = [
            (220, 180, 68, 78.0),
            (180, 140, 56, 98.0),
            (150, 110, 46, 125.0),
            (130, 90, 38, 155.0),
            (110, 72, 32, 185.0),
        ]
        chosen = steps[-1]
        for m_dpi, b_dpi, jq, jr in steps:
            cand = probe_prof.clone()
            cand.resolution_mode = ResolutionMode.AUTO
            cand.custom_mask_dpi = min(cand.custom_mask_dpi, m_dpi) if cand.custom_mask_dpi > 0 else m_dpi
            cand.custom_bg_dpi = min(cand.custom_bg_dpi, b_dpi) if cand.custom_bg_dpi > 0 else b_dpi
            cand.jpeg_quality = min(cand.jpeg_quality, jq) if cand.jpeg_quality > 0 else jq
            cand.jpx_rate = max(cand.jpx_rate, jr) if cand.jpx_rate > 0 else jr
            cand_opts = ConversionOptions(**{**options.__dict__, "profile": cand})
            chosen = (cand.custom_mask_dpi, cand.custom_bg_dpi, cand.jpeg_quality, cand.jpx_rate)
            if estimate_pdf_size_bytes(info, cand_opts) <= limit_bytes:
                tuned = prof.clone()
                tuned.resolution_mode = ResolutionMode.AUTO
                tuned.custom_mask_dpi = cand.custom_mask_dpi
                tuned.custom_bg_dpi = cand.custom_bg_dpi
                tuned.jpeg_quality = cand.jpeg_quality
                tuned.jpx_rate = cand.jpx_rate
                return (
                    ConversionOptions(**{**options.__dict__, "profile": tuned}),
                    f"Auto-tuned ≤ {prof.target_max_mb:g} MB ({tuned.custom_bg_dpi} DPI, Q={tuned.jpeg_quality})",
                )

        tuned = prof.clone()
        tuned.resolution_mode = ResolutionMode.AUTO
        tuned.custom_mask_dpi, tuned.custom_bg_dpi, tuned.jpeg_quality, tuned.jpx_rate = chosen
        return (
            ConversionOptions(**{**options.__dict__, "profile": tuned}),
            f"Auto-tuned ≤ {prof.target_max_mb:g} MB ({tuned.custom_bg_dpi} DPI, Q={tuned.jpeg_quality})",
        )

    def _render_downsampled_1bit_g4_pdf(
        self,
        djvu_path: Path,
        page_number: int,
        w_px: int,
        h_px: int,
        source_dpi: int,
        target_dpi: int,
        w_pt: float,
        h_pt: float,
        threshold: int = 182,
        despeckle: bool = False,
        invert: bool = False,
        draw_box: Optional[Tuple[float, float, float, float]] = None,
        allow_upscale: bool = False,
    ) -> Optional[bytes]:
        """Render a scaled 1-bit page encoded as genuine `/CCITTFaxDecode` Group 4."""
        try:
            raw_ratio = target_dpi / float(max(1, source_dpi))
            ratio = raw_ratio if allow_upscale else min(1.0, raw_ratio)
            rw, rh = self._clamp_scaled_dims(w_px, h_px, ratio, min_px=64)
            pil_img = self.render_page_image(djvu_path, page_number, max_width=rw, max_height=rh)
            gray = pil_img.convert("L")
            bw = gray.point(lambda x: 255 if x > threshold else 0, mode="1")
            if despeckle:
                bw = despeckle_1bit(bw)
            if invert:
                bw = invert_image(bw)
            return build_1bit_g4_pdf_bytes(bw, w_pt, h_pt, draw_box=draw_box)
        except Exception:
            return None

    def _render_mrc_page(
        self,
        djvu_path: Path,
        page_info: PageLayerInfo,
        effective_quality: QualityPreset,
        options: ConversionOptions,
        dpi: int,
        w_px: int,
        h_px: int,
        src_w_pt: float,
        src_h_pt: float,
    ) -> Optional[_PageRenderOutcome]:
        """
        Reconstruct a compound DjVu page (`Sjbz` + `BG44`/`BGjp`/`FG44`/`FGbz`) as a genuine
        2-layer or 3-layer MRC PDF page respecting profile DPI, codec, color, cleanup, and page box.
        """
        pno = page_info.page_number
        prof = options.profile
        is_legacy = prof.pdf_compatibility == PdfCompatibility.LEGACY_1_4
        allow_jpx = options.use_jpeg2000 and (not is_legacy) and prof.continuous_codec in (
            ContinuousCodec.AUTO,
            ContinuousCodec.JPEG2000,
        )
        codec_mode = "jpeg" if is_legacy and prof.continuous_codec in (ContinuousCodec.AUTO, ContinuousCodec.JPEG2000) else prof.continuous_codec.value

        out_w_pt, out_h_pt, draw_box = resolve_target_page_box(
            src_w_pt,
            src_h_pt,
            page_size_mode=prof.page_size_mode.value,
            custom_w_mm=prof.custom_page_width_mm,
            custom_h_mm=prof.custom_page_height_mm,
            auto_rotate_landscape=prof.auto_rotate_landscape,
            margin_mm=prof.margin_mm,
        )

        try:
            manual_dpi = prof.resolve_manual_dpi(dpi)

            # 1. Extract 1-bit foreground text/line-art mask
            if manual_dpi is not None:
                mask_target_dpi = manual_dpi
                need_native_mask = abs(mask_target_dpi - dpi) <= 5
            else:
                preset_mask_dpi = {
                    QualityPreset.MATCH_SOURCE: max(dpi, 300),
                    QualityPreset.HIGH: max(min(dpi, 600), 300),
                    QualityPreset.STANDARD: min(dpi, 300),
                    QualityPreset.COMPACT: min(dpi, 220),
                    QualityPreset.ULTRA_COMPACT: min(dpi, 165),
                    QualityPreset.CUSTOM: min(dpi, 300),
                }[effective_quality]
                mask_target_dpi = min(dpi, prof.custom_mask_dpi) if prof.custom_mask_dpi > 0 else preset_mask_dpi
                need_native_mask = mask_target_dpi >= dpi - 10

            if need_native_mask:
                mask_pil = self.render_page_image(
                    djvu_path, pno, max_width=0, max_height=0, mode="mask", fmt="pbm"
                ).convert("1")
            else:
                m_ratio = mask_target_dpi / float(max(1, dpi))
                mw, mh = self._clamp_scaled_dims(w_px, h_px, m_ratio, min_px=64)
                mask_gray = self.render_page_image(
                    djvu_path, pno, max_width=mw, max_height=mh, mode="mask", fmt="pgm"
                ).convert("L")
                thresh = 192 if effective_quality == QualityPreset.ULTRA_COMPACT else 178
                mask_pil = mask_gray.point(lambda v: 255 if v > thresh else 0, mode="1")

            if prof.despeckle:
                mask_pil = despeckle_1bit(mask_pil)

            # 2. Extract smooth background layer
            native_bg_dpi = dpi
            if page_info.bg_width > 0 and w_px > 0:
                native_bg_dpi = max(24, int(round(dpi * (page_info.bg_width / float(w_px)))))
            else:
                native_bg_dpi = max(36, min(dpi, int(round(dpi / 2.5))))

            bg_dpi_cap, bg_jpeg_q, bg_jpx_rate, bg_chroma = {
                QualityPreset.MATCH_SOURCE: (min(native_bg_dpi, 150), 84, 28.0, 7),
                QualityPreset.HIGH: (min(native_bg_dpi, 150), 84, 28.0, 7),
                QualityPreset.STANDARD: (min(native_bg_dpi, 100), 70, 48.0, 9),
                QualityPreset.COMPACT: (min(native_bg_dpi, 72), 54, 82.0, 12),
                QualityPreset.ULTRA_COMPACT: (min(native_bg_dpi, 50), 38, 130.0, 15),
                QualityPreset.CUSTOM: (min(native_bg_dpi, 100), 72, 48.0, 9),
            }[effective_quality]

            if manual_dpi is not None:
                bg_dpi_cap = max(24, min(manual_dpi, int(round(native_bg_dpi * (manual_dpi / float(max(1, dpi)))))))
                bg_ratio = bg_dpi_cap / float(max(1, dpi))
            else:
                if prof.custom_bg_dpi > 0:
                    bg_dpi_cap = min(dpi, prof.custom_bg_dpi)
                bg_ratio = min(1.0, bg_dpi_cap / float(max(1, dpi)))

            if prof.jpeg_quality > 0:
                bg_jpeg_q = prof.jpeg_quality
            if prof.jpx_rate > 0:
                bg_jpx_rate = prof.jpx_rate

            bg_whiten = self._resolve_whiten_params(prof, effective_quality, is_mrc_bg=True)
            bw_px, bh_px = self._clamp_scaled_dims(w_px, h_px, bg_ratio, min_px=24)

            has_any_bg = page_info.has_iw44 or page_info.has_bgjp
            if has_any_bg:
                bg_pil = self.render_page_image(
                    djvu_path, pno, max_width=bw_px, max_height=bh_px, mode="background", fmt="pnm"
                )
            else:
                bg_pil = Image.new("L", (8, 8), 255)

            force_gray = prof.color_mode == ColorMode.GRAYSCALE
            force_rgb = prof.color_mode == ColorMode.COLOR

            bg_enc = encode_continuous_tone_stream(
                bg_pil,
                jpeg_quality=bg_jpeg_q,
                jpx_rate=bg_jpx_rate,
                allow_jpx=allow_jpx,
                allow_grayscale=(not force_rgb),
                chroma_threshold=bg_chroma,
                whiten_params=bg_whiten,
                codec_mode=codec_mode,
                force_grayscale=force_gray,
                force_rgb=force_rgb,
                jpeg_subsampling=prof.jpeg_subsampling,
                contrast=prof.contrast,
                gamma=prof.gamma,
                invert=prof.invert_colors,
            )

            # 3. Inspect foreground ink layer
            has_color_fg = (
                page_info.has_fg44
                or page_info.has_fgjp
                or (page_info.has_fgbz and page_info.fg_palette_colors != 1)
            )
            fg_enc = None
            ink_rgb = (255, 255, 255) if prof.invert_colors else (0, 0, 0)

            if has_color_fg:
                fg_dpi = 75 if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH, QualityPreset.STANDARD, QualityPreset.CUSTOM) else 48
                fg_ratio = min(1.0, fg_dpi / float(max(1, dpi)))
                fw_px = max(24, int(round(w_px * fg_ratio)))
                fh_px = max(24, int(round(h_px * fg_ratio)))
                fg_pil = self.render_page_image(
                    djvu_path, pno, max_width=fw_px, max_height=fh_px, mode="foreground", fmt="pnm"
                )
                tol = 42 if effective_quality == QualityPreset.ULTRA_COMPACT else 28
                is_single_ink, ink_rgb = analyze_mrc_foreground(fg_pil, mask_pil, uniform_tolerance=tol)
                if force_gray:
                    luma = int(round(0.299 * ink_rgb[0] + 0.587 * ink_rgb[1] + 0.114 * ink_rgb[2]))
                    ink_rgb = (luma, luma, luma)
                if prof.invert_colors:
                    ink_rgb = (255 - ink_rgb[0], 255 - ink_rgb[1], 255 - ink_rgb[2])
                if not is_single_ink:
                    fg_q = prof.jpeg_quality if prof.jpeg_quality > 0 else (72 if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH) else 52)
                    fg_jpx = prof.jpx_rate if prof.jpx_rate > 0 else (45.0 if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH) else 85.0)
                    fg_enc = encode_continuous_tone_stream(
                        fg_pil,
                        jpeg_quality=fg_q,
                        jpx_rate=fg_jpx,
                        allow_jpx=allow_jpx,
                        allow_grayscale=(not force_rgb),
                        chroma_threshold=10,
                        codec_mode=codec_mode,
                        force_grayscale=force_gray,
                        force_rgb=force_rgb,
                        jpeg_subsampling=prof.jpeg_subsampling,
                        invert=prof.invert_colors,
                    )

            mrc_bytes = build_mrc_page_pdf_bytes(
                bg_enc=bg_enc,
                mask_1bit=mask_pil,
                w_pt=out_w_pt,
                h_pt=out_h_pt,
                fg_uniform_rgb=ink_rgb,
                fg_enc=fg_enc,
                draw_box=draw_box,
            )
            used_jpx = (bg_enc.pdf_filter == "JPXDecode") or (
                fg_enc is not None and fg_enc.pdf_filter == "JPXDecode"
            )
            out_mrc_dpi = manual_dpi if manual_dpi is not None else (mask_target_dpi if not need_native_mask else dpi)
            return _PageRenderOutcome(
                subpages=[_SubPageResult(pdf_bytes=mrc_bytes, crop_norm=(0.0, 0.0, 1.0, 1.0), draw_box=draw_box, dpi=out_mrc_dpi)],
                fell_back=False,
                used_mrc=True,
                used_jpx=used_jpx,
                tags=["MRC"],
            )
        except Exception:
            return None

    def _encode_processed_pil_subpage(
        self,
        sub_img: Image.Image,
        crop_norm: Tuple[float, float, float, float],
        src_w_pt: float,
        src_h_pt: float,
        effective_quality: QualityPreset,
        options: ConversionOptions,
        eff_dpi: int,
        need_raster_only: bool = False,
    ) -> Tuple[_SubPageResult, bool, bool, List[str]]:
        """
        Apply color mode (1-bit B&W, Grayscale, RGB, Auto), cleanup (contrast, gamma, whitening,
        despeckle, invert), page size normalization, and PDF/raster encoding to a single sub-page.
        Returns `(subpage_result, used_jpx, used_binarized, tags)`.
        """
        prof = options.profile
        is_legacy = prof.pdf_compatibility == PdfCompatibility.LEGACY_1_4
        allow_jpx = options.use_jpeg2000 and (not is_legacy) and prof.continuous_codec in (
            ContinuousCodec.AUTO,
            ContinuousCodec.JPEG2000,
        )
        codec_mode = "jpeg" if is_legacy and prof.continuous_codec in (ContinuousCodec.AUTO, ContinuousCodec.JPEG2000) else prof.continuous_codec.value

        cx0, cy0, cx1, cy1 = crop_norm
        sub_w_pt = max(16.0, src_w_pt * max(0.05, cx1 - cx0))
        sub_h_pt = max(16.0, src_h_pt * max(0.05, cy1 - cy0))
        out_w_pt, out_h_pt, draw_box = resolve_target_page_box(
            sub_w_pt,
            sub_h_pt,
            page_size_mode=prof.page_size_mode.value,
            custom_w_mm=prof.custom_page_width_mm,
            custom_h_mm=prof.custom_page_height_mm,
            auto_rotate_landscape=prof.auto_rotate_landscape,
            margin_mm=prof.margin_mm,
        )

        work = sub_img
        tags: List[str] = []

        # Pre-binarization contrast/gamma enhancement if tonal
        if work.mode != "1" and (abs(prof.contrast - 1.0) > 0.02 or abs(prof.gamma - 1.0) > 0.02):
            work = adjust_contrast_gamma(work, contrast=prof.contrast, gamma=prof.gamma)

        # Case A: Forced 1-bit B&W OR Ultra Compact smart text binarization
        wants_bw = prof.color_mode == ColorMode.BW_1BIT
        if wants_bw:
            if work.mode == "1":
                bw_im = work
                did_bin = True
            else:
                bw_im, did_bin = binarize_image(
                    work,
                    method=prof.binarize_method.value,
                    fixed_threshold=prof.bw_threshold,
                    adaptive_offset=prof.bw_adaptive_offset,
                )
            if did_bin and bw_im is not None:
                if prof.despeckle:
                    bw_im = despeckle_1bit(bw_im)
                if prof.invert_colors:
                    bw_im = invert_image(bw_im)
                tags.append(f"1-bit ({prof.binarize_method.value})")
                if need_raster_only:
                    return (
                        _SubPageResult(pdf_bytes=b"", crop_norm=crop_norm, draw_box=draw_box, raster_img=bw_im, dpi=eff_dpi),
                        False,
                        True,
                        tags,
                    )
                pdf_b = build_1bit_g4_pdf_bytes(bw_im, out_w_pt, out_h_pt, draw_box=draw_box)
                return (
                    _SubPageResult(pdf_bytes=pdf_b, crop_norm=crop_norm, draw_box=draw_box, dpi=eff_dpi),
                    False,
                    True,
                    tags,
                )

        # Case B: Already 1-bit image (e.g. pure bitonal source or mask-only)
        if work.mode == "1" and prof.color_mode != ColorMode.COLOR:
            bw_im = work
            if prof.despeckle:
                bw_im = despeckle_1bit(bw_im)
            if prof.invert_colors:
                bw_im = invert_image(bw_im)
            if need_raster_only:
                return (
                    _SubPageResult(pdf_bytes=b"", crop_norm=crop_norm, draw_box=draw_box, raster_img=bw_im, dpi=eff_dpi),
                    False,
                    False,
                    tags,
                )
            pdf_b = build_1bit_g4_pdf_bytes(bw_im, out_w_pt, out_h_pt, draw_box=draw_box)
            return (
                _SubPageResult(pdf_bytes=pdf_b, crop_norm=crop_norm, draw_box=draw_box, dpi=eff_dpi),
                False,
                False,
                tags,
            )

        # Case C: Ultra Compact automatic text binarization (when ColorMode is AUTO)
        if (
            effective_quality == QualityPreset.ULTRA_COMPACT
            and prof.color_mode == ColorMode.AUTO
            and is_text_like_wavelet_page(work)
        ):
            bw_im = adaptive_binarize_pil(work, window_radius=15, offset=prof.bw_adaptive_offset)
            if prof.despeckle:
                bw_im = despeckle_1bit(bw_im)
            if prof.invert_colors:
                bw_im = invert_image(bw_im)
            tags.append("1-bit cleanup")
            if need_raster_only:
                return (
                    _SubPageResult(pdf_bytes=b"", crop_norm=crop_norm, draw_box=draw_box, raster_img=bw_im, dpi=eff_dpi),
                    False,
                    True,
                    tags,
                )
            pdf_b = build_1bit_g4_pdf_bytes(bw_im, out_w_pt, out_h_pt, draw_box=draw_box)
            return (
                _SubPageResult(pdf_bytes=pdf_b, crop_norm=crop_norm, draw_box=draw_box, dpi=eff_dpi),
                False,
                True,
                tags,
            )

        # Case D: Continuous-tone (Grayscale / Color / Auto)
        jpeg_q, jpx_rate, chroma_thr = {
            QualityPreset.MATCH_SOURCE: (90, 48.0, 6),
            QualityPreset.HIGH: (90, 48.0, 6),
            QualityPreset.STANDARD: (74, 72.0, 9),
            QualityPreset.COMPACT: (52, 105.0, 12),
            QualityPreset.ULTRA_COMPACT: (42, 115.0, 14),
            QualityPreset.CUSTOM: (74, 72.0, 9),
        }[effective_quality]
        if prof.jpeg_quality > 0:
            jpeg_q = prof.jpeg_quality
        if prof.jpx_rate > 0:
            jpx_rate = prof.jpx_rate

        whiten_p = self._resolve_whiten_params(prof, effective_quality, is_mrc_bg=False)
        force_gray = prof.color_mode == ColorMode.GRAYSCALE
        force_rgb = prof.color_mode == ColorMode.COLOR

        if need_raster_only:
            out_im = work
            if force_gray:
                out_im = out_im.convert("L")
            elif force_rgb:
                out_im = out_im.convert("RGB")
            elif out_im.mode not in ("L", "RGB"):
                out_im = out_im.convert("RGB")
            if whiten_p is not None:
                out_im = whiten_paper_background(out_im, white_point=whiten_p[0], soft_knee=whiten_p[1])
            if prof.invert_colors:
                out_im = invert_image(out_im)
            return (
                _SubPageResult(pdf_bytes=b"", crop_norm=crop_norm, draw_box=draw_box, raster_img=out_im, dpi=eff_dpi),
                False,
                False,
                tags,
            )

        enc = encode_continuous_tone_stream(
            work,
            jpeg_quality=jpeg_q,
            jpx_rate=jpx_rate,
            allow_jpx=allow_jpx,
            allow_grayscale=(not force_rgb),
            chroma_threshold=chroma_thr,
            whiten_params=whiten_p,
            codec_mode=codec_mode,
            force_grayscale=force_gray,
            force_rgb=force_rgb,
            jpeg_subsampling=prof.jpeg_subsampling,
            contrast=1.0,  # Already applied above
            gamma=1.0,
            invert=prof.invert_colors,
        )
        if enc.pdf_filter == "FlateDecode":
            tags.append("Lossless")
        elif enc.pdf_filter == "JPXDecode":
            tags.append("JPX")
        pdf_b = build_continuous_tone_pdf_bytes(enc, out_w_pt, out_h_pt, draw_box=draw_box)
        return (
            _SubPageResult(pdf_bytes=pdf_b, crop_norm=crop_norm, draw_box=draw_box, dpi=eff_dpi),
            (enc.pdf_filter == "JPXDecode"),
            False,
            tags,
        )

    def _render_single_page_pdf_bytes(
        self,
        djvu_path: Path,
        page_info: PageLayerInfo,
        effective_quality: QualityPreset,
        options: ConversionOptions,
        need_raster_only: bool = False,
    ) -> _PageRenderOutcome:
        """Render one DjVu page (into 1 or 2 subpages if spread-split) honoring all OutputProfile options."""
        pno = page_info.page_number
        prof = options.profile
        dpi = page_info.dpi if (page_info.has_dpi_metadata and 36 <= page_info.dpi <= 2400) else 300
        w_px = max(1, page_info.width)
        h_px = max(1, page_info.height)
        src_w_pt = w_px * 72.0 / dpi
        src_h_pt = h_px * 72.0 / dpi

        has_geom = self._needs_geometry_pipeline(prof)
        has_box = self._needs_page_box_transform(prof)
        out_w_pt, out_h_pt, draw_box = resolve_target_page_box(
            src_w_pt,
            src_h_pt,
            page_size_mode=prof.page_size_mode.value,
            custom_w_mm=prof.custom_page_width_mm,
            custom_h_mm=prof.custom_page_height_mm,
            auto_rotate_landscape=prof.auto_rotate_landscape,
            margin_mm=prof.margin_mm,
        )

        ddjvu_exe = self._tool("ddjvu")

        def run_ddjvu_pdf(extra_args: List[str]) -> Optional[bytes]:
            with tempfile.TemporaryDirectory(prefix="djvu2pdf_p_") as tmpdir:
                tmp_pdf = os.path.join(tmpdir, f"p{pno}.pdf")
                cmd = [ddjvu_exe, f"-page={pno}", "-format=pdf"] + extra_args + [str(djvu_path), tmp_pdf]
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=90.0,
                    creationflags=CREATE_NO_WINDOW,
                )
                if proc.returncode == 0 and os.path.isfile(tmp_pdf) and os.path.getsize(tmp_pdf) > 0:
                    return Path(tmp_pdf).read_bytes()
            return None

        # --- Special Path: MRC Mask-Only (Extract 1-bit foreground text mask & drop background) ---
        manual_dpi = prof.resolve_manual_dpi(dpi)
        if prof.mrc_mode == MrcMode.MASK_ONLY and page_info.has_sjbz:
            if manual_dpi is not None:
                mask_cap = manual_dpi
                use_native_mask = abs(mask_cap - dpi) <= 5
            else:
                mask_cap = prof.custom_mask_dpi if prof.custom_mask_dpi > 0 else dpi
                use_native_mask = mask_cap >= dpi - 10

            if use_native_mask:
                mask_im = self.render_page_image(
                    djvu_path, pno, max_width=0, max_height=0, mode="mask", fmt="pbm"
                ).convert("1")
                eff_dpi = dpi
            else:
                raw_ratio = mask_cap / float(max(1, dpi))
                ratio = raw_ratio if manual_dpi is not None else min(1.0, raw_ratio)
                mw, mh = self._clamp_scaled_dims(w_px, h_px, ratio, min_px=64)
                mask_g = self.render_page_image(
                    djvu_path, pno, max_width=mw, max_height=mh, mode="mask", fmt="pgm"
                ).convert("L")
                mask_im = mask_g.point(lambda v: 255 if v > 178 else 0, mode="1")
                eff_dpi = mask_cap

            parts, g_tags = self._apply_geometry_and_spread(mask_im, prof) if has_geom else ([(mask_im, (0.0, 0.0, 1.0, 1.0))], [])
            subs: List[_SubPageResult] = []
            for p_img, c_norm in parts:
                sub_res, _, _, _ = self._encode_processed_pil_subpage(
                    p_img, c_norm, src_w_pt, src_h_pt, effective_quality, options, eff_dpi, need_raster_only=need_raster_only
                )
                subs.append(sub_res)
            return _PageRenderOutcome(subpages=subs, used_binarized=True, tags=["Mask-only"] + g_tags)

        # --- Path 1: Pure 1-bit Bitonal JB2 Page (fast path when no geometry/raster-only/color-override) ---
        if (
            page_info.is_pure_bitonal
            and not need_raster_only
            and not has_geom
            and prof.color_mode != ColorMode.COLOR
        ):
            target_mask_dpi = manual_dpi if manual_dpi is not None else (
                prof.custom_mask_dpi if prof.custom_mask_dpi > 0 else {
                    QualityPreset.MATCH_SOURCE: dpi,
                    QualityPreset.HIGH: dpi,
                    QualityPreset.STANDARD: 240,
                    QualityPreset.COMPACT: 160,
                    QualityPreset.ULTRA_COMPACT: 130,
                    QualityPreset.CUSTOM: dpi,
                }[effective_quality]
            )
            use_native_bitonal = (
                abs(target_mask_dpi - dpi) <= 5
                if manual_dpi is not None
                else (dpi <= target_mask_dpi + 15)
            )

            can_use_ddjvu_direct = (
                page_info.has_dpi_metadata
                and not has_box
                and not prof.despeckle
                and not prof.invert_colors
            )
            native_bytes = run_ddjvu_pdf([]) if (can_use_ddjvu_direct and (use_native_bitonal or manual_dpi is None)) else None
            if native_bytes is None and (use_native_bitonal or manual_dpi is None):
                try:
                    pbm_im = self.render_page_image(
                        djvu_path, pno, max_width=0, max_height=0, mode="mask", fmt="pbm"
                    ).convert("1")
                    if prof.despeckle:
                        pbm_im = despeckle_1bit(pbm_im)
                    if prof.invert_colors:
                        pbm_im = invert_image(pbm_im)
                    native_bytes = build_1bit_g4_pdf_bytes(pbm_im, out_w_pt, out_h_pt, draw_box=draw_box)
                except Exception:
                    native_bytes = None

            if use_native_bitonal and native_bytes:
                return _PageRenderOutcome(
                    subpages=[_SubPageResult(pdf_bytes=native_bytes, draw_box=draw_box, dpi=dpi)]
                )

            thresh = 190 if effective_quality == QualityPreset.ULTRA_COMPACT else 182
            compact_g4 = self._render_downsampled_1bit_g4_pdf(
                djvu_path,
                pno,
                w_px,
                h_px,
                dpi,
                target_mask_dpi,
                out_w_pt,
                out_h_pt,
                threshold=thresh,
                despeckle=prof.despeckle,
                invert=prof.invert_colors,
                draw_box=draw_box,
                allow_upscale=(manual_dpi is not None),
            )
            if manual_dpi is not None and compact_g4:
                return _PageRenderOutcome(
                    subpages=[_SubPageResult(pdf_bytes=compact_g4, draw_box=draw_box, dpi=target_mask_dpi)]
                )
            if native_bytes and compact_g4:
                best = compact_g4 if len(compact_g4) < len(native_bytes) else native_bytes
                out_d = target_mask_dpi if best is compact_g4 else dpi
                return _PageRenderOutcome(subpages=[_SubPageResult(pdf_bytes=best, draw_box=draw_box, dpi=out_d)])
            if compact_g4 or native_bytes:
                return _PageRenderOutcome(
                    subpages=[_SubPageResult(pdf_bytes=(compact_g4 or native_bytes), draw_box=draw_box, dpi=target_mask_dpi)]
                )

        # --- Path 2: Compound MRC Page (`Sjbz` mask + continuous-tone layers) ---
        use_mrc = (
            not need_raster_only
            and not has_geom
            and page_info.is_mrc_compound
            and options.preserve_mrc_layers
            and prof.mrc_mode == MrcMode.PRESERVE
            and prof.color_mode != ColorMode.BW_1BIT
        )
        if use_mrc:
            mrc_outcome = self._render_mrc_page(
                djvu_path=djvu_path,
                page_info=page_info,
                effective_quality=effective_quality,
                options=options,
                dpi=dpi,
                w_px=w_px,
                h_px=h_px,
                src_w_pt=src_w_pt,
                src_h_pt=src_h_pt,
            )
            if mrc_outcome is not None:
                return mrc_outcome

        # --- Path 3: Match Source direct native BGjp / blank page (when no custom transforms) ---
        if (
            not need_raster_only
            and not has_geom
            and not has_box
            and effective_quality == QualityPreset.MATCH_SOURCE
            and page_info.can_match_source_natively
            and not page_info.has_iw44
            and prof.color_mode == ColorMode.AUTO
            and prof.continuous_codec == ContinuousCodec.AUTO
            and prof.paper_whitening in ("auto", "off")
            and abs(prof.contrast - 1.0) <= 0.02
            and abs(prof.gamma - 1.0) <= 0.02
            and not prof.invert_colors
            and not prof.has_manual_resolution
            and prof.custom_bg_dpi == 0
            and prof.jpeg_quality == 0
        ):
            native_jpg_pdf = run_ddjvu_pdf(["-quality=92"])
            if native_jpg_pdf:
                return _PageRenderOutcome(
                    subpages=[_SubPageResult(pdf_bytes=native_jpg_pdf, draw_box=draw_box, dpi=dpi)]
                )

        # --- Path 4: General Composite Raster Pipeline (IW44, Flattened MRC, B&W, Geometry, TIFF/CBZ) ---
        try:
            if manual_dpi is not None:
                target_dpi = manual_dpi
                use_native_raster = abs(target_dpi - dpi) <= 5
            elif prof.color_mode == ColorMode.BW_1BIT:
                default_dpi = {
                    QualityPreset.MATCH_SOURCE: dpi,
                    QualityPreset.HIGH: dpi,
                    QualityPreset.STANDARD: min(dpi, 240),
                    QualityPreset.COMPACT: min(dpi, 180),
                    QualityPreset.ULTRA_COMPACT: min(dpi, 160),
                    QualityPreset.CUSTOM: min(dpi, 240),
                }[effective_quality]
                target_dpi = min(dpi, prof.custom_mask_dpi) if prof.custom_mask_dpi > 0 else default_dpi
                use_native_raster = target_dpi >= dpi - 5
            else:
                default_dpi = {
                    QualityPreset.MATCH_SOURCE: dpi,
                    QualityPreset.HIGH: dpi,
                    QualityPreset.STANDARD: min(dpi, 200),
                    QualityPreset.COMPACT: min(dpi, 130),
                    QualityPreset.ULTRA_COMPACT: min(dpi, 220 if prof.color_mode == ColorMode.AUTO else 110),
                    QualityPreset.CUSTOM: min(dpi, 200),
                }[effective_quality]
                target_dpi = min(dpi, prof.custom_bg_dpi) if prof.custom_bg_dpi > 0 else default_dpi
                use_native_raster = target_dpi >= dpi - 5

            if page_info.is_pure_bitonal and use_native_raster:
                pil_img = self.render_page_image(djvu_path, pno, max_width=0, max_height=0, mode="mask", fmt="pbm")
            elif use_native_raster:
                pil_img = self.render_page_image(djvu_path, pno, max_width=0, max_height=0)
            else:
                raw_s_ratio = target_dpi / float(max(1, dpi))
                s_ratio = raw_s_ratio if manual_dpi is not None else min(1.0, raw_s_ratio)
                rw, rh = self._clamp_scaled_dims(w_px, h_px, s_ratio, min_px=64)
                pil_img = self.render_page_image(djvu_path, pno, max_width=rw, max_height=rh)

            # In Ultra Compact non-B&W mode, downsample photo pages further after geometry
            parts, g_tags = self._apply_geometry_and_spread(pil_img, prof) if has_geom else ([(pil_img, (0.0, 0.0, 1.0, 1.0))], [])

            subs: List[_SubPageResult] = []
            any_jpx = False
            any_bin = False
            all_tags: List[str] = list(g_tags)

            for p_img, c_norm in parts:
                work_part = p_img
                if (
                    effective_quality == QualityPreset.ULTRA_COMPACT
                    and prof.color_mode == ColorMode.AUTO
                    and not prof.has_manual_resolution
                    and prof.custom_bg_dpi == 0
                    and work_part.mode != "1"
                    and not is_text_like_wavelet_page(work_part)
                    and target_dpi > 105
                ):
                    uc_scale = 100.0 / float(max(1, target_dpi))
                    uw = max(64, int(round(work_part.width * uc_scale)))
                    uh = max(64, int(round(work_part.height * uc_scale)))
                    work_part = work_part.resize((uw, uh), Image.Resampling.LANCZOS)

                sub_res, u_jpx, u_bin, s_tags = self._encode_processed_pil_subpage(
                    work_part,
                    c_norm,
                    src_w_pt,
                    src_h_pt,
                    effective_quality,
                    options,
                    eff_dpi=target_dpi,
                    need_raster_only=need_raster_only,
                )
                subs.append(sub_res)
                any_jpx = any_jpx or u_jpx
                any_bin = any_bin or u_bin
                for t in s_tags:
                    if t not in all_tags:
                        all_tags.append(t)

            return _PageRenderOutcome(
                subpages=subs,
                fell_back=(not page_info.has_dpi_metadata),
                used_jpx=any_jpx,
                used_binarized=any_bin,
                tags=all_tags,
            )
        except Exception:
            if not need_raster_only:
                fb_bytes = run_ddjvu_pdf(["-quality=75"])
                if fb_bytes:
                    return _PageRenderOutcome(
                        subpages=[_SubPageResult(pdf_bytes=fb_bytes, draw_box=(0.0, 0.0, src_w_pt, src_h_pt), dpi=dpi)],
                        fell_back=True,
                    )
            raise

    def render_output_preview_page(
        self,
        info: DjVuFileInfo,
        page_number: int,
        options: ConversionOptions,
        max_display_px: int = 1100,
    ) -> Tuple[Image.Image, int, str]:
        """
        Render a single page through the exact active OutputProfile pipeline for live WYSIWYG
        preview in the right-hand inspector. Returns `(preview_pil_img, encoded_bytes, tag_summary)`.
        """
        page_info = next((p for p in info.pages if p.page_number == page_number), None)
        if page_info is None:
            page_info = PageLayerInfo(page_number=page_number, has_iw44=True)

        prof = options.profile
        requested_q = options.quality
        effective_q = (
            QualityPreset.HIGH
            if requested_q == QualityPreset.MATCH_SOURCE and not info.can_match_source
            else requested_q
        )

        if prof.output_format == OutputFormat.TXT:
            pdata = self.extract_page_text(info.path, page_number, page_info.width, page_info.height)
            txt_bytes = pdata.plain_text.encode("utf-8")
            src_img = self.render_page_image(info.path, page_number, max_width=max_display_px, max_height=max_display_px)
            return src_img, len(txt_bytes), f"TXT • {len(pdata.plain_text):,} chars"

        if prof.output_format in (OutputFormat.CBZ, OutputFormat.TIFF):
            outcome = self._render_single_page_pdf_bytes(
                info.path, page_info, effective_q, options, need_raster_only=True
            )
            sub = outcome.subpages[0]
            im = sub.raster_img or self.render_page_image(info.path, page_number, max_width=max_display_px, max_height=max_display_px)
            buf = io.BytesIO()
            if prof.output_format == OutputFormat.CBZ:
                fmt = (prof.cbz_image_format or "jpeg").upper()
                if fmt == "JPEG":
                    im_s = im.convert("L") if im.mode == "1" else (im if im.mode in ("L", "RGB") else im.convert("RGB"))
                    im_s.save(buf, format="JPEG", quality=max(25, min(96, prof.cbz_quality)), optimize=True)
                elif fmt == "WEBP":
                    im_s = im if im.mode in ("L", "RGB") else im.convert("RGB")
                    im_s.save(buf, format="WEBP", quality=max(25, min(96, prof.cbz_quality)))
                else:
                    im.save(buf, format="PNG", optimize=True)
                encoded_len = len(buf.getvalue())
                buf.seek(0)
                disp = Image.open(buf)
                disp.load()
                tag = f"CBZ ({fmt})"
            else:
                comp = prof.tiff_compression
                if comp == "auto":
                    comp = "group4" if im.mode == "1" else "tiff_lzw"
                elif comp == "lzw":
                    comp = "tiff_lzw"
                im_s = im.convert("1") if comp == "group4" else im
                im_s.save(buf, format="TIFF", compression=comp)
                encoded_len = len(buf.getvalue())
                disp = im_s.convert("RGB") if im_s.mode == "1" else im_s
                tag = f"TIFF ({comp})"
            if prof.has_manual_resolution and sub.dpi > 0:
                tag = f"{tag} • {sub.dpi} DPI"
            if max(disp.size) > max_display_px:
                disp.thumbnail((max_display_px, max_display_px), Image.Resampling.LANCZOS)
            return disp, encoded_len, tag

        # PDF live preview: build actual single-page PDF and rasterize it back via PyMuPDF
        outcome = self._render_single_page_pdf_bytes(info.path, page_info, effective_q, options)
        total_pdf_bytes = sum(len(s.pdf_bytes) for s in outcome.subpages)
        first_pdf = outcome.subpages[0].pdf_bytes
        pdoc = fitz.open("pdf", first_pdf)
        try:
            pg = pdoc[0]
            scale = min(3.0, max_display_px / max(1.0, max(pg.rect.width, pg.rect.height)))
            pix = pg.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            disp = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        finally:
            pdoc.close()

        tag_parts: List[str] = []
        if prof.has_manual_resolution and outcome.subpages and outcome.subpages[0].dpi > 0:
            tag_parts.append(f"{outcome.subpages[0].dpi} DPI")
        if outcome.used_mrc:
            tag_parts.append("MRC")
        if outcome.used_jpx:
            tag_parts.append("JPX")
        if outcome.used_binarized:
            tag_parts.append("1-bit")
        for t in outcome.tags:
            if t not in tag_parts:
                tag_parts.append(t)
        if len(outcome.subpages) > 1:
            tag_parts.append(f"{len(outcome.subpages)} split pages")
        tag_str = " • ".join(tag_parts[:3]) if tag_parts else effective_q.label
        return disp, total_pdf_bytes, tag_str

    @staticmethod
    def _remap_toc_for_page_map(
        toc: List[List],
        src_to_out: Dict[int, int],
        max_out_page: int,
    ) -> List[List]:
        """Remap 1-based TOC page numbers through `src_to_out` (for page ranges or spread splits)."""
        if not toc or not src_to_out:
            return []
        sorted_srcs = sorted(src_to_out.keys())
        remapped: List[List] = []
        for entry in toc:
            lvl, title, orig_p = entry[0], entry[1], int(entry[2])
            if orig_p in src_to_out:
                target_p = src_to_out[orig_p]
            else:
                # Find nearest included page >= orig_p, else skip if out of range
                nxt = next((p for p in sorted_srcs if p >= orig_p), None)
                if nxt is None or orig_p < sorted_srcs[0] - 2:
                    continue
                target_p = src_to_out[nxt]
            target_p = max(1, min(max_out_page, target_p))
            remapped.append([lvl, title, target_p])
        return remapped

    @staticmethod
    def _apply_pdf_document_settings(
        doc: fitz.Document,
        prof: OutputProfile,
        default_title: str,
        start_page_offset: int = 0,
    ) -> None:
        """Apply metadata, viewer preferences, page labels, and PDF/A-2b OutputIntent to `doc`."""
        title = "" if prof.strip_metadata else (prof.meta_title.strip() or default_title)
        author = "" if prof.strip_metadata else prof.meta_author.strip()
        subject = "" if prof.strip_metadata else prof.meta_subject.strip()
        keywords = "" if prof.strip_metadata else prof.meta_keywords.strip()

        if prof.strip_metadata:
            doc.set_metadata({})
        else:
            doc.set_metadata({
                "producer": "DjVu to PDF Converter (DjVuLibre + PyMuPDF)",
                "creator": "DjVu to PDF Converter",
                "title": title,
                "author": author,
                "subject": subject,
                "keywords": keywords,
            })

        if prof.initial_page_layout != InitialPageLayout.DEFAULT:
            try:
                doc.set_pagelayout(prof.initial_page_layout.value)
            except Exception:
                pass

        if prof.initial_page_mode != InitialPageMode.DEFAULT:
            try:
                doc.set_pagemode(prof.initial_page_mode.value)
            except Exception:
                pass

        # Page Labels (Roman front matter + Arabic body)
        if prof.front_matter_roman_pages > 0 and len(doc) > 0:
            roman_cnt = prof.front_matter_roman_pages
            labels = []
            if start_page_offset < roman_cnt:
                labels.append({
                    "startpage": 0,
                    "prefix": "",
                    "style": "r",
                    "firstpagenum": start_page_offset + 1,
                })
                arabic_start = roman_cnt - start_page_offset
                if arabic_start < len(doc):
                    labels.append({
                        "startpage": arabic_start,
                        "prefix": "",
                        "style": "D",
                        "firstpagenum": 1,
                    })
            else:
                labels.append({
                    "startpage": 0,
                    "prefix": "",
                    "style": "D",
                    "firstpagenum": (start_page_offset - roman_cnt) + 1,
                })
            try:
                doc.set_page_labels(labels)
            except Exception:
                pass

        if prof.pdf_compatibility == PdfCompatibility.PDFA_2B:
            apply_pdfa_2b_metadata(
                doc,
                title=title or default_title,
                author=author,
                subject=subject,
                keywords=keywords,
            )

    @staticmethod
    def _save_pdf_atomic(
        doc: fitz.Document,
        out_path: Path,
        prof: OutputProfile,
    ) -> bool:
        """Atomically save `doc` honoring PDF compatibility, encryption, and optional qpdf linearization."""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_out_str = tempfile.mkstemp(
            prefix=f".{out_path.stem}_",
            suffix=".tmp.pdf",
            dir=str(out_path.parent),
        )
        os.close(fd)
        tmp_out = Path(tmp_out_str)

        is_legacy = prof.pdf_compatibility == PdfCompatibility.LEGACY_1_4
        is_pdfa = prof.pdf_compatibility == PdfCompatibility.PDFA_2B
        use_objstms = 0 if is_legacy else 1

        save_kwargs: Dict[str, object] = {
            "garbage": 4,
            "deflate": True,
            "deflate_images": True,
            "deflate_fonts": True,
            "use_objstms": use_objstms,
        }

        # PDF/A-2b forbids encryption; otherwise apply AES-256 when requested
        if prof.encrypt_pdf and not is_pdfa and (prof.user_password or prof.owner_password):
            perms = 0
            if prof.allow_print:
                perms |= fitz.PDF_PERM_PRINT
            if prof.allow_copy:
                perms |= fitz.PDF_PERM_COPY | fitz.PDF_PERM_ACCESSIBILITY
            if prof.allow_modify:
                perms |= fitz.PDF_PERM_MODIFY | fitz.PDF_PERM_ANNOTATE
            save_kwargs["encryption"] = fitz.PDF_ENCRYPT_AES_256
            save_kwargs["user_pw"] = prof.user_password or ""
            save_kwargs["owner_pw"] = prof.owner_password or prof.user_password or "owner"
            save_kwargs["permissions"] = perms

        try:
            doc.save(str(tmp_out), **save_kwargs)  # type: ignore[arg-type]
            os.replace(str(tmp_out), str(out_path))
        except Exception:
            if tmp_out.exists():
                try:
                    tmp_out.unlink()
                except OSError:
                    pass
            raise

        linearized = False
        if prof.fast_web_view and not (prof.encrypt_pdf and not is_pdfa):
            linearized = linearize_pdf_with_qpdf(out_path)
        return linearized

    def _convert_to_txt(
        self,
        info: DjVuFileInfo,
        options: ConversionOptions,
        out_path: Path,
        selected_pages: List[int],
        progress_callback: Optional[Callable[[int, int], None]],
        cancel_event: Optional[threading.Event],
        t0: float,
    ) -> ConversionResult:
        res = ConversionResult(output_path=out_path, effective_quality=options.quality)
        text_map = self.extract_text_map(info.path, selected_pages, cancel_event=cancel_event)
        chunks: List[str] = []
        for idx, pno in enumerate(selected_pages, start=1):
            pdata = text_map.get(pno)
            body = pdata.plain_text.strip() if pdata else ""
            chunks.append(f"=== Page {pno} ===\n{body}\n")
            if progress_callback:
                progress_callback(idx, len(selected_pages))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(chunks), encoding="utf-8")
        res.output_paths = [out_path]
        res.output_size_bytes = out_path.stat().st_size
        res.output_page_count = len(selected_pages)
        res.preserved_text_pages = len(text_map)
        res.text_preserved = PreservedState.YES if text_map else PreservedState.NONE_IN_SOURCE
        res.bookmarks_preserved = PreservedState.DISABLED
        res.notes = (
            f"Exported TXT ({len(text_map)}/{len(selected_pages)} pages with text)"
            if text_map
            else "Exported TXT (no embedded searchable text in source)"
        )
        res.elapsed_seconds = time.perf_counter() - t0
        return res

    def _convert_to_raster_archive(
        self,
        info: DjVuFileInfo,
        options: ConversionOptions,
        out_path: Path,
        page_infos: List[PageLayerInfo],
        effective_q: QualityPreset,
        progress_callback: Optional[Callable[[int, int], None]],
        wait_fn: Callable[[], None],
        t0: float,
    ) -> ConversionResult:
        """Convert selected DjVu pages to Multi-Page TIFF (`.tif`) or CBZ Archive (`.cbz`)."""
        prof = options.profile
        res = ConversionResult(output_path=out_path, effective_quality=effective_q)
        workers = max(1, min(8, int(options.worker_threads or 4)))

        def render_task(p_item: PageLayerInfo) -> _PageRenderOutcome:
            wait_fn()
            return self._render_single_page_pdf_bytes(
                info.path, p_item, effective_q, options, need_raster_only=True
            )

        all_images: List[Tuple[Image.Image, int]] = []
        chunk_span = workers * 2
        completed_idx = 0

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for start_i in range(0, len(page_infos), chunk_span):
                wait_fn()
                batch = page_infos[start_i : start_i + chunk_span]
                futures = [pool.submit(render_task, p_inf) for p_inf in batch]
                for fut in futures:
                    wait_fn()
                    outcome = fut.result()
                    if outcome.used_binarized:
                        res.binarized_pages_count += 1
                    for sub in outcome.subpages:
                        if sub.raster_img is not None:
                            all_images.append((sub.raster_img, sub.dpi))
                    completed_idx += 1
                    if progress_callback:
                        progress_callback(completed_idx, len(page_infos))

        if not all_images:
            res.error_message = "No pages could be rendered."
            res.notes = f"Failed: {res.error_message}"
            res.elapsed_seconds = time.perf_counter() - t0
            return res

        out_path.parent.mkdir(parents=True, exist_ok=True)
        if prof.output_format == OutputFormat.CBZ:
            fmt = (prof.cbz_image_format or "jpeg").lower()
            ext = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}.get(fmt, ".jpg")
            pil_fmt = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}.get(fmt, "JPEG")
            q_val = max(25, min(96, int(prof.cbz_quality or 82)))
            with zipfile.ZipFile(str(out_path), "w", compression=zipfile.ZIP_STORED) as zf:
                for idx, (im, _d) in enumerate(all_images, start=1):
                    buf = io.BytesIO()
                    if pil_fmt == "JPEG":
                        im_s = im.convert("L") if im.mode == "1" else (im if im.mode in ("L", "RGB") else im.convert("RGB"))
                        im_s.save(buf, format="JPEG", quality=q_val, optimize=True)
                    elif pil_fmt == "WEBP":
                        im_s = im if im.mode in ("L", "RGB") else im.convert("RGB")
                        im_s.save(buf, format="WEBP", quality=q_val)
                    else:
                        im.save(buf, format="PNG", optimize=True)
                    zf.writestr(f"page_{idx:04d}{ext}", buf.getvalue())
            res.notes = f"Exported CBZ ({len(all_images)} pages, {pil_fmt})"
        else:
            # Multi-page TIFF
            comp = (prof.tiff_compression or "auto").lower()
            if comp == "lzw":
                comp_name = "tiff_lzw"
            elif comp == "group4":
                comp_name = "group4"
            elif comp == "jpeg":
                comp_name = "jpeg"
            else:
                all_1bit = all(im.mode == "1" for im, _ in all_images)
                comp_name = "group4" if all_1bit else "tiff_lzw"

            prep: List[Image.Image] = []
            for im, _d in all_images:
                if comp_name == "group4":
                    prep.append(im.convert("1") if im.mode != "1" else im)
                elif comp_name == "jpeg":
                    prep.append(im.convert("L") if im.mode == "1" else (im if im.mode in ("L", "RGB") else im.convert("RGB")))
                else:
                    prep.append(im)
            first_dpi = all_images[0][1]
            prep[0].save(
                str(out_path),
                format="TIFF",
                save_all=True,
                append_images=prep[1:],
                compression=comp_name,
                dpi=(first_dpi, first_dpi),
            )
            res.notes = f"Exported Multi-Page TIFF ({len(prep)} pages, {comp_name})"

        res.output_paths = [out_path]
        res.output_size_bytes = out_path.stat().st_size
        res.output_page_count = len(all_images)
        res.text_preserved = PreservedState.DISABLED
        res.bookmarks_preserved = PreservedState.DISABLED
        res.elapsed_seconds = time.perf_counter() - t0
        return res

    def convert_file(
        self,
        info: DjVuFileInfo,
        options: ConversionOptions,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        pause_event: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ConversionResult:
        """
        Convert a single inspected DjVu file honoring all OutputProfile customizations:
        PDF / TIFF / CBZ / TXT formats, color & 1-bit binarization modes, MRC reconstruction
        or mask-only extraction, scan cleanup, geometry/spread splitting, page ranges,
        PDF splitting, PDF/A-2b / Legacy PDF 1.4, encryption, metadata, and page labels.
        """
        t0 = time.perf_counter()
        res = ConversionResult()

        if info.page_count <= 0:
            res.error_message = info.inspect_error or "DjVu file has zero readable pages."
            res.notes = f"Failed: {res.error_message}"
            return res

        # Apply Target Max MB auto-tuning if configured
        eff_options, tune_note = self._tune_options_for_target_size(info, options)
        prof = eff_options.profile

        out_path, should_skip = self.resolve_output_pdf_path(info.path, eff_options, info=info)
        res.output_path = out_path
        if should_skip:
            res.output_size_bytes = out_path.stat().st_size if out_path.exists() else 0
            res.notes = f"Skipped (output {prof.output_format.extension} already exists)"
            return res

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

        # Filter page list by page_range
        selected_page_nums = parse_page_range(prof.page_range, info.page_count)
        selected_set = set(selected_page_nums)

        # Alternative Format: Plain Text (.txt)
        if prof.output_format == OutputFormat.TXT:
            return self._convert_to_txt(
                info, eff_options, out_path, selected_page_nums, progress_callback, cancel_event, t0
            )

        # Determine effective quality & Match Source fallback
        requested_q = eff_options.quality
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

        # Build selected PageLayerInfo list
        by_num = {p.page_number: p for p in info.pages}
        page_infos = [
            by_num.get(pno, PageLayerInfo(page_number=pno, has_iw44=True))
            for pno in selected_page_nums
        ]

        # Alternative Formats: Multi-Page TIFF or CBZ
        if prof.output_format in (OutputFormat.TIFF, OutputFormat.CBZ):
            return self._convert_to_raster_archive(
                info,
                eff_options,
                out_path,
                page_infos,
                effective_q,
                progress_callback,
                wait_if_paused_or_cancelled,
                t0,
            )

        # --- PDF Conversion Path ---
        text_map: Dict[int, PageTextData] = {}
        if eff_options.preserve_text and info.has_searchable_text:
            text_pages = [p.page_number for p in page_infos if p.has_text]
            if not text_pages and info.is_indirect:
                text_pages = list(selected_page_nums)
            text_map = self.extract_text_map(info.path, text_pages, cancel_event=cancel_event)

        ocr_font: Optional[fitz.Font] = None
        used_gid_map: Dict[int, str] = {}
        if eff_options.preserve_text and text_map:
            used_cps: Set[int] = {0x20, 0x3F}
            for pdata in text_map.values():
                for ln in pdata.lines:
                    for sp in ln.words:
                        clean_s = sanitize_ocr_text_bmp(sp.text.strip())
                        for ch in clean_s:
                            used_cps.add(ord(ch))
                for sp in pdata.spans:
                    clean_s = sanitize_ocr_text_bmp(sp.text.strip())
                    for ch in clean_s:
                        used_cps.add(ord(ch))
            if used_cps:
                glyphless_ttf = build_glyphless_ttf_bmp(used_cps)
                ocr_font = fitz.Font(fontbuffer=glyphless_ttf)

        doc = fitz.open()
        embedded_text_pages = 0
        workers = max(1, min(8, int(eff_options.worker_threads or 4)))
        src_to_out_page: Dict[int, int] = {}
        per_out_page_bytes: List[int] = []
        extra_tags: List[str] = []

        def render_page_task(p_item: PageLayerInfo) -> _PageRenderOutcome:
            wait_if_paused_or_cancelled()
            return self._render_single_page_pdf_bytes(info.path, p_item, effective_q, eff_options)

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
                        outcome = fut.result()
                        if (
                            outcome.fell_back
                            and requested_q == QualityPreset.MATCH_SOURCE
                            and not res.used_quality_fallback
                        ):
                            res.used_quality_fallback = True
                            res.effective_quality = QualityPreset.HIGH
                            res.fallback_reason = "Page required raster fallback during decoding"

                        if outcome.used_mrc:
                            res.mrc_pages_count += 1
                        if outcome.used_jpx:
                            res.jpx_pages_count += 1
                        if outcome.used_binarized:
                            res.binarized_pages_count += 1
                        for tg in outcome.tags:
                            if tg not in extra_tags:
                                extra_tags.append(tg)

                        first_out_p = len(doc) + 1
                        src_to_out_page[p_info.page_number] = first_out_p
                        pdata = text_map.get(p_info.page_number)

                        for sub in outcome.subpages:
                            src_page_doc = fitz.open("pdf", sub.pdf_bytes)
                            doc.insert_pdf(src_page_doc)
                            src_page_doc.close()
                            per_out_page_bytes.append(len(sub.pdf_bytes))

                            pdf_page = doc[-1]
                            if eff_options.preserve_text and ocr_font is not None and pdata and pdata.lines:
                                wrote_any = _write_continuous_ocr_page(
                                    doc=doc,
                                    pdf_page=pdf_page,
                                    pdata=pdata,
                                    fallback_djvu_w=p_info.width,
                                    fallback_djvu_h=p_info.height,
                                    ocr_font=ocr_font,
                                    used_gid_map=used_gid_map,
                                    crop_norm=sub.crop_norm,
                                    draw_box=sub.draw_box,
                                )
                                if wrote_any:
                                    embedded_text_pages += 1

                        completed_idx += 1
                        if progress_callback:
                            progress_callback(completed_idx, len(page_infos))

            wait_if_paused_or_cancelled()

            # Optional Phase 3 multi-page JBIG2 compression pass (`jbig2enc`)
            is_legacy = prof.pdf_compatibility == PdfCompatibility.LEGACY_1_4
            jbig2_allowed = (not is_legacy) and (prof.bitonal_codec != BitonalCodec.CCITT_G4)
            jbig2_bin = (
                find_jbig2_exe(
                    prof.jbig2_path or eff_options.jbig2_path,
                    extra_dirs=(self.djvulibre_dir,),
                )
                if jbig2_allowed
                else None
            )
            if jbig2_bin is not None:
                if prof.bitonal_codec == BitonalCodec.JBIG2_LOSSLESS:
                    use_sym = False
                elif prof.bitonal_codec == BitonalCodec.JBIG2_LOSSY:
                    use_sym = True
                else:
                    use_sym = eff_options.jbig2_symbol_mode and (effective_q != QualityPreset.MATCH_SOURCE)
                sym_thresh = max(0.70, min(0.98, float(prof.jbig2_threshold or 0.90)))
                try:
                    res.jbig2_pages_count = apply_jbig2_to_document(
                        doc,
                        jbig2_exe=jbig2_bin,
                        use_symbol_mode=use_sym,
                        symbol_threshold=sym_thresh,
                        cancel_check=wait_if_paused_or_cancelled,
                    )
                except ConversionCancelledError:
                    raise
                except Exception:
                    pass

            # Embed remapped hierarchical bookmarks (outline)
            full_toc: List[List] = []
            if eff_options.preserve_bookmarks and info.bookmarks:
                raw_toc = bookmarks_to_pymupdf_toc(info.bookmarks, info.page_count)
                full_toc = self._remap_toc_for_page_map(raw_toc, src_to_out_page, len(doc))
                if full_toc:
                    doc.set_toc(full_toc)

            # Ensure canonical /ToUnicode CMap mapping for all used glyph IDs
            if ocr_font is not None and embedded_text_pages > 0 and used_gid_map:
                cmap_bytes = _build_tounicode_cmap_bytes(used_gid_map)
                for xr in range(1, doc.xref_length()):
                    try:
                        if doc.xref_is_stream(xr):
                            raw_cm = doc.xref_stream(xr)
                            if raw_cm and b"begincmap" in raw_cm:
                                doc.update_stream(xr, cmap_bytes)
                    except Exception:
                        continue

            res.output_page_count = len(doc)

            # Determine split ranges (0-based inclusive `(start_idx, end_idx, suffix_label)`)
            split_ranges: List[Tuple[int, int, str]] = []
            total_out_pages = len(doc)
            if prof.split_mode == SplitMode.EVERY_N_PAGES and total_out_pages > 0:
                step = max(1, int(prof.split_every_n_pages or 100))
                if step < total_out_pages:
                    part_num = 1
                    for s_i in range(0, total_out_pages, step):
                        e_i = min(total_out_pages - 1, s_i + step - 1)
                        split_ranges.append((s_i, e_i, f"_part{part_num:02d}"))
                        part_num += 1
            elif prof.split_mode == SplitMode.MAX_SIZE_MB and total_out_pages > 1:
                max_b = max(256_000, int(prof.split_max_mb * 1024 * 1024 * 0.90))
                s_i = 0
                acc_b = 0
                part_num = 1
                for i in range(total_out_pages):
                    p_b = per_out_page_bytes[i] if i < len(per_out_page_bytes) else 40_000
                    if i > s_i and (acc_b + p_b) > max_b:
                        split_ranges.append((s_i, i - 1, f"_part{part_num:02d}"))
                        part_num += 1
                        s_i = i
                        acc_b = p_b
                    else:
                        acc_b += p_b
                if part_num > 1:
                    split_ranges.append((s_i, total_out_pages - 1, f"_part{part_num:02d}"))
            elif prof.split_mode == SplitMode.TOP_BOOKMARKS and full_toc and total_out_pages > 1:
                top_starts: List[Tuple[int, str]] = []
                for lvl, title, p1 in full_toc:
                    if lvl == 1:
                        p0 = max(0, min(total_out_pages - 1, int(p1) - 1))
                        if not top_starts or p0 > top_starts[-1][0]:
                            top_starts.append((p0, title))
                if len(top_starts) >= 2:
                    if top_starts[0][0] > 0:
                        top_starts.insert(0, (0, "Front_Matter"))
                    for idx_c, (p0, ch_title) in enumerate(top_starts):
                        p_end = (top_starts[idx_c + 1][0] - 1) if (idx_c + 1 < len(top_starts)) else (total_out_pages - 1)
                        if p_end >= p0:
                            safe_ch = self._sanitize_filename_part(ch_title)[:32]
                            split_ranges.append((p0, p_end, f"_{idx_c + 1:02d}_{safe_ch}"))

            saved_paths: List[Path] = []
            any_linearized = False

            if not split_ranges:
                self._apply_pdf_document_settings(doc, prof, default_title=info.path.stem, start_page_offset=0)
                any_linearized = self._save_pdf_atomic(doc, out_path, prof)
                saved_paths.append(out_path)
            else:
                for s_i, e_i, sfx in split_ranges:
                    part_path, _ = self.resolve_output_pdf_path(info.path, eff_options, info=info, suffix_part=sfx)
                    part_doc = fitz.open()
                    try:
                        part_doc.insert_pdf(doc, from_page=s_i, to_page=e_i)
                        if full_toc:
                            part_toc = []
                            for lvl, title, p1 in full_toc:
                                if (s_i + 1) <= p1 <= (e_i + 1):
                                    part_toc.append([lvl, title, p1 - s_i])
                            if part_toc:
                                # Ensure first TOC entry starts at level 1 (PyMuPDF requirement)
                                min_l = min(x[0] for x in part_toc)
                                if min_l > 1:
                                    part_toc = [[x[0] - min_l + 1, x[1], x[2]] for x in part_toc]
                                part_toc[0][0] = 1
                                part_doc.set_toc(part_toc)
                        self._apply_pdf_document_settings(
                            part_doc, prof, default_title=f"{info.path.stem}{sfx}", start_page_offset=s_i
                        )
                        lin = self._save_pdf_atomic(part_doc, part_path, prof)
                        any_linearized = any_linearized or lin
                        saved_paths.append(part_path)
                    finally:
                        part_doc.close()

            doc.close()
            res.output_paths = saved_paths
            res.output_path = saved_paths[0]
            res.split_parts_count = len(saved_paths)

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

        # Re-open saved PDF(s) to verify size, bookmarks, and searchable text
        res.output_size_bytes = sum(p.stat().st_size for p in res.output_paths if p.exists())
        verified_has_text = False
        verified_toc_count = 0

        try:
            for spath in res.output_paths:
                vdoc = fitz.open(str(spath))
                if vdoc.needs_pass:
                    pw = prof.user_password or prof.owner_password or "owner"
                    vdoc.authenticate(pw)
                verified_toc_count += len(vdoc.get_toc())
                if eff_options.preserve_text and embedded_text_pages > 0 and not verified_has_text:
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
        if not eff_options.preserve_text:
            res.text_preserved = PreservedState.DISABLED
        elif not info.has_searchable_text or not text_map:
            res.text_preserved = PreservedState.NONE_IN_SOURCE
        elif verified_has_text:
            res.text_preserved = PreservedState.YES
            res.preserved_text_pages = embedded_text_pages
        else:
            res.text_preserved = PreservedState.NO

        # Populate Bookmarks Preserved status
        if not eff_options.preserve_bookmarks:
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
            notes_parts.append(f"Converted ({res.effective_quality.label})")

        if prof.name and prof.id != "default":
            notes_parts.append(f"Profile: {prof.name}")

        comp_tags: List[str] = []
        if res.mrc_pages_count > 0:
            comp_tags.append(f"MRC ({res.mrc_pages_count}p)")
        if res.jbig2_pages_count > 0:
            comp_tags.append(f"JBIG2 ({res.jbig2_pages_count}p)")
        if res.jpx_pages_count > 0:
            comp_tags.append(f"JPX ({res.jpx_pages_count}p)")
        if res.binarized_pages_count > 0:
            comp_tags.append(f"1-bit ({res.binarized_pages_count}p)")
        if prof.color_mode == ColorMode.GRAYSCALE:
            comp_tags.append("Grayscale")
        elif prof.color_mode == ColorMode.COLOR:
            comp_tags.append("RGB")
        if prof.pdf_compatibility == PdfCompatibility.PDFA_2B:
            comp_tags.append("PDF/A-2b")
        elif prof.pdf_compatibility == PdfCompatibility.LEGACY_1_4:
            comp_tags.append("PDF 1.4")
        if prof.encrypt_pdf and prof.pdf_compatibility != PdfCompatibility.PDFA_2B:
            comp_tags.append("AES-256")
        if any_linearized:
            comp_tags.append("Fast Web View")
        if res.split_parts_count > 1:
            comp_tags.append(f"Split ({res.split_parts_count} files)")
        if tune_note:
            comp_tags.append(tune_note)
        for tg in extra_tags:
            if tg not in ("MRC", "JPX") and tg not in comp_tags:
                comp_tags.append(tg)
        if comp_tags:
            notes_parts.append(", ".join(comp_tags[:6]))

        missing_layers: List[str] = []
        if eff_options.preserve_text and res.text_preserved == PreservedState.NONE_IN_SOURCE:
            missing_layers.append("no source text")
        if eff_options.preserve_bookmarks and res.bookmarks_preserved == PreservedState.NONE_IN_SOURCE:
            missing_layers.append("no source bookmarks")
        if missing_layers:
            notes_parts.append(", ".join(missing_layers))

        res.notes = " • ".join(notes_parts)
        res.elapsed_seconds = time.perf_counter() - t0
        return res
