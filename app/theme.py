"""Frosted-glass Windows backdrop helpers (PySideSix-Frameless-Window) and dark QSS."""

from __future__ import annotations

import ctypes
from ctypes import byref, c_int, wintypes
from dataclasses import dataclass
import sys
from typing import Any, Optional

from app.config import (
    BACKDROP_STYLES,
    DEFAULT_FROST_TINT,
    MAX_FROST_TINT,
    MIN_FROST_TINT,
)

# Dark translucent frost base RGB (14, 14, 18) — keeps white text crisp even over bright windows
BASE_FROST_RGB: tuple[int, int, int] = (14, 14, 18)
# Subtle dark acrylic composition base passed to SetWindowCompositionAttribute (RRGGBBAA).
# Kept intentionally low-alpha because GlassShell paints the adjustable QColor(14, 14, 18, alpha)
# frost tint directly on top of the blurred backdrop without double-darkening.
ACRYLIC_BLUR_BASE_ALPHA: float = 0.16
SOLID_DARK_RGB: tuple[int, int, int] = (18, 18, 22)
SOLID_DARK_HEX: str = "#121216"

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_NONE = 1

STATUS_COLORS: dict[str, str] = {
    "idle": "#71717A",
    "running": "#34D399",
    "waiting_focus": "#FBBF24",
    "stopping": "#94A3B8",
    "error": "#F87171",
}

UI_FONT_STACK = '"Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", sans-serif'
MONO_FONT_STACK = '"Cascadia Mono", "Consolas", monospace'


@dataclass(frozen=True)
class BackdropResult:
    """Outcome of applying a native Windows backdrop effect."""

    requested_style: str
    applied_style: str
    gradient_hex: str
    frost_alpha: float
    paint_rgba: tuple[int, int, int, int]
    fallback_used: bool = False
    message: str = ""


def is_windows_11(win_build_override: Optional[int] = None) -> bool:
    """Return True if running on Windows 11 (build >= 22000)."""
    if win_build_override is not None:
        return win_build_override >= 22000
    if sys.platform != "win32":
        return False
    try:
        ver = sys.getwindowsversion()
        return int(getattr(ver, "build", 0)) >= 22000
    except Exception:
        return False


def clamp_frost_opacity(alpha: float) -> float:
    """Clamp frost tint RGBA alpha to [0.15, 0.90]."""
    try:
        val = float(alpha)
    except (TypeError, ValueError):
        return DEFAULT_FROST_TINT
    return max(MIN_FROST_TINT, min(MAX_FROST_TINT, val))


def build_acrylic_gradient_hex(
    alpha: float,
    rgb: tuple[int, int, int] = BASE_FROST_RGB,
) -> str:
    """Format an 8-digit RRGGBBAA hex string matching qframelesswindow setAcrylicEffect."""
    clamped = max(0.02, min(1.0, float(alpha)))
    a_byte = max(1, min(255, int(round(clamped * 255))))
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"{r:02X}{g:02X}{b:02X}{a_byte:02X}"


def compute_paint_rgba(applied_style: str, frost_opacity: float) -> tuple[int, int, int, int]:
    """Return the QColor RGBA tuple painted onto GlassShell for guaranteed legibility."""
    alpha = clamp_frost_opacity(frost_opacity)
    if applied_style == "Solid Dark":
        return (*SOLID_DARK_RGB, 255)
    if applied_style == "Mica":
        # Lighter dark tint so Windows 11 dark Mica wallpaper sheen stays visible
        a_byte = max(45, min(220, int(round(alpha * 0.55 * 255))))
        return (*BASE_FROST_RGB, a_byte)
    # Acrylic: default ~0.60 -> alpha ~153 so white text stays crisp even over white windows
    a_byte = max(40, min(235, int(round(alpha * 255))))
    return (*BASE_FROST_RGB, a_byte)


