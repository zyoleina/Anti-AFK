"""Pure ctypes Win32 helpers for windows, focus checks, client rects, and global hotkeys."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable, Optional

IS_WINDOWS = sys.platform == "win32"

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ERROR_ALREADY_EXISTS = 183

# Hotkey modifiers
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_MOUSEACTIVATE = 0x0021
WM_SETICON = 0x0080
MA_NOACTIVATE = 3

ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
SM_CXICON = 11
SM_CYICON = 12
SM_CXSMICON = 49
SM_CYSMICON = 50

# Window styles / positioning
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

_MIN_APP_WINDOW_WIDTH = 50
_MIN_APP_WINDOW_HEIGHT = 50
_SYSTEM_HELPER_CLASSES: frozenset[str] = frozenset(
    {
        "ime",
        "msctfime ui",
        "cicmarshalwnd",
        "sysshadow",
        "tooltips_class32",
        "progman",
    }
)

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SW_RESTORE = 9

# Keep-Awake (SetThreadExecutionState) — system awake only, never display
ES_SYSTEM_REQUIRED = 0x00000001
ES_CONTINUOUS = 0x80000000

# Fullscreen App Guard (SHQueryUserNotificationState)
QUNS_NOT_PRESENT = 1
QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4
QUNS_ACCEPTS_NOTIFICATIONS = 5
QUNS_QUIET_TIME = 6
QUNS_APP = 7
FULLSCREEN_BLOCK_STATES: frozenset[int] = frozenset(
    {QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE}
)

# DPI awareness
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

_MODIFIER_MAP: dict[str, int] = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
}

_SPECIAL_VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "scrolllock": 0x91,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    **{f"num{i}": 0x60 + i for i in range(10)},
}


@dataclass(frozen=True)
class WindowInfo:
    """Visible top-level window metadata."""

    hwnd: int
    title: str
    process_name: str

    @property
    def display_label(self) -> str:
        proc = self.process_name or "unknown"
        short_title = self.title if len(self.title) <= 44 else self.title[:41] + "..."
        return f"{proc} — {short_title}"


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG),
        ("y", wintypes.LONG),
    ]


if IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    except Exception:
        _shell32 = None

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumWindows.argtypes = (WNDENUMPROC, wintypes.LPARAM)
    _user32.EnumWindows.restype = wintypes.BOOL

    _user32.IsWindow.argtypes = (wintypes.HWND,)
    _user32.IsWindow.restype = wintypes.BOOL

    _user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    _user32.IsWindowVisible.restype = wintypes.BOOL

    _user32.IsIconic.argtypes = (wintypes.HWND,)
    _user32.IsIconic.restype = wintypes.BOOL

    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND

    _user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    _user32.GetWindowTextLengthW.restype = ctypes.c_int

    _user32.GetWindowTextW.argtypes = (wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int)
    _user32.GetWindowTextW.restype = ctypes.c_int

    _user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    _user32.GetWindow.restype = wintypes.HWND

    _user32.GetClassNameW.argtypes = (wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int)
    _user32.GetClassNameW.restype = ctypes.c_int

    _user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(_RECT))
    _user32.GetWindowRect.restype = wintypes.BOOL

    _user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(_RECT))
    _user32.GetClientRect.restype = wintypes.BOOL

    _user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(_POINT))
    _user32.ClientToScreen.restype = wintypes.BOOL

    _user32.GetCursorPos.argtypes = (ctypes.POINTER(_POINT),)
    _user32.GetCursorPos.restype = wintypes.BOOL

    _user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
    _user32.RegisterHotKey.restype = wintypes.BOOL

    _user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.UnregisterHotKey.restype = wintypes.BOOL

    _user32.GetMessageW.argtypes = (
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    )
    _user32.GetMessageW.restype = wintypes.BOOL

    _user32.PostThreadMessageW.argtypes = (
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    _user32.PostThreadMessageW.restype = wintypes.BOOL

    _user32.SetWindowPos.argtypes = (
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    )
    _user32.SetWindowPos.restype = wintypes.BOOL

    _user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    _user32.SetForegroundWindow.restype = wintypes.BOOL

    _user32.BringWindowToTop.argtypes = (wintypes.HWND,)
    _user32.BringWindowToTop.restype = wintypes.BOOL

    _user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.ShowWindow.restype = wintypes.BOOL

    _user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    _user32.AttachThreadInput.restype = wintypes.BOOL

    _get_window_long_ptr = getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW)
    _get_window_long_ptr.argtypes = (wintypes.HWND, ctypes.c_int)
    _get_window_long_ptr.restype = ctypes.c_ssize_t

    _set_window_long_ptr = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
    _set_window_long_ptr.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
    _set_window_long_ptr.restype = ctypes.c_ssize_t

    _user32.LoadImageW.argtypes = (
        wintypes.HINSTANCE,
        ctypes.c_wchar_p,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    )
    _user32.LoadImageW.restype = wintypes.HANDLE

    _user32.DestroyIcon.argtypes = (wintypes.HICON,)
    _user32.DestroyIcon.restype = wintypes.BOOL

    _user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _user32.SendMessageW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    _user32.SendMessageW.restype = ctypes.c_ssize_t

    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE

    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_wchar_p,
        ctypes.POINTER(wintypes.DWORD),
    )
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    _kernel32.GetCurrentThreadId.argtypes = ()
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    _kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, ctypes.c_wchar_p)
    _kernel32.CreateMutexW.restype = wintypes.HANDLE

    _kernel32.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
    _kernel32.SetThreadExecutionState.restype = wintypes.DWORD

    if _shell32 is not None:
        _shell32.SHQueryUserNotificationState.argtypes = (ctypes.POINTER(ctypes.c_int),)
        _shell32.SHQueryUserNotificationState.restype = ctypes.c_long

    _REAL_USER32 = _user32
else:
    _user32 = None
    _REAL_USER32 = None
    _kernel32 = None
    _shell32 = None


def set_dpi_awareness() -> None:
    """Enable per-monitor DPI awareness (v2) before initializing GUI windows."""
    if not IS_WINDOWS or _user32 is None:
        return
    try:
        _user32.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        _user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if _user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness.argtypes = (ctypes.c_int,)
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


def get_user_notification_state(shell32_backend: Any = None) -> Optional[int]:
    """Query Windows SHQueryUserNotificationState; returns QUNS_* int or None."""
    mod = shell32_backend if shell32_backend is not None else _shell32
    if mod is None:
        return None
    fn = getattr(mod, "SHQueryUserNotificationState", None)
    if not callable(fn):
        return None
    state = ctypes.c_int(0)
    try:
        hr = int(fn(ctypes.byref(state)))
        if hr == 0:
            return int(state.value)
    except Exception:
        pass
    return None


def is_fullscreen_app_busy(shell32_backend: Any = None) -> bool:
    """Return True if Windows reports QUNS_BUSY, D3D fullscreen, or presentation mode."""
    state = get_user_notification_state(shell32_backend=shell32_backend)
    return state in FULLSCREEN_BLOCK_STATES


class KeepAwakeController:
    """Per-thread SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) controller.

    Must be enabled and disabled on the SAME persistent thread (e.g. the Qt UI main thread)
    because SetThreadExecutionState state is scoped to the calling thread.
    Never sets ES_DISPLAY_REQUIRED.
    """

    def __init__(self, *, set_execution_state_fn: Any = None) -> None:
        self._set_state_fn = set_execution_state_fn
        self._active = False
        self._owner_thread_id: Optional[int] = None

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def owner_thread_id(self) -> Optional[int]:
        return self._owner_thread_id

    def _get_fn(self) -> Any:
        if self._set_state_fn is not None:
            return self._set_state_fn
        if IS_WINDOWS and _kernel32 is not None:
            return _kernel32.SetThreadExecutionState
        return None

    def enable(self) -> bool:
        """Prevent system sleep (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) on the current thread."""
        if self._active:
            return True
        fn = self._get_fn()
        if not callable(fn):
            return False
        try:
            prev = fn(wintypes.DWORD(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
            if prev:
                self._active = True
                self._owner_thread_id = threading.get_ident()
                return True
        except Exception:
            pass
        return False

    def disable(self) -> bool:
        """Clear keep-awake flag (ES_CONTINUOUS) on the current thread."""
        if not self._active:
            return True
        fn = self._get_fn()
        self._active = False
        self._owner_thread_id = None
        if not callable(fn):
            return False
        try:
            prev = fn(wintypes.DWORD(ES_CONTINUOUS))
            return bool(prev)
        except Exception:
            return False


DEFAULT_INSTANCE_MUTEX_NAME = "Local\\RobloxAntiAFK_SingleInstance_v2"


def build_instance_mutex_name(
    config_path: Optional[Path | str] = None,
    *,
    default_config_path: Optional[Path | str] = None,
) -> str:
    """Return the single-instance mutex name scoped to config_path.

    Preserves the exact default mutex name when config_path is omitted or resolves
    to the same normalized path as default_config_path; derives a deterministic
    SHA-256 suffix for any distinct custom profile path.
    """
    if config_path is None:
        return DEFAULT_INSTANCE_MUTEX_NAME

    norm_cfg = os.path.normcase(str(Path(config_path).resolve(strict=False)))
    if default_config_path is None:
        from app.config import get_default_config_path

        default_config_path = get_default_config_path()
    norm_default = os.path.normcase(str(Path(default_config_path).resolve(strict=False)))

    if norm_cfg == norm_default:
        return DEFAULT_INSTANCE_MUTEX_NAME

    digest = hashlib.sha256(norm_cfg.encode("utf-8")).hexdigest()[:16]
    return f"{DEFAULT_INSTANCE_MUTEX_NAME}_{digest}"


class SingleInstanceGuard:
    """Named Windows mutex preventing duplicate instances of the app."""

    def __init__(self, mutex_name: str = DEFAULT_INSTANCE_MUTEX_NAME) -> None:
        self._mutex_name = mutex_name
        self._handle: Optional[int] = None
        self.already_running = False

    @property
    def mutex_name(self) -> str:
        return self._mutex_name

    def acquire(self) -> bool:
        """Attempt to claim the mutex. Returns True if this is the primary instance."""
        if not IS_WINDOWS or _kernel32 is None:
            return True
        ctypes.set_last_error(0)
        handle = _kernel32.CreateMutexW(None, False, self._mutex_name)
        err = ctypes.get_last_error()
        if not handle:
            return True
        self._handle = int(handle)
        if err == ERROR_ALREADY_EXISTS:
            self.already_running = True
            self.release()
            return False
        return True

    def release(self) -> None:
        """Release the mutex handle cleanly."""
        if self._handle and _kernel32 is not None:
            try:
                _kernel32.CloseHandle(wintypes.HANDLE(self._handle))
            except Exception:
                pass
            self._handle = None


def get_window_title(hwnd: int) -> str:
    """Read the title text for a window handle."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return ""
    try:
        length = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
        return buf.value
    except Exception:
        return ""


