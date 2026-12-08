"""Application entry point for the DjVu to PDF Batch Converter desktop utility."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.settings_store import get_app_base_dir, get_resource_dir
from app.styles import apply_light_palette, build_stylesheet
from app.tooltips import install_persistent_tooltips


def _load_app_icon() -> QIcon:
    for base in (get_resource_dir(), get_app_base_dir()):
        assets_dir = base / "app" / "assets"
        for name in ("app_icon.ico", "app_icon.png"):
            candidate = assets_dir / name
            if candidate.is_file():
                icon = QIcon(str(candidate))
                if not icon.isNull():
                    return icon
    return QIcon()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)

    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "WindowsUtilities.DjVuToPdfConverter.1.0"
            )
        except Exception:
            pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(args)
    app.setApplicationName("DjVu to PDF Converter")
    app.setOrganizationName("WindowsUtilities")

    app_icon = _load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    apply_light_palette(app)
    app.setStyleSheet(build_stylesheet())
    install_persistent_tooltips(app)

    window = MainWindow()
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window.show()

    # Optional CLI file/folder arguments (e.g. drag-onto-launcher support)
    cli_paths: list[Path] = []
    for raw in args[1:]:
        p = Path(raw)
        if p.is_dir():
            cli_paths.extend(window._scan_folder_for_djvu(p))
        elif p.is_file() and p.suffix.lower() in (".djvu", ".djv"):
            cli_paths.append(p)
    if cli_paths:
        window.add_djvu_paths(cli_paths)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
