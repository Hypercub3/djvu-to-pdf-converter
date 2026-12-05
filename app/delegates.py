"""Custom Qt item delegates for checkboxes, inline progress bars, status icons, and pill badges."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHeaderView, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from .models import PreservedState, QueueStatus

ROLE_CHECKED = Qt.ItemDataRole.UserRole + 1
ROLE_PROGRESS = Qt.ItemDataRole.UserRole + 2
ROLE_STATUS = Qt.ItemDataRole.UserRole + 3
ROLE_PRESERVED = Qt.ItemDataRole.UserRole + 4
ROLE_ANIM_ANGLE = Qt.ItemDataRole.UserRole + 5
ROLE_IS_RESULTS_TABLE = Qt.ItemDataRole.UserRole + 6


def draw_checkbox_box(painter: QPainter, center: QPointF, checked: bool, partial: bool = False) -> None:
    """Draw a crisp 16x16 rounded checkbox matching Windows 11 / mockup styling."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    box = QRectF(center.x() - 8.0, center.y() - 8.0, 16.0, 16.0)

    if checked or partial:
        painter.setPen(QPen(QColor("#1967D2"), 1.2))
        painter.setBrush(QColor("#1967D2"))
        painter.drawRoundedRect(box, 3.5, 3.5)

        pen = QPen(QColor("#FFFFFF"), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if partial:
            painter.drawLine(QPointF(box.left() + 4.0, box.center().y()), QPointF(box.right() - 4.0, box.center().y()))
        else:
            path = QPainterPath()
            path.moveTo(box.left() + 3.6, box.center().y() + 0.3)
            path.lineTo(box.left() + 6.7, box.bottom() - 4.2)
            path.lineTo(box.right() - 3.4, box.top() + 4.4)
            painter.drawPath(path)
    else:
        painter.setPen(QPen(QColor("#94A3B8"), 1.3))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(box, 3.5, 3.5)

    painter.restore()


class CheckableHeaderView(QHeaderView):
    """Horizontal table header with a clickable select-all checkbox in section 0."""

    toggle_all_requested = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._all_checked = False
        self._partial = False
        self.setSectionsClickable(True)

    def set_check_state(self, all_checked: bool, partial: bool = False) -> None:
        if self._all_checked != all_checked or self._partial != partial:
            self._all_checked = all_checked
            self._partial = partial
            self.viewport().update()

    def paintSection(self, painter: QPainter, rect: QRect, logicalIndex: int) -> None:
        painter.save()
        super().paintSection(painter, rect, logicalIndex)
        painter.restore()
        if logicalIndex == 0:
            # Clear text in section 0 and draw centered checkbox
            painter.save()
            painter.fillRect(rect.adjusted(1, 1, -1, -2), QColor("#F6F8FB"))
            draw_checkbox_box(painter, QRectF(rect).center(), self._all_checked, self._partial)
            painter.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        idx = self.logicalIndexAt(pos)
        if idx == 0 and event.button() == Qt.MouseButton.LeftButton:
            sec_w = self.sectionSize(0)
            if 3 <= pos.x() <= max(4, sec_w - 5):
                next_val = not self._all_checked
                self._all_checked = next_val
                self._partial = False
                self.viewport().update()
                self.toggle_all_requested.emit(next_val)
                event.accept()
                return
        super().mousePressEvent(event)


class CheckboxCellDelegate(QStyledItemDelegate):
    """Centered interactive checkbox cell delegate for column 0 of the Queue table."""

    toggled = Signal(int, bool)  # (row, checked)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#DCEBFE"))
        checked = bool(index.data(ROLE_CHECKED))
        draw_checkbox_box(painter, QRectF(option.rect).center(), checked)
        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if option.rect.contains(event.position().toPoint()):
                new_val = not bool(index.data(ROLE_CHECKED))
                model.setData(index, new_val, ROLE_CHECKED)
                self.toggled.emit(index.row(), new_val)
                return True
        return False


class ProgressCellDelegate(QStyledItemDelegate):
    """Inline rounded progress bar + right-aligned percentage text (matching mockup)."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#DCEBFE"))

        pct = int(index.data(ROLE_PROGRESS) or 0)
        pct = max(0, min(100, pct))
        status_val = str(index.data(ROLE_STATUS) or QueueStatus.QUEUED.value)

        r = option.rect.adjusted(10, 0, -10, 0)
        text_width = 40
        bar_width = max(30, r.width() - text_width - 8)
        bar_height = 9.0
        bar_y = r.center().y() - bar_height / 2.0

        track_rect = QRectF(r.left(), bar_y, bar_width, bar_height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#E2E8F0"))
        painter.drawRoundedRect(track_rect, 4.5, 4.5)

        if pct > 0:
            fill_w = max(bar_height, bar_width * (pct / 100.0))
            fill_w = min(bar_width, fill_w)
            fill_rect = QRectF(r.left(), bar_y, fill_w, bar_height)
            if status_val == QueueStatus.FAILED.value:
                bar_color = QColor("#DC2626")
            elif status_val == QueueStatus.PAUSED.value:
                bar_color = QColor("#D97706")
            else:
                bar_color = QColor("#1967D2")
            painter.setBrush(bar_color)
            painter.drawRoundedRect(fill_rect, 4.5, 4.5)

        txt_rect = QRectF(r.right() - text_width, r.top(), text_width, r.height())
        font = QFont(option.font)
        font.setPointSize(9)
        if pct == 100 or status_val == QueueStatus.CONVERTING.value:
            font.setWeight(QFont.Weight.DemiBold)
            painter.setPen(QColor("#1967D2") if pct == 100 else QColor("#0F172A"))
        else:
            painter.setPen(QColor("#475569"))
        painter.setFont(font)
        painter.drawText(txt_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pct}%")

        painter.restore()


class StatusIconDelegate(QStyledItemDelegate):
    """Draws vector status icon + text for Queue Status column or Results File column."""

    def __init__(self, parent=None, anim_provider=None) -> None:
        super().__init__(parent)
        self._anim_provider = anim_provider

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        base = super().sizeHint(option, index)
        status_raw = str(index.data(ROLE_STATUS) or QueueStatus.QUEUED.value)
        is_results = bool(index.data(ROLE_IS_RESULTS_TABLE))
        if not is_results and status_raw in (QueueStatus.CONVERTING.value, QueueStatus.PAUSED.value):
            return QSize(max(base.width(), 132), max(base.height(), 32))
        label = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        fm = QFontMetrics(option.font)
        needed_w = fm.horizontalAdvance(label) + 46
        return QSize(max(base.width(), needed_w), max(base.height(), 32))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#DCEBFE"))

        status_raw = str(index.data(ROLE_STATUS) or QueueStatus.QUEUED.value)
        is_results = bool(index.data(ROLE_IS_RESULTS_TABLE))
        label = str(index.data(Qt.ItemDataRole.DisplayRole) or "")

        r = option.rect.adjusted(10, 0, -8, 0)
        cx = r.left() + 8.0
        cy = r.center().y()
        icon_rect = QRectF(cx - 7.5, cy - 7.5, 15.0, 15.0)

        if status_raw == QueueStatus.COMPLETED.value:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#22A047"))
            painter.drawEllipse(icon_rect)
            pen = QPen(QColor("#FFFFFF"), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            chk = QPainterPath()
            chk.moveTo(icon_rect.left() + 3.6, cy + 0.2)
            chk.lineTo(icon_rect.left() + 6.4, icon_rect.bottom() - 4.0)
            chk.lineTo(icon_rect.right() - 3.4, icon_rect.top() + 4.2)
            painter.drawPath(chk)

        elif status_raw in (QueueStatus.CONVERTING.value, QueueStatus.INSPECTING.value):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#BFDBFE"), 2.0))
            painter.drawEllipse(icon_rect)
            angle = self._anim_provider() if self._anim_provider else 45
            arc_pen = QPen(QColor("#1967D2"), 2.1)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            painter.drawArc(icon_rect, int(-angle * 16), int(110 * 16))

        elif status_raw == QueueStatus.PAUSED.value:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#D97706"))
            painter.drawEllipse(icon_rect)
            pen = QPen(QColor("#FFFFFF"), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(QPointF(cx - 2.3, cy - 3.5), QPointF(cx - 2.3, cy + 3.5))
            painter.drawLine(QPointF(cx + 2.3, cy - 3.5), QPointF(cx + 2.3, cy + 3.5))

        elif status_raw == QueueStatus.FAILED.value:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#DC2626"))
            painter.drawEllipse(icon_rect)
            pen = QPen(QColor("#FFFFFF"), 1.9)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(QPointF(cx, cy - 3.8), QPointF(cx, cy + 0.8))
            painter.drawPoint(QPointF(cx, cy + 3.8))

        elif status_raw in (QueueStatus.STOPPED.value, QueueStatus.SKIPPED.value):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#64748B"), 1.5))
            painter.drawEllipse(icon_rect)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#64748B"))
            painter.drawRect(QRectF(cx - 2.8, cy - 2.8, 5.6, 5.6))

        else:  # QUEUED
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#94A3B8"), 1.5))
            painter.drawEllipse(icon_rect)
            if is_results:
                # Subtle clock hands inside queued circle (matching mockup's Results table)
                hand_pen = QPen(QColor("#94A3B8"), 1.3)
                hand_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(hand_pen)
                painter.drawLine(QPointF(cx, cy - 3.6), QPointF(cx, cy))
                painter.drawLine(QPointF(cx, cy), QPointF(cx + 2.6, cy + 1.4))

        txt_rect = QRectF(r.left() + 23.0, r.top(), max(20.0, r.width() - 23.0), r.height())
        if not is_results and status_raw in (QueueStatus.CONVERTING.value, QueueStatus.PAUSED.value):
            pct = max(0, min(100, int(index.data(ROLE_PROGRESS) or 0)))
            pct_w = 34.0
            bar_w = max(24.0, txt_rect.width() - pct_w - 6.0)
            bar_h = 8.0
            bar_y = txt_rect.center().y() - bar_h / 2.0

            track = QRectF(txt_rect.left(), bar_y, bar_w, bar_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#E2E8F0"))
            painter.drawRoundedRect(track, 4.0, 4.0)

            if pct > 0:
                fill_w = max(bar_h, min(bar_w, bar_w * (pct / 100.0)))
                fill_col = QColor("#D97706") if status_raw == QueueStatus.PAUSED.value else QColor("#1967D2")
                painter.setBrush(fill_col)
                painter.drawRoundedRect(QRectF(txt_rect.left(), bar_y, fill_w, bar_h), 4.0, 4.0)

            pct_rect = QRectF(txt_rect.right() - pct_w, txt_rect.top(), pct_w, txt_rect.height())
            p_font = QFont(option.font)
            p_font.setPointSize(9)
            p_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(p_font)
            painter.setPen(QColor("#B45309") if status_raw == QueueStatus.PAUSED.value else QColor("#0F172A"))
            painter.drawText(pct_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pct}%")
        else:
            font = QFont(option.font)
            painter.setFont(font)
            painter.setPen(QColor("#0F172A") if status_raw != QueueStatus.FAILED.value else QColor("#B91C1C"))
            elided = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, int(txt_rect.width()))
            painter.drawText(txt_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

        painter.restore()


class PillBadgeDelegate(QStyledItemDelegate):
    """Renders rounded status pills ('Yes', 'None in source', 'Off', 'No', or '—') in Results."""

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        base = super().sizeHint(option, index)
        state_raw = str(index.data(ROLE_PRESERVED) or PreservedState.PENDING.value)
        label_override = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        default_map = {
            PreservedState.YES.value: "Yes",
            PreservedState.NONE_IN_SOURCE.value: "None in source",
            PreservedState.DISABLED.value: "Not requested",
            PreservedState.NO.value: "No",
        }
        txt = label_override or default_map.get(state_raw, "—")
        f = QFont(option.font)
        f.setPointSize(9)
        f.setWeight(QFont.Weight.DemiBold)
        w = QFontMetrics(f).horizontalAdvance(txt) + 38
        return QSize(max(base.width(), w), max(base.height(), 30))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#DCEBFE"))

        state_raw = str(index.data(ROLE_PRESERVED) or PreservedState.PENDING.value)
        label_override = str(index.data(Qt.ItemDataRole.DisplayRole) or "")

        if state_raw == PreservedState.PENDING.value:
            painter.setPen(QColor("#64748B"))
            painter.drawText(option.rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "   —")
            painter.restore()
            return

        style_map = {
            PreservedState.YES.value: ("Yes", QColor("#DCFCE7"), QColor("#BBF7D0"), QColor("#15803D")),
            PreservedState.NONE_IN_SOURCE.value: ("None in source", QColor("#F1F5F9"), QColor("#CBD5E1"), QColor("#475569")),
            PreservedState.DISABLED.value: ("Not requested", QColor("#F8FAFC"), QColor("#E2E8F0"), QColor("#64748B")),
            PreservedState.NO.value: ("No", QColor("#FEE2E2"), QColor("#FECACA"), QColor("#B91C1C")),
        }
        default_text, bg_col, border_col, fg_col = style_map.get(
            state_raw, ("—", QColor("#F1F5F9"), QColor("#E2E8F0"), QColor("#475569"))
        )
        pill_text = label_override if label_override else default_text

        font = QFont(option.font)
        font.setPointSize(9)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)

        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(pill_text)
        pill_w = max(42, tw + 18)
        pill_h = 20.0
        x = option.rect.left() + 8.0
        y = option.rect.center().y() - pill_h / 2.0
        pill_rect = QRectF(x, y, min(pill_w, option.rect.width() - 12.0), pill_h)

        painter.setPen(QPen(border_col, 1.0))
        painter.setBrush(bg_col)
        painter.drawRoundedRect(pill_rect, 9.5, 9.5)

        painter.setPen(fg_col)
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, pill_text)
        painter.restore()