def get_process_image_name_from_handle(handle: int) -> str:
    """Return executable basename (e.g. RobloxPlayerBeta.exe) for an open process handle."""
    if not IS_WINDOWS or _kernel32 is None or not handle:
        return ""
    try:
        buf_size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_size.value)
        if _kernel32.QueryFullProcessImageNameW(
            wintypes.HANDLE(handle), 0, buf, ctypes.byref(buf_size)
        ):
            return os.path.basename(buf.value)
        return ""
    except Exception:
        return ""


def get_process_name_by_pid(pid: int) -> str:
    """Return executable basename (e.g. RobloxPlayerBeta.exe) for a PID."""
    if not IS_WINDOWS or _kernel32 is None or pid <= 0:
        return ""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid))
    if not handle:
        return ""
    try:
        return get_process_image_name_from_handle(int(handle))
    finally:
        try:
            _kernel32.CloseHandle(handle)
        except Exception:
            pass


def get_window_process_name(hwnd: int) -> str:
    """Resolve the process image filename for a window handle."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return ""
    pid = wintypes.DWORD(0)
    try:
        _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    except Exception:
        return ""
    if pid.value == 0:
        return ""
    return get_process_name_by_pid(int(pid.value))


def get_window_class_name(hwnd: int) -> str:
    """Return the Win32 class name for hwnd, or empty string if unavailable."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        length = _user32.GetClassNameW(wintypes.HWND(hwnd), buf, len(buf))
        if isinstance(length, int) and length > 0:
            return buf.value.strip()
        return ""
    except Exception:
        return ""


