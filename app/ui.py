"""Minimalist, frosted-glass PySide6 + PySideSix-Frameless-Window UI for Roblox Anti-AFK."""

from __future__ import annotations

import math
from pathlib import Path
import threading
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from qframelesswindow import FramelessWindow as _BaseFramelessWindow
    from qframelesswindow import TitleBarBase as _BaseTitleBar

    FRAMELESS_AVAILABLE = True
except Exception:
    _BaseFramelessWindow = QWidget  # type: ignore[assignment,misc]
    _BaseTitleBar = QWidget  # type: ignore[assignment,misc]
    FRAMELESS_AVAILABLE = False

from app import __version__
from app.config import (
    AppConfig,
    BACKDROP_STYLES,
    BUILTIN_ACTIONS,
    CPU_LIMIT_PRESETS,
    ConfigValidationError,
    FPS_CAP_PRESETS,
    INTERVAL_PRESETS,
    MACRO_TRIGGER_MODES,
    MAX_FROST_TINT,
    MIN_FROST_TINT,
    OVERLAY_POSITIONS,
    get_app_icon_path,
    get_default_config_path,
    get_macros_dir,
    is_default_config_path,
    is_valid_key_name,
    load_config_with_status,
    save_config,
)
from app.engine import (
    ActionExecutedEvent,
    ActionSkippedEvent,
    ActivityLogBuffer,
    AntiAfkEngine,
    CountdownEvent,
    EngineEvent,
    EngineState,
    LogEvent,
    StateChangedEvent,
    StatsEvent,
)
from app.macros import (
    MAX_MACRO_STEPS,
    MacroDefinition,
    MacroPlayer,
    MacroRecorder,
    MacroStep,
    VALID_MOUSE_BUTTONS,
    delete_macro,
    export_macro,
    import_macro,
    list_macros,
    sanitize_macro_name,
    save_macro,
)
from app.process_tools import (
    CpuLimiter,
    TargetAudioMuteController,
    WindowVisibilityController,
    get_target_process_info,
    restore_orphaned_hidden_windows,
    trim_process_working_set,
)
from app.reconnect import (
    DisconnectPolicyDecision,
    ReconnectConfig,
    ReconnectMonitor,
    capture_disconnect_reference_crop,
    is_valid_reconnect_url,
)
from app.roblox_settings import (
    has_backup as has_xml_backup,
    read_framerate_cap,
    restore_original_settings,
    set_framerate_cap,
)
from app.theme import (
    STATUS_COLORS,
    apply_window_backdrop,
    build_stylesheet,
)
from app.tray import TRAY_AVAILABLE, TrayController
from app.webhooks import (
    WebhookNotifier,
    capture_target_snapshot_bytes,
    is_valid_discord_webhook_url,
)
from app import win32_utils

_ACTION_LABELS: tuple[tuple[str, str], ...] = (
    ("space", "Space (Jump)"),
    ("nudge (a/d)", "Nudge (A / D)"),
    ("nudge (w/s)", "Nudge (W / S)"),
    ("left_click", "Left Click (Safe)"),
    ("right_click", "Right Click (Safe)"),
)

_PROFILE_CHOICES: tuple[tuple[str, str], ...] = (
    ("standard", "Standard"),
    ("static_trading", "Static / Trading"),
    ("simulator", "Simulator"),
    ("obby_platformer", "Obby / Platformer"),
)

_HIDDEN_TARGET_WARNING_TEXT = "Target hidden — inputs paused until restored"


def format_mmss(total_seconds: int) -> str:
    secs = max(0, int(total_seconds))
    mins, rem = divmod(secs, 60)
    return f"{mins:02d}:{rem:02d}"


def format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}"


# ----------------------------------------------------------------------
# Minimalist custom painted widgets
# ----------------------------------------------------------------------
class StatusDot(QWidget):
    """Crisp anti-aliased semantic status indicator dot."""

    def __init__(self, diameter: int = 7, color: str = STATUS_COLORS["idle"], parent=None) -> None:
        super().__init__(parent)
        self._diameter = diameter
        self._color = QColor(color)
        self.setFixedSize(diameter + 2, diameter + 2)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_color(self, hex_color: str) -> None:
        self._color = QColor(hex_color)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        offset = (self.width() - self._diameter) / 2.0
        painter.drawEllipse(QRectF(offset, offset, self._diameter, self._diameter))


class ToggleSwitch(QCheckBox):
    """Sleek pill toggle switch inspired by Raycast / macOS / Fluent controls."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(34, 19)

    def sizeHint(self) -> QSize:
        return QSize(34, 19)

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()
        enabled = self.isEnabled()

        track_rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = track_rect.height() / 2.0

        if not enabled:
            track_color = QColor(255, 255, 255, 22)
            knob_color = QColor(244, 244, 245, 90)
        elif checked:
            track_color = QColor(244, 244, 245, 230)
            knob_color = QColor(15, 15, 18, 255)
        else:
            track_color = QColor(255, 255, 255, 34)
            knob_color = QColor(244, 244, 245, 190)

        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.setBrush(track_color)
        painter.drawRoundedRect(track_rect, radius, radius)

        knob_d = self.height() - 6.0
        knob_x = (self.width() - knob_d - 3.0) if checked else 3.0
        knob_y = 3.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(knob_color)
        painter.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))


class GlassShell(QFrame):
    """Main glass container painting a dark translucent frost tint over DWM blur."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("WindowShell")
        self.setAutoFillBackground(False)
        self._fill = QColor(14, 14, 18, 153)
        self._border = QColor(255, 255, 255, 24)

    def set_tint_rgba(self, rgba: tuple[int, int, int, int]) -> None:
        r, g, b, a = rgba
        self._fill = QColor(r, g, b, a)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(self._border, 1.0))
        painter.setBrush(self._fill)
        painter.drawRoundedRect(rect, 8.0, 8.0)


class VectorTitleButton(QPushButton):
    """Crisp 1.25px vector glyph button for the custom 36px title bar."""

    def __init__(self, glyph: str, parent=None) -> None:
        super().__init__(parent)
        self._glyph = glyph
        self._hovered = False
        self.setProperty("titleBtn", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pinned = bool(self.property("pinned"))
        if self._glyph == "close" and self._hovered:
            color = QColor("#FFFFFF")
        elif self._hovered or pinned:
            color = QColor("#F4F4F5")
        else:
            color = QColor("#A1A1AA")
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)

        cx = self.width() / 2.0
        cy = self.height() / 2.0

        if self._glyph == "min":
            painter.drawLine(int(cx - 4), int(cy), int(cx + 4), int(cy))
        elif self._glyph == "close":
            painter.drawLine(int(cx - 4), int(cy - 4), int(cx + 4), int(cy + 4))
            painter.drawLine(int(cx + 4), int(cy - 4), int(cx - 4), int(cy + 4))
        elif self._glyph == "pin":
            if pinned:
                painter.setBrush(color)
            else:
                painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(int(cx - 3), int(cy - 5), int(cx + 3), int(cy - 5))
            painter.drawRect(QRectF(cx - 2.2, cy - 4.5, 4.4, 4.5))
            painter.drawLine(int(cx - 4), int(cy + 0.5), int(cx + 4), int(cy + 0.5))
            painter.drawLine(int(cx), int(cy + 1), int(cx), int(cy + 5.5))


class InstrumentTitleBar(_BaseTitleBar):
    """Slim 36px frameless title bar: status dot, name, subtle watermark, 1 pin, 1 min, 1 close."""

    pin_toggled = Signal(bool)
    minimize_clicked = Signal()
    close_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CustomTitleBar")
        self.setFixedHeight(36)

        for attr in ("minBtn", "maxBtn", "closeBtn"):
            btn = getattr(self, attr, None)
            if isinstance(btn, QWidget):
                btn.hide()
                btn.setEnabled(False)
                btn.setFixedSize(0, 0)
                btn.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                btn.setParent(None)
                btn.deleteLater()
                setattr(self, attr, None)

        self._drag_pos: Optional[QPoint] = None

        existing_layout = self.layout()
        if isinstance(existing_layout, QHBoxLayout):
            layout = existing_layout
            while layout.count():
                item = layout.takeAt(0)
                w = item.widget() if item is not None else None
                if w is not None:
                    w.hide()
                    w.setParent(None)
        else:
            layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 8, 0)
        layout.setSpacing(6)

        self.status_dot = StatusDot(diameter=7)
        layout.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self.title_label = QLabel("Anti-AFK", self)
        self.title_label.setObjectName("TitleAppName")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.watermark_label = QLabel("zyoleina", self)
        self.watermark_label.setObjectName("TitleWatermark")
        self.watermark_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.watermark_label, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addStretch(1)

        self.pin_btn = VectorTitleButton("pin", self)
        self.pin_btn.setObjectName("PinBtn")
        self.pin_btn.setToolTip("Pin on top (Always on Top)")
        self.pin_btn.setProperty("pinned", False)
        self.pin_btn.clicked.connect(self._on_pin_clicked)
        layout.addWidget(self.pin_btn)

        self.min_btn = VectorTitleButton("min", self)
        self.min_btn.setObjectName("MinBtn")
        self.min_btn.setToolTip("Minimize")
        self.min_btn.clicked.connect(self.minimize_clicked.emit)
        layout.addWidget(self.min_btn)

        self.close_btn = VectorTitleButton("close", self)
        self.close_btn.setObjectName("CloseBtn")
        self.close_btn.setToolTip("Close")
        self.close_btn.clicked.connect(self.close_clicked.emit)
        layout.addWidget(self.close_btn)

    def eventFilter(self, obj, e) -> bool:
        return QWidget.eventFilter(self, obj, e)

    def set_status_color(self, hex_color: str) -> None:
        self.status_dot.set_color(hex_color)

    def set_pinned(self, pinned: bool) -> None:
        is_pinned = bool(pinned)
        self.pin_btn.setProperty("pinned", is_pinned)
        self.pin_btn.setToolTip(
            "Unpin (Always on Top active)" if is_pinned else "Pin on top (Always on Top)"
        )
        self.pin_btn.style().unpolish(self.pin_btn)
        self.pin_btn.style().polish(self.pin_btn)
        self.pin_btn.update()

    def _on_pin_clicked(self) -> None:
        new_val = not bool(self.pin_btn.property("pinned"))
        self.set_pinned(new_val)
        self.pin_toggled.emit(new_val)

    def _is_drag_region(self, pos: QPoint) -> bool:
        child = self.childAt(pos)
        return child is None or not isinstance(child, QPushButton)

    def _isDragRegion(self, pos: QPoint) -> bool:
        return self._is_drag_region(pos)

    def canDrag(self, pos: QPoint) -> bool:
        return self._is_drag_region(pos)

    def mouseDoubleClickEvent(self, event) -> None:
        event.accept()

    def mousePressEvent(self, event) -> None:
        if (
            not FRAMELESS_AVAILABLE
            and event.button() == Qt.MouseButton.LeftButton
            and self._is_drag_region(event.position().toPoint())
        ):
            self._drag_pos = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not FRAMELESS_AVAILABLE and self._drag_pos is not None:
            self.window().move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)


# ----------------------------------------------------------------------
# Non-focus-stealing Mini Floating Overlay Pill (WS_EX_NOACTIVATE)
# ----------------------------------------------------------------------
class MiniOverlayWindow(QWidget):
    """Compact always-on-top status pill (Countdown · RAM) that never steals focus."""

    toggle_requested = Signal()
    restore_main_requested = Signal()
    closed_by_user = Signal()

    def __init__(
        self,
        parent=None,
        icon_handles: Optional[win32_utils.WindowIconHandles] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Anti-AFK Overlay")
        self._icon_handles = icon_handles
        icon_path = get_app_icon_path()
        if icon_path is not None:
            ico = QIcon(str(icon_path))
            if not ico.isNull():
                self.setWindowIcon(ico)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAutoFillBackground(False)
        self.setFixedSize(268, 38)

        self._drag_offset: Optional[QPoint] = None
        self._running = False
        self._countdown_text = "00:00"
        self._ram_text = "--"
        self._position_mode = "Top-Right"

        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(40)
        self._follow_timer.timeout.connect(self._follow_cursor_tick)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 4, 8, 4)
        layout.setSpacing(7)

        self.dot = StatusDot(diameter=7, parent=self)
        layout.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self.readout_lbl = QLabel("00:00 · --", self)
        self.readout_lbl.setStyleSheet(
            'color: #F4F4F5; font-family: "Cascadia Mono", "Consolas", monospace; '
            "font-size: 12px; font-weight: 600; background: transparent;"
        )
        self.readout_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.readout_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        self.action_btn = QPushButton("Start", self)
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.action_btn.setFixedHeight(24)
        self.action_btn.clicked.connect(self.toggle_requested.emit)
        layout.addWidget(self.action_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.restore_btn = QPushButton("↗", self)
        self.restore_btn.setToolTip("Open main window")
        self.restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.restore_btn.setFixedSize(22, 22)
        self.restore_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #A1A1AA; border: none; border-radius: 5px; font-size: 12px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.12); color: #F4F4F5; }"
        )
        self.restore_btn.clicked.connect(self.restore_main_requested.emit)
        layout.addWidget(self.restore_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.hide_btn = QPushButton("×", self)
        self.hide_btn.setToolTip("Hide overlay")
        self.hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide_btn.setFixedSize(22, 22)
        self.hide_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #A1A1AA; border: none; border-radius: 5px; font-size: 13px; }"
            "QPushButton:hover { background: rgba(239,68,68,0.75); color: #FFFFFF; }"
        )
        self.hide_btn.clicked.connect(self._on_hide_clicked)
        layout.addWidget(self.hide_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._style_action_btn(False)

    def _on_hide_clicked(self) -> None:
        self._follow_timer.stop()
        self.hide()
        self.closed_by_user.emit()

    def _style_action_btn(self, running: bool) -> None:
        if running:
            self.action_btn.setText("Stop")
            self.action_btn.setStyleSheet(
                "QPushButton { background: rgba(239,68,68,0.24); color: #FCA5A5; "
                "border: 1px solid rgba(248,113,113,0.40); border-radius: 6px; "
                "font-size: 11px; font-weight: 600; padding: 0 9px; }"
                "QPushButton:hover { background: rgba(239,68,68,0.36); color: #FECACA; }"
            )
        else:
            self.action_btn.setText("Start")
            self.action_btn.setStyleSheet(
                "QPushButton { background: #F4F4F5; color: #0D0D10; border: none; "
                "border-radius: 6px; font-size: 11px; font-weight: 600; padding: 0 9px; }"
                "QPushButton:hover { background: #FFFFFF; }"
            )

    def _refresh_readout(self) -> None:
        self.readout_lbl.setText(f"{self._countdown_text} · {self._ram_text}")

    def set_ram_mb(self, ram_mb: Optional[float]) -> None:
        self._ram_text = f"{int(round(ram_mb))}MB" if ram_mb is not None and ram_mb > 0 else "--"
        self._refresh_readout()

    def set_position_mode(self, mode: str) -> None:
        self._position_mode = mode if mode in OVERLAY_POSITIONS else "Top-Right"
        if self._position_mode == "Follow Cursor":
            if self.isVisible():
                self._follow_timer.start()
        else:
            self._follow_timer.stop()
            self.snap_to_corner(self._position_mode)

    def _clamp_to_screen(
        self, x: int, y: int, *, ref_point: Optional[QPoint] = None
    ) -> tuple[int, int]:
        probe = ref_point if ref_point is not None else QPoint(int(x), int(y))
        screen = QApplication.screenAt(probe) or QApplication.primaryScreen()
        if screen is None:
            return int(x), int(y)
        avail = screen.availableGeometry()
        max_x = max(avail.left(), avail.right() - self.width() + 1)
        max_y = max(avail.top(), avail.bottom() - self.height() + 1)
        clamped_x = max(avail.left(), min(int(x), max_x))
        clamped_y = max(avail.top(), min(int(y), max_y))
        return clamped_x, clamped_y

    def snap_to_corner(self, mode: str) -> None:
        center = self.frameGeometry().center() if self.isVisible() else QPoint(0, 0)
        screen = (QApplication.screenAt(center) if self.isVisible() else None) or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        pad = 22
        if mode == "Top-Left":
            x, y = avail.left() + pad, avail.top() + pad
        elif mode == "Bottom-Left":
            x, y = avail.left() + pad, avail.bottom() - self.height() - pad
        elif mode == "Bottom-Right":
            x, y = avail.right() - self.width() - pad, avail.bottom() - self.height() - pad
        else:
            x, y = avail.right() - self.width() - pad, avail.top() + pad
        cx, cy = self._clamp_to_screen(x, y, ref_point=avail.center())
        self.move(cx, cy)

    def _follow_cursor_tick(self) -> None:
        if not self.isVisible() or self._position_mode != "Follow Cursor":
            self._follow_timer.stop()
            return
        pos = win32_utils.get_cursor_pos()
        if pos is not None:
            cursor_pt = QPoint(pos[0], pos[1])
            screen = QApplication.screenAt(cursor_pt) or QApplication.primaryScreen()
            tx, ty = pos[0] + 18, pos[1] + 18
            if screen is not None:
                avail = screen.availableGeometry()
                if tx + self.width() > avail.right() + 1:
                    tx = pos[0] - self.width() - 12
                if ty + self.height() > avail.bottom() + 1:
                    ty = pos[1] - self.height() - 12
            cx, cy = self._clamp_to_screen(tx, ty, ref_point=cursor_pt)
            self.move(cx, cy)

    def update_state(self, state: EngineState, countdown_text: Optional[str] = None) -> None:
        color = STATUS_COLORS.get(state.value, STATUS_COLORS["idle"])
        self.dot.set_color(color)
        running = state in (EngineState.RUNNING, EngineState.WAITING_FOCUS, EngineState.STOPPING)
        self._running = running
        if state == EngineState.STOPPING:
            self.action_btn.setEnabled(False)
            self.action_btn.setText("...")
        else:
            self.action_btn.setEnabled(True)
            self._style_action_btn(running)

        if countdown_text is not None:
            self._countdown_text = countdown_text
        elif state == EngineState.WAITING_FOCUS:
            self._countdown_text = "Wait"
        elif state == EngineState.IDLE:
            self._countdown_text = "00:00"
        elif state == EngineState.ERROR:
            self._countdown_text = "Err"
        self._refresh_readout()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hwnd = int(self.winId())
        win32_utils.apply_no_activate_style(hwnd, topmost=True)
        if self._icon_handles is not None:
            self._icon_handles.apply_to_hwnd(hwnd)
        if self._position_mode == "Follow Cursor":
            self._follow_timer.start()

    def hideEvent(self, event) -> None:
        self._follow_timer.stop()
        super().hideEvent(event)

    def nativeEvent(self, event_type, message):
        if win32_utils.IS_WINDOWS:
            try:
                from ctypes.wintypes import MSG

                msg = MSG.from_address(int(message))
                if msg.message == win32_utils.WM_MOUSEACTIVATE:
                    return True, win32_utils.MA_NOACTIVATE
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.setBrush(QColor(14, 14, 18, 212))
        painter.drawRoundedRect(rect, 18.0, 18.0)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._position_mode != "Follow Cursor":
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, QPushButton):
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            cursor_pt = event.globalPosition().toPoint()
            target = cursor_pt - self._drag_offset
            cx, cy = self._clamp_to_screen(target.x(), target.y(), ref_point=cursor_pt)
            self.move(cx, cy)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def stop_timers(self) -> None:
        self._follow_timer.stop()


