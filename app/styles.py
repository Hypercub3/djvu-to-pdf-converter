"""Fluent-inspired light desktop stylesheet and QPalette setup for consistent Windows rendering."""

from __future__ import annotations

from pathlib import Path
import tempfile

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication


def _generate_ui_assets() -> dict[str, str]:
    """Render crisp HiDPI PNG indicator icons for QCheckBox, QRadioButton, and QComboBox."""
    asset_dir = Path(tempfile.gettempdir()) / "djvu_to_pdf_ui_assets_v1"
    asset_dir.mkdir(parents=True, exist_ok=True)

    def save_icon(name: str, w: int, h: int, draw_fn) -> str:
        out = asset_dir / name
        pix = QPixmap(w, h)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_fn(p, w, h)
        p.end()
        pix.save(str(out), "PNG")
        return str(out).replace("\\", "/")

    def cb_unchecked(p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(QColor("#94A3B8"), 1.6))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 4.0, 4.0)

    def cb_hover(p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(QColor("#1967D2"), 1.6))
        p.setBrush(QColor("#F8FAFC"))
        p.drawRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 4.0, 4.0)

    def cb_checked(p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(QColor("#1967D2"), 1.4))
        p.setBrush(QColor("#1967D2"))
        p.drawRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 4.0, 4.0)
        pen = QPen(QColor("#FFFFFF"), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(w * 0.24, h * 0.52)
        path.lineTo(w * 0.43, h * 0.72)
        path.lineTo(w * 0.78, h * 0.30)
        p.drawPath(path)

    def rb_unchecked(p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(QColor("#94A3B8"), 1.6))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(1.5, 1.5, w - 3.0, h - 3.0))

    def rb_hover(p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(QColor("#1967D2"), 1.6))
        p.setBrush(QColor("#F8FAFC"))
        p.drawEllipse(QRectF(1.5, 1.5, w - 3.0, h - 3.0))

    def rb_checked(p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(QColor("#1967D2"), 1.5))
        p.setBrush(QColor("#1967D2"))
        p.drawEllipse(QRectF(1.5, 1.5, w - 3.0, h - 3.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(w * 0.32, h * 0.32, w * 0.36, h * 0.36))

    def chevron_down(p: QPainter, w: int, h: int) -> None:
        pen = QPen(QColor("#475569"), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(3.0, 5.0)
        path.lineTo(w / 2.0, h - 4.5)
        path.lineTo(w - 3.0, 5.0)
        p.drawPath(path)

    return {
        "cb_off": save_icon("cb_off.png", 18, 18, cb_unchecked),
        "cb_hover": save_icon("cb_hover.png", 18, 18, cb_hover),
        "cb_on": save_icon("cb_on.png", 18, 18, cb_checked),
        "rb_off": save_icon("rb_off.png", 18, 18, rb_unchecked),
        "rb_hover": save_icon("rb_hover.png", 18, 18, rb_hover),
        "rb_on": save_icon("rb_on.png", 18, 18, rb_checked),
        "chevron": save_icon("chevron.png", 14, 14, chevron_down),
    }


def apply_light_palette(app: QApplication) -> None:
    """Force a clean, high-contrast light QPalette independent of OS dark/light mode."""
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#F3F5F8"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#0F172A"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#F8FAFC"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1E293B"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#F8FAFC"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#0F172A"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#FFFFFF"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#1E293B"))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#DCEBFE"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#0F172A"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#94A3B8"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#94A3B8"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#94A3B8"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#94A3B8"))
    app.setPalette(pal)


APP_STYLESHEET = """
QMainWindow, QWidget#RootCentral {
    background-color: #F3F5F8;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
    color: #0F172A;
}

/* Top Navigation Tab Bar */
QFrame#TopNavBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #DCE3EE;
}

QPushButton.TopNavTab {
    background-color: transparent;
    border: none;
    border-bottom: 3px solid transparent;
    padding: 10px 16px 8px 16px;
    font-size: 13px;
    font-weight: 600;
    color: #475569;
}

QPushButton.TopNavTab:hover {
    color: #0F172A;
}

QPushButton.TopNavTab[active="true"] {
    color: #1967D2;
    border-bottom: 3px solid #1967D2;
}

/* Card Containers */
QFrame#CardFrame {
    background-color: #FFFFFF;
    border: 1px solid #DCE3EE;
    border-radius: 8px;
}

QFrame#InfoCallout {
    background-color: #EEF4FC;
    border: 1px solid #C8DDF8;
    border-radius: 7px;
}

QFrame#WarningCallout {
    background-color: #FFFBEB;
    border: 1px solid #FDE68A;
    border-radius: 7px;
}

QFrame#SummaryBanner {
    background-color: #EEF4FC;
    border: 1px solid #D4E4FA;
    border-radius: 6px;
}

/* Typography Helpers */
QLabel#CardTitle {
    font-size: 14px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#SubtleText {
    font-size: 12px;
    color: #475569;
}

QLabel#SelectedFileName {
    font-size: 14px;
    font-weight: 700;
    color: #0F172A;
}

/* Primary & Secondary Buttons */
QPushButton#PrimaryButton {
    background-color: #1967D2;
    color: #FFFFFF;
    border: 1px solid #1557B0;
    border-radius: 6px;
    padding: 6px 18px;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #1557B0;
}

QPushButton#PrimaryButton:pressed {
    background-color: #10458F;
}

QPushButton#PrimaryButton:disabled {
    background-color: #93B8EA;
    border-color: #93B8EA;
    color: #F8FAFC;
}

QPushButton#SecondaryButton {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 14px;
    font-size: 13px;
    font-weight: 500;
}

QPushButton#SecondaryButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

QPushButton#SecondaryButton:pressed {
    background-color: #F1F5F9;
}

QPushButton#SecondaryButton:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}

QPushButton#IconNavButton {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 3px 9px;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#IconNavButton:hover {
    background-color: #F1F5F9;
    border-color: #94A3B8;
}

QPushButton#IconNavButton:disabled {
    background-color: #F8FAFC;
    color: #CBD5E1;
    border-color: #E2E8F0;
}

/* Preview Sub-Tabs */
QPushButton.SubTabBtn {
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 12px;
    font-size: 13px;
    font-weight: 600;
    color: #475569;
}

QPushButton.SubTabBtn:hover {
    color: #0F172A;
}

QPushButton.SubTabBtn[active="true"] {
    color: #1967D2;
    border-bottom: 2px solid #1967D2;
}

/* Inputs & ComboBoxes */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 5px 9px;
    font-size: 13px;
}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #1967D2;
}

QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
}

QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border: none;
}

QComboBox::down-arrow {
    image: url("__CHEVRON__");
    width: 12px;
    height: 12px;
}

QSplitter::handle {
    background: transparent;
}

/* Tables & Trees */
QTableWidget, QTreeWidget {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    gridline-color: #EEF2F7;
    selection-background-color: #DCEBFE;
    selection-color: #0F172A;
    outline: 0;
}

QTableWidget::item {
    padding: 4px 8px;
    border-bottom: 1px solid #EEF2F7;
}

QTableWidget::item:selected, QTreeWidget::item:selected {
    background-color: #DCEBFE;
    color: #0F172A;
}

QHeaderView {
    background-color: #F6F8FB;
    border: none;
    border-bottom: 1px solid #DCE3EE;
}

QHeaderView::section {
    background-color: #F6F8FB;
    color: #334155;
    font-size: 12px;
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #E2E8F0;
    border-bottom: 1px solid #DCE3EE;
}

QHeaderView::section:hover {
    background-color: #EDF2F9;
}

/* Overall Progress Bar */
QProgressBar#OverallProgressBar {
    background-color: #E2E8F0;
    border: none;
    border-radius: 6px;
    height: 11px;
    max-height: 11px;
    min-height: 11px;
    text-align: center;
}

QProgressBar#OverallProgressBar::chunk {
    background-color: #1967D2;
    border-radius: 6px;
}

/* ScrollAreas & TextEdit */
QScrollArea {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
}

QTextEdit {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    padding: 8px;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
    color: #1E293B;
}

/* Scrollbars */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #CBD5E1;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #94A3B8;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #CBD5E1;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

/* Checkboxes & RadioButtons */
QCheckBox, QRadioButton {
    spacing: 8px;
    color: #1E293B;
    font-size: 13px;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    image: url("__CB_OFF__");
}
QCheckBox::indicator:hover {
    image: url("__CB_HOVER__");
}
QCheckBox::indicator:checked {
    image: url("__CB_ON__");
}

QRadioButton::indicator {
    width: 17px;
    height: 17px;
    image: url("__RB_OFF__");
}
QRadioButton::indicator:hover {
    image: url("__RB_HOVER__");
}
QRadioButton::indicator:checked {
    image: url("__RB_ON__");
}
"""


def build_stylesheet() -> str:
    assets = _generate_ui_assets()
    return (
        APP_STYLESHEET
        .replace("__CB_OFF__", assets["cb_off"])
        .replace("__CB_HOVER__", assets["cb_hover"])
        .replace("__CB_ON__", assets["cb_on"])
        .replace("__RB_OFF__", assets["rb_off"])
        .replace("__RB_HOVER__", assets["rb_hover"])
        .replace("__RB_ON__", assets["rb_on"])
        .replace("__CHEVRON__", assets["chevron"])
    )

