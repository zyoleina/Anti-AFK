"""Optional Windows system tray integration using pystray and Pillow."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable, Optional

from app.config import get_app_icon_path
from app.engine import EngineState

try:
    import pystray
    from PIL import Image, ImageDraw

    TRAY_AVAILABLE = True
except Exception:
    pystray = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    TRAY_AVAILABLE = False


_STATE_COLORS: dict[EngineState, tuple[int, int, int, int]] = {
    EngineState.IDLE: (107, 114, 128, 255),          # Slate
    EngineState.RUNNING: (52, 211, 153, 255),        # Emerald
    EngineState.WAITING_FOCUS: (251, 191, 36, 255),  # Amber
    EngineState.STOPPING: (148, 163, 184, 255),      # Muted slate
    EngineState.ERROR: (248, 113, 113, 255),         # Red
}

_STATE_LABELS: dict[EngineState, str] = {
    EngineState.IDLE: "Idle",
    EngineState.RUNNING: "Running",
    EngineState.WAITING_FOCUS: "Waiting Focus",
    EngineState.STOPPING: "Stopping",
    EngineState.ERROR: "Error",
}


def _build_programmatic_icon(state: EngineState, size: int):
    """Fallback minimalist status badge icon rendered with Pillow."""
    scale = 2
    canvas = size * scale
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    margin = 6 * scale
    draw.ellipse(
        (margin, margin, canvas - margin, canvas - margin),
        fill=(18, 21, 28, 255),
        outline=(55, 65, 81, 255),
        width=3 * scale,
    )

    dot_margin = 19 * scale
    dot_color = _STATE_COLORS.get(state, _STATE_COLORS[EngineState.IDLE])
    draw.ellipse(
        (dot_margin, dot_margin, canvas - dot_margin, canvas - dot_margin),
        fill=dot_color,
    )
    return img.resize((size, size), Image.Resampling.LANCZOS)


def build_tray_icon_image(
    state: EngineState = EngineState.IDLE,
    size: int = 64,
    icon_path: Optional[Path] = None,
):
    """Load assets/icon.ico resized cleanly for tray, with programmatic fallback."""
    if not TRAY_AVAILABLE or Image is None or ImageDraw is None:
        return None

    resolved = icon_path if icon_path is not None else get_app_icon_path()
    if resolved is not None and resolved.is_file():
        try:
            with Image.open(resolved) as src:
                base = src.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)

            # Overlay a crisp semantic status dot in the bottom-right when active/waiting/error
            if state in (EngineState.RUNNING, EngineState.WAITING_FOCUS, EngineState.ERROR):
                draw = ImageDraw.Draw(base)
                dot_d = max(14, int(round(size * 0.30)))
                pad = max(2, int(round(size * 0.04)))
                x1 = size - pad
                y1 = size - pad
                x0 = x1 - dot_d
                y0 = y1 - dot_d
                dot_color = _STATE_COLORS.get(state, _STATE_COLORS[EngineState.IDLE])
                draw.ellipse(
                    (x0 - 2, y0 - 2, x1 + 2, y1 + 2),
                    fill=(14, 14, 18, 240),
                )
                draw.ellipse((x0, y0, x1, y1), fill=dot_color)
            return base
        except Exception:
            pass

    return _build_programmatic_icon(state, size)


class TrayController:
    """Runs pystray.Icon on a dedicated thread and marshals callbacks to the UI main thread."""

    def __init__(
        self,
        *,
        dispatch_to_ui: Callable[[Callable[[], None]], None],
        on_show_hide: Callable[[], None],
        on_toggle_run: Callable[[], None],
        on_test_once: Callable[[], None],
        on_quit: Callable[[], None],
        is_running_getter: Callable[[], bool],
    ) -> None:
        self._dispatch = dispatch_to_ui
        self._on_show_hide = on_show_hide
        self._on_toggle_run = on_toggle_run
        self._on_test_once = on_test_once
        self._on_quit = on_quit
        self._is_running_getter = is_running_getter

        self._lock = threading.Lock()
        self._icon = None
        self._thread: Optional[threading.Thread] = None
        self._state = EngineState.IDLE
        self._stopped = False

    @property
    def available(self) -> bool:
        return TRAY_AVAILABLE

    @property
    def running(self) -> bool:
        with self._lock:
            return self._icon is not None and not self._stopped

    def start(self) -> bool:
        """Start the system tray icon on its own dedicated daemon thread."""
        if not TRAY_AVAILABLE or pystray is None:
            return False

        with self._lock:
            if self._icon is not None:
                return True
            self._stopped = False

            menu = pystray.Menu(
                pystray.MenuItem(
                    "Show / Hide",
                    lambda _icon, _item: self._dispatch(self._on_show_hide),
                    default=True,
                ),
                pystray.MenuItem(
                    lambda _item: "Stop Anti-AFK" if self._is_running_getter() else "Start Anti-AFK",
                    lambda _icon, _item: self._dispatch(self._on_toggle_run),
                ),
                pystray.MenuItem(
                    "Test Action Once",
                    lambda _icon, _item: self._dispatch(self._on_test_once),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Quit",
                    lambda _icon, _item: self._dispatch(self._on_quit),
                ),
            )

            icon = pystray.Icon(
                name="RobloxAntiAFK",
                icon=build_tray_icon_image(self._state),
                title=f"Roblox Anti-AFK — {_STATE_LABELS[self._state]}",
                menu=menu,
            )
            self._icon = icon
            self._thread = threading.Thread(
                target=self._run_icon,
                args=(icon,),
                name="AntiAFK-Tray",
                daemon=True,
            )
            self._thread.start()
            return True

    def _run_icon(self, icon) -> None:
        try:
            icon.run()
        except Exception:
            pass

    def update_state(self, state: EngineState) -> None:
        """Update tray icon badge color, tooltip, and dynamic menu text."""
        with self._lock:
            self._state = state
            icon = self._icon
            stopped = self._stopped
        if icon is None or stopped:
            return
        try:
            icon.icon = build_tray_icon_image(state)
            icon.title = f"Roblox Anti-AFK — {_STATE_LABELS.get(state, 'Idle')}"
            icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        """Cleanly stop and remove the tray icon so no orphan icon remains."""
        with self._lock:
            self._stopped = True
            icon = self._icon
            thread = self._thread
            self._icon = None
            self._thread = None

        if icon is not None:
            try:
                icon.visible = False
            except Exception:
                pass
            try:
                icon.stop()
            except Exception:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
