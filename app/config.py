"""Configuration schema, validation, and atomic JSON persistence."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable, Optional

BUILTIN_ACTIONS: tuple[str, ...] = (
    "space",
    "nudge (a/d)",
    "nudge (w/s)",
    "left_click",
    "right_click",
)
SPECIAL_ACTIONS: frozenset[str] = frozenset(
    {"nudge (a/d)", "nudge (w/s)", "left_click", "right_click"}
)
CLICK_ACTIONS: frozenset[str] = frozenset({"left_click", "right_click"})

TARGET_MODES: tuple[str, ...] = ("process", "title")
SAFE_CLICK_MODES: tuple[str, ...] = ("cursor_in_window", "relative_coord")
BACKDROP_STYLES: tuple[str, ...] = ("Acrylic", "Mica", "Solid Dark")
OVERLAY_POSITIONS: tuple[str, ...] = (
    "Top-Right",
    "Top-Left",
    "Bottom-Left",
    "Bottom-Right",
    "Follow Cursor",
)
MACRO_TRIGGER_MODES: tuple[str, ...] = ("Off", "AFK", "Interval", "Reconnect")
CPU_LIMIT_PRESETS: tuple[int, ...] = (0, 20, 35, 50)
FPS_CAP_PRESETS: tuple[int, ...] = (5, 10, 15, 30, 60, 120, 240)

MIN_INTERVAL_SEC = 1
MAX_INTERVAL_SEC = 86_400
MIN_HOLD_SEC = 0.01
MAX_HOLD_SEC = 2.0
MIN_OPACITY = 0.85
MAX_OPACITY = 1.0
MIN_FROST_TINT = 0.15
MAX_FROST_TINT = 0.90
DEFAULT_FROST_TINT = 0.60
MIN_HEARTBEAT_MIN = 5
MAX_HEARTBEAT_MIN = 1440
MIN_SMART_DEFER_SEC = 10
MAX_SMART_DEFER_SEC = 300
ANTI_PATTERN_PROFILES: tuple[str, ...] = (
    "standard",
    "static_trading",
    "simulator",
    "obby_platformer",
)
DISCONNECT_DETECTION_MODES: tuple[str, ...] = ("crop", "ocr")

INTERVAL_PRESETS: tuple[tuple[str, int, int], ...] = (
    ("5-8s", 5, 8),
    ("3-5m", 180, 300),
    ("8-13m", 480, 780),
    ("14-17m", 840, 1020),
)

FALLBACK_VALID_KEYS: frozenset[str] = frozenset(
    {
        "space",
        "enter",
        "tab",
        "esc",
        "backspace",
        "shift",
        "ctrl",
        "alt",
        "up",
        "down",
        "left",
        "right",
        *[chr(c) for c in range(ord("a"), ord("z") + 1)],
        *[str(d) for d in range(10)],
        *[f"f{i}" for i in range(1, 25)],
    }
)


class ConfigValidationError(ValueError):
    """Raised when one or more configuration fields are invalid."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def is_valid_key_name(key: str, pydirectinput_mod: Any = None) -> bool:
    """Validate a keyboard key name using pydirectinput with fallback."""
    cleaned = key.strip().lower()
    if not cleaned:
        return False

    mod = pydirectinput_mod
    if mod is None:
        try:
            import pydirectinput as _pdi  # type: ignore

            mod = _pdi
        except Exception:
            mod = None

    if mod is not None:
        validator = getattr(mod, "is_valid_key", None)
        if callable(validator):
            try:
                return bool(validator(cleaned))
            except Exception:
                pass
        mapping = getattr(mod, "KEYBOARD_MAPPING", None)
        if isinstance(mapping, dict):
            return cleaned in mapping

    return cleaned in FALLBACK_VALID_KEYS


def is_valid_action_name(action: str, key_validator: Optional[Callable[[str], bool]] = None) -> bool:
    """Check whether an action name is a supported special action or valid key."""
    cleaned = action.strip().lower()
    if not cleaned:
        return False
    if cleaned in SPECIAL_ACTIONS:
        return True
    check = key_validator or is_valid_key_name
    return bool(check(cleaned))


