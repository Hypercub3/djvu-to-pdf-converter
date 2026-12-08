"""Local JSON persistence for user application preferences and custom output profiles."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

from .models import AppSettings, ConflictPolicy


def get_app_base_dir() -> Path:
    """Return the writable application root directory (next to the .exe when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_dir() -> Path:
    """Return the read-only bundled resource root (_MEIPASS when frozen, app root otherwise)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass).resolve()
    return get_app_base_dir()


def get_settings_file_path() -> Path:
    return get_app_base_dir() / "settings.json"


def load_app_settings() -> AppSettings:
    path = get_settings_file_path()
    default_out = str(Path.home() / "Documents" / "Converted PDFs")
    settings = AppSettings(default_output_folder=default_out)
    if not path.is_file():
        return settings
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        settings.djvulibre_dir = str(data.get("djvulibre_dir", ""))
        settings.default_output_folder = str(data.get("default_output_folder", default_out))
        settings.save_alongside_source = bool(data.get("save_alongside_source", False))
        cp_raw = str(data.get("conflict_policy", ConflictPolicy.RENAME.value))
        try:
            settings.conflict_policy = ConflictPolicy(cp_raw)
        except ValueError:
            settings.conflict_policy = ConflictPolicy.RENAME
        settings.worker_threads = max(1, min(8, int(data.get("worker_threads", 4))))
        settings.thumbnail_cache_size = max(32, min(512, int(data.get("thumbnail_cache_size", 160))))
        settings.active_profile_id = str(data.get("active_profile_id", "default") or "default")
        raw_active = data.get("active_profile_data")
        if isinstance(raw_active, dict):
            # Migrate legacy top-level compression keys into active_profile_data if missing
            if "use_jpeg2000" not in raw_active and "use_jpeg2000" in data:
                raw_active["use_jpeg2000"] = bool(data["use_jpeg2000"])
            if "jbig2_symbol_mode" not in raw_active and "jbig2_symbol_mode" in data:
                raw_active["jbig2_symbol_mode"] = bool(data["jbig2_symbol_mode"])
            if "jbig2_path" not in raw_active and "jbig2_path" in data:
                raw_active["jbig2_path"] = str(data["jbig2_path"])
            if "mrc_mode" not in raw_active and "preserve_mrc_layers" in data:
                raw_active["mrc_mode"] = "preserve" if bool(data["preserve_mrc_layers"]) else "flatten"
            settings.active_profile_data = raw_active
        else:
            settings.active_profile_data = None
        raw_customs = data.get("custom_profiles")
        settings.custom_profiles = (
            [p for p in raw_customs if isinstance(p, dict)]
            if isinstance(raw_customs, list)
            else []
        )
    except Exception:
        pass
    return settings


def save_app_settings(settings: AppSettings) -> None:
    path = get_settings_file_path()
    payload = asdict(settings)
    payload["conflict_policy"] = settings.conflict_policy.value
    try:
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass
