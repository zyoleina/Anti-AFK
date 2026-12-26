"""Lightweight JSON macro schema, atomic storage, cancellable playback, and polling Quick Record."""

from __future__ import annotations

import ctypes
from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Optional

from app.config import is_valid_key_name
from app import win32_utils

VALID_STEP_TYPES: frozenset[str] = frozenset(
    {"key_press", "key_hold", "mouse_click", "mouse_move", "scroll", "delay"}
)
VALID_MOUSE_BUTTONS: frozenset[str] = frozenset({"left", "right", "middle"})
VALID_TRIGGERS: frozenset[str] = frozenset({"Off", "AFK", "Interval", "Reconnect"})

MAX_MACRO_FILE_BYTES = 262_144  # 256 KB
MAX_MACRO_STEPS = 500

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_MOUSEEVENTF_WHEEL = 0x0800
_WHEEL_DELTA = 120

_POLL_KEY_VK_MAP: tuple[tuple[str, int], ...] = (
    ("space", 0x20),
    ("enter", 0x0D),
    ("tab", 0x09),
    ("shift", 0x10),
    ("ctrl", 0x11),
    ("alt", 0x12),
    ("up", 0x26),
    ("down", 0x28),
    ("left", 0x25),
    ("right", 0x27),
    *[(chr(c), ord(chr(c).upper())) for c in range(ord("a"), ord("z") + 1)],
    *[(str(d), ord(str(d))) for d in range(10)],
    *[(f"f{i}", 0x6F + i) for i in range(1, 13)],
)


class MacroValidationError(ValueError):
    """Raised when a macro schema or step is invalid."""


def _parse_finite_float(raw: Any, field_name: str) -> float:
    if isinstance(raw, bool):
        raise MacroValidationError(f"Macro step '{field_name}' cannot be a boolean.")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise MacroValidationError(f"Macro step '{field_name}' must be a number.") from exc
    if not math.isfinite(val):
        raise MacroValidationError(f"Macro step '{field_name}' must be a finite number.")
    return val


def _parse_strict_int(raw: Any, field_name: str) -> int:
    if isinstance(raw, bool) or isinstance(raw, float):
        raise MacroValidationError(f"Macro step '{field_name}' must be an integer.")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise MacroValidationError(f"Macro step '{field_name}' must be an integer.") from exc


@dataclass
class MacroStep:
    """Single atomic step inside a macro sequence."""

    type: str
    key: str = ""
    duration: float = 0.08
    button: str = "left"
    rel_x: int = 0
    rel_y: int = 0
    clicks: int = 1
    seconds: float = 0.25

    def to_dict(self) -> dict[str, Any]:
        if self.type == "key_press":
            return {"type": "key_press", "key": self.key, "duration": round(float(self.duration), 3)}
        if self.type == "key_hold":
            return {"type": "key_hold", "key": self.key, "duration": round(float(self.duration), 3)}
        if self.type == "mouse_click":
            return {
                "type": "mouse_click",
                "button": self.button,
                "rel_x": int(self.rel_x),
                "rel_y": int(self.rel_y),
            }
        if self.type == "mouse_move":
            return {"type": "mouse_move", "rel_x": int(self.rel_x), "rel_y": int(self.rel_y)}
        if self.type == "scroll":
            return {"type": "scroll", "clicks": int(self.clicks)}
        if self.type == "delay":
            return {"type": "delay", "seconds": round(float(self.seconds), 3)}
        return asdict(self)

    def summary(self) -> str:
        if self.type == "key_press":
            return f"key_press({self.key}, {self.duration:.2f}s)"
        if self.type == "key_hold":
            return f"key_hold({self.key}, {self.duration:.2f}s)"
        if self.type == "mouse_click":
            return f"mouse_click({self.button} @ {self.rel_x},{self.rel_y})"
        if self.type == "mouse_move":
            return f"mouse_move({self.rel_x},{self.rel_y})"
        if self.type == "scroll":
            return f"scroll({self.clicks:+d})"
        if self.type == "delay":
            return f"delay({self.seconds:.2f}s)"
        return self.type

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MacroStep":
        if not isinstance(data, dict):
            raise MacroValidationError("Macro step must be a JSON object.")
        stype = str(data.get("type", "")).strip().lower()
        if stype not in VALID_STEP_TYPES:
            raise MacroValidationError(f"Unsupported macro step type: '{stype}'.")
        return cls(
            type=stype,
            key=str(data.get("key", "")).strip().lower(),
            duration=_parse_finite_float(data.get("duration", 0.08), "duration"),
            button=str(data.get("button", "left")).strip().lower(),
            rel_x=_parse_strict_int(data.get("rel_x", 0), "rel_x"),
            rel_y=_parse_strict_int(data.get("rel_y", 0), "rel_y"),
            clicks=_parse_strict_int(data.get("clicks", 1), "clicks"),
            seconds=_parse_finite_float(data.get("seconds", 0.25), "seconds"),
        )