@dataclass
class AppConfig:
    """Persistent user configuration for Roblox Anti-AFK."""

    actions: list[str] = field(default_factory=lambda: ["space"])
    use_custom_key: bool = False
    custom_key: str = ""
    interval_min: int = 480
    interval_max: int = 780
    hold_min: float = 0.08
    hold_max: float = 0.18
    safe_click_mode: str = "cursor_in_window"
    click_rel_x: Optional[int] = None
    click_rel_y: Optional[int] = None
    target_mode: str = "process"
    target_process: str = "RobloxPlayerBeta.exe"
    target_title: str = "Roblox"
    check_focus: bool = True
    auto_focus_target: bool = False
    user_safe_enabled: bool = False
    user_safe_idle_sec: int = 15
    smart_defer_enabled: bool = True
    smart_defer_min_sec: int = 30
    smart_defer_max_sec: int = 60
    anti_pattern_profile: str = "standard"
    hotkey: str = "F8"
    hide_window_hotkey: str = ""
    macro_record_hotkey: str = "Ctrl+Shift+R"
    failsafe: bool = False
    backdrop_style: str = "Acrylic"
    window_opacity: float = 0.96
    frost_tint_opacity: float = DEFAULT_FROST_TINT
    always_on_top: bool = False
    show_mini_overlay: bool = False
    overlay_position: str = "Top-Right"
    minimize_to_tray: bool = True
    start_minimized: bool = False
    # System tools (single target process)
    ram_auto_clean: bool = False
    ram_clean_interval_sec: int = 300
    ram_clean_threshold_mb: int = 750
    cpu_limit_percent: int = 0
    # Overnight Mode
    keep_awake_enabled: bool = False
    fullscreen_guard_enabled: bool = True
    mute_target_audio: bool = False
    # Macros
    active_macro_name: str = ""
    macro_trigger_mode: str = "Off"
    macro_interval_sec: int = 120
    # Discord Webhooks
    webhook_url: str = ""
    webhook_session: bool = True
    webhook_afk_action: bool = False
    webhook_ram_cleaner: bool = False
    webhook_reconnect: bool = True
    webhook_macro: bool = False
    webhook_heartbeat_enabled: bool = False
    webhook_heartbeat_minutes: int = 30
    webhook_heartbeat_snapshot: bool = False
    # Beta Reconnect Monitor (default OFF)
    reconnect_enabled: bool = False
    reconnect_url: str = ""
    reconnect_use_crop: bool = False
    disconnect_detection_mode: str = "crop"
    reconnect_max_retries: int = 3
    reconnect_window_minutes: int = 15

    def get_effective_actions(self) -> list[str]:
        """Return deduplicated list of enabled actions including optional custom key."""
        result: list[str] = []
        seen: set[str] = set()
        for act in self.actions:
            norm = str(act).strip().lower()
            if norm and norm not in seen:
                seen.add(norm)
                result.append(norm)
        if self.use_custom_key:
            custom = self.custom_key.strip().lower()
            if custom and custom not in seen:
                seen.add(custom)
                result.append(custom)
        return result

    def validate(
        self,
        key_validator: Optional[Callable[[str], bool]] = None,
        hotkey_validator: Optional[Callable[[str], bool]] = None,
    ) -> list[str]:
        """Return a list of human-readable validation error strings (empty if valid)."""
        errors: list[str] = []
        check_key = key_validator or is_valid_key_name

        # Actions validation
        if not isinstance(self.actions, list):
            errors.append("Actions must be a list.")
        else:
            for item in self.actions:
                if not isinstance(item, str) or not is_valid_action_name(item, check_key):
                    errors.append(f"Invalid action or key: '{item}'.")

        if self.use_custom_key:
            custom = self.custom_key.strip().lower()
            if not custom:
                errors.append("Custom key is enabled but empty.")
            elif not check_key(custom):
                errors.append(f"Invalid custom key: '{self.custom_key}'.")
        elif self.custom_key.strip():
            # Allow empty custom key when disabled, but if someone explicitly validates
            # non-empty invalid text while enabled it's caught above.
            pass

        effective = self.get_effective_actions() if isinstance(self.actions, list) else []
        if not effective:
            errors.append("Select at least one action in the action pool.")

        # Interval validation
        if not isinstance(self.interval_min, int) or isinstance(self.interval_min, bool):
            errors.append("Minimum interval must be an integer.")
        if not isinstance(self.interval_max, int) or isinstance(self.interval_max, bool):
            errors.append("Maximum interval must be an integer.")
        if (
            isinstance(self.interval_min, int)
            and not isinstance(self.interval_min, bool)
            and isinstance(self.interval_max, int)
            and not isinstance(self.interval_max, bool)
        ):
            if self.interval_min < MIN_INTERVAL_SEC or self.interval_max < MIN_INTERVAL_SEC:
                errors.append(f"Intervals must be at least {MIN_INTERVAL_SEC} second.")
            if self.interval_min > MAX_INTERVAL_SEC or self.interval_max > MAX_INTERVAL_SEC:
                errors.append(f"Intervals cannot exceed {MAX_INTERVAL_SEC} seconds.")
            if self.interval_min > self.interval_max:
                errors.append("Minimum interval cannot be greater than maximum interval.")

        # Hold duration validation
        if not isinstance(self.hold_min, (int, float)) or isinstance(self.hold_min, bool):
            errors.append("Minimum hold duration must be a number.")
        if not isinstance(self.hold_max, (int, float)) or isinstance(self.hold_max, bool):
            errors.append("Maximum hold duration must be a number.")
        if (
            isinstance(self.hold_min, (int, float))
            and not isinstance(self.hold_min, bool)
            and isinstance(self.hold_max, (int, float))
            and not isinstance(self.hold_max, bool)
        ):
            if not (MIN_HOLD_SEC <= float(self.hold_min) <= MAX_HOLD_SEC):
                errors.append(
                    f"Minimum hold duration must be between {MIN_HOLD_SEC:.2f}s and {MAX_HOLD_SEC:.2f}s."
                )
            if not (MIN_HOLD_SEC <= float(self.hold_max) <= MAX_HOLD_SEC):
                errors.append(
                    f"Maximum hold duration must be between {MIN_HOLD_SEC:.2f}s and {MAX_HOLD_SEC:.2f}s."
                )
            if float(self.hold_min) > float(self.hold_max):
                errors.append("Minimum hold duration cannot be greater than maximum hold duration.")

        # Safe click validation
        if self.safe_click_mode not in SAFE_CLICK_MODES:
            errors.append(f"Invalid safe click mode: '{self.safe_click_mode}'.")
        if self.click_rel_x is not None and (
            not isinstance(self.click_rel_x, int) or isinstance(self.click_rel_x, bool) or self.click_rel_x < 0
        ):
            errors.append("Click relative X coordinate must be a non-negative integer.")
        if self.click_rel_y is not None and (
            not isinstance(self.click_rel_y, int) or isinstance(self.click_rel_y, bool) or self.click_rel_y < 0
        ):
            errors.append("Click relative Y coordinate must be a non-negative integer.")

        # Target validation
        if self.target_mode not in TARGET_MODES:
            errors.append(f"Invalid target mode: '{self.target_mode}'.")
        if self.check_focus:
            if self.target_mode == "process" and not self.target_process.strip():
                errors.append("Target process name cannot be empty when focus check is enabled.")
            if self.target_mode == "title" and not self.target_title.strip():
                errors.append("Target window title cannot be empty when focus check is enabled.")

        # Hotkey validation (global, hide-window, and macro-record)
        for field_val, label in (
            (self.hotkey, "global hotkey"),
            (self.hide_window_hotkey, "hide-window hotkey"),
            (self.macro_record_hotkey, "macro record hotkey"),
        ):
            if not isinstance(field_val, str):
                errors.append(f"Invalid {label}: must be a string.")
                continue
            hotkey_clean = field_val.strip()
            if hotkey_clean and hotkey_validator is not None:
                if not hotkey_validator(hotkey_clean):
                    errors.append(f"Invalid {label}: '{hotkey_clean}'.")

        # Appearance validation
        if self.backdrop_style not in BACKDROP_STYLES:
            errors.append(f"Invalid backdrop style: '{self.backdrop_style}'.")
        if (
            not isinstance(self.window_opacity, (int, float))
            or isinstance(self.window_opacity, bool)
            or not (MIN_OPACITY <= float(self.window_opacity) <= MAX_OPACITY)
        ):
            errors.append(f"Window opacity must be between {MIN_OPACITY:.2f} and {MAX_OPACITY:.2f}.")
        if (
            not isinstance(self.frost_tint_opacity, (int, float))
            or isinstance(self.frost_tint_opacity, bool)
            or not (MIN_FROST_TINT <= float(self.frost_tint_opacity) <= MAX_FROST_TINT)
        ):
            errors.append(
                f"Frost tint opacity must be between {MIN_FROST_TINT:.2f} and {MAX_FROST_TINT:.2f}."
            )

        # Extended feature validations
        if self.overlay_position not in OVERLAY_POSITIONS:
            errors.append(f"Invalid overlay position: '{self.overlay_position}'.")
        if (
            not isinstance(self.user_safe_idle_sec, int)
            or isinstance(self.user_safe_idle_sec, bool)
            or not (1 <= self.user_safe_idle_sec <= 600)
        ):
            errors.append("User-safe idle threshold must be between 1 and 600 seconds.")
        if not isinstance(self.smart_defer_enabled, bool):
            errors.append("Smart defer enabled must be a boolean.")
        if not isinstance(self.smart_defer_min_sec, int) or isinstance(
            self.smart_defer_min_sec, bool
        ):
            errors.append("Minimum smart defer must be an integer.")
        if not isinstance(self.smart_defer_max_sec, int) or isinstance(
            self.smart_defer_max_sec, bool
        ):
            errors.append("Maximum smart defer must be an integer.")
        if (
            isinstance(self.smart_defer_min_sec, int)
            and not isinstance(self.smart_defer_min_sec, bool)
            and isinstance(self.smart_defer_max_sec, int)
            and not isinstance(self.smart_defer_max_sec, bool)
        ):
            if not (MIN_SMART_DEFER_SEC <= self.smart_defer_min_sec <= MAX_SMART_DEFER_SEC):
                errors.append(
                    f"Minimum smart defer must be between {MIN_SMART_DEFER_SEC} and {MAX_SMART_DEFER_SEC} seconds."
                )
            if not (MIN_SMART_DEFER_SEC <= self.smart_defer_max_sec <= MAX_SMART_DEFER_SEC):
                errors.append(
                    f"Maximum smart defer must be between {MIN_SMART_DEFER_SEC} and {MAX_SMART_DEFER_SEC} seconds."
                )
            if self.smart_defer_min_sec > self.smart_defer_max_sec:
                errors.append("Minimum smart defer cannot be greater than maximum smart defer.")
        if (
            not isinstance(self.anti_pattern_profile, str)
            or self.anti_pattern_profile not in ANTI_PATTERN_PROFILES
        ):
            errors.append(f"Invalid anti-pattern profile: '{self.anti_pattern_profile}'.")
        if not isinstance(self.keep_awake_enabled, bool):
            errors.append("Keep-awake setting must be a boolean.")
        if not isinstance(self.fullscreen_guard_enabled, bool):
            errors.append("Fullscreen guard setting must be a boolean.")
        if not isinstance(self.mute_target_audio, bool):
            errors.append("Mute target audio setting must be a boolean.")
        if (
            not isinstance(self.ram_clean_interval_sec, int)
            or isinstance(self.ram_clean_interval_sec, bool)
            or not (30 <= self.ram_clean_interval_sec <= 86_400)
        ):
            errors.append("RAM auto-clean interval must be between 30 and 86400 seconds.")
        if (
            not isinstance(self.ram_clean_threshold_mb, int)
            or isinstance(self.ram_clean_threshold_mb, bool)
            or not (100 <= self.ram_clean_threshold_mb <= 65_536)
        ):
            errors.append("RAM clean threshold must be between 100 and 65536 MB.")
        if (
            not isinstance(self.cpu_limit_percent, int)
            or isinstance(self.cpu_limit_percent, bool)
            or (self.cpu_limit_percent != 0 and not (20 <= self.cpu_limit_percent <= 100))
        ):
            errors.append("CPU limit percent must be 0 (Off) or between 20 and 100.")
        if self.macro_trigger_mode not in MACRO_TRIGGER_MODES:
            errors.append(f"Invalid macro trigger mode: '{self.macro_trigger_mode}'.")
        if (
            not isinstance(self.macro_interval_sec, int)
            or isinstance(self.macro_interval_sec, bool)
            or not (5 <= self.macro_interval_sec <= 86_400)
        ):
            errors.append("Macro interval must be between 5 and 86400 seconds.")
        if (
            not isinstance(self.webhook_heartbeat_minutes, int)
            or isinstance(self.webhook_heartbeat_minutes, bool)
            or not (MIN_HEARTBEAT_MIN <= self.webhook_heartbeat_minutes <= MAX_HEARTBEAT_MIN)
        ):
            errors.append(
                f"Webhook heartbeat interval must be between {MIN_HEARTBEAT_MIN} and {MAX_HEARTBEAT_MIN} minutes."
            )
        if not isinstance(self.webhook_heartbeat_snapshot, bool):
            errors.append("Heartbeat snapshot setting must be a boolean.")
        if (
            not isinstance(self.disconnect_detection_mode, str)
            or self.disconnect_detection_mode not in DISCONNECT_DETECTION_MODES
        ):
            errors.append(
                f"Invalid disconnect detection mode: '{self.disconnect_detection_mode}'."
            )
        if (
            not isinstance(self.reconnect_max_retries, int)
            or isinstance(self.reconnect_max_retries, bool)
            or not (1 <= self.reconnect_max_retries <= 10)
        ):
            errors.append("Reconnect max retries must be between 1 and 10.")
        if (
            not isinstance(self.reconnect_window_minutes, int)
            or isinstance(self.reconnect_window_minutes, bool)
            or not (1 <= self.reconnect_window_minutes <= 120)
        ):
            errors.append("Reconnect retry window must be between 1 and 120 minutes.")

        return errors

    def validate_or_raise(
        self,
        key_validator: Optional[Callable[[str], bool]] = None,
        hotkey_validator: Optional[Callable[[str], bool]] = None,
    ) -> None:
        """Raise ConfigValidationError if configuration is invalid."""
        errors = self.validate(key_validator=key_validator, hotkey_validator=hotkey_validator)
        if errors:
            raise ConfigValidationError(errors)

    def to_dict(self) -> dict[str, Any]:
        """Serialize configuration to a plain JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        """Construct an AppConfig from a dictionary, ignoring unknown fields."""
        defaults = cls()
        raw_actions = data.get("actions", defaults.actions)
        if isinstance(raw_actions, list):
            actions = [str(item).strip().lower() for item in raw_actions if isinstance(item, str) and item.strip()]
        else:
            actions = list(defaults.actions)

        def _opt_int(val: Any) -> Optional[int]:
            if val is None or isinstance(val, bool):
                return None
            return int(val)

        def _strict_int(key: str, default: int) -> Any:
            if key not in data:
                return default
            raw = data[key]
            if isinstance(raw, bool):
                return raw  # rejected by validate()
            return int(raw)

        def _strict_bool(key: str, default: bool) -> Any:
            if key not in data:
                return default
            raw = data[key]
            return raw if isinstance(raw, bool) else raw  # non-bool rejected by validate()

        raw_profile = data.get("anti_pattern_profile", defaults.anti_pattern_profile)
        profile_val: Any = raw_profile.strip().lower() if isinstance(raw_profile, str) else raw_profile
        raw_detect_mode = data.get("disconnect_detection_mode", defaults.disconnect_detection_mode)
        detect_mode_val: Any = (
            raw_detect_mode.strip().lower() if isinstance(raw_detect_mode, str) else raw_detect_mode
        )

        return cls(
            actions=actions,
            use_custom_key=bool(data.get("use_custom_key", defaults.use_custom_key)),
            custom_key=str(data.get("custom_key", defaults.custom_key)),
            interval_min=int(data.get("interval_min", defaults.interval_min)),
            interval_max=int(data.get("interval_max", defaults.interval_max)),
            hold_min=float(data.get("hold_min", defaults.hold_min)),
            hold_max=float(data.get("hold_max", defaults.hold_max)),
            safe_click_mode=str(data.get("safe_click_mode", defaults.safe_click_mode)),
            click_rel_x=_opt_int(data.get("click_rel_x", defaults.click_rel_x)),
            click_rel_y=_opt_int(data.get("click_rel_y", defaults.click_rel_y)),
            target_mode=str(data.get("target_mode", defaults.target_mode)),
            target_process=str(data.get("target_process", defaults.target_process)),
            target_title=str(data.get("target_title", defaults.target_title)),
            check_focus=bool(data.get("check_focus", defaults.check_focus)),
            auto_focus_target=bool(
                data.get("auto_focus_target", defaults.auto_focus_target)
            ),
            user_safe_enabled=bool(
                data.get("user_safe_enabled", defaults.user_safe_enabled)
            ),
            user_safe_idle_sec=int(
                data.get("user_safe_idle_sec", defaults.user_safe_idle_sec)
            ),
            smart_defer_enabled=_strict_bool(
                "smart_defer_enabled", defaults.smart_defer_enabled
            ),
            smart_defer_min_sec=_strict_int(
                "smart_defer_min_sec", defaults.smart_defer_min_sec
            ),
            smart_defer_max_sec=_strict_int(
                "smart_defer_max_sec", defaults.smart_defer_max_sec
            ),
            anti_pattern_profile=profile_val,
            hotkey=str(data.get("hotkey", defaults.hotkey)),
            hide_window_hotkey=str(
                data.get("hide_window_hotkey", defaults.hide_window_hotkey)
            ),
            macro_record_hotkey=str(
                data.get("macro_record_hotkey", defaults.macro_record_hotkey)
            ),
            failsafe=bool(data.get("failsafe", defaults.failsafe)),
            backdrop_style=str(data.get("backdrop_style", defaults.backdrop_style)),
            window_opacity=float(data.get("window_opacity", defaults.window_opacity)),
            frost_tint_opacity=float(
                data.get("frost_tint_opacity", defaults.frost_tint_opacity)
            ),
            always_on_top=bool(data.get("always_on_top", defaults.always_on_top)),
            show_mini_overlay=bool(
                data.get("show_mini_overlay", defaults.show_mini_overlay)
            ),
            overlay_position=str(
                data.get("overlay_position", defaults.overlay_position)
            ),
            minimize_to_tray=bool(data.get("minimize_to_tray", defaults.minimize_to_tray)),
            start_minimized=bool(data.get("start_minimized", defaults.start_minimized)),
            ram_auto_clean=bool(data.get("ram_auto_clean", defaults.ram_auto_clean)),
            ram_clean_interval_sec=int(
                data.get("ram_clean_interval_sec", defaults.ram_clean_interval_sec)
            ),
            ram_clean_threshold_mb=int(
                data.get("ram_clean_threshold_mb", defaults.ram_clean_threshold_mb)
            ),
            cpu_limit_percent=(
                0
                if 0 < int(data.get("cpu_limit_percent", defaults.cpu_limit_percent)) < 20
                else int(data.get("cpu_limit_percent", defaults.cpu_limit_percent))
            ),
            keep_awake_enabled=_strict_bool(
                "keep_awake_enabled", defaults.keep_awake_enabled
            ),
            fullscreen_guard_enabled=_strict_bool(
                "fullscreen_guard_enabled", defaults.fullscreen_guard_enabled
            ),
            mute_target_audio=_strict_bool(
                "mute_target_audio", defaults.mute_target_audio
            ),
            active_macro_name=str(
                data.get("active_macro_name", defaults.active_macro_name)
            ),
            macro_trigger_mode=str(
                data.get("macro_trigger_mode", defaults.macro_trigger_mode)
            ),
            macro_interval_sec=int(
                data.get("macro_interval_sec", defaults.macro_interval_sec)
            ),
            webhook_url=str(data.get("webhook_url", defaults.webhook_url)),
            webhook_session=bool(data.get("webhook_session", defaults.webhook_session)),
            webhook_afk_action=bool(
                data.get("webhook_afk_action", defaults.webhook_afk_action)
            ),
            webhook_ram_cleaner=bool(
                data.get("webhook_ram_cleaner", defaults.webhook_ram_cleaner)
            ),
            webhook_reconnect=bool(
                data.get("webhook_reconnect", defaults.webhook_reconnect)
            ),
            webhook_macro=bool(data.get("webhook_macro", defaults.webhook_macro)),
            webhook_heartbeat_enabled=bool(
                data.get("webhook_heartbeat_enabled", defaults.webhook_heartbeat_enabled)
            ),
            webhook_heartbeat_minutes=int(
                data.get("webhook_heartbeat_minutes", defaults.webhook_heartbeat_minutes)
            ),
            webhook_heartbeat_snapshot=_strict_bool(
                "webhook_heartbeat_snapshot", defaults.webhook_heartbeat_snapshot
            ),
            reconnect_enabled=bool(
                data.get("reconnect_enabled", defaults.reconnect_enabled)
            ),
            reconnect_url=str(data.get("reconnect_url", defaults.reconnect_url)),
            reconnect_use_crop=bool(
                data.get("reconnect_use_crop", defaults.reconnect_use_crop)
            ),
            disconnect_detection_mode=detect_mode_val,
            reconnect_max_retries=int(
                data.get("reconnect_max_retries", defaults.reconnect_max_retries)
            ),
            reconnect_window_minutes=int(
                data.get("reconnect_window_minutes", defaults.reconnect_window_minutes)
            ),
        )


@dataclass
class ConfigLoadResult:
    """Result of loading configuration from disk."""

    config: AppConfig
    recovered: bool = False
    warning: Optional[str] = None


_WINDOWS_RESERVED_DEVICE_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def get_default_config_path() -> Path:
    """Resolve config.json next to the script or frozen executable (never _MEIPASS)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "config.json"
    return Path(__file__).resolve().parent.parent / "config.json"


