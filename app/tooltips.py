"""Application-wide persistent hover tooltip manager and rich tooltip formatting helpers.

Tooltips appear on hover across all widgets, disabled controls, QMenu / submenu items,
QComboBox dropdown entries, QTableWidget / QTreeWidget items, QHeaderView sections,
QTabBar tabs, and custom canvas views, and stay visible indefinitely until the mouse
is moved (or dismissed by click, scroll, key press, focus loss, or target hide).
"""

from __future__ import annotations

import html
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QFont,
    QGuiApplication,
    QHelpEvent,
    QTextDocument,
    QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QFrame,
    QHeaderView,
    QLabel,
    QMenu,
    QTabBar,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

# ---------------------------------------------------------------------------
# Rich Tooltip Formatting & Attachment Helpers
# ---------------------------------------------------------------------------

_TOOLTIP_MAX_TEXT_WIDTH = 390
_HOVER_DELAY_MS = 450
_HOVER_RECHECK_MS = 280
_CURSOR_WATCH_MS = 45
_MOVE_DISMISS_MANHATTAN_PX = 3


def format_tooltip(
    title: str,
    summary: str = "",
    details: Sequence[str] = (),
    note: str = "",
) -> str:
    """Build a crisp, readable HTML tooltip with title, summary, optional bullets, and hint note."""
    parts: list[str] = []
    if title:
        parts.append(
            f"<div style='font-weight:700; font-size:12.5px; color:#FFFFFF; "
            f"margin-bottom:{'4px' if (summary or details or note) else '0px'};'>"
            f"{html.escape(title)}</div>"
        )
    if summary:
        parts.append(
            f"<div style='font-size:12px; color:#E2E8F0; line-height:135%; "
            f"margin-bottom:{'5px' if (details or note) else '0px'};'>"
            f"{html.escape(summary)}</div>"
        )
    if details:
        bullet_rows: list[str] = []
        for item in details:
            if not item:
                continue
            if ":" in item:
                lead, rest = item.split(":", 1)
                if 1 <= len(lead.strip()) <= 44:
                    item_html = (
                        f"<b style='color:#F8FAFC;'>{html.escape(lead.strip())}:</b>"
                        f"{html.escape(rest)}"
                    )
                else:
                    item_html = html.escape(item)
            else:
                item_html = html.escape(item)
            bullet_rows.append(
                f"<tr>"
                f"<td valign='top' style='padding:1px 5px 2px 0px; color:#60A5FA; font-weight:700;'>•</td>"
                f"<td valign='top' style='padding:1px 0px 2px 0px; color:#CBD5E1; font-size:11.5px; "
                f"line-height:130%;'>{item_html}</td>"
                f"</tr>"
            )
        if bullet_rows:
            parts.append(
                "<table cellspacing='0' cellpadding='0' border='0' style='margin-top:2px; margin-bottom:2px;'>"
                + "".join(bullet_rows)
                + "</table>"
            )
    if note:
        parts.append(
            f"<div style='font-size:11px; color:#93C5FD; margin-top:5px; "
            f"padding-top:4px; border-top:1px solid #334155; line-height:130%;'>"
            f"{html.escape(note)}</div>"
        )
    return "<div data-rich-tip='1'>" + "".join(parts) + "</div>"


def set_widget_tooltip(widget: QWidget, text: str) -> None:
    """Assign a detailed tooltip to a single widget."""
    widget.setToolTip(text)


def set_paired_tooltip(text: str, *widgets: Optional[QWidget]) -> None:
    """Assign the same detailed tooltip to a control and its associated label(s)."""
    for w in widgets:
        if w is not None:
            w.setToolTip(text)


def set_action_tooltip(action: QAction, text: str) -> None:
    """Assign a detailed tooltip to a QAction and tag it as explicitly detailed."""
    action.setToolTip(text)
    action.setProperty("_has_detailed_tooltip", True)


def set_menu_tooltip(menu: QMenu, text: str) -> None:
    """Assign a detailed tooltip to a submenu's menuAction and enable menu tooltips."""
    menu.setToolTipsVisible(True)
    set_action_tooltip(menu.menuAction(), text)


