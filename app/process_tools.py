"""Win32 ctypes process tools for single-target Roblox monitoring, RAM clean, CPU cap, and user-safe idle."""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import sys
import threading
from typing import Any, Callable, Optional
import uuid
import weakref

from app import win32_utils

IS_WINDOWS = sys.platform == "win32"

PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010

ERROR_ACCESS_DENIED = 5

JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 0x1
JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x4
JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS = 15
STILL_ACTIVE = 259
ERROR_INVALID_PARAMETER = 87

SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


class _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("ControlFlags", wintypes.DWORD),
        ("CpuRate", wintypes.DWORD),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


if IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _psapi = ctypes.WinDLL("psapi", use_last_error=True)
    except Exception:
        _psapi = None

    _user32.GetLastInputInfo.argtypes = (ctypes.POINTER(_LASTINPUTINFO),)
    _user32.GetLastInputInfo.restype = wintypes.BOOL

    _user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.ShowWindow.restype = wintypes.BOOL

    _user32.IsWindow.argtypes = (wintypes.HWND,)
    _user32.IsWindow.restype = wintypes.BOOL

    _user32.IsIconic.argtypes = (wintypes.HWND,)
    _user32.IsIconic.restype = wintypes.BOOL

    _kernel32.GetTickCount.argtypes = ()
    _kernel32.GetTickCount.restype = wintypes.DWORD

    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE

    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, ctypes.c_wchar_p)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE

    _kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL

    _kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _kernel32.QueryInformationJobObject.restype = wintypes.BOOL

    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL

    _kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL

    _kernel32.GetProcessTimes.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
    )
    _kernel32.GetProcessTimes.restype = wintypes.BOOL

    _kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    )
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    _k32_empty_ws = getattr(_kernel32, "K32EmptyWorkingSet", None)
    if _k32_empty_ws is not None:
        _k32_empty_ws.argtypes = (wintypes.HANDLE,)
        _k32_empty_ws.restype = wintypes.BOOL

    _k32_get_mem = getattr(_kernel32, "K32GetProcessMemoryInfo", None)
    if _k32_get_mem is not None:
        _k32_get_mem.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        )
        _k32_get_mem.restype = wintypes.BOOL

    if _psapi is not None:
        _psapi.EmptyWorkingSet.argtypes = (wintypes.HANDLE,)
        _psapi.EmptyWorkingSet.restype = wintypes.BOOL
        _psapi.GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        )
        _psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
else:
    _user32 = None
    _kernel32 = None
    _psapi = None
    _k32_empty_ws = None
    _k32_get_mem = None


@dataclass(frozen=True)
class TargetProcessInfo:
    """Single target Roblox window + process metadata."""

    hwnd: int
    pid: int
    title: str
    process_name: str
    working_set_mb: float


@dataclass(frozen=True)
class RamCleanResult:
    """Result of trimming a target process working set."""

    ok: bool
    pid: int
    before_mb: float
    after_mb: float
    reclaimed_mb: float
    message: str


@dataclass(frozen=True)
class CpuLimitResult:
    """Result of applying or clearing a Win32 Job Object CPU hard cap."""

    ok: bool
    pid: int
    percent: int
    cpu_rate: int
    message: str


def get_window_pid(hwnd: int) -> int:
    """Resolve PID owning a window handle."""
    if not IS_WINDOWS or _user32 is None or not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    try:
        _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def get_process_working_set_mb(pid: int) -> Optional[float]:
    """Read current working set memory (MB) for a process PID."""
    if not IS_WINDOWS or _kernel32 is None or pid <= 0:
        return None
    handle = _kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, wintypes.DWORD(pid)
    )
    if not handle:
        handle = _kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid)
        )
    if not handle:
        return None
    try:
        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        ok = False
        if _k32_get_mem is not None:
            ok = bool(_k32_get_mem(handle, ctypes.byref(counters), counters.cb))
        if not ok and _psapi is not None:
            ok = bool(_psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb))
        if not ok:
            return None
        return round(float(counters.WorkingSetSize) / (1024.0 * 1024.0), 1)
    except Exception:
        return None
    finally:
        try:
            _kernel32.CloseHandle(handle)
        except Exception:
            pass


def get_target_process_info(
    target_mode: str,
    target_process: str = "RobloxPlayerBeta.exe",
    target_title: str = "Roblox",
    hidden_hwnd: Optional[int] = None,
) -> Optional[TargetProcessInfo]:
    """Find the single matching target window/PID and read its current working_set_mb."""
    win = win32_utils.find_target_window(target_mode, target_process, target_title)
    if win is None and hidden_hwnd and IS_WINDOWS and _user32 is not None:
        if _user32.IsWindow(wintypes.HWND(hidden_hwnd)):
            win = win32_utils.WindowInfo(
                hwnd=hidden_hwnd,
                title=win32_utils.get_window_title(hidden_hwnd),
                process_name=win32_utils.get_window_process_name(hidden_hwnd),
            )
    if win is None:
        return None

    pid = get_window_pid(win.hwnd)
    if pid <= 0:
        return None
    mem_mb = get_process_working_set_mb(pid)
    return TargetProcessInfo(
        hwnd=win.hwnd,
        pid=pid,
        title=win.title,
        process_name=win.process_name,
        working_set_mb=mem_mb if mem_mb is not None else 0.0,
    )