def normalize_config_path_key(path: Path | str) -> str:
    """Return a canonical, OS-case-normalized resolved path key for identity/mutex comparison."""
    return os.path.normcase(str(Path(path).resolve(strict=False)))


def is_default_config_path(
    config_path: Path | str,
    *,
    default_path: Optional[Path | str] = None,
) -> bool:
    """Return True if config_path resolves to the same path as the default config.json."""
    ref = default_path if default_path is not None else get_default_config_path()
    return normalize_config_path_key(config_path) == normalize_config_path_key(ref)


def resolve_config_path(
    raw_path: Optional[str],
    *,
    default_path: Optional[Path] = None,
) -> Path:
    """Validate and resolve a --config path (or return default config.json when None).

    Raises ValueError with a user-facing explanation on invalid paths.
    A valid .json path whose file does not yet exist is allowed (starts with defaults).
    """
    if raw_path is None:
        base = default_path if default_path is not None else get_default_config_path()
        return Path(base).resolve(strict=False)

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("Invalid --config path: path cannot be empty or whitespace.")

    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path):
        raise ValueError("Invalid --config path: path contains control characters.")

    # Inspect the raw filename segment before Path normalization strips trailing dots/spaces
    if raw_path.endswith(("/", "\\")):
        raise ValueError(f"Invalid --config path '{raw_path}': must point to a .json file, not a directory.")

    raw_segments = re.split(r"[\\/]", raw_path)
    raw_name = raw_segments[-1] if raw_segments else ""
    if not raw_name or raw_name in (".", ".."):
        raise ValueError(f"Invalid --config path '{raw_path}': filename is missing or invalid.")
    if raw_name.endswith(" ") or raw_name.endswith("."):
        raise ValueError(
            f"Invalid --config path '{raw_path}': filename cannot end with a space or dot."
        )

    candidate = Path(raw_path)
    if candidate.exists() and candidate.is_dir():
        raise ValueError(f"Invalid --config path '{raw_path}': path is an existing directory.")

    resolved = candidate.resolve(strict=False)
    if resolved.exists() and resolved.is_dir():
        raise ValueError(f"Invalid --config path '{raw_path}': path is an existing directory.")

    name = resolved.name
    if not name or name.endswith(" ") or name.endswith("."):
        raise ValueError(f"Invalid --config path '{raw_path}': invalid filename.")

    if resolved.suffix.lower() != ".json" or name.lower() == ".json":
        raise ValueError(
            f"Invalid --config path '{raw_path}': config file must have a '.json' extension."
        )

    first_stem = name.split(".", 1)[0].strip().upper()
    if first_stem in _WINDOWS_RESERVED_DEVICE_NAMES:
        raise ValueError(
            f"Invalid --config path '{raw_path}': '{first_stem}' is a reserved Windows device name."
        )

    parent = resolved.parent
    if not parent.exists() or not parent.is_dir():
        raise ValueError(
            f"Invalid --config path '{raw_path}': parent directory does not exist ({parent})."
        )

    return resolved


