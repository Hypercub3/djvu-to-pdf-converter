"""Local JSON persistence for user application preferences and custom output profiles."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .models import AppSettings, ConflictPolicy


def get_settings_file_path() -> Path:
    return Path(__file__).resolve().parent.parent / "settings.json"


def load_app_settings() -> AppSettings:
    path = get_settings_file_path()
    default_out = str(Path.home() / "Documents" / "Converted PDFs")
    settings = AppSettings(default_output_folder=default_out)
    if not path.is_file():
        return settings
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        settings.djvulibre_dir = str(data.get("djvulibre_dir", ""))
        settings.jbig2_path = str(data.get("jbig2_path", ""))
        settings.default_output_folder = str(data.get("default_output_folder", default_out))
        settings.save_alongside_source = bool(data.get("save_alongside_source", False))
        cp_raw = str(data.get("conflict_policy", ConflictPolicy.RENAME.value))
        try:
            settings.conflict_policy = ConflictPolicy(cp_raw)
        except ValueError:
            settings.conflict_policy = ConflictPolicy.RENAME
        settings.worker_threads = max(1, min(8, int(data.get("worker_threads", 4))))
        settings.thumbnail_cache_size = max(32, min(512, int(data.get("thumbnail_cache_size", 160))))
        settings.preserve_mrc_layers = bool(data.get("preserve_mrc_layers", True))
        settings.use_jpeg2000 = bool(data.get("use_jpeg2000", True))
        settings.jbig2_symbol_mode = bool(data.get("jbig2_symbol_mode", True))
        settings.active_profile_id = str(data.get("active_profile_id", "default") or "default")
        raw_active = data.get("active_profile_data")
        settings.active_profile_data = raw_active if isinstance(raw_active, dict) else None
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
