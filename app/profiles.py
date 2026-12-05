"""Built-in and user-defined Output Profiles for bulk settings switching and default restoration."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from .models import (
    BinarizeMethod,
    BitonalCodec,
    ColorMode,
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

DEFAULT_PROFILE_ID = "default"


def create_default_profile() -> OutputProfile:
    """Return a fresh copy of the canonical Default profile (restores all factory settings)."""
    return OutputProfile(
        id=DEFAULT_PROFILE_ID,
        name="Default",
        description=(
            "Restores standard defaults: Match source quality, Auto color, 3-layer MRC, "
            "preserve bookmarks and searchable text, modern PDF 1.5+, native page size."
        ),
        is_builtin=True,
        output_format=OutputFormat.PDF,
        quality=QualityPreset.MATCH_SOURCE,
        preserve_bookmarks=True,
        preserve_text=True,
        color_mode=ColorMode.AUTO,
        binarize_method=BinarizeMethod.ADAPTIVE,
        bw_threshold=165,
        bw_adaptive_offset=14,
        mrc_mode=MrcMode.PRESERVE,
        paper_whitening="auto",
        contrast=1.0,
        gamma=1.0,
        despeckle=False,
        invert_colors=False,
        resolution_mode=ResolutionMode.AUTO,
        target_dpi=300,
        resolution_scale_pct=100,
        custom_mask_dpi=0,
        custom_bg_dpi=0,
        continuous_codec=ContinuousCodec.AUTO,
        use_jpeg2000=True,
        jpeg_quality=0,
        jpeg_subsampling="auto",
        jpx_rate=0.0,
        bitonal_codec=BitonalCodec.AUTO,
        jbig2_symbol_mode=True,
        jbig2_path="",
        jbig2_threshold=0.90,
        target_max_mb=0.0,
        page_size_mode=PageSizeMode.NATIVE,
        custom_page_width_mm=210.0,
        custom_page_height_mm=297.0,
        auto_rotate_landscape=True,
        margin_mm=0.0,
        auto_crop_borders=False,
        trim_whitespace=False,
        auto_deskew=False,
        spread_split_mode=SpreadSplitMode.NONE,
        page_range="",
        split_mode=SplitMode.NONE,
        split_every_n_pages=100,
        split_max_mb=25.0,
        pdf_compatibility=PdfCompatibility.MODERN_1_5,
        fast_web_view=False,
        initial_page_layout=InitialPageLayout.DEFAULT,
        initial_page_mode=InitialPageMode.DEFAULT,
        front_matter_roman_pages=0,
        meta_title="",
        meta_author="",
        meta_subject="",
        meta_keywords="",
        strip_metadata=False,
        encrypt_pdf=False,
        user_password="",
        owner_password="",
        allow_print=True,
        allow_copy=True,
        allow_modify=False,
        filename_template="{name}",
        preserve_folder_structure=False,
        tiff_compression="auto",
        cbz_image_format="jpeg",
        cbz_quality=82,
    )


def get_builtin_profiles() -> List[OutputProfile]:
    """Return all built-in bulk profiles, always starting with 'Default'."""
    return [
        create_default_profile(),
        OutputProfile(
            id="builtin_bw_crisp",
            name="Crisp Black & White (E-Ink)",
            description=(
                "Forces clean 1-bit black & white output using Adaptive Local binarization, "
                "despeckle noise removal, and 240 DPI cap. Ideal for e-readers and tiny text archives."
            ),
            is_builtin=True,
            quality=QualityPreset.CUSTOM,
            color_mode=ColorMode.BW_1BIT,
            binarize_method=BinarizeMethod.ADAPTIVE,
            bw_adaptive_offset=14,
            despeckle=True,
            custom_mask_dpi=240,
            bitonal_codec=BitonalCodec.AUTO,
        ),
        OutputProfile(
            id="builtin_mrc_mask_only",
            name="Clean Text Mask Only (Drop Background)",
            description=(
                "Extracts only the sharp 1-bit DjVu foreground text mask on compound MRC scans, "
                "discarding yellowed paper backgrounds for ultra-small, spotless PDFs."
            ),
            is_builtin=True,
            quality=QualityPreset.STANDARD,
            mrc_mode=MrcMode.MASK_ONLY,
            paper_whitening="strong",
            despeckle=True,
            custom_mask_dpi=300,
        ),
        OutputProfile(
            id="builtin_grayscale_balanced",
            name="Grayscale Balanced (200 DPI)",
            description=(
                "Converts all pages to 8-bit Grayscale at up to 200 DPI with subtle paper whitening. "
                "Preserves tonal illustrations while shrinking color scans significantly."
            ),
            is_builtin=True,
            quality=QualityPreset.STANDARD,
            color_mode=ColorMode.GRAYSCALE,
            paper_whitening="subtle",
            custom_bg_dpi=200,
            jpeg_quality=72,
        ),
        OutputProfile(
            id="builtin_archival_pdfa",
            name="Archival PDF/A-2b (High Fidelity)",
            description=(
                "Produces standards-compliant PDF/A-2b with embedded sRGB OutputIntent, XMP metadata, "
                "native resolution, and lossless CCITT G4 bitonal streams for long-term preservation."
            ),
            is_builtin=True,
            quality=QualityPreset.HIGH,
            color_mode=ColorMode.AUTO,
            bitonal_codec=BitonalCodec.CCITT_G4,
            continuous_codec=ContinuousCodec.JPEG,
            use_jpeg2000=False,
            jbig2_symbol_mode=False,
            jpeg_quality=92,
            jpeg_subsampling="4:4:4",
            paper_whitening="off",
            pdf_compatibility=PdfCompatibility.PDFA_2B,
            initial_page_mode=InitialPageMode.USE_OUTLINES,
        ),
        OutputProfile(
            id="builtin_legacy_pdf14",
            name="Legacy Compatible (PDF 1.4)",
            description=(
                "Maximizes compatibility with older e-readers, printers, and viewers: PDF 1.4 without "
                "Object Streams, JPEG 2000, or JBIG2 (uses universal JPEG + CCITT Group 4 only)."
            ),
            is_builtin=True,
            quality=QualityPreset.STANDARD,
            continuous_codec=ContinuousCodec.JPEG,
            use_jpeg2000=False,
            bitonal_codec=BitonalCodec.CCITT_G4,
            jbig2_symbol_mode=False,
            jpeg_quality=76,
            pdf_compatibility=PdfCompatibility.LEGACY_1_4,
        ),
        OutputProfile(
            id="builtin_tablet_reader",
            name="Tablet & Book Reader (Clean Margins)",
            description=(
                "Grayscale 180 DPI, auto-crops black scanner borders, trims whitespace with clean 6 mm "
                "margins, auto-splits 2-page landscape spreads (LTR), and opens with bookmarks visible."
            ),
            is_builtin=True,
            quality=QualityPreset.CUSTOM,
            color_mode=ColorMode.GRAYSCALE,
            paper_whitening="subtle",
            custom_mask_dpi=220,
            custom_bg_dpi=180,
            jpeg_quality=70,
            auto_crop_borders=True,
            trim_whitespace=True,
            margin_mm=6.0,
            spread_split_mode=SpreadSplitMode.AUTO_LTR,
            initial_page_mode=InitialPageMode.USE_OUTLINES,
        ),
        OutputProfile(
            id="builtin_ultra_compact",
            name="Ultra Compact Hybrid Archive",
            description=(
                "Smallest practical file size: Smart Hybrid binarization (1-bit text, tonal photos), "
                "strong paper whitening, despeckle, and aggressive MRC/JBIG2/JPX compression."
            ),
            is_builtin=True,
            quality=QualityPreset.ULTRA_COMPACT,
            color_mode=ColorMode.BW_1BIT,
            binarize_method=BinarizeMethod.SMART_HYBRID,
            paper_whitening="strong",
            despeckle=True,
            bitonal_codec=BitonalCodec.JBIG2_LOSSY,
            jbig2_threshold=0.86,
        ),
        OutputProfile(
            id="builtin_cbz_archive",
            name="CBZ Image Archive (Comics / Scans)",
            description=(
                "Exports pages as a numbered JPEG image archive (.cbz) suitable for comic readers "
                "and tablet galleries."
            ),
            is_builtin=True,
            output_format=OutputFormat.CBZ,
            quality=QualityPreset.STANDARD,
            preserve_bookmarks=False,
            preserve_text=False,
            cbz_image_format="jpeg",
            cbz_quality=84,
        ),
        OutputProfile(
            id="builtin_multipage_tiff",
            name="Multi-Page Archival TIFF",
            description=(
                "Exports a multi-page TIFF (.tif) using lossless CCITT Group 4 for bitonal scans "
                "and LZW compression for grayscale/color pages."
            ),
            is_builtin=True,
            output_format=OutputFormat.TIFF,
            quality=QualityPreset.HIGH,
            preserve_bookmarks=False,
            preserve_text=False,
            tiff_compression="auto",
        ),
    ]


class ProfileManager:
    """Manages built-in profiles and persistent user-created custom profiles."""

    def __init__(self, custom_profile_dicts: Optional[List[Dict]] = None) -> None:
        self._builtins: List[OutputProfile] = get_builtin_profiles()
        self._customs: List[OutputProfile] = []
        if custom_profile_dicts:
            for raw in custom_profile_dicts:
                try:
                    prof = OutputProfile.from_dict(raw)
                    prof.is_builtin = False
                    if not prof.id or prof.id == DEFAULT_PROFILE_ID or any(b.id == prof.id for b in self._builtins):
                        prof.id = f"custom_{uuid.uuid4().hex[:10]}"
                    if not prof.name.strip():
                        prof.name = "Custom Profile"
                    self._customs.append(prof)
                except Exception:
                    continue

    def all_profiles(self) -> List[OutputProfile]:
        return [p.clone() for p in self._builtins] + [p.clone() for p in self._customs]

    def builtin_profiles(self) -> List[OutputProfile]:
        return [p.clone() for p in self._builtins]

    def custom_profiles(self) -> List[OutputProfile]:
        return [p.clone() for p in self._customs]

    def get_default_profile(self) -> OutputProfile:
        return create_default_profile()

    def get_by_id(self, profile_id: str) -> Optional[OutputProfile]:
        for p in self._builtins:
            if p.id == profile_id:
                return p.clone()
        for p in self._customs:
            if p.id == profile_id:
                return p.clone()
        return None

    def get_by_name(self, name: str) -> Optional[OutputProfile]:
        target = name.strip().lower()
        for p in self._builtins + self._customs:
            if p.name.strip().lower() == target:
                return p.clone()
        return None

    def save_custom_profile(self, profile: OutputProfile, overwrite_existing_id: bool = True) -> OutputProfile:
        """Save a new custom profile or update an existing custom profile by ID."""
        saved = profile.clone(is_builtin=False)
        saved.name = saved.name.strip() or "Custom Profile"

        if overwrite_existing_id:
            for idx, existing in enumerate(self._customs):
                if existing.id == saved.id:
                    self._customs[idx] = saved
                    return saved.clone()

        if not saved.id or any(b.id == saved.id for b in self._builtins) or any(c.id == saved.id for c in self._customs):
            saved.id = f"custom_{uuid.uuid4().hex[:10]}"

        self._customs.append(saved)
        return saved.clone()

    def delete_custom_profile(self, profile_id: str) -> bool:
        """Delete a custom profile. Built-in profiles (including Default) cannot be deleted."""
        for idx, existing in enumerate(self._customs):
            if existing.id == profile_id:
                self._customs.pop(idx)
                return True
        return False

    def rename_custom_profile(self, profile_id: str, new_name: str) -> Optional[OutputProfile]:
        clean = new_name.strip()
        if not clean:
            return None
        for existing in self._customs:
            if existing.id == profile_id:
                existing.name = clean
                return existing.clone()
        return None

    def to_custom_dicts(self) -> List[Dict]:
        return [p.to_dict() for p in self._customs]

    def export_profiles_json(self, path: Path, include_builtins: bool = False) -> int:
        targets = self.all_profiles() if include_builtins else self.custom_profiles()
        payload = {
            "schema_version": 1,
            "profiles": [p.to_dict() for p in targets],
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return len(targets)

    def import_profiles_json(self, path: Path) -> List[OutputProfile]:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("profiles", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        imported: List[OutputProfile] = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            prof = OutputProfile.from_dict(item)
            prof.is_builtin = False
            # Avoid colliding with built-in IDs/names
            if any(b.id == prof.id for b in self._builtins) or not prof.id:
                prof.id = f"custom_{uuid.uuid4().hex[:10]}"
            if any(b.name.lower() == prof.name.lower() for b in self._builtins):
                prof.name = f"{prof.name} (Imported)"
            saved = self.save_custom_profile(prof, overwrite_existing_id=True)
            imported.append(saved)
        return imported