# ----------------------------------------------------------------------
# User-Safe Idle Detection (GetLastInputInfo ignoring synthetic ticks)
# ----------------------------------------------------------------------
def get_last_input_tick() -> Optional[int]:
    """Return Win32 GetLastInputInfo dwTime tick (ms), or None if unavailable."""
    if not IS_WINDOWS or _user32 is None:
        return None
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    try:
        if _user32.GetLastInputInfo(ctypes.byref(info)):
            return int(info.dwTime)
    except Exception:
        pass
    return None


def get_tick_count_ms() -> int:
    """Return 32-bit Windows tick count in milliseconds."""
    if not IS_WINDOWS or _kernel32 is None:
        return 0
    try:
        return int(_kernel32.GetTickCount())
    except Exception:
        return 0


def _tick_diff_ms(later: int, earlier: int) -> int:
    """32-bit wrap-safe elapsed time (ms); treats negative clock skew (> 0x80000000) as 0."""
    diff = (int(later) - int(earlier)) & 0xFFFFFFFF
    if diff > 0x80000000:
        return 0
    return diff


def _signed_tick_delta_ms(later: int, earlier: int) -> int:
    """Signed 32-bit wrap-safe tick difference (ms) in [-2^31, 2^31 - 1]."""
    diff = (int(later) - int(earlier)) & 0xFFFFFFFF
    if diff > 0x80000000:
        return diff - 0x100000000
    return diff


class UserSafeTracker:
    """Tracks real user idle time while ignoring synthetic SendInput ticks."""

    def __init__(
        self,
        *,
        get_last_input: Callable[[], Optional[int]] = get_last_input_tick,
        get_now_tick: Callable[[], int] = get_tick_count_ms,
        synthetic_grace_ms: int = 450,
    ) -> None:
        self._get_last_input = get_last_input
        self._get_now_tick = get_now_tick
        self._synthetic_grace_ms = max(50, int(synthetic_grace_ms))
        self._lock = threading.Lock()
        self._last_synthetic_tick: Optional[int] = None
        self._last_real_user_tick: Optional[int] = None

    @property
    def last_synthetic_tick(self) -> Optional[int]:
        with self._lock:
            return self._last_synthetic_tick

    def mark_synthetic_input(self, tick_ms: Optional[int] = None) -> int:
        """Record that our engine just emitted synthetic SendInput."""
        now = int(tick_ms) if tick_ms is not None else self._get_now_tick()
        with self._lock:
            self._last_synthetic_tick = now
        return now

    def is_user_active(self, idle_threshold_sec: float) -> tuple[bool, float]:
        """Return (is_active, real_idle_seconds) ignoring our own synthetic input ticks."""
        last_input = self._get_last_input()
        now = self._get_now_tick()
        if last_input is None:
            return False, float(idle_threshold_sec)

        with self._lock:
            synth = self._last_synthetic_tick
            is_synthetic_echo = False
            if synth is not None:
                # Check if last_input falls right around our synthetic SendInput window
                delta = _signed_tick_delta_ms(last_input, synth)
                if -50 <= delta <= self._synthetic_grace_ms:
                    is_synthetic_echo = True

            if not is_synthetic_echo:
                self._last_real_user_tick = last_input

            ref_tick = self._last_real_user_tick

        if ref_tick is None:
            # Only synthetic ticks observed so far -> treat user as idle
            return False, float(idle_threshold_sec)

        idle_ms = _tick_diff_ms(now, ref_tick)
        idle_sec = idle_ms / 1000.0
        return idle_sec < float(idle_threshold_sec), idle_sec