def get_window_owner(hwnd: int) -> int:
    """Return the owner HWND (GW_OWNER) for hwnd, or 0 if unowned/unavailable."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return 0
    try:
        owner = _user32.GetWindow(wintypes.HWND(hwnd), GW_OWNER)
        if owner is None:
            return 0
        if isinstance(owner, int):
            return owner
        val = getattr(owner, "value", None)
        return val if isinstance(val, int) else 0
    except Exception:
        return 0


def get_window_ex_style(hwnd: int) -> int:
    """Return Win32 GWL_EXSTYLE flags for hwnd, or 0 if unavailable."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return 0
    fn = _get_window_long_ptr
    if _user32 is not _REAL_USER32:
        fn = getattr(_user32, "GetWindowLongPtrW", None) or getattr(_user32, "GetWindowLongW", None)
    if not callable(fn):
        return 0
    try:
        val = fn(wintypes.HWND(hwnd), GWL_EXSTYLE)
        return val if isinstance(val, int) else 0
    except Exception:
        return 0


def get_window_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """Return the window's screen bounding rect (left, top, right, bottom), or None."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return None
    try:
        rect = _RECT()
        ok = _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
        if not isinstance(ok, (bool, int)) or not ok:
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def _is_window_iconic(hwnd: int) -> bool:
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return False
    try:
        res = _user32.IsIconic(wintypes.HWND(hwnd))
        return bool(res) if isinstance(res, (bool, int)) else False
    except Exception:
        return False


def _is_app_top_level_window(hwnd: int) -> bool:
    """Return True if hwnd is a genuine top-level app window (not an IME/tool/owned/tiny helper)."""
    if not hwnd:
        return False
    if get_window_owner(hwnd) != 0:
        return False
    if get_window_ex_style(hwnd) & WS_EX_TOOLWINDOW:
        return False
    cls = get_window_class_name(hwnd).lower()
    if cls and cls in _SYSTEM_HELPER_CLASSES:
        return False
    rect = get_window_rect(hwnd)
    if rect is not None and not _is_window_iconic(hwnd):
        width = rect[2] - rect[0]
        height = rect[3] - rect[1]
        if width < _MIN_APP_WINDOW_WIDTH or height < _MIN_APP_WINDOW_HEIGHT:
            return False
    return True


def enum_visible_windows() -> list[WindowInfo]:
    """Enumerate visible top-level windows as WindowInfo(hwnd, title, process_name)."""
    if not IS_WINDOWS or _user32 is None:
        return []
    windows: list[WindowInfo] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            title = get_window_title(hwnd).strip()
            if not title:
                return True
            cls = get_window_class_name(hwnd).lower()
            if cls and cls in _SYSTEM_HELPER_CLASSES:
                return True
            rect = get_window_rect(hwnd)
            if rect is not None and not _is_window_iconic(hwnd):
                if (rect[2] - rect[0]) <= 0 or (rect[3] - rect[1]) <= 0:
                    return True
            proc_name = get_window_process_name(hwnd)
            windows.append(WindowInfo(hwnd=int(hwnd), title=title, process_name=proc_name))
        except Exception:
            pass
        return True

    cb = WNDENUMPROC(_callback)
    try:
        _user32.EnumWindows(cb, 0)
    except Exception:
        return []

    # Sort Roblox windows first, then alphabetically by process/title
    windows.sort(
        key=lambda w: (
            0 if "roblox" in w.process_name.lower() or "roblox" in w.title.lower() else 1,
            w.process_name.lower(),
            w.title.lower(),
        )
    )
    return windows


def find_hidden_target_windows(
    target_mode: str,
    target_process: str = "RobloxPlayerBeta.exe",
    target_title: str = "Roblox",
) -> list[WindowInfo]:
    """Enumerate hidden top-level app windows matching target criteria (excluding IME/tool/tiny helpers)."""
    if not IS_WINDOWS or _user32 is None:
        return []
    matches: list[WindowInfo] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        try:
            if _user32.IsWindowVisible(hwnd):
                return True
            title = get_window_title(hwnd).strip()
            if not title:
                return True
            if not _is_app_top_level_window(int(hwnd)):
                return True
            proc_name = get_window_process_name(hwnd)
            info = WindowInfo(hwnd=int(hwnd), title=title, process_name=proc_name)
            if matches_target_window(info, target_mode, target_process, target_title):
                matches.append(info)
        except Exception:
            pass
        return True

    cb = WNDENUMPROC(_callback)
    try:
        _user32.EnumWindows(cb, 0)
    except Exception:
        return []
    return matches


def get_foreground_window_info() -> Optional[WindowInfo]:
    """Return WindowInfo for the currently focused foreground window."""
    if not IS_WINDOWS or _user32 is None:
        return None
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return None
        hwnd_int = int(hwnd)
        return WindowInfo(
            hwnd=hwnd_int,
            title=get_window_title(hwnd_int),
            process_name=get_window_process_name(hwnd_int),
        )
    except Exception:
        return None


def matches_target_window(
    info: Optional[WindowInfo],
    target_mode: str,
    target_process: str = "",
    target_title: str = "",
) -> bool:
    """Evaluate whether a WindowInfo matches process name and/or window title substring."""
    if info is None:
        return False
    proc_target = target_process.strip().lower()
    title_target = target_title.strip().lower()

    if target_mode == "process":
        if not proc_target:
            return False
        return info.process_name.strip().lower() == proc_target
    if target_mode == "title":
        if not title_target:
            return False
        return title_target in info.title.strip().lower()
    if target_mode == "both":
        proc_ok = bool(proc_target) and info.process_name.strip().lower() == proc_target
        title_ok = bool(title_target) and title_target in info.title.strip().lower()
        return proc_ok and title_ok
    return False


def is_target_focused(
    target_mode: str,
    target_process: str = "",
    target_title: str = "",
) -> tuple[bool, Optional[WindowInfo]]:
    """Check if the current foreground window matches the configured target."""
    fg = get_foreground_window_info()
    return matches_target_window(fg, target_mode, target_process, target_title), fg


def _target_window_rank(win: WindowInfo) -> tuple[int, int, int, int, str]:
    """Rank matching candidates so the main game window beats IME/tool/helper windows."""
    is_app = _is_app_top_level_window(win.hwnd)
    title_low = win.title.strip().lower()
    rect = get_window_rect(win.hwnd)
    area = 0
    if rect is not None:
        area = max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])
    return (
        0 if is_app else 1,
        0 if title_low == "roblox" else 1,
        0 if "roblox" in title_low else 1,
        -area,
        title_low,
    )


def find_target_window(
    target_mode: str,
    target_process: str = "",
    target_title: str = "",
) -> Optional[WindowInfo]:
    """Find the best visible top-level window matching the configured target."""
    candidates = [
        win
        for win in enum_visible_windows()
        if matches_target_window(win, target_mode, target_process, target_title)
    ]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    return min(candidates, key=_target_window_rank)


def get_foreground_hwnd() -> Optional[int]:
    """Return raw HWND of the active foreground window, or None."""
    if not IS_WINDOWS or _user32 is None:
        return None
    try:
        hwnd = _user32.GetForegroundWindow()
        return int(hwnd) if hwnd else None
    except Exception:
        return None


def focus_window(hwnd: int) -> bool:
    """Attempt to bring hwnd to the foreground cleanly; returns False if Windows blocks it."""
    if not IS_WINDOWS or _user32 is None or _kernel32 is None or not hwnd:
        return False
    try:
        hwnd_w = wintypes.HWND(hwnd)
        if not _user32.IsWindow(hwnd_w):
            return False
        if _user32.IsIconic(hwnd_w):
            _user32.ShowWindow(hwnd_w, SW_RESTORE)

        if _user32.SetForegroundWindow(hwnd_w):
            if int(_user32.GetForegroundWindow() or 0) == int(hwnd):
                return True

        # Safe AttachThreadInput fallback when foreground lock prevents direct SetForegroundWindow
        fg = _user32.GetForegroundWindow()
        cur_tid = int(_kernel32.GetCurrentThreadId())
        fg_tid = int(_user32.GetWindowThreadProcessId(fg, None)) if fg else 0
        target_tid = int(_user32.GetWindowThreadProcessId(hwnd_w, None))

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                attached_target = bool(_user32.AttachThreadInput(cur_tid, target_tid, True))
            _user32.BringWindowToTop(hwnd_w)
            _user32.SetForegroundWindow(hwnd_w)
        finally:
            if attached_target:
                _user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                _user32.AttachThreadInput(cur_tid, fg_tid, False)

        return int(_user32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


def set_window_topmost(hwnd: int, topmost: bool) -> bool:
    """Toggle HWND_TOPMOST in-place without recreating the HWND or breaking Acrylic blur."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return False
    try:
        insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        return bool(_user32.SetWindowPos(wintypes.HWND(hwnd), insert_after, 0, 0, 0, 0, flags))
    except Exception:
        return False


