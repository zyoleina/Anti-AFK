<div align="center">
  <img src="assets/icon.png" alt="Anti-AFK logo" width="84" />
  <h1>Anti-AFK</h1>
  <p>A lightweight, single-window Windows desktop utility for Roblox built with Python, PySide6, and native Win32 APIs.</p>

  <p>
    <img src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4?style=flat-square" alt="Platform: Windows 10/11" />
    <img src="https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/UI-PySide6-41CD52?style=flat-square" alt="UI: PySide6" />
    <img src="https://img.shields.io/badge/tests-83%20passed-2EA44F?style=flat-square" alt="Tests: 83 passed" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPLv3-blue?style=flat-square" alt="License: GPLv3" /></a>
  </p>

  <p>
    <a href="#features">Features</a> ·
    <a href="#security--reliability">Security &amp; Reliability</a> ·
    <a href="#getting-started">Getting Started</a> ·
    <a href="#project-structure">Project Structure</a> ·
    <a href="#troubleshooting">Troubleshooting</a>
  </p>
</div>

<p align="center">
  <img width="775" height="412" alt="Screenshot 2026-12-24 161421" src="https://github.com/user-attachments/assets/a721de6c-5cf7-40c4-b7c2-9a787a890ceb" />
</p>

## Design Principles

- **Single-window scope:** Targets one active `RobloxPlayerBeta.exe` window. Contains no `ROBLOX_singletonMutex` or multi-instance workarounds.
- **No injection or Fast Flag overrides:** Uses standard Windows `SendInput()` instead of DLL/memory injection, and edits `GlobalBasicSettings_13.xml` instead of local Fast Flags (`ClientAppSettings.json`).
- **Low overhead & safe teardown:** Compact dark frosted-glass interface with a non-focus-stealing mini overlay, system tray integration, shared input locking, and ordered shutdown cleanup.

## Features

| Tab | Capabilities |
| :--- | :--- |
| **Run** | Session countdown, live status indicator, `Start` / `Stop` (`F8`), manual `Test` trigger, mini overlay toggle, runtime counters (`Uptime`, `Sent`, `Skipped`, `RAM`), and collapsible activity log. |
| **Actions** | Configurable keep-alive action pool, interval presets, safe click picker, and JSON **Macros** (`macros/`) supporting import/export, focus-aware Quick Record, step editing, test playback, and triggers (`AFK`, `Interval`, `Reconnect`). |
| **System** | **Safe FPS Capper** (`GlobalBasicSettings_13.xml` `FramerateCap` presets `5`–`240` with atomic `.bak` backup & `Restore Original`), **CPU Limiter** (Win32 Job Object presets: `Off`, `20%`, `35%`, `50%`), **RAM Cleaner** (`EmptyWorkingSet`, manual `Clean Now` + optional auto-clean defaulting to `300 s` / `750 MB`), and **Hide / Restore Roblox Window** with custom hotkey, orphaned-window `Recover` button, and hidden-target warning indicator. |
| **Alerts** | **Discord Webhooks** via stdlib `urllib.request` (non-blocking daemon thread, masked URL input, event toggles, periodic heartbeat with opt-in client-rect snapshot, test send) and optional **Auto-Reconnect (Beta)** (disabled by default, process-exit watcher aware of `Hide Game`, retry cap/cooldown, error-code policy abstraction with `crop` fallback). |
| **Settings** | Target window matching, focus / auto-focus and **User-Safe** idle detection (`GetLastInputInfo`), customizable global hotkeys, backdrop modes (`Acrylic`, `Mica`, `Solid Dark`), frost tint slider, screen-clamped mini overlay placement (`Top-Left`, `Top-Right`, `Bottom-Left`, `Bottom-Right`, `Follow Cursor`), tray options, and reset defaults. |

### Desktop Integration

