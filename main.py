"""Application entry point for the DjVu to PDF Batch Converter desktop utility."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.styles import apply_light_palette, build_stylesheet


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

    apply_light_palette(app)
    app.setStyleSheet(build_stylesheet())

    window = MainWindow()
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