def apply_no_activate_style(hwnd: int, topmost: bool = True) -> bool:
    """Apply WS_EX_NOACTIVATE (+ optional WS_EX_TOPMOST) to a floating overlay window."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return False
    try:
        hwnd_w = wintypes.HWND(hwnd)
        ex_style = int(_get_window_long_ptr(hwnd_w, GWL_EXSTYLE))
        ex_style |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        if topmost:
            ex_style |= WS_EX_TOPMOST
        _set_window_long_ptr(hwnd_w, GWL_EXSTYLE, ex_style)
        insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
        _user32.SetWindowPos(
            hwnd_w,
            insert_after,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


class WindowIconHandles:
    """Loads and owns small/big Win32 HICON handles for WM_SETICON across window lifetime.

    Handles remain alive until destroy() is explicitly called on app shutdown so Windows
    Task Manager and DWM always read valid ICON_SMALL (0) and ICON_BIG (1) icons.
    """

    def __init__(self, icon_path: Optional[str | os.PathLike[str]] = None, *, user32_backend=None) -> None:
        self._u32 = user32_backend if user32_backend is not None else _user32
        self._hicon_small: Optional[int] = None
        self._hicon_big: Optional[int] = None
        self._destroyed = False
        if icon_path is not None:
            self.load(icon_path)

    @property
    def loaded(self) -> bool:
        return bool(self._hicon_small or self._hicon_big)

    def load(self, icon_path: str | os.PathLike[str]) -> bool:
        """Load small and big HICON handles from an .ico file."""
        if self._u32 is None or self._destroyed:
            return False
        path_str = os.fspath(icon_path)
        if not path_str.lower().endswith(".ico") or not os.path.isfile(path_str):
            return False
        try:
            sm_w = max(16, int(self._u32.GetSystemMetrics(SM_CXSMICON)))
            sm_h = max(16, int(self._u32.GetSystemMetrics(SM_CYSMICON)))
            lg_w = max(32, int(self._u32.GetSystemMetrics(SM_CXICON)))
            lg_h = max(32, int(self._u32.GetSystemMetrics(SM_CYICON)))

            h_small = self._u32.LoadImageW(None, path_str, IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE)
            h_big = self._u32.LoadImageW(None, path_str, IMAGE_ICON, lg_w, lg_h, LR_LOADFROMFILE)
            old_small, old_big = self._hicon_small, self._hicon_big
            self._hicon_small = int(h_small) if h_small else None
            self._hicon_big = int(h_big) if h_big else None
            for old_h in (old_small, old_big):
                if old_h:
                    try:
                        self._u32.DestroyIcon(wintypes.HICON(old_h))
                    except Exception:
                        pass
            return self.loaded
        except Exception:
            return False

    def apply_to_hwnd(self, hwnd: int) -> bool:
        """Apply WM_SETICON (ICON_SMALL=0 and ICON_BIG=1) to a top-level HWND."""
        if self._u32 is None or self._destroyed or not hwnd or not self.loaded:
            return False
        applied = False
        try:
            hwnd_w = wintypes.HWND(int(hwnd))
            if self._hicon_small:
                self._u32.SendMessageW(hwnd_w, WM_SETICON, ICON_SMALL, self._hicon_small)
                applied = True
            if self._hicon_big:
                self._u32.SendMessageW(hwnd_w, WM_SETICON, ICON_BIG, self._hicon_big)
                applied = True
        except Exception:
            return False
        return applied

    def destroy(self) -> None:
        """Destroy owned HICON handles once the windows are closing."""
        if self._destroyed:
            return
        self._destroyed = True
        small, big = self._hicon_small, self._hicon_big
        self._hicon_small = None
        self._hicon_big = None
        if self._u32 is None:
            return
        for h in (small, big):
            if h:
                try:
                    self._u32.DestroyIcon(wintypes.HICON(h))
                except Exception:
                    pass


def get_client_rect_screen(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """Return the window's client area in screen coordinates (left, top, right, bottom)."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return None
    try:
        hwnd_w = wintypes.HWND(hwnd)
        if not _user32.IsWindow(hwnd_w) or _user32.IsIconic(hwnd_w):
            return None
        rect = _RECT()
        if not _user32.GetClientRect(hwnd_w, ctypes.byref(rect)):
            return None
        tl = _POINT(rect.left, rect.top)
        br = _POINT(rect.right, rect.bottom)
        if not _user32.ClientToScreen(hwnd_w, ctypes.byref(tl)):
            return None
        if not _user32.ClientToScreen(hwnd_w, ctypes.byref(br)):
            return None
        if br.x <= tl.x or br.y <= tl.y:
            return None
        return (int(tl.x), int(tl.y), int(br.x), int(br.y))
    except Exception:
        return None