- Custom frameless title bar (`Pin`, `Minimize`, `Close`) with multi-resolution `assets/icon.ico` (7 RGBA frames from `16×16` to `256×256`) applied via `QApplication`, `WM_SETICON` (`ICON_SMALL` / `ICON_BIG`), persistent `HICON` handles, and `pystray` system tray icon. When a custom `--config` profile is loaded, the title bar displays `Anti-AFK · <profile_filename>` with the full path in its tooltip.
- **Mini Floating Overlay** combines `Qt.WindowDoesNotAcceptFocus`, `WS_EX_NOACTIVATE`, and `WM_MOUSEACTIVATE → MA_NOACTIVATE`, with multi-monitor clamping to `availableGeometry()` during `Follow Cursor`, drag, and corner snap. Routes through shared `app/theme.py` helpers (`apply_window_backdrop`, `set_dwm_rounded_corners`) for live backdrop and frost-tint syncing with the main window.
- **Global Hotkey** swapping unregisters the active binding when applying a replacement and attempts to roll back to the previous hotkey if `RegisterHotKey` fails.

### What's New in v1.1.0

- **Smart Defer:** When user-safe detection spots active input, cycles defer briefly via triangular sampling within `[smart_defer_min_sec, smart_defer_max_sec]` (defaults: `30`–`60 s`, validated range `10`–`300 s`) instead of resetting the entire AFK interval. Capped at `interval_max`, with a single warning log when remaining budget drops below `smart_defer_min_sec`.
- **Anti-Pattern Profiles & Non-Uniform Jitter:** Added `anti_pattern_profile` presets (`standard`, `static_trading`, `simulator`, `obby_platformer`) and bounded triangular interval jitter (`mode_ratio = 0.55`) within `[interval_min, interval_max]`.
- **Overnight Mode (OS-native Win32 APIs):**
  - **Keep-Awake** (`keep_awake_enabled`, default `false`): Prevents system sleep while running via `SetThreadExecutionState` on the UI main thread (`KeepAwakeController`).
  - **Fullscreen App Guard** (`fullscreen_guard_enabled`, default `true`): Checks `SHQueryUserNotificationState` (`is_fullscreen_app_active`) to pause `auto_focus_target` once per transition while another fullscreen app is active.
  - **Per-App Audio Mute** (`mute_target_audio`, default `false`): Pure-`ctypes` WASAPI controller (`IAudioSessionManager2` / `ISimpleAudioVolume`) muting only the target Roblox PID and restoring its prior manual mute state on stop, error, exit, or shutdown.
- **Lightweight Multi-Profile (`--config`):** Run separate validated JSON profile files with isolated `<profile>.bak` backups, `tempfile.mkstemp` atomic writes, and deterministic per-profile `SingleInstanceGuard` mutex scoping (preserving single-window scope with no `ROBLOX_singletonMutex` bypasses).
- **Heartbeat "Proof-of-Life" Snapshot (Opt-In):** `webhook_heartbeat_snapshot` (default `false`) attaches an in-memory JPEG thumbnail of the target Roblox window client rect (max width `960 px`, max `512 KiB`) via `multipart/form-data`. Automatically falls back to a text-only heartbeat if the target is missing, hidden, minimized, solid-black, or capture fails.
- **Smart Error-Code Reader (Pluggable OCR Abstraction):** `disconnect_detection_mode` (default `"crop"`, allowlist `"crop"` / `"ocr"`) adds error-code policy handling (`277` / `279` relaunch, `264` stop reconnect + alert, `278` warn idle stop with `last_interval_sec`, `267` and unrecognized 3-digit codes pause for manual review). Currently ships with a pluggable `OcrBackend` interface (`UnavailableOcrBackend` by default; no live WinRT backend is wired yet) and falls back cleanly to `"crop"` detection when unavailable.
- **Hidden-Target Warning Guard & Focus Cleanups:** Displays `Target hidden — inputs paused until restored` and logs once per hidden transition while running (without auto-unhiding or overwriting `ERROR`); Macro **Test Run** restores `prev_hwnd` only if the target window is still foreground; rollback visual suppression clears on both `EngineState.IDLE` and `EngineState.ERROR`.

## Security & Reliability

- **Synthetic input transparency:** `SendInput()` events are still flagged by Windows (`LLKHF_INJECTED` / `LLMHF_INJECTED`). Avoiding memory tampering does not guarantee zero risk across every experience.
- **CPU Limiter (fail-closed Job Objects):** Uses a single reusable Job Object handle bound to `(pid, creation_time)` via `GetProcessTimes` and verifies executable basename (`QueryFullProcessImageNameW`) before assigning. Never sets `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. Resets via `ControlFlags = 0` with fallback to `CpuRate = 10000` (`100%`), treats failed `QueryInformationJobObject` checks as errors, never falsely reports `Status: Off`, and re-applies the active preset once per new target PID after a Roblox restart without spamming logs on failure. Extreme caps can cause stutter or disconnects.
- **RAM Cleaner:** Verifies executable image name directly on the opened process handle before calling `EmptyWorkingSet`, closing handles in `try/finally`. Working-set trimming moves pages to standby/pagefile; reported memory usage will naturally rise again.
- **XML FPS Capper:** Enforces a `5 MB` cap and validates XML structure *before* creating an atomic `.bak` backup (`temp + fsync + os.replace`). Warns if `RobloxPlayerBeta.exe` is running, since Roblox overwrites `GlobalBasicSettings_13.xml` on exit; changes apply after restarting Roblox.
- **Macro hardening:** Rejects `.`, `..`, trailing dots, and Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), enforces `macros/` path containment, caps file size at `256 KB` (`262,144` bytes) and `500` steps (during recording, manual adds, save, load, and playback), rejects `bool`/`NaN`/`inf` values, records keyboard and mouse click steps only while Roblox is focused, checks target focus per step during playback (releasing held keys on focus loss when a target window is supplied), restores `prev_hwnd` after Test Run only when the target is still foreground, and serializes runs via a shared input lock with `AntiAfkEngine`.
- **Auto-Reconnect URL validation & error-code policy:** Strictly parses with `urlparse`/`parse_qs`, blocking whitespace, control chars, userinfo, custom ports, fragments, and path traversal. Allows only official formats (`https://www.roblox.com/games/<id>[/<slug>]`, `https://www.roblox.com/games/start?placeId=...`, `roblox://placeId=<id>`, and `roblox://experiences/start?placeId=<id>` with validated optional `gameInstanceId`, `launchData`, and `linkCode`). Starting with an invalid reconnect URL aborts (or rolls back cleanly) instead of silently running without reconnect, and delayed reconnect macro triggers re-check running state and trigger mode before executing. Error-code OCR handling uses a pluggable backend only (no `powershell.exe` spawning or heavy ML dependencies) and falls back to `crop` mode when unavailable.
- **Discord Webhooks & Snapshot privacy:** Restricts hosts to `discord.com`, `discordapp.com`, `canary.discord.com`, and `ptb.discord.com`, enforces `/api[/vN]/webhooks/<id>/<token>` (optional `wait` and numeric `thread_id` query params only), uses `ssl.create_default_context()` with redirects disabled, backs off on HTTP `429` using capped `Retry-After`, truncates embeds (`title <= 256`, `description <= 2000`, combined `<= 6000`), and excludes full URLs from logs. Opt-in heartbeat snapshots capture strictly the target Roblox client rect in memory (no full desktop capture, no temp files on disk, never unhides or steals focus).
- **Multi-profile isolation:** Validates `--config` via `resolve_config_path()` and derives a deterministic mutex name (`Local\RobloxAntiAFK_SingleInstance_v2` for the default path, or with a 16-hex SHA-256 suffix for distinct custom profiles). Uses no on-disk `.lock` files.
- **Overnight Mode & Shutdown:** Runs `SetThreadExecutionState` on the persistent UI main thread (resets on stop, error, rollback, and exit), restores prior manual per-PID mute state via WASAPI, guards `GetLastInputInfo` math against small negative 32-bit tick skew, marks synthetic input during `release_all_keys()`, clears rollback visual suppression on `EngineState.ERROR` as well as `IDLE`, and stops/joins worker and macro threads *before* releasing keys, closing the CPU limiter, and restoring hidden windows.
- **Crash recovery for `Hide Game`:** Registers a best-effort `atexit` restore hook, scans for orphaned hidden `RobloxPlayerBeta.exe` windows on startup, and provides a manual **Recover** button in `System` if the app was force-killed.

