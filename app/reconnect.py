"""Optional Beta Reconnect Monitor (single target process, strict URL validation & retry cap)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import re
import threading
import time
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

from app import win32_utils

ALLOWED_RECONNECT_PREFIXES: tuple[str, ...] = (
    "roblox://",
    "https://www.roblox.com/games/",
)

_HTTPS_GAME_PATH_RE = re.compile(r"^/games/\d+(?:/[A-Za-z0-9._~%-]*)?$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_ALLOWED_START_PARAMS = frozenset({"placeid", "gameinstanceid", "launchdata", "linkcode"})
_ALLOWED_GAME_PAGE_PARAMS = frozenset(
    {"privateserverlinkcode", "gameinstanceid", "launchdata", "linkcode"}
)


def _validate_start_query(raw_query: str) -> bool:
    """Validate query params for /games/start, roblox://placeId=..., and roblox://experiences/start."""
    if not raw_query:
        return False
    try:
        parsed_qs = parse_qs(raw_query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    if not parsed_qs:
        return False

    seen_place_id = False
    for key, values in parsed_qs.items():
        if len(values) != 1:
            return False
        k_low = key.lower()
        val = values[0]
        if k_low not in _ALLOWED_START_PARAMS:
            return False
        if k_low == "placeid":
            if not val.isascii() or not val.isdigit():
                return False
            seen_place_id = True
        elif k_low in ("gameinstanceid", "linkcode"):
            if not _SAFE_TOKEN_RE.fullmatch(val):
                return False
        elif k_low == "launchdata":
            if len(val) > 512 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in val):
                return False
    return seen_place_id


def is_valid_reconnect_url(url: str) -> bool:
    """Strictly validate official Roblox game/deeplink launch URLs."""
    if not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned:
        return False
    # Reject whitespace, ASCII control chars, quotes, or backslashes
    if any(
        ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F or ch in ('"', "'", "\\")
        for ch in cleaned
    ):
        return False

    try:
        parsed = urlparse(cleaned)
    except Exception:
        return False

    # Never allow userinfo or fragments
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        return False

    scheme = (parsed.scheme or "").lower()
    if scheme == "https":
        if (parsed.hostname or "").lower() != "www.roblox.com":
            return False
        if parsed.port is not None or ":" in parsed.netloc:
            return False
        lower_path = parsed.path.lower()
        if ".." in parsed.path or "%2e" in lower_path or "%2f" in lower_path or "%5c" in lower_path:
            return False

        if parsed.path == "/games/start":
            return _validate_start_query(parsed.query)

        if _HTTPS_GAME_PATH_RE.fullmatch(parsed.path):
            if not parsed.query:
                return True
            try:
                qs = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            except ValueError:
                return False
            for key, values in qs.items():
                if len(values) != 1:
                    return False
                k_low = key.lower()
                val = values[0]
                if k_low not in _ALLOWED_GAME_PAGE_PARAMS:
                    return False
                if k_low == "launchdata":
                    if len(val) > 512 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in val):
                        return False
                elif not _SAFE_TOKEN_RE.fullmatch(val):
                    return False
            return True
        return False

    if scheme == "roblox":
        if ".." in parsed.path or ".." in parsed.netloc:
            return False
        netloc = parsed.netloc
        # Format 1: roblox://placeId=<digits>[&gameInstanceId=...&launchData=...&linkCode=...]
        if not parsed.path and not parsed.query and netloc.lower().startswith("placeid="):
            return _validate_start_query(netloc)
        # Format 2: roblox://experiences/start?placeId=<digits>[&...]
        if netloc.lower() == "experiences" and parsed.path == "/start":
            return _validate_start_query(parsed.query)
        return False

    return False