def set_combo_item_tooltips(
    combo: QComboBox,
    tooltips_by_data: Mapping[Any, str],
) -> None:
    """Assign per-item hover tooltips (ToolTipRole) on a QComboBox matched by itemData."""
    for idx in range(combo.count()):
        data = combo.itemData(idx)
        tip = tooltips_by_data.get(data)
        if not tip and isinstance(data, str):
            tip = tooltips_by_data.get(data.strip())
        if tip:
            combo.setItemData(idx, tip, Qt.ItemDataRole.ToolTipRole)


def set_combo_item_tooltips_by_text(
    combo: QComboBox,
    tooltips_by_text: Mapping[str, str],
) -> None:
    """Assign per-item hover tooltips (ToolTipRole) on a QComboBox matched by display text."""
    for idx in range(combo.count()):
        tip = tooltips_by_text.get(combo.itemText(idx))
        if tip:
            combo.setItemData(idx, tip, Qt.ItemDataRole.ToolTipRole)


def _to_html_body(raw_text: str) -> str:
    """Convert plain-text multi-line tooltips or pre-formatted HTML into safe display HTML."""
    txt = (raw_text or "").strip()
    if not txt:
        return ""
    if "data-rich-tip=" in txt or Qt.mightBeRichText(txt):
        return txt

    lines = [line for line in txt.splitlines()]
    if len(lines) == 1:
        return (
            f"<div style='font-size:12px; color:#F1F5F9; line-height:135%;'>"
            f"{html.escape(lines[0])}</div>"
        )

    out: list[str] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            out.append("<div style='height:4px;'></div>")
            continue
        if idx == 0:
            out.append(
                f"<div style='font-weight:700; font-size:12px; color:#FFFFFF; margin-bottom:3px;'>"
                f"{html.escape(stripped)}</div>"
            )
        elif stripped.startswith("•"):
            body = stripped[1:].strip()
            if ":" in body:
                lead, rest = body.split(":", 1)
                if 1 <= len(lead.strip()) <= 36:
                    item_html = f"<b style='color:#F8FAFC;'>{html.escape(lead.strip())}:</b>{html.escape(rest)}"
                else:
                    item_html = html.escape(body)
            else:
                item_html = html.escape(body)
            out.append(
                f"<div style='font-size:11.5px; color:#CBD5E1; line-height:132%; margin:1px 0px;'>"
                f"<span style='color:#60A5FA; font-weight:700;'>• </span>{item_html}</div>"
            )
        else:
            out.append(
                f"<div style='font-size:11.5px; color:#E2E8F0; line-height:132%; margin:1px 0px;'>"
                f"{html.escape(stripped)}</div>"
            )
    return "<div>" + "".join(out) + "</div>"


# ---------------------------------------------------------------------------
# Persistent Floating Tooltip Popup Widget
# ---------------------------------------------------------------------------


class _PersistentTipPopup(QFrame):
    """Frameless, click-through, non-activating tooltip popup with zero auto-hide timeout."""

    def __init__(self) -> None:
        flags = (
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowStaysOnTopHint
        )
        super().__init__(None, flags)
        self.setObjectName("PersistentToolTip")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        outer_lay = QVBoxLayout(self)
        outer_lay.setContentsMargins(0, 0, 0, 0)
        outer_lay.setSpacing(0)

        self._card = QFrame(self)
        self._card.setObjectName("PersistentToolTipCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._card.setStyleSheet(
            "QFrame#PersistentToolTipCard {"
            "  background-color: #1E293B;"
            "  border: 1px solid #475569;"
            "  border-radius: 7px;"
            "}"
            "QFrame#PersistentToolTipCard QLabel {"
            "  background: transparent;"
            "  border: none;"
            "  color: #F8FAFC;"
            "  font-family: 'Segoe UI', sans-serif;"
            "  font-size: 12px;"
            "}"
        )
        outer_lay.addWidget(self._card)

        lay = QVBoxLayout(self._card)
        lay.setContentsMargins(11, 8, 11, 9)
        lay.setSpacing(0)

        self._label = QLabel()
        self._label.setTextFormat(Qt.TextFormat.RichText)
        self._label.setWordWrap(True)
        self._label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(self._label)

    def set_content_and_resize(self, raw_text: str) -> QSize:
        html_text = _to_html_body(raw_text)
        self._label.setText(html_text)

        doc = QTextDocument()
        font = QFont("Segoe UI")
        font.setPixelSize(12)
        doc.setDefaultFont(font)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapMode.WordWrap)
        doc.setDefaultTextOption(opt)
        doc.setDocumentMargin(0)
        doc.setHtml(html_text)

        doc.setTextWidth(-1)
        ideal_w = int(doc.idealWidth()) + 2
        text_w = max(80, min(_TOOLTIP_MAX_TEXT_WIDTH, ideal_w))
        doc.setTextWidth(float(text_w))
        text_h = int(doc.size().height()) + 2

        self._label.setFixedWidth(text_w)
        self._label.setMinimumHeight(text_h)

        margins = self._card.layout().contentsMargins()
        total_w = text_w + margins.left() + margins.right() + 4
        total_h = text_h + margins.top() + margins.bottom() + 4
        self.resize(total_w, total_h)
        return QSize(total_w, total_h)