## Requirements

- **OS:** Windows 10 or Windows 11 (Windows 11 recommended for `Acrylic` / `Mica` backdrops)
- **Python:** 3.10+ (when running from source or building)

## Getting Started

### Download (Windows)

Download `RobloxAntiAFK.exe` from [**Releases**](https://github.com/zyoleina/Anti-AFK/releases/latest) (or [direct download](https://github.com/zyoleina/Anti-AFK/releases/latest/download/RobloxAntiAFK.exe)).

- Keep your existing `config.json` in the same folder when updating.
- Optional: verify the lowercase SHA-256 checksum from the release notes in PowerShell:
  ```powershell
  (Get-FileHash .\RobloxAntiAFK.exe -Algorithm SHA256).Hash.ToLower()
  ```

### Run from Source

```powershell
git clone https://github.com/zyoleina/Anti-AFK.git
cd Anti-AFK
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Optional CLI flags (also supported on `RobloxAntiAFK.exe`):

```powershell
# Load a separate profile JSON (creates defaults on first save if the file does not exist yet)
python main.py --config profiles\alt.json

# Bypass the single-instance mutex guard for the same profile path
python main.py --allow-multiple
```

### Build Standalone Executable

Stop any running instance first, then build with PyInstaller using the trimmed spec (`upx=False`, `console=False`, `codesign_identity=None`):

```cmd
taskkill /F /IM RobloxAntiAFK.exe
pyinstaller --clean RobloxAntiAFK.spec
```

`RobloxAntiAFK.spec` excludes unused transitive packages (`numpy`, `yaml`, `psutil`, `charset_normalizer`, `defusedxml`, `olefile`, `unittest`, `tkinter`), unused Qt6 modules/plugins/translations (`opengl32sw.dll`, `Qt6Quick`/`Qml`/`Pdf`/`OpenGL`/`Network`/`VirtualKeyboard`, extra `imageformats`, `translations/*.qm`), and unused Pillow codecs while keeping `Qt6Core`/`Gui`/`Widgets`/`Svg`/`Xml`, `qwindows.dll`, `qsvgicon.dll`, `qico.dll`, `qsvg.dll`, `pywin32`, OpenSSL/`_ssl`, `PIL._imaging`, and `assets/icon.ico` intact (~`28.75 MiB` standalone binary, down from `65.85 MiB` in `v1.0.1`).

Output binary: `dist\RobloxAntiAFK.exe` (keep your existing `dist\config.json` intact if rebuilding over an earlier release).

### Run Unit Tests

```cmd
python -m unittest discover -s tests -v
```

Latest verified suite: **83 / 83 passing** on Python `3.14.4`.

## Configuration & Privacy

- When frozen, default `config.json` is stored next to `RobloxAntiAFK.exe` and saved atomically (`tempfile.mkstemp` + `fsync` + `os.replace`). Invalid in-progress UI edits are skipped from saving (with a warning logged) so they do not wipe existing settings; corrupted or rejected files loaded from disk are backed up to `<config_filename>.bak` before resetting to defaults.
- When `--config <path>` points to a custom folder, backups, atomic temp files, `macros/`, and `disconnect_ref.png` resolve inside that config's parent directory. Profiles placed in the app directory share `macros/` and `disconnect_ref.png`.
- `config.json`, `macros/`, `*.bak`, `*.log`, `dist/`, and `build/` are ignored by `.gitignore`.
- **Do not share `config.json` (or custom profile JSON files) publicly** — `webhook_url` is stored in plaintext locally, even though it is masked in the UI and excluded from logs.

## Project Structure

```text
Anti-AFK/
├── app/
│   ├── __init__.py         # Package metadata & __version__
│   ├── config.py           # AppConfig schema, --config validation & atomic persistence
│   ├── engine.py           # Keep-alive loop, Smart Defer, jitter, profiles & input lock
│   ├── macros.py           # Hardened JSON macro store, player & focus-aware recorder
│   ├── process_tools.py    # CPU limiter, RAM cleaner, WASAPI audio mute & visibility ctrl
│   ├── reconnect.py        # Strict Roblox URL parser, error-code policy & OCR abstraction
│   ├── roblox_settings.py  # Atomic GlobalBasicSettings_13.xml FPS cap reader/writer
│   ├── theme.py            # Dark palette & DWM backdrop/title-bar styling helpers
│   ├── tray.py             # System tray integration (pystray)
│   ├── ui.py               # PySide6 main window, 5 tabs & synced MiniOverlayWindow
│   ├── webhooks.py         # Hardened Discord webhook client & in-memory snapshot sender
│   └── win32_utils.py      # Win32 helpers, Keep-Awake, fullscreen guard, hotkeys & mutex
├── assets/
│   ├── icon.ico            # Multi-size Windows icon (16×16 to 256×256)
│   └── icon.png            # Source icon graphic
├── tests/
│   └── test_anti_afk.py    # 83 mocked unit tests
├── .gitignore
├── LICENSE
├── main.py                 # Entry point & --config / --allow-multiple CLI parsing
├── requirements.txt        # Python dependencies
└── RobloxAntiAFK.spec      # Trimmed PyInstaller build specification
```

## Troubleshooting

- **Old icon stuck in Explorer / Task Manager:** Windows caches `.exe` icons by path. Rename the `.exe` temporarily to confirm, or clear the shell icon cache from an elevated Command Prompt:
  ```cmd
  taskkill /f /im explorer.exe
  del /a /f /q "%localappdata%\IconCache.db"
  del /a /f /q "%localappdata%\Microsoft\Windows\Explorer\iconcache*"
  start explorer.exe
  ```
- **Anti-AFK pauses while `Hide Game` is active:** Windows and Roblox do not reliably route `SendInput()` to hidden windows, so Anti-AFK shows `Target hidden — inputs paused until restored` while hidden. Keep Roblox visible behind other windows (paired with **Fullscreen App Guard** and **Per-App Audio Mute** for overnight runs).
- **CPU limit feels stuck:** If the UI reports a reset error, restart `RobloxPlayerBeta.exe` (or end it via Task Manager) so Windows destroys the bound Job Object.
- **FPS Capper reverts on restart:** Close Roblox *before* changing `FramerateCap`, because Roblox flushes its in-memory settings back to XML when exiting.
- **Roblox stayed invisible after a force-kill:** Relaunch Anti-AFK (startup recovery runs automatically) or click **Recover** under `System → Target Window Visibility`.
- **Antivirus false positive on `.exe`:** Unsigned PyInstaller `--onefile` binaries (`codesign_identity=None`) can still trigger heuristic alerts even with `upx=False`. Inspect the source and build locally if preferred.

## Contributing

Issues and pull requests are welcome. Before opening a PR:

1. Keep the single-window, zero-injection scope intact.
2. Add or update unit tests in `tests/test_anti_afk.py`.
3. Confirm `python -m unittest discover -s tests -v` passes.

## Development Note

This project was built with AI coding assistance for drafting, refactoring, and static audit passes. Architecture decisions, safety boundaries, unit test verification (`83 / 83` passing), and release builds were directed, reviewed, and tested manually.

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [`LICENSE`](LICENSE) file for details.

Third-party runtime dependencies remain under their own licenses: **PySide6 / Qt** (LGPLv3 / GPLv2 / GPLv3, or commercial), **PySideSix-Frameless-Window** (LGPLv3), **pystray** (LGPL-3.0-or-later), **Pillow** (MIT-CMU), and **pydirectinput-rgx** (MIT).

## Disclaimer

This project is an independent utility and is **not affiliated with, endorsed by, or sponsored by Roblox Corporation**. Use it responsibly and follow the Terms of Service of the platform and any individual experience.
