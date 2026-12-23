"""Mocked unit tests for Roblox Anti-AFK (no real OS input or DWM dependency)."""

from __future__ import annotations

from pathlib import Path
import random
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from app.config import (
    AppConfig,
    ConfigValidationError,
    get_default_config_path,
    get_resource_path,
    is_valid_key_name,
    load_config_with_status,
    save_config,
)
from app.engine import (
    ActivityLogBuffer,
    AntiAfkEngine,
    EngineEvent,
    EngineState,
    StateChangedEvent,
)
from app.theme import (
    ACRYLIC_BLUR_BASE_ALPHA,
    DWMWA_USE_IMMERSIVE_DARK_MODE,
    apply_window_backdrop,
    build_acrylic_gradient_hex,
    build_stylesheet,
    compute_paint_rgba,
)
from app import win32_utils


class FakeFailSafeException(Exception):
    pass


class FakeInputBackend:
    """Thread-safe mock replacing pydirectinput so tests never move mouse/keyboard."""

    FailSafeException = FakeFailSafeException
    KEYBOARD_MAPPING = {
        "space": 0x39,
        "w": 0x11,
        "a": 0x1E,
        "s": 0x1F,
        "d": 0x20,
        "e": 0x12,
        "f": 0x21,
        "f1": 0x3B,
        "f8": 0x42,
    }

    def __init__(self) -> None:
        self.FAILSAFE = False
        self.PAUSE = 0.0
        self.lock = threading.Lock()
        self.held_keys: set[str] = set()
        self.events: list[tuple] = []
        self.key_down_signal = threading.Event()
        self.raise_on_key_down: Exception | None = None
        self.raise_on_second_key_down: Exception | None = None
        self._key_down_count = 0

    def is_valid_key(self, key: str) -> bool:
        return key in self.KEYBOARD_MAPPING

    def keyDown(self, key: str) -> None:
        with self.lock:
            self._key_down_count += 1
            count = self._key_down_count
            if self.raise_on_key_down is not None:
                raise self.raise_on_key_down
            if count >= 2 and self.raise_on_second_key_down is not None:
                raise self.raise_on_second_key_down
            self.held_keys.add(key)
            self.events.append(("keyDown", key))
        self.key_down_signal.set()

    def keyUp(self, key: str) -> None:
        with self.lock:
            self.held_keys.discard(key)
            self.events.append(("keyUp", key))

    def click(self, x=None, y=None, button="left") -> None:
        with self.lock:
            self.events.append(("click", x, y, button))


class FakeWin32Backend:
    """Mock replacing Win32 focus & client-rect queries."""

    def __init__(
        self,
        *,
        focused: bool = True,
        target_exists: bool = True,
        cursor_in_rect: bool = True,
        rel_to_screen=(500, 400),
        allow_focus_switch: bool = True,
    ) -> None:
        self.focused = focused
        self.target_exists = target_exists
        self.cursor_in_rect = cursor_in_rect
        self.rel_to_screen = rel_to_screen
        self.allow_focus_switch = allow_focus_switch
        self.focus_calls: list[int] = []
        self.prev_window = win32_utils.WindowInfo(
            hwnd=999, title="Browser", process_name="chrome.exe"
        )
        self.window = win32_utils.WindowInfo(
            hwnd=12345, title="Roblox", process_name="RobloxPlayerBeta.exe"
        )

    def is_target_focused(self, mode: str, proc: str, title: str):
        if self.focused:
            return True, self.window
        return False, self.prev_window

    def find_target_window(self, mode: str, proc: str, title: str):
        return self.window if self.target_exists else None

    def get_foreground_window_info(self):
        return self.window if self.focused else self.prev_window

    def get_foreground_hwnd(self):
        return self.window.hwnd if self.focused else self.prev_window.hwnd

    def focus_window(self, hwnd: int) -> bool:
        self.focus_calls.append(hwnd)
        if not self.allow_focus_switch:
            return False
        self.focused = hwnd == self.window.hwnd
        return True

    def is_cursor_in_client_rect(self, hwnd: int) -> bool:
        return self.cursor_in_rect

    def client_relative_to_screen(self, hwnd: int, rel_x: int, rel_y: int):
        return self.rel_to_screen


class TestConfigValidationAndPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_input = FakeInputBackend()
        self.key_check = lambda k: is_valid_key_name(k, self.fake_input)

    def test_rejects_min_greater_than_max_interval(self) -> None:
        cfg = AppConfig(interval_min=600, interval_max=100)
        errors = cfg.validate(key_validator=self.key_check)
        self.assertTrue(any("Minimum interval" in e for e in errors))
        with self.assertRaises(ConfigValidationError):
            cfg.validate_or_raise(key_validator=self.key_check)

    def test_rejects_invalid_keys_in_pool_and_custom_key(self) -> None:
        cfg_pool = AppConfig(actions=["not_a_real_key_xyz"])
        errors_pool = cfg_pool.validate(key_validator=self.key_check)
        self.assertTrue(any("Invalid action or key" in e for e in errors_pool))

        cfg_custom = AppConfig(actions=["space"], use_custom_key=True, custom_key="super_fake_key")
        errors_custom = cfg_custom.validate(key_validator=self.key_check)
        self.assertTrue(any("Invalid custom key" in e for e in errors_custom))

        cfg_valid_custom = AppConfig(actions=["space"], use_custom_key=True, custom_key="e")
        self.assertEqual(cfg_valid_custom.validate(key_validator=self.key_check), [])

    def test_rejects_out_of_range_hold_times_and_frost_tint(self) -> None:
        for bad_min, bad_max in [(0.001, 0.1), (0.1, 2.5), (0.5, 0.2), (-0.1, 0.2)]:
            cfg = AppConfig(hold_min=bad_min, hold_max=bad_max)
            errors = cfg.validate(key_validator=self.key_check)
            self.assertTrue(
                any("hold duration" in e.lower() for e in errors),
                f"Expected hold error for ({bad_min}, {bad_max}), got {errors}",
            )

        for bad_frost in (0.05, 0.99):
            cfg_f = AppConfig(frost_tint_opacity=bad_frost)
            errors_f = cfg_f.validate(key_validator=self.key_check)
            self.assertTrue(any("frost tint" in e.lower() for e in errors_f))

    def test_recovers_from_corrupted_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text("{corrupted json: [1, 2", encoding="utf-8")

            res = load_config_with_status(cfg_path, key_validator=self.key_check)
            self.assertTrue(res.recovered)
            self.assertIsNotNone(res.warning)
            self.assertEqual(res.config, AppConfig())

    def test_recovers_from_invalid_values_in_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text('{"interval_min": 500, "interval_max": 10}', encoding="utf-8")

            res = load_config_with_status(cfg_path, key_validator=self.key_check)
            self.assertTrue(res.recovered)
            self.assertEqual(res.config, AppConfig())

    def test_atomic_save_and_reload_and_write_error_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg = AppConfig(
                actions=["space", "nudge (w/s)"],
                interval_min=15,
                interval_max=30,
                hold_min=0.05,
                hold_max=0.15,
                hotkey="Ctrl+F8",
                backdrop_style="Mica",
                frost_tint_opacity=0.42,
                always_on_top=True,
            )
            self.assertTrue(save_config(cfg, cfg_path))
            res = load_config_with_status(cfg_path, key_validator=self.key_check)
            self.assertFalse(res.recovered)
            self.assertEqual(res.config, cfg)

            with patch("tempfile.mkstemp", side_effect=PermissionError("disk read-only")):
                self.assertFalse(save_config(cfg, cfg_path))

    def test_frozen_config_path_resolves_next_to_executable_not_meipass(self) -> None:
        fake_exe = Path(r"C:\Apps\RobloxAntiAFK\RobloxAntiAFK.exe")
        with (
            patch("sys.frozen", True, create=True),
            patch("sys.executable", str(fake_exe)),
            patch("sys._MEIPASS", r"C:\Users\Test\AppData\Local\Temp\_MEI99999", create=True),
        ):
            resolved = get_default_config_path()
            self.assertEqual(resolved, fake_exe.resolve().parent / "config.json")
            self.assertNotIn("_MEI99999", str(resolved))

        with patch("sys.frozen", False, create=True):
            resolved_dev = get_default_config_path()
            self.assertEqual(resolved_dev.name, "config.json")

    def test_resource_path_uses_meipass_when_frozen_and_project_root_in_dev(self) -> None:
        meipass = Path(r"C:\Users\Test\AppData\Local\Temp\_MEI99999")
        with (
            patch("sys.frozen", True, create=True),
            patch("sys._MEIPASS", str(meipass), create=True),
        ):
            self.assertEqual(
                get_resource_path("assets/icon.ico"),
                meipass / "assets" / "icon.ico",
            )

        with patch("sys.frozen", False, create=True):
            dev_icon = get_resource_path("assets/icon.ico")
            self.assertEqual(dev_icon.parent.name, "assets")
            self.assertEqual(dev_icon.name, "icon.ico")

    def test_tray_icon_loads_ico_and_falls_back_when_missing(self) -> None:
        from app.tray import TRAY_AVAILABLE, build_tray_icon_image

        if not TRAY_AVAILABLE:
            self.skipTest("pystray/Pillow unavailable")

        # Real bundled assets/icon.ico loads cleanly at requested size
        ico_img = build_tray_icon_image(EngineState.RUNNING, size=64)
        self.assertIsNotNone(ico_img)
        self.assertEqual(ico_img.size, (64, 64))

        # Missing icon path cleanly uses programmatic fallback without error
        fallback_img = build_tray_icon_image(
            EngineState.IDLE, size=48, icon_path=Path(r"C:\nonexistent\missing.ico")
        )
        self.assertIsNotNone(fallback_img)
        self.assertEqual(fallback_img.size, (48, 48))