@dataclass
class MacroDefinition:
    """Named macro definition persisted as JSON in macros/."""

    name: str
    steps: list[MacroStep] = field(default_factory=list)
    trigger: str = "Off"
    version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "name": self.name,
            "trigger": self.trigger,
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MacroDefinition":
        if not isinstance(data, dict):
            raise MacroValidationError("Macro JSON root must be an object.")
        name = sanitize_macro_name(str(data.get("name", "")).strip())
        if not name:
            raise MacroValidationError("Macro name is empty or uses a reserved/invalid filename.")
        raw_steps = data.get("steps", [])
        if not isinstance(raw_steps, list):
            raise MacroValidationError("Macro steps must be a list.")
        if len(raw_steps) > MAX_MACRO_STEPS:
            raise MacroValidationError(f"Macro exceeds maximum step limit ({MAX_MACRO_STEPS}).")
        steps = [MacroStep.from_dict(item) for item in raw_steps]
        trigger = str(data.get("trigger", "Off")).strip()
        if trigger not in VALID_TRIGGERS:
            trigger = "Off"
        version = _parse_strict_int(data.get("version", 1), "version")
        return cls(name=name, steps=steps, trigger=trigger, version=version)


def sanitize_macro_name(name: str) -> str:
    """Sanitize a macro filename stem, rejecting dots/traversal and Windows reserved device names."""
    if not isinstance(name, str):
        return ""
    raw = name.strip()
    if raw in (".", "..") or ".." in raw:
        return ""
    cleaned = _SAFE_NAME_RE.sub("", raw)[:48].strip(" .")
    if not cleaned or cleaned in (".", "..") or ".." in cleaned:
        return ""
    base_stem = cleaned.split(".", 1)[0].strip().upper()
    if base_stem in _WINDOWS_RESERVED_NAMES:
        return ""
    return cleaned


def validate_macro(
    macro: MacroDefinition,
    key_validator: Optional[Callable[[str], bool]] = None,
) -> list[str]:
    """Validate macro definition and return error strings (empty if valid)."""
    errors: list[str] = []
    check_key = key_validator or is_valid_key_name
    if not sanitize_macro_name(macro.name):
        errors.append("Macro name cannot be empty or use reserved characters/names.")
    if macro.trigger not in VALID_TRIGGERS:
        errors.append(f"Invalid macro trigger: '{macro.trigger}'.")
    if len(macro.steps) > MAX_MACRO_STEPS:
        errors.append(f"Macro exceeds maximum step limit ({MAX_MACRO_STEPS}).")
    for idx, step in enumerate(macro.steps[:MAX_MACRO_STEPS], start=1):
        if step.type not in VALID_STEP_TYPES:
            errors.append(f"Step {idx}: unknown type '{step.type}'.")
            continue
        if step.type in ("key_press", "key_hold"):
            if not step.key or not check_key(step.key):
                errors.append(f"Step {idx}: invalid key '{step.key}'.")
            dur = float(step.duration)
            if not math.isfinite(dur) or not (0.01 <= dur <= 30.0):
                errors.append(f"Step {idx}: duration must be 0.01–30.0s.")
        elif step.type == "mouse_click":
            if step.button not in VALID_MOUSE_BUTTONS:
                errors.append(f"Step {idx}: invalid mouse button '{step.button}'.")
            if isinstance(step.rel_x, bool) or isinstance(step.rel_y, bool) or step.rel_x < 0 or step.rel_y < 0:
                errors.append(f"Step {idx}: coordinates must be non-negative.")
        elif step.type == "mouse_move":
            if isinstance(step.rel_x, bool) or isinstance(step.rel_y, bool) or step.rel_x < 0 or step.rel_y < 0:
                errors.append(f"Step {idx}: coordinates must be non-negative.")
        elif step.type == "scroll":
            if isinstance(step.clicks, bool) or not (-50 <= int(step.clicks) <= 50) or int(step.clicks) == 0:
                errors.append(f"Step {idx}: scroll clicks must be between -50 and 50 (non-zero).")
        elif step.type == "delay":
            secs = float(step.seconds)
            if not math.isfinite(secs) or not (0.01 <= secs <= 300.0):
                errors.append(f"Step {idx}: delay must be 0.01–300.0s.")
    return errors


