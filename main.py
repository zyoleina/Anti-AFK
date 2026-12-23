"""Entry point for Roblox Anti-AFK desktop application (PySide6)."""

from __future__ import annotations

import argparse
import ctypes
import sys

from app.config import get_app_icon_path
from app.win32_utils import SingleInstanceGuard, set_dpi_awareness

APP_USER_MODEL_ID = "zyoleina.RobloxAntiAFK"


def _set_windows_app_user_model_id() -> None:
    """Assign an explicit AppUserModelID so Windows taskbar uses our custom .ico."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Roblox Anti-AFK desktop utility")
    parser.add_argument(
        "--allow-multiple",
        action="store_true",
        help="Bypass the single-instance mutex guard.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    # Configure per-monitor DPI awareness and taskbar AppUserModelID before Qt6 init
    set_dpi_awareness()
    _set_windows_app_user_model_id()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("Anti-AFK")
    qt_app.setStyle("Fusion")
    qt_app.setQuitOnLastWindowClosed(False)

    app_icon: QIcon | None = None
    icon_path = get_app_icon_path()
    if icon_path is not None:
        candidate = QIcon(str(icon_path))
        if not candidate.isNull():
            app_icon = candidate
            qt_app.setWindowIcon(app_icon)

    from app.theme import apply_dark_palette

    apply_dark_palette(qt_app)

    guard: SingleInstanceGuard | None = None
    if not args.allow_multiple:
        guard = SingleInstanceGuard()
        if not guard.acquire():
            QMessageBox.information(
                None,
                "Anti-AFK",
                "Anti-AFK is already running (check your system tray).",
            )
            return 0

    try:
        from app.ui import AntiAfkWindow

        window = AntiAfkWindow()
        if app_icon is not None:
            window.setWindowIcon(app_icon)
        window.show_initial()
        return qt_app.exec()
    finally:
        if guard is not None:
            guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