class TestEngineStateMachineAndKeySafety(unittest.TestCase):
    def _wait_for_state(
        self, engine: AntiAfkEngine, target: EngineState, timeout: float = 2.0
    ) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if engine.state == target:
                return True
            time.sleep(0.01)
        return engine.state == target

    def test_stop_mid_countdown_transitions_cleanly_to_idle(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=True)
        events: list[EngineEvent] = []
        engine = AntiAfkEngine(
            on_event=events.append,
            input_backend=fake_input,
            win32_backend=fake_win32,
        )
        cfg = AppConfig(actions=["space"], interval_min=30, interval_max=30, check_focus=True)

        engine.start(cfg)
        self.assertTrue(self._wait_for_state(engine, EngineState.RUNNING))
        time.sleep(0.08)

        engine.stop(wait=True, timeout=2.0)
        self.assertEqual(engine.state, EngineState.IDLE)
        state_events = [e.state for e in events if isinstance(e, StateChangedEvent)]
        self.assertEqual(state_events[-1], EngineState.IDLE)
        self.assertEqual(fake_input.held_keys, set())

    def test_stop_mid_focus_wait_transitions_cleanly_to_idle(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=False, target_exists=False)
        events: list[EngineEvent] = []
        engine = AntiAfkEngine(
            on_event=events.append,
            input_backend=fake_input,
            win32_backend=fake_win32,
        )
        engine.FOCUS_POLL_INTERVAL = 0.05
        cfg = AppConfig(actions=["space"], interval_min=1, interval_max=1, check_focus=True)

        engine.start(cfg)
        self.assertTrue(
            self._wait_for_state(engine, EngineState.WAITING_FOCUS, timeout=2.5),
            f"Never entered WAITING_FOCUS; state={engine.state}",
        )

        waiting_events = [
            e for e in events if isinstance(e, StateChangedEvent) and e.state == EngineState.WAITING_FOCUS
        ]
        self.assertTrue(any("not found" in e.detail.lower() for e in waiting_events))

        engine.stop(wait=True, timeout=2.0)
        self.assertEqual(engine.state, EngineState.IDLE)
        state_events = [e.state for e in events if isinstance(e, StateChangedEvent)]
        self.assertEqual(state_events[-1], EngineState.IDLE)

    def test_release_all_keys_on_abrupt_stop_mid_hold(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=True)
        engine = AntiAfkEngine(
            input_backend=fake_input,
            win32_backend=fake_win32,
        )
        cfg = AppConfig(
            actions=["space"],
            interval_min=1,
            interval_max=1,
            hold_min=1.5,
            hold_max=1.5,
            check_focus=True,
        )

        engine.start(cfg)
        self.assertTrue(
            fake_input.key_down_signal.wait(timeout=2.5),
            "keyDown was not called in time",
        )
        t0 = time.monotonic()
        engine.stop(wait=True, timeout=2.0)
        elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 0.8, "Stop should interrupt hold immediately without waiting 1.5s")
        self.assertEqual(engine.state, EngineState.IDLE)
        self.assertEqual(engine.active_keys, frozenset())
        self.assertEqual(fake_input.held_keys, set())
        self.assertIn(("keyUp", "space"), fake_input.events)

    def test_release_all_keys_on_simulated_exception(self) -> None:
        fake_input = FakeInputBackend()
        fake_input.raise_on_second_key_down = RuntimeError("SendInput simulated failure")
        fake_win32 = FakeWin32Backend(focused=True)
        events: list[EngineEvent] = []
        engine = AntiAfkEngine(
            on_event=events.append,
            input_backend=fake_input,
            win32_backend=fake_win32,
            rng=random.Random(42),
        )
        engine.NUDGE_PAUSE_RANGE = (0.01, 0.01)

        cfg = AppConfig(
            actions=["nudge (a/d)"],
            interval_min=1,
            interval_max=1,
            hold_min=0.02,
            hold_max=0.02,
            check_focus=True,
        )
        engine.start(cfg)
        self.assertTrue(
            self._wait_for_state(engine, EngineState.ERROR, timeout=2.5),
            f"Expected ERROR state, got {engine.state}",
        )
        self.assertEqual(engine.active_keys, frozenset())
        self.assertEqual(fake_input.held_keys, set())

        fake_input.raise_on_second_key_down = None
        fake_input.held_keys.add("w")
        with engine._active_keys_lock:
            engine._active_keys.add("w")
        released = engine.release_all_keys()
        self.assertEqual(released, ["w"])
        self.assertEqual(fake_input.held_keys, set())

    def test_safe_click_skips_when_cursor_outside_client_rect(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=True, cursor_in_rect=False)
        engine = AntiAfkEngine(input_backend=fake_input, win32_backend=fake_win32)

        cfg = AppConfig(actions=["left_click"], safe_click_mode="cursor_in_window", check_focus=True)
        ok, detail = engine.trigger_once_sync(cfg)
        self.assertFalse(ok)
        self.assertIn("outside target window", detail.lower())
        self.assertEqual(fake_input.events, [])

        fake_win32.cursor_in_rect = True
        ok2, detail2 = engine.trigger_once_sync(cfg)
        self.assertTrue(ok2)
        self.assertEqual(detail2, "left_click")
        self.assertEqual(fake_input.events, [("click", None, None, "left")])

    def test_safe_click_relative_coordinate_mode(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=True, rel_to_screen=(640, 360))
        engine = AntiAfkEngine(input_backend=fake_input, win32_backend=fake_win32)

        cfg = AppConfig(
            actions=["right_click"],
            safe_click_mode="relative_coord",
            click_rel_x=120,
            click_rel_y=80,
            check_focus=True,
        )
        ok, detail = engine.trigger_once_sync(cfg)
        self.assertTrue(ok)
        self.assertIn("rel(120, 80)", detail)
        self.assertEqual(fake_input.events, [("click", 640, 360, "right")])

    def test_auto_focus_briefly_focuses_target_and_restores_previous_window(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=False, target_exists=True, allow_focus_switch=True)
        engine = AntiAfkEngine(input_backend=fake_input, win32_backend=fake_win32)
        engine.AUTO_FOCUS_SETTLE_SEC = 0.0

        cfg = AppConfig(
            actions=["space"],
            hold_min=0.01,
            hold_max=0.01,
            check_focus=True,
            auto_focus_target=True,
        )
        ok, detail = engine.trigger_once_sync(cfg)
        self.assertTrue(ok)
        self.assertIn("space", detail)
        # Focused Roblox (12345), sent key, then restored Browser (999)
        self.assertEqual(fake_win32.focus_calls, [12345, 999])
        self.assertIn(("keyDown", "space"), fake_input.events)
        self.assertIn(("keyUp", "space"), fake_input.events)
        self.assertEqual(fake_input.held_keys, set())

    def test_auto_focus_fails_gracefully_when_windows_blocks_set_foreground(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=False, target_exists=True, allow_focus_switch=False)
        events: list[EngineEvent] = []
        engine = AntiAfkEngine(
            on_event=events.append, input_backend=fake_input, win32_backend=fake_win32
        )
        engine.AUTO_FOCUS_SETTLE_SEC = 0.0

        cfg = AppConfig(
            actions=["space"],
            hold_min=0.01,
            hold_max=0.01,
            check_focus=True,
            auto_focus_target=True,
        )
        ok, reason = engine.trigger_once_sync(cfg)
        self.assertFalse(ok)
        self.assertIn("blocked", reason.lower())
        self.assertEqual(fake_win32.focus_calls, [12345])
        # Never sends keystrokes to the wrong unfocused app
        self.assertEqual(fake_input.events, [])