# ---------------------------------------------------------------------------
# Application-Wide Persistent Tooltip Event Filter
# ---------------------------------------------------------------------------


class PersistentToolTipManager(QObject):
    """
    Replaces Qt's auto-expiring QToolTip across the entire QApplication.

    - Intercepts QEvent.ToolTip so Qt's built-in expiring QTipLabel never appears.
    - Arms a responsive hover timer on mouse enter/movement (works for enabled AND disabled
      widgets, QMenus, nested submenus, QComboBox dropdown lists, table/tree cells, headers,
      tab bars, and custom views).
    - Once displayed, the tooltip has NO expiration timer and remains visible until the
      mouse moves (or the user clicks, scrolls, types, or the window/menu closes/loses focus).
    """

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._app = app
        self._shutting_down: bool = False
        self._popup: Optional[_PersistentTipPopup] = _PersistentTipPopup()

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._on_hover_timeout)

        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(_CURSOR_WATCH_MS)
        self._watch_timer.timeout.connect(self._on_watch_cursor)

        self._pending_cursor_pos: Optional[QPoint] = None
        self._shown_cursor_pos: Optional[QPoint] = None
        self._active_target_key: Optional[Tuple[Any, ...]] = None
        self._active_text: str = ""
        self._active_anchor_widget: Optional[QWidget] = None

        app.installEventFilter(self)
        app.aboutToQuit.connect(self.shutdown)

    def shutdown(self) -> None:
        """Cleanly detach filter and release popup before QApplication teardown."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._hover_timer.stop()
        self._watch_timer.stop()
        try:
            self._app.removeEventFilter(self)
        except RuntimeError:
            pass
        self._active_anchor_widget = None
        popup = self._popup
        self._popup = None
        if popup is not None:
            try:
                popup.hide()
                popup.close()
                popup.deleteLater()
            except RuntimeError:
                pass

    @property
    def popup(self) -> Optional[_PersistentTipPopup]:
        """Expose popup widget for inspection and automated testing."""
        return self._popup

    @property
    def is_visible(self) -> bool:
        return self._popup is not None and self._popup.isVisible()

    def hide_tooltip(self) -> None:
        """Immediately hide the active persistent tooltip and stop cursor watching."""
        self._watch_timer.stop()
        if self._popup is not None:
            try:
                if self._popup.isVisible():
                    self._popup.hide()
            except RuntimeError:
                pass
        self._shown_cursor_pos = None
        self._active_target_key = None
        self._active_text = ""
        self._active_anchor_widget = None

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if self._shutting_down or self._popup is None or QApplication.closingDown():
            return False

        etype = event.type()

        # Ignore events originating from our own tooltip popup
        if watched is self._popup or (
            isinstance(watched, QWidget) and self._popup.isAncestorOf(watched)
        ):
            return False

        # Ensure any newly shown QMenu has toolTipsVisible enabled too
        if etype == QEvent.Type.Show and isinstance(watched, QMenu):
            watched.setToolTipsVisible(True)
            return False

        # Intercept Qt's native QEvent.ToolTip so Qt's built-in expiring QToolTip never opens
        if etype == QEvent.Type.ToolTip:
            if isinstance(watched, QWidget) and isinstance(event, QHelpEvent):
                QToolTip.hideText()
                self._hover_timer.stop()
                if self._can_show_now():
                    self._try_show_at(event.globalPos(), hint_widget=watched)
                event.accept()
                return True
            return False

        # Any click, wheel scroll, key press, or focus/deactivation immediately hides tooltip
        if etype in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel,
            QEvent.Type.KeyPress,
            QEvent.Type.ContextMenu,
            QEvent.Type.ApplicationDeactivate,
            QEvent.Type.WindowDeactivate,
        ):
            self._hover_timer.stop()
            if self._popup.isVisible():
                self.hide_tooltip()
            return False

        # If the widget (or its window/menu) anchoring the active tooltip hides or closes, dismiss it
        if etype in (QEvent.Type.Hide, QEvent.Type.Close, QEvent.Type.Destroy):
            if self._active_anchor_widget is not None and isinstance(watched, QWidget):
                if watched is self._active_anchor_widget or watched.isAncestorOf(
                    self._active_anchor_widget
                ):
                    self._hover_timer.stop()
                    self.hide_tooltip()
            return False

        # Mouse movement or entering a widget
        if etype in (
            QEvent.Type.MouseMove,
            QEvent.Type.HoverMove,
            QEvent.Type.Enter,
        ):
            if not isinstance(watched, QWidget):
                return False
            cur_pos = self._current_cursor_pos()

            if self._popup.isVisible():
                if self._has_cursor_moved_from_anchor(cur_pos):
                    self.hide_tooltip()
                    self._arm_hover(cur_pos)
                else:
                    # Even a 1-2px move across a target boundary (e.g. menu items) dismisses immediately
                    resolved = self._resolve_tooltip_at(cur_pos)
                    if resolved is None or resolved[1] != self._active_target_key:
                        self.hide_tooltip()
                        self._arm_hover(cur_pos)
            else:
                if self._app.mouseButtons() == Qt.MouseButton.NoButton:
                    self._arm_hover(cur_pos)
            return False

        if etype == QEvent.Type.Leave:
            if self._popup.isVisible():
                cur_pos = self._current_cursor_pos()
                if self._has_cursor_moved_from_anchor(cur_pos):
                    self.hide_tooltip()
            return False

        return False

    # ------------------------------------------------------------------
    # Hover Dwell & Movement Monitoring
    # ------------------------------------------------------------------

    @staticmethod
    def _current_cursor_pos() -> QPoint:
        from PySide6.QtGui import QCursor

        return QCursor.pos()

    def _arm_hover(self, global_pos: QPoint, delay_ms: int = _HOVER_DELAY_MS) -> None:
        self._pending_cursor_pos = QPoint(global_pos)
        self._hover_timer.start(delay_ms)

    def _has_cursor_moved_from_anchor(self, cur_pos: QPoint) -> bool:
        if self._shown_cursor_pos is None:
            return True
        delta = cur_pos - self._shown_cursor_pos
        return delta.manhattanLength() >= _MOVE_DISMISS_MANHATTAN_PX

    def _can_show_now(self) -> bool:
        if self._app.mouseButtons() != Qt.MouseButton.NoButton:
            return False
        if self._app.applicationState() != Qt.ApplicationState.ApplicationActive:
            # Allow showing when an app window or popup is active (including headless tests)
            if self._app.activeWindow() is None and self._app.activePopupWidget() is None:
                return False
        return True

    def _on_hover_timeout(self) -> None:
        if self._shutting_down or self._popup is None or not self._can_show_now():
            return
        cur_pos = self._current_cursor_pos()
        if self._pending_cursor_pos is not None:
            if (cur_pos - self._pending_cursor_pos).manhattanLength() >= _MOVE_DISMISS_MANHATTAN_PX:
                # Cursor is still moving inside our app; re-arm briefly until it comes to rest
                if self._find_widget_at(cur_pos) is not None:
                    self._arm_hover(cur_pos, delay_ms=_HOVER_RECHECK_MS)
                return
        self._try_show_at(cur_pos)

    def _on_watch_cursor(self) -> None:
        if self._shutting_down or self._popup is None or not self._popup.isVisible():
            self._watch_timer.stop()
            return

        if not self._can_show_now():
            self.hide_tooltip()
            return

        if self._active_anchor_widget is not None:
            try:
                if not self._active_anchor_widget.isVisible():
                    self.hide_tooltip()
                    return
            except RuntimeError:
                self.hide_tooltip()
                return

        cur_pos = self._current_cursor_pos()
        if self._has_cursor_moved_from_anchor(cur_pos):
            self.hide_tooltip()
            # Re-arm hover so if the user stops at a new spot (even on a QLabel),
            # the tooltip will cleanly appear once they pause.
            if self._find_widget_at(cur_pos) is not None:
                self._arm_hover(cur_pos)

    # ------------------------------------------------------------------
    # Target Resolution Across All Widget Types & Popups
    # ------------------------------------------------------------------

    def _is_blocked_by_modal(self, widget: QWidget) -> bool:
        modal = self._app.activeModalWidget()
        if modal is None:
            return False
        top = widget.window()
        if top is modal or modal.isAncestorOf(widget) or modal.isAncestorOf(top):
            return False
        # Active popup menus / combo dropdowns launched from the modal dialog are allowed
        if isinstance(top, QMenu) or (top.windowFlags() & Qt.WindowType.Popup):
            p = top.parentWidget()
            while p is not None:
                if p is modal or p.window() is modal:
                    return False
                p = p.parentWidget()
        return True

    def _find_widget_at(self, global_pos: QPoint) -> Optional[QWidget]:
        """Locate the deepest visible widget (including disabled widgets and open popups) at global_pos."""
        # 1. Check visible QMenu popups first (reverse order favors topmost/nested submenus)
        visible_menus = [
            w for w in self._app.topLevelWidgets()
            if isinstance(w, QMenu) and w.isVisible() and w.frameGeometry().contains(global_pos)
        ]
        if visible_menus:
            # Prefer activePopupWidget if it contains cursor, else deepest submenu under cursor
            active_pop = self._app.activePopupWidget()
            if isinstance(active_pop, QMenu) and active_pop in visible_menus:
                return active_pop
            # Submenus typically have parent menus; prefer child over parent
            for m in reversed(visible_menus):
                if isinstance(m.parentWidget(), QMenu):
                    return m
            return visible_menus[-1]

        # 2. Check active popup widget (e.g. QComboBox dropdown container)
        active_pop = self._app.activePopupWidget()
        if active_pop is not None and active_pop.isVisible() and active_pop.frameGeometry().contains(global_pos):
            local = active_pop.mapFromGlobal(global_pos)
            leaf = self._deepest_child_at(active_pop, local)
            return leaf

        # 3. Standard widgetAt lookup, then descend into disabled children if needed
        w = self._app.widgetAt(global_pos)
        if w is None or w is self._popup or self._popup.isAncestorOf(w):
            return None
        local = w.mapFromGlobal(global_pos)
        return self._deepest_child_at(w, local)

    @staticmethod
    def _deepest_child_at(root: QWidget, local_pos: QPoint) -> QWidget:
        cur = root
        pos = local_pos
        for _ in range(16):
            nxt = cur.childAt(pos)
            if nxt is None or nxt is cur or not nxt.isVisible():
                break
            pos = nxt.mapFromParent(pos)
            cur = nxt
        return cur

    @staticmethod
    def _action_tooltip_text(action: Optional[QAction]) -> str:
        if action is None or action.isSeparator():
            return ""
        tip = (action.toolTip() or "").strip()
        if not tip:
            return ""
        if action.property("_has_detailed_tooltip"):
            return tip
        # Qt defaults QAction.toolTip() to its label text (minus '&'); skip bare duplicates
        plain_label = (action.text() or "").replace("&", "").strip()
        if tip == plain_label:
            return ""
        return tip

    def _resolve_tooltip_at(
        self,
        global_pos: QPoint,
        hint_widget: Optional[QWidget] = None,
    ) -> Optional[Tuple[str, Tuple[Any, ...], QWidget, Optional[QRect]]]:
        """
        Return `(tooltip_text, target_key, anchor_widget, avoid_rect)` for `global_pos`,
        or None if nothing under the cursor has a tooltip.
        """
        widget = self._find_widget_at(global_pos)
        if widget is None and hint_widget is not None and hint_widget.isVisible():
            widget = hint_widget
        if widget is None or widget is self._popup or self._popup.isAncestorOf(widget):
            return None
        if self._is_blocked_by_modal(widget):
            return None

        local_pos = widget.mapFromGlobal(global_pos)

        # Case 1: QMenu (and nested submenus)
        if isinstance(widget, QMenu):
            action = widget.actionAt(local_pos)
            tip = self._action_tooltip_text(action)
            if tip and action is not None:
                act_rect = widget.actionGeometry(action)
                global_rect = QRect(widget.mapToGlobal(act_rect.topLeft()), act_rect.size())
                return (tip, ("menu_action", id(widget), id(action)), widget, global_rect)
            return None

        # Case 2: QTabBar
        if isinstance(widget, QTabBar):
            tab_idx = widget.tabAt(local_pos)
            if tab_idx >= 0:
                tip = (widget.tabToolTip(tab_idx) or "").strip()
                if tip:
                    return (tip, ("tab", id(widget), tab_idx), widget, None)

        # Case 3: QHeaderView (or its viewport)
        header: Optional[QHeaderView] = None
        if isinstance(widget, QHeaderView):
            header = widget
            hdr_pos = local_pos
        elif isinstance(widget.parentWidget(), QHeaderView):
            header = widget.parentWidget()
            hdr_pos = header.mapFromGlobal(global_pos)
        if header is not None and header.model() is not None:
            sec = header.logicalIndexAt(hdr_pos)
            if sec >= 0:
                raw = header.model().headerData(
                    sec, header.orientation(), Qt.ItemDataRole.ToolTipRole
                )
                tip = str(raw).strip() if raw else ""
                if tip:
                    return (tip, ("header", id(header), sec), header, None)

        # Case 4: QAbstractItemView viewport (QComboBox dropdown list, QTableWidget, QTreeWidget, QListView)
        parent = widget.parentWidget()
        if isinstance(parent, QAbstractItemView) and widget is parent.viewport():
            idx = parent.indexAt(local_pos)
            if idx.isValid():
                raw = idx.data(Qt.ItemDataRole.ToolTipRole)
                tip = str(raw).strip() if raw else ""
                if tip:
                    # For QComboBox popup list views, supply item rect so tooltip sits neatly beside the dropdown
                    avoid: Optional[QRect] = None
                    if parent.window().windowFlags() & Qt.WindowType.Popup:
                        vrect = parent.visualRect(idx)
                        avoid = QRect(widget.mapToGlobal(vrect.topLeft()), vrect.size())
                    return (
                        tip,
                        ("view_item", id(parent), idx.row(), idx.column(), id(idx.internalPointer())),
                        parent,
                        avoid,
                    )
            # If the viewport cell itself has no tooltip, fall back to view-level tooltip only if set
            view_tip = (parent.toolTip() or "").strip()
            if view_tip:
                return (view_tip, ("widget", id(parent)), parent, None)
            return None

        # Case 5: Custom widgets exposing `tooltip_at(local_pos)` (e.g. VirtualThumbnailGrid)
        owner = widget
        if isinstance(parent, QAbstractScrollArea) and widget is parent.viewport():
            owner = parent
        tooltip_at_fn = getattr(owner, "tooltip_at", None)
        if callable(tooltip_at_fn):
            res = tooltip_at_fn(owner.mapFromGlobal(global_pos))
            if isinstance(res, tuple) and len(res) == 2:
                tip_txt, sub_key = res
                if tip_txt:
                    return (str(tip_txt).strip(), ("custom", id(owner), sub_key), owner, None)
            elif isinstance(res, str) and res.strip():
                return (res.strip(), ("custom", id(owner)), owner, None)

        # Case 6: Standard widget — walk up parent chain inside the same window
        cur: Optional[QWidget] = widget
        while cur is not None:
            tip = (cur.toolTip() or "").strip()
            if tip:
                return (tip, ("widget", id(cur)), cur, None)
            if cur.isWindow():
                break
            cur = cur.parentWidget()

        return None

    # ------------------------------------------------------------------
    # Display & Smart Multi-Monitor Positioning
    # ------------------------------------------------------------------

    def _try_show_at(
        self,
        global_pos: QPoint,
        hint_widget: Optional[QWidget] = None,
    ) -> bool:
        if self._shutting_down or self._popup is None:
            return False
        resolved = self._resolve_tooltip_at(global_pos, hint_widget=hint_widget)
        if resolved is None:
            return False

        tip_text, target_key, anchor_widget, avoid_rect = resolved
        if (
            self._popup.isVisible()
            and self._active_target_key == target_key
            and self._active_text == tip_text
        ):
            return True

        size = self._popup.set_content_and_resize(tip_text)
        pos = self._compute_popup_pos(global_pos, size, anchor_widget, avoid_rect)
        self._popup.move(pos)
        self._popup.show()
        self._popup.raise_()

        self._shown_cursor_pos = self._current_cursor_pos()
        self._active_target_key = target_key
        self._active_text = tip_text
        self._active_anchor_widget = anchor_widget
        self._watch_timer.start()
        return True

    def _compute_popup_pos(
        self,
        cursor_pos: QPoint,
        popup_size: QSize,
        anchor_widget: QWidget,
        avoid_rect: Optional[QRect],
    ) -> QPoint:
        screen = QGuiApplication.screenAt(cursor_pos) or QGuiApplication.primaryScreen()
        avail = (
            screen.availableGeometry()
            if screen is not None
            else QRect(0, 0, 1920, 1080)
        )
        pw = popup_size.width()
        ph = popup_size.height()
        margin = 8

        # For QMenu items and QComboBox dropdown items, place cleanly beside the menu/list
        if avoid_rect is not None:
            menu_box = anchor_widget.window().frameGeometry()
            prefer_left = False

            # If hovering a QMenu item whose child submenu is open to its right, place on the left
            if isinstance(anchor_widget, QMenu):
                act = anchor_widget.actionAt(anchor_widget.mapFromGlobal(cursor_pos))
                if act is not None and act.menu() is not None and act.menu().isVisible():
                    sub_geo = act.menu().frameGeometry()
                    if sub_geo.left() >= menu_box.center().x():
                        prefer_left = True

            y = max(avail.top() + margin, min(avoid_rect.top(), avail.bottom() - ph - margin))

            right_x = menu_box.right() + 10
            left_x = menu_box.left() - pw - 10

            if not prefer_left and right_x + pw <= avail.right() - margin:
                return QPoint(right_x, y)
            if left_x >= avail.left() + margin:
                return QPoint(left_x, y)
            if right_x + pw <= avail.right() - margin:
                return QPoint(right_x, y)

        # Default: slightly below-right of the cursor, flipping above or left if near screen edge
        x = cursor_pos.x() + 16
        y = cursor_pos.y() + 20

        if x + pw > avail.right() - margin:
            x = cursor_pos.x() - pw - 12
        if x < avail.left() + margin:
            x = avail.left() + margin

        if y + ph > avail.bottom() - margin:
            y = cursor_pos.y() - ph - 14
        if y < avail.top() + margin:
            y = avail.top() + margin

        return QPoint(x, y)


def install_persistent_tooltips(app: QApplication) -> PersistentToolTipManager:
    """Install (or return existing) PersistentToolTipManager on the given QApplication."""
    existing = getattr(app, "_persistent_tooltip_manager", None)
    if isinstance(existing, PersistentToolTipManager):
        return existing
    mgr = PersistentToolTipManager(app)
    setattr(app, "_persistent_tooltip_manager", mgr)
    return mgr