# ----------------------------------------------------------------------
# Thread-safe Qt signal bridge
# ----------------------------------------------------------------------
class _QtEventBridge(QObject):
    engine_event = Signal(object)
    hotkey_triggered = Signal()
    hide_hotkey_triggered = Signal()
    macro_rec_hotkey_triggered = Signal()
    ui_callable = Signal(object)
    test_finished = Signal(bool, str)


# ----------------------------------------------------------------------
# Main Frameless Frosted-Glass Application Window
# ----------------------------------------------------------------------
class AntiAfkWindow(_BaseFramelessWindow):
    """Wide landscape frosted-glass single-window Roblox Anti-AFK instrument."""

    DEFAULT_WIDTH = 620
    DEFAULT_HEIGHT = 330
    EXPANDED_TAB_HEIGHT = 476
    LOG_EXPAND_DELTA = 152

    def __init__(self, config_path: Optional[Path] = None) -> None:
        super().__init__()
        self.setObjectName("RootWindow")
        self.setWindowTitle("Anti-AFK")
        self._win_icon_handles = win32_utils.WindowIconHandles()
        icon_path = get_app_icon_path()
        if icon_path is not None:
            icon = QIcon(str(icon_path))
            if not icon.isNull():
                self.setWindowIcon(icon)
            self._win_icon_handles.load(icon_path)
            self._win_icon_handles.apply_to_hwnd(int(self.winId()))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        if not FRAMELESS_AVAILABLE:
            self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)

        # Active profile config path; shared assets (macros/ and disconnect_ref.png) resolve
        # inside self._config_path.parent (shared when --config is in the app directory;
        # untouched/unrenamed in all cases).
        self._config_path = (
            Path(config_path).resolve(strict=False)
            if config_path
            else get_default_config_path().resolve(strict=False)
        )
        self._is_custom_profile = not is_default_config_path(self._config_path)
        self._macros_dir = get_macros_dir(self._config_path)
        self._disconnect_crop_path = self._config_path.parent / "disconnect_ref.png"
        if self._is_custom_profile:
            self.setWindowTitle(f"Anti-AFK — {self._config_path.name}")
        load_res = load_config_with_status(self._config_path)
        self._config: AppConfig = load_res.config

        self._closing = False
        self._force_quit = False
        self._shutdown_done = False
        self._shutdown_lock = threading.Lock()
        self._suppress_autosave = False
        self._invalid_config_warned = False
        self._cpu_armed = False
        self._cpu_failed_pid: Optional[int] = None
        self._session_webhook_started = False
        self._suppress_idle_visual_on_rollback = False
        self._hidden_afk_warned = False
        self._last_visual_state: EngineState = EngineState.IDLE
        self._last_visual_detail = ""
        self._log_expanded = False
        self._tab_saved_height: Optional[int] = None
        self._applied_backdrop = "Solid Dark"
        self._last_log_raw = f"Ready (v{__version__})"
        self._last_ram_mb: Optional[float] = None
        self._last_stats = (0.0, 0, 0)
        self._window_choices: dict[str, win32_utils.WindowInfo] = {}
        self._macros_map: dict[str, MacroDefinition] = {}
        self._editing_macro = MacroDefinition(name="Default")
        self._lockable_widgets: list[QWidget] = []

        self._log_buffer = ActivityLogBuffer(max_lines=200)
        self._bridge = _QtEventBridge(self)
        self._bridge.engine_event.connect(
            self._handle_engine_event_ui, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.hotkey_triggered.connect(
            self.toggle_running, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.hide_hotkey_triggered.connect(
            self.toggle_target_window_visibility, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.macro_rec_hotkey_triggered.connect(
            self.toggle_macro_recording, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.ui_callable.connect(
            self._run_ui_callable, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.test_finished.connect(
            self._on_test_finished, Qt.ConnectionType.QueuedConnection
        )

        # Shared input & state synchronization locks
        self._input_lock = threading.RLock()
        self._state_snapshot_lock = threading.RLock()
        self._macro_run_lock = threading.Lock()
        self._macro_worker: Optional[threading.Thread] = None
        self._active_macro_cancel: Optional[threading.Event] = None

        # Core controllers (strictly single-target)
        self._engine = AntiAfkEngine(
            on_event=self._emit_engine_event,
            afk_macro_runner=self._run_active_macro_for_afk,
            input_lock=self._input_lock,
        )
        self._macro_player = MacroPlayer(
            on_synthetic_input=self._engine.user_safe_tracker.mark_synthetic_input,
            input_lock=self._input_lock,
        )
        self._macro_recorder = MacroRecorder(
            target_hwnd_getter=self._get_current_target_hwnd,
            on_finished=lambda steps: self._dispatch_to_ui(lambda s=steps: self._on_macro_recorded(s)),
            on_step_limit=lambda m: self._dispatch_to_ui(lambda msg=m: self._append_log(msg)),
        )
        self._cpu_limiter = CpuLimiter()
        self._visibility_ctrl = WindowVisibilityController()
        self._keep_awake = win32_utils.KeepAwakeController()
        self._audio_muter = TargetAudioMuteController()
        self._audio_mute_failed_pid: Optional[int] = None
        self._audio_mute_warned = False
        self._webhooks = WebhookNotifier(
            on_log=lambda m: self._dispatch_to_ui(lambda msg=m: self._append_log(msg))
        )
        self._reconnect = ReconnectMonitor(
            on_log=lambda m: self._dispatch_to_ui(lambda msg=m: self._append_log(msg)),
            on_relaunch=lambda r: self._dispatch_to_ui(lambda reason=r: self._on_reconnect_triggered(reason)),
            on_policy_alert=lambda d: self._dispatch_to_ui(lambda dec=d: self._on_reconnect_policy_alert(dec)),
            is_target_hidden_fn=lambda: self._visibility_ctrl.is_hidden,
            last_interval_getter=lambda: self._engine.last_interval_sec,
        )

        # Global hotkeys
        self._hotkey_manager = win32_utils.GlobalHotkeyManager(
            on_trigger=lambda: self._bridge.hotkey_triggered.emit() if not self._closing else None
        )
        self._hide_hotkey_manager = win32_utils.GlobalHotkeyManager(
            on_trigger=lambda: self._bridge.hide_hotkey_triggered.emit() if not self._closing else None
        )
        self._macro_rec_hotkey_manager = win32_utils.GlobalHotkeyManager(
            on_trigger=lambda: self._bridge.macro_rec_hotkey_triggered.emit() if not self._closing else None
        )

        self._tray = TrayController(
            dispatch_to_ui=self._dispatch_to_ui,
            on_show_hide=self.toggle_window_visibility,
            on_toggle_run=self.toggle_running,
            on_test_once=self.trigger_test_once,
            on_quit=self.quit_app,
            is_running_getter=lambda: self._engine.is_running,
        )

        # Timers (all stopped in _shutdown_once)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(300)
        self._save_timer.timeout.connect(self._flush_save)

        self._pick_timer = QTimer(self)
        self._pick_timer.setInterval(1000)
        self._pick_timer.timeout.connect(self._tick_coord_picker)
        self._pick_remaining = 0

        self._ram_poll_timer = QTimer(self)
        self._ram_poll_timer.setInterval(3000)
        self._ram_poll_timer.timeout.connect(self._poll_target_ram)

        self._ram_clean_timer = QTimer(self)
        self._ram_clean_timer.timeout.connect(self._auto_clean_ram_tick)

        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.timeout.connect(self._send_heartbeat_webhook)

        self._macro_interval_timer = QTimer(self)
        self._macro_interval_timer.timeout.connect(self._run_interval_macro_tick)

        # Wide landscape instrument geometry
        self.setMinimumSize(480, 310)
        self.resize(self.DEFAULT_WIDTH, self.DEFAULT_HEIGHT)

        # Cleanly detach default qframelesswindow TitleBar before installing our single custom bar
        old_tb = getattr(self, "titleBar", None)
        if isinstance(old_tb, QWidget):
            for attr in ("minBtn", "maxBtn", "closeBtn"):
                old_btn = getattr(old_tb, attr, None)
                if isinstance(old_btn, QWidget):
                    old_btn.hide()
                    old_btn.setParent(None)
                    old_btn.deleteLater()
            old_tb.hide()
            old_tb.setParent(None)
            old_tb.deleteLater()

        self._custom_title_bar = InstrumentTitleBar(self)
        if self._is_custom_profile:
            self._custom_title_bar.title_label.setText(f"Anti-AFK · {self._config_path.name}")
            self._custom_title_bar.setToolTip(f"Profile: {self._config_path}")
        if FRAMELESS_AVAILABLE and hasattr(self, "setTitleBar"):
            self.setTitleBar(self._custom_title_bar)
        self._custom_title_bar.pin_toggled.connect(self._on_pin_toggled)
        self._custom_title_bar.minimize_clicked.connect(self.showMinimized)
        self._custom_title_bar.close_clicked.connect(self.close)

        self._mini_overlay = MiniOverlayWindow(icon_handles=self._win_icon_handles)
        self._mini_overlay.toggle_requested.connect(self.toggle_running)
        self._mini_overlay.restore_main_requested.connect(self._restore_main_window)
        self._mini_overlay.closed_by_user.connect(self._on_overlay_closed_by_user)

        self._build_ui()
        self._reload_macros_list()
        self._populate_from_config(self._config)
        self._refresh_window_list(silent=True)
        self._refresh_fps_readout()
        self._poll_target_ram()

        self._custom_title_bar.raise_()
        self._custom_title_bar.set_pinned(self._config.always_on_top)
        backdrop_res = self._apply_backdrop(
            self._config.backdrop_style, self._config.frost_tint_opacity
        )
        if self._config.always_on_top:
            self._apply_topmost(True)

        # Register hotkeys & tray
        hk_ok, hk_msg = self._hotkey_manager.register(self._config.hotkey)
        self._update_hotkey_status(hk_ok, hk_msg)
        if self._config.hide_window_hotkey.strip():
            hide_ok, hide_msg = self._hide_hotkey_manager.register(self._config.hide_window_hotkey)
            if not hide_ok:
                self._append_log(f"Hide-window hotkey: {hide_msg}")
        if self._config.macro_record_hotkey.strip():
            rec_ok, rec_msg = self._macro_rec_hotkey_manager.register(self._config.macro_record_hotkey)
            if not rec_ok:
                self._append_log(f"Quick Record hotkey: {rec_msg}")

        # Best-effort recovery of any orphaned hidden target window from a prior force-kill
        recovered_hidden = restore_orphaned_hidden_windows(
            self._config.target_mode,
            self._config.target_process,
            self._config.target_title,
        )
        if recovered_hidden > 0:
            self._append_log(
                f"Recovered {recovered_hidden} orphaned hidden target window(s) on startup."
            )

        if self._tray.available:
            self._tray.start()

        self._ram_poll_timer.start()
        self._sync_background_timers()

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown_once)

        if load_res.recovered and load_res.warning:
            self._append_log(load_res.warning)
        if backdrop_res.fallback_used and backdrop_res.message:
            self._append_log(backdrop_res.message)
        if not hk_ok and self._config.hotkey.strip():
            self._append_log(hk_msg)
        self._append_log(f"Ready (v{__version__}).")

    def updateFrameless(self) -> None:
        """Configure true frameless flags (no native OS caption buttons) with Acrylic support."""
        if not FRAMELESS_AVAILABLE:
            return
        stay_on_top = (
            Qt.WindowType.WindowStaysOnTopHint
            if self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
            else Qt.WindowType(0)
        )
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | stay_on_top)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)

        hwnd = int(self.winId())
        self.windowEffect.enableBlurBehindWindow(hwnd)
        self.windowEffect.addWindowAnimation(hwnd)
        self.windowEffect.disableMaximizeButton(hwnd)
        self.windowEffect.addShadowEffect(hwnd)
        icon_handles = getattr(self, "_win_icon_handles", None)
        if icon_handles is not None:
            icon_handles.apply_to_hwnd(hwnd)

    def paintEvent(self, _event) -> None:
        pass

    # ------------------------------------------------------------------
    # Thread-safe Qt signal dispatch
    # ------------------------------------------------------------------
    def _emit_engine_event(self, event: EngineEvent) -> None:
        if not self._closing:
            self._bridge.engine_event.emit(event)

    def _dispatch_to_ui(self, fn: Callable[[], None]) -> None:
        if not self._closing:
            self._bridge.ui_callable.emit(fn)

    def _run_ui_callable(self, fn: object) -> None:
        if self._closing or not callable(fn):
            return
        try:
            fn()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Layout primitives
    # ------------------------------------------------------------------
    @staticmethod
    def _make_divider(parent=None) -> QFrame:
        line = QFrame(parent)
        line.setProperty("divider", True)
        line.setFrameShape(QFrame.Shape.NoFrame)
        return line

    @staticmethod
    def _make_section_label(text: str, parent=None) -> QLabel:
        lbl = QLabel(text.upper(), parent)
        lbl.setProperty("sectionTitle", True)
        return lbl

    @staticmethod
    def _make_row_widget(left_widget: QWidget, right_widget: QWidget, parent=None) -> QWidget:
        row = QWidget(parent)
        row.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 6, 0, 6)
        h.setSpacing(10)
        h.addWidget(left_widget, 1, Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(right_widget, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    @staticmethod
    def _make_scroll_page() -> tuple[QScrollArea, QWidget, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("ScrollContent")
        content.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        content.setAutoFillBackground(False)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(5)
        scroll.setWidget(content)
        return scroll, content, layout

    @staticmethod
    def _refresh_style(widget: QWidget) -> None:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()

    # ------------------------------------------------------------------
    # UI Construction (5 clean flat underline tabs)
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._shell = GlassShell(self)
        outer.addWidget(self._shell)

        shell_layout = QVBoxLayout(self._shell)
        shell_layout.setContentsMargins(0, 36, 0, 0)
        shell_layout.setSpacing(0)

        # Flat underline navigation tabs: Run · Actions · System · Alerts · Settings
        tab_bar = QWidget(self._shell)
        tab_bar.setObjectName("TabBarRow")
        tab_row = QHBoxLayout(tab_bar)
        tab_row.setContentsMargins(20, 2, 20, 0)
        tab_row.setSpacing(18)

        self._tab_buttons: list[QPushButton] = []
        for idx, name in enumerate(("Run", "Actions", "System", "Alerts", "Settings")):
            btn = QPushButton(name, tab_bar)
            btn.setProperty("tabBtn", True)
            btn.setProperty("active", idx == 0)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_tab(i))
            tab_row.addWidget(btn)
            self._tab_buttons.append(btn)
        tab_row.addStretch(1)

        shell_layout.addWidget(tab_bar)
        shell_layout.addWidget(self._make_divider(self._shell))

        self._stack = QStackedWidget(self._shell)
        self._stack.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._stack.setAutoFillBackground(False)
        shell_layout.addWidget(self._stack, 1)

        self._stack.addWidget(self._build_run_view())
        self._stack.addWidget(self._build_actions_view())
        self._stack.addWidget(self._build_system_view())
        self._stack.addWidget(self._build_alerts_view())
        self._stack.addWidget(self._build_settings_view())

    def _select_tab(self, index: int) -> None:
        prev_index = self._stack.currentIndex()
        self._stack.setCurrentIndex(index)
        for i, btn in enumerate(self._tab_buttons):
            btn.setProperty("active", i == index)
            self._refresh_style(btn)

        if index > 0 and prev_index == 0:
            if not self._log_expanded and self.height() < self.EXPANDED_TAB_HEIGHT:
                self._tab_saved_height = self.height()
                self.resize(self.width(), self.EXPANDED_TAB_HEIGHT)
        elif index == 0 and prev_index > 0:
            if not self._log_expanded and self._tab_saved_height is not None:
                target_h = max(self.minimumHeight(), self._tab_saved_height)
                self._tab_saved_height = None
                self.resize(self.width(), target_h)
            else:
                self._tab_saved_height = None

    # ---- Tab 1: Run --------------------------------------------------
    def _build_run_view(self) -> QWidget:
        page = QWidget()
        page.setObjectName("ViewPage")
        page.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        page.setAutoFillBackground(False)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)

        left_col = QVBoxLayout()
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(2)

        self.countdown_label = QLabel("00:00", page)
        self.countdown_label.setObjectName("CountdownTimer")
        left_col.addWidget(self.countdown_label)

        self.state_caption = QLabel("Idle · Ready to run", page)
        self.state_caption.setObjectName("StateCaption")
        left_col.addWidget(self.state_caption)
        header_row.addLayout(left_col, 1)

        self.status_pill = QFrame(page)
        self.status_pill.setObjectName("StatusPill")
        pill_layout = QHBoxLayout(self.status_pill)
        pill_layout.setContentsMargins(10, 4, 11, 4)
        pill_layout.setSpacing(6)

        self.pill_dot = StatusDot(diameter=6, parent=self.status_pill)
        pill_layout.addWidget(self.pill_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self.pill_label = QLabel("Idle", self.status_pill)
        self.pill_label.setObjectName("StatusPillText")
        pill_layout.addWidget(self.pill_label, 0, Qt.AlignmentFlag.AlignVCenter)

        header_row.addWidget(
            self.status_pill, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight
        )
        layout.addLayout(header_row)

        self.progress_bar = QProgressBar(page)
        self.progress_bar.setObjectName("CountdownBar")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setProperty("idle", True)
        layout.addWidget(self.progress_bar)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.toggle_btn = QPushButton(page)
        self.toggle_btn.setObjectName("PrimaryActionBtn")
        self.toggle_btn.setProperty("running", False)
        self.toggle_btn.setMinimumWidth(170)
        self.toggle_btn.setMaximumWidth(236)
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.clicked.connect(self.toggle_running)

        btn_inner = QHBoxLayout(self.toggle_btn)
        btn_inner.setContentsMargins(14, 0, 14, 0)
        btn_inner.setSpacing(10)
        btn_inner.addStretch(1)

        self.toggle_btn_text = QLabel("Start", self.toggle_btn)
        self.toggle_btn_text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.toggle_btn_text.setStyleSheet(
            "background: transparent; color: #0D0D10; font-size: 13px; font-weight: 600;"
        )
        btn_inner.addWidget(self.toggle_btn_text, 0, Qt.AlignmentFlag.AlignVCenter)

        self.hotkey_keycap = QLabel("F8", self.toggle_btn)
        self.hotkey_keycap.setObjectName("HotkeyKeycap")
        self.hotkey_keycap.setProperty("running", False)
        self.hotkey_keycap.setFixedHeight(20)
        self.hotkey_keycap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hotkey_keycap.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        btn_inner.addWidget(self.hotkey_keycap, 0, Qt.AlignmentFlag.AlignVCenter)

        btn_inner.addStretch(1)
        btn_row.addWidget(self.toggle_btn, 1)

        self.test_btn = QPushButton("Test", page)
        self.test_btn.setObjectName("GhostBtn")
        self.test_btn.setFixedWidth(74)
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.clicked.connect(self.trigger_test_once)
        btn_row.addWidget(self.test_btn)

        self.mini_btn = QPushButton("Mini", page)
        self.mini_btn.setObjectName("GhostBtn")
        self.mini_btn.setToolTip("Toggle non-activating floating mini overlay")
        self.mini_btn.setFixedWidth(68)
        self.mini_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mini_btn.clicked.connect(self.toggle_mini_overlay)
        btn_row.addWidget(self.mini_btn)

        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        # Compact single-line stats bar (Uptime · Sent · Skipped · RAM — NO Instances counter)
        self.stats_label = QLabel("Uptime 00:00:00  ·  Sent 0  ·  Skipped 0  ·  RAM --", page)
        self.stats_label.setObjectName("StatsLine")
        layout.addWidget(self.stats_label)

        layout.addWidget(self._make_divider(page))

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 1, 0, 1)
        meta_row.setSpacing(12)

        self.target_summary_label = QLabel("Target: RobloxPlayerBeta.exe", page)
        self.target_summary_label.setProperty("mutedNote", True)
        meta_row.addWidget(self.target_summary_label, 1)

        self.actions_summary_label = QLabel("Pool: space  ·  8–13m", page)
        self.actions_summary_label.setProperty("mutedNote", True)
        self.actions_summary_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        meta_row.addWidget(self.actions_summary_label, 0)
        layout.addLayout(meta_row)
        layout.addSpacing(2)

        self.ticker_bar = QFrame(page)
        self.ticker_bar.setObjectName("LogTickerBar")
        ticker_layout = QHBoxLayout(self.ticker_bar)
        ticker_layout.setContentsMargins(8, 2, 6, 2)
        ticker_layout.setSpacing(4)

        self.ticker_toggle_btn = QPushButton("▸  Last: Ready", self.ticker_bar)
        self.ticker_toggle_btn.setObjectName("TickerToggleBtn")
        self.ticker_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ticker_toggle_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.ticker_toggle_btn.clicked.connect(self._toggle_log_drawer)
        ticker_layout.addWidget(self.ticker_toggle_btn, 1)

        self.copy_log_btn = QPushButton("Copy", self.ticker_bar)
        self.copy_log_btn.setProperty("iconTiny", True)
        self.copy_log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_log_btn.clicked.connect(self._copy_log)
        self.copy_log_btn.hide()
        ticker_layout.addWidget(self.copy_log_btn)

        self.clear_log_btn = QPushButton("Clear", self.ticker_bar)
        self.clear_log_btn.setProperty("iconTiny", True)
        self.clear_log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_log_btn.clicked.connect(self._clear_log)
        self.clear_log_btn.hide()
        ticker_layout.addWidget(self.clear_log_btn)
        layout.addWidget(self.ticker_bar)

        self.log_view = QPlainTextEdit(page)
        self.log_view.setObjectName("ActivityLogView")
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(130)
        self.log_view.setMaximumHeight(260)
        self.log_view.hide()
        layout.addWidget(self.log_view, 1)

        return page

    # ---- Tab 2: Actions (+ Macros) -----------------------------------
    def _build_actions_view(self) -> QWidget:
        scroll, content, layout = self._make_scroll_page()

        layout.addWidget(self._make_section_label("Action Pool (Randomized)", content))
        pool_grid = QGridLayout()
        pool_grid.setContentsMargins(0, 4, 0, 4)
        pool_grid.setHorizontalSpacing(14)
        pool_grid.setVerticalSpacing(7)

        self.action_checks: dict[str, QCheckBox] = {}
        for idx, (action_key, label) in enumerate(_ACTION_LABELS):
            cb = QCheckBox(label, content)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.toggled.connect(self._on_config_edited)
            pool_grid.addWidget(cb, idx // 3, idx % 3)
            self.action_checks[action_key] = cb
            self._lockable_widgets.append(cb)
        layout.addLayout(pool_grid)

        custom_row = QHBoxLayout()
        custom_row.setContentsMargins(0, 4, 0, 6)
        custom_row.setSpacing(8)
        self.use_custom_cb = QCheckBox("Custom key", content)
        self.use_custom_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.use_custom_cb.toggled.connect(self._on_custom_key_changed)
        self._lockable_widgets.append(self.use_custom_cb)
        custom_row.addWidget(self.use_custom_cb)

        self.custom_key_edit = QLineEdit(content)
        self.custom_key_edit.setPlaceholderText("e, f, q, f1")
        self.custom_key_edit.setMaximumWidth(112)
        self.custom_key_edit.textChanged.connect(self._on_custom_key_changed)
        self._lockable_widgets.append(self.custom_key_edit)
        custom_row.addWidget(self.custom_key_edit)

        self.custom_key_status = QLabel("", content)
        self.custom_key_status.setProperty("mutedNote", True)
        custom_row.addWidget(self.custom_key_status, 1)
        layout.addLayout(custom_row)

        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Timing & Safe Click", content))

        # Interval + Hold compact rows
        int_inputs = QWidget(content)
        int_h = QHBoxLayout(int_inputs)
        int_h.setContentsMargins(0, 0, 0, 0)
        int_h.setSpacing(6)
        self.interval_min_edit = QLineEdit(int_inputs)
        self.interval_min_edit.setFixedWidth(68)
        self.interval_min_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.interval_min_edit)
        int_h.addWidget(self.interval_min_edit)
        dash1 = QLabel("–", int_inputs)
        dash1.setProperty("mutedNote", True)
        int_h.addWidget(dash1)
        self.interval_max_edit = QLineEdit(int_inputs)
        self.interval_max_edit.setFixedWidth(68)
        self.interval_max_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.interval_max_edit)
        int_h.addWidget(self.interval_max_edit)
        int_lbl = QLabel("Interval (sec)", content)
        int_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(int_lbl, int_inputs, content))

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 4)
        preset_row.setSpacing(6)
        self._preset_buttons: list[tuple[QPushButton, int, int]] = []
        for label, lo, hi in INTERVAL_PRESETS:
            pill = QPushButton(label, content)
            pill.setProperty("pillBtn", True)
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            pill.clicked.connect(lambda _c=False, a=lo, b=hi: self._apply_interval_preset(a, b))
            preset_row.addWidget(pill, 1)
            self._preset_buttons.append((pill, lo, hi))
            self._lockable_widgets.append(pill)
        layout.addLayout(preset_row)

        hold_inputs = QWidget(content)
        hold_h = QHBoxLayout(hold_inputs)
        hold_h.setContentsMargins(0, 0, 0, 0)
        hold_h.setSpacing(6)
        self.hold_min_edit = QLineEdit(hold_inputs)
        self.hold_min_edit.setFixedWidth(68)
        self.hold_min_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.hold_min_edit)
        hold_h.addWidget(self.hold_min_edit)
        dash2 = QLabel("–", hold_inputs)
        dash2.setProperty("mutedNote", True)
        hold_h.addWidget(dash2)
        self.hold_max_edit = QLineEdit(hold_inputs)
        self.hold_max_edit.setFixedWidth(68)
        self.hold_max_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.hold_max_edit)
        hold_h.addWidget(self.hold_max_edit)
        hold_lbl = QLabel("Hold (0.01–2.0s)", content)
        hold_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(hold_lbl, hold_inputs, content))

        self.anti_pattern_combo = QComboBox(content)
        for prof_key, prof_label in _PROFILE_CHOICES:
            self.anti_pattern_combo.addItem(prof_label, prof_key)
        self.anti_pattern_combo.setMinimumWidth(156)
        self.anti_pattern_combo.setToolTip(
            "Varies safe OS-level action cadence and micro-delays per Roblox genre"
        )
        self.anti_pattern_combo.currentIndexChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.anti_pattern_combo)
        prof_lbl = QLabel("Anti-Pattern Profile", content)
        prof_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(prof_lbl, self.anti_pattern_combo, content))

        self.safe_click_combo = QComboBox(content)
        self.safe_click_combo.addItems(["Cursor in Window", "Relative Point"])
        self.safe_click_combo.setMinimumWidth(156)
        self.safe_click_combo.currentIndexChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.safe_click_combo)
        click_lbl = QLabel("Safe Click Mode", content)
        click_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(click_lbl, self.safe_click_combo, content))

        coord_btns = QWidget(content)
        coord_h = QHBoxLayout(coord_btns)
        coord_h.setContentsMargins(0, 0, 0, 0)
        coord_h.setSpacing(6)
        self.pick_coord_btn = QPushButton("Pick (3s)", coord_btns)
        self.pick_coord_btn.setProperty("compactBtn", True)
        self.pick_coord_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_coord_btn.clicked.connect(self._start_coord_picker)
        self._lockable_widgets.append(self.pick_coord_btn)
        coord_h.addWidget(self.pick_coord_btn)

        self.clear_coord_btn = QPushButton("Clear", coord_btns)
        self.clear_coord_btn.setProperty("compactBtn", True)
        self.clear_coord_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_coord_btn.clicked.connect(self._clear_click_coord)
        self._lockable_widgets.append(self.clear_coord_btn)
        coord_h.addWidget(self.clear_coord_btn)

        self.coord_label = QLabel("Point: Not set", content)
        self.coord_label.setProperty("mutedNote", True)
        layout.addWidget(self._make_row_widget(self.coord_label, coord_btns, content))

        # ---- Macros Section ----
        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Macros (JSON)", content))

        macro_top = QHBoxLayout()
        macro_top.setSpacing(6)
        self.macro_select_combo = QComboBox(content)
        self.macro_select_combo.currentTextChanged.connect(self._on_macro_selected)
        macro_top.addWidget(self.macro_select_combo, 1)

        self.macro_name_edit = QLineEdit(content)
        self.macro_name_edit.setPlaceholderText("Macro name")
        self.macro_name_edit.setFixedWidth(120)
        macro_top.addWidget(self.macro_name_edit)

        for lbl, handler in (
            ("Save", self._save_current_macro),
            ("Import", self._import_macro_dialog),
            ("Export", self._export_macro_dialog),
            ("Del", self._delete_current_macro),
        ):
            b = QPushButton(lbl, content)
            b.setProperty("compactBtn", True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(handler)
            macro_top.addWidget(b)
        layout.addLayout(macro_top)

        trig_box = QWidget(content)
        trig_h = QHBoxLayout(trig_box)
        trig_h.setContentsMargins(0, 0, 0, 0)
        trig_h.setSpacing(6)
        self.macro_trigger_combo = QComboBox(trig_box)
        self.macro_trigger_combo.addItems(list(MACRO_TRIGGER_MODES))
        self.macro_trigger_combo.setFixedWidth(104)
        self.macro_trigger_combo.currentTextChanged.connect(self._on_config_edited)
        trig_h.addWidget(self.macro_trigger_combo)

        self.macro_interval_edit = QLineEdit(trig_box)
        self.macro_interval_edit.setFixedWidth(64)
        self.macro_interval_edit.setToolTip("Interval (sec) when trigger is Interval")
        self.macro_interval_edit.textChanged.connect(self._on_config_edited)
        trig_h.addWidget(self.macro_interval_edit)

        sec_lbl = QLabel("s", trig_box)
        sec_lbl.setProperty("mutedNote", True)
        trig_h.addWidget(sec_lbl)

        trig_lbl = QLabel("Macro Trigger", content)
        trig_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(trig_lbl, trig_box, content))

        # Manual step adder row
        step_row = QHBoxLayout()
        step_row.setSpacing(6)
        self.step_type_combo = QComboBox(content)
        self.step_type_combo.addItems(
            ["key_press", "key_hold", "mouse_click", "mouse_move", "scroll", "delay"]
        )
        self.step_type_combo.setFixedWidth(112)
        step_row.addWidget(self.step_type_combo)

        self.step_arg_edit = QLineEdit(content)
        self.step_arg_edit.setPlaceholderText("key / x,y / clicks / sec")
        step_row.addWidget(self.step_arg_edit, 1)

        self.step_dur_edit = QLineEdit(content)
        self.step_dur_edit.setPlaceholderText("0.10")
        self.step_dur_edit.setFixedWidth(56)
        step_row.addWidget(self.step_dur_edit)

        add_step_btn = QPushButton("+ Add", content)
        add_step_btn.setProperty("compactBtn", True)
        add_step_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_step_btn.clicked.connect(self._add_macro_step)
        step_row.addWidget(add_step_btn)

        rem_step_btn = QPushButton("Remove", content)
        rem_step_btn.setProperty("compactBtn", True)
        rem_step_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rem_step_btn.clicked.connect(self._remove_selected_macro_step)
        step_row.addWidget(rem_step_btn)
        layout.addLayout(step_row)

        self.macro_steps_list = QListWidget(content)
        self.macro_steps_list.setMaximumHeight(96)
        self.macro_steps_list.setStyleSheet(
            "QListWidget { background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); "
            'border-radius: 6px; color: #D4D4D8; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 11px; padding: 3px; }'
        )
        layout.addWidget(self.macro_steps_list)

        macro_actions = QHBoxLayout()
        macro_actions.setSpacing(6)
        self.macro_rec_btn = QPushButton("Quick Record (Ctrl+Shift+R)", content)
        self.macro_rec_btn.setProperty("compactBtn", True)
        self.macro_rec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.macro_rec_btn.clicked.connect(self.toggle_macro_recording)
        macro_actions.addWidget(self.macro_rec_btn)

        self.macro_test_btn = QPushButton("Test Run", content)
        self.macro_test_btn.setProperty("compactBtn", True)
        self.macro_test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.macro_test_btn.clicked.connect(self._test_run_current_macro)
        macro_actions.addWidget(self.macro_test_btn)

        clear_steps_btn = QPushButton("Clear Steps", content)
        clear_steps_btn.setProperty("compactBtn", True)
        clear_steps_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_steps_btn.clicked.connect(self._clear_macro_steps)
        macro_actions.addWidget(clear_steps_btn)
        macro_actions.addStretch(1)
        layout.addLayout(macro_actions)

        layout.addStretch(1)
        return scroll

    # ---- Tab 3: System (FPS Capper, CPU Limiter, RAM Cleaner, Hide Window)
    def _build_system_view(self) -> QWidget:
        scroll, content, layout = self._make_scroll_page()

        # FPS Capper (GlobalBasicSettings_13.xml — zero Fast Flags)
        layout.addWidget(self._make_section_label("Safe FPS Capper (GlobalBasicSettings_13.xml)", content))

        fps_top = QHBoxLayout()
        self.fps_current_label = QLabel("Current XML FramerateCap: --", content)
        self.fps_current_label.setProperty("rowLabel", True)
        fps_top.addWidget(self.fps_current_label, 1)

        self.fps_restore_btn = QPushButton("Restore Original", content)
        self.fps_restore_btn.setProperty("compactBtn", True)
        self.fps_restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fps_restore_btn.clicked.connect(self._restore_fps_xml)
        fps_top.addWidget(self.fps_restore_btn)
        layout.addLayout(fps_top)

        fps_pills = QHBoxLayout()
        fps_pills.setSpacing(5)
        self._fps_buttons: list[tuple[QPushButton, int]] = []
        for fps in FPS_CAP_PRESETS:
            b = QPushButton(str(fps), content)
            b.setProperty("pillBtn", True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, v=fps: self._apply_fps_cap(v))
            fps_pills.addWidget(b, 1)
            self._fps_buttons.append((b, fps))
        layout.addLayout(fps_pills)

        fps_note = QLabel(
            "Applies when Roblox is restarted; some values may be reset by the client.",
            content,
        )
        fps_note.setProperty("mutedNote", True)
        fps_note.setWordWrap(True)
        layout.addWidget(fps_note)

        # CPU Limiter (Win32 Job Object Hard Cap)
        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("CPU Limiter (Best-Effort Hard Cap)", content))

        cpu_pills = QHBoxLayout()
        cpu_pills.setSpacing(5)
        self._cpu_buttons: list[tuple[QPushButton, int]] = []
        for pct in CPU_LIMIT_PRESETS:
            label = "Off" if pct == 0 else f"{pct}%"
            b = QPushButton(label, content)
            b.setProperty("pillBtn", True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, p=pct: self._select_cpu_limit(p))
            cpu_pills.addWidget(b, 1)
            self._cpu_buttons.append((b, pct))
        layout.addLayout(cpu_pills)

        self.cpu_status_label = QLabel("Status: Off", content)
        self.cpu_status_label.setProperty("mutedNote", True)
        self.cpu_status_label.setWordWrap(True)
        layout.addWidget(self.cpu_status_label)

        cpu_note = QLabel(
            "Low caps can cause severe lag or disconnects. Restart Roblox if a cap ever sticks.",
            content,
        )
        cpu_note.setProperty("mutedNote", True)
        cpu_note.setWordWrap(True)
        layout.addWidget(cpu_note)

        # RAM Cleaner
        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("RAM Cleaner (Single Target Process)", content))

        ram_top = QHBoxLayout()
        self.ram_status_label = QLabel("Target Working Set: --", content)
        self.ram_status_label.setProperty("rowLabel", True)
        ram_top.addWidget(self.ram_status_label, 1)

        self.ram_clean_btn = QPushButton("Clean Now", content)
        self.ram_clean_btn.setProperty("compactBtn", True)
        self.ram_clean_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ram_clean_btn.clicked.connect(self._clean_ram_now)
        ram_top.addWidget(self.ram_clean_btn)
        layout.addLayout(ram_top)

        self.ram_auto_toggle = ToggleSwitch(content)
        self.ram_auto_toggle.toggled.connect(self._on_config_edited)
        lbl_ram_auto = QLabel("Auto-clean working set periodically", content)
        lbl_ram_auto.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_ram_auto, self.ram_auto_toggle, content))

        ram_cfg_box = QWidget(content)
        ram_h = QHBoxLayout(ram_cfg_box)
        ram_h.setContentsMargins(0, 0, 0, 0)
        ram_h.setSpacing(6)
        self.ram_interval_edit = QLineEdit(ram_cfg_box)
        self.ram_interval_edit.setFixedWidth(64)
        self.ram_interval_edit.textChanged.connect(self._on_config_edited)
        ram_h.addWidget(self.ram_interval_edit)
        ram_s = QLabel("s  ·  min", ram_cfg_box)
        ram_s.setProperty("mutedNote", True)
        ram_h.addWidget(ram_s)
        self.ram_threshold_edit = QLineEdit(ram_cfg_box)
        self.ram_threshold_edit.setFixedWidth(64)
        self.ram_threshold_edit.textChanged.connect(self._on_config_edited)
        ram_h.addWidget(self.ram_threshold_edit)
        ram_mb = QLabel("MB", ram_cfg_box)
        ram_mb.setProperty("mutedNote", True)
        ram_h.addWidget(ram_mb)
        lbl_ram_cfg = QLabel("Interval & Threshold", content)
        lbl_ram_cfg.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_ram_cfg, ram_cfg_box, content))

        # Hide / Restore Game Window
        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Target Window Visibility", content))

        vis_box = QWidget(content)
        vis_h = QHBoxLayout(vis_box)
        vis_h.setContentsMargins(0, 0, 0, 0)
        vis_h.setSpacing(6)

        self.hide_hk_edit = QLineEdit(vis_box)
        self.hide_hk_edit.setPlaceholderText("Hotkey (opt)")
        self.hide_hk_edit.setFixedWidth(96)
        vis_h.addWidget(self.hide_hk_edit)

        apply_hide_hk = QPushButton("Bind", vis_box)
        apply_hide_hk.setProperty("compactBtn", True)
        apply_hide_hk.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_hide_hk.clicked.connect(self._apply_hide_hotkey)
        vis_h.addWidget(apply_hide_hk)

        self.hide_toggle_btn = QPushButton("Hide Game", vis_box)
        self.hide_toggle_btn.setProperty("compactBtn", True)
        self.hide_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_toggle_btn.clicked.connect(self.toggle_target_window_visibility)
        vis_h.addWidget(self.hide_toggle_btn)

        self.recover_hidden_btn = QPushButton("Recover", vis_box)
        self.recover_hidden_btn.setProperty("compactBtn", True)
        self.recover_hidden_btn.setToolTip("Restore an orphaned hidden Roblox window if Anti-AFK previously crashed.")
        self.recover_hidden_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recover_hidden_btn.clicked.connect(self._recover_hidden_target_windows)
        vis_h.addWidget(self.recover_hidden_btn)

        lbl_vis = QLabel("Hide / Restore Roblox Window", content)
        lbl_vis.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_vis, vis_box, content))

        # Overnight Mode
        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Overnight Mode", content))

        self.keep_awake_toggle = ToggleSwitch(content)
        self.keep_awake_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.keep_awake_toggle)
        lbl_awake = QLabel("Keep PC awake while running (prevent sleep)", content)
        lbl_awake.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_awake, self.keep_awake_toggle, content))

        self.fullscreen_guard_toggle = ToggleSwitch(content)
        self.fullscreen_guard_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.fullscreen_guard_toggle)
        lbl_fsg = QLabel("Pause auto-focus when another app is fullscreen", content)
        lbl_fsg.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_fsg, self.fullscreen_guard_toggle, content))

        self.mute_audio_toggle = ToggleSwitch(content)
        self.mute_audio_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.mute_audio_toggle)
        lbl_mute = QLabel("Mute target Roblox audio while running", content)
        lbl_mute.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_mute, self.mute_audio_toggle, content))

        layout.addStretch(1)
        return scroll

    # ---- Tab 4: Alerts (Discord Webhooks + Beta Reconnect) -----------
    def _build_alerts_view(self) -> QWidget:
        scroll, content, layout = self._make_scroll_page()

        layout.addWidget(self._make_section_label("Discord Webhook Notifier", content))

        wh_row = QHBoxLayout()
        wh_row.setSpacing(6)
        self.webhook_url_edit = QLineEdit(content)
        self.webhook_url_edit.setPlaceholderText("https://discord.com/api/webhooks/...")
        self.webhook_url_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.webhook_url_edit.textChanged.connect(self._on_config_edited)
        wh_row.addWidget(self.webhook_url_edit, 1)

        self.wh_reveal_btn = QPushButton("Show", content)
        self.wh_reveal_btn.setProperty("compactBtn", True)
        self.wh_reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.wh_reveal_btn.clicked.connect(self._toggle_webhook_mask)
        wh_row.addWidget(self.wh_reveal_btn)

        self.wh_test_btn = QPushButton("Send Test", content)
        self.wh_test_btn.setProperty("compactBtn", True)
        self.wh_test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.wh_test_btn.clicked.connect(self._send_test_webhook)
        wh_row.addWidget(self.wh_test_btn)
        layout.addLayout(wh_row)

        wh_grid = QGridLayout()
        wh_grid.setContentsMargins(0, 6, 0, 4)
        wh_grid.setHorizontalSpacing(14)
        wh_grid.setVerticalSpacing(6)
        self.wh_session_cb = QCheckBox("Session Start/Stop", content)
        self.wh_afk_cb = QCheckBox("AFK Action", content)
        self.wh_ram_cb = QCheckBox("RAM Cleaner", content)
        self.wh_reconnect_cb = QCheckBox("Reconnect", content)
        self.wh_macro_cb = QCheckBox("Macro", content)
        for idx, cb in enumerate(
            (self.wh_session_cb, self.wh_afk_cb, self.wh_ram_cb, self.wh_reconnect_cb, self.wh_macro_cb)
        ):
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.toggled.connect(self._on_config_edited)
            wh_grid.addWidget(cb, idx // 3, idx % 3)
        layout.addLayout(wh_grid)

        hb_box = QWidget(content)
        hb_h = QHBoxLayout(hb_box)
        hb_h.setContentsMargins(0, 0, 0, 0)
        hb_h.setSpacing(6)
        self.wh_hb_min_edit = QLineEdit(hb_box)
        self.wh_hb_min_edit.setFixedWidth(60)
        self.wh_hb_min_edit.textChanged.connect(self._on_config_edited)
        hb_h.addWidget(self.wh_hb_min_edit)
        hb_unit = QLabel("min (5–1440)", hb_box)
        hb_unit.setProperty("mutedNote", True)
        hb_h.addWidget(hb_unit)
        self.wh_hb_toggle = ToggleSwitch(hb_box)
        self.wh_hb_toggle.toggled.connect(self._on_config_edited)
        hb_h.addWidget(self.wh_hb_toggle)
        hb_lbl = QLabel("Heartbeat Alert", content)
        hb_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(hb_lbl, hb_box, content))

        self.wh_hb_snapshot_toggle = ToggleSwitch(content)
        self.wh_hb_snapshot_toggle.setToolTip(
            "Opt-in: attach an in-memory downscaled JPEG of the Roblox client area to heartbeat webhooks. "
            "Skips cleanly if Roblox is hidden or minimized."
        )
        self.wh_hb_snapshot_toggle.toggled.connect(self._on_config_edited)
        hb_snap_lbl = QLabel("Heartbeat Snapshot (target window, opt-in)", content)
        hb_snap_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(hb_snap_lbl, self.wh_hb_snapshot_toggle, content))

        # Auto-Reconnect (Beta, Default OFF)
        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Auto-Reconnect (Beta · Default Off)", content))

        self.reconnect_toggle = ToggleSwitch(content)
        self.reconnect_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.reconnect_toggle)
        rc_lbl = QLabel("Watch single Roblox process & relaunch on exit", content)
        rc_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(rc_lbl, self.reconnect_toggle, content))

        self.reconnect_url_edit = QLineEdit(content)
        self.reconnect_url_edit.setPlaceholderText("roblox://experiences/start?placeId=... or https://www.roblox.com/games/...")
        self.reconnect_url_edit.textChanged.connect(self._on_reconnect_url_changed)
        self._lockable_widgets.append(self.reconnect_url_edit)
        layout.addWidget(self.reconnect_url_edit)

        self.reconnect_url_status = QLabel("Allowed prefixes: roblox:// or https://www.roblox.com/games/", content)
        self.reconnect_url_status.setProperty("mutedNote", True)
        layout.addWidget(self.reconnect_url_status)

        crop_box = QWidget(content)
        crop_h = QHBoxLayout(crop_box)
        crop_h.setContentsMargins(0, 0, 0, 0)
        crop_h.setSpacing(6)
        self.capture_crop_btn = QPushButton("Capture Crop", crop_box)
        self.capture_crop_btn.setProperty("compactBtn", True)
        self.capture_crop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.capture_crop_btn.clicked.connect(self._capture_disconnect_crop)
        crop_h.addWidget(self.capture_crop_btn)
        self.reconnect_crop_toggle = ToggleSwitch(crop_box)
        self.reconnect_crop_toggle.toggled.connect(self._on_config_edited)
        crop_h.addWidget(self.reconnect_crop_toggle)
        crop_lbl = QLabel("Optional disconnect-banner crop check", content)
        crop_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(crop_lbl, crop_box, content))

        self.disconnect_mode_combo = QComboBox(content)
        self.disconnect_mode_combo.setFixedWidth(185)
        self.disconnect_mode_combo.addItem("Crop Template", "crop")
        self.disconnect_mode_combo.addItem("Error-Code OCR (auto-fallback)", "ocr")
        self.disconnect_mode_combo.setToolTip(
            "Crop Template compares a saved disconnect banner crop. "
            "Error-Code OCR parses Roblox error codes (277/279/264/278/267) when an OCR backend is available, "
            "and falls back to Crop Template otherwise."
        )
        self.disconnect_mode_combo.currentIndexChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.disconnect_mode_combo)
        det_mode_lbl = QLabel("Disconnect Detection Mode", content)
        det_mode_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(det_mode_lbl, self.disconnect_mode_combo, content))

        cap_box = QWidget(content)
        cap_h = QHBoxLayout(cap_box)
        cap_h.setContentsMargins(0, 0, 0, 0)
        cap_h.setSpacing(6)
        self.reconnect_retries_edit = QLineEdit(cap_box)
        self.reconnect_retries_edit.setFixedWidth(44)
        self.reconnect_retries_edit.textChanged.connect(self._on_config_edited)
        cap_h.addWidget(self.reconnect_retries_edit)
        cap_mid = QLabel("retries /", cap_box)
        cap_mid.setProperty("mutedNote", True)
        cap_h.addWidget(cap_mid)
        self.reconnect_window_edit = QLineEdit(cap_box)
        self.reconnect_window_edit.setFixedWidth(48)
        self.reconnect_window_edit.textChanged.connect(self._on_config_edited)
        cap_h.addWidget(self.reconnect_window_edit)
        cap_end = QLabel("min", cap_box)
        cap_end.setProperty("mutedNote", True)
        cap_h.addWidget(cap_end)
        cap_lbl = QLabel("Retry Cap & Cooldown Window", content)
        cap_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(cap_lbl, cap_box, content))

        layout.addStretch(1)
        return scroll

    # ---- Tab 5: Settings ---------------------------------------------
    def _build_settings_view(self) -> QWidget:
        scroll, content, layout = self._make_scroll_page()

        layout.addWidget(self._make_section_label("Target Window (Single Instance)", content))

        self.target_mode_combo = QComboBox(content)
        self.target_mode_combo.addItems(["Process Name", "Window Title"])
        self.target_mode_combo.setMinimumWidth(152)
        self.target_mode_combo.currentIndexChanged.connect(self._on_target_mode_changed)
        self._lockable_widgets.append(self.target_mode_combo)
        mode_lbl = QLabel("Match By", content)
        mode_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(mode_lbl, self.target_mode_combo, content))

        self.target_value_edit = QLineEdit(content)
        self.target_value_edit.setPlaceholderText("RobloxPlayerBeta.exe")
        self.target_value_edit.setMinimumWidth(190)
        self.target_value_edit.textChanged.connect(self._on_target_value_edited)
        self._lockable_widgets.append(self.target_value_edit)
        target_lbl = QLabel("Target", content)
        target_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(target_lbl, self.target_value_edit, content))

        picker_row = QHBoxLayout()
        picker_row.setContentsMargins(0, 4, 0, 6)
        picker_row.setSpacing(6)
        self.window_picker = QComboBox(content)
        self.window_picker.addItem("Pick running window...")
        self.window_picker.currentTextChanged.connect(self._on_window_picked)
        self._lockable_widgets.append(self.window_picker)
        picker_row.addWidget(self.window_picker, 1)

        self.refresh_win_btn = QPushButton("Refresh", content)
        self.refresh_win_btn.setProperty("compactBtn", True)
        self.refresh_win_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_win_btn.clicked.connect(lambda: self._refresh_window_list(silent=False))
        picker_row.addWidget(self.refresh_win_btn)
        layout.addLayout(picker_row)

        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Hotkeys", content))

        hk_controls = QWidget(content)
        hk_h = QHBoxLayout(hk_controls)
        hk_h.setContentsMargins(0, 0, 0, 0)
        hk_h.setSpacing(6)
        self.hotkey_edit = QLineEdit(hk_controls)
        self.hotkey_edit.setPlaceholderText("F8")
        self.hotkey_edit.setFixedWidth(104)
        hk_h.addWidget(self.hotkey_edit)
        self.hotkey_apply_btn = QPushButton("Apply", hk_controls)
        self.hotkey_apply_btn.setProperty("compactBtn", True)
        self.hotkey_apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hotkey_apply_btn.clicked.connect(self._apply_hotkey_from_ui)
        hk_h.addWidget(self.hotkey_apply_btn)
        hk_lbl = QLabel("Start / Stop Hotkey", content)
        hk_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(hk_lbl, hk_controls, content))

        self.hotkey_status_label = QLabel("", content)
        self.hotkey_status_label.setProperty("mutedNote", True)
        layout.addWidget(self.hotkey_status_label)

        mrec_box = QWidget(content)
        mrec_h = QHBoxLayout(mrec_box)
        mrec_h.setContentsMargins(0, 0, 0, 0)
        mrec_h.setSpacing(6)
        self.macro_rec_hk_edit = QLineEdit(mrec_box)
        self.macro_rec_hk_edit.setPlaceholderText("Ctrl+Shift+R")
        self.macro_rec_hk_edit.setFixedWidth(104)
        mrec_h.addWidget(self.macro_rec_hk_edit)
        mrec_apply = QPushButton("Apply", mrec_box)
        mrec_apply.setProperty("compactBtn", True)
        mrec_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        mrec_apply.clicked.connect(self._apply_macro_rec_hotkey)
        mrec_h.addWidget(mrec_apply)
        mrec_lbl = QLabel("Quick Record Hotkey", content)
        mrec_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(mrec_lbl, mrec_box, content))

        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Glass & Mini Overlay", content))

        self.backdrop_combo = QComboBox(content)
        self.backdrop_combo.addItems(list(BACKDROP_STYLES))
        self.backdrop_combo.setMinimumWidth(144)
        self.backdrop_combo.currentTextChanged.connect(self._on_backdrop_selected)
        backdrop_lbl = QLabel("Backdrop", content)
        backdrop_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(backdrop_lbl, self.backdrop_combo, content))

        tint_box = QWidget(content)
        tint_h = QHBoxLayout(tint_box)
        tint_h.setContentsMargins(0, 0, 0, 0)
        tint_h.setSpacing(8)
        self.frost_slider = QSlider(Qt.Orientation.Horizontal, tint_box)
        self.frost_slider.setRange(int(MIN_FROST_TINT * 100), int(MAX_FROST_TINT * 100))
        self.frost_slider.setFixedWidth(116)
        self.frost_slider.valueChanged.connect(self._on_frost_slider_changed)
        tint_h.addWidget(self.frost_slider)
        self.frost_value_label = QLabel("60%", tint_box)
        self.frost_value_label.setProperty("mutedNote", True)
        self.frost_value_label.setFixedWidth(32)
        self.frost_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tint_h.addWidget(self.frost_value_label)
        tint_lbl = QLabel("Frost Tint", content)
        tint_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(tint_lbl, tint_box, content))

        self.overlay_pos_combo = QComboBox(content)
        self.overlay_pos_combo.addItems(list(OVERLAY_POSITIONS))
        self.overlay_pos_combo.setMinimumWidth(144)
        self.overlay_pos_combo.currentTextChanged.connect(self._on_overlay_pos_changed)
        ov_pos_lbl = QLabel("Mini Overlay Position", content)
        ov_pos_lbl.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(ov_pos_lbl, self.overlay_pos_combo, content))

        self.mini_overlay_toggle = ToggleSwitch(content)
        self.mini_overlay_toggle.toggled.connect(self._on_mini_overlay_toggled)
        lbl_overlay = QLabel("Show floating mini overlay (no focus steal)", content)
        lbl_overlay.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_overlay, self.mini_overlay_toggle, content))

        layout.addWidget(self._make_divider(content))
        layout.addWidget(self._make_section_label("Focus, Safety & Tray", content))

        self.focus_toggle = ToggleSwitch(content)
        self.focus_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.focus_toggle)
        lbl_focus = QLabel("Require target focus", content)
        lbl_focus.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_focus, self.focus_toggle, content))

        self.auto_focus_toggle = ToggleSwitch(content)
        self.auto_focus_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.auto_focus_toggle)
        lbl_autofocus = QLabel("Auto-focus target briefly when unfocused", content)
        lbl_autofocus.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_autofocus, self.auto_focus_toggle, content))

        us_box = QWidget(content)
        us_h = QHBoxLayout(us_box)
        us_h.setContentsMargins(0, 0, 0, 0)
        us_h.setSpacing(6)
        self.user_safe_idle_edit = QLineEdit(us_box)
        self.user_safe_idle_edit.setFixedWidth(52)
        self.user_safe_idle_edit.setToolTip("Pause AFK if real input occurred within N seconds")
        self.user_safe_idle_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.user_safe_idle_edit)
        us_h.addWidget(self.user_safe_idle_edit)
        us_s = QLabel("s", us_box)
        us_s.setProperty("mutedNote", True)
        us_h.addWidget(us_s)
        self.user_safe_toggle = ToggleSwitch(us_box)
        self.user_safe_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.user_safe_toggle)
        us_h.addWidget(self.user_safe_toggle)
        lbl_us = QLabel("User-safe pause (ignore when actively typing/moving)", content)
        lbl_us.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_us, us_box, content))

        sd_box = QWidget(content)
        sd_h = QHBoxLayout(sd_box)
        sd_h.setContentsMargins(0, 0, 0, 0)
        sd_h.setSpacing(6)
        self.smart_defer_min_edit = QLineEdit(sd_box)
        self.smart_defer_min_edit.setFixedWidth(44)
        self.smart_defer_min_edit.setToolTip("Minimum short defer delay (10–300s)")
        self.smart_defer_min_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.smart_defer_min_edit)
        sd_h.addWidget(self.smart_defer_min_edit)
        sd_dash = QLabel("–", sd_box)
        sd_dash.setProperty("mutedNote", True)
        sd_h.addWidget(sd_dash)
        self.smart_defer_max_edit = QLineEdit(sd_box)
        self.smart_defer_max_edit.setFixedWidth(44)
        self.smart_defer_max_edit.setToolTip("Maximum short defer delay (10–300s)")
        self.smart_defer_max_edit.textChanged.connect(self._on_config_edited)
        self._lockable_widgets.append(self.smart_defer_max_edit)
        sd_h.addWidget(self.smart_defer_max_edit)
        sd_s = QLabel("s", sd_box)
        sd_s.setProperty("mutedNote", True)
        sd_h.addWidget(sd_s)
        self.smart_defer_toggle = ToggleSwitch(sd_box)
        self.smart_defer_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.smart_defer_toggle)
        sd_h.addWidget(self.smart_defer_toggle)
        lbl_sd = QLabel("Smart defer retry (short defer instead of full reset)", content)
        lbl_sd.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_sd, sd_box, content))

        self.hotkey_tip_label = QLabel(
            "Tip: Press F8 anytime to toggle without Alt-Tabbing.", content
        )
        self.hotkey_tip_label.setProperty("mutedNote", True)
        self.hotkey_tip_label.setWordWrap(True)
        layout.addWidget(self.hotkey_tip_label)

        self.failsafe_toggle = ToggleSwitch(content)
        self.failsafe_toggle.toggled.connect(self._on_config_edited)
        self._lockable_widgets.append(self.failsafe_toggle)
        lbl_fs = QLabel("Corner fail-safe", content)
        lbl_fs.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_fs, self.failsafe_toggle, content))

        self.tray_toggle = ToggleSwitch(content)
        self.tray_toggle.toggled.connect(self._on_config_edited)
        tray_text = "Minimize to tray on close" if TRAY_AVAILABLE else "Minimize to tray (install pystray)"
        lbl_tray = QLabel(tray_text, content)
        lbl_tray.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_tray, self.tray_toggle, content))

        self.start_min_toggle = ToggleSwitch(content)
        self.start_min_toggle.toggled.connect(self._on_config_edited)
        lbl_smin = QLabel("Start minimized", content)
        lbl_smin.setProperty("rowLabel", True)
        layout.addWidget(self._make_row_widget(lbl_smin, self.start_min_toggle, content))

        layout.addWidget(self._make_divider(content))
        reset_wrap = QHBoxLayout()
        reset_wrap.setContentsMargins(0, 6, 0, 4)
        self.reset_btn = QPushButton("Reset Defaults", content)
        self.reset_btn.setProperty("compactBtn", True)
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_defaults)
        self._lockable_widgets.append(self.reset_btn)
        reset_wrap.addWidget(self.reset_btn)
        reset_wrap.addStretch(1)
        layout.addLayout(reset_wrap)

        layout.addStretch(1)
        return scroll

    # ------------------------------------------------------------------
    # Config <-> UI synchronization
    # ------------------------------------------------------------------
    def _populate_from_config(self, cfg: AppConfig) -> None:
        self._suppress_autosave = True
        try:
            enabled = set(cfg.actions)
            for key, cb in self.action_checks.items():
                cb.setChecked(key in enabled)
            self.use_custom_cb.setChecked(cfg.use_custom_key)
            self.custom_key_edit.setText(cfg.custom_key)
            self._update_custom_key_indicator()

            self.interval_min_edit.setText(str(cfg.interval_min))
            self.interval_max_edit.setText(str(cfg.interval_max))
            self.hold_min_edit.setText(f"{cfg.hold_min:.2f}")
            self.hold_max_edit.setText(f"{cfg.hold_max:.2f}")
            self._highlight_active_preset(cfg.interval_min, cfg.interval_max)

            idx_prof = self.anti_pattern_combo.findData(cfg.anti_pattern_profile)
            self.anti_pattern_combo.setCurrentIndex(idx_prof if idx_prof >= 0 else 0)

            self.safe_click_combo.setCurrentIndex(
                1 if cfg.safe_click_mode == "relative_coord" else 0
            )
            self._update_coord_label()

            # Macros
            idx_trig = self.macro_trigger_combo.findText(cfg.macro_trigger_mode)
            self.macro_trigger_combo.setCurrentIndex(idx_trig if idx_trig >= 0 else 0)
            self.macro_interval_edit.setText(str(cfg.macro_interval_sec))
            if cfg.active_macro_name and cfg.active_macro_name in self._macros_map:
                idx_m = self.macro_select_combo.findText(cfg.active_macro_name)
                if idx_m >= 0:
                    self.macro_select_combo.setCurrentIndex(idx_m)
                self._load_macro_into_editor(self._macros_map[cfg.active_macro_name])

            # System
            self._highlight_cpu_preset(cfg.cpu_limit_percent)
            self.ram_auto_toggle.setChecked(cfg.ram_auto_clean)
            self.ram_interval_edit.setText(str(cfg.ram_clean_interval_sec))
            self.ram_threshold_edit.setText(str(cfg.ram_clean_threshold_mb))
            self.hide_hk_edit.setText(cfg.hide_window_hotkey)
            self.keep_awake_toggle.setChecked(cfg.keep_awake_enabled)
            self.fullscreen_guard_toggle.setChecked(cfg.fullscreen_guard_enabled)
            self.mute_audio_toggle.setChecked(cfg.mute_target_audio)

            # Alerts
            self.webhook_url_edit.setText(cfg.webhook_url)
            self.wh_session_cb.setChecked(cfg.webhook_session)
            self.wh_afk_cb.setChecked(cfg.webhook_afk_action)
            self.wh_ram_cb.setChecked(cfg.webhook_ram_cleaner)
            self.wh_reconnect_cb.setChecked(cfg.webhook_reconnect)
            self.wh_macro_cb.setChecked(cfg.webhook_macro)
            self.wh_hb_toggle.setChecked(cfg.webhook_heartbeat_enabled)
            self.wh_hb_min_edit.setText(str(cfg.webhook_heartbeat_minutes))
            self.wh_hb_snapshot_toggle.setChecked(cfg.webhook_heartbeat_snapshot)

            self.reconnect_toggle.setChecked(cfg.reconnect_enabled)
            self.reconnect_url_edit.setText(cfg.reconnect_url)
            self.reconnect_crop_toggle.setChecked(cfg.reconnect_use_crop)
            idx_det = self.disconnect_mode_combo.findData(cfg.disconnect_detection_mode)
            self.disconnect_mode_combo.setCurrentIndex(idx_det if idx_det >= 0 else 0)
            self.reconnect_retries_edit.setText(str(cfg.reconnect_max_retries))
            self.reconnect_window_edit.setText(str(cfg.reconnect_window_minutes))
            self._update_reconnect_url_indicator()

            # Settings
            self.target_mode_combo.setCurrentIndex(0 if cfg.target_mode == "process" else 1)
            target_val = cfg.target_process if cfg.target_mode == "process" else cfg.target_title
            self.target_value_edit.setPlaceholderText(
                "RobloxPlayerBeta.exe" if cfg.target_mode == "process" else "Roblox"
            )
            self.target_value_edit.setText(target_val)

            self.hotkey_edit.setText(cfg.hotkey)
            self._update_hotkey_keycap(cfg.hotkey)
            self.macro_rec_hk_edit.setText(cfg.macro_record_hotkey)
            self.macro_rec_btn.setText(
                f"Quick Record ({cfg.macro_record_hotkey})" if cfg.macro_record_hotkey else "Quick Record"
            )

            idx_bg = self.backdrop_combo.findText(cfg.backdrop_style)
            self.backdrop_combo.setCurrentIndex(idx_bg if idx_bg >= 0 else 0)
            frost_pct = int(round(cfg.frost_tint_opacity * 100))
            self.frost_slider.setValue(frost_pct)
            self.frost_value_label.setText(f"{frost_pct}%")

            idx_ov = self.overlay_pos_combo.findText(cfg.overlay_position)
            self.overlay_pos_combo.setCurrentIndex(idx_ov if idx_ov >= 0 else 0)
            self._mini_overlay.set_position_mode(cfg.overlay_position)
            self.mini_overlay_toggle.setChecked(cfg.show_mini_overlay)

            self.focus_toggle.setChecked(cfg.check_focus)
            self.auto_focus_toggle.setChecked(cfg.auto_focus_target)
            self.user_safe_toggle.setChecked(cfg.user_safe_enabled)
            self.user_safe_idle_edit.setText(str(cfg.user_safe_idle_sec))
            self.smart_defer_toggle.setChecked(cfg.smart_defer_enabled)
            self.smart_defer_min_edit.setText(str(cfg.smart_defer_min_sec))
            self.smart_defer_max_edit.setText(str(cfg.smart_defer_max_sec))
            self.failsafe_toggle.setChecked(cfg.failsafe)
            self.tray_toggle.setChecked(cfg.minimize_to_tray)
            self.start_min_toggle.setChecked(cfg.start_minimized)
            self._custom_title_bar.set_pinned(cfg.always_on_top)
            self._update_run_summary(cfg)
        finally:
            self._suppress_autosave = False

    def _read_config_from_ui(self, strict: bool = False) -> AppConfig:
        actions = [k for k in BUILTIN_ACTIONS if self.action_checks[k].isChecked()]
        use_custom = self.use_custom_cb.isChecked()
        custom_key = self.custom_key_edit.text().strip().lower()

        def _parse_int(edit: QLineEdit, fallback: int, label: str) -> int:
            raw = edit.text().strip()
            try:
                return int(raw)
            except ValueError:
                if strict:
                    raise ConfigValidationError([f"{label} must be a whole number."])
                return fallback

        def _parse_float(edit: QLineEdit, fallback: float, label: str) -> float:
            raw = edit.text().strip()
            try:
                return float(raw)
            except ValueError:
                if strict:
                    raise ConfigValidationError([f"{label} must be a number."])
                return fallback

        interval_min = _parse_int(self.interval_min_edit, self._config.interval_min, "Min interval")
        interval_max = _parse_int(self.interval_max_edit, self._config.interval_max, "Max interval")
        hold_min = _parse_float(self.hold_min_edit, self._config.hold_min, "Min hold")
        hold_max = _parse_float(self.hold_max_edit, self._config.hold_max, "Max hold")

        safe_click_mode = (
            "relative_coord" if self.safe_click_combo.currentIndex() == 1 else "cursor_in_window"
        )
        target_mode = "process" if self.target_mode_combo.currentIndex() == 0 else "title"
        target_text = self.target_value_edit.text().strip()
        target_process = target_text if target_mode == "process" else self._config.target_process
        target_title = target_text if target_mode == "title" else self._config.target_title

        selected_macro = self.macro_select_combo.currentText().strip()
        if selected_macro == "(None)":
            selected_macro = ""

        cfg = AppConfig(
            actions=actions,
            use_custom_key=use_custom,
            custom_key=custom_key,
            interval_min=interval_min,
            interval_max=interval_max,
            hold_min=round(hold_min, 3),
            hold_max=round(hold_max, 3),
            safe_click_mode=safe_click_mode,
            click_rel_x=self._config.click_rel_x,
            click_rel_y=self._config.click_rel_y,
            target_mode=target_mode,
            target_process=target_process,
            target_title=target_title,
            check_focus=self.focus_toggle.isChecked(),
            auto_focus_target=self.auto_focus_toggle.isChecked(),
            user_safe_enabled=self.user_safe_toggle.isChecked(),
            user_safe_idle_sec=_parse_int(
                self.user_safe_idle_edit, self._config.user_safe_idle_sec, "User-safe idle"
            ),
            smart_defer_enabled=self.smart_defer_toggle.isChecked(),
            smart_defer_min_sec=_parse_int(
                self.smart_defer_min_edit, self._config.smart_defer_min_sec, "Min smart defer"
            ),
            smart_defer_max_sec=_parse_int(
                self.smart_defer_max_edit, self._config.smart_defer_max_sec, "Max smart defer"
            ),
            anti_pattern_profile=str(self.anti_pattern_combo.currentData() or "standard"),
            hotkey=self._config.hotkey,
            hide_window_hotkey=self._config.hide_window_hotkey,
            macro_record_hotkey=self._config.macro_record_hotkey,
            failsafe=self.failsafe_toggle.isChecked(),
            backdrop_style=self.backdrop_combo.currentText() or "Acrylic",
            window_opacity=self._config.window_opacity,
            frost_tint_opacity=round(self.frost_slider.value() / 100.0, 2),
            always_on_top=bool(self._custom_title_bar.pin_btn.property("pinned")),
            show_mini_overlay=self.mini_overlay_toggle.isChecked(),
            overlay_position=self.overlay_pos_combo.currentText() or "Top-Right",
            minimize_to_tray=self.tray_toggle.isChecked(),
            start_minimized=self.start_min_toggle.isChecked(),
            ram_auto_clean=self.ram_auto_toggle.isChecked(),
            ram_clean_interval_sec=_parse_int(
                self.ram_interval_edit, self._config.ram_clean_interval_sec, "RAM clean interval"
            ),
            ram_clean_threshold_mb=_parse_int(
                self.ram_threshold_edit, self._config.ram_clean_threshold_mb, "RAM threshold"
            ),
            cpu_limit_percent=self._config.cpu_limit_percent,
            keep_awake_enabled=self.keep_awake_toggle.isChecked(),
            fullscreen_guard_enabled=self.fullscreen_guard_toggle.isChecked(),
            mute_target_audio=self.mute_audio_toggle.isChecked(),
            active_macro_name=selected_macro,
            macro_trigger_mode=self.macro_trigger_combo.currentText() or "Off",
            macro_interval_sec=_parse_int(
                self.macro_interval_edit, self._config.macro_interval_sec, "Macro interval"
            ),
            webhook_url=self.webhook_url_edit.text().strip(),
            webhook_session=self.wh_session_cb.isChecked(),
            webhook_afk_action=self.wh_afk_cb.isChecked(),
            webhook_ram_cleaner=self.wh_ram_cb.isChecked(),
            webhook_reconnect=self.wh_reconnect_cb.isChecked(),
            webhook_macro=self.wh_macro_cb.isChecked(),
            webhook_heartbeat_enabled=self.wh_hb_toggle.isChecked(),
            webhook_heartbeat_minutes=_parse_int(
                self.wh_hb_min_edit, self._config.webhook_heartbeat_minutes, "Heartbeat interval"
            ),
            webhook_heartbeat_snapshot=self.wh_hb_snapshot_toggle.isChecked(),
            reconnect_enabled=self.reconnect_toggle.isChecked(),
            reconnect_url=self.reconnect_url_edit.text().strip(),
            reconnect_use_crop=self.reconnect_crop_toggle.isChecked(),
            disconnect_detection_mode=str(self.disconnect_mode_combo.currentData() or "crop"),
            reconnect_max_retries=_parse_int(
                self.reconnect_retries_edit, self._config.reconnect_max_retries, "Max retries"
            ),
            reconnect_window_minutes=_parse_int(
                self.reconnect_window_edit, self._config.reconnect_window_minutes, "Retry window"
            ),
        )
        if strict:
            cfg.validate_or_raise(hotkey_validator=win32_utils.is_valid_hotkey)
        return cfg

    def _on_config_edited(self, *_args) -> None:
        if self._suppress_autosave:
            return
        self._config = self._read_config_from_ui(strict=False)
        self._highlight_active_preset(self._config.interval_min, self._config.interval_max)
        self._update_run_summary(self._config)
        self._sync_background_timers()
        self._schedule_autosave()

    def _schedule_autosave(self) -> None:
        if not self._closing:
            self._save_timer.start()

    def _save_config_if_valid(
        self, cfg: Optional[AppConfig] = None, *, log_warning: bool = True
    ) -> bool:
        """Validate config before persisting so invalid edits never overwrite a valid config.json."""
        target_cfg = cfg if cfg is not None else self._config
        errors = target_cfg.validate(hotkey_validator=win32_utils.is_valid_hotkey)
        if errors:
            if log_warning and not self._invalid_config_warned:
                self._invalid_config_warned = True
                self._append_log(
                    f"Skipped saving {self._config_path.name} (invalid settings: {errors[0]})."
                )
            return False
        self._invalid_config_warned = False
        if not save_config(target_cfg, self._config_path):
            if log_warning:
                self._append_log(f"Warning: could not write {self._config_path.name}.")
            return False
        return True

    def _flush_save(self) -> None:
        if self._closing:
            return
        self._save_config_if_valid(self._config, log_warning=True)

    def _update_run_summary(self, cfg: AppConfig) -> None:
        target = cfg.target_process if cfg.target_mode == "process" else cfg.target_title
        tags: list[str] = []
        if cfg.auto_focus_target:
            tags.append("auto-focus")
        elif cfg.check_focus:
            tags.append("focus")
        else:
            tags.append("any")
        if cfg.user_safe_enabled:
            tags.append("user-safe")
        self.target_summary_label.setText(f"Target: {target or 'None'} ({', '.join(tags)})")

        pool = cfg.get_effective_actions()
        pool_text = ", ".join(pool) if pool else "none"
        if cfg.interval_min >= 60 and cfg.interval_min % 60 == 0 and cfg.interval_max % 60 == 0:
            interval_text = f"{cfg.interval_min // 60}–{cfg.interval_max // 60}m"
        else:
            interval_text = f"{cfg.interval_min}–{cfg.interval_max}s"
        self.actions_summary_label.setText(f"Pool: {pool_text}  ·  {interval_text}")

    def _render_stats_line(self) -> None:
        uptime, sent, skipped = self._last_stats
        ram_str = f"{int(round(self._last_ram_mb))} MB" if self._last_ram_mb else "--"
        self.stats_label.setText(
            f"Uptime {format_uptime(uptime)}  ·  Sent {sent}  ·  Skipped {skipped}  ·  RAM {ram_str}"
        )

    def _sync_background_timers(self) -> None:
        if self._closing:
            return
        if self._config.ram_auto_clean and self._config.ram_clean_interval_sec >= 30:
            self._ram_clean_timer.setInterval(self._config.ram_clean_interval_sec * 1000)
            if not self._ram_clean_timer.isActive():
                self._ram_clean_timer.start()
        else:
            self._ram_clean_timer.stop()

        if (
            self._engine.is_running
            and self._config.webhook_heartbeat_enabled
            and is_valid_discord_webhook_url(self._config.webhook_url)
        ):
            self._heartbeat_timer.setInterval(max(5, self._config.webhook_heartbeat_minutes) * 60 * 1000)
            if not self._heartbeat_timer.isActive():
                self._heartbeat_timer.start()
        else:
            self._heartbeat_timer.stop()

        if (
            self._engine.is_running
            and self._config.macro_trigger_mode == "Interval"
            and self._config.active_macro_name
        ):
            self._macro_interval_timer.setInterval(max(5, self._config.macro_interval_sec) * 1000)
            if not self._macro_interval_timer.isActive():
                self._macro_interval_timer.start()
        else:
            self._macro_interval_timer.stop()

    # ------------------------------------------------------------------
    # Target process helpers (single target)
    # ------------------------------------------------------------------
    def _get_current_target_info(self):
        with self._state_snapshot_lock:
            mode = self._config.target_mode
            proc = self._config.target_process
            title = self._config.target_title
        return get_target_process_info(
            mode,
            proc,
            title,
            hidden_hwnd=self._visibility_ctrl.hidden_hwnd,
        )

    def _get_current_target_hwnd(self) -> Optional[int]:
        info = self._get_current_target_info()
        return info.hwnd if info is not None else None

    def _poll_target_ram(self) -> None:
        if self._closing:
            return
        if not self._visibility_ctrl.is_hidden and self.hide_toggle_btn.text() != "Hide Game":
            self.hide_toggle_btn.setText("Hide Game")
        self._sync_hidden_target_warning(restore_visual=True)

        if self._cpu_limiter.reap_if_exited():
            self._cpu_failed_pid = None
            self._highlight_cpu_preset(self._config.cpu_limit_percent)
            if self._cpu_armed and self._config.cpu_limit_percent > 0:
                self._set_cpu_status(
                    f"Armed: {self._config.cpu_limit_percent}% — waiting for target process"
                )
            else:
                self._set_cpu_status("Status: Off")

        info = self._get_current_target_info()
        if info is not None and info.working_set_mb > 0:
            self._last_ram_mb = info.working_set_mb
            self.ram_status_label.setText(
                f"Target Working Set: {info.working_set_mb:.1f} MB (PID {info.pid})"
            )
            self._mini_overlay.set_ram_mb(info.working_set_mb)
        else:
            self._last_ram_mb = None
            self.ram_status_label.setText("Target Working Set: Not running")
            self._mini_overlay.set_ram_mb(None)

        if info is None:
            self._cpu_failed_pid = None
            if self._audio_muter.muted_pid is not None:
                self._audio_muter.restore()
            self._audio_mute_failed_pid = None
            self._audio_mute_warned = False
        else:
            if (
                self._cpu_armed
                and self._config.cpu_limit_percent > 0
                and self._cpu_limiter.active_percent == 0
                and self._cpu_failed_pid != info.pid
            ):
                expected_proc = info.process_name or (
                    self._config.target_process if self._config.target_mode == "process" else None
                )
                res = self._cpu_limiter.apply_limit(
                    info.pid, self._config.cpu_limit_percent, expected_process_name=expected_proc
                )
                if res.ok:
                    self._cpu_failed_pid = None
                    self._highlight_cpu_preset(self._config.cpu_limit_percent)
                    self._set_cpu_status(res.message, is_error=False)
                else:
                    self._cpu_failed_pid = info.pid
                    self._highlight_cpu_preset(self._cpu_limiter.active_percent)
                    self._set_cpu_status(res.message, is_error=True)
                self._append_log(res.message)

            if (
                self._engine.is_running
                and self._config.mute_target_audio
                and self._audio_muter.muted_pid != info.pid
                and self._audio_mute_failed_pid != info.pid
            ):
                self._apply_target_audio_mute(info, log_not_found=False)

        self._render_stats_line()

    def _apply_target_audio_mute(self, info, *, log_not_found: bool = False) -> None:
        """Apply per-PID WASAPI audio mute gracefully without ever blocking Anti-AFK."""
        res = self._audio_muter.mute_pid(info.pid)
        if res.ok:
            self._audio_mute_failed_pid = None
            self._audio_mute_warned = False
            if res.prior_muted:
                self._append_log(
                    f"Target PID {info.pid} audio already muted (will remain muted on stop)."
                )
            else:
                self._append_log(res.message)
            return

        if not res.found_session and "no active wasapi audio session" in res.message.lower():
            if log_not_found and not self._audio_mute_warned:
                self._audio_mute_warned = True
                self._append_log(f"Audio mute waiting: {res.message}")
            return

        self._audio_mute_failed_pid = info.pid
        if not self._audio_mute_warned:
            self._audio_mute_warned = True
            self._append_log(f"Warning: {res.message}")

    def _release_overnight_guards(self, *, log_restore: bool = False) -> None:
        """Release per-thread keep-awake and restore target PID audio mute on the UI main thread."""
        try:
            self._keep_awake.disable()
        except Exception:
            pass
        self._audio_mute_failed_pid = None
        self._audio_mute_warned = False
        try:
            res = self._audio_muter.restore()
            if log_restore and res.pid > 0:
                self._append_log(res.message)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Actions & Macros helpers
    # ------------------------------------------------------------------
    def _on_custom_key_changed(self, *_args) -> None:
        self._update_custom_key_indicator()
        self._on_config_edited()

    def _update_custom_key_indicator(self) -> None:
        raw = self.custom_key_edit.text().strip().lower()
        if not raw:
            self.custom_key_status.setText("")
            return
        if is_valid_key_name(raw):
            self.custom_key_status.setText("✓ valid")
            self.custom_key_status.setStyleSheet(f"color: {STATUS_COLORS['running']}; font-size: 11px;")
        else:
            self.custom_key_status.setText("✗ invalid")
            self.custom_key_status.setStyleSheet(f"color: {STATUS_COLORS['error']}; font-size: 11px;")

    def _apply_interval_preset(self, lo: int, hi: int) -> None:
        self._suppress_autosave = True
        try:
            self.interval_min_edit.setText(str(lo))
            self.interval_max_edit.setText(str(hi))
        finally:
            self._suppress_autosave = False
        self._on_config_edited()

    def _highlight_active_preset(self, lo: int, hi: int) -> None:
        for pill, p_lo, p_hi in self._preset_buttons:
            pill.setProperty("selected", lo == p_lo and hi == p_hi)
            self._refresh_style(pill)

    def _update_coord_label(self) -> None:
        if self._config.click_rel_x is not None and self._config.click_rel_y is not None:
            self.coord_label.setText(f"Point: ({self._config.click_rel_x}, {self._config.click_rel_y})")
        else:
            self.coord_label.setText("Point: Not set")

    def _clear_click_coord(self) -> None:
        self._config.click_rel_x = None
        self._config.click_rel_y = None
        self._update_coord_label()
        self._schedule_autosave()

    def _start_coord_picker(self) -> None:
        if self._pick_timer.isActive():
            return
        self._pick_remaining = 3
        self.pick_coord_btn.setEnabled(False)
        self.pick_coord_btn.setText("Hover 3s...")
        self._append_log("Hover cursor over desired spot inside target window (3s)...")
        self._pick_timer.start()

    def _tick_coord_picker(self) -> None:
        if self._closing:
            self._pick_timer.stop()
            return
        self._pick_remaining -= 1
        if self._pick_remaining > 0:
            self.pick_coord_btn.setText(f"Hover {self._pick_remaining}s...")
            return

        self._pick_timer.stop()
        self.pick_coord_btn.setEnabled(True)
        self.pick_coord_btn.setText("Pick (3s)")

        pos = win32_utils.get_cursor_pos()
        cfg = self._read_config_from_ui(strict=False)
        target = win32_utils.find_target_window(cfg.target_mode, cfg.target_process, cfg.target_title)
        if target is None or pos is None:
            self._append_log("Pick failed: target window or cursor unavailable.")
            return
        rel = win32_utils.screen_to_client_relative(target.hwnd, pos[0], pos[1])
        if rel is None:
            self._append_log("Pick failed: cursor was outside the target client area.")
            return
        self._config.click_rel_x, self._config.click_rel_y = rel
        self._suppress_autosave = True
        try:
            self.safe_click_combo.setCurrentIndex(1)
        finally:
            self._suppress_autosave = False
        self._config.safe_click_mode = "relative_coord"
        self._update_coord_label()
        self._schedule_autosave()
        self._append_log(f"Captured click point: ({rel[0]}, {rel[1]}).")

    def _reload_macros_list(self) -> None:
        macros = list_macros(self._macros_dir)
        with self._state_snapshot_lock:
            self._macros_map = {m.name: m for m in macros}
            names = sorted(self._macros_map.keys())
        self.macro_select_combo.blockSignals(True)
        self.macro_select_combo.clear()
        self.macro_select_combo.addItem("(None)")
        for name in names:
            self.macro_select_combo.addItem(name)
        self.macro_select_combo.blockSignals(False)

    def _load_macro_into_editor(self, macro: MacroDefinition) -> None:
        self._editing_macro = MacroDefinition(
            name=macro.name, steps=list(macro.steps), trigger=macro.trigger
        )
        self.macro_name_edit.setText(macro.name)
        self._refresh_macro_steps_widget()

    def _refresh_macro_steps_widget(self) -> None:
        self.macro_steps_list.clear()
        for idx, step in enumerate(self._editing_macro.steps, start=1):
            self.macro_steps_list.addItem(f"{idx:02d}. {step.summary()}")

    def _on_macro_selected(self, name: str) -> None:
        if name in self._macros_map:
            self._load_macro_into_editor(self._macros_map[name])
        if not self._suppress_autosave:
            self._on_config_edited()

    def _add_macro_step(self) -> None:
        if len(self._editing_macro.steps) >= MAX_MACRO_STEPS:
            self._append_log(f"Macro step limit reached ({MAX_MACRO_STEPS} max).")
            return

        stype = self.step_type_combo.currentText()
        arg = self.step_arg_edit.text().strip()
        dur_raw = self.step_dur_edit.text().strip() or "0.10"
        try:
            dur = float(dur_raw)
        except ValueError:
            self._append_log("Macro step duration must be numeric.")
            return
        if isinstance(dur, bool) or not math.isfinite(dur):
            self._append_log("Macro step duration must be a finite number.")
            return

        try:
            if stype in ("key_press", "key_hold"):
                if not arg or not is_valid_key_name(arg):
                    self._append_log(f"Invalid macro key: '{arg}'.")
                    return
                if not (0.01 <= dur <= 30.0):
                    self._append_log("Macro key duration must be between 0.01s and 30.0s.")
                    return
                step = MacroStep(type=stype, key=arg.lower(), duration=dur)
            elif stype in ("mouse_click", "mouse_move"):
                parts = [p.strip() for p in arg.split(",")]
                if len(parts) < 2:
                    self._append_log("Enter relative coords as 'x,y' (or 'right,x,y' for click).")
                    return
                if stype == "mouse_click" and len(parts) == 3:
                    button = parts[0].lower()
                    if button not in VALID_MOUSE_BUTTONS:
                        self._append_log(
                            f"Invalid mouse button '{button}' (use left, right, or middle)."
                        )
                        return
                    rel_x = int(parts[1])
                    rel_y = int(parts[2])
                elif len(parts) == 2:
                    button = "left"
                    rel_x = int(parts[0])
                    rel_y = int(parts[1])
                else:
                    self._append_log("Enter relative coords as 'x,y' (or 'right,x,y' for click).")
                    return
                if isinstance(rel_x, bool) or isinstance(rel_y, bool) or rel_x < 0 or rel_y < 0:
                    self._append_log("Macro coordinates must be non-negative integers.")
                    return
                step = MacroStep(type=stype, button=button, rel_x=rel_x, rel_y=rel_y)
            elif stype == "scroll":
                clicks = int(arg or "1")
                if isinstance(clicks, bool) or clicks == 0 or not (-50 <= clicks <= 50):
                    self._append_log("Macro scroll clicks must be a non-zero integer from -50 to 50.")
                    return
                step = MacroStep(type="scroll", clicks=clicks)
            else:
                secs_raw = arg or dur_raw
                secs = float(secs_raw)
                if isinstance(secs, bool) or not math.isfinite(secs) or not (0.01 <= secs <= 300.0):
                    self._append_log("Macro delay must be a finite number between 0.01s and 300.0s.")
                    return
                step = MacroStep(type="delay", seconds=secs)
        except ValueError as exc:
            self._append_log(f"Invalid macro step value: {exc}")
            return

        self._editing_macro.steps.append(step)
        self._refresh_macro_steps_widget()

    def _remove_selected_macro_step(self) -> None:
        row = self.macro_steps_list.currentRow()
        if 0 <= row < len(self._editing_macro.steps):
            self._editing_macro.steps.pop(row)
            self._refresh_macro_steps_widget()

    def _clear_macro_steps(self) -> None:
        self._editing_macro.steps.clear()
        self._refresh_macro_steps_widget()

    def _save_current_macro(self) -> None:
        name = sanitize_macro_name(self.macro_name_edit.text().strip() or self._editing_macro.name)
        if not name:
            self._append_log("Enter a valid macro name before saving.")
            return
        self._editing_macro.name = name
        self._editing_macro.trigger = self.macro_trigger_combo.currentText() or "Off"
        try:
            path = save_macro(self._editing_macro, self._macros_dir)
            self._reload_macros_list()
            idx = self.macro_select_combo.findText(name)
            if idx >= 0:
                self.macro_select_combo.setCurrentIndex(idx)
            self._config.active_macro_name = name
            self._schedule_autosave()
            self._append_log(f"Saved macro '{name}' ({len(self._editing_macro.steps)} steps) -> {path.name}.")
        except Exception as exc:
            self._append_log(f"Macro save failed: {exc}")

    def _delete_current_macro(self) -> None:
        name = self.macro_select_combo.currentText().strip()
        if not name or name == "(None)":
            return
        if delete_macro(name, self._macros_dir):
            self._reload_macros_list()
            self._editing_macro = MacroDefinition(name="Default")
            self._refresh_macro_steps_widget()
            self._append_log(f"Deleted macro '{name}'.")

    def _import_macro_dialog(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import Macro JSON", str(self._macros_dir), "JSON Files (*.json)"
        )
        if not file_path:
            return
        try:
            macro = import_macro(Path(file_path), self._macros_dir)
            self._reload_macros_list()
            idx = self.macro_select_combo.findText(macro.name)
            if idx >= 0:
                self.macro_select_combo.setCurrentIndex(idx)
            self._load_macro_into_editor(macro)
            self._append_log(f"Imported macro '{macro.name}'.")
        except Exception as exc:
            self._append_log(f"Import macro failed: {exc}")

    def _export_macro_dialog(self) -> None:
        name = sanitize_macro_name(self.macro_name_edit.text().strip() or "macro")
        self._editing_macro.name = name or "macro"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Macro JSON", str(self._macros_dir / f"{self._editing_macro.name}.json"), "JSON Files (*.json)"
        )
        if not file_path:
            return
        try:
            export_macro(self._editing_macro, Path(file_path))
            self._append_log(f"Exported macro '{self._editing_macro.name}'.")
        except Exception as exc:
            self._append_log(f"Export macro failed: {exc}")

    def toggle_macro_recording(self) -> None:
        if self._macro_recorder.is_recording:
            self._macro_recorder.stop()
            self._update_record_btn_label(False)
            self._append_log("Quick Record stopped.")
        else:
            if self._macro_recorder.start():
                self._update_record_btn_label(True)
                self._append_log("Quick Record started — press hotkey again to stop.")

    def _update_record_btn_label(self, recording: bool) -> None:
        hk = self._config.macro_record_hotkey.strip()
        if recording:
            self.macro_rec_btn.setText(f"● Stop Rec ({hk})" if hk else "● Stop Rec")
        else:
            self.macro_rec_btn.setText(f"Quick Record ({hk})" if hk else "Quick Record")

    def _on_macro_recorded(self, steps: list[MacroStep]) -> None:
        self._update_record_btn_label(False)
        if not steps:
            self._append_log("Quick Record captured 0 steps.")
            return
        self._editing_macro.steps = steps
        self._refresh_macro_steps_widget()
        self._append_log(f"Quick Record captured {len(steps)} step(s). Click Save to persist.")

    def _snapshot_macro(self, name: str) -> Optional[MacroDefinition]:
        with self._state_snapshot_lock:
            m = self._macros_map.get(name)
            if m is None:
                return None
            return MacroDefinition(
                name=m.name,
                steps=list(m.steps),
                trigger=m.trigger,
                version=m.version,
            )

    def _start_macro_async(
        self,
        macro: MacroDefinition,
        thread_name: str,
        *,
        on_done: Optional[Callable[[bool, str], None]] = None,
        auto_focus: bool = False,
    ) -> bool:
        """Single-flight async macro runner with per-run cancel event and tracked thread."""
        if self._closing:
            return False
        macro_copy = MacroDefinition(
            name=macro.name,
            steps=list(macro.steps),
            trigger=macro.trigger,
            version=macro.version,
        )
        hwnd = self._get_current_target_hwnd()

        with self._macro_run_lock:
            if self._closing:
                return False
            if self._macro_worker is not None and self._macro_worker.is_alive():
                return False
            cancel_ev = threading.Event()
            self._active_macro_cancel = cancel_ev

            def _worker() -> None:
                prev_hwnd: Optional[int] = None
                try:
                    if auto_focus and hwnd:
                        fg = win32_utils.get_foreground_hwnd()
                        if fg and fg != hwnd:
                            if win32_utils.focus_window(hwnd):
                                prev_hwnd = fg
                                cancel_ev.wait(timeout=0.08)
                    ok, msg = self._macro_player.run_sync(
                        macro_copy, cancel_ev, target_hwnd=hwnd
                    )
                finally:
                    if prev_hwnd and hwnd:
                        try:
                            if win32_utils.get_foreground_hwnd() == hwnd:
                                win32_utils.focus_window(prev_hwnd)
                        except Exception:
                            pass
                    with self._macro_run_lock:
                        if self._active_macro_cancel is cancel_ev:
                            self._active_macro_cancel = None
                        if self._macro_worker is threading.current_thread():
                            self._macro_worker = None
                if callable(on_done):
                    self._dispatch_to_ui(lambda: on_done(ok, msg))

            worker = threading.Thread(target=_worker, name=thread_name, daemon=True)
            self._macro_worker = worker
            worker.start()
            return True

    def _cancel_active_macro(self, *, wait: bool = False, timeout: float = 2.0) -> None:
        with self._macro_run_lock:
            cancel_ev = self._active_macro_cancel
            worker = self._macro_worker
        if cancel_ev is not None:
            cancel_ev.set()
        if (
            wait
            and worker is not None
            and worker.is_alive()
            and worker is not threading.current_thread()
        ):
            worker.join(timeout=timeout)

    def _run_active_macro_for_afk(self, cfg: AppConfig, stop_event: threading.Event) -> tuple[bool, str]:
        macro = self._snapshot_macro(cfg.active_macro_name)
        if macro is None:
            return False, f"Macro '{cfg.active_macro_name}' not found."
        hwnd = self._get_current_target_hwnd()
        ok, detail = self._macro_player.run_sync(macro, stop_event, target_hwnd=hwnd)
        if ok and cfg.webhook_macro:
            self._webhooks.notify(cfg.webhook_url, "macro", "Macro Executed", detail)
        return ok, detail

    def _test_run_current_macro(self) -> None:
        if not self._editing_macro.steps:
            self._append_log("Add or record steps before running Test Run.")
            return
        macro_copy = MacroDefinition(
            name=self._editing_macro.name or "Test",
            steps=list(self._editing_macro.steps),
        )
        self.macro_test_btn.setEnabled(False)
        started = self._start_macro_async(
            macro_copy,
            "AntiAFK-MacroTest",
            on_done=self._on_macro_test_done,
            auto_focus=self._config.auto_focus_target,
        )
        if not started:
            self.macro_test_btn.setEnabled(True)
            self._append_log("Another macro is already running; wait for it to finish.")

    def _on_macro_test_done(self, ok: bool, msg: str) -> None:
        self.macro_test_btn.setEnabled(True)
        self._append_log(msg)
        if ok and self._config.webhook_macro:
            self._webhooks.notify(self._config.webhook_url, "macro", "Macro Test Run", msg)

    def _run_interval_macro_tick(self) -> None:
        if self._closing or not self._engine.is_running:
            return
        macro = self._snapshot_macro(self._config.active_macro_name)
        if macro is None or not macro.steps:
            return

        def _on_done(ok: bool, msg: str) -> None:
            self._append_log(msg)
            if ok and self._config.webhook_macro:
                self._webhooks.notify(self._config.webhook_url, "macro", "Interval Macro", msg)

        self._start_macro_async(macro, "AntiAFK-MacroInt", on_done=_on_done)

    # ------------------------------------------------------------------
    # System tab helpers (FPS Capper, CPU Limiter, RAM Cleaner, Hide/Show)
    # ------------------------------------------------------------------
    def _refresh_fps_readout(self) -> None:
        cur = read_framerate_cap()
        self.fps_current_label.setText(
            f"Current XML FramerateCap: {cur} FPS" if cur is not None else "Current XML FramerateCap: Not found"
        )
        for btn, val in self._fps_buttons:
            btn.setProperty("selected", cur == val)
            self._refresh_style(btn)
        self.fps_restore_btn.setEnabled(has_xml_backup())

    def _apply_fps_cap(self, fps: int) -> None:
        running_info = self._get_current_target_info()
        res = set_framerate_cap(fps)
        self._append_log(res.message)
        if res.ok and running_info is not None:
            self._append_log(
                f"Warning: {running_info.process_name or 'Roblox'} (PID {running_info.pid}) is currently running "
                "and may overwrite GlobalBasicSettings_13.xml on exit. Close Roblox first, then re-apply."
            )
        self._refresh_fps_readout()

    def _restore_fps_xml(self) -> None:
        running_info = self._get_current_target_info()
        res = restore_original_settings()
        self._append_log(res.message)
        if res.ok and running_info is not None:
            self._append_log(
                f"Warning: {running_info.process_name or 'Roblox'} (PID {running_info.pid}) is currently running "
                "and may overwrite GlobalBasicSettings_13.xml on exit. Close Roblox before restoring."
            )
        self._refresh_fps_readout()

    def _highlight_cpu_preset(self, percent: int) -> None:
        for btn, pct in self._cpu_buttons:
            btn.setProperty("selected", pct == percent)
            self._refresh_style(btn)

    def _set_cpu_status(self, text: str, *, is_error: bool = False) -> None:
        self.cpu_status_label.setText(text)
        if is_error:
            self.cpu_status_label.setStyleSheet(
                f"color: {STATUS_COLORS['error']}; font-size: 11px;"
            )
        else:
            self.cpu_status_label.setStyleSheet(
                "color: rgba(244, 244, 245, 0.56); font-size: 11px;"
            )

    def _reset_cpu_limiter_ui(self, *, clear_config: bool = False, log_result: bool = True) -> bool:
        """Attempt verified CPU rate-control reset and report errors honestly in UI."""
        res = self._cpu_limiter.clear(close_handle=False)
        if not res.ok:
            # Never falsely show Off — keep highlighting the still-active cap + exact error
            self._highlight_cpu_preset(self._cpu_limiter.active_percent)
            self._set_cpu_status(res.message, is_error=True)
            if log_result:
                self._append_log(res.message)
            return False

        if clear_config:
            self._config.cpu_limit_percent = 0
            self._highlight_cpu_preset(0)
            self._schedule_autosave()
        else:
            self._highlight_cpu_preset(self._config.cpu_limit_percent)
        self._set_cpu_status(res.message, is_error=False)
        if log_result:
            self._append_log("CPU limiter disabled.")
        return True

    def _select_cpu_limit(self, percent: int) -> None:
        self._cpu_failed_pid = None
        if percent == 0:
            self._cpu_armed = False
            self._reset_cpu_limiter_ui(clear_config=True, log_result=True)
            return

        self._cpu_armed = True
        info = self._get_current_target_info()
        if info is None:
            self._config.cpu_limit_percent = percent
            self._highlight_cpu_preset(percent)
            self._schedule_autosave()
            self._set_cpu_status(f"Armed: {percent}% — waiting for target process")
            self._append_log(f"CPU limit {percent}% armed (target process not running yet).")
            return

        expected_proc = info.process_name or (
            self._config.target_process if self._config.target_mode == "process" else None
        )
        res = self._cpu_limiter.apply_limit(
            info.pid, percent, expected_process_name=expected_proc
        )
        if res.ok:
            self._cpu_failed_pid = None
            self._config.cpu_limit_percent = percent
            self._highlight_cpu_preset(percent)
            self._schedule_autosave()
            self._set_cpu_status(res.message, is_error=False)
        else:
            self._cpu_failed_pid = info.pid
            self._highlight_cpu_preset(self._cpu_limiter.active_percent)
            self._set_cpu_status(res.message, is_error=True)
        self._append_log(res.message)

    def _clean_ram_now(self) -> None:
        info = self._get_current_target_info()
        if info is None:
            self._append_log("RAM Cleaner: target process not found.")
            return
        expected_proc = info.process_name or (
            self._config.target_process if self._config.target_mode == "process" else None
        )
        res = trim_process_working_set(info.pid, expected_process_name=expected_proc)
        self._append_log(res.message)
        self._poll_target_ram()
        if res.ok and self._config.webhook_ram_cleaner:
            self._webhooks.notify(self._config.webhook_url, "ram_cleaner", "RAM Cleaned", res.message)

    def _auto_clean_ram_tick(self) -> None:
        if self._closing or not self._config.ram_auto_clean:
            return
        info = self._get_current_target_info()
        if info is None:
            return
        if info.working_set_mb >= float(self._config.ram_clean_threshold_mb):
            expected_proc = info.process_name or (
                self._config.target_process if self._config.target_mode == "process" else None
            )
            res = trim_process_working_set(info.pid, expected_process_name=expected_proc)
            self._append_log(f"Auto RAM Clean: {res.message}")
            self._poll_target_ram()
            if res.ok and self._config.webhook_ram_cleaner:
                self._webhooks.notify(
                    self._config.webhook_url, "ram_cleaner", "Auto RAM Cleaner", res.message
                )

    def _apply_hide_hotkey(self) -> None:
        hk = self.hide_hk_edit.text().strip()
        ok, msg = self._hide_hotkey_manager.register(hk)
        if ok:
            self._config.hide_window_hotkey = hk
            self._schedule_autosave()
        self._append_log(f"Hide-window hotkey: {msg}")

    def _sync_hidden_target_warning(self, *, restore_visual: bool = False) -> None:
        """Show and log a single warning while the target is hidden and Anti-AFK is running (no auto-unhide)."""
        is_error = (
            self._last_visual_state == EngineState.ERROR
            or self._engine.state == EngineState.ERROR
        )
        active_hidden = (
            self._visibility_ctrl.is_hidden
            and self._engine.is_running
            and not is_error
            and self._last_visual_state != EngineState.STOPPING
        )
        if active_hidden:
            if not self._hidden_afk_warned:
                self._hidden_afk_warned = True
                self._append_log(f"Warning: {_HIDDEN_TARGET_WARNING_TEXT}.")
            self.state_caption.setText(_HIDDEN_TARGET_WARNING_TEXT)
            self.state_caption.setStyleSheet(
                f"color: {STATUS_COLORS['waiting_focus']}; font-size: 12px;"
            )
            return

        was_warned = self._hidden_afk_warned
        self._hidden_afk_warned = False
        if restore_visual and was_warned and not is_error:
            self._set_status_visual(self._last_visual_state, self._last_visual_detail)

    def toggle_target_window_visibility(self) -> None:
        if self._visibility_ctrl.is_hidden:
            if self._visibility_ctrl.restore_window():
                self.hide_toggle_btn.setText("Hide Game")
                self._append_log("Restored target Roblox window.")
                self._sync_hidden_target_warning(restore_visual=True)
            return
        info = self._get_current_target_info()
        if info is None:
            self._append_log("Hide Game: target window not found.")
            return
        if self._visibility_ctrl.hide_window(info.hwnd):
            self.hide_toggle_btn.setText("Restore Game")
            if self._config.check_focus:
                self._append_log(
                    "Hid target Roblox window (auto-restores on quit). Warning: Focus Check is ON — "
                    "Anti-AFK will wait until Roblox is restored or Focus Check is turned OFF."
                )
            else:
                self._append_log("Hid target Roblox window safely (auto-restores on quit).")
            self._sync_hidden_target_warning()

    def _recover_hidden_target_windows(self) -> None:
        if self._visibility_ctrl.restore_if_hidden():
            self.hide_toggle_btn.setText("Hide Game")
            self._append_log("Recovered 1 hidden target window(s).")
            self._sync_hidden_target_warning(restore_visual=True)
            return
        restored = restore_orphaned_hidden_windows(
            self._config.target_mode,
            self._config.target_process,
            self._config.target_title,
        )
        if restored > 0:
            self._append_log(f"Recovered {restored} hidden target window(s).")
        else:
            self._append_log("No hidden target Roblox windows found.")
        self._sync_hidden_target_warning(restore_visual=True)

    # ------------------------------------------------------------------
    # Alerts tab helpers (Webhooks & Beta Reconnect)
    # ------------------------------------------------------------------
    def _toggle_webhook_mask(self) -> None:
        is_hidden = self.webhook_url_edit.echoMode() == QLineEdit.EchoMode.Password
        self.webhook_url_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if is_hidden else QLineEdit.EchoMode.Password
        )
        self.wh_reveal_btn.setText("Hide" if is_hidden else "Show")

    def _send_test_webhook(self) -> None:
        url = self.webhook_url_edit.text().strip()
        self.wh_test_btn.setEnabled(False)
        self._webhooks.send_test(
            url,
            on_done=lambda ok, msg: self._dispatch_to_ui(lambda: self._on_webhook_test_done(ok, msg)),
        )

    def _on_webhook_test_done(self, _ok: bool, msg: str) -> None:
        self.wh_test_btn.setEnabled(True)
        self._append_log(msg)

    def _send_heartbeat_webhook(self) -> None:
        if self._closing or not self._engine.is_running:
            return
        uptime, sent, skipped = self._engine.stats
        ram_str = f"{self._last_ram_mb:.1f} MB" if self._last_ram_mb else "N/A"
        attachment: Optional[tuple[bytes, str, str]] = None
        if self._config.webhook_heartbeat_snapshot:
            attachment = capture_target_snapshot_bytes(
                self._get_current_target_hwnd(),
                is_hidden=self._visibility_ctrl.is_hidden,
            )
        self._webhooks.notify(
            self._config.webhook_url,
            "heartbeat",
            "Session Heartbeat",
            f"Uptime `{format_uptime(uptime)}` · Sent `{sent}` · Skipped `{skipped}` · RAM `{ram_str}`",
            attachment=attachment,
        )

    def _on_reconnect_url_changed(self, *_args) -> None:
        self._update_reconnect_url_indicator()
        self._on_config_edited()

    def _update_reconnect_url_indicator(self) -> None:
        raw = self.reconnect_url_edit.text().strip()
        if not raw:
            self.reconnect_url_status.setText("Allowed prefixes: roblox:// or https://www.roblox.com/games/")
            self.reconnect_url_status.setStyleSheet("color: rgba(244, 244, 245, 0.56); font-size: 11px;")
        elif is_valid_reconnect_url(raw):
            self.reconnect_url_status.setText("✓ Valid Roblox launch URL")
            self.reconnect_url_status.setStyleSheet(f"color: {STATUS_COLORS['running']}; font-size: 11px;")
        else:
            self.reconnect_url_status.setText("✗ URL must start with roblox:// or https://www.roblox.com/games/")
            self.reconnect_url_status.setStyleSheet(f"color: {STATUS_COLORS['error']}; font-size: 11px;")

    def _capture_disconnect_crop(self) -> None:
        hwnd = self._get_current_target_hwnd()
        if not hwnd:
            self._append_log("Capture Crop failed: target window not found.")
            return
        _ok, msg = capture_disconnect_reference_crop(hwnd, self._disconnect_crop_path)
        self._append_log(msg)

    def _on_reconnect_policy_alert(self, decision: DisconnectPolicyDecision) -> None:
        if self._closing:
            return
        if self._config.webhook_reconnect:
            self._webhooks.notify(
                self._config.webhook_url,
                "reconnect",
                decision.title,
                decision.message,
            )

    def _on_reconnect_triggered(self, reason: str) -> None:
        if self._config.webhook_reconnect:
            self._webhooks.notify(
                self._config.webhook_url, "reconnect", "Reconnect Triggered", f"Reason: {reason}"
            )
        if self._config.macro_trigger_mode == "Reconnect" and self._config.active_macro_name:
            macro_name = self._config.active_macro_name
            if self._snapshot_macro(macro_name) is not None:
                QTimer.singleShot(
                    8000, lambda name=macro_name: self._run_delayed_reconnect_macro(name)
                )

    def _run_delayed_reconnect_macro(self, macro_name: str) -> None:
        if self._closing or not self._engine.is_running:
            return
        if self._config.macro_trigger_mode != "Reconnect":
            return
        if self._config.active_macro_name != macro_name:
            return
        macro = self._snapshot_macro(macro_name)
        if macro is None or not macro.steps:
            return

        def _on_done(ok: bool, msg: str) -> None:
            self._append_log(msg)
            if ok and self._config.webhook_macro:
                self._webhooks.notify(self._config.webhook_url, "macro", "Reconnect Macro", msg)

        self._start_macro_async(macro, "AntiAFK-MacroRC", on_done=_on_done)

    # ------------------------------------------------------------------
    # Settings & Appearance helpers
    # ------------------------------------------------------------------
    def _on_target_mode_changed(self, index: int) -> None:
        if self._suppress_autosave:
            return
        mode = "process" if index == 0 else "title"
        self._config.target_mode = mode
        self._suppress_autosave = True
        try:
            self.target_value_edit.setPlaceholderText(
                "RobloxPlayerBeta.exe" if mode == "process" else "Roblox"
            )
            self.target_value_edit.setText(
                self._config.target_process if mode == "process" else self._config.target_title
            )
        finally:
            self._suppress_autosave = False
        self._update_run_summary(self._config)
        self._schedule_autosave()

    def _on_target_value_edited(self, text: str) -> None:
        if self._suppress_autosave:
            return
        cleaned = text.strip()
        if self.target_mode_combo.currentIndex() == 0:
            self._config.target_process = cleaned
        else:
            self._config.target_title = cleaned
        self._update_run_summary(self._config)
        self._schedule_autosave()

    def _refresh_window_list(self, silent: bool = False) -> None:
        windows = win32_utils.enum_visible_windows()
        self._window_choices.clear()
        self.window_picker.blockSignals(True)
        self.window_picker.clear()
        self.window_picker.addItem("Pick running window...")
        seen: set[str] = set()
        for win in windows:
            label = win.display_label
            if label in seen:
                label = f"{label} [{win.hwnd}]"
            seen.add(label)
            self._window_choices[label] = win
            self.window_picker.addItem(label)
        self.window_picker.blockSignals(False)
        if not silent:
            self._append_log(f"Found {len(windows)} visible window(s).")

    def _on_window_picked(self, selection: str) -> None:
        win = self._window_choices.get(selection)
        if win is None:
            return
        if win.process_name:
            self._config.target_process = win.process_name
        if win.title:
            self._config.target_title = win.title
        self._suppress_autosave = True
        try:
            shown = (
                self._config.target_process
                if self.target_mode_combo.currentIndex() == 0
                else self._config.target_title
            )
            self.target_value_edit.setText(shown)
        finally:
            self._suppress_autosave = False
        self._update_run_summary(self._config)
        self._schedule_autosave()
        self._append_log(f"Target set: {win.process_name or 'unknown'} ({win.title}).")

    def _apply_hotkey_from_ui(self) -> None:
        new_hk = self.hotkey_edit.text().strip()
        ok, msg = self._hotkey_manager.register(new_hk)
        self._update_hotkey_status(ok, msg)
        if ok:
            self._config.hotkey = new_hk
            self._update_hotkey_keycap(new_hk)
            self._schedule_autosave()
        self._append_log(msg)

    def _apply_macro_rec_hotkey(self) -> None:
        hk = self.macro_rec_hk_edit.text().strip()
        ok, msg = self._macro_rec_hotkey_manager.register(hk)
        if ok:
            self._config.macro_record_hotkey = hk
            self._update_record_btn_label(self._macro_recorder.is_recording)
            self._schedule_autosave()
        self._append_log(f"Quick Record hotkey: {msg}")

    def _update_hotkey_status(self, ok: bool, msg: str) -> None:
        color = STATUS_COLORS["running"] if ok else STATUS_COLORS["error"]
        self.hotkey_status_label.setText(msg)
        self.hotkey_status_label.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _update_hotkey_keycap(self, hotkey: str) -> None:
        cleaned = hotkey.strip()
        if cleaned:
            upper = cleaned.upper()
            self.hotkey_keycap.setText(upper)
            self.hotkey_keycap.show()
            if hasattr(self, "hotkey_tip_label"):
                self.hotkey_tip_label.setText(
                    f"Tip: Press {upper} anytime to toggle without Alt-Tabbing."
                )
        else:
            self.hotkey_keycap.hide()
            if hasattr(self, "hotkey_tip_label"):
                self.hotkey_tip_label.setText(
                    "Tip: Set a global hotkey (e.g. F8) to toggle without Alt-Tabbing."
                )

    def _on_backdrop_selected(self, style: str) -> None:
        if self._suppress_autosave or not style:
            return
        self._config.backdrop_style = style
        res = self._apply_backdrop(style, self._config.frost_tint_opacity)
        if res.fallback_used and res.message:
            self._append_log(res.message)
        self._schedule_autosave()

    def _on_frost_slider_changed(self, pct: int) -> None:
        alpha = round(pct / 100.0, 2)
        self.frost_value_label.setText(f"{pct}%")
        if self._suppress_autosave:
            return
        self._config.frost_tint_opacity = alpha
        self._apply_backdrop(self._config.backdrop_style, alpha)
        self._schedule_autosave()

    def _on_overlay_pos_changed(self, pos: str) -> None:
        if self._suppress_autosave or not pos:
            return
        self._config.overlay_position = pos
        self._mini_overlay.set_position_mode(pos)
        self._schedule_autosave()

    def _apply_backdrop(self, style: str, frost_opacity: float):
        window_effect = getattr(self, "windowEffect", None)
        hwnd = int(self.winId())
        res = apply_window_backdrop(hwnd, window_effect, style, frost_opacity)
        self._applied_backdrop = res.applied_style
        self._shell.set_tint_rgba(res.paint_rgba)
        self.setStyleSheet(build_stylesheet(res.applied_style, res.frost_alpha))
        return res

    def _apply_topmost(self, pinned: bool) -> None:
        if win32_utils.IS_WINDOWS:
            win32_utils.set_window_topmost(int(self.winId()), pinned)
            return
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, pinned)
        if was_visible:
            self.show()

    def _on_pin_toggled(self, pinned: bool) -> None:
        self._config.always_on_top = pinned
        self._apply_topmost(pinned)
        self._custom_title_bar.raise_()
        self._schedule_autosave()

    def _on_mini_overlay_toggled(self, checked: bool) -> None:
        if self._suppress_autosave:
            return
        self._set_mini_overlay_visible(bool(checked))
        self._config.show_mini_overlay = bool(checked)
        self._schedule_autosave()

    def toggle_mini_overlay(self) -> None:
        self._set_mini_overlay_visible(not self._mini_overlay.isVisible())
        self._suppress_autosave = True
        try:
            self.mini_overlay_toggle.setChecked(self._mini_overlay.isVisible())
        finally:
            self._suppress_autosave = False
        self._config.show_mini_overlay = self._mini_overlay.isVisible()
        self._schedule_autosave()

    def _set_mini_overlay_visible(self, visible: bool) -> None:
        if visible:
            self._mini_overlay.set_position_mode(self._config.overlay_position)
            self._mini_overlay.set_ram_mb(self._last_ram_mb)
            self._mini_overlay.update_state(self._engine.state, self.countdown_label.text())
            self._mini_overlay.show()
        else:
            self._mini_overlay.hide()

    def _on_overlay_closed_by_user(self) -> None:
        self._suppress_autosave = True
        try:
            self.mini_overlay_toggle.setChecked(False)
        finally:
            self._suppress_autosave = False
        self._config.show_mini_overlay = False
        self._schedule_autosave()

    def _restore_main_window(self) -> None:
        if self._closing:
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._apply_backdrop(self._config.backdrop_style, self._config.frost_tint_opacity)
        self._win_icon_handles.apply_to_hwnd(int(self.winId()))
        if self._config.always_on_top:
            self._apply_topmost(True)

    def _reset_defaults(self) -> None:
        if self._engine.is_running:
            self._append_log("Stop Anti-AFK before resetting defaults.")
            return
        self._cpu_armed = False
        self._cpu_failed_pid = None
        self._reset_cpu_limiter_ui(clear_config=True, log_result=False)
        self._config = AppConfig()
        self._populate_from_config(self._config)
        self._on_pin_toggled(self._config.always_on_top)
        self._set_mini_overlay_visible(self._config.show_mini_overlay)
        self._apply_backdrop(self._config.backdrop_style, self._config.frost_tint_opacity)
        ok, msg = self._hotkey_manager.register(self._config.hotkey)
        self._update_hotkey_status(ok, msg)
        self._hide_hotkey_manager.unregister()
        self._macro_rec_hotkey_manager.register(self._config.macro_record_hotkey)
        self._sync_background_timers()
        self._schedule_autosave()
        self._append_log("Settings restored to defaults.")

    # ------------------------------------------------------------------
    # Engine controls & UI event handling
    # ------------------------------------------------------------------
    def toggle_running(self) -> None:
        if self._engine.is_running:
            self.toggle_btn.setEnabled(False)
            self.toggle_btn_text.setText("Stopping...")
            self._hidden_afk_warned = False
            self._cpu_armed = False
            self._cpu_failed_pid = None
            self._cancel_active_macro(wait=False)
            self._reconnect.stop()
            if self._cpu_limiter.active_percent > 0:
                self._reset_cpu_limiter_ui(clear_config=False, log_result=True)
            self._release_overnight_guards(log_restore=True)
            self._engine.stop(wait=False)
            return

        try:
            cfg = self._read_config_from_ui(strict=True)
        except ConfigValidationError as exc:
            self._set_status_visual(EngineState.ERROR, exc.errors[0])
            self._append_log(f"Validation error: {exc}")
            return

        if cfg.reconnect_enabled and not is_valid_reconnect_url(cfg.reconnect_url):
            err_msg = "Reconnect URL must be a valid Roblox game or deeplink URL."
            self._set_status_visual(EngineState.ERROR, err_msg)
            self._append_log(f"Validation error: {err_msg}")
            return

        with self._state_snapshot_lock:
            self._config = cfg
        self._update_run_summary(cfg)
        self._save_config_if_valid(self._config, log_warning=False)
        self._session_webhook_started = False
        self._suppress_idle_visual_on_rollback = False
        self._set_controls_locked(True)
        engine_started = False
        try:
            self._engine.start(cfg)
            engine_started = True
            if cfg.cpu_limit_percent > 0:
                self._cpu_armed = True
                self._cpu_failed_pid = None
                info = self._get_current_target_info()
                if info is not None:
                    expected_proc = info.process_name or (
                        cfg.target_process if cfg.target_mode == "process" else None
                    )
                    res = self._cpu_limiter.apply_limit(
                        info.pid, cfg.cpu_limit_percent, expected_process_name=expected_proc
                    )
                    self._set_cpu_status(res.message, is_error=not res.ok)
                    if not res.ok:
                        self._cpu_failed_pid = info.pid
                        self._highlight_cpu_preset(self._cpu_limiter.active_percent)
                    self._append_log(res.message)
                else:
                    self._set_cpu_status(
                        f"Armed: {cfg.cpu_limit_percent}% — waiting for target process"
                    )
            if cfg.reconnect_enabled:
                rc_ok, rc_msg = self._reconnect.start(
                    ReconnectConfig(
                        enabled=True,
                        target_url=cfg.reconnect_url,
                        target_mode=cfg.target_mode,
                        target_process=cfg.target_process,
                        target_title=cfg.target_title,
                        use_crop_check=cfg.reconnect_use_crop,
                        detection_mode=cfg.disconnect_detection_mode,
                        crop_path=self._disconnect_crop_path,
                        max_retries=cfg.reconnect_max_retries,
                        window_minutes=cfg.reconnect_window_minutes,
                    )
                )
                self._append_log(rc_msg)
                if not rc_ok:
                    raise RuntimeError(rc_msg)
            if cfg.keep_awake_enabled:
                if self._keep_awake.enable():
                    self._append_log("Keep-awake active (system sleep prevented while running).")
            if cfg.mute_target_audio:
                self._audio_mute_failed_pid = None
                self._audio_mute_warned = False
                info_audio = self._get_current_target_info()
                if info_audio is not None:
                    self._apply_target_audio_mute(info_audio, log_not_found=True)
            self._sync_background_timers()
            if cfg.webhook_session:
                self._session_webhook_started = True
                self._webhooks.notify(
                    cfg.webhook_url,
                    "session",
                    "Anti-AFK Started",
                    f"Target: `{cfg.target_process if cfg.target_mode == 'process' else cfg.target_title}`",
                )
            if self._last_visual_state in (EngineState.IDLE, EngineState.ERROR):
                self._last_visual_state = EngineState.RUNNING
                self._last_visual_detail = ""
            self._sync_hidden_target_warning()
        except Exception as exc:
            # Roll back partial start cleanly without overwriting ERROR or firing a spurious Stopped webhook
            self._suppress_idle_visual_on_rollback = engine_started
            self._session_webhook_started = False
            self._hidden_afk_warned = False
            self._cpu_armed = False
            self._cpu_failed_pid = None
            try:
                self._reconnect.stop()
            except Exception:
                pass
            try:
                self._cancel_active_macro(wait=False)
            except Exception:
                pass
            try:
                self._engine.stop(wait=False)
            except Exception:
                pass
            try:
                if self._cpu_limiter.active_percent > 0:
                    self._reset_cpu_limiter_ui(clear_config=False, log_result=False)
            except Exception:
                pass
            self._release_overnight_guards(log_restore=False)
            self._heartbeat_timer.stop()
            self._macro_interval_timer.stop()
            self._set_controls_locked(False)
            self._set_status_visual(EngineState.ERROR, str(exc))
            self._tray.update_state(EngineState.ERROR)
            self._mini_overlay.update_state(EngineState.ERROR)
            self._append_log(f"Failed to start: {exc}")

    def trigger_test_once(self) -> None:
        try:
            cfg = self._read_config_from_ui(strict=True)
        except ConfigValidationError as exc:
            self._append_log(f"Test blocked: {exc.errors[0]}")
            return

        self.test_btn.setEnabled(False)
        self.test_btn.setText("...")
        self._engine.trigger_once(
            cfg,
            on_done=lambda ok, detail: self._bridge.test_finished.emit(ok, detail)
            if not self._closing
            else None,
        )

    def _on_test_finished(self, ok: bool, detail: str) -> None:
        self.test_btn.setEnabled(True)
        self.test_btn.setText("Test")
        if not self._engine.is_running:
            color = STATUS_COLORS["running"] if ok else STATUS_COLORS["waiting_focus"]
            self.state_caption.setText(detail)
            self.state_caption.setStyleSheet(f"color: {color}; font-size: 12px;")

    def _handle_engine_event_ui(self, event: EngineEvent) -> None:
        if self._closing:
            return

        if isinstance(event, StateChangedEvent):
            if self._suppress_idle_visual_on_rollback:
                if event.state in (
                    EngineState.RUNNING,
                    EngineState.WAITING_FOCUS,
                    EngineState.STOPPING,
                ):
                    return
                if event.state in (EngineState.IDLE, EngineState.ERROR):
                    self._suppress_idle_visual_on_rollback = False
                    if event.state == EngineState.IDLE:
                        self._hidden_afk_warned = False
                        self._release_overnight_guards(log_restore=False)
                        self._set_controls_locked(False)
                        self._reconnect.stop()
                        self._heartbeat_timer.stop()
                        self._macro_interval_timer.stop()
                        self.countdown_label.setText("00:00")
                        self.progress_bar.setValue(0)
                        self.progress_bar.setProperty("idle", True)
                        self._refresh_style(self.progress_bar)
                        return

            self._set_status_visual(event.state, event.detail)
            self._tray.update_state(event.state)
            self._mini_overlay.update_state(event.state)

            if event.state in (EngineState.IDLE, EngineState.ERROR):
                self._hidden_afk_warned = False
                self._cpu_armed = False
                self._cpu_failed_pid = None
                self._release_overnight_guards(log_restore=False)
                self._set_controls_locked(False)
                self._reconnect.stop()
                if self._cpu_limiter.active_percent > 0:
                    self._reset_cpu_limiter_ui(clear_config=False, log_result=False)
                self._heartbeat_timer.stop()
                self._macro_interval_timer.stop()
                self.countdown_label.setText("00:00")
                self.progress_bar.setValue(0)
                self.progress_bar.setProperty("idle", True)
                self._refresh_style(self.progress_bar)
                if self._config.webhook_session and self._session_webhook_started:
                    self._session_webhook_started = False
                    self._webhooks.notify(
                        self._config.webhook_url,
                        "session",
                        "Anti-AFK Stopped" if event.state == EngineState.IDLE else "Anti-AFK Error",
                        event.detail or "Session ended.",
                    )
                else:
                    self._session_webhook_started = False
            elif event.state == EngineState.STOPPING:
                self._hidden_afk_warned = False
                self.toggle_btn.setEnabled(False)
                self.toggle_btn_text.setText("Stopping...")
            elif event.state in (EngineState.RUNNING, EngineState.WAITING_FOCUS):
                if event.state == EngineState.RUNNING:
                    self.progress_bar.setProperty("idle", False)
                    self._refresh_style(self.progress_bar)
                self._sync_hidden_target_warning()

        elif isinstance(event, CountdownEvent):
            mmss = format_mmss(event.remaining_sec)
            self.countdown_label.setText(mmss)
            self._mini_overlay.update_state(self._engine.state, mmss)
            if event.total_sec > 0 and self._engine.is_running:
                ratio = max(0.0, min(1.0, (event.total_sec - event.remaining_sec) / event.total_sec))
                self.progress_bar.setValue(int(round(ratio * 1000)))
            else:
                self.progress_bar.setValue(0)

        elif isinstance(event, StatsEvent):
            self._last_stats = (event.uptime_sec, event.sent_count, event.skipped_count)
            self._render_stats_line()

        elif isinstance(event, LogEvent):
            self._append_log(event.message)

        elif isinstance(event, ActionExecutedEvent):
            if self._config.webhook_afk_action:
                self._webhooks.notify(
                    self._config.webhook_url,
                    "afk_action",
                    "AFK Action Sent",
                    f"`{event.action_desc}` (Total sent: {event.sent_count})",
                )
        elif isinstance(event, ActionSkippedEvent):
            pass

    def _set_status_visual(self, state: EngineState, detail: str = "") -> None:
        self._last_visual_state = state
        self._last_visual_detail = detail
        labels = {
            EngineState.IDLE: ("Idle", "Idle · Ready to run", STATUS_COLORS["idle"]),
            EngineState.RUNNING: ("Running", "Next action countdown", STATUS_COLORS["running"]),
            EngineState.WAITING_FOCUS: (
                "Waiting",
                detail or "Waiting for target focus...",
                STATUS_COLORS["waiting_focus"],
            ),
            EngineState.STOPPING: ("Stopping", "Stopping...", STATUS_COLORS["stopping"]),
            EngineState.ERROR: ("Error", detail or "Engine error", STATUS_COLORS["error"]),
        }
        pill_text, caption_default, color = labels[state]
        self._custom_title_bar.set_status_color(color)
        self.pill_dot.set_color(color)
        self.pill_label.setText(pill_text)

        caption = detail if (detail and state in (EngineState.WAITING_FOCUS, EngineState.ERROR)) else caption_default
        if state == EngineState.IDLE and detail and detail != "Idle":
            caption = detail
        if state in (EngineState.RUNNING, EngineState.WAITING_FOCUS) and self._visibility_ctrl.is_hidden:
            self.state_caption.setText(_HIDDEN_TARGET_WARNING_TEXT)
            self.state_caption.setStyleSheet(
                f"color: {STATUS_COLORS['waiting_focus']}; font-size: 12px;"
            )
            return
        self.state_caption.setText(caption)
        if state in (EngineState.WAITING_FOCUS, EngineState.ERROR):
            self.state_caption.setStyleSheet(f"color: {color}; font-size: 12px;")
        else:
            self.state_caption.setStyleSheet("color: rgba(244, 244, 245, 0.62); font-size: 12px;")

    def _set_controls_locked(self, running: bool) -> None:
        for w in self._lockable_widgets:
            w.setEnabled(not running)

        self.toggle_btn.setEnabled(True)
        self.toggle_btn.setProperty("running", running)
        self._refresh_style(self.toggle_btn)

        self.hotkey_keycap.setProperty("running", running)
        self._refresh_style(self.hotkey_keycap)

        if running:
            self.toggle_btn_text.setText("Stop")
            self.toggle_btn_text.setStyleSheet(
                "background: transparent; color: #FCA5A5; font-size: 13px; font-weight: 600;"
            )
        else:
            self.toggle_btn_text.setText("Start")
            self.toggle_btn_text.setStyleSheet(
                "background: transparent; color: #0D0D10; font-size: 13px; font-weight: 600;"
            )

    # ------------------------------------------------------------------
    # Collapsible 200-line Activity Log
    # ------------------------------------------------------------------
    def _update_ticker_text(self) -> None:
        chevron = "▾" if self._log_expanded else "▸"
        raw = f"{chevron}  Last: {self._last_log_raw}"
        fm = QFontMetrics(self.ticker_toggle_btn.font())
        avail = max(140, self.ticker_toggle_btn.width() - 8)
        self.ticker_toggle_btn.setText(fm.elidedText(raw, Qt.TextElideMode.ElideRight, avail))

    def _append_log(self, message: str) -> None:
        self._log_buffer.append(message)
        self._last_log_raw = message
        self._update_ticker_text()
        self.log_view.setPlainText(self._log_buffer.to_text().rstrip("\n"))
        bar = self.log_view.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    def _clear_log(self) -> None:
        self._log_buffer.clear()
        self._last_log_raw = "Log cleared"
        self._update_ticker_text()
        self.log_view.clear()

    def _copy_log(self) -> None:
        text = self._log_buffer.to_text()
        if not text:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)
            self.copy_log_btn.setText("Copied")
            QTimer.singleShot(
                1100, lambda: self.copy_log_btn.setText("Copy") if not self._closing else None
            )

    def _toggle_log_drawer(self) -> None:
        self._log_expanded = not self._log_expanded
        self.log_view.setVisible(self._log_expanded)
        self.copy_log_btn.setVisible(self._log_expanded)
        self.clear_log_btn.setVisible(self._log_expanded)
        self._update_ticker_text()

        cur_w, cur_h = self.width(), self.height()
        if self._log_expanded:
            self.resize(cur_w, max(cur_h + self.LOG_EXPAND_DELTA, 482))
        else:
            self.resize(cur_w, max(self.minimumHeight(), cur_h - self.LOG_EXPAND_DELTA))

    # ------------------------------------------------------------------
    # Window lifecycle, tray, resize, and guaranteed _shutdown_once()
    # ------------------------------------------------------------------
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        title_bar = getattr(self, "_custom_title_bar", None)
        if title_bar is not None:
            title_bar.setGeometry(0, 0, self.width(), title_bar.height())
            title_bar.raise_()
        if hasattr(self, "ticker_toggle_btn"):
            self._update_ticker_text()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        title_bar = getattr(self, "_custom_title_bar", None)
        if title_bar is not None and event.type() == QEvent.Type.WindowStateChange and self.isVisible():
            title_bar.raise_()

    def show_initial(self) -> None:
        if self._config.start_minimized:
            if self._tray.running:
                self.hide()
            else:
                self.showMinimized()
        else:
            self.show()
            self._apply_backdrop(self._config.backdrop_style, self._config.frost_tint_opacity)
            self._win_icon_handles.apply_to_hwnd(int(self.winId()))
            if self._config.always_on_top:
                self._apply_topmost(True)
        if self._config.show_mini_overlay:
            self._set_mini_overlay_visible(True)

    def toggle_window_visibility(self) -> None:
        if self._closing:
            return
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self._restore_main_window()

    def closeEvent(self, event) -> None:
        if not self._force_quit and self._config.minimize_to_tray and self._tray.running:
            event.ignore()
            self.hide()
            self._append_log("Minimized to system tray.")
            return
        self._shutdown_once()
        event.accept()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def quit_app(self) -> None:
        self._force_quit = True
        self._shutdown_once()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _shutdown_once(self) -> None:
        """Idempotent shutdown tearing down all timers, workers, handles, hotkeys, and tray."""
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            self._closing = True

        for timer_attr in (
            "_save_timer",
            "_pick_timer",
            "_ram_poll_timer",
            "_ram_clean_timer",
            "_heartbeat_timer",
            "_macro_interval_timer",
        ):
            timer = getattr(self, timer_attr, None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass

        try:
            candidate = self._read_config_from_ui(strict=False)
            if self._save_config_if_valid(candidate, log_warning=False):
                with self._state_snapshot_lock:
                    self._config = candidate
        except Exception:
            pass

        # Stop & join all worker threads BEFORE releasing keys, resetting CPU cap, or restoring windows
        try:
            self._macro_recorder.stop()
        except Exception:
            pass
        try:
            self._reconnect.stop()
        except Exception:
            pass
        try:
            self._engine.shutdown_once(timeout=2.0)
        except Exception:
            pass
        try:
            self._cancel_active_macro(wait=True, timeout=2.0)
        except Exception:
            pass

        # All input workers have stopped; now release keys & restore Win32 state cleanly
        try:
            self._macro_player.release_all_keys()
        except Exception:
            pass
        try:
            self._engine.release_all_keys()
        except Exception:
            pass
        try:
            self._cpu_limiter.close()
        except Exception:
            pass
        self._release_overnight_guards(log_restore=False)
        try:
            self._visibility_ctrl.restore_if_hidden()
        except Exception:
            pass
        for hk_attr in ("_hotkey_manager", "_hide_hotkey_manager", "_macro_rec_hotkey_manager"):
            mgr = getattr(self, hk_attr, None)
            if mgr is not None:
                try:
                    mgr.unregister()
                except Exception:
                    pass
        try:
            self._webhooks.shutdown()
        except Exception:
            pass
        try:
            self._tray.stop()
        except Exception:
            pass
        if hasattr(self, "_mini_overlay"):
            try:
                self._mini_overlay.stop_timers()
                self._mini_overlay.hide()
                self._mini_overlay.close()
            except Exception:
                pass
        icon_handles = getattr(self, "_win_icon_handles", None)
        if icon_handles is not None:
            try:
                icon_handles.destroy()
            except Exception:
                pass

    def _cleanup_resources(self) -> None:
        """Backward-compatible alias delegating to _shutdown_once()."""
        self._shutdown_once()
