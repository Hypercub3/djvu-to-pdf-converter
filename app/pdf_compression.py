"""High-ratio PDF compression helpers: glyphless OCR fonts, CCITT G4, MRC layers, JPX, and JBIG2."""

from __future__ import annotations

import io
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageChops, ImageFilter, ImageOps, TiffImagePlugin

CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

CANDIDATE_JBIG2_PATHS = [
    r"C:\Program Files\jbig2enc\jbig2.exe",
    r"C:\Program Files (x86)\jbig2enc\jbig2.exe",
    r"C:\ProgramData\chocolatey\bin\jbig2.exe",
    r"C:\msys64\mingw64\bin\jbig2.exe",
    r"C:\msys64\ucrt64\bin\jbig2.exe",
    r"C:\Tools\jbig2enc\jbig2.exe",
]


@dataclass
class EncodedRaster:
    """Compressed continuous-tone image payload ready for direct PDF XObject embedding."""

    data: bytes
    width: int
    height: int
    colorspace: str   # "DeviceGray" or "DeviceRGB"
    pdf_filter: str   # "DCTDecode" or "JPXDecode"


def find_jbig2_exe(
    preferred_path: str = "",
    extra_dirs: Sequence[Optional[Path]] = (),
) -> Optional[Path]:
    """Locate an optional `jbig2` (`jbig2enc`) executable for JBIG2 PDF stream compression."""
    exe_names = ["jbig2.exe", "jbig2"] if os.name == "nt" else ["jbig2"]

    def check_candidate(p: Path) -> Optional[Path]:
        if p.is_file():
            return p
        if p.is_dir():
            for name in exe_names:
                cand = p / name
                if cand.is_file():
                    return cand
        return None

    if preferred_path.strip():
        hit = check_candidate(Path(preferred_path.strip()))
        if hit is not None:
            return hit

    # Check local tools/ directory inside project if user placed jbig2.exe there
    proj_tools = Path(__file__).resolve().parent.parent / "tools"
    hit = check_candidate(proj_tools)
    if hit is not None:
        return hit

    for d in extra_dirs:
        if d is not None:
            hit = check_candidate(d)
            if hit is not None:
                return hit

    which_hit = shutil.which("jbig2")
    if which_hit:
        return Path(which_hit).resolve()

    # Check Scoop shims if present
    scoop_shim = Path.home() / "scoop" / "shims" / ("jbig2.exe" if os.name == "nt" else "jbig2")
    if scoop_shim.is_file():
        return scoop_shim

    for raw in CANDIDATE_JBIG2_PATHS:
        p = Path(raw)
        if p.is_file():
            return p

    return None


