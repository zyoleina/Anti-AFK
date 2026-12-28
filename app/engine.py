"""Thread-safe Anti-AFK automation engine with explicit state machine and key safety."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum
import random
import threading
import time
from typing import Any, Callable, Optional

from app.config import ANTI_PATTERN_PROFILES, AppConfig, is_valid_key_name
from app.process_tools import UserSafeTracker
from app import win32_utils

_PROFILE_SPECS: dict[str, dict[str, Any]] = {
    "standard": {
        "interval_mode_ratio": 0.55,
        "hold_scale": 1.0,
        "nudge_pause": (0.12, 0.25),
        "double_tap_prob": 0.0,
    },
    "static_trading": {
        "interval_mode_ratio": 0.62,
        "hold_scale": 0.75,
        "nudge_pause": (0.10, 0.20),
        "double_tap_prob": 0.0,
    },
    "simulator": {
        "interval_mode_ratio": 0.48,
        "hold_scale": 0.85,
        "nudge_pause": (0.11, 0.24),
        "double_tap_prob": 0.35,
        "double_tap_gap": (0.12, 0.26),
    },
    "obby_platformer": {
        "interval_mode_ratio": 0.52,
        "hold_scale": 1.15,
        "nudge_pause": (0.14, 0.36),
        "double_tap_prob": 0.30,
        "double_tap_gap": (0.18, 0.34),
    },
}


class EngineState(str, Enum):
    """Explicit lifecycle states for the Anti-AFK engine."""

    IDLE = "idle"
    RUNNING = "running"
    WAITING_FOCUS = "waiting_focus"
    STOPPING = "stopping"
    ERROR = "error"


@dataclass(frozen=True)
class EngineEvent:
    """Base typed event emitted by AntiAfkEngine."""


@dataclass(frozen=True)
class StateChangedEvent(EngineEvent):
    state: EngineState
    detail: str = ""


@dataclass(frozen=True)
class CountdownEvent(EngineEvent):
    remaining_sec: int
    total_sec: int


@dataclass(frozen=True)
class ActionExecutedEvent(EngineEvent):
    action_desc: str
    sent_count: int


@dataclass(frozen=True)
class ActionSkippedEvent(EngineEvent):
    reason: str
    skipped_count: int


@dataclass(frozen=True)
class StatsEvent(EngineEvent):
    uptime_sec: float
    sent_count: int
    skipped_count: int


@dataclass(frozen=True)
class LogEvent(EngineEvent):
    message: str
    level: str = "info"


class ActivityLogBuffer:
    """Fixed-capacity activity log buffer strictly capped at max_lines (default 200)."""

    def __init__(self, max_lines: int = 200) -> None:
        if max_lines < 1:
            raise ValueError("max_lines must be >= 1")
        self.max_lines = max_lines
        self._lines: deque[str] = deque(maxlen=max_lines)

    def append(self, message: str, timestamp: Optional[str] = None) -> str:
        ts = timestamp if timestamp is not None else time.strftime("%H:%M:%S")
        entry = f"[{ts}] {message}"
        self._lines.append(entry)
        return entry

    def clear(self) -> None:
        self._lines.clear()

    def lines(self) -> list[str]:
        return list(self._lines)

    def to_text(self) -> str:
        if not self._lines:
            return ""
        return "\n".join(self._lines) + "\n"

    def __len__(self) -> int:
        return len(self._lines)


class _DefaultWin32Backend:
    """Thin adapter delegating Win32 queries to app.win32_utils."""

    is_target_focused = staticmethod(win32_utils.is_target_focused)
    find_target_window = staticmethod(win32_utils.find_target_window)
    get_foreground_window_info = staticmethod(win32_utils.get_foreground_window_info)
    get_foreground_hwnd = staticmethod(win32_utils.get_foreground_hwnd)
    focus_window = staticmethod(win32_utils.focus_window)
    get_user_notification_state = staticmethod(win32_utils.get_user_notification_state)
    is_cursor_in_client_rect = staticmethod(win32_utils.is_cursor_in_client_rect)
    client_relative_to_screen = staticmethod(win32_utils.client_relative_to_screen)


class AntiAfkEngine:
    """Thread-safe, interruptible OS-level SendInput Anti-AFK engine."""

    FOCUS_POLL_INTERVAL = 0.5
    AUTO_FOCUS_SETTLE_SEC = 0.08
    NUDGE_PAUSE_RANGE = (0.12, 0.25)
    FULLSCREEN_GUARD_REASON = "Fullscreen app active — auto-focus paused"

    def __init__(
        self,
        on_event: Optional[Callable[[EngineEvent], None]] = None,
        input_backend: Any = None,
        win32_backend: Any = None,
        rng: Optional[random.Random] = None,
        monotonic: Callable[[], float] = time.monotonic,
        user_safe_tracker: Optional[UserSafeTracker] = None,
        afk_macro_runner: Optional[Callable[[AppConfig, threading.Event], tuple[bool, str]]] = None,
        input_lock: Optional[threading.RLock] = None,
    ) -> None:
        self._on_event = on_event
        self._input = input_backend
        self._win32 = win32_backend or _DefaultWin32Backend()
        self._rng = rng or random.Random()
        self._monotonic = monotonic
        self._user_safe = user_safe_tracker or UserSafeTracker()
        self._afk_macro_runner = afk_macro_runner
        self._input_lock = input_lock or threading.RLock()

        self._lock = threading.RLock()
        self._active_keys_lock = threading.Lock()
        self._active_keys: set[str] = set()

        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._state: EngineState = EngineState.IDLE
        self._state_detail: str = ""
        self._shutdown_done = False

        self._start_time: Optional[float] = None
        self._sent_count: int = 0
        self._skipped_count: int = 0
        self._last_interval_sec: Optional[int] = None

    @property
    def last_interval_sec(self) -> Optional[int]:
        with self._lock:
            return self._last_interval_sec

    @property
    def user_safe_tracker(self) -> UserSafeTracker:
        return self._user_safe

    @property
    def input_lock(self) -> threading.RLock:
        return self._input_lock

    @property
    def last_synthetic_input_tick(self) -> Optional[int]:
        return self._user_safe.last_synthetic_tick

    def shutdown_once(self, timeout: float = 2.0) -> None:
        """Idempotent shutdown helper ensuring worker stop and full key release."""
        with self._lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        self.stop(wait=True, timeout=timeout)
        self.release_all_keys()

    def _get_input_backend(self) -> Any:
        if self._input is None:
            import pydirectinput  # type: ignore

            pydirectinput.PAUSE = 0.02
            self._input = pydirectinput
        return self._input

    @property
    def state(self) -> EngineState:
        with self._lock:
            return self._state

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state in (
                EngineState.RUNNING,
                EngineState.WAITING_FOCUS,
                EngineState.STOPPING,
            )

    @property
    def active_keys(self) -> frozenset[str]:
        with self._active_keys_lock:
            return frozenset(self._active_keys)

    @property
    def stats(self) -> tuple[float, int, int]:
        with self._lock:
            uptime = 0.0
            if self._start_time is not None and self.is_running:
                uptime = max(0.0, self._monotonic() - self._start_time)
            return uptime, self._sent_count, self._skipped_count

    def _emit(self, event: EngineEvent) -> None:
        cb = self._on_event
        if cb is not None:
            try:
                cb(event)
            except Exception:
                pass

    def _set_state(self, new_state: EngineState, detail: str = "") -> None:
        changed = False
        with self._lock:
            if self._state != new_state or self._state_detail != detail:
                self._state = new_state
                self._state_detail = detail
                changed = True
        if changed:
            self._emit(StateChangedEvent(state=new_state, detail=detail))

    def _emit_stats(self) -> None:
        uptime, sent, skipped = self.stats
        self._emit(StatsEvent(uptime_sec=uptime, sent_count=sent, skipped_count=skipped))

    def _log(self, message: str, level: str = "info") -> None:
        self._emit(LogEvent(message=message, level=level))

    def _interruptible_wait(self, seconds: float) -> bool:
        """Wait up to `seconds`, returning True immediately if stop_event is set."""
        if seconds <= 0:
            return self._stop_event.is_set()
        return self._stop_event.wait(timeout=seconds)

    def _key_down(self, key: str) -> None:
        backend = self._get_input_backend()
        with self._active_keys_lock:
            self._active_keys.add(key)
        try:
            self._user_safe.mark_synthetic_input()
            backend.keyDown(key)
        except Exception:
            with self._active_keys_lock:
                self._active_keys.discard(key)
            raise

    def _key_up(self, key: str) -> None:
        backend = self._get_input_backend()
        with self._active_keys_lock:
            self._active_keys.discard(key)
        self._user_safe.mark_synthetic_input()
        backend.keyUp(key)

    def release_all_keys(self) -> list[str]:
        """Release every currently held key safely; guaranteed never to raise."""
        with self._active_keys_lock:
            keys_to_release = list(self._active_keys)
            self._active_keys.clear()

        if not keys_to_release:
            return []

        released: list[str] = []
        try:
            backend = self._get_input_backend()
        except Exception:
            return []

        for key in keys_to_release:
            try:
                self._user_safe.mark_synthetic_input()
                backend.keyUp(key)
                released.append(key)
            except Exception:
                pass
        return released

    def _press_hold(self, key: str, hold_sec: float, cancel_event: Optional[threading.Event] = None) -> bool:
        """Hold a key for hold_sec using an interruptible wait; always releases the key."""
        ev = cancel_event or self._stop_event
        if ev.is_set():
            return False
        try:
            self._key_down(key)
            ev.wait(timeout=max(0.01, hold_sec))
        finally:
            try:
                self._key_up(key)
            except Exception:
                self.release_all_keys()
        return not ev.is_set()

    def _resolve_click_target_hwnd(self, config: AppConfig) -> Optional[int]:
        """Determine the target window HWND for safe clicking."""
        if config.check_focus:
            focused, info = self._win32.is_target_focused(
                config.target_mode, config.target_process, config.target_title
            )
            if focused and info is not None:
                return info.hwnd
            return None

        # If focus check is disabled, still prefer the configured target window if present,
        # otherwise use the foreground window if it matches or exists.
        target = self._win32.find_target_window(
            config.target_mode, config.target_process, config.target_title
        )
        if target is not None:
            return target.hwnd
        fg = self._win32.get_foreground_window_info()
        return fg.hwnd if fg is not None else None

    def _perform_safe_click(self, button: str, config: AppConfig) -> tuple[bool, str]:
        """Execute a mouse click only inside the target window's client rect."""
        backend = self._get_input_backend()
        hwnd = self._resolve_click_target_hwnd(config)
        if hwnd is None:
            return False, "Target window not found — click skipped"

        if config.safe_click_mode == "relative_coord":
            if config.click_rel_x is None or config.click_rel_y is None:
                return False, "Relative click coordinate not set — click skipped"
            screen_pt = self._win32.client_relative_to_screen(
                hwnd, config.click_rel_x, config.click_rel_y
            )
            if screen_pt is None:
                return False, "Saved click point outside target client area — click skipped"
            sx, sy = screen_pt
            self._user_safe.mark_synthetic_input()
            backend.click(x=sx, y=sy, button=button)
            return True, f"{button}_click @ rel({config.click_rel_x}, {config.click_rel_y})"

        # Default: cursor_in_window
        if not self._win32.is_cursor_in_client_rect(hwnd):
            return False, "Cursor outside target window — click skipped"
        self._user_safe.mark_synthetic_input()
        backend.click(button=button)
        return True, f"{button}_click"

    def _get_profile_spec(self, config: AppConfig) -> dict[str, Any]:
        profile = getattr(config, "anti_pattern_profile", "standard")
        if profile not in _PROFILE_SPECS:
            profile = "standard"
        return _PROFILE_SPECS[profile]

    def _sample_triangular_int(self, lo: int, hi: int, mode_ratio: float = 0.55) -> int:
        lo_i = int(lo)
        hi_i = int(hi)
        if lo_i >= hi_i:
            return lo_i
        mode = lo_i + (hi_i - lo_i) * mode_ratio
        sampled = int(round(self._rng.triangular(lo_i, hi_i, mode)))
        return max(lo_i, min(hi_i, sampled))

    def _sample_interval(self, config: AppConfig) -> int:
        """Sample a bounded non-uniform interval within [interval_min, interval_max]."""
        spec = self._get_profile_spec(config)
        return self._sample_triangular_int(
            int(config.interval_min),
            int(config.interval_max),
            mode_ratio=float(spec["interval_mode_ratio"]),
        )

    def _sample_smart_defer(self, config: AppConfig) -> int:
        """Sample a bounded short retry delay within [smart_defer_min_sec, smart_defer_max_sec]."""
        return self._sample_triangular_int(
            int(config.smart_defer_min_sec),
            int(config.smart_defer_max_sec),
            mode_ratio=0.50,
        )

    def _choose_action(self, actions: list[str], config: AppConfig) -> str:
        """Pick an action from the enabled pool weighted by the selected anti-pattern profile."""
        if len(actions) <= 1:
            return actions[0]
        profile = getattr(config, "anti_pattern_profile", "standard")
        if profile not in ANTI_PATTERN_PROFILES or profile == "standard":
            return self._rng.choice(actions)

        weights: list[float] = []
        for act in actions:
            is_nudge = act in ("nudge (a/d)", "nudge (w/s)")
            is_click = act in ("left_click", "right_click")
            if profile == "static_trading":
                w = 1.0 if is_nudge else 3.0
            elif profile == "simulator":
                w = 3.0 if (is_click or (not is_nudge and act != "space")) else (2.0 if act == "space" else 1.0)
            elif profile == "obby_platformer":
                w = 3.0 if (is_nudge or act == "space") else 1.0
            else:
                w = 1.0
            weights.append(w)
        return self._rng.choices(actions, weights=weights, k=1)[0]

    def _sample_hold_sec(self, config: AppConfig) -> float:
        lo = float(config.hold_min)
        hi = float(config.hold_max)
        raw = self._rng.uniform(lo, hi)
        scale = float(self._get_profile_spec(config)["hold_scale"])
        return max(lo, min(hi, raw * scale))

    def _execute_action(
        self,
        action: str,
        config: AppConfig,
        cancel_event: Optional[threading.Event] = None,
    ) -> tuple[bool, str]:
        """Run one Anti-AFK action. Returns (executed, description_or_skip_reason)."""
        ev = cancel_event or self._stop_event
        spec = self._get_profile_spec(config)
        profile = getattr(config, "anti_pattern_profile", "standard")
        hold_sec = self._sample_hold_sec(config)
        nudge_pause_range = spec["nudge_pause"]
        double_prob = float(spec.get("double_tap_prob", 0.0))
        double_gap_range = spec.get("double_tap_gap", (0.12, 0.26))

        with self._input_lock:
            if action == "left_click":
                ok, desc = self._perform_safe_click("left", config)
                if ok and profile == "simulator" and self._rng.random() < double_prob:
                    gap = self._rng.uniform(*double_gap_range)
                    if not ev.wait(timeout=gap):
                        ok2, _ = self._perform_safe_click("left", config)
                        if ok2:
                            desc = f"{desc} x2"
                return ok, desc
            if action == "right_click":
                ok, desc = self._perform_safe_click("right", config)
                if ok and profile == "simulator" and self._rng.random() < double_prob:
                    gap = self._rng.uniform(*double_gap_range)
                    if not ev.wait(timeout=gap):
                        ok2, _ = self._perform_safe_click("right", config)
                        if ok2:
                            desc = f"{desc} x2"
                return ok, desc
            if action == "nudge (a/d)":
                first, second = self._rng.choice([("a", "d"), ("d", "a")])
                self._press_hold(first, hold_sec, cancel_event=ev)
                if ev.is_set():
                    return False, "Cancelled mid-nudge"
                pause = self._rng.uniform(*nudge_pause_range)
                if ev.wait(timeout=pause):
                    return False, "Cancelled mid-nudge"
                hold_sec_2 = self._sample_hold_sec(config)
                self._press_hold(second, hold_sec_2, cancel_event=ev)
                return True, f"nudge ({first}->{second}, {hold_sec:.2f}s)"
            if action == "nudge (w/s)":
                first, second = self._rng.choice([("w", "s"), ("s", "w")])
                self._press_hold(first, hold_sec, cancel_event=ev)
                if ev.is_set():
                    return False, "Cancelled mid-nudge"
                pause = self._rng.uniform(*nudge_pause_range)
                if ev.wait(timeout=pause):
                    return False, "Cancelled mid-nudge"
                hold_sec_2 = self._sample_hold_sec(config)
                self._press_hold(second, hold_sec_2, cancel_event=ev)
                return True, f"nudge ({first}->{second}, {hold_sec:.2f}s)"

            self._press_hold(action, hold_sec, cancel_event=ev)
            if ev.is_set():
                return False, "Cancelled mid-key"
            should_double = (
                (profile == "obby_platformer" and action == "space")
                or (profile == "simulator" and action != "space")
            ) and self._rng.random() < double_prob
            if should_double:
                gap = self._rng.uniform(*double_gap_range)
                if not ev.wait(timeout=gap):
                    hold_sec_2 = self._sample_hold_sec(config)
                    self._press_hold(action, hold_sec_2, cancel_event=ev)
                    return True, f"key ({action} x2, {hold_sec:.2f}s)"
            return True, f"key ({action}, {hold_sec:.2f}s)"

    def start(self, config: AppConfig) -> None:
        """Validate config and launch the Anti-AFK worker thread."""
        backend = self._get_input_backend()
        config.validate_or_raise(key_validator=lambda k: is_valid_key_name(k, backend))

        with self._lock:
            if self.is_running:
                return
            self._stop_event.clear()
            self._start_time = self._monotonic()
            self._sent_count = 0
            self._skipped_count = 0
            backend.FAILSAFE = bool(config.failsafe)

            self._set_state(EngineState.RUNNING, "Starting...")
            self._worker = threading.Thread(
                target=self._worker_loop,
                args=(config,),
                name="AntiAFK-Worker",
                daemon=True,
            )
            self._worker.start()

        pool = ", ".join(config.get_effective_actions())
        self._log(
            f"Started: pool=[{pool}], interval={config.interval_min}-{config.interval_max}s, "
            f"hold={config.hold_min:.2f}-{config.hold_max:.2f}s, profile={config.anti_pattern_profile}, "
            f"focus_check={config.check_focus}",
            level="info",
        )
        self._emit_stats()

    def stop(self, wait: bool = False, timeout: float = 3.0) -> None:
        """Request immediate cancellation and guarantee key release."""
        with self._lock:
            worker = self._worker
            was_running = self.is_running
            self._stop_event.set()
            if was_running and self._state != EngineState.STOPPING:
                self._set_state(EngineState.STOPPING, "Stopping...")

        # Release immediately as a safeguard; worker finally also calls release_all_keys()
        self.release_all_keys()

        if wait and worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)

    def _is_failsafe_exception(self, exc: BaseException) -> bool:
        backend = self._input
        fs_cls = getattr(backend, "FailSafeException", None)
        if fs_cls is not None and isinstance(exc, fs_cls):
            return True
        return type(exc).__name__ == "FailSafeException"

    def _wait_for_focus(self, config: AppConfig) -> bool:
        """Block interruptibly until target window is focused. Returns True if focused, False if stopped."""
        while not self._stop_event.is_set():
            focused, _info = self._win32.is_target_focused(
                config.target_mode, config.target_process, config.target_title
            )
            if focused:
                return True

            exists = self._win32.find_target_window(
                config.target_mode, config.target_process, config.target_title
            )
            target_label = (
                config.target_process if config.target_mode == "process" else config.target_title
            )
            if exists is None:
                detail = f"Target '{target_label}' not found"
            else:
                detail = f"Waiting for '{target_label}' focus..."
            self._set_state(EngineState.WAITING_FOCUS, detail)

            if self._interruptible_wait(self.FOCUS_POLL_INTERVAL):
                return False
        return False

    def _attempt_brief_auto_focus(
        self,
        config: AppConfig,
        cancel_event: Optional[threading.Event] = None,
    ) -> tuple[bool, Optional[int], str]:
        """Briefly focus target window when unfocused; returns (ready, prev_hwnd_to_restore, reason)."""
        ev = cancel_event or self._stop_event
        focused, fg_info = self._win32.is_target_focused(
            config.target_mode, config.target_process, config.target_title
        )
        if focused:
            return True, None, ""

        # Fullscreen App Guard: never steal focus while another app is in fullscreen/busy/presentation mode
        if config.fullscreen_guard_enabled:
            get_quns = getattr(self._win32, "get_user_notification_state", None)
            if callable(get_quns):
                try:
                    quns_state = get_quns()
                except Exception:
                    quns_state = None
                if quns_state in win32_utils.FULLSCREEN_BLOCK_STATES:
                    return False, None, self.FULLSCREEN_GUARD_REASON

        get_fg_hwnd = getattr(self._win32, "get_foreground_hwnd", None)
        prev_hwnd = (
            fg_info.hwnd
            if fg_info is not None
            else (get_fg_hwnd() if callable(get_fg_hwnd) else None)
        )

        target_win = self._win32.find_target_window(
            config.target_mode, config.target_process, config.target_title
        )
        target_label = (
            config.target_process if config.target_mode == "process" else config.target_title
        )
        if target_win is None:
            return False, None, f"Auto-focus skipped: target '{target_label}' not found"

        focus_fn = getattr(self._win32, "focus_window", None)
        if not callable(focus_fn) or not focus_fn(target_win.hwnd):
            return (
                False,
                None,
                f"Auto-focus blocked by Windows for '{target_label}'; action skipped",
            )

        if self.AUTO_FOCUS_SETTLE_SEC > 0 and ev.wait(timeout=self.AUTO_FOCUS_SETTLE_SEC):
            return False, prev_hwnd if prev_hwnd != target_win.hwnd else None, "Cancelled"

        restore_hwnd = prev_hwnd if (prev_hwnd and prev_hwnd != target_win.hwnd) else None
        return True, restore_hwnd, ""

    def _restore_previous_window(self, prev_hwnd: Optional[int]) -> None:
        if not prev_hwnd:
            return
        focus_fn = getattr(self._win32, "focus_window", None)
        if callable(focus_fn):
            try:
                if not focus_fn(prev_hwnd):
                    self._log(
                        "Note: Windows prevented restoring focus to previous window.",
                        level="warn",
                    )
            except Exception:
                pass

    def _worker_loop(self, config: AppConfig) -> None:
        actions = config.get_effective_actions()
        terminal_error: Optional[str] = None
        stopped_by_failsafe = False
        pending_defer_wait: Optional[int] = None
        total_deferred_sec = 0
        defer_cap_warned = False
        fullscreen_pause_logged = False
        defer_cap_sec = max(1, int(config.interval_max))

        try:
            while not self._stop_event.is_set():
                if pending_defer_wait is not None:
                    total_wait = pending_defer_wait
                    pending_defer_wait = None
                else:
                    total_wait = self._sample_interval(config)
                    with self._lock:
                        self._last_interval_sec = total_wait
                remaining = total_wait
                self._set_state(EngineState.RUNNING, "Running")

                while remaining > 0 and not self._stop_event.is_set():
                    self._emit(CountdownEvent(remaining_sec=remaining, total_sec=total_wait))
                    self._emit_stats()
                    if self._interruptible_wait(1.0):
                        break
                    remaining -= 1

                if self._stop_event.is_set():
                    break

                self._emit(CountdownEvent(remaining_sec=0, total_sec=total_wait))

                # User-Safe Idle Check: pause or smart-defer AFK action if real user is actively typing/moving
                if config.user_safe_enabled:
                    user_active, idle_sec = self._user_safe.is_user_active(config.user_safe_idle_sec)
                    if user_active:
                        with self._lock:
                            self._skipped_count += 1
                            skipped = self._skipped_count

                        if config.smart_defer_enabled:
                            remaining_budget = defer_cap_sec - total_deferred_sec
                            if remaining_budget <= 0 or (
                                total_deferred_sec > 0
                                and remaining_budget < int(config.smart_defer_min_sec)
                            ):
                                pending_defer_wait = None
                                total_deferred_sec = 0
                                reason = (
                                    f"User active ({idle_sec:.1f}s idle) — smart defer cap reached, "
                                    "resetting interval"
                                )
                                self._emit(ActionSkippedEvent(reason=reason, skipped_count=skipped))
                                self._log(f"Skipped: {reason}", level="info")
                                if not defer_cap_warned:
                                    defer_cap_warned = True
                                    self._log(
                                        f"Warning: Smart defer reached max interval safety cap ({defer_cap_sec}s); "
                                        "falling back to full interval.",
                                        level="warn",
                                    )
                            else:
                                sampled_defer = self._sample_smart_defer(config)
                                defer_sec = min(sampled_defer, remaining_budget)
                                total_deferred_sec += defer_sec
                                pending_defer_wait = defer_sec
                                reason = (
                                    f"User active ({idle_sec:.1f}s idle) — smart defer {defer_sec}s"
                                )
                                self._emit(ActionSkippedEvent(reason=reason, skipped_count=skipped))
                                self._log(f"Skipped: {reason}", level="info")
                        else:
                            pending_defer_wait = None
                            total_deferred_sec = 0
                            reason = f"User active ({idle_sec:.1f}s idle) — AFK action paused"
                            self._emit(ActionSkippedEvent(reason=reason, skipped_count=skipped))
                            self._log(f"Skipped: {reason}", level="info")

                        self._emit_stats()
                        continue

                total_deferred_sec = 0
                defer_cap_warned = False

                restore_hwnd: Optional[int] = None
                if config.auto_focus_target:
                    ready, restore_hwnd, skip_reason = self._attempt_brief_auto_focus(config)
                    if self._stop_event.is_set():
                        self._restore_previous_window(restore_hwnd)
                        break
                    if not ready:
                        with self._lock:
                            self._skipped_count += 1
                            skipped = self._skipped_count
                        self._emit(ActionSkippedEvent(reason=skip_reason, skipped_count=skipped))
                        if skip_reason == self.FULLSCREEN_GUARD_REASON:
                            if not fullscreen_pause_logged:
                                fullscreen_pause_logged = True
                                self._log(f"Skipped: {skip_reason}", level="info")
                        else:
                            fullscreen_pause_logged = False
                            self._log(f"Skipped: {skip_reason}", level="warn")
                        self._emit_stats()
                        continue
                    fullscreen_pause_logged = False
                    self._set_state(EngineState.RUNNING, "Sending input...")
                elif config.check_focus:
                    if not self._wait_for_focus(config):
                        break
                    self._set_state(EngineState.RUNNING, "Sending input...")

                if self._stop_event.is_set():
                    self._restore_previous_window(restore_hwnd)
                    break

                chosen = self._choose_action(actions, config)
                try:
                    if (
                        config.macro_trigger_mode == "AFK"
                        and config.active_macro_name
                        and callable(self._afk_macro_runner)
                    ):
                        executed, detail = self._afk_macro_runner(config, self._stop_event)
                    else:
                        executed, detail = self._execute_action(chosen, config)
                finally:
                    if restore_hwnd is not None:
                        self.release_all_keys()
                        self._restore_previous_window(restore_hwnd)

                if self._stop_event.is_set() and not executed:
                    break

                if executed:
                    with self._lock:
                        self._sent_count += 1
                        sent = self._sent_count
                    self._emit(ActionExecutedEvent(action_desc=detail, sent_count=sent))
                    self._log(f"Sent: {detail}", level="success")
                else:
                    with self._lock:
                        self._skipped_count += 1
                        skipped = self._skipped_count
                    self._emit(ActionSkippedEvent(reason=detail, skipped_count=skipped))
                    self._log(f"Skipped: {detail}", level="warn")
                self._emit_stats()

        except Exception as exc:
            if self._is_failsafe_exception(exc):
                stopped_by_failsafe = True
                self._log("Fail-safe triggered (cursor in screen corner). Stopped.", level="warn")
            else:
                terminal_error = str(exc) or type(exc).__name__
                self._log(f"Engine error: {terminal_error}", level="error")
        finally:
            self.release_all_keys()
            self._emit(CountdownEvent(remaining_sec=0, total_sec=1))
            with self._lock:
                self._worker = None
            if terminal_error is not None:
                self._set_state(EngineState.ERROR, terminal_error)
            elif stopped_by_failsafe:
                self._set_state(EngineState.IDLE, "Stopped (fail-safe)")
            else:
                self._set_state(EngineState.IDLE, "Idle")
                self._log("Stopped.", level="info")
            self._emit_stats()

    def trigger_once_sync(self, config: AppConfig) -> tuple[bool, str]:
        """Synchronously fire a single test action from the pool. Releases all keys in finally."""
        backend = self._get_input_backend()
        config.validate_or_raise(key_validator=lambda k: is_valid_key_name(k, backend))
        backend.FAILSAFE = bool(config.failsafe)

        restore_hwnd: Optional[int] = None
        local_cancel = threading.Event()
        if config.auto_focus_target:
            ready, restore_hwnd, reason = self._attempt_brief_auto_focus(
                config, cancel_event=local_cancel
            )
            if not ready:
                self._log(f"Test skipped: {reason}", level="warn")
                return False, reason
        elif config.check_focus:
            focused, _info = self._win32.is_target_focused(
                config.target_mode, config.target_process, config.target_title
            )
            if not focused:
                exists = self._win32.find_target_window(
                    config.target_mode, config.target_process, config.target_title
                )
                target_label = (
                    config.target_process if config.target_mode == "process" else config.target_title
                )
                reason = (
                    f"Target '{target_label}' not found"
                    if exists is None
                    else f"Target '{target_label}' is not focused"
                )
                self._log(f"Test skipped: {reason}", level="warn")
                return False, reason

        chosen = self._choose_action(config.get_effective_actions(), config)
        try:
            executed, detail = self._execute_action(chosen, config, cancel_event=local_cancel)
            if executed:
                self._log(f"Test sent: {detail}", level="success")
            else:
                self._log(f"Test skipped: {detail}", level="warn")
            return executed, detail
        except Exception as exc:
            msg = (
                "Fail-safe triggered during test"
                if self._is_failsafe_exception(exc)
                else f"Test error: {exc}"
            )
            self._log(msg, level="error")
            return False, msg
        finally:
            with self._input_lock:
                self.release_all_keys()
            if restore_hwnd is not None:
                self._restore_previous_window(restore_hwnd)

    def trigger_once(
        self,
        config: AppConfig,
        on_done: Optional[Callable[[bool, str], None]] = None,
    ) -> threading.Thread:
        """Fire a one-shot test action asynchronously so the UI remains responsive."""

        def _run() -> None:
            try:
                ok, detail = self.trigger_once_sync(config)
            except Exception as exc:
                ok, detail = False, str(exc)
                self._log(f"Test failed: {detail}", level="error")
            if on_done is not None:
                try:
                    on_done(ok, detail)
                except Exception:
                    pass

        t = threading.Thread(target=_run, name="AntiAFK-TestOnce", daemon=True)
        t.start()
        return t