def _prepare_dwm_set_window_attribute(dwmapi: Any) -> Any:
    fn = dwmapi.DwmSetWindowAttribute
    fn.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    fn.restype = ctypes.c_long
    return fn


def set_dwm_dark_mode(hwnd: int, dwmapi_mod: Any = None) -> bool:
    """Force Windows 10/11 DWMWA_USE_IMMERSIVE_DARK_MODE = 1 so Light Mode never bleeds in."""
    if not hwnd:
        return False
    try:
        dwmapi = dwmapi_mod
        if dwmapi is None:
            if sys.platform != "win32":
                return False
            dwmapi = ctypes.WinDLL("dwmapi")
        fn = _prepare_dwm_set_window_attribute(dwmapi)
        value = c_int(1)
        fn(
            wintypes.HWND(int(hwnd)),
            wintypes.DWORD(DWMWA_USE_IMMERSIVE_DARK_MODE),
            byref(value),
            wintypes.DWORD(ctypes.sizeof(value)),
        )
        return True
    except Exception:
        return False


def _reset_system_backdrop_type(hwnd: int, dwmapi_mod: Any = None) -> None:
    """Reset Windows 11 DWMWA_SYSTEMBACKDROP_TYPE to NONE when leaving Mica mode."""
    if not hwnd:
        return
    try:
        dwmapi = dwmapi_mod
        if dwmapi is None:
            if sys.platform != "win32":
                return
            dwmapi = ctypes.WinDLL("dwmapi")
        fn = _prepare_dwm_set_window_attribute(dwmapi)
        value = c_int(DWMSBT_NONE)
        fn(
            wintypes.HWND(int(hwnd)),
            wintypes.DWORD(DWMWA_SYSTEMBACKDROP_TYPE),
            byref(value),
            wintypes.DWORD(ctypes.sizeof(value)),
        )
    except Exception:
        pass


def _clear_effect_safe(window_effect: Any, hwnd: int) -> None:
    if window_effect is None:
        return
    remover = getattr(window_effect, "removeBackgroundEffect", None)
    if callable(remover):
        try:
            remover(hwnd)
        except Exception:
            pass


def _call_mica_safe(window_effect: Any, hwnd: int) -> None:
    """Invoke setMicaEffect with dark mode explicitly forced."""
    fn = window_effect.setMicaEffect
    try:
        fn(hwnd, isDarkMode=True)
        return
    except TypeError:
        pass
    try:
        fn(hwnd, isDark=True)
        return
    except TypeError:
        pass
    fn(hwnd, True)


def apply_dark_palette(qt_app: Any) -> None:
    """Apply an explicit dark QPalette so Windows Light Mode never turns surfaces white."""
    from PySide6.QtGui import QColor, QPalette

    palette = QPalette()
    bg = QColor(*SOLID_DARK_RGB)
    surface = QColor(24, 24, 30)
    text = QColor("#F4F4F5")
    muted = QColor("#A1A1AA")
    disabled_text = QColor("#52525B")
    highlight = QColor(255, 255, 255, 45)

    palette.setColor(QPalette.ColorRole.Window, bg)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, surface)
    palette.setColor(QPalette.ColorRole.AlternateBase, bg)
    palette.setColor(QPalette.ColorRole.ToolTipBase, surface)
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.PlaceholderText, muted)
    palette.setColor(QPalette.ColorRole.Button, surface)
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#E4E4E7"))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.Highlight, highlight)
    palette.setColor(QPalette.ColorRole.HighlightedText, text)

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_text)

    qt_app.setPalette(palette)


