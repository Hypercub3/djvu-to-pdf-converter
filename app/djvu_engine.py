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
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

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
from .pdf_compression import (
    adaptive_binarize_pil,
    analyze_mrc_foreground,
    apply_jbig2_to_document,
    build_1bit_g4_pdf_bytes,
    build_continuous_tone_pdf_bytes,
    build_glyphless_ttf_bmp,
    build_mrc_page_pdf_bytes,
    encode_continuous_tone_stream,
    find_jbig2_exe,
    is_text_like_wavelet_page,
    sanitize_ocr_text_bmp,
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
) -> bool:
    """
    Write a continuous, line-aligned invisible PDF text layer (`3 Tr`) onto `pdf_page`.
    Each line shares a uniform baseline and font size, with per-word and per-space horizontal
    scaling (`Tz`) so selection highlighting forms a seamless, continuous band across words
    and matches glyph left/right boundaries accurately.
    """
    tlines = pdata.lines
    if not tlines:
        return False

    dj_w = max(1, pdata.djvu_width or fallback_djvu_w)
    dj_h = max(1, pdata.djvu_height or fallback_djvu_h)
    mb = pdf_page.mediabox
    w_pt = mb.width
    h_pt = mb.height
    sx = w_pt / float(dj_w)
    sy = h_pt / float(dj_h)

    # Gather all sanitized characters used on this page so TextWriter registers exact /W glyph widths
    page_chars = {" ", "?"}
    valid_lines_raw = []
    for ln in tlines:
        clean_words: List[Tuple[int, int, int, int, str]] = []
        for w in ln.words:
            s_txt = sanitize_ocr_text_bmp(w.text.strip()).strip()
            if s_txt:
                clean_words.append((w.xmin, w.ymin, w.xmax, w.ymax, s_txt))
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
    for ln, clean_words in valid_lines_raw:
        pdf_words: List[Tuple[float, float, float, float, str]] = []
        for xmin, ymin, xmax, ymax, txt in clean_words:
            wx0 = xmin * sx
            wx1 = xmax * sx
            wy0 = (dj_h - ymax) * sy
            wy1 = (dj_h - ymin) * sy
            if wx1 > wx0 and wy1 > wy0:
                pdf_words.append((wx0, wy0, wx1, wy1, txt))

        if not pdf_words:
            continue

        ly0 = (dj_h - ln.ymax) * sy
        ly1 = (dj_h - ln.ymin) * sy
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
class _PageRenderOutcome:
    pdf_bytes: bytes
    fell_back: bool = False
    used_mrc: bool = False
    used_jpx: bool = False
    used_binarized: bool = False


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
                            has_explicit_info_dims = True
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
                        if cid == "FG44":
                            current_page.has_fg44 = True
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
                        m_col = _RE_COLORS.search(cdesc)
                        if m_col:
                            current_page.fg_palette_colors = int(m_col.group(1))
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

        counter = 1
        while True:
            numbered = out_dir / f"{stem} ({counter}).pdf"
            if not numbered.exists():
                return numbered, False
            counter += 1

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
    ) -> Optional[bytes]:
        """
        Render a downsampled 1-bit page encoded as genuine `/CCITTFaxDecode` Group 4
        (rather than PNG `FlateDecode`) while preserving exact physical PDF page dimensions.
        """
        try:
            ratio = min(1.0, target_dpi / max(1, source_dpi))
            rw = max(64, int(round(w_px * ratio)))
            rh = max(64, int(round(h_px * ratio)))
            pil_img = self.render_page_image(djvu_path, page_number, max_width=rw, max_height=rh)
            gray = pil_img.convert("L")
            bw = gray.point(lambda x: 255 if x > threshold else 0, mode="1")
            return build_1bit_g4_pdf_bytes(bw, w_pt, h_pt)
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
        w_pt: float,
        h_pt: float,
    ) -> Optional[_PageRenderOutcome]:
        """
        Reconstruct a compound DjVu page (`Sjbz` + `BG44`/`BGjp`/`FG44`/`FGbz`) as a genuine
        2-layer or 3-layer MRC PDF page: sharp 1-bit `/ImageMask` stencil over a compact
        continuous-tone background (`DCTDecode` or `JPXDecode`).
        """
        pno = page_info.page_number
        try:
            # 1. Extract 1-bit foreground text/line-art mask
            mask_dpi_cap = {
                QualityPreset.MATCH_SOURCE: max(dpi, 300),
                QualityPreset.HIGH: max(min(dpi, 600), 300),
                QualityPreset.STANDARD: min(dpi, 300),
                QualityPreset.COMPACT: min(dpi, 220),
                QualityPreset.ULTRA_COMPACT: min(dpi, 165),
            }[effective_quality]

            if mask_dpi_cap >= dpi - 10:
                mask_pil = self.render_page_image(
                    djvu_path, pno, max_width=0, max_height=0, mode="mask", fmt="pbm"
                ).convert("1")
            else:
                m_ratio = mask_dpi_cap / float(max(1, dpi))
                mw = max(64, int(round(w_px * m_ratio)))
                mh = max(64, int(round(h_px * m_ratio)))
                mask_gray = self.render_page_image(
                    djvu_path, pno, max_width=mw, max_height=mh, mode="mask", fmt="pgm"
                ).convert("L")
                thresh = 192 if effective_quality == QualityPreset.ULTRA_COMPACT else 178
                mask_pil = mask_gray.point(lambda v: 255 if v > thresh else 0, mode="1")

            # 2. Extract smooth background layer (where DjVu already masked/interpolated out sharp text)
            native_bg_dpi = dpi
            if page_info.bg_width > 0 and w_px > 0:
                native_bg_dpi = max(24, int(round(dpi * (page_info.bg_width / float(w_px)))))
            else:
                # Standard DjVu BG44 subsampling is 1/3 of page DPI (e.g. 100 DPI on 300 DPI scans)
                native_bg_dpi = max(36, min(dpi, int(round(dpi / 2.5))))

            bg_dpi_cap, bg_jpeg_q, bg_jpx_rate, bg_whiten, bg_chroma = {
                QualityPreset.MATCH_SOURCE: (min(native_bg_dpi, 150), 84, 28.0, None, 7),
                QualityPreset.HIGH:         (min(native_bg_dpi, 150), 84, 28.0, None, 7),
                QualityPreset.STANDARD:     (min(native_bg_dpi, 100), 70, 48.0, (248, 224), 9),
                QualityPreset.COMPACT:      (min(native_bg_dpi, 72),  54, 82.0, (242, 212), 12),
                QualityPreset.ULTRA_COMPACT:(min(native_bg_dpi, 50),  38, 130.0, (232, 196), 15),
            }[effective_quality]

            bg_ratio = min(1.0, bg_dpi_cap / float(max(1, dpi)))
            bw_px = max(24, int(round(w_px * bg_ratio)))
            bh_px = max(24, int(round(h_px * bg_ratio)))

            has_any_bg = page_info.has_iw44 or page_info.has_bgjp
            if has_any_bg:
                bg_pil = self.render_page_image(
                    djvu_path, pno, max_width=bw_px, max_height=bh_px, mode="background", fmt="pnm"
                )
            else:
                # Mask + Foreground palette only (pure white paper background)
                bg_pil = Image.new("L", (8, 8), 255)

            bg_enc = encode_continuous_tone_stream(
                bg_pil,
                jpeg_quality=bg_jpeg_q,
                jpx_rate=bg_jpx_rate,
                allow_jpx=options.use_jpeg2000,
                allow_grayscale=True,
                chroma_threshold=bg_chroma,
                whiten_params=bg_whiten,
            )

            # 3. Inspect foreground ink layer (skip subprocess if purely black Sjbz without FG chunks)
            has_color_fg = (
                page_info.has_fg44
                or page_info.has_fgjp
                or (page_info.has_fgbz and page_info.fg_palette_colors != 1)
            )
            fg_enc = None
            ink_rgb = (0, 0, 0)

            if has_color_fg:
                fg_dpi = 75 if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH, QualityPreset.STANDARD) else 48
                fg_ratio = min(1.0, fg_dpi / float(max(1, dpi)))
                fw_px = max(24, int(round(w_px * fg_ratio)))
                fh_px = max(24, int(round(h_px * fg_ratio)))
                fg_pil = self.render_page_image(
                    djvu_path, pno, max_width=fw_px, max_height=fh_px, mode="foreground", fmt="pnm"
                )
                tol = 42 if effective_quality == QualityPreset.ULTRA_COMPACT else 28
                is_single_ink, ink_rgb = analyze_mrc_foreground(fg_pil, mask_pil, uniform_tolerance=tol)
                if not is_single_ink:
                    fg_q = 72 if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH) else 52
                    fg_jpx = 45.0 if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH) else 85.0
                    fg_enc = encode_continuous_tone_stream(
                        fg_pil,
                        jpeg_quality=fg_q,
                        jpx_rate=fg_jpx,
                        allow_jpx=options.use_jpeg2000,
                        allow_grayscale=True,
                        chroma_threshold=10,
                    )

            mrc_bytes = build_mrc_page_pdf_bytes(
                bg_enc=bg_enc,
                mask_1bit=mask_pil,
                w_pt=w_pt,
                h_pt=h_pt,
                fg_uniform_rgb=ink_rgb,
                fg_enc=fg_enc,
            )
            used_jpx = (bg_enc.pdf_filter == "JPXDecode") or (
                fg_enc is not None and fg_enc.pdf_filter == "JPXDecode"
            )
            return _PageRenderOutcome(
                pdf_bytes=mrc_bytes,
                fell_back=False,
                used_mrc=True,
                used_jpx=used_jpx,
            )
        except Exception:
            return None

    def _render_single_page_pdf_bytes(
        self,
        djvu_path: Path,
        page_info: PageLayerInfo,
        effective_quality: QualityPreset,
        options: ConversionOptions,
    ) -> _PageRenderOutcome:
        """Render one DjVu page into an optimized single-page PDF byte stream."""
        pno = page_info.page_number
        dpi = page_info.dpi if (page_info.has_dpi_metadata and 36 <= page_info.dpi <= 2400) else 300
        w_px = max(1, page_info.width)
        h_px = max(1, page_info.height)
        w_pt = w_px * 72.0 / dpi
        h_pt = h_px * 72.0 / dpi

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

        # --- Path 1: Pure 1-bit Bitonal JB2 Page ---
        if page_info.is_pure_bitonal:
            native_bytes = run_ddjvu_pdf([]) if page_info.has_dpi_metadata else None
            if native_bytes is None:
                try:
                    pbm_im = self.render_page_image(
                        djvu_path, pno, max_width=0, max_height=0, mode="mask", fmt="pbm"
                    )
                    native_bytes = build_1bit_g4_pdf_bytes(pbm_im, w_pt, h_pt)
                except Exception:
                    native_bytes = None

            if effective_quality in (QualityPreset.MATCH_SOURCE, QualityPreset.HIGH):
                if native_bytes:
                    return _PageRenderOutcome(pdf_bytes=native_bytes)

            else:
                target_dpi, thresh = {
                    QualityPreset.STANDARD: (240, 180),
                    QualityPreset.COMPACT: (160, 184),
                    QualityPreset.ULTRA_COMPACT: (130, 190),
                }[effective_quality]

                if dpi <= target_dpi + 15 and native_bytes:
                    return _PageRenderOutcome(pdf_bytes=native_bytes)

                compact_g4 = self._render_downsampled_1bit_g4_pdf(
                    djvu_path, pno, w_px, h_px, dpi, target_dpi, w_pt, h_pt, threshold=thresh
                )
                if native_bytes and compact_g4:
                    best = compact_g4 if len(compact_g4) < len(native_bytes) else native_bytes
                    return _PageRenderOutcome(pdf_bytes=best)
                if compact_g4 or native_bytes:
                    return _PageRenderOutcome(pdf_bytes=(compact_g4 or native_bytes))

        # --- Path 2: Compound MRC Page (`Sjbz` mask + continuous-tone layers) ---
        if page_info.is_mrc_compound and options.preserve_mrc_layers:
            mrc_outcome = self._render_mrc_page(
                djvu_path=djvu_path,
                page_info=page_info,
                effective_quality=effective_quality,
                options=options,
                dpi=dpi,
                w_px=w_px,
                h_px=h_px,
                w_pt=w_pt,
                h_pt=h_pt,
            )
            if mrc_outcome is not None:
                return mrc_outcome

        # --- Path 3: Match Source on single-layer native BGjp / blank page ---
        if (
            effective_quality == QualityPreset.MATCH_SOURCE
            and page_info.can_match_source_natively
            and not page_info.has_iw44
        ):
            native_jpg_pdf = run_ddjvu_pdf(["-quality=92"])
            if native_jpg_pdf:
                return _PageRenderOutcome(pdf_bytes=native_jpg_pdf)

        # --- Path 4: Single-Layer Continuous-Tone (`IW44` Wavelet / JPEG / Flattened Fallback) ---
        try:
            if effective_quality == QualityPreset.ULTRA_COMPACT:
                # Inspect at 220 DPI to check if this wavelet page is actually a text/line-art scan
                probe_dpi = min(dpi, 220)
                pr_ratio = min(1.0, probe_dpi / float(max(1, dpi)))
                pw_px = max(64, int(round(w_px * pr_ratio)))
                ph_px = max(64, int(round(h_px * pr_ratio)))
                probe_img = self.render_page_image(djvu_path, pno, max_width=pw_px, max_height=ph_px)

                if is_text_like_wavelet_page(probe_img):
                    bw_adaptive = adaptive_binarize_pil(probe_img, window_radius=15, offset=14)
                    bin_pdf = build_1bit_g4_pdf_bytes(bw_adaptive, w_pt, h_pt)
                    return _PageRenderOutcome(pdf_bytes=bin_pdf, used_binarized=True)

                # Photo / color illustration page in Ultra Compact: downsample to 100 DPI + whiten paper
                uc_dpi = min(dpi, 100)
                if uc_dpi < probe_dpi:
                    uc_ratio = min(1.0, uc_dpi / float(max(1, dpi)))
                    uw = max(64, int(round(w_px * uc_ratio)))
                    uh = max(64, int(round(h_px * uc_ratio)))
                    cont_img = probe_img.resize((uw, uh), Image.Resampling.LANCZOS)
                else:
                    cont_img = probe_img

                enc = encode_continuous_tone_stream(
                    cont_img,
                    jpeg_quality=42,
                    jpx_rate=115.0,
                    allow_jpx=options.use_jpeg2000,
                    allow_grayscale=True,
                    chroma_threshold=14,
                    whiten_params=(234, 198),
                )
                return _PageRenderOutcome(
                    pdf_bytes=build_continuous_tone_pdf_bytes(enc, w_pt, h_pt),
                    used_jpx=(enc.pdf_filter == "JPXDecode"),
                )

            # High, Match Source->High fallback, Standard, or Compact continuous-tone rendering
            target_dpi, jpeg_q, jpx_rate, whiten_p, chroma_thr = {
                QualityPreset.MATCH_SOURCE: (dpi,            90, 48.0, None,       6),
                QualityPreset.HIGH:         (dpi,            90, 48.0, None,       6),
                QualityPreset.STANDARD:     (min(dpi, 200),  74, 72.0, (248, 224), 9),
                QualityPreset.COMPACT:      (min(dpi, 130),  52, 105.0, (240, 208), 12),
            }[effective_quality]

            if target_dpi >= dpi - 5:
                pil_img = self.render_page_image(djvu_path, pno, max_width=0, max_height=0)
            else:
                s_ratio = min(1.0, target_dpi / float(max(1, dpi)))
                rw = max(64, int(round(w_px * s_ratio)))
                rh = max(64, int(round(h_px * s_ratio)))
                pil_img = self.render_page_image(djvu_path, pno, max_width=rw, max_height=rh)

            enc = encode_continuous_tone_stream(
                pil_img,
                jpeg_quality=jpeg_q,
                jpx_rate=jpx_rate,
                allow_jpx=options.use_jpeg2000,
                allow_grayscale=True,
                chroma_threshold=chroma_thr,
                whiten_params=whiten_p,
            )
            return _PageRenderOutcome(
                pdf_bytes=build_continuous_tone_pdf_bytes(enc, w_pt, h_pt),
                fell_back=(not page_info.has_dpi_metadata),
                used_jpx=(enc.pdf_filter == "JPXDecode"),
            )
        except Exception:
            # Ultimate safety fallback via ddjvu direct PDF if PNM decoding encountered an issue
            fb_bytes = run_ddjvu_pdf(["-quality=75"])
            if fb_bytes:
                return _PageRenderOutcome(pdf_bytes=fb_bytes, fell_back=True)
            raise

    def convert_file(
        self,
        info: DjVuFileInfo,
        options: ConversionOptions,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        pause_event: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ConversionResult:
        """
        Convert a single inspected DjVu file to PDF with MRC layer reconstruction,
        `JPXDecode` / optimized JPEG selection, true `CCITTFaxDecode` Group 4 + optional
        multi-page `jbig2enc` symbol dictionaries, ~1 KB glyphless OCR font embedding,
        and PDF 1.5+ compressed Object Streams (`use_objstms=1`).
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

        # Build a single ~1 KB dynamic glyphless TrueType font covering all OCR characters
        ocr_font: Optional[fitz.Font] = None
        used_gid_map: Dict[int, str] = {}
        if options.preserve_text and text_map:
            used_cps: Set[int] = {0x20, 0x3F}  # Always include ASCII space and '?'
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

        def render_page_task(p_item: PageLayerInfo) -> _PageRenderOutcome:
            wait_if_paused_or_cancelled()
            return self._render_single_page_pdf_bytes(info.path, p_item, effective_q, options)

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

                        src_page_doc = fitz.open("pdf", outcome.pdf_bytes)
                        doc.insert_pdf(src_page_doc)
                        src_page_doc.close()

                        pdf_page = doc[-1]

                        # Write continuous, horizontally-scaled (`Tz`) invisible searchable text layer
                        pdata = text_map.get(p_info.page_number)
                        if options.preserve_text and ocr_font is not None and pdata and pdata.lines:
                            wrote_any = _write_continuous_ocr_page(
                                doc=doc,
                                pdf_page=pdf_page,
                                pdata=pdata,
                                fallback_djvu_w=p_info.width,
                                fallback_djvu_h=p_info.height,
                                ocr_font=ocr_font,
                                used_gid_map=used_gid_map,
                            )
                            if wrote_any:
                                embedded_text_pages += 1

                        completed_idx += 1
                        if progress_callback:
                            progress_callback(completed_idx, info.page_count)

            wait_if_paused_or_cancelled()

            # Optional Phase 3 multi-page JBIG2 compression pass (`jbig2enc`)
            jbig2_bin = find_jbig2_exe(
                options.jbig2_path or self._preferred_jbig2,
                extra_dirs=(self.djvulibre_dir,),
            )
            if jbig2_bin is not None:
                use_sym = options.jbig2_symbol_mode and (effective_q != QualityPreset.MATCH_SOURCE)
                sym_thresh = 0.86 if effective_q == QualityPreset.ULTRA_COMPACT else 0.91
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

            # Embed hierarchical bookmarks (outline) if requested and available
            if options.preserve_bookmarks and info.bookmarks:
                toc = bookmarks_to_pymupdf_toc(info.bookmarks, len(doc))
                if toc:
                    doc.set_toc(toc)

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

            doc.set_metadata({
                "producer": "DjVu to PDF Converter (DjVuLibre + PyMuPDF)",
                "creator": "DjVu to PDF Converter",
                "title": info.path.stem,
            })

            # Atomic write with PDF 1.5+ compressed Object Streams (`use_objstms=1`)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_out_str = tempfile.mkstemp(
                prefix=f".{out_path.stem}_",
                suffix=".tmp.pdf",
                dir=str(out_path.parent),
            )
            os.close(fd)
            tmp_out = Path(tmp_out_str)

            try:
                doc.save(
                    str(tmp_out),
                    garbage=4,
                    deflate=True,
                    deflate_images=True,
                    deflate_fonts=True,
                    use_objstms=1,
                )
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

        # Build clear human-readable Notes including active compression techniques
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
                QualityPreset.ULTRA_COMPACT: "Converted (Ultra Compact)",
            }
            notes_parts.append(q_note_map[res.effective_quality])

        comp_tags: List[str] = []
        if res.mrc_pages_count > 0:
            comp_tags.append(f"MRC ({res.mrc_pages_count}p)")
        if res.jbig2_pages_count > 0:
            comp_tags.append(f"JBIG2 ({res.jbig2_pages_count}p)")
        if res.jpx_pages_count > 0:
            comp_tags.append(f"JPX ({res.jpx_pages_count}p)")
        if res.binarized_pages_count > 0:
            comp_tags.append(f"1-bit cleanup ({res.binarized_pages_count}p)")
        if comp_tags:
            notes_parts.append(", ".join(comp_tags))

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