# ----------------------------------------------------------------------
# RAM Cleaner (EmptyWorkingSet / K32EmptyWorkingSet)
# ----------------------------------------------------------------------
def trim_process_working_set(
    pid: int,
    *,
    expected_process_name: Optional[str] = None,
    get_handle_process_name_fn: Optional[Callable[[Any], str]] = None,
    open_process_fn: Any = None,
    empty_ws_fn: Any = None,
    close_handle_fn: Any = None,
    get_last_error_fn: Any = None,
    mem_reader: Callable[[int], Optional[float]] = get_process_working_set_mb,
) -> RamCleanResult:
    """Trim a process working set via K32EmptyWorkingSet / psapi.EmptyWorkingSet."""
    if pid <= 0:
        return RamCleanResult(False, pid, 0.0, 0.0, 0.0, "Invalid target PID.")

    before_mb = mem_reader(pid) or 0.0

    if open_process_fn is None:
        if not IS_WINDOWS or _kernel32 is None:
            return RamCleanResult(
                False, pid, before_mb, before_mb, 0.0, "RAM Cleaner requires Windows."
            )
        open_process_fn = _kernel32.OpenProcess
        close_handle_fn = _kernel32.CloseHandle
        get_last_error_fn = ctypes.get_last_error
        empty_ws_fn = _k32_empty_ws or (_psapi.EmptyWorkingSet if _psapi is not None else None)
        if get_handle_process_name_fn is None:
            get_handle_process_name_fn = lambda h: win32_utils.get_process_image_name_from_handle(int(h))

    if empty_ws_fn is None:
        return RamCleanResult(
            False, pid, before_mb, before_mb, 0.0, "EmptyWorkingSet API unavailable."
        )

    ctypes.set_last_error(0)
    handle = open_process_fn(
        PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid)
    )
    if not handle:
        err = int(get_last_error_fn()) if callable(get_last_error_fn) else 0
        if err == ERROR_ACCESS_DENIED:
            return RamCleanResult(
                False,
                pid,
                before_mb,
                before_mb,
                0.0,
                "AccessDenied trimming working set (run as Administrator if target is elevated).",
            )
        return RamCleanResult(
            False, pid, before_mb, before_mb, 0.0, f"Could not open PID {pid} (code {err})."
        )

    try:
        # Verify executable image name on the opened handle before trimming (guards against PID reuse)
        if expected_process_name:
            exp_clean = expected_process_name.strip().lower()
            if exp_clean and callable(get_handle_process_name_fn):
                actual_name = (get_handle_process_name_fn(handle) or "").strip()
                if not actual_name or actual_name.lower() != exp_clean:
                    return RamCleanResult(
                        False,
                        pid,
                        before_mb,
                        before_mb,
                        0.0,
                        f"Skipped RAM trim: PID {pid} is '{actual_name or 'unknown'}', expected '{expected_process_name}'.",
                    )

        ctypes.set_last_error(0)
        ok = bool(empty_ws_fn(handle))
        if not ok:
            err = int(get_last_error_fn()) if callable(get_last_error_fn) else 0
            if err == ERROR_ACCESS_DENIED:
                return RamCleanResult(
                    False,
                    pid,
                    before_mb,
                    before_mb,
                    0.0,
                    "AccessDenied by EmptyWorkingSet.",
                )
            return RamCleanResult(
                False, pid, before_mb, before_mb, 0.0, f"EmptyWorkingSet failed (code {err})."
            )
    finally:
        if callable(close_handle_fn):
            try:
                close_handle_fn(handle)
            except Exception:
                pass

    after_mb = mem_reader(pid)
    if after_mb is None:
        after_mb = before_mb
    reclaimed = round(max(0.0, before_mb - after_mb), 1)
    return RamCleanResult(
        ok=True,
        pid=pid,
        before_mb=round(before_mb, 1),
        after_mb=round(after_mb, 1),
        reclaimed_mb=reclaimed,
        message=f"Trimmed PID {pid}: {before_mb:.1f} MB → {after_mb:.1f} MB (reclaimed {reclaimed:.1f} MB).",
    )


# ----------------------------------------------------------------------
# CPU Limiter (Best-Effort Win32 Job Object Hard Cap)
# ----------------------------------------------------------------------
def compute_job_cpu_rate(percent: int) -> int:
    """Validate and convert percentage (1..100) to Win32 CpuRate units (100..10000)."""
    if isinstance(percent, bool) or not isinstance(percent, int):
        raise ValueError("CPU limit percent must be an integer.")
    if percent < 1 or percent > 100:
        raise ValueError("CPU limit percent must be between 1 and 100.")
    return max(1, min(100, percent)) * 100