def get_cursor_pos() -> Optional[tuple[int, int]]:
    """Return current screen cursor position (x, y)."""
    if not IS_WINDOWS or _user32 is None:
        return None
    pt = _POINT()
    try:
        if _user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        pass
    return None


def is_cursor_in_client_rect(hwnd: int) -> bool:
    """Return True iff the cursor is strictly inside the window's client rect."""
    rect = get_client_rect_screen(hwnd)
    pos = get_cursor_pos()
    if rect is None or pos is None:
        return False
    left, top, right, bottom = rect
    x, y = pos
    return left <= x < right and top <= y < bottom


def client_relative_to_screen(hwnd: int, rel_x: int, rel_y: int) -> Optional[tuple[int, int]]:
    """Convert a client-relative point to screen coordinates if it lies inside the client rect."""
    rect = get_client_rect_screen(hwnd)
    if rect is None:
        return None
    left, top, right, bottom = rect
    sx = left + int(rel_x)
    sy = top + int(rel_y)
    if left <= sx < right and top <= sy < bottom:
        return (sx, sy)
    return None


def screen_to_client_relative(hwnd: int, screen_x: int, screen_y: int) -> Optional[tuple[int, int]]:
    """Convert a screen point to client-relative (x, y) if it lies inside the client rect."""
    rect = get_client_rect_screen(hwnd)
    if rect is None:
        return None
    left, top, right, bottom = rect
    if left <= screen_x < right and top <= screen_y < bottom:
        return (int(screen_x - left), int(screen_y - top))
    return None