def apply_window_backdrop(
    hwnd: int,
    window_effect: Any,
    style: str,
    frost_opacity: float = DEFAULT_FROST_TINT,
    *,
    platform_override: Optional[str] = None,
    win_build_override: Optional[int] = None,
    dwmapi_mod: Any = None,
) -> BackdropResult:
    """Apply dark Acrylic, dark Mica, or Solid Dark via WindowEffect + DWM dark mode."""
    requested = style if style in BACKDROP_STYLES else "Solid Dark"
    alpha = clamp_frost_opacity(frost_opacity)
    # Explicit dark RRGGBBAA gradient for Windows Acrylic (never default "F2F2F299")
    acrylic_grad = build_acrylic_gradient_hex(ACRYLIC_BLUR_BASE_ALPHA, BASE_FROST_RGB)
    platform_name = platform_override if platform_override is not None else sys.platform

    if platform_name == "win32" and hwnd:
        set_dwm_dark_mode(hwnd, dwmapi_mod=dwmapi_mod)

    def _solid(reason: str, is_fallback: bool) -> BackdropResult:
        _clear_effect_safe(window_effect, hwnd)
        if platform_name == "win32" and is_windows_11(win_build_override):
            _reset_system_backdrop_type(hwnd, dwmapi_mod=dwmapi_mod)
        return BackdropResult(
            requested_style=requested,
            applied_style="Solid Dark",
            gradient_hex="121216FF",
            frost_alpha=1.0,
            paint_rgba=compute_paint_rgba("Solid Dark", alpha),
            fallback_used=is_fallback,
            message=reason,
        )

    if requested == "Solid Dark":
        return _solid("Solid Dark backdrop active.", is_fallback=False)

    if platform_name != "win32":
        return _solid(f"{requested} unavailable on {platform_name}; using Solid Dark.", True)

    if window_effect is None or not hwnd:
        return _solid("WindowEffect unavailable; using Solid Dark fallback.", True)

    if requested == "Mica":
        if not is_windows_11(win_build_override):
            return _solid("Mica requires Windows 11; using Solid Dark fallback.", True)
        try:
            _clear_effect_safe(window_effect, hwnd)
            _call_mica_safe(window_effect, hwnd)
            return BackdropResult(
                requested_style=requested,
                applied_style="Mica",
                gradient_hex="0E0E1200",
                frost_alpha=alpha,
                paint_rgba=compute_paint_rgba("Mica", alpha),
                fallback_used=False,
                message="Mica dark backdrop applied.",
            )
        except Exception as exc:
            return _solid(f"Mica failed ({exc}); fell back to Solid Dark.", True)

    # Default: Acrylic (real per-pixel dark blurred glass via SetWindowCompositionAttribute)
    try:
        _clear_effect_safe(window_effect, hwnd)
        if is_windows_11(win_build_override):
            _reset_system_backdrop_type(hwnd, dwmapi_mod=dwmapi_mod)
        enable_blur = getattr(window_effect, "enableBlurBehindWindow", None)
        if callable(enable_blur):
            enable_blur(hwnd)
        window_effect.setAcrylicEffect(hwnd, acrylic_grad)
        return BackdropResult(
            requested_style=requested,
            applied_style="Acrylic",
            gradient_hex=acrylic_grad,
            frost_alpha=alpha,
            paint_rgba=compute_paint_rgba("Acrylic", alpha),
            fallback_used=False,
            message="Acrylic frosted glass active.",
        )
    except Exception as exc:
        return _solid(f"Acrylic failed ({exc}); fell back to Solid Dark.", True)