class TestActivityLogCap(unittest.TestCase):
    def test_activity_log_enforces_200_line_cap(self) -> None:
        buf = ActivityLogBuffer(max_lines=200)
        for i in range(350):
            buf.append(f"event {i}", timestamp="12:00:00")

        self.assertEqual(len(buf), 200)
        lines = buf.lines()
        self.assertEqual(lines[0], "[12:00:00] event 150")
        self.assertEqual(lines[-1], "[12:00:00] event 349")

        text_lines = buf.to_text().strip().splitlines()
        self.assertEqual(len(text_lines), 200)

        buf.clear()
        self.assertEqual(len(buf), 0)
        self.assertEqual(buf.to_text(), "")


class TestFramelessGlassThemeAndWin32Helpers(unittest.TestCase):
    def test_acrylic_gradient_hex_and_window_effect(self) -> None:
        # Explicit dark RRGGBBAA matching qframelesswindow byte order (never F2F2F299)
        self.assertEqual(build_acrylic_gradient_hex(0.60), "0E0E1299")
        expected_blur_grad = build_acrylic_gradient_hex(ACRYLIC_BLUR_BASE_ALPHA)

        mock_effect = MagicMock()
        mock_dwm = MagicMock()
        res = apply_window_backdrop(
            hwnd=98765,
            window_effect=mock_effect,
            style="Acrylic",
            frost_opacity=0.60,
            platform_override="win32",
            win_build_override=26200,
            dwmapi_mod=mock_dwm,
        )
        self.assertFalse(res.fallback_used)
        self.assertEqual(res.applied_style, "Acrylic")
        self.assertEqual(res.gradient_hex, expected_blur_grad)
        self.assertNotEqual(res.gradient_hex.upper(), "F2F2F299")
        # GlassShell paints QColor(14, 14, 18, 153) at 0.60 frost tint
        self.assertEqual(res.paint_rgba, (14, 14, 18, 153))
        mock_effect.enableBlurBehindWindow.assert_called_once_with(98765)
        mock_effect.setAcrylicEffect.assert_called_once_with(98765, expected_blur_grad)
        # Verify DWMWA_USE_IMMERSIVE_DARK_MODE (20) was explicitly forced
        dark_calls = [
            c for c in mock_dwm.DwmSetWindowAttribute.call_args_list
            if c.args[1].value == DWMWA_USE_IMMERSIVE_DARK_MODE
        ]
        self.assertTrue(len(dark_calls) >= 1)

        qss = build_stylesheet("Acrylic", 0.60)
        self.assertIn("QWidget#RootWindow {\n        background: transparent;", qss)
        self.assertEqual(compute_paint_rgba("Solid Dark", 0.60), (18, 18, 22, 255))

    def test_mica_on_win11_and_fallback_on_win10_or_error(self) -> None:
        mock_effect = MagicMock()
        mock_dwm = MagicMock()
        res_win11 = apply_window_backdrop(
            hwnd=100,
            window_effect=mock_effect,
            style="Mica",
            frost_opacity=0.60,
            platform_override="win32",
            win_build_override=26200,
            dwmapi_mod=mock_dwm,
        )
        self.assertFalse(res_win11.fallback_used)
        self.assertEqual(res_win11.applied_style, "Mica")
        mock_effect.setMicaEffect.assert_called_once_with(100, isDarkMode=True)

        # Windows 10 cannot use Mica -> clean Solid Dark fallback (#121216)
        res_win10 = apply_window_backdrop(
            hwnd=100,
            window_effect=mock_effect,
            style="Mica",
            frost_opacity=0.60,
            platform_override="win32",
            win_build_override=19045,
            dwmapi_mod=mock_dwm,
        )
        self.assertTrue(res_win10.fallback_used)
        self.assertEqual(res_win10.applied_style, "Solid Dark")
        self.assertEqual(res_win10.paint_rgba, (18, 18, 22, 255))

        # Simulated DWM error on Acrylic -> clean Solid Dark fallback (#121216)
        failing_effect = MagicMock()
        failing_effect.setAcrylicEffect.side_effect = OSError("DWM unsupported")
        res_err = apply_window_backdrop(
            hwnd=100,
            window_effect=failing_effect,
            style="Acrylic",
            frost_opacity=0.60,
            platform_override="win32",
            win_build_override=26200,
            dwmapi_mod=mock_dwm,
        )
        self.assertTrue(res_err.fallback_used)
        self.assertEqual(res_err.applied_style, "Solid Dark")
        self.assertEqual(res_err.paint_rgba, (18, 18, 22, 255))

    def test_window_matching_and_hotkey_parsing(self) -> None:
        roblox = win32_utils.WindowInfo(
            hwnd=1, title="Roblox - Brookhaven", process_name="RobloxPlayerBeta.exe"
        )
        self.assertTrue(
            win32_utils.matches_target_window(roblox, "process", target_process="robloxplayerbeta.exe")
        )
        self.assertTrue(
            win32_utils.matches_target_window(roblox, "title", target_title="roblox")
        )
        self.assertFalse(
            win32_utils.matches_target_window(roblox, "process", target_process="notepad.exe")
        )

        self.assertIsNotNone(win32_utils.parse_hotkey("F8"))
        self.assertIsNotNone(win32_utils.parse_hotkey("Ctrl+Shift+F9"))
        self.assertIsNone(win32_utils.parse_hotkey("Ctrl+Shift"))
        self.assertIsNone(win32_utils.parse_hotkey("NotAKey"))