def parse_hotkey(hotkey_str: str) -> Optional[tuple[int, int]]:
    """Parse a hotkey string (e.g. 'F8', 'Ctrl+Shift+F9') into (modifiers, vk_code)."""
    if not isinstance(hotkey_str, str):
        return None
    cleaned = hotkey_str.strip()
    if not cleaned:
        return None

    parts = [p.strip().lower() for p in cleaned.split("+") if p.strip()]
    if not parts:
        return None

    modifiers = 0
    key_token: Optional[str] = None
    for part in parts:
        if part in _MODIFIER_MAP:
            modifiers |= _MODIFIER_MAP[part]
        elif key_token is None:
            key_token = part
        else:
            # Multiple non-modifier keys are invalid
            return None

    if key_token is None:
        return None

    vk: Optional[int] = None
    if key_token in _SPECIAL_VK_MAP:
        vk = _SPECIAL_VK_MAP[key_token]
    elif len(key_token) == 1 and key_token.isalnum():
        vk = ord(key_token.upper())

    if vk is None:
        return None

    return (modifiers | MOD_NOREPEAT, vk)


def is_valid_hotkey(hotkey_str: str) -> bool:
    """Return True if hotkey_str can be registered with Win32 RegisterHotKey."""
    return parse_hotkey(hotkey_str) is not None