def build_stylesheet(applied_style: str = "Acrylic", frost_opacity: float = DEFAULT_FROST_TINT) -> str:
    """Build minimalist dark QSS; GlassShell paints the translucent dark tint in paintEvent."""
    _ = (applied_style, frost_opacity)
    return f"""
    * {{
        font-family: {UI_FONT_STACK};
        outline: none;
    }}

    QWidget#RootWindow {{
        background: transparent;
    }}

    QFrame#WindowShell {{
        background: transparent;
        border: none;
    }}

    QStackedWidget, QWidget#ViewPage, QWidget#ScrollContent {{
        background: transparent;
    }}

    /* ---- Custom 36px Frameless Title Bar ---- */
    QWidget#CustomTitleBar {{
        background: transparent;
    }}

    QLabel#TitleAppName {{
        color: #D4D4D8;
        font-size: 12px;
        font-weight: 500;
        background: transparent;
    }}

    QLabel#TitleWatermark {{
        color: rgba(255, 255, 255, 0.30);
        font-size: 10px;
        font-weight: 400;
        background: transparent;
    }}

    QPushButton[titleBtn="true"] {{
        background: transparent;
        border: none;
        border-radius: 6px;
        color: #A1A1AA;
        font-size: 12px;
        min-width: 26px;
        max-width: 26px;
        min-height: 24px;
        max-height: 24px;
    }}
    QPushButton[titleBtn="true"]:hover {{
        background: rgba(255, 255, 255, 0.10);
        color: #F4F4F5;
    }}
    QPushButton#PinBtn[pinned="true"] {{
        background: rgba(255, 255, 255, 0.14);
        color: #F4F4F5;
    }}
    QPushButton#CloseBtn:hover {{
        background: rgba(239, 68, 68, 0.82);
        color: #FFFFFF;
    }}

    /* ---- Hairline Dividers ---- */
    QFrame[divider="true"] {{
        background: rgba(255, 255, 255, 0.08);
        border: none;
        min-height: 1px;
        max-height: 1px;
    }}

    /* ---- Flat Underline Navigation Tabs ---- */
    QWidget#TabBarRow {{
        background: transparent;
    }}
    QPushButton[tabBtn="true"] {{
        background: transparent;
        border: none;
        border-bottom: 2px solid transparent;
        color: rgba(244, 244, 245, 0.56);
        font-size: 12px;
        font-weight: 500;
        padding: 4px 2px 7px 2px;
    }}
    QPushButton[tabBtn="true"]:hover {{
        color: rgba(244, 244, 245, 0.88);
    }}
    QPushButton[tabBtn="true"][active="true"] {{
        color: #F4F4F5;
        border-bottom: 2px solid #F4F4F5;
    }}

    /* ---- Run View Instrument Typography ---- */
    QLabel#CountdownTimer {{
        font-family: {MONO_FONT_STACK};
        font-size: 34px;
        font-weight: 600;
        color: #F4F4F5;
        background: transparent;
    }}

    QLabel#StateCaption {{
        font-size: 12px;
        color: rgba(244, 244, 245, 0.62);
        background: transparent;
    }}

    QFrame#StatusPill {{
        background: rgba(255, 255, 255, 0.06);
        border: 1px solid rgba(255, 255, 255, 0.10);
        border-radius: 11px;
    }}
    QLabel#StatusPillText {{
        font-size: 11px;
        font-weight: 500;
        color: #E4E4E7;
        background: transparent;
    }}

    /* ---- Slim 3px Progress Bar ---- */
    QProgressBar#CountdownBar {{
        background: rgba(255, 255, 255, 0.10);
        border: none;
        border-radius: 1px;
        min-height: 3px;
        max-height: 3px;
        text-align: center;
    }}
    QProgressBar#CountdownBar::chunk {{
        background: #34D399;
        border-radius: 1px;
    }}
    QProgressBar#CountdownBar[idle="true"]::chunk {{
        background: transparent;
    }}

    /* ---- Primary Neutral Start/Stop & Ghost Secondary Buttons ---- */
    QPushButton#PrimaryActionBtn {{
        background: #F4F4F5;
        color: #0D0D10;
        border: none;
        border-radius: 8px;
        font-size: 13px;
        font-weight: 600;
        min-height: 36px;
        max-height: 36px;
        padding: 0 12px;
    }}
    QPushButton#PrimaryActionBtn:hover {{
        background: #FFFFFF;
    }}
    QPushButton#PrimaryActionBtn:pressed {{
        background: #E4E4E7;
    }}
    QPushButton#PrimaryActionBtn:disabled {{
        background: rgba(244, 244, 245, 0.35);
        color: rgba(13, 13, 16, 0.60);
    }}
    QPushButton#PrimaryActionBtn[running="true"] {{
        background: rgba(239, 68, 68, 0.22);
        color: #FCA5A5;
        border: 1px solid rgba(248, 113, 113, 0.36);
    }}
    QPushButton#PrimaryActionBtn[running="true"]:hover {{
        background: rgba(239, 68, 68, 0.32);
        color: #FECACA;
    }}

    /* Compact vertically centered keycap pill inside Start/Stop button */
    QLabel#HotkeyKeycap {{
        font-family: {MONO_FONT_STACK};
        font-size: 10px;
        font-weight: 600;
        color: #27272A;
        background: rgba(13, 13, 16, 0.10);
        border: 1px solid rgba(13, 13, 16, 0.16);
        border-radius: 5px;
        padding: 0px 6px;
        min-height: 18px;
        max-height: 20px;
    }}
    QLabel#HotkeyKeycap[running="true"] {{
        color: #FECACA;
        background: rgba(248, 113, 113, 0.20);
        border: 1px solid rgba(248, 113, 113, 0.32);
    }}

    QPushButton#GhostBtn {{
        background: rgba(255, 255, 255, 0.06);
        color: #E4E4E7;
        border: 1px solid rgba(255, 255, 255, 0.10);
        border-radius: 8px;
        font-size: 12px;
        font-weight: 500;
        min-height: 36px;
        max-height: 36px;
        padding: 0 12px;
    }}
    QPushButton#GhostBtn:hover {{
        background: rgba(255, 255, 255, 0.11);
        border-color: rgba(255, 255, 255, 0.16);
    }}
    QPushButton#GhostBtn:pressed {{
        background: rgba(255, 255, 255, 0.15);
    }}
    QPushButton#GhostBtn:disabled {{
        color: rgba(244, 244, 245, 0.32);
    }}

    QPushButton[compactBtn="true"] {{
        background: rgba(255, 255, 255, 0.06);
        color: #E4E4E7;
        border: 1px solid rgba(255, 255, 255, 0.10);
        border-radius: 6px;
        font-size: 11px;
        font-weight: 500;
        min-height: 24px;
        padding: 0 9px;
    }}
    QPushButton[compactBtn="true"]:hover {{
        background: rgba(255, 255, 255, 0.11);
        color: #FFFFFF;
    }}
    QPushButton[compactBtn="true"]:disabled {{
        color: rgba(244, 244, 245, 0.30);
    }}

    QPushButton[pillBtn="true"] {{
        background: rgba(255, 255, 255, 0.055);
        color: #D4D4D8;
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 6px;
        font-family: {MONO_FONT_STACK};
        font-size: 11px;
        min-height: 24px;
        padding: 0 8px;
    }}
    QPushButton[pillBtn="true"]:hover {{
        background: rgba(255, 255, 255, 0.11);
        color: #FFFFFF;
    }}
    QPushButton[pillBtn="true"][selected="true"] {{
        background: rgba(255, 255, 255, 0.16);
        border-color: rgba(255, 255, 255, 0.28);
        color: #FFFFFF;
    }}

    /* ---- Stats & Ticker Bar ---- */
    QLabel#StatsLine {{
        font-family: {MONO_FONT_STACK};
        font-size: 11px;
        color: rgba(244, 244, 245, 0.56);
        background: transparent;
    }}

    QFrame#LogTickerBar {{
        background: rgba(255, 255, 255, 0.055);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 8px;
    }}
    QFrame#LogTickerBar:hover {{
        background: rgba(255, 255, 255, 0.085);
    }}
    QPushButton#TickerToggleBtn {{
        background: transparent;
        border: none;
        color: #D4D4D8;
        font-size: 11px;
        text-align: left;
        padding: 5px 4px;
    }}
    QPushButton[iconTiny="true"] {{
        background: transparent;
        border: none;
        border-radius: 5px;
        color: #A1A1AA;
        font-size: 11px;
        padding: 3px 6px;
    }}
    QPushButton[iconTiny="true"]:hover {{
        background: rgba(255, 255, 255, 0.10);
        color: #F4F4F5;
    }}

    QPlainTextEdit#ActivityLogView {{
        background: rgba(10, 10, 14, 0.45);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 8px;
        color: #D4D4D8;
        font-family: {MONO_FONT_STACK};
        font-size: 11px;
        padding: 6px;
        selection-background-color: rgba(255, 255, 255, 0.22);
    }}

    /* ---- List Rows, Section Labels, Inputs ---- */
    QLabel[sectionTitle="true"] {{
        font-size: 10px;
        font-weight: 600;
        letter-spacing: 0.6px;
        color: rgba(244, 244, 245, 0.48);
        background: transparent;
    }}

    QLabel[rowLabel="true"] {{
        font-size: 12px;
        color: #E4E4E7;
        background: transparent;
    }}

    QLabel[mutedNote="true"] {{
        font-size: 11px;
        color: rgba(244, 244, 245, 0.56);
        background: transparent;
    }}

    QLineEdit {{
        background: rgba(255, 255, 255, 0.06);
        border: 1px solid rgba(255, 255, 255, 0.11);
        border-radius: 6px;
        color: #F4F4F5;
        font-family: {MONO_FONT_STACK};
        font-size: 12px;
        padding: 4px 8px;
        min-height: 20px;
        selection-background-color: rgba(255, 255, 255, 0.22);
    }}
    QLineEdit:focus {{
        border-color: rgba(255, 255, 255, 0.32);
        background: rgba(255, 255, 255, 0.09);
    }}
    QLineEdit:disabled {{
        color: rgba(244, 244, 245, 0.35);
    }}

    QComboBox {{
        background: rgba(255, 255, 255, 0.06);
        border: 1px solid rgba(255, 255, 255, 0.11);
        border-radius: 6px;
        color: #F4F4F5;
        font-size: 12px;
        padding: 4px 10px;
        min-height: 20px;
    }}
    QComboBox:hover {{
        background: rgba(255, 255, 255, 0.10);
    }}
    QComboBox::drop-down {{
        border: none;
        width: 20px;
    }}
    QComboBox QAbstractItemView {{
        background: #18181D;
        border: 1px solid rgba(255, 255, 255, 0.14);
        border-radius: 6px;
        color: #F4F4F5;
        selection-background-color: rgba(255, 255, 255, 0.16);
        padding: 4px;
    }}

    QCheckBox {{
        color: #E4E4E7;
        font-size: 12px;
        spacing: 8px;
        background: transparent;
    }}
    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid rgba(255, 255, 255, 0.25);
        background: rgba(255, 255, 255, 0.05);
    }}
    QCheckBox::indicator:hover {{
        border-color: rgba(255, 255, 255, 0.45);
    }}
    QCheckBox::indicator:checked {{
        background: #F4F4F5;
        border-color: #F4F4F5;
    }}
    QCheckBox:disabled {{
        color: rgba(244, 244, 245, 0.35);
    }}

    QSlider::groove:horizontal {{
        background: rgba(255, 255, 255, 0.12);
        height: 3px;
        border-radius: 1px;
    }}
    QSlider::sub-page:horizontal {{
        background: rgba(244, 244, 245, 0.82);
        height: 3px;
        border-radius: 1px;
    }}
    QSlider::handle:horizontal {{
        background: #F4F4F5;
        width: 12px;
        height: 12px;
        margin: -5px 0;
        border-radius: 6px;
    }}

    /* ---- Transparent Scroll Areas & Ultra-Thin Scrollbars ---- */
    QScrollArea, QScrollArea > QWidget > QWidget {{
        background: transparent;
        border: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 5px;
        margin: 2px 0;
    }}
    QScrollBar::handle:vertical {{
        background: rgba(255, 255, 255, 0.18);
        border-radius: 2px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: rgba(255, 255, 255, 0.30);
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    """