class CpuLimiter:
    """Manages a single reusable Win32 Job Object CPU hard cap for one target PID.

    - Keeps one Job Object handle alive per bound PID so toggling presets (e.g.
      20% -> 50% -> Off -> 35%) updates the SAME job rather than creating nested jobs.
    - Never sets JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (exiting never terminates Roblox).
    - Never passes CpuRate = 0 while ENABLE/HARD_CAP flags are set.
    - Always resets & verifies CPU rate control via SetInformationJobObject +
      QueryInformationJobObject before releasing/closing the handle.
    """

    def __init__(
        self,
        *,
        kernel32_backend: Any = None,
        get_last_error_fn: Any = None,
        pid_alive_fn: Optional[Callable[[int], bool]] = None,
        get_process_create_time_fn: Optional[Callable[[int], Optional[int]]] = None,
        get_handle_process_name_fn: Optional[Callable[[Any], str]] = None,
    ) -> None:
        self._k32 = kernel32_backend if kernel32_backend is not None else _kernel32
        self._get_last_error = get_last_error_fn or ctypes.get_last_error
        self._pid_alive_override = pid_alive_fn
        self._get_create_time_override = get_process_create_time_fn
        self._get_handle_name_override = get_handle_process_name_fn
        self._lock = threading.Lock()
        self._job_handle: Optional[int] = None
        self._bound_pid: Optional[int] = None
        self._bound_create_time: Optional[int] = None
        self._active_percent: int = 0

    @property
    def active_percent(self) -> int:
        with self._lock:
            return self._active_percent

    @property
    def active_pid(self) -> Optional[int]:
        with self._lock:
            return self._bound_pid if self._active_percent > 0 else None

    @property
    def bound_pid(self) -> Optional[int]:
        with self._lock:
            return self._bound_pid

    @property
    def job_handle(self) -> Optional[int]:
        with self._lock:
            return self._job_handle

    def _query_create_time_from_handle(self, proc_handle: Any) -> Optional[int]:
        if self._k32 is None or not proc_handle:
            return None
        fn = getattr(self._k32, "GetProcessTimes", None)
        if not callable(fn):
            return None
        ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        try:
            ok = bool(
                fn(
                    wintypes.HANDLE(int(proc_handle)),
                    ctypes.byref(ct),
                    ctypes.byref(et),
                    ctypes.byref(kt),
                    ctypes.byref(ut),
                )
            )
            if not ok:
                return None
            return (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
        except Exception:
            return None

    def _get_process_create_time(self, pid: int) -> Optional[int]:
        if pid <= 0:
            return None
        if self._get_create_time_override is not None:
            return self._get_create_time_override(pid)
        if self._k32 is None or not callable(getattr(self._k32, "GetProcessTimes", None)):
            return None
        proc = self._k32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid)
        )
        if not proc:
            return None
        try:
            return self._query_create_time_from_handle(proc)
        finally:
            try:
                self._k32.CloseHandle(proc)
            except Exception:
                pass

    def _get_handle_image_name(self, proc_handle: Any) -> str:
        if self._get_handle_name_override is not None:
            return self._get_handle_name_override(proc_handle) or ""
        if self._k32 is None or not proc_handle:
            return ""
        fn = getattr(self._k32, "QueryFullProcessImageNameW", None)
        if not callable(fn):
            return ""
        try:
            buf_size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(buf_size.value)
            if fn(wintypes.HANDLE(int(proc_handle)), 0, buf, ctypes.byref(buf_size)):
                return os.path.basename(buf.value)
        except Exception:
            pass
        return ""

    def _is_pid_alive(self, pid: int, expected_create_time: Optional[int] = None) -> bool:
        if pid <= 0:
            return False
        if self._pid_alive_override is not None:
            if not bool(self._pid_alive_override(pid)):
                return False
            if expected_create_time is not None:
                cur_ct = self._get_process_create_time(pid)
                if cur_ct is not None and cur_ct != expected_create_time:
                    return False
            return True
        if self._k32 is None:
            return False
        ctypes.set_last_error(0)
        proc = self._k32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid)
        )
        if not proc:
            err = int(self._get_last_error())
            # If access is denied, the PID still exists; do NOT drop the job handle prematurely.
            if err == ERROR_ACCESS_DENIED:
                return True
            return False
        try:
            exit_code = wintypes.DWORD(0)
            if not self._k32.GetExitCodeProcess(proc, ctypes.byref(exit_code)):
                return True
            if int(exit_code.value) != STILL_ACTIVE:
                return False
            if expected_create_time is not None:
                cur_ct = self._query_create_time_from_handle(proc)
                if cur_ct is not None and cur_ct != expected_create_time:
                    return False
            return True
        finally:
            try:
                self._k32.CloseHandle(proc)
            except Exception:
                pass

    def _query_rate_control(self, job: int) -> tuple[bool, int, int, int]:
        """Query current JobObjectCpuRateControlInformation; returns (ok, flags, cpu_rate, err)."""
        if self._k32 is None:
            return False, 0, 0, 0
        query_fn = getattr(self._k32, "QueryInformationJobObject", None)
        if not callable(query_fn):
            return False, 0, 0, 0
        q_info = _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION()
        ret_len = wintypes.DWORD(0)
        ctypes.set_last_error(0)
        ok = bool(
            query_fn(
                wintypes.HANDLE(job),
                JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS,
                ctypes.byref(q_info),
                ctypes.sizeof(q_info),
                ctypes.byref(ret_len),
            )
        )
        if not ok:
            return False, 0, 0, int(self._get_last_error())
        return True, int(q_info.ControlFlags), int(q_info.CpuRate), 0

    def _set_rate_control(self, job: int, control_flags: int, cpu_rate: int) -> tuple[bool, int]:
        """Invoke SetInformationJobObject(15) safely; never permits CpuRate==0 when enabled."""
        if (control_flags & JOB_OBJECT_CPU_RATE_CONTROL_ENABLE) and cpu_rate <= 0:
            raise ValueError("CpuRate must be >= 100 when CPU rate control is enabled.")
        info = _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(
            ControlFlags=int(control_flags),
            CpuRate=int(cpu_rate),
        )
        ctypes.set_last_error(0)
        ok = bool(
            self._k32.SetInformationJobObject(
                wintypes.HANDLE(job),
                JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )
        err = 0 if ok else int(self._get_last_error())
        return ok, err

    def _reset_job_rate_control(self, job: int) -> tuple[bool, int, str]:
        """Reset CPU rate control (ControlFlags=0 first, then verified 100% fallback; fail-closed on query error)."""
        q_err = 0
        # Attempt 1: disable CPU rate control cleanly (ControlFlags=0, CpuRate=0)
        ok_off, err_off = self._set_rate_control(job, 0, 0)
        if ok_off:
            q_ok, q_flags, _q_rate, q_err = self._query_rate_control(job)
            if q_ok and (q_flags & JOB_OBJECT_CPU_RATE_CONTROL_ENABLE) == 0:
                return True, 0, "disabled"

        # Attempt 2: fallback to 100% hard cap (ENABLE | HARD_CAP, CpuRate=10000)
        full_flags = JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP
        ok_full, err_full = self._set_rate_control(job, full_flags, 10000)
        if ok_full:
            q_ok, q_flags, q_rate, q_err2 = self._query_rate_control(job)
            if q_ok and (
                (q_flags & JOB_OBJECT_CPU_RATE_CONTROL_ENABLE) == 0 or q_rate == 10000
            ):
                return True, 0, "100% fallback"
            q_err = q_err2 or q_err

        err_code = err_full or err_off or q_err
        return False, err_code, f"Win32 code {err_code}"

    def _close_handle_unlocked(self) -> None:
        job = self._job_handle
        self._job_handle = None
        self._bound_pid = None
        self._bound_create_time = None
        self._active_percent = 0
        if job and self._k32 is not None:
            try:
                self._k32.CloseHandle(wintypes.HANDLE(job))
            except Exception:
                pass

    def reap_if_exited(self) -> bool:
        """Close the cached Job Object handle once its bound process has exited or PID was reused."""
        with self._lock:
            if self._job_handle is None or self._bound_pid is None:
                return False
            if self._is_pid_alive(self._bound_pid, self._bound_create_time):
                return False
            self._close_handle_unlocked()
            return True

    def clear(self, *, close_handle: bool = False) -> CpuLimitResult:
        """Reset CPU rate control on the bound Job Object; only close handle when safe."""
        with self._lock:
            if self._job_handle is None:
                self._bound_pid = None
                self._bound_create_time = None
                self._active_percent = 0
                return CpuLimitResult(True, 0, 0, 0, "Status: Off")

            job = self._job_handle
            pid = self._bound_pid or 0
            prev_pct = self._active_percent

            # If bound process has already exited (or PID was reused), safely close immediately.
            if pid > 0 and not self._is_pid_alive(pid, self._bound_create_time):
                self._close_handle_unlocked()
                return CpuLimitResult(True, pid, 0, 0, "Status: Off (target process exited)")

            ok, err_code, mode = self._reset_job_rate_control(job)
            if not ok:
                # Never falsely claim Off or close the handle when reset fails!
                return CpuLimitResult(
                    False,
                    pid,
                    prev_pct,
                    prev_pct * 100 if prev_pct > 0 else 0,
                    f"Reset failed ({mode}) — {prev_pct}% cap may still be active on PID {pid}. Restart Roblox.",
                )

            self._active_percent = 0
            if close_handle:
                self._close_handle_unlocked()

            detail = "Status: Off" if mode == "disabled" else "Status: Off (100% uncapped)"
            return CpuLimitResult(True, pid, 0, 0, detail)

    def close(self) -> CpuLimitResult:
        """Reset CPU rate control and close Job Object handle cleanly on app shutdown."""
        return self.clear(close_handle=True)

    def apply_limit(
        self,
        pid: int,
        percent: int,
        *,
        expected_process_name: Optional[str] = None,
    ) -> CpuLimitResult:
        """Apply (or safely reset when percent==0) a best-effort Job Object CPU hard cap."""
        if isinstance(percent, bool) or not isinstance(percent, int) or percent < 0 or percent > 100:
            return CpuLimitResult(
                False, pid, self.active_percent, 0, f"Invalid CPU limit {percent}%. Must be 0 (Off) or 1–100%."
            )

        if percent == 0:
            return self.clear(close_handle=False)

        if pid <= 0:
            return CpuLimitResult(False, pid, self.active_percent, 0, "Target process not running.")

        if self._k32 is None:
            return CpuLimitResult(False, pid, self.active_percent, 0, "Win32 Job Objects require Windows.")

        cpu_rate = compute_job_cpu_rate(percent)
        flags = JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP

        with self._lock:
            # Reap stale handle if previous bound process exited or PID was reused
            if self._job_handle is not None and self._bound_pid is not None:
                if not self._is_pid_alive(self._bound_pid, self._bound_create_time):
                    self._close_handle_unlocked()

            # Reuse existing Job Object handle if already bound to this exact (pid, creation_time)
            if self._job_handle is not None and self._bound_pid == pid:
                ok, err = self._set_rate_control(self._job_handle, flags, cpu_rate)
                if not ok:
                    return CpuLimitResult(
                        False,
                        pid,
                        self._active_percent,
                        self._active_percent * 100 if self._active_percent > 0 else 0,
                        f"SetInformationJobObject failed on PID {pid} (Win32 code {err}).",
                    )
                self._active_percent = percent
                return CpuLimitResult(
                    True,
                    pid,
                    percent,
                    cpu_rate,
                    f"Active: {percent}% (PID {pid})",
                )

            # If bound to a DIFFERENT living PID, reset & release that old job first
            if self._job_handle is not None and self._bound_pid != pid:
                old_pid = self._bound_pid or 0
                ok_reset, err_reset, _ = self._reset_job_rate_control(self._job_handle)
                if not ok_reset:
                    return CpuLimitResult(
                        False,
                        old_pid,
                        self._active_percent,
                        self._active_percent * 100 if self._active_percent > 0 else 0,
                        f"Could not uncap previous PID {old_pid} (Win32 code {err_reset}). Restart Roblox.",
                    )
                self._close_handle_unlocked()

            # Create a fresh Job Object and bind to pid (never sets KILL_ON_JOB_CLOSE)
            ctypes.set_last_error(0)
            job = self._k32.CreateJobObjectW(None, None)
            if not job:
                err = int(self._get_last_error())
                return CpuLimitResult(
                    False, pid, 0, 0, f"CreateJobObjectW failed (Win32 code {err})."
                )

            ok_set, err_set = self._set_rate_control(int(job), flags, cpu_rate)
            if not ok_set:
                self._k32.CloseHandle(wintypes.HANDLE(int(job)))
                return CpuLimitResult(
                    False, pid, 0, 0, f"SetInformationJobObject failed (Win32 code {err_set})."
                )

            ctypes.set_last_error(0)
            proc = self._k32.OpenProcess(
                PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION,
                False,
                wintypes.DWORD(pid),
            )
            if not proc:
                err = int(self._get_last_error())
                self._k32.CloseHandle(wintypes.HANDLE(int(job)))
                if err == ERROR_ACCESS_DENIED:
                    return CpuLimitResult(
                        False,
                        pid,
                        0,
                        0,
                        "CPU limit AccessDenied (target process is protected or elevated).",
                    )
                return CpuLimitResult(
                    False, pid, 0, 0, f"OpenProcess failed for PID {pid} (Win32 code {err})."
                )

            create_time: Optional[int] = None
            try:
                # Verify executable image name on the opened handle before assigning to Job Object
                if expected_process_name:
                    exp_clean = expected_process_name.strip().lower()
                    actual_name = self._get_handle_image_name(proc).strip()
                    if exp_clean and (not actual_name or actual_name.lower() != exp_clean):
                        self._k32.CloseHandle(wintypes.HANDLE(int(job)))
                        return CpuLimitResult(
                            False,
                            pid,
                            0,
                            0,
                            f"CPU limit skipped: PID {pid} is '{actual_name or 'unknown'}', expected '{expected_process_name}'.",
                        )

                create_time = (
                    self._get_create_time_override(pid)
                    if self._get_create_time_override is not None
                    else self._query_create_time_from_handle(proc)
                )

                ctypes.set_last_error(0)
                assigned = bool(self._k32.AssignProcessToJobObject(wintypes.HANDLE(int(job)), proc))
                if not assigned:
                    err = int(self._get_last_error())
                    self._k32.CloseHandle(wintypes.HANDLE(int(job)))
                    if err == ERROR_ACCESS_DENIED:
                        return CpuLimitResult(
                            False,
                            pid,
                            0,
                            0,
                            "AssignProcessToJobObject AccessDenied (process may already belong to a restricted job).",
                        )
                    return CpuLimitResult(
                        False,
                        pid,
                        0,
                        0,
                        f"AssignProcessToJobObject failed (Win32 code {err}).",
                    )
            finally:
                try:
                    self._k32.CloseHandle(proc)
                except Exception:
                    pass

            self._job_handle = int(job)
            self._bound_pid = pid
            self._bound_create_time = create_time
            self._active_percent = percent

            return CpuLimitResult(
                True,
                pid,
                percent,
                cpu_rate,
                f"Active: {percent}% (PID {pid})",
            )


# ----------------------------------------------------------------------
# Hide / Restore Single Target Window Safely
# ----------------------------------------------------------------------
class WindowVisibilityController:
    """Safely hides and restores the single target Roblox window."""

    def __init__(self, *, register_atexit: bool = True) -> None:
        self._lock = threading.Lock()
        self._hidden_hwnd: Optional[int] = None
        if register_atexit:
            ref = weakref.ref(self)

            def _atexit_restore() -> None:
                ctrl = ref()
                if ctrl is not None:
                    try:
                        ctrl.restore_if_hidden()
                    except Exception:
                        pass

            atexit.register(_atexit_restore)

    @property
    def hidden_hwnd(self) -> Optional[int]:
        with self._lock:
            return self._hidden_hwnd

    @property
    def is_hidden(self) -> bool:
        with self._lock:
            if not self._hidden_hwnd:
                return False
            if IS_WINDOWS and _user32 is not None:
                if not _user32.IsWindow(wintypes.HWND(self._hidden_hwnd)):
                    self._hidden_hwnd = None
                    return False
            return True

    def hide_window(self, hwnd: int) -> bool:
        if not IS_WINDOWS or _user32 is None or not hwnd:
            return False
        hwnd_w = wintypes.HWND(hwnd)
        if not _user32.IsWindow(hwnd_w):
            return False
        _user32.ShowWindow(hwnd_w, SW_HIDE)
        with self._lock:
            self._hidden_hwnd = int(hwnd)
        return True

    def restore_window(self, hwnd: Optional[int] = None) -> bool:
        with self._lock:
            target = hwnd or self._hidden_hwnd
            if target == self._hidden_hwnd:
                self._hidden_hwnd = None
        if not IS_WINDOWS or _user32 is None or not target:
            return False
        hwnd_w = wintypes.HWND(target)
        if not _user32.IsWindow(hwnd_w):
            return False
        _user32.ShowWindow(hwnd_w, SW_SHOW)
        if _user32.IsIconic(hwnd_w):
            _user32.ShowWindow(hwnd_w, SW_RESTORE)
        return True

    def restore_if_hidden(self) -> bool:
        if self.is_hidden:
            return self.restore_window()
        return False


def restore_orphaned_hidden_windows(
    target_mode: str = "process",
    target_process: str = "RobloxPlayerBeta.exe",
    target_title: str = "Roblox",
) -> int:
    """Find and restore any orphaned hidden target Roblox windows (e.g., after a prior force-kill)."""
    if not IS_WINDOWS or _user32 is None:
        return 0
    hidden = win32_utils.find_hidden_target_windows(target_mode, target_process, target_title)
    restored = 0
    for win in hidden:
        hwnd_w = wintypes.HWND(win.hwnd)
        try:
            if _user32.IsWindow(hwnd_w):
                _user32.ShowWindow(hwnd_w, SW_SHOW)
                if _user32.IsIconic(hwnd_w):
                    _user32.ShowWindow(hwnd_w, SW_RESTORE)
                restored += 1
        except Exception:
            pass
    return restored


# ----------------------------------------------------------------------
# Per-App Audio Mute via Pure-ctypes WASAPI (ISimpleAudioVolume)
# ----------------------------------------------------------------------
COINIT_APARTMENTTHREADED = 0x2
CLSCTX_ALL = 23
S_OK = 0
S_FALSE = 1
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
_E_RENDER = 0
_E_CONSOLE = 0


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, value: str) -> "_GUID":
        u = uuid.UUID(value)
        d4 = (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:])
        return cls(
            u.time_low,
            u.time_mid,
            u.time_hi_version,
            d4,
        )