def _macro_file_path(macros_dir: Path, name: str) -> Path:
    safe = sanitize_macro_name(name)
    if not safe:
        raise MacroValidationError("Macro name is empty or invalid.")
    base = Path(macros_dir).resolve()
    target = (base / f"{safe}.json").resolve()
    if not target.is_relative_to(base):
        raise MacroValidationError("Macro path escapes macros directory.")
    return Path(macros_dir) / f"{safe}.json"


def save_macro(macro: MacroDefinition, macros_dir: Path) -> Path:
    """Atomically save a MacroDefinition to macros/<name>.json."""
    errors = validate_macro(macro)
    if errors:
        raise MacroValidationError("; ".join(errors))
    target = _macro_file_path(macros_dir, macro.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(macro.to_dict(), indent=2) + "\n"
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
        return target
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def load_macro(path: Path) -> MacroDefinition:
    """Load and validate a MacroDefinition from a JSON file (256 KB max)."""
    p = Path(path)
    size = p.stat().st_size
    if size > MAX_MACRO_FILE_BYTES:
        raise MacroValidationError(
            f"Macro file exceeds {MAX_MACRO_FILE_BYTES} bytes limit ({size} bytes)."
        )
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MacroValidationError(f"Malformed macro JSON: {exc}") from exc
    macro = MacroDefinition.from_dict(data)
    errors = validate_macro(macro)
    if errors:
        raise MacroValidationError("; ".join(errors))
    return macro


def list_macros(macros_dir: Path) -> list[MacroDefinition]:
    """List all valid macros inside macros/ sorted by name."""
    folder = Path(macros_dir)
    if not folder.is_dir():
        return []
    result: list[MacroDefinition] = []
    for path in sorted(folder.glob("*.json")):
        try:
            result.append(load_macro(path))
        except Exception:
            continue
    return result


def delete_macro(name: str, macros_dir: Path) -> bool:
    try:
        path = _macro_file_path(macros_dir, name)
        if path.is_file():
            path.unlink()
            return True
    except Exception:
        pass
    return False


def export_macro(macro: MacroDefinition, dst_path: Path) -> Path:
    """Export macro JSON atomically to any user-selected path."""
    errors = validate_macro(macro)
    if errors:
        raise MacroValidationError("; ".join(errors))
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(macro.to_dict(), indent=2) + "\n"
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".macro_exp.", suffix=".tmp", dir=str(dst.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
        os.replace(tmp_path, dst)
        return dst
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def import_macro(src_path: Path, macros_dir: Path) -> MacroDefinition:
    """Import and validate a macro JSON file into macros/."""
    macro = load_macro(Path(src_path))
    save_macro(macro, macros_dir)
    return macro


def _send_wheel_scroll(clicks: int) -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, int(clicks) * _WHEEL_DELTA, 0)
    except Exception:
        pass


class MacroPlayer:
    """Executes MacroDefinition steps with instant stop_event cancellation and key safety."""

    def __init__(
        self,
        *,
        input_backend: Any = None,
        win32_backend: Any = None,
        on_synthetic_input: Optional[Callable[[], None]] = None,
        input_lock: Optional[threading.RLock] = None,
    ) -> None:
        self._input = input_backend
        self._win32 = win32_backend or win32_utils
        self._on_synthetic = on_synthetic_input
        self._input_lock = input_lock or threading.RLock()
        self._active_keys_lock = threading.Lock()
        self._active_keys: set[str] = set()

    def _get_input(self) -> Any:
        if self._input is None:
            import pydirectinput  # type: ignore

            self._input = pydirectinput
        return self._input

    def _notify_synthetic(self) -> None:
        if callable(self._on_synthetic):
            try:
                self._on_synthetic()
            except Exception:
                pass

    def release_all_keys(self) -> list[str]:
        with self._active_keys_lock:
            keys = list(self._active_keys)
            self._active_keys.clear()
        if not keys:
            return []
        released: list[str] = []
        try:
            backend = self._get_input()
        except Exception:
            return []
        for k in keys:
            try:
                self._notify_synthetic()
                backend.keyUp(k)
                released.append(k)
            except Exception:
                pass
        return released

    def _is_target_focused(self, target_hwnd: Optional[int]) -> bool:
        """Verify target window is foreground when target_hwnd and get_foreground_hwnd are available."""
        if not target_hwnd:
            return True
        get_fg = getattr(self._win32, "get_foreground_hwnd", None)
        if not callable(get_fg):
            return True
        try:
            fg_hwnd = get_fg()
        except Exception:
            return False
        return bool(fg_hwnd and int(fg_hwnd) == int(target_hwnd))

    def run_sync(
        self,
        macro: MacroDefinition,
        stop_event: threading.Event,
        target_hwnd: Optional[int] = None,
    ) -> tuple[bool, str]:
        """Execute all macro steps synchronously until done or stop_event is set."""
        backend = self._get_input()
        errors = validate_macro(macro, key_validator=lambda k: is_valid_key_name(k, backend))
        if errors:
            return False, errors[0]
        if not macro.steps:
            return False, f"Macro '{macro.name}' has no steps."

        executed_steps = 0
        try:
            for step in macro.steps:
                if stop_event.is_set():
                    return False, f"Macro '{macro.name}' cancelled after {executed_steps} step(s)."

                if step.type != "delay" and not self._is_target_focused(target_hwnd):
                    self.release_all_keys()
                    return (
                        False,
                        f"Macro '{macro.name}' aborted after {executed_steps} step(s): target window lost focus.",
                    )

                if step.type in ("key_press", "key_hold"):
                    with self._input_lock:
                        with self._active_keys_lock:
                            self._active_keys.add(step.key)
                        self._notify_synthetic()
                        backend.keyDown(step.key)
                        try:
                            cancelled = stop_event.wait(timeout=max(0.01, float(step.duration)))
                        finally:
                            with self._active_keys_lock:
                                self._active_keys.discard(step.key)
                            self._notify_synthetic()
                            backend.keyUp(step.key)
                    if cancelled:
                        return False, f"Macro '{macro.name}' cancelled mid-key."
                elif step.type == "mouse_click":
                    if not target_hwnd:
                        return False, "Macro mouse_click skipped: target window unavailable."
                    pt = self._win32.client_relative_to_screen(target_hwnd, step.rel_x, step.rel_y)
                    if pt is None:
                        return (
                            False,
                            f"Macro mouse_click ({step.rel_x},{step.rel_y}) outside target client rect.",
                        )
                    with self._input_lock:
                        self._notify_synthetic()
                        backend.click(x=pt[0], y=pt[1], button=step.button)
                elif step.type == "mouse_move":
                    if not target_hwnd:
                        return False, "Macro mouse_move skipped: target window unavailable."
                    pt = self._win32.client_relative_to_screen(target_hwnd, step.rel_x, step.rel_y)
                    if pt is None:
                        return (
                            False,
                            f"Macro mouse_move ({step.rel_x},{step.rel_y}) outside target client rect.",
                        )
                    with self._input_lock:
                        self._notify_synthetic()
                        move_fn = getattr(backend, "moveTo", None)
                        if callable(move_fn):
                            move_fn(pt[0], pt[1])
                elif step.type == "scroll":
                    with self._input_lock:
                        self._notify_synthetic()
                        scroll_fn = getattr(backend, "scroll", None)
                        if callable(scroll_fn):
                            scroll_fn(int(step.clicks))
                        else:
                            _send_wheel_scroll(int(step.clicks))
                elif step.type == "delay":
                    if stop_event.wait(timeout=max(0.01, float(step.seconds))):
                        return False, f"Macro '{macro.name}' cancelled during delay."

                executed_steps += 1
            return True, f"Macro '{macro.name}' completed ({executed_steps} step(s))."
        except Exception as exc:
            return False, f"Macro '{macro.name}' error: {exc}"
        finally:
            self.release_all_keys()


class MacroRecorder:
    """Lightweight polling-based Quick Recorder (zero DLL injection / hooks)."""

    POLL_INTERVAL = 0.025

    def __init__(
        self,
        *,
        target_hwnd_getter: Callable[[], Optional[int]],
        on_finished: Optional[Callable[[list[MacroStep]], None]] = None,
        foreground_hwnd_getter: Optional[Callable[[], Optional[int]]] = None,
        on_step_limit: Optional[Callable[[str], None]] = None,
        user32_backend: Any = None,
        win32_backend: Any = None,
        grace_sec: float = 0.35,
    ) -> None:
        self._target_hwnd_getter = target_hwnd_getter
        self._on_finished = on_finished
        self._foreground_hwnd_getter = foreground_hwnd_getter
        self._on_step_limit = on_step_limit
        self._user32_override = user32_backend
        self._win32 = win32_backend or win32_utils
        self._grace_sec = max(0.0, float(grace_sec))
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._steps: list[MacroStep] = []
        self._step_limit_warned = False

    def _is_target_foreground(self) -> bool:
        target_hwnd = self._target_hwnd_getter()
        if not target_hwnd:
            return False
        if self._foreground_hwnd_getter is not None:
            fg_hwnd = self._foreground_hwnd_getter()
        else:
            fg = self._win32.get_foreground_window_info()
            fg_hwnd = fg.hwnd if fg is not None else None
        return bool(fg_hwnd and int(fg_hwnd) == int(target_hwnd))

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._steps = []
            self._step_limit_warned = False
            self._thread = threading.Thread(
                target=self._poll_loop, name="AntiAFK-MacroRec", daemon=True
            )
            self._thread.start()
            return True

    def stop(self) -> list[MacroStep]:
        self._stop_event.set()
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        with self._lock:
            return list(self._steps)

    def _poll_loop(self) -> None:
        if self._user32_override is not None:
            user32 = self._user32_override
        else:
            if sys.platform != "win32":
                return
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
            user32.GetAsyncKeyState.restype = ctypes.c_short

        key_down_since: dict[str, float] = {}
        mouse_down_prev = {"left": False, "right": False}
        last_event_ts = time.monotonic()

        # Brief grace wait so the start-recording hotkey itself isn't recorded
        if self._grace_sec > 0 and self._stop_event.wait(timeout=self._grace_sec):
            return

        while not self._stop_event.is_set():
            now = time.monotonic()
            target_focused = self._is_target_foreground()
            # Poll keyboard keys (only record when target window is focused)
            for name, vk in _POLL_KEY_VK_MAP:
                pressed = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                if pressed and name not in key_down_since:
                    if target_focused:
                        key_down_since[name] = now
                elif not pressed and name in key_down_since:
                    down_t = key_down_since.pop(name)
                    if target_focused:
                        dur = max(0.03, min(10.0, now - down_t))
                        gap = down_t - last_event_ts
                        if self._append_step_with_gap(
                            gap,
                            MacroStep(
                                type="key_hold" if dur >= 0.25 else "key_press",
                                key=name,
                                duration=round(dur, 2),
                            ),
                        ):
                            last_event_ts = now

            # Poll mouse buttons (capture window-relative coords inside target only when focused)
            for btn_name, vk in (("left", 0x01), ("right", 0x02)):
                pressed = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                if target_focused and pressed and not mouse_down_prev[btn_name]:
                    hwnd = self._target_hwnd_getter()
                    pos = self._win32.get_cursor_pos()
                    if hwnd and pos is not None:
                        rel = self._win32.screen_to_client_relative(hwnd, pos[0], pos[1])
                        if rel is not None:
                            gap = now - last_event_ts
                            if self._append_step_with_gap(
                                gap,
                                MacroStep(
                                    type="mouse_click",
                                    button=btn_name,
                                    rel_x=rel[0],
                                    rel_y=rel[1],
                                ),
                            ):
                                last_event_ts = now
                mouse_down_prev[btn_name] = pressed

            self._stop_event.wait(timeout=self.POLL_INTERVAL)

        if callable(self._on_finished):
            with self._lock:
                captured = list(self._steps)
            try:
                self._on_finished(captured)
            except Exception:
                pass

    def _append_step_with_gap(self, gap_sec: float, step: MacroStep) -> bool:
        """Append step (and optional auto-delay) without exceeding MAX_MACRO_STEPS or leaving orphan delays."""
        appended = False
        limit_hit = False
        should_warn = False

        with self._lock:
            cur_len = len(self._steps)
            if cur_len >= MAX_MACRO_STEPS:
                limit_hit = True
            else:
                needs_delay = bool(self._steps) and gap_sec >= 0.08
                if needs_delay:
                    if cur_len + 2 <= MAX_MACRO_STEPS:
                        self._steps.append(
                            MacroStep(type="delay", seconds=round(min(30.0, gap_sec), 2))
                        )
                        self._steps.append(step)
                        appended = True
                    else:
                        # At MAX_MACRO_STEPS - 1: skip auto-delay cleanly so we never hit 501 or leave an orphan delay
                        self._steps.append(step)
                        appended = True
                        limit_hit = True
                else:
                    self._steps.append(step)
                    appended = True

                if len(self._steps) >= MAX_MACRO_STEPS:
                    limit_hit = True

            if limit_hit and not self._step_limit_warned:
                self._step_limit_warned = True
                should_warn = True

        if limit_hit:
            self._stop_event.set()
        if should_warn and callable(self._on_step_limit):
            try:
                self._on_step_limit(
                    f"Quick Record stopped: reached maximum limit of {MAX_MACRO_STEPS} steps."
                )
            except Exception:
                pass
        return appended