def get_macros_dir(config_path: Optional[Path] = None) -> Path:
    """Resolve macros/ directory alongside the active config file's parent directory (never _MEIPASS).

    When --config points to a file in the app directory (e.g. alt.json), macros/ is shared
    with the default profile. When --config points into another directory, macros/ resolves
    inside that directory without renaming or moving any existing folders.
    """
    base = Path(config_path).resolve(strict=False).parent if config_path else get_default_config_path().parent
    return base / "macros"


def get_resource_path(relative_path: str) -> Path:
    """Resolve read-only bundled assets from sys._MEIPASS when frozen, or project root."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(getattr(sys, "_MEIPASS"))
    else:
        base = Path(__file__).resolve().parent.parent
    return base / relative_path


def get_app_icon_path() -> Optional[Path]:
    """Return path to assets/icon.ico (or assets/icon.png fallback) if present."""
    for rel in ("assets/icon.ico", "assets/icon.png"):
        candidate = get_resource_path(rel)
        if candidate.is_file():
            return candidate
    return None


def _backup_rejected_config(cfg_path: Path) -> Optional[Path]:
    """Copy a rejected/corrupted config.json to config.json.bak before resetting defaults."""
    backup_path = cfg_path.with_name(f"{cfg_path.name}.bak")
    tmp_path: Optional[Path] = None
    try:
        raw = cfg_path.read_bytes()
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{backup_path.name}.", suffix=".tmp", dir=str(cfg_path.parent)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
        os.replace(tmp_path, backup_path)
        return backup_path
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None


def load_config_with_status(
    path: Path | str,
    key_validator: Optional[Callable[[str], bool]] = None,
) -> ConfigLoadResult:
    """Load AppConfig from JSON, backing up to .bak and falling back to defaults if invalid/corrupted."""
    cfg_path = Path(path)
    if not cfg_path.exists():
        return ConfigLoadResult(config=AppConfig())

    try:
        raw_text = cfg_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
        if not isinstance(data, dict):
            raise ValueError("Root JSON value must be an object.")
        cfg = AppConfig.from_dict(data)
        errors = cfg.validate(key_validator=key_validator)
        if errors:
            bak = _backup_rejected_config(cfg_path)
            bak_note = f" (backed up to {bak.name})" if bak is not None else ""
            return ConfigLoadResult(
                config=AppConfig(),
                recovered=True,
                warning=f"Config contained invalid settings ({errors[0]}); restored defaults{bak_note}.",
            )
        return ConfigLoadResult(config=cfg)
    except Exception as exc:
        bak = _backup_rejected_config(cfg_path)
        bak_note = f" (backed up to {bak.name})" if bak is not None else ""
        return ConfigLoadResult(
            config=AppConfig(),
            recovered=True,
            warning=f"Failed to load config ({exc}); restored defaults{bak_note}.",
        )


def load_config(
    path: Path | str,
    key_validator: Optional[Callable[[str], bool]] = None,
) -> AppConfig:
    """Convenience wrapper returning just the loaded (or default fallback) AppConfig."""
    return load_config_with_status(path, key_validator=key_validator).config


def save_config(config: AppConfig, path: Path | str) -> bool:
    """Atomically write AppConfig to JSON without crashing on disk/permission errors."""
    cfg_path = Path(path)
    tmp_path: Optional[Path] = None
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(config.to_dict(), indent=2, sort_keys=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{cfg_path.name}.",
            suffix=".tmp",
            dir=str(cfg_path.parent),
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp_path, cfg_path)
        return True
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False
