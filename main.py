"""Entry point for Roblox Anti-AFK desktop application (PySide6)."""

from __future__ import annotations

import argparse
import ctypes
import sys

from app.config import get_app_icon_path, resolve_config_path
from app.win32_utils import (
    SingleInstanceGuard,
    build_instance_mutex_name,
    set_dpi_awareness,
)

APP_USER_MODEL_ID = "zyoleina.RobloxAntiAFK"


def _set_windows_app_user_model_id() -> None:
    """Assign an explicit AppUserModelID so Windows taskbar uses our custom .ico."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    """Parse custom Anti-AFK CLI flags and return (namespace, remaining_qt_args)."""
    parser = argparse.ArgumentParser(description="Roblox Anti-AFK desktop utility")
    parser.add_argument(
        "--allow-multiple",
        action="store_true",
        help="Bypass the single-instance mutex guard.",
    )
    parser.add_argument(
        "--config",
        dest="config",
        default=None,
        metavar="PATH",
        help="Path to a custom profile .json configuration file.",
    )
    return parser.parse_known_args(argv)


def _report_startup_error(title: str, message: str, qt_argv: list[str]) -> None:
    """Report a fatal startup error to stderr and a Qt dialog (works when console=False)."""
    if sys.stderr is not None:
        try:
            sys.stderr.write(f"{title}: {message}\n")
        except Exception:
            pass
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance()
        if app is None:
            app = QApplication(qt_argv)
        QMessageBox.critical(None, title, message)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    args, remaining_args = _parse_args(raw_argv)
    prog = sys.argv[0] if sys.argv else "RobloxAntiAFK"
    qt_argv = [prog, *remaining_args]

    # Configure per-monitor DPI awareness and taskbar AppUserModelID before Qt6 init
    set_dpi_awareness()
    _set_windows_app_user_model_id()

    try:
        config_path = resolve_config_path(args.config)
    except ValueError as exc:
        _report_startup_error("Anti-AFK — Invalid Config Path", str(exc), qt_argv)
        return 2

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    qt_app = QApplication.instance()
    if qt_app is None:
        qt_app = QApplication(qt_argv)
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
        mutex_name = build_instance_mutex_name(config_path)
        guard = SingleInstanceGuard(mutex_name=mutex_name)
        if not guard.acquire():
            QMessageBox.information(
                None,
                "Anti-AFK",
                "Anti-AFK is already running for this profile (check your system tray).",
            )
            return 0

    try:
        from app.ui import AntiAfkWindow

        window = AntiAfkWindow(config_path=config_path)
        if app_icon is not None:
            window.setWindowIcon(app_icon)
        window.show_initial()
        return qt_app.exec()
    finally:
        if guard is not None:
            guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