def get_jbig2_version(jbig2_exe: Optional[Path]) -> str:
    """Return human-readable `jbig2enc` version string if executable responds."""
    if not jbig2_exe or not jbig2_exe.is_file():
        return "Not installed"
    try:
        proc = subprocess.run(
            [str(jbig2_exe), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=CREATE_NO_WINDOW,
        )
        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        for line in combined.splitlines():
            line_s = line.strip()
            if line_s:
                m = re.search(r"(jbig2enc[^\r\n,]*|[0-9]+\.[0-9]+(?:\.[0-9]+)?)", line_s, re.IGNORECASE)
                if m:
                    val = m.group(1)
                    return val if "jbig2" in val.lower() else f"jbig2enc {val}"
                return line_s[:48]
        return "jbig2enc (verified)"
    except Exception:
        return "Unavailable"


# ---------------------------------------------------------------------------
# Phase 1A: Minimal Dynamic Glyphless TrueType Font for Invisible OCR (3 Tr)
# ---------------------------------------------------------------------------

def sanitize_ocr_text_bmp(text: str) -> str:
    """
    Ensure OCR span text contains printable BMP Unicode codepoints (`0x0020..0xFFFD`)
    suitable for compact `cmap` format 4 encoding while preserving all BMP scripts,
    accents, smart punctuation, math symbols, Cyrillic, Greek, and CJK characters.
    """
    if not text:
        return ""
    out_chars: List[str] = []
    for ch in text:
        cp = ord(ch)
        if cp < 0x20:
            if ch in ("\t", "\n", "\r"):
                out_chars.append(" ")
            continue
        if 0xD800 <= cp <= 0xDFFF or cp in (0xFFFE, 0xFFFF):
            continue
        if cp > 0xFFFF:
            decomp = unicodedata.normalize("NFKC", ch)
            for dch in decomp:
                if 0x20 <= ord(dch) <= 0xFFFD:
                    out_chars.append(dch)
            continue
        out_chars.append(ch)
    return "".join(out_chars)


def build_glyphless_ttf_bmp(codepoints: Iterable[int]) -> bytes:
    """
    Synthesize a minimal valid TrueType font (~0.8-1.5 KB) with zero glyph contours
    mapping each unique BMP Unicode codepoint 1-to-1 to its own Glyph ID with realistic
    advance widths. Eliminates ~31-46 KB of embedded font bloat for invisible (`3 Tr`) OCR.
    """
    cps = sorted({cp for cp in codepoints if 0x20 <= cp <= 0xFFFD and not (0xD800 <= cp <= 0xDFFF)})
    if not cps:
        cps = [0x20]
    num_glyphs = 1 + len(cps)  # GID 0 = .notdef, GID 1..N = sorted codepoints

    def pad4(b: bytes) -> bytes:
        rem = len(b) % 4
        return b if rem == 0 else (b + b"\x00" * (4 - rem))

    # Build format 4 cmap table for Windows Unicode BMP (platform 3, encoding 1)
    segs: List[List[int]] = []
    for gid, cp in enumerate(cps, start=1):
        delta = (gid - cp) & 0xFFFF
        if segs and cp == segs[-1][1] + 1 and segs[-1][2] == delta:
            segs[-1][1] = cp
        else:
            segs.append([cp, cp, delta])
    segs.append([0xFFFF, 0xFFFF, 1])  # Sentinel segment required by TrueType spec

    seg_count = len(segs)
    seg_count_x2 = seg_count * 2
    search_range = 2 * (1 << (seg_count.bit_length() - 1))
    entry_selector = seg_count.bit_length() - 1
    range_shift = seg_count_x2 - search_range

    fmt4_arrays = (
        b"".join(struct.pack(">H", s[1]) for s in segs)
        + b"\x00\x00"  # reservedPad
        + b"".join(struct.pack(">H", s[0]) for s in segs)
        + b"".join(struct.pack(">H", s[2]) for s in segs)
        + (b"\x00\x00" * seg_count)  # idRangeOffset = 0
    )
    fmt4 = struct.pack(
        ">HHHHHHH",
        4,
        14 + len(fmt4_arrays),
        0,
        seg_count_x2,
        search_range,
        entry_selector,
        range_shift,
    ) + fmt4_arrays
    cmap_tbl = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + fmt4

    head = struct.pack(
        ">IIIIHHQQhhhhHHhhh",
        0x00010000,
        0x00010000,
        0,
        0x5F0F3CF5,
        0x000B,
        1000,  # unitsPerEm
        0,
        0,
        0,
        -200,
        1000,
        800,
        0,
        8,
        2,
        0,  # short loca offsets
        0,
    )

    hhea = struct.pack(
        ">IhhhHhhhhhhhhhhhH",
        0x00010000,
        800,
        -200,
        0,
        1000,
        0,
        0,
        1000,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        num_glyphs,
    )

    maxp = struct.pack(
        ">IHHHHHHHHHHHHHH",
        0x00010000,
        num_glyphs,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    )

    # Proportional-like character advances so word-box scaling aligns naturally
    metrics = [struct.pack(">Hh", 500, 0)]
    for cp in cps:
        if cp == 0x20:
            adv = 260
        elif cp in (ord("i"), ord("l"), ord("I"), ord("."), ord(","), ord(":"), ord(";"), ord("'"), ord("!")):
            adv = 280
        elif cp in (ord("m"), ord("w"), ord("M"), ord("W")):
            adv = 780
        elif cp >= 0x2E80:  # CJK / Fullwidth
            adv = 1000
        else:
            adv = 520
        metrics.append(struct.pack(">Hh", adv, 0))
    hmtx = b"".join(metrics)

    loca = b"\x00\x00" * (num_glyphs + 1)
    glyf = b"\x00\x00"
    post = struct.pack(">IIhhIIIIIIII", 0x00030000, 0, -100, 50, 0, 0, 0, 0, 0, 0, 0, 0)

    name_str = "GlyphlessOCR".encode("utf-16-be")
    name_recs = b"".join(
        struct.pack(">HHHHHH", 3, 1, 0x0409, nid, len(name_str), 0) for nid in (1, 2, 4, 6)
    )
    name_tbl = struct.pack(">HHH", 0, 4, 6 + len(name_recs)) + name_recs + name_str

    tables = {
        b"cmap": cmap_tbl,
        b"glyf": glyf,
        b"head": head,
        b"hhea": hhea,
        b"hmtx": hmtx,
        b"loca": loca,
        b"maxp": maxp,
        b"name": name_tbl,
        b"post": post,
    }
    nt = len(tables)
    sr_sfnt = (1 << (nt.bit_length() - 1)) * 16
    es_sfnt = nt.bit_length() - 1
    rs_sfnt = nt * 16 - sr_sfnt
    sfnt_hdr = struct.pack(">IHHHH", 0x00010000, nt, sr_sfnt, es_sfnt, rs_sfnt)

    offset = 12 + 16 * nt
    dirent = b""
    body = b""
    for tag in sorted(tables.keys()):
        raw = tables[tag]
        padded = pad4(raw)
        csum = sum(struct.unpack(f">{len(padded) // 4}I", padded)) & 0xFFFFFFFF
        dirent += struct.pack(">4sIII", tag, csum, offset, len(raw))
        body += padded
        offset += len(padded)

    return sfnt_hdr + dirent + body


# ---------------------------------------------------------------------------
# Phase 1B: Raw CCITT Group 4 (`CCITTFaxDecode`) Encoder & Single-Page Builder
# ---------------------------------------------------------------------------

def encode_ccitt_g4_raw(pil_1bit: Image.Image) -> Tuple[bytes, bool]:
    """
    Compress a 1-bit PIL image (`0`=black ink, `255`=white paper) into a single-strip
    raw CCITT Group 4 bitstream via `libtiff`.
    Returns `(g4_bytes, black_is_1)`.
    """
    if pil_1bit.mode != "1":
        pil_1bit = pil_1bit.convert("1")

    buf = io.BytesIO()
    tiff_info = TiffImagePlugin.ImageFileDirectory_v2()
    tiff_info[278] = max(1, pil_1bit.height)  # RowsPerStrip = full image height (single strip)
    pil_1bit.save(buf, format="TIFF", compression="group4", tiffinfo=tiff_info)

    raw_tiff = buf.getvalue()
    buf.seek(0)
    with Image.open(buf) as t_im:
        photometric = int(t_im.tag_v2.get(262, 0))  # 0 = WhiteIsZero, 1 = BlackIsZero
        offsets = t_im.tag_v2[273]
        counts = t_im.tag_v2[279]

    if isinstance(offsets, int):
        offsets = (offsets,)
    if isinstance(counts, int):
        counts = (counts,)
    if len(offsets) != 1:
        raise RuntimeError(f"Expected single-strip Group 4 TIFF, got {len(offsets)} strips")

    g4_data = raw_tiff[offsets[0] : offsets[0] + counts[0]]
    black_is_1 = photometric == 1
    return g4_data, black_is_1


def build_1bit_g4_pdf_bytes(pil_1bit: Image.Image, w_pt: float, h_pt: float) -> bytes:
    """Wrap a 1-bit PIL image directly into a single-page PDF using `/CCITTFaxDecode` Group 4."""
    if pil_1bit.mode != "1":
        pil_1bit = pil_1bit.convert("1")
    w_px, h_px = pil_1bit.size
    g4_data, black_is_1 = encode_ccitt_g4_raw(pil_1bit)
    b1_str = "true" if black_is_1 else "false"

    doc = fitz.open()
    try:
        pg = doc.new_page(width=w_pt, height=h_pt)
        parent_ref = doc.xref_get_key(pg.xref, "Parent")[1]

        x_im = doc.get_new_xref()
        doc.update_object(x_im, "<< >>")
        doc.update_stream(x_im, g4_data, compress=False)
        doc.update_object(
            x_im,
            f"<< /Type /XObject /Subtype /Image /Width {w_px} /Height {h_px} "
            f"/BitsPerComponent 1 /ColorSpace /DeviceGray /Length {len(g4_data)} "
            f"/Filter /CCITTFaxDecode "
            f"/DecodeParms << /K -1 /Columns {w_px} /Rows {h_px} /BlackIs1 {b1_str} >> >>",
        )

        x_cnt = doc.get_new_xref()
        doc.update_object(x_cnt, "<< >>")
        doc.update_stream(x_cnt, f"q {w_pt:.4f} 0 0 {h_pt:.4f} 0 0 cm /Im0 Do Q".encode("ascii"))

        doc.update_object(
            pg.xref,
            f"<< /Type /Page /Parent {parent_ref} /MediaBox [0 0 {w_pt:.4f} {h_pt:.4f}] "
            f"/Resources << /XObject << /Im0 {x_im} 0 R >> >> /Contents {x_cnt} 0 R >>",
        )
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Phase 2 & 3: Smart Image Classification, Whitening, Binarization, JPX/JPEG
# ---------------------------------------------------------------------------

def is_effectively_grayscale(pil_img: Image.Image, chroma_threshold: int = 9) -> bool:
    """Return True if an RGB image has negligible color saturation and can be stored as DeviceGray."""
    if pil_img.mode in ("1", "L"):
        return True
    rgb = pil_img.convert("RGB")
    sample = rgb.resize((min(160, rgb.width), min(160, rgb.height)), Image.Resampling.BILINEAR)
    r, g, b = sample.split()
    rg = ImageChops.difference(r, g)
    gb = ImageChops.difference(g, b)
    rb = ImageChops.difference(r, b)
    max_chroma = ImageChops.lighter(ImageChops.lighter(rg, gb), rb)
    hist = max_chroma.histogram()
    total = max(1, sample.width * sample.height)
    # Check 98.5th percentile of pixel chroma differences so tiny scanner noise specks don't force RGB
    cutoff = int(total * 0.985)
    acc = 0
    p985 = 0
    for val, cnt in enumerate(hist):
        acc += cnt
        if acc >= cutoff:
            p985 = val
            break
    return p985 <= chroma_threshold


def whiten_paper_background(
    pil_img: Image.Image,
    white_point: int = 240,
    soft_knee: int = 205,
) -> Image.Image:
    """
    Smoothly push near-white paper grain and faint reverse-side bleed-through to pure white (`255`),
    eliminating high-frequency background noise blocks in JPEG / JPEG 2000 encoders.
    """
    wp = max(180, min(254, int(white_point)))
    knee = max(120, min(wp - 8, int(soft_knee)))
    span = float(wp - knee)

    lut: List[int] = []
    for x in range(256):
        if x <= knee:
            lut.append(x)
        elif x >= wp:
            lut.append(255)
        else:
            mapped = int(round(knee + ((x - knee) / span) * (255 - knee)))
            lut.append(min(255, max(0, mapped)))

    if pil_img.mode == "L":
        return pil_img.point(lut)
    if pil_img.mode == "RGB":
        return pil_img.point(lut * 3)
    return pil_img.convert("RGB").point(lut * 3)


def is_text_like_wavelet_page(pil_img: Image.Image) -> bool:
    """
    Detect whether an IW44 / JPEG page is actually a black-and-white or yellowed-paper
    text/line-art scan (rather than a color photograph or shaded halftone illustration),
    making it safe to binarize to crisp 1-bit in `Ultra Compact` mode.
    """
    w, h = pil_img.size
    if w < 128 or h < 128:
        return False

    thumb = pil_img.convert("RGB").resize((min(200, w), min(260, h)), Image.Resampling.BILINEAR)
    r, g, b = thumb.split()

    # Reject pages with vivid multi-color graphics/photos (allowing uniform warm sepia paper tint)
    rg_diff = ImageChops.difference(r, g)
    gb_diff = ImageChops.difference(g, b)
    # Center-subtract mean tint so uniform yellowed paper doesn't look "colorful"
    n_px = max(1, thumb.width * thumb.height)
    mean_rg = sum(val * cnt for val, cnt in enumerate(rg_diff.histogram())) / n_px
    mean_gb = sum(val * cnt for val, cnt in enumerate(gb_diff.histogram())) / n_px
    high_sat = 0
    for pr, pg_v, pb in zip(r.getdata(), g.getdata(), b.getdata()):
        dev = abs( abs(pr - pg_v) - mean_rg ) + abs( abs(pg_v - pb) - mean_gb )
        if dev > 38:
            high_sat += 1
    if (high_sat / n_px) > 0.025:
        return False

    # Normalize contrast on luminance and verify bimodal ink-vs-paper distribution
    gray = ImageOps.autocontrast(thumb.convert("L"), cutoff=1)
    hist = gray.histogram()
    paper_bright = sum(hist[205:]) / n_px
    mid_tones = sum(hist[75:180]) / n_px
    dark_ink = sum(hist[:95]) / n_px

    # Typical scanned text page: >= 72% bright paper, <= 14% mid-tone gray, some dark ink (or blank)
    return paper_bright >= 0.72 and mid_tones <= 0.14 and dark_ink <= 0.24


def adaptive_binarize_pil(
    pil_img: Image.Image,
    window_radius: int = 16,
    offset: int = 15,
) -> Image.Image:
    """
    Convert a grayscale/RGB scan into a clean 1-bit PIL image (`0`=black ink, `255`=white paper)
    using local box-blur background estimation so uneven illumination and aged margins disappear.
    """
    gray = pil_img.convert("L")
    local_bg = gray.filter(ImageFilter.BoxBlur(window_radius))
    # Pixel is ink (0) when `local_bg - gray > offset`
    diff = ImageChops.subtract(local_bg, gray)
    # Also ensure absolute very-bright pixels (> 235) are always white paper
    mask_ink = diff.point(lambda d: 255 if d > offset else 0, mode="L")
    not_bright = gray.point(lambda v: 255 if v < 232 else 0, mode="L")
    ink_final = ImageChops.darker(mask_ink, not_bright)
    # Convert ink mask (`255`=ink) to standard PIL `"1"` (`0`=black ink, `255`=white paper)
    return ink_final.point(lambda v: 0 if v > 127 else 255, mode="1")


def encode_continuous_tone_stream(
    pil_img: Image.Image,
    jpeg_quality: int = 75,
    jpx_rate: Optional[float] = None,
    allow_jpx: bool = True,
    allow_grayscale: bool = True,
    chroma_threshold: int = 9,
    whiten_params: Optional[Tuple[int, int]] = None,
) -> EncodedRaster:
    """
    Compress a continuous-tone PIL image (`RGB` or `L`) into the smallest high-fidelity
    PDF-ready raster stream (`DCTDecode` optimized progressive JPEG vs `JPXDecode` JPEG 2000),
    automatically collapsing uniform backgrounds and grayscale-only images.
    """
    work = pil_img
    if allow_grayscale and is_effectively_grayscale(work, chroma_threshold=chroma_threshold):
        work = work.convert("L")
    elif work.mode not in ("RGB", "L"):
        work = work.convert("RGB")

    if whiten_params is not None:
        work = whiten_paper_background(work, white_point=whiten_params[0], soft_knee=whiten_params[1])

    # Check if image is nearly solid color (e.g. blank white/cream MRC background)
    extrema = work.getextrema()
    is_solid = False
    if work.mode == "L" and isinstance(extrema, tuple):
        is_solid = (extrema[1] - extrema[0]) <= 4
    elif work.mode == "RGB" and isinstance(extrema, tuple):
        is_solid = all((hi - lo) <= 4 for lo, hi in extrema)

    if is_solid and (work.width > 16 or work.height > 16):
        work = work.resize((8, 8), Image.Resampling.BILINEAR)

    colorspace = "DeviceGray" if work.mode == "L" else "DeviceRGB"

    # Encode optimized progressive JPEG (with 4:2:0 subsampling for RGB)
    jpg_buf = io.BytesIO()
    jpg_kwargs = {
        "format": "JPEG",
        "quality": max(20, min(96, int(jpeg_quality))),
        "optimize": True,
        "progressive": True,
    }
    if work.mode == "RGB":
        jpg_kwargs["subsampling"] = 0 if jpeg_quality >= 90 else 2  # 4:4:4 at High>=90, 4:2:0 otherwise
    work.save(jpg_buf, **jpg_kwargs)
    best_bytes = jpg_buf.getvalue()
    best_filter = "DCTDecode"

    # Try OpenJPEG JPEG 2000 (`JPXDecode`) when enabled and image has enough pixels to benefit
    if (
        allow_jpx
        and jpx_rate is not None
        and jpx_rate > 1.0
        and (work.width * work.height) >= 36_000
    ):
        try:
            jp2_buf = io.BytesIO()
            work.save(
                jp2_buf,
                format="JPEG2000",
                quality_mode="rates",
                quality_layers=[float(jpx_rate)],
                irreversible=True,
            )
            jp2_bytes = jp2_buf.getvalue()
            # Keep JPXDecode when strictly smaller than optimized DCTDecode
            if 0 < len(jp2_bytes) < int(len(best_bytes) * 0.96):
                best_bytes = jp2_bytes
                best_filter = "JPXDecode"
        except Exception:
            pass

    return EncodedRaster(
        data=best_bytes,
        width=work.width,
        height=work.height,
        colorspace=colorspace,
        pdf_filter=best_filter,
    )


def build_continuous_tone_pdf_bytes(enc: EncodedRaster, w_pt: float, h_pt: float) -> bytes:
    """Wrap an `EncodedRaster` (`DCTDecode` or `JPXDecode`) into a single-page PDF."""
    doc = fitz.open()
    try:
        pg = doc.new_page(width=w_pt, height=h_pt)
        parent_ref = doc.xref_get_key(pg.xref, "Parent")[1]

        x_im = doc.get_new_xref()
        doc.update_object(x_im, "<< >>")
        doc.update_stream(x_im, enc.data, compress=False)
        doc.update_object(
            x_im,
            f"<< /Type /XObject /Subtype /Image /Width {enc.width} /Height {enc.height} "
            f"/BitsPerComponent 8 /ColorSpace /{enc.colorspace} "
            f"/Length {len(enc.data)} /Filter /{enc.pdf_filter} >>",
        )

        x_cnt = doc.get_new_xref()
        doc.update_object(x_cnt, "<< >>")
        doc.update_stream(x_cnt, f"q {w_pt:.4f} 0 0 {h_pt:.4f} 0 0 cm /Im0 Do Q".encode("ascii"))

        doc.update_object(
            pg.xref,
            f"<< /Type /Page /Parent {parent_ref} /MediaBox [0 0 {w_pt:.4f} {h_pt:.4f}] "
            f"/Resources << /XObject << /Im0 {x_im} 0 R >> >> /Contents {x_cnt} 0 R >>",
        )
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Phase 2: Mixed Raster Content (MRC) Foreground Analysis & PDF Page Builder
# ---------------------------------------------------------------------------

def analyze_mrc_foreground(
    fg_pil: Image.Image,
    mask_1bit: Image.Image,
    uniform_tolerance: int = 30,
) -> Tuple[bool, Tuple[int, int, int]]:
    """
    Inspect the foreground layer at masked ink pixels (`mask == 0`).
    Returns `(is_single_color, median_rgb)`.
    When `is_single_color` is True, the MRC page needs no foreground raster image at all —
    just a PDF fill color (`rg`) painting the 1-bit `/ImageMask` stencil!
    """
    fg_rgb = fg_pil.convert("RGB")
    fw, fh = fg_rgb.size
    # Downsample mask with BOX filter so we sample interior ink pixels accurately
    mask_l = mask_1bit.convert("L").resize((fw, fh), Image.Resampling.BOX)

    rs: List[int] = []
    gs: List[int] = []
    bs: List[int] = []
    for (r, g, b), m in zip(fg_rgb.getdata(), mask_l.getdata()):
        if m < 160:  # Ink present
            rs.append(r)
            gs.append(g)
            bs.append(b)

    if not rs:
        return True, (0, 0, 0)

    rs_s = sorted(rs)
    gs_s = sorted(gs)
    bs_s = sorted(bs)
    mid = len(rs_s) // 2
    med_r, med_g, med_b = rs_s[mid], gs_s[mid], bs_s[mid]

    # Check 90th percentile deviation from median ink color
    devs = sorted(
        max(abs(r - med_r), abs(g - med_g), abs(b - med_b))
        for r, g, b in zip(rs, gs, bs)
    )
    p90_dev = devs[min(len(devs) - 1, int(len(devs) * 0.90))]

    # Snap near-black ink to pure (0, 0, 0) for crisp text rendering
    if max(med_r, med_g, med_b) <= 36 and (max(med_r, med_g, med_b) - min(med_r, med_g, med_b)) <= 14:
        ink_rgb = (0, 0, 0)
    else:
        ink_rgb = (med_r, med_g, med_b)

    return (p90_dev <= uniform_tolerance), ink_rgb


def build_mrc_page_pdf_bytes(
    bg_enc: EncodedRaster,
    mask_1bit: Image.Image,
    w_pt: float,
    h_pt: float,
    fg_uniform_rgb: Optional[Tuple[int, int, int]] = (0, 0, 0),
    fg_enc: Optional[EncodedRaster] = None,
) -> bytes:
    """
    Assemble a true MRC PDF page combining:
      1. Low-DPI continuous-tone background `/Bg0` (`DCTDecode` or `JPXDecode`),
      2. High-DPI 1-bit `/ImageMask true` stencil `/Msk0` (`CCITTFaxDecode`), and
      3. Either a single PDF fill color (`rg` + `/Msk0 Do`) OR a low-DPI multi-color
         foreground `/Fg0` masked by `/Mask <x_msk> 0 R`.
    """
    if mask_1bit.mode != "1":
        mask_1bit = mask_1bit.convert("1")
    mw, mh = mask_1bit.size
    g4_data, black_is_1 = encode_ccitt_g4_raw(mask_1bit)
    b1_str = "true" if black_is_1 else "false"

    doc = fitz.open()
    try:
        pg = doc.new_page(width=w_pt, height=h_pt)
        parent_ref = doc.xref_get_key(pg.xref, "Parent")[1]

        x_bg = doc.get_new_xref()
        doc.update_object(x_bg, "<< >>")
        doc.update_stream(x_bg, bg_enc.data, compress=False)
        doc.update_object(
            x_bg,
            f"<< /Type /XObject /Subtype /Image /Width {bg_enc.width} /Height {bg_enc.height} "
            f"/BitsPerComponent 8 /ColorSpace /{bg_enc.colorspace} "
            f"/Length {len(bg_enc.data)} /Filter /{bg_enc.pdf_filter} >>",
        )

        x_msk = doc.get_new_xref()
        doc.update_object(x_msk, "<< >>")
        doc.update_stream(x_msk, g4_data, compress=False)
        doc.update_object(
            x_msk,
            f"<< /Type /XObject /Subtype /Image /Width {mw} /Height {mh} "
            f"/ImageMask true /BitsPerComponent 1 /Length {len(g4_data)} "
            f"/Filter /CCITTFaxDecode "
            f"/DecodeParms << /K -1 /Columns {mw} /Rows {mh} /BlackIs1 {b1_str} >> >>",
        )

        x_cnt = doc.get_new_xref()
        doc.update_object(x_cnt, "<< >>")

        if fg_enc is not None:
            # 3-layer MRC: multi-color foreground XObject clipped by high-DPI 1-bit /Mask
            x_fg = doc.get_new_xref()
            doc.update_object(x_fg, "<< >>")
            doc.update_stream(x_fg, fg_enc.data, compress=False)
            doc.update_object(
                x_fg,
                f"<< /Type /XObject /Subtype /Image /Width {fg_enc.width} /Height {fg_enc.height} "
                f"/BitsPerComponent 8 /ColorSpace /{fg_enc.colorspace} "
                f"/Mask {x_msk} 0 R "
                f"/Length {len(fg_enc.data)} /Filter /{fg_enc.pdf_filter} >>",
            )
            stream_cmd = (
                f"q {w_pt:.4f} 0 0 {h_pt:.4f} 0 0 cm /Bg0 Do Q "
                f"q {w_pt:.4f} 0 0 {h_pt:.4f} 0 0 cm /Fg0 Do Q"
            )
            xobj_dict = f"<< /Bg0 {x_bg} 0 R /Fg0 {x_fg} 0 R >>"
        else:
            # 2-layer MRC: solid ink color painting high-DPI 1-bit /ImageMask stencil
            r_c, g_c, b_c = fg_uniform_rgb or (0, 0, 0)
            if r_c == g_c == b_c:
                color_op = f"{r_c / 255.0:.4f} g"
            else:
                color_op = f"{r_c / 255.0:.4f} {g_c / 255.0:.4f} {b_c / 255.0:.4f} rg"
            stream_cmd = (
                f"q {w_pt:.4f} 0 0 {h_pt:.4f} 0 0 cm /Bg0 Do Q "
                f"q {color_op} {w_pt:.4f} 0 0 {h_pt:.4f} 0 0 cm /Msk0 Do Q"
            )
            xobj_dict = f"<< /Bg0 {x_bg} 0 R /Msk0 {x_msk} 0 R >>"

        doc.update_stream(x_cnt, stream_cmd.encode("ascii"))
        doc.update_object(
            pg.xref,
            f"<< /Type /Page /Parent {parent_ref} /MediaBox [0 0 {w_pt:.4f} {h_pt:.4f}] "
            f"/Resources << /XObject {xobj_dict} >> /Contents {x_cnt} 0 R >>",
        )
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Phase 3: Multi-Page JBIG2 Compression Pass (`jbig2enc` -> `/JBIG2Decode`)
# ---------------------------------------------------------------------------

@dataclass
class _BitonalXrefTarget:
    xref: int
    width: int
    height: int
    is_image_mask: bool
    orig_len: int


def _extract_ccitt_xref_to_pbm(doc: fitz.Document, target: _BitonalXrefTarget, pbm_path: str) -> bool:
    """
    Decode an existing 1-bit `/CCITTFaxDecode` XObject in `doc` (either standalone `DeviceGray`
    or `/ImageMask true`) into a binary PBM (`P4`) file where black ink = `1` and white = `0`.
    """
    try:
        # Render via a tiny temporary 1-page wrapper if ImageMask (since Pixmap(doc, xref) on ImageMask can be alpha-only)
        if target.is_image_mask:
            obj_str = doc.xref_object(target.xref)
            raw_g4 = doc.xref_stream_raw(target.xref)
            tmp_d = fitz.open()
            try:
                pg = tmp_d.new_page(width=72, height=72)
                pr = tmp_d.xref_get_key(pg.xref, "Parent")[1]
                xi = tmp_d.get_new_xref()
                tmp_d.update_object(xi, "<< >>")
                tmp_d.update_stream(xi, raw_g4, compress=False)
                # Convert ImageMask to normal 1-bit DeviceGray with matching DecodeParms
                b1_m = re.search(r"/BlackIs1\s+(true|false)", obj_str)
                b1_val = b1_m.group(1) if b1_m else "false"
                tmp_d.update_object(
                    xi,
                    f"<< /Type /XObject /Subtype /Image /Width {target.width} /Height {target.height} "
                    f"/BitsPerComponent 1 /ColorSpace /DeviceGray /Length {len(raw_g4)} "
                    f"/Filter /CCITTFaxDecode "
                    f"/DecodeParms << /K -1 /Columns {target.width} /Rows {target.height} /BlackIs1 {b1_val} >> >>",
                )
                pix = fitz.Pixmap(tmp_d, xi)
            finally:
                tmp_d.close()
        else:
            pix = fitz.Pixmap(doc, target.xref)

        if pix.n > 1:
            pix = fitz.Pixmap(fitz.csGRAY, pix)
        pil_l = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        pil_1 = pil_l.point(lambda v: 0 if v < 128 else 255, mode="1")
        pil_1.save(pbm_path, format="PPM")  # Mode "1" saves as P4 binary PBM
        return os.path.isfile(pbm_path) and os.path.getsize(pbm_path) > 0
    except Exception:
        return False


def _replace_xref_with_jbig2(
    doc: fitz.Document,
    target: _BitonalXrefTarget,
    jbig2_data: bytes,
    globals_xref: Optional[int] = None,
) -> None:
    """Update a 1-bit image or stencil mask XObject in-place with `/Filter /JBIG2Decode`."""
    doc.update_stream(target.xref, jbig2_data, compress=False)
    parms = (
        f" /DecodeParms << /JBIG2Globals {globals_xref} 0 R >>"
        if globals_xref is not None
        else ""
    )
    if target.is_image_mask:
        hdr = (
            f"<< /Type /XObject /Subtype /Image /Width {target.width} /Height {target.height} "
            f"/ImageMask true /BitsPerComponent 1 /Length {len(jbig2_data)} "
            f"/Filter /JBIG2Decode{parms} >>"
        )
    else:
        hdr = (
            f"<< /Type /XObject /Subtype /Image /Width {target.width} /Height {target.height} "
            f"/BitsPerComponent 1 /ColorSpace /DeviceGray /Length {len(jbig2_data)} "
            f"/Filter /JBIG2Decode{parms} >>"
        )
    doc.update_object(target.xref, hdr)


def apply_jbig2_to_document(
    doc: fitz.Document,
    jbig2_exe: Path,
    use_symbol_mode: bool = True,
    symbol_threshold: float = 0.90,
    batch_size: int = 32,
    cancel_check=None,
) -> int:
    """
    Re-encode 1-bit `/CCITTFaxDecode` images and MRC `/ImageMask` stencils in `doc`
    using `jbig2enc` (`jbig2.exe`). Returns the count of XObjects upgraded to `/JBIG2Decode`.
    """
    targets: List[_BitonalXrefTarget] = []
    seen_xrefs = set()

    for x in range(1, doc.xref_length()):
        if x in seen_xrefs or not doc.xref_is_stream(x):
            continue
        obj = doc.xref_object(x)
        if "/Subtype /Image" not in obj or "/CCITTFaxDecode" not in obj:
            continue
        m_w = re.search(r"/Width\s+(\d+)", obj)
        m_h = re.search(r"/Height\s+(\d+)", obj)
        if not (m_w and m_h):
            continue
        is_mask = "/ImageMask true" in obj
        raw_len = len(doc.xref_stream_raw(x))
        seen_xrefs.add(x)
        targets.append(
            _BitonalXrefTarget(
                xref=x,
                width=int(m_w.group(1)),
                height=int(m_h.group(1)),
                is_image_mask=is_mask,
                orig_len=raw_len,
            )
        )

    if not targets:
        return 0

    upgraded = 0

    with tempfile.TemporaryDirectory(prefix="djvu2pdf_jb2_") as tmpdir:
        if use_symbol_mode and len(targets) >= 1:
            for b_start in range(0, len(targets), batch_size):
                if cancel_check is not None:
                    cancel_check()
                chunk = targets[b_start : b_start + batch_size]
                valid_items: List[Tuple[_BitonalXrefTarget, str]] = []
                for idx, tgt in enumerate(chunk):
                    pbm_file = os.path.join(tmpdir, f"in_{b_start}_{idx:04d}.pbm")
                    if _extract_ccitt_xref_to_pbm(doc, tgt, pbm_file):
                        valid_items.append((tgt, pbm_file))

                if not valid_items:
                    continue

                base_prefix = os.path.join(tmpdir, f"out_{b_start}")
                cmd = [
                    str(jbig2_exe),
                    "-s",
                    "-p",
                    "-t",
                    f"{symbol_threshold:.2f}",
                    "-b",
                    base_prefix,
                ] + [pbm for _, pbm in valid_items]

                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=120.0,
                    creationflags=CREATE_NO_WINDOW,
                )
                sym_path = f"{base_prefix}.sym"
                page_paths = [f"{base_prefix}.{i:04d}" for i in range(len(valid_items))]

                if proc.returncode == 0 and os.path.isfile(sym_path) and all(os.path.isfile(p) for p in page_paths):
                    sym_bytes = Path(sym_path).read_bytes()
                    jb2_streams = [Path(p).read_bytes() for p in page_paths]
                    orig_sum = sum(t.orig_len for t, _ in valid_items)
                    new_sum = len(sym_bytes) + sum(len(s) for s in jb2_streams)

                    if new_sum < orig_sum:
                        x_glob = doc.get_new_xref()
                        doc.update_object(x_glob, f"<< /Length {len(sym_bytes)} >>")
                        doc.update_stream(x_glob, sym_bytes, compress=False)
                        for (tgt, _), jb2_b in zip(valid_items, jb2_streams):
                            _replace_xref_with_jbig2(doc, tgt, jb2_b, globals_xref=x_glob)
                            upgraded += 1
        else:
            # Lossless generic mode (`jbig2 -p input.pbm` -> stdout)
            for idx, tgt in enumerate(targets):
                if cancel_check is not None:
                    cancel_check()
                pbm_file = os.path.join(tmpdir, f"single_{idx:04d}.pbm")
                if not _extract_ccitt_xref_to_pbm(doc, tgt, pbm_file):
                    continue
                proc = subprocess.run(
                    [str(jbig2_exe), "-p", pbm_file],
                    capture_output=True,
                    timeout=60.0,
                    creationflags=CREATE_NO_WINDOW,
                )
                if proc.returncode == 0 and proc.stdout and len(proc.stdout) < tgt.orig_len:
                    _replace_xref_with_jbig2(doc, tgt, proc.stdout, globals_xref=None)
                    upgraded += 1

    return upgraded