_CLSID_MMDEVICE_ENUMERATOR = _GUID.from_uuid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDEVICE_ENUMERATOR = _GUID.from_uuid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAUDIO_SESSION_MANAGER2 = _GUID.from_uuid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
_IID_IAUDIO_SESSION_CONTROL2 = _GUID.from_uuid("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
_IID_ISIMPLE_AUDIO_VOLUME = _GUID.from_uuid("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")

if IS_WINDOWS:
    try:
        _ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        _ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
        _ole32.CoInitializeEx.restype = ctypes.c_long
        _ole32.CoUninitialize.argtypes = ()
        _ole32.CoUninitialize.restype = None
        _ole32.CoCreateInstance.argtypes = (
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        _ole32.CoCreateInstance.restype = ctypes.c_long
    except Exception:
        _ole32 = None
else:
    _ole32 = None


@dataclass(frozen=True)
class AudioMuteResult:
    """Result of muting or restoring per-PID WASAPI audio."""

    ok: bool
    pid: int
    muted: bool
    prior_muted: Optional[bool]
    found_session: bool
    message: str


def _com_vtable_fn(
    ptr: ctypes.c_void_p,
    slot: int,
    restype: Any,
    *argtypes: Any,
) -> Any:
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtable[slot])


def _com_release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr is None or not ptr.value:
        return
    try:
        release_fn = _com_vtable_fn(ptr, 2, wintypes.ULONG)
        release_fn(ptr)
    except Exception:
        pass


def _wasapi_set_pid_mute(
    pid: int,
    mute: bool,
    *,
    ole32_backend: Any = None,
) -> AudioMuteResult:
    """Set WASAPI ISimpleAudioVolume mute state for all render sessions matching `pid`.

    Returns AudioMuteResult including whether the session was previously muted.
    Properly handles CoInitializeEx / RPC_E_CHANGED_MODE / CoUninitialize and releases all COM pointers.
    """
    if pid <= 0:
        return AudioMuteResult(False, pid, False, None, False, "Invalid target PID.")

    ole32 = ole32_backend if ole32_backend is not None else _ole32
    if (not IS_WINDOWS and ole32_backend is None) or ole32 is None:
        return AudioMuteResult(False, pid, False, None, False, "WASAPI audio mute requires Windows.")

    hr_init = int(ole32.CoInitializeEx(None, wintypes.DWORD(COINIT_APARTMENTTHREADED)))
    should_uninit = hr_init in (S_OK, S_FALSE)
    if hr_init not in (S_OK, S_FALSE, RPC_E_CHANGED_MODE):
        return AudioMuteResult(
            False,
            pid,
            False,
            None,
            False,
            f"WASAPI COM initialization failed (HRESULT 0x{hr_init & 0xFFFFFFFF:08X}).",
        )

    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    mgr = ctypes.c_void_p()
    session_enum = ctypes.c_void_p()
    try:
        hr = int(
            ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDEVICE_ENUMERATOR),
                None,
                wintypes.DWORD(CLSCTX_ALL),
                ctypes.byref(_IID_IMMDEVICE_ENUMERATOR),
                ctypes.byref(enumerator),
            )
        )
        if hr < 0 or not enumerator.value:
            return AudioMuteResult(
                False,
                pid,
                False,
                None,
                False,
                f"WASAPI device enumerator unavailable (HRESULT 0x{hr & 0xFFFFFFFF:08X}).",
            )

        # IMMDeviceEnumerator::GetDefaultAudioEndpoint (slot 4)
        get_default = _com_vtable_fn(
            enumerator, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )
        hr = int(get_default(enumerator, _E_RENDER, _E_CONSOLE, ctypes.byref(device)))
        if hr < 0 or not device.value:
            return AudioMuteResult(
                False,
                pid,
                False,
                None,
                False,
                f"No default audio output device (HRESULT 0x{hr & 0xFFFFFFFF:08X}).",
            )

        # IMMDevice::Activate (slot 3) -> IAudioSessionManager2
        activate = _com_vtable_fn(
            device,
            3,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = int(
            activate(
                device,
                ctypes.byref(_IID_IAUDIO_SESSION_MANAGER2),
                wintypes.DWORD(CLSCTX_ALL),
                None,
                ctypes.byref(mgr),
            )
        )
        if hr < 0 or not mgr.value:
            return AudioMuteResult(
                False,
                pid,
                False,
                None,
                False,
                f"IAudioSessionManager2 activation failed (HRESULT 0x{hr & 0xFFFFFFFF:08X}).",
            )

        # IAudioSessionManager2::GetSessionEnumerator (slot 5)
        get_enum = _com_vtable_fn(mgr, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        hr = int(get_enum(mgr, ctypes.byref(session_enum)))
        if hr < 0 or not session_enum.value:
            return AudioMuteResult(
                False,
                pid,
                False,
                None,
                False,
                f"Audio session enumerator failed (HRESULT 0x{hr & 0xFFFFFFFF:08X}).",
            )

        # IAudioSessionEnumerator::GetCount (slot 3) & GetSession (slot 4)
        get_count = _com_vtable_fn(session_enum, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_int))
        get_session = _com_vtable_fn(
            session_enum, 4, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )
        count = ctypes.c_int(0)
        hr = int(get_count(session_enum, ctypes.byref(count)))
        if hr < 0:
            return AudioMuteResult(
                False,
                pid,
                False,
                None,
                False,
                f"Audio session count failed (HRESULT 0x{hr & 0xFFFFFFFF:08X}).",
            )

        matched = 0
        prior_states: list[bool] = []
        for idx in range(max(0, int(count.value))):
            ctrl = ctypes.c_void_p()
            ctrl2 = ctypes.c_void_p()
            vol = ctypes.c_void_p()
            try:
                if int(get_session(session_enum, idx, ctypes.byref(ctrl))) < 0 or not ctrl.value:
                    continue
                qi_ctrl2 = _com_vtable_fn(
                    ctrl,
                    0,
                    ctypes.c_long,
                    ctypes.POINTER(_GUID),
                    ctypes.POINTER(ctypes.c_void_p),
                )
                if (
                    int(qi_ctrl2(ctrl, ctypes.byref(_IID_IAUDIO_SESSION_CONTROL2), ctypes.byref(ctrl2)))
                    < 0
                    or not ctrl2.value
                ):
                    continue

                # IAudioSessionControl2::GetProcessId (slot 14)
                get_pid = _com_vtable_fn(ctrl2, 14, ctypes.c_long, ctypes.POINTER(wintypes.DWORD))
                sess_pid = wintypes.DWORD(0)
                if int(get_pid(ctrl2, ctypes.byref(sess_pid))) < 0:
                    continue
                if int(sess_pid.value) != int(pid):
                    continue

                qi_vol = _com_vtable_fn(
                    ctrl,
                    0,
                    ctypes.c_long,
                    ctypes.POINTER(_GUID),
                    ctypes.POINTER(ctypes.c_void_p),
                )
                if (
                    int(qi_vol(ctrl, ctypes.byref(_IID_ISIMPLE_AUDIO_VOLUME), ctypes.byref(vol))) < 0
                    or not vol.value
                ):
                    continue

                # ISimpleAudioVolume::GetMute (slot 6) & SetMute (slot 5)
                get_mute = _com_vtable_fn(vol, 6, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))
                set_mute = _com_vtable_fn(vol, 5, ctypes.c_long, wintypes.BOOL, ctypes.c_void_p)
                cur_mute = wintypes.BOOL(0)
                if int(get_mute(vol, ctypes.byref(cur_mute))) >= 0:
                    prior_states.append(bool(cur_mute.value))

                if int(set_mute(vol, wintypes.BOOL(1 if mute else 0), None)) >= 0:
                    matched += 1
            finally:
                _com_release(vol)
                _com_release(ctrl2)
                _com_release(ctrl)

        if matched == 0:
            return AudioMuteResult(
                False,
                pid,
                False,
                None,
                False,
                f"No active WASAPI audio session found for PID {pid}.",
            )

        prior_muted = all(prior_states) if prior_states else False
        action_word = "Muted" if mute else "Unmuted"
        return AudioMuteResult(
            True,
            pid,
            bool(mute),
            prior_muted,
            True,
            f"{action_word} target audio for PID {pid}.",
        )
    except Exception as exc:
        return AudioMuteResult(
            False,
            pid,
            False,
            None,
            False,
            f"WASAPI audio mute error: {type(exc).__name__}.",
        )
    finally:
        _com_release(session_enum)
        _com_release(mgr)
        _com_release(device)
        _com_release(enumerator)
        if should_uninit:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass


class TargetAudioMuteController:
    """Mutes strictly the single target Roblox PID while running and restores prior mute state."""

    def __init__(
        self,
        *,
        set_pid_mute_fn: Optional[Callable[[int, bool], AudioMuteResult]] = None,
    ) -> None:
        self._set_pid_mute = set_pid_mute_fn or _wasapi_set_pid_mute
        self._lock = threading.Lock()
        self._muted_pid: Optional[int] = None
        self._prior_muted: bool = False

    @property
    def muted_pid(self) -> Optional[int]:
        with self._lock:
            return self._muted_pid

    @property
    def prior_muted(self) -> bool:
        with self._lock:
            return self._prior_muted

    def mute_pid(self, pid: int) -> AudioMuteResult:
        """Mute target `pid`, remembering whether it was already manually muted."""
        if pid <= 0:
            return AudioMuteResult(False, pid, False, None, False, "Invalid target PID.")

        with self._lock:
            if self._muted_pid == pid:
                return AudioMuteResult(
                    True, pid, True, self._prior_muted, True, f"Target PID {pid} already muted."
                )
            old_pid = self._muted_pid
            old_prior = self._prior_muted
            if old_pid is not None and old_pid != pid:
                self._muted_pid = None
                self._prior_muted = False
            else:
                old_pid = None

        if old_pid is not None and not old_prior:
            try:
                self._set_pid_mute(old_pid, False)
            except Exception:
                pass

        res = self._set_pid_mute(pid, True)
        if res.ok:
            with self._lock:
                self._muted_pid = pid
                self._prior_muted = bool(res.prior_muted)
        return res

    def restore(self) -> AudioMuteResult:
        """Restore the target PID's previous mute state (never unmutes manually muted audio)."""
        with self._lock:
            pid = self._muted_pid
            prior = self._prior_muted
            self._muted_pid = None
            self._prior_muted = False

        if pid is None:
            return AudioMuteResult(True, 0, False, None, False, "Audio mute not active.")

        if prior:
            return AudioMuteResult(
                True,
                pid,
                True,
                True,
                True,
                f"Preserved pre-existing manual mute for PID {pid}.",
            )

        res = self._set_pid_mute(pid, False)
        if not res.ok and not res.found_session:
            return AudioMuteResult(
                True, pid, False, False, False, f"Target PID {pid} audio session already closed."
            )
        return res