class TestV3Modules(unittest.TestCase):
    def test_xml_framerate_cap_backup_edit_and_restore(self) -> None:
        from app.roblox_settings import (
            get_backup_xml_path,
            read_framerate_cap,
            restore_original_settings,
            set_framerate_cap,
        )

        sample_xml = (
            "<roblox version=\"4\">\n"
            "  <Item class=\"UserGameSettings\">\n"
            "    <Properties>\n"
            "      <int name=\"FramerateCap\">60</int>\n"
            "    </Properties>\n"
            "  </Item>\n"
            "</roblox>\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = Path(tmpdir) / "GlobalBasicSettings_13.xml"
            xml_path.write_text(sample_xml, encoding="utf-8")

            self.assertEqual(read_framerate_cap(xml_path), 60)

            res1 = set_framerate_cap(30, xml_path)
            self.assertTrue(res1.ok)
            self.assertTrue(res1.backup_created)
            self.assertEqual(read_framerate_cap(xml_path), 30)
            self.assertTrue(get_backup_xml_path(xml_path).is_file())

            # Second edit should preserve original 60 FPS backup
            res2 = set_framerate_cap(15, xml_path)
            self.assertTrue(res2.ok)
            self.assertFalse(res2.backup_created)
            self.assertEqual(read_framerate_cap(xml_path), 15)

            # Restore original returns to 60 FPS
            restored = restore_original_settings(xml_path)
            self.assertTrue(restored.ok)
            self.assertEqual(restored.fps, 60)
            self.assertEqual(read_framerate_cap(xml_path), 60)

            # Invalid FPS rejected
            bad = set_framerate_cap(0, xml_path)
            self.assertFalse(bad.ok)

    def test_user_safe_idle_ignores_synthetic_ticks_but_detects_real_user(self) -> None:
        from app.process_tools import UserSafeTracker

        state = {"now": 100_000, "last_input": 60_000}
        tracker = UserSafeTracker(
            get_last_input=lambda: state["last_input"],
            get_now_tick=lambda: state["now"],
            synthetic_grace_ms=400,
        )

        # User has been idle 40s (> 15s threshold)
        active, idle_sec = tracker.is_user_active(15.0)
        self.assertFalse(active)
        self.assertAlmostEqual(idle_sec, 40.0, places=1)

        # App sends synthetic input at 100_000 -> Windows updates last_input to 100_020
        tracker.mark_synthetic_input(100_000)
        state["last_input"] = 100_020
        state["now"] = 101_000
        active_after_synth, _ = tracker.is_user_active(15.0)
        self.assertFalse(active_after_synth, "Synthetic SendInput must NOT mark user as active")

        # Real user moves mouse at 105_000 (well outside synthetic window) -> active!
        state["last_input"] = 105_000
        state["now"] = 106_000
        active_real, idle_real = tracker.is_user_active(15.0)
        self.assertTrue(active_real)
        self.assertAlmostEqual(idle_real, 1.0, places=1)

    def test_cpu_limiter_reuses_job_handle_and_resets_cleanly(self) -> None:
        import ctypes
        from app.config import CPU_LIMIT_PRESETS
        from app.process_tools import (
            CpuLimiter,
            ERROR_ACCESS_DENIED,
            JOB_OBJECT_CPU_RATE_CONTROL_ENABLE,
            JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP,
            JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS,
            _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION,
            compute_job_cpu_rate,
        )

        # Extreme 5% and 10% presets removed
        self.assertEqual(CPU_LIMIT_PRESETS, (0, 20, 35, 50))
        self.assertEqual(compute_job_cpu_rate(20), 2000)
        with self.assertRaises(ValueError):
            compute_job_cpu_rate(0)
        with self.assertRaises(ValueError):
            compute_job_cpu_rate(101)

        class FakeKernel32JobBackend:
            def __init__(self) -> None:
                self.next_job_id = 700
                self.jobs: dict[int, tuple[int, int]] = {}
                self.events: list[tuple] = []
                self.last_error = 0
                self.open_process_fail_error: int | None = None
                self.reject_disable_zero = False
                self.reject_all_resets = False

            def get_last_error(self) -> int:
                return self.last_error

            def CreateJobObjectW(self, _sa, _name):
                jid = self.next_job_id
                self.next_job_id += 1
                self.jobs[jid] = (0, 0)
                self.events.append(("CreateJobObjectW", jid))
                return jid

            def SetInformationJobObject(self, job_h, info_class, info_ptr, _size):
                jid = int(getattr(job_h, "value", job_h))
                info = ctypes.cast(
                    info_ptr, ctypes.POINTER(_JOBOBJECT_CPU_RATE_CONTROL_INFORMATION)
                ).contents
                flags = int(info.ControlFlags)
                rate = int(info.CpuRate)
                # Windows rejects CpuRate==0 when ENABLE is set
                if (flags & JOB_OBJECT_CPU_RATE_CONTROL_ENABLE) and rate == 0:
                    self.last_error = 87  # ERROR_INVALID_PARAMETER
                    return False
                self.events.append(("SetInfo", jid, info_class, flags, rate))
                if info_class == JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS:
                    if flags == 0 and (self.reject_disable_zero or self.reject_all_resets):
                        self.last_error = 87
                        return False
                    if rate == 10000 and self.reject_all_resets:
                        self.last_error = 5
                        return False
                    self.jobs[jid] = (flags, rate)
                return True

            def QueryInformationJobObject(self, job_h, info_class, info_ptr, _size, _ret_ptr):
                jid = int(getattr(job_h, "value", job_h))
                flags, rate = self.jobs.get(jid, (0, 0))
                out = ctypes.cast(
                    info_ptr, ctypes.POINTER(_JOBOBJECT_CPU_RATE_CONTROL_INFORMATION)
                ).contents
                out.ControlFlags = flags
                out.CpuRate = rate
                self.events.append(("QueryInfo", jid, flags, rate))
                return True

            def OpenProcess(self, _access, _inherit, pid):
                if self.open_process_fail_error is not None:
                    self.last_error = self.open_process_fail_error
                    return 0
                return 9000 + int(getattr(pid, "value", pid))

            def AssignProcessToJobObject(self, job_h, proc_h):
                jid = int(getattr(job_h, "value", job_h))
                self.events.append(("Assign", jid, int(proc_h)))
                return True

            def CloseHandle(self, h):
                val = int(getattr(h, "value", h))
                self.events.append(("CloseHandle", val))
                return True

        # 1. AccessDenied on OpenProcess closes unused job handle cleanly
        k32 = FakeKernel32JobBackend()
        k32.open_process_fail_error = ERROR_ACCESS_DENIED
        limiter = CpuLimiter(
            kernel32_backend=k32,
            get_last_error_fn=k32.get_last_error,
            pid_alive_fn=lambda _pid: True,
        )
        self.assertFalse(limiter.apply_limit(6924, 150).ok)
        denied = limiter.apply_limit(6924, 20)
        self.assertFalse(denied.ok)
        self.assertIn("accessdenied", denied.message.lower())
        self.assertIn(("CloseHandle", 700), k32.events)
        self.assertIsNone(limiter.job_handle)

        # 2. Reuse SAME Job Object across 20% -> 50% -> Off -> 35% on live PID 6924
        k32.open_process_fail_error = None
        k32.events.clear()
        r20 = limiter.apply_limit(6924, 20)
        self.assertTrue(r20.ok)
        self.assertEqual(r20.message, "Active: 20% (PID 6924)")
        first_job = limiter.job_handle
        self.assertIsNotNone(first_job)

        r50 = limiter.apply_limit(6924, 50)
        self.assertTrue(r50.ok)
        self.assertEqual(limiter.job_handle, first_job)

        # Off resets ControlFlags=0 & keeps job handle open while PID 6924 is still alive
        r_off = limiter.apply_limit(6924, 0)
        self.assertTrue(r_off.ok)
        self.assertEqual(limiter.active_percent, 0)
        self.assertEqual(limiter.job_handle, first_job)
        self.assertEqual(k32.jobs[first_job], (0, 0))

        # Re-enabling 35% reuses the exact same handle (still only 1 CreateJobObjectW & 1 Assign)
        r35 = limiter.apply_limit(6924, 35)
        self.assertTrue(r35.ok)
        self.assertEqual(r35.message, "Active: 35% (PID 6924)")
        create_calls = [e for e in k32.events if e[0] == "CreateJobObjectW"]
        assign_calls = [e for e in k32.events if e[0] == "Assign"]
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(len(assign_calls), 1)
        # Never passed CpuRate==0 with ENABLE flag set
        for ev in k32.events:
            if ev[0] == "SetInfo":
                _, _, _, fl, rt = ev
                self.assertFalse((fl & JOB_OBJECT_CPU_RATE_CONTROL_ENABLE) and rt == 0)

        # Guard directly rejects ENABLE with CpuRate=0
        with self.assertRaises(ValueError):
            limiter._set_rate_control(first_job, JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP, 0)

        # 3. Fallback to CpuRate=10000 when Windows rejects ControlFlags=0
        k32.reject_disable_zero = True
        r_fb = limiter.clear(close_handle=False)
        self.assertTrue(r_fb.ok)
        self.assertEqual(limiter.active_percent, 0)
        self.assertEqual(
            k32.jobs[first_job],
            (JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP, 10000),
        )
        self.assertEqual(limiter.job_handle, first_job)

        # 4. Honest failure reporting when BOTH reset paths fail (never reports Off or closes handle)
        limiter.apply_limit(6924, 35)
        k32.reject_all_resets = True
        r_fail = limiter.clear(close_handle=False)
        self.assertFalse(r_fail.ok)
        self.assertEqual(limiter.active_percent, 35)
        self.assertEqual(limiter.job_handle, first_job)
        self.assertIn("restart roblox", r_fail.message.lower())
        self.assertIn("6924", r_fail.message)

        # 5. close() (used by _shutdown_once) resets rate control BEFORE closing job handle
        k32.reject_all_resets = False
        k32.reject_disable_zero = False
        k32.events.clear()
        r_close = limiter.close()
        self.assertTrue(r_close.ok)
        self.assertIsNone(limiter.job_handle)
        set_idx = next(i for i, e in enumerate(k32.events) if e[0] == "SetInfo" and e[3] == 0)
        close_idx = next(i for i, e in enumerate(k32.events) if e == ("CloseHandle", first_job))
        self.assertLess(set_idx, close_idx, "Rate control must be reset BEFORE closing hJob")

    def test_ui_cpu_reset_failure_and_shutdown_once_reset(self) -> None:
        import sys
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from app.process_tools import CpuLimitResult
        from app.ui import AntiAfkWindow

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as tmpdir:
            win = AntiAfkWindow(config_path=Path(tmpdir) / "config.json")
            win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            try:
                # Confirm only Off, 20%, 35%, 50% presets exist in UI
                self.assertEqual([pct for _b, pct in win._cpu_buttons], [0, 20, 35, 50])

                # Simulate reset failure -> UI must NOT falsely display Status: Off
                fake_limiter = MagicMock()
                fake_limiter.active_percent = 35
                fake_limiter.clear.return_value = CpuLimitResult(
                    False,
                    6924,
                    35,
                    3500,
                    "Reset failed (Win32 code 5) — 35% cap may still be active on PID 6924. Restart Roblox.",
                )
                fake_limiter.close.return_value = CpuLimitResult(True, 6924, 0, 0, "Status: Off")
                win._cpu_limiter = fake_limiter

                win._select_cpu_limit(0)
                status_text = win.cpu_status_label.text()
                self.assertNotEqual(status_text.strip(), "Status: Off")
                self.assertIn("6924", status_text)
                self.assertIn("Restart Roblox", status_text)

                # _shutdown_once() must call cpu_limiter.close() to reset & close safely
                win._shutdown_once()
                fake_limiter.close.assert_called_once()
            finally:
                win._shutdown_once()
                qt_app.processEvents()

    def test_ico_multiresolution_and_wm_seticon_lifecycle(self) -> None:
        from PIL import Image
        from app.config import get_resource_path
        from app.win32_utils import ICON_BIG, ICON_SMALL, WM_SETICON, WindowIconHandles

        ico_path = get_resource_path("assets/icon.ico")
        self.assertTrue(ico_path.is_file())
        with Image.open(ico_path) as im:
            sizes = im.info.get("sizes", set())
        for expected in ((16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)):
            self.assertIn(expected, sizes, f"Missing {expected} frame in assets/icon.ico")

        mock_u32 = MagicMock()
        mock_u32.GetSystemMetrics.side_effect = [16, 16, 32, 32]
        mock_u32.LoadImageW.side_effect = [1001, 1002]

        handles = WindowIconHandles(ico_path, user32_backend=mock_u32)
        self.assertTrue(handles.loaded)

        # Applying to main window and mini overlay sends ICON_SMALL and ICON_BIG without destroying handles
        self.assertTrue(handles.apply_to_hwnd(500))
        self.assertTrue(handles.apply_to_hwnd(600))
        self.assertEqual(mock_u32.DestroyIcon.call_count, 0)
        sent = [(c.args[1], c.args[2], c.args[3]) for c in mock_u32.SendMessageW.call_args_list]
        self.assertEqual(
            sent,
            [
                (WM_SETICON, ICON_SMALL, 1001),
                (WM_SETICON, ICON_BIG, 1002),
                (WM_SETICON, ICON_SMALL, 1001),
                (WM_SETICON, ICON_BIG, 1002),
            ],
        )

        # Destroy only happens once on shutdown
        handles.destroy()
        handles.destroy()
        self.assertEqual(mock_u32.DestroyIcon.call_count, 2)

    def test_ram_cleaner_reclaims_mb_and_handles_access_denied(self) -> None:
        from app.process_tools import ERROR_ACCESS_DENIED, trim_process_working_set

        readings = iter([920.0, 540.0])
        res = trim_process_working_set(
            4321,
            open_process_fn=lambda *_a: 555,
            empty_ws_fn=lambda _h: True,
            close_handle_fn=lambda _h: True,
            get_last_error_fn=lambda: 0,
            mem_reader=lambda _pid: next(readings),
        )
        self.assertTrue(res.ok)
        self.assertAlmostEqual(res.reclaimed_mb, 380.0, places=1)

        denied = trim_process_working_set(
            4321,
            open_process_fn=lambda *_a: 0,
            empty_ws_fn=lambda _h: True,
            close_handle_fn=lambda _h: True,
            get_last_error_fn=lambda: ERROR_ACCESS_DENIED,
            mem_reader=lambda _pid: 900.0,
        )
        self.assertFalse(denied.ok)
        self.assertIn("accessdenied", denied.message.lower())

    def test_macro_json_import_export_and_cancellation(self) -> None:
        from app.macros import (
            MacroDefinition,
            MacroPlayer,
            MacroStep,
            export_macro,
            import_macro,
            save_macro,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            macros_dir = Path(tmpdir) / "macros"
            exp_path = Path(tmpdir) / "shared_macro.json"

            macro = MacroDefinition(
                name="JumpAndWait",
                trigger="AFK",
                steps=[
                    MacroStep(type="key_hold", key="space", duration=1.5),
                    MacroStep(type="delay", seconds=0.5),
                ],
            )
            save_macro(macro, macros_dir)
            export_macro(macro, exp_path)
            imported = import_macro(exp_path, macros_dir)
            self.assertEqual(imported.name, "JumpAndWait")
            self.assertEqual(len(imported.steps), 2)

            # Cancel playback mid-key_hold and verify keyUp runs
            fake_input = FakeInputBackend()
            player = MacroPlayer(input_backend=fake_input)
            stop_ev = threading.Event()

            result_box: list[tuple[bool, str]] = []
            t = threading.Thread(
                target=lambda: result_box.append(player.run_sync(imported, stop_ev))
            )
            t.start()
            self.assertTrue(fake_input.key_down_signal.wait(timeout=2.0))
            stop_ev.set()
            t.join(timeout=2.0)

            self.assertEqual(fake_input.held_keys, set())
            self.assertIn(("keyUp", "space"), fake_input.events)
            self.assertFalse(result_box[0][0])

    def test_webhook_url_validation_masking_and_payload(self) -> None:
        from app.webhooks import (
            build_embed_payload,
            is_valid_discord_webhook_url,
            mask_webhook_url,
            post_webhook_payload,
        )

        valid_url = "https://discord.com/api/webhooks/123456789012345678/AbCdEfGhIjKlMnOpQrSt"
        self.assertTrue(is_valid_discord_webhook_url(valid_url))
        self.assertFalse(is_valid_discord_webhook_url("http://discord.com/api/webhooks/123/abcdef123456"))
        self.assertFalse(is_valid_discord_webhook_url("https://evil.example.com/api/webhooks/123/abcdef123456"))

        masked = mask_webhook_url(valid_url)
        self.assertNotIn("AbCdEfGhIjKlMnOpQrSt", masked)
        self.assertIn("••••", masked)

        payload = build_embed_payload("session", "Started", "Target active")
        self.assertEqual(payload["embeds"][0]["title"], "Started")
        self.assertIn("footer", payload["embeds"][0])

        class _FakeResp:
            status = 204
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        ok, msg = post_webhook_payload(valid_url, payload, urlopen_fn=lambda req, timeout=5.0: _FakeResp())
        self.assertTrue(ok)
        self.assertNotIn("AbCdEfGhIjKlMnOpQrSt", msg)

    def test_reconnect_url_validation_and_retry_cap(self) -> None:
        from app.reconnect import ReconnectMonitor, is_valid_reconnect_url

        self.assertTrue(is_valid_reconnect_url("roblox://experiences/start?placeId=123456"))
        self.assertTrue(is_valid_reconnect_url("https://www.roblox.com/games/123456/My-Game"))
        self.assertFalse(is_valid_reconnect_url("file:///C:/Windows/System32/cmd.exe"))
        self.assertFalse(is_valid_reconnect_url("http://www.roblox.com/games/123456"))
        self.assertFalse(is_valid_reconnect_url("roblox://"))

        now = [1000.0]
        launched: list[str] = []
        mon = ReconnectMonitor(
            launcher_fn=launched.append,
            clock=lambda: now[0],
        )
        url = "roblox://experiences/start?placeId=123456"
        for i in range(3):
            ok, _ = mon.attempt_relaunch(url, f"drop #{i+1}")
            self.assertTrue(ok)
            now[0] += 10.0

        # 4th attempt within 15 minutes must be capped
        ok4, msg4 = mon.attempt_relaunch(url, "drop #4")
        self.assertFalse(ok4)
        self.assertIn("retry limit", msg4.lower())
        self.assertEqual(len(launched), 3)

        # After 15 minutes pass, budget slides open again
        now[0] += 905.0
        ok5, _ = mon.attempt_relaunch(url, "drop #5")
        self.assertTrue(ok5)
        self.assertEqual(len(launched), 4)

    def test_engine_shutdown_once_is_idempotent(self) -> None:
        fake_input = FakeInputBackend()
        fake_win32 = FakeWin32Backend(focused=True)
        engine = AntiAfkEngine(input_backend=fake_input, win32_backend=fake_win32)
        engine.start(AppConfig(actions=["space"], interval_min=30, interval_max=30))
        engine.shutdown_once(timeout=2.0)
        engine.shutdown_once(timeout=2.0)  # Calling twice must stay safe and clean
        self.assertEqual(engine.state, EngineState.IDLE)
        self.assertEqual(fake_input.held_keys, set())


class TestAuditHardeningFixes(unittest.TestCase):
    """Tests covering all audit bug fixes & security hardening items."""

    def test_reconnect_url_strict_allowlist_and_traversal_rejection(self) -> None:
        from app.reconnect import is_valid_reconnect_url

        # Valid official formats (must NOT break deep links)
        valid_urls = [
            "https://www.roblox.com/games/123456",
            "https://www.roblox.com/games/123456/My-Game-Name",
            "https://www.roblox.com/games/123456/My-Game?privateServerLinkCode=abc_123",
            "https://www.roblox.com/games/start?placeId=123456",
            "https://www.roblox.com/games/start?placeId=123456&gameInstanceId=abc-123&launchData=hello%20world&linkCode=XYZ_9",
            "roblox://placeId=123456",
            "roblox://placeId=123456&gameInstanceId=inst_1&linkCode=code99",
            "roblox://experiences/start?placeId=123456",
            "roblox://experiences/start?placeId=123456&gameInstanceId=inst-2&launchData=test",
        ]
        for u in valid_urls:
            self.assertTrue(is_valid_reconnect_url(u), f"Expected valid: {u}")

        # Rejected bypasses, traversals, bad schemes/hosts/params
        invalid_urls = [
            "",
            "roblox://",
            "roblox://evil/run?placeId=123456",
            "roblox://experiences/start?placeId=notanumber",
            "roblox://experiences/start?placeId=123456&exec=cmd.exe",
            "roblox://placeId=123456&evil=1",
            "https://www.roblox.com/games/../../evil",
            "https://www.roblox.com/games/%2e%2e/123456",
            "https://user:pass@www.roblox.com/games/123456",
            "https://www.roblox.com:8443/games/123456",
            "https://evil.com/games/123456",
            "https://www.roblox.com/games/123456#frag",
            "https://www.roblox.com/games/123456 with space",
            "https://www.roblox.com/games/123456\x00",
            "https://www.roblox.com/games/start?gameInstanceId=abc",  # missing placeId
            "https://www.roblox.com/games/start?placeId=123&badParam=1",
            "file:///C:/Windows/System32/cmd.exe",
        ]
        for u in invalid_urls:
            self.assertFalse(is_valid_reconnect_url(u), f"Expected invalid: {u}")

    def test_macro_reserved_names_size_step_cap_and_type_validation(self) -> None:
        from app.macros import (
            MAX_MACRO_FILE_BYTES,
            MAX_MACRO_STEPS,
            MacroDefinition,
            MacroStep,
            MacroValidationError,
            _macro_file_path,
            load_macro,
            sanitize_macro_name,
            validate_macro,
        )

        # Reserved names, traversal dots, and trailing dots rejected
        for bad_name in (".", "..", "...", "CON", "PRN", "AUX", "NUL", "COM1", "LPT9", "con.txt", "a..b"):
            self.assertEqual(sanitize_macro_name(bad_name), "", f"Should reject '{bad_name}'")

        with tempfile.TemporaryDirectory() as tmpdir:
            macros_dir = Path(tmpdir) / "macros"
            macros_dir.mkdir()

            with self.assertRaises(MacroValidationError):
                _macro_file_path(macros_dir, "CON")
            with self.assertRaises(MacroValidationError):
                _macro_file_path(macros_dir, "..")

            # Oversized macro file (> 256 KB) rejected before reading
            big_file = macros_dir / "huge.json"
            big_file.write_bytes(b" " * (MAX_MACRO_FILE_BYTES + 10))
            with self.assertRaises(MacroValidationError):
                load_macro(big_file)

            # Excess step count (> 500) rejected
            too_many = {
                "name": "ManySteps",
                "steps": [{"type": "delay", "seconds": 0.1}] * (MAX_MACRO_STEPS + 1),
            }
            with self.assertRaises(MacroValidationError):
                MacroDefinition.from_dict(too_many)

            m_over = MacroDefinition(
                name="ManySteps",
                steps=[MacroStep(type="delay", seconds=0.1)] * (MAX_MACRO_STEPS + 1),
            )
            self.assertTrue(validate_macro(m_over))

        # Bad types, bool, NaN, inf in MacroStep.from_dict -> MacroValidationError
        bad_steps = [
            {"type": "key_hold", "key": "space", "duration": True},
            {"type": "key_hold", "key": "space", "duration": float("nan")},
            {"type": "key_hold", "key": "space", "duration": float("inf")},
            {"type": "key_hold", "key": "space", "duration": "not-a-float"},
            {"type": "mouse_click", "button": "left", "rel_x": True, "rel_y": 10},
            {"type": "scroll", "clicks": False},
            {"type": "delay", "seconds": float("nan")},
        ]
        for step_dict in bad_steps:
            with self.assertRaises(MacroValidationError, msg=f"Should reject {step_dict}"):
                MacroStep.from_dict(step_dict)

    def test_hide_game_does_not_trigger_false_reconnect_relaunch(self) -> None:
        from app.reconnect import ReconnectConfig, ReconnectMonitor
        from app.win32_utils import WindowInfo

        state = {"visible": True, "hidden_alive": False}
        launched: list[str] = []

        def fake_find(_mode, _proc, _title):
            if state["visible"]:
                return WindowInfo(hwnd=100, title="Roblox", process_name="RobloxPlayerBeta.exe")
            return None

        mon = ReconnectMonitor(
            find_window_fn=fake_find,
            is_target_hidden_fn=lambda: state["hidden_alive"],
            launcher_fn=launched.append,
        )
        cfg = ReconnectConfig(
            enabled=True,
            target_url="roblox://placeId=123456",
            poll_interval_sec=0.05,
            cooldown_sec=0.05,
        )
        # Override poll floor indirectly by testing _watch_loop logic quickly via stop
        # Simulate: seen visible -> intentionally hidden (must NOT launch) -> actually exits (MUST launch)
        ok, _ = mon.start(
            ReconnectConfig(
                enabled=True,
                target_url="roblox://placeId=123456",
                poll_interval_sec=1.0,
                cooldown_sec=1.0,
            )
        )
        self.assertTrue(ok)
        try:
            time.sleep(0.15)
            # Hide Roblox intentionally
            state["visible"] = False
            state["hidden_alive"] = True
            time.sleep(1.25)
            self.assertEqual(launched, [], "Hiding Roblox must NOT trigger false reconnect relaunch")

            # Now Roblox actually exits while hidden
            state["hidden_alive"] = False
            deadline = time.monotonic() + 2.5
            while not launched and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(launched, ["roblox://placeId=123456"])
        finally:
            mon.stop()

    def test_cpu_limiter_fail_closed_on_query_failure_pid_reuse_and_exe_check(self) -> None:
        import ctypes
        from app.process_tools import (
            CpuLimiter,
            JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS,
            _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION,
        )

        class FakeK32:
            def __init__(self) -> None:
                self.next_job = 800
                self.jobs: dict[int, tuple[int, int]] = {}
                self.query_should_fail = False
                self.last_error = 0
                self.created_jobs: list[int] = []
                self.closed: list[int] = []
                self.assigned: list[tuple[int, int]] = []

            def get_last_error(self) -> int:
                return self.last_error

            def CreateJobObjectW(self, _sa, _name):
                jid = self.next_job
                self.next_job += 1
                self.jobs[jid] = (0, 0)
                self.created_jobs.append(jid)
                return jid

            def SetInformationJobObject(self, job_h, info_class, info_ptr, _size):
                jid = int(getattr(job_h, "value", job_h))
                info = ctypes.cast(
                    info_ptr, ctypes.POINTER(_JOBOBJECT_CPU_RATE_CONTROL_INFORMATION)
                ).contents
                if info_class == JOB_OBJECT_CPU_RATE_CONTROL_INFO_CLASS:
                    self.jobs[jid] = (int(info.ControlFlags), int(info.CpuRate))
                return True

            def QueryInformationJobObject(self, job_h, _cls, info_ptr, _size, _ret_ptr):
                if self.query_should_fail:
                    self.last_error = 5
                    return False
                jid = int(getattr(job_h, "value", job_h))
                flags, rate = self.jobs.get(jid, (0, 0))
                out = ctypes.cast(
                    info_ptr, ctypes.POINTER(_JOBOBJECT_CPU_RATE_CONTROL_INFORMATION)
                ).contents
                out.ControlFlags = flags
                out.CpuRate = rate
                return True

            def OpenProcess(self, _access, _inherit, pid):
                return 5000 + int(getattr(pid, "value", pid))

            def AssignProcessToJobObject(self, job_h, proc_h):
                self.assigned.append((int(getattr(job_h, "value", job_h)), int(proc_h)))
                return True

            def CloseHandle(self, h):
                self.closed.append(int(getattr(h, "value", h)))
                return True

        k32 = FakeK32()
        create_time = {"val": 111111}
        exe_name = {"val": "RobloxPlayerBeta.exe"}

        limiter = CpuLimiter(
            kernel32_backend=k32,
            get_last_error_fn=k32.get_last_error,
            pid_alive_fn=lambda _pid: True,
            get_process_create_time_fn=lambda _pid: create_time["val"],
            get_handle_process_name_fn=lambda _h: exe_name["val"],
        )

        # 1. Exe name mismatch refuses to bind & closes both job and process handles
        exe_name["val"] = "notepad.exe"
        bad_exe = limiter.apply_limit(4242, 35, expected_process_name="RobloxPlayerBeta.exe")
        self.assertFalse(bad_exe.ok)
        self.assertIn("notepad.exe", bad_exe.message.lower())
        self.assertIsNone(limiter.job_handle)
        self.assertEqual(len(k32.assigned), 0)
        self.assertIn(800, k32.closed)

        # 2. Correct exe binds cleanly
        exe_name["val"] = "RobloxPlayerBeta.exe"
        ok_res = limiter.apply_limit(4242, 35, expected_process_name="RobloxPlayerBeta.exe")
        self.assertTrue(ok_res.ok)
        first_job = limiter.job_handle
        self.assertIsNotNone(first_job)

        # 3. QueryInformationJobObject == False MUST fail-closed (never report Off!)
        k32.query_should_fail = True
        fail_res = limiter.clear(close_handle=False)
        self.assertFalse(fail_res.ok)
        self.assertEqual(limiter.active_percent, 35)
        self.assertEqual(limiter.job_handle, first_job)
        k32.query_should_fail = False

        # 4. PID reuse (different creation time on same PID 4242) closes stale job and creates fresh job
        create_time["val"] = 222222
        reused_res = limiter.apply_limit(4242, 50, expected_process_name="RobloxPlayerBeta.exe")
        self.assertTrue(reused_res.ok)
        self.assertNotEqual(limiter.job_handle, first_job)
        self.assertIn(first_job, k32.closed)

    def test_ram_cleaner_verifies_process_name_before_trimming(self) -> None:
        from app.process_tools import trim_process_working_set

        trimmed = []
        closed = []
        res = trim_process_working_set(
            7777,
            expected_process_name="RobloxPlayerBeta.exe",
            get_handle_process_name_fn=lambda _h: "chrome.exe",
            open_process_fn=lambda *_a: 999,
            empty_ws_fn=lambda h: trimmed.append(h) or True,
            close_handle_fn=lambda h: closed.append(h) or True,
            get_last_error_fn=lambda: 0,
            mem_reader=lambda _pid: 800.0,
        )
        self.assertFalse(res.ok)
        self.assertIn("chrome.exe", res.message.lower())
        self.assertEqual(trimmed, [], "EmptyWorkingSet must not run on mismatched process")
        self.assertEqual(closed, [999], "Handle must still be closed on mismatch")

    def test_user_safe_tracker_negative_skew_and_release_all_keys_marks_synthetic(self) -> None:
        from app.macros import MacroPlayer
        from app.process_tools import UserSafeTracker, _tick_diff_ms

        # Negative skew (now < ref_tick by 5ms) must clamp to 0ms instead of ~49.7 days
        self.assertEqual(_tick_diff_ms(1000, 1005), 0)
        # True 32-bit wraparound still returns 512ms
        self.assertEqual(_tick_diff_ms(0x00000100, 0xFFFFFF00), 512)

        now_tick = [1000]
        last_input = [1005]  # 5ms ahead of GetTickCount due to clock granularity
        tracker = UserSafeTracker(
            get_last_input=lambda: last_input[0],
            get_now_tick=lambda: now_tick[0],
        )
        active, idle_sec = tracker.is_user_active(idle_threshold_sec=10.0)
        self.assertTrue(active)
        self.assertEqual(idle_sec, 0.0)

        # Engine.release_all_keys() marks synthetic input
        synth_ticks = [5000]
        eng_tracker = UserSafeTracker(
            get_last_input=lambda: 0,
            get_now_tick=lambda: synth_ticks[0],
        )
        fake_in = FakeInputBackend()
        eng = AntiAfkEngine(
            input_backend=fake_in,
            win32_backend=FakeWin32Backend(),
            user_safe_tracker=eng_tracker,
        )
        eng._active_keys.add("w")
        eng.release_all_keys()
        self.assertEqual(eng_tracker.last_synthetic_tick, 5000)

        # MacroPlayer.release_all_keys() also marks synthetic input
        macro_marks: list[int] = []
        player = MacroPlayer(
            input_backend=fake_in,
            on_synthetic_input=lambda: macro_marks.append(1),
        )
        player._active_keys.add("space")
        player.release_all_keys()
        self.assertEqual(len(macro_marks), 1)

    def test_webhook_hardening_validation_429_redirects_and_truncation(self) -> None:
        import urllib.error
        from app.webhooks import (
            MAX_EMBED_DESC_LEN,
            MAX_EMBED_TITLE_LEN,
            MAX_EMBED_TOTAL_LEN,
            _NoRedirectHandler,
            build_embed_payload,
            is_valid_discord_webhook_url,
            post_webhook_payload,
        )

        # Host/path/query strict validation
        self.assertTrue(
            is_valid_discord_webhook_url(
                "https://canary.discord.com/api/v10/webhooks/123456789/AbCdEfGhIjKl?wait=true&thread_id=987654"
            )
        )
        for bad in (
            "https://user:pass@discord.com/api/webhooks/123456/AbCdEfGhIjKl",
            "https://discord.com:8443/api/webhooks/123456/AbCdEfGhIjKl",
            "https://discord.com/foo/api/webhooks/123456/AbCdEfGhIjKl",
            "https://discord.com/api/webhooks/123456/AbCdEfGhIjKl/extra",
            "https://discord.com/api/webhooks/123456/AbCdEfGhIjKl#frag",
            "https://discord.com/api/webhooks/123456/AbCdEfGhIjKl?thread_id=abc",
            "https://discord.com/api/webhooks/123456/AbCdEfGhIjKl?unknown=1",
        ):
            self.assertFalse(is_valid_discord_webhook_url(bad), f"Should reject {bad}")

        # _NoRedirectHandler rejects 302 redirects
        handler = _NoRedirectHandler()
        fake_req = MagicMock()
        fake_req.full_url = "https://discord.com/api/webhooks/123/AbCdEfGhIjKl"
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            handler.redirect_request(fake_req, None, 302, "Found", {}, "https://evil.example/")
        ctx.exception.close()

        # HTTP 429 honors capped Retry-After and retries once
        valid_url = "https://discord.com/api/webhooks/123456789/SecretTokenValue123"
        slept: list[float] = []
        calls = {"n": 0}

        class _OkResp:
            status = 204
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        def fake_urlopen(_req, timeout=5.0):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(
                    valid_url, 429, "Too Many Requests", {"Retry-After": "999"}, None
                )
            return _OkResp()

        payload = build_embed_payload(
            "test",
            "T" * 400,
            "D" * 3500,
            fields=[{"name": f"Field {i}", "value": "V" * 1000} for i in range(10)],
        )
        embed = payload["embeds"][0]
        self.assertLessEqual(len(embed["title"]), MAX_EMBED_TITLE_LEN)
        self.assertLessEqual(len(embed["description"]), MAX_EMBED_DESC_LEN)
        total_len = (
            len(embed["title"])
            + len(embed["description"])
            + len(embed["footer"]["text"])
            + sum(len(f["name"]) + len(f["value"]) for f in embed.get("fields", []))
        )
        self.assertLessEqual(total_len, MAX_EMBED_TOTAL_LEN)

        ok, msg = post_webhook_payload(
            valid_url, payload, urlopen_fn=fake_urlopen, sleep_fn=slept.append
        )
        self.assertTrue(ok)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(slept, [30.0])  # capped at MAX_RETRY_AFTER_SEC
        self.assertNotIn("SecretTokenValue123", msg)

    def test_xml_validates_before_backup_and_enforces_size_cap(self) -> None:
        from app.roblox_settings import MAX_XML_SIZE_BYTES, get_backup_xml_path, set_framerate_cap

        with tempfile.TemporaryDirectory() as tmpdir:
            # Corrupted XML must NOT create a .bak file
            bad_xml = Path(tmpdir) / "GlobalBasicSettings_13.xml"
            bad_xml.write_text("<roblox><broken", encoding="utf-8")
            res = set_framerate_cap(30, xml_path=bad_xml)
            self.assertFalse(res.ok)
            self.assertFalse(get_backup_xml_path(bad_xml).exists())

            # Oversized XML (> 5 MB) rejected without creating .bak
            huge_xml = Path(tmpdir) / "HugeSettings.xml"
            huge_xml.write_bytes(b" " * (MAX_XML_SIZE_BYTES + 1))
            res_big = set_framerate_cap(30, xml_path=huge_xml)
            self.assertFalse(res_big.ok)
            self.assertIn("5 mb", res_big.message.lower())
            self.assertFalse(get_backup_xml_path(huge_xml).exists())

    def test_hotkey_atomic_swap_preserves_previous_on_failure(self) -> None:
        from app.win32_utils import GlobalHotkeyManager, WM_QUIT

        class FakeUser32:
            def __init__(self) -> None:
                self.reject_vks: set[int] = set()
                self.active_vks: set[int] = set()
                self.quit_events: dict[int, threading.Event] = {}

            def RegisterHotKey(self, _hwnd, _hid, _mods, vk):
                if vk in self.reject_vks:
                    return False
                self.active_vks.add(vk)
                return True

            def GetMessageW(self, msg_ptr, _hwnd, _min, _max):
                tid = threading.get_ident()
                ev = self.quit_events.setdefault(tid, threading.Event())
                ev.wait(timeout=2.0)
                return 0

            def UnregisterHotKey(self, _hwnd, _hid):
                self.active_vks.clear()
                return True

            def PostThreadMessageW(self, tid, msg, _w, _l):
                if msg == WM_QUIT:
                    ev = self.quit_events.get(int(getattr(tid, "value", tid)))
                    if ev is not None:
                        ev.set()
                return True

        class FakeK32:
            def GetCurrentThreadId(self):
                return threading.get_ident()

        u32 = FakeUser32()
        k32 = FakeK32()
        mgr = GlobalHotkeyManager(
            on_trigger=lambda: None,
            user32_backend=u32,
            kernel32_backend=k32,
            get_last_error_fn=lambda: 1409,
        )
        try:
            ok1, _ = mgr.register("F8")
            self.assertTrue(ok1)
            self.assertEqual(mgr.active_hotkey, "F8")

            # Invalid syntax must NOT unregister F8
            ok_inv, _ = mgr.register("NOT_A_KEY")
            self.assertFalse(ok_inv)
            self.assertEqual(mgr.active_hotkey, "F8")

            # Conflicting hotkey (RegisterHotKey returns False for F9=0x78) rolls back to F8
            u32.reject_vks.add(0x78)
            ok_fail, msg_fail = mgr.register("F9")
            self.assertFalse(ok_fail)
            self.assertIn("kept 'f8'", msg_fail.lower())
            self.assertEqual(mgr.active_hotkey, "F8")
        finally:
            mgr.unregister()

    def test_overlay_clamping_icon_reload_and_config_backup(self) -> None:
        import sys
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication
        from app.config import AppConfig, get_resource_path, load_config_with_status
        from app.ui import MiniOverlayWindow
        from app.win32_utils import WindowIconHandles

        # 1. Config backup on invalid JSON + aligned cpu_limit_percent validation (1..19 rejected)
        bad_cpu_cfg = AppConfig(cpu_limit_percent=10)
        self.assertTrue(bad_cpu_cfg.validate(), "cpu_limit_percent=10 must be rejected by validate()")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text('{"cpu_limit_percent": 15, "interval_min": 50, "interval_max": 10}', encoding="utf-8")
            res = load_config_with_status(cfg_path)
            self.assertTrue(res.recovered)
            bak = Path(tmpdir) / "config.json.bak"
            self.assertTrue(bak.is_file(), "Rejected config.json must be backed up to config.json.bak")

        # 2. WindowIconHandles.load() destroys previous HICONs on reload
        ico_path = get_resource_path("assets/icon.ico")
        mock_u32 = MagicMock()
        mock_u32.GetSystemMetrics.side_effect = [16, 16, 32, 32, 16, 16, 32, 32]
        mock_u32.LoadImageW.side_effect = [101, 102, 201, 202]
        handles = WindowIconHandles(ico_path, user32_backend=mock_u32)
        self.assertTrue(handles.load(ico_path))
        destroyed_ids = [int(getattr(c.args[0], "value", c.args[0])) for c in mock_u32.DestroyIcon.call_args_list]
        self.assertEqual(destroyed_ids, [101, 102])
        handles.destroy()

        # 3. MiniOverlayWindow clamps out-of-bounds positions inside screen availableGeometry
        qt_app = QApplication.instance() or QApplication(sys.argv)
        overlay = MiniOverlayWindow()
        try:
            screen = QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                cx, cy = overlay._clamp_to_screen(999999, 999999, ref_point=QPoint(avail.center()))
                self.assertLessEqual(cx + overlay.width(), avail.right() + 1)
                self.assertLessEqual(cy + overlay.height(), avail.bottom() + 1)
                cx2, cy2 = overlay._clamp_to_screen(-999999, -999999, ref_point=QPoint(avail.center()))
                self.assertGreaterEqual(cx2, avail.left())
                self.assertGreaterEqual(cy2, avail.top())
        finally:
            overlay.stop_timers()
            overlay.close()
            qt_app.processEvents()

    def test_ui_partial_start_rollback_and_macro_single_flight(self) -> None:
        import sys
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from app.macros import MacroDefinition, MacroStep
        from app.ui import AntiAfkWindow

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as tmpdir:
            win = AntiAfkWindow(config_path=Path(tmpdir) / "config.json")
            win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            try:
                # 1. Partial-start failure after engine.start() rolls back engine & unlocks UI
                fake_engine = MagicMock()
                fake_engine.is_running = False
                win._engine = fake_engine
                win._sync_background_timers = MagicMock(side_effect=RuntimeError("boom"))

                win.toggle_running()
                fake_engine.start.assert_called_once()
                fake_engine.stop.assert_called_once_with(wait=False)
                self.assertEqual(win.toggle_btn_text.text(), "Start")

                # 2. Single-flight macro execution blocks overlapping runs & cancels cleanly
                started_ev = threading.Event()
                release_ev = threading.Event()

                def slow_run(_macro, cancel_ev, target_hwnd=None):
                    started_ev.set()
                    cancel_ev.wait(timeout=2.0)
                    release_ev.set()
                    return False, "cancelled"

                win._macro_player.run_sync = slow_run  # type: ignore[method-assign]
                m = MacroDefinition(name="Slow", steps=[MacroStep(type="delay", seconds=1.0)])
                self.assertTrue(win._start_macro_async(m, "TestMacro1"))
                self.assertTrue(started_ev.wait(timeout=2.0))
                self.assertFalse(win._start_macro_async(m, "TestMacro2"), "Overlapping macro must be blocked")
                win._cancel_active_macro(wait=True, timeout=2.0)
                self.assertTrue(release_ev.is_set())
            finally:
                win._shutdown_once()
                qt_app.processEvents()


if __name__ == "__main__":
    unittest.main()