class GlobalHotkeyManager:
    """Dedicated message-loop thread managing a single native Win32 global hotkey."""

    HOTKEY_ID = 0x41AF

    def __init__(
        self,
        on_trigger: Callable[[], None],
        *,
        user32_backend: Any = None,
        kernel32_backend: Any = None,
        get_last_error_fn: Any = None,
    ) -> None:
        self._on_trigger = on_trigger
        self._u32 = user32_backend if user32_backend is not None else _user32
        self._k32 = kernel32_backend if kernel32_backend is not None else _kernel32
        self._get_last_error = get_last_error_fn or ctypes.get_last_error
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._active_hotkey: str = ""

    @property
    def active_hotkey(self) -> str:
        return self._active_hotkey

    def _start_hotkey_thread(self, cleaned: str, modifiers: int, vk: int) -> tuple[bool, int]:
        """Spawn dedicated message loop and register (modifiers, vk). Caller must hold no active thread."""
        u32 = self._u32
        k32 = self._k32
        ready_event = threading.Event()
        result_box: dict[str, object] = {"ok": False, "error": 0, "tid": None}

        def _loop() -> None:
            tid = int(k32.GetCurrentThreadId())
            result_box["tid"] = tid
            ctypes.set_last_error(0)
            ok = bool(u32.RegisterHotKey(None, self.HOTKEY_ID, modifiers, vk))
            if not ok:
                result_box["ok"] = False
                result_box["error"] = int(self._get_last_error())
                ready_event.set()
                return

            result_box["ok"] = True
            ready_event.set()
            msg = wintypes.MSG()
            try:
                while True:
                    ret = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret <= 0:
                        break
                    if msg.message == WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                        try:
                            self._on_trigger()
                        except Exception:
                            pass
            finally:
                try:
                    u32.UnregisterHotKey(None, self.HOTKEY_ID)
                except Exception:
                    pass

        with self._lock:
            thread = threading.Thread(target=_loop, name="AntiAFK-Hotkey", daemon=True)
            thread.start()
            ready_event.wait(timeout=2.0)

            if not result_box["ok"]:
                thread.join(timeout=1.0)
                return False, int(result_box["error"])  # type: ignore[arg-type]

            self._thread = thread
            self._thread_id = int(result_box["tid"])  # type: ignore[arg-type]
            self._active_hotkey = cleaned
            return True, 0

    def register(self, hotkey_str: str) -> tuple[bool, str]:
        """Atomically register (or replace) the active global hotkey. Empty string unregisters."""
        cleaned = hotkey_str.strip()
        if not cleaned:
            self.unregister()
            return True, "Global hotkey disabled."

        # Validate BEFORE unregistering any currently working hotkey
        parsed = parse_hotkey(cleaned)
        if parsed is None:
            return False, f"Invalid hotkey '{cleaned}'."

        if (not IS_WINDOWS and self._u32 is _user32) or self._u32 is None or self._k32 is None:
            self._active_hotkey = cleaned
            return False, "Global hotkeys are only supported on Windows."

        prev_hotkey = self._active_hotkey
        self.unregister()

        modifiers, vk = parsed
        ok, err_code = self._start_hotkey_thread(cleaned, modifiers, vk)
        if ok:
            return True, f"Global hotkey '{cleaned}' active."

        # Roll back to previous working hotkey if replacement failed
        restored_note = ""
        if prev_hotkey and prev_hotkey.lower() != cleaned.lower():
            prev_parsed = parse_hotkey(prev_hotkey)
            if prev_parsed is not None:
                prev_ok, _ = self._start_hotkey_thread(prev_hotkey, prev_parsed[0], prev_parsed[1])
                if prev_ok:
                    restored_note = f" Kept '{prev_hotkey}'."

        return (
            False,
            f"Could not register '{cleaned}' (already in use or blocked, code {err_code}).{restored_note}",
        )

    def unregister(self) -> None:
        """Stop the hotkey message loop and unregister the hotkey."""
        with self._lock:
            thread = self._thread
            tid = self._thread_id
            self._thread = None
            self._thread_id = None
            self._active_hotkey = ""

        if tid and self._u32 is not None:
            try:
                self._u32.PostThreadMessageW(wintypes.DWORD(tid), WM_QUIT, 0, 0)
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