class RetryBudget:
    """Sliding-window retry cap (default: max 3 retries per 15 minutes)."""

    def __init__(
        self,
        max_retries: int = 3,
        window_sec: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_retries = max(1, int(max_retries))
        self.window_sec = max(1.0, float(window_sec))
        self._clock = clock
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_sec
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()

    def can_retry(self) -> bool:
        with self._lock:
            self._prune(self._clock())
            return len(self._timestamps) < self.max_retries

    def consume(self) -> bool:
        with self._lock:
            now = self._clock()
            self._prune(now)
            if len(self._timestamps) >= self.max_retries:
                return False
            self._timestamps.append(now)
            return True

    def remaining(self) -> int:
        with self._lock:
            self._prune(self._clock())
            return max(0, self.max_retries - len(self._timestamps))

    def reset(self) -> None:
        with self._lock:
            self._timestamps.clear()


def capture_disconnect_reference_crop(hwnd: int, out_path: Path) -> tuple[bool, str]:
    """Capture center crop of target window as a reference disconnect banner template."""
    rect = win32_utils.get_client_rect_screen(hwnd)
    if rect is None:
        return False, "Target window client area unavailable."
    try:
        from PIL import ImageGrab

        left, top, right, bottom = rect
        w = right - left
        h = bottom - top
        # Center 36% x 22% region where Roblox disconnect dialog typically appears
        cx0 = left + int(w * 0.32)
        cy0 = top + int(h * 0.39)
        cx1 = left + int(w * 0.68)
        cy1 = top + int(h * 0.61)
        shot = ImageGrab.grab(bbox=(cx0, cy0, cx1, cy1)).convert("L").resize((96, 48))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shot.save(out_path, format="PNG")
        return True, f"Saved disconnect reference crop to {out_path.name}."
    except Exception as exc:
        return False, f"Could not capture reference crop: {exc}"


def matches_disconnect_crop(hwnd: int, ref_path: Path, threshold: float = 14.0) -> bool:
    """Compare live center crop against saved reference crop (mean abs pixel diff)."""
    if not ref_path.is_file():
        return False
    rect = win32_utils.get_client_rect_screen(hwnd)
    if rect is None:
        return False
    try:
        from PIL import Image, ImageChops, ImageGrab, ImageStat

        left, top, right, bottom = rect
        w = right - left
        h = bottom - top
        cx0 = left + int(w * 0.32)
        cy0 = top + int(h * 0.39)
        cx1 = left + int(w * 0.68)
        cy1 = top + int(h * 0.61)
        live = ImageGrab.grab(bbox=(cx0, cy0, cx1, cy1)).convert("L").resize((96, 48))
        with Image.open(ref_path) as ref_raw:
            ref = ref_raw.convert("L").resize((96, 48))
        diff = ImageChops.difference(live, ref)
        mean_diff = float(ImageStat.Stat(diff).mean[0])
        return mean_diff <= threshold
    except Exception:
        return False


@dataclass(frozen=True)
class ReconnectConfig:
    enabled: bool = False
    target_url: str = ""
    target_mode: str = "process"
    target_process: str = "RobloxPlayerBeta.exe"
    target_title: str = "Roblox"
    use_crop_check: bool = False
    crop_path: Optional[Path] = None
    max_retries: int = 3
    window_minutes: int = 15
    poll_interval_sec: float = 4.0
    cooldown_sec: float = 30.0


class ReconnectMonitor:
    """Watches the single target Roblox process while AFK is active and relaunches safely."""

    def __init__(
        self,
        *,
        on_log: Optional[Callable[[str], None]] = None,
        on_relaunch: Optional[Callable[[str], None]] = None,
        find_window_fn: Callable[[str, str, str], Optional[win32_utils.WindowInfo]] = win32_utils.find_target_window,
        is_target_hidden_fn: Optional[Callable[[], bool]] = None,
        launcher_fn: Optional[Callable[[str], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._on_log = on_log
        self._on_relaunch = on_relaunch
        self._find_window = find_window_fn
        self._is_target_hidden = is_target_hidden_fn
        self._launcher = launcher_fn or (lambda url: os.startfile(url))  # type: ignore[attr-defined]
        self._clock = clock

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._budget = RetryBudget(max_retries=3, window_sec=900.0, clock=clock)

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def start(self, cfg: ReconnectConfig) -> tuple[bool, str]:
        self.stop()
        if not cfg.enabled:
            return False, "Reconnect monitor is disabled."
        if not is_valid_reconnect_url(cfg.target_url):
            return (
                False,
                "Reconnect URL must start with roblox:// or https://www.roblox.com/games/.",
            )

        self._budget = RetryBudget(
            max_retries=cfg.max_retries,
            window_sec=cfg.window_minutes * 60.0,
            clock=self._clock,
        )
        self._stop_event.clear()
        with self._lock:
            self._thread = threading.Thread(
                target=self._watch_loop,
                args=(cfg,),
                name="AntiAFK-Reconnect",
                daemon=True,
            )
            self._thread.start()
        return True, "Beta reconnect monitor active."

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def attempt_relaunch(self, url: str, reason: str) -> tuple[bool, str]:
        """Validate URL + enforce retry cap before launching Roblox."""
        if not is_valid_reconnect_url(url):
            return False, "Blocked reconnect launch: invalid Roblox URL."
        if not self._budget.consume():
            return (
                False,
                f"Reconnect retry limit reached ({self._budget.max_retries} retries in window); pausing relaunches.",
            )
        try:
            self._launcher(url.strip())
        except Exception as exc:
            return False, f"Reconnect launch failed: {exc}"

        rem = self._budget.remaining()
        msg = f"Reconnect triggered ({reason}). Launched target URL ({rem} retries left in window)."
        self._log(msg)
        if callable(self._on_relaunch):
            try:
                self._on_relaunch(reason)
            except Exception:
                pass
        return True, msg

    def _watch_loop(self, cfg: ReconnectConfig) -> None:
        saw_target = False
        while not self._stop_event.is_set():
            win = self._find_window(cfg.target_mode, cfg.target_process, cfg.target_title)
            if win is not None:
                saw_target = True
                if cfg.use_crop_check and cfg.crop_path is not None:
                    if matches_disconnect_crop(win.hwnd, cfg.crop_path):
                        ok, msg = self.attempt_relaunch(cfg.target_url, "disconnect banner detected")
                        if not ok:
                            self._log(msg)
                            if not self._budget.can_retry():
                                break
                        if self._stop_event.wait(timeout=cfg.cooldown_sec):
                            break
            elif callable(self._is_target_hidden) and self._is_target_hidden():
                # Target Roblox window is intentionally hidden (SW_HIDE) and still alive;
                # never mistake intentional hiding for a process exit.
                saw_target = True
            elif saw_target:
                ok, msg = self.attempt_relaunch(cfg.target_url, "target process exited")
                if not ok:
                    self._log(msg)
                    if not self._budget.can_retry():
                        break
                saw_target = False
                if self._stop_event.wait(timeout=cfg.cooldown_sec):
                    break

            if self._stop_event.wait(timeout=max(1.0, cfg.poll_interval_sec)):
                break
