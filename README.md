<div align="center">
  <img src="assets/icon.png" alt="Anti-AFK logo" width="84" />
  <h1>Anti-AFK</h1>
  <p>A lightweight, single-window Windows desktop utility for Roblox built with Python, PySide6, and native Win32 APIs.</p>

  <p>
    <img src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4?style=flat-square" alt="Platform: Windows 10/11" />
    <img src="https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/UI-PySide6-41CD52?style=flat-square" alt="UI: PySide6" />
    <img src="https://img.shields.io/badge/tests-<TEST_COUNT>%20passed-2EA44F?style=flat-square" alt="Tests: 54 passed" />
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
| **System** | **Safe FPS Capper** (`GlobalBasicSettings_13.xml` `FramerateCap` presets `5`–`240` with atomic `.bak` backup & `Restore Original`), **CPU Limiter** (Win32 Job Object presets: `Off`, `20%`, `35%`, `50%`), **RAM Cleaner** (`EmptyWorkingSet`, manual `Clean Now` + optional auto-clean defaulting to `300 s` / `750 MB`), and **Hide / Restore Roblox Window** with custom hotkey and orphaned-window `Recover` button. |
| **Alerts** | **Discord Webhooks** via stdlib `urllib.request` (non-blocking daemon thread, masked URL input, event toggles, periodic heartbeat, test send) and optional **Auto-Reconnect (Beta)** (disabled by default, process-exit watcher aware of `Hide Game`, retry cap/cooldown). |
| **Settings** | Target window matching, focus / auto-focus and **User-Safe** idle detection (`GetLastInputInfo`), customizable global hotkeys, backdrop modes (`Acrylic`, `Mica`, `Solid Dark`), frost tint slider, screen-clamped mini overlay placement (`Top-Left`, `Top-Right`, `Bottom-Left`, `Bottom-Right`, `Follow Cursor`), tray options, and reset defaults. |

### Desktop Integration

- Custom frameless title bar (`Pin`, `Minimize`, `Close`) with multi-resolution `assets/icon.ico` (7 RGBA frames from `16×16` to `256×256`) applied via `QApplication`, `WM_SETICON` (`ICON_SMALL` / `ICON_BIG`), persistent `HICON` handles, and `pystray` system tray icon.
- **Mini Floating Overlay** combines `Qt.WindowDoesNotAcceptFocus`, `WS_EX_NOACTIVATE`, and `WM_MOUSEACTIVATE → MA_NOACTIVATE`, with multi-monitor clamping to `availableGeometry()` during `Follow Cursor`, drag, and corner snap.
- **Global Hotkey** swapping unregisters the active binding when applying a replacement and attempts to roll back to the previous hotkey if `RegisterHotKey` fails.

## Security & Reliability

- **Synthetic input transparency:** `SendInput()` events are still flagged by Windows (`LLKHF_INJECTED` / `LLMHF_INJECTED`). Avoiding memory tampering does not guarantee zero risk across every experience.
- **CPU Limiter (fail-closed Job Objects):** Uses a single reusable Job Object handle bound to `(pid, creation_time)` via `GetProcessTimes` and verifies executable basename (`QueryFullProcessImageNameW`) before assigning. Never sets `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. Resets via `ControlFlags = 0` with fallback to `CpuRate = 10000` (`100%`), treats failed `QueryInformationJobObject` checks as errors, never falsely reports `Status: Off`, and re-applies the active preset once per new target PID after a Roblox restart without spamming logs on failure. Extreme caps can cause stutter or disconnects.
- **RAM Cleaner:** Verifies executable image name directly on the opened process handle before calling `EmptyWorkingSet`, closing handles in `try/finally`. Working-set trimming moves pages to standby/pagefile; reported memory usage will naturally rise again.
- **XML FPS Capper:** Enforces a `5 MB` cap and validates XML structure *before* creating an atomic `.bak` backup (`temp + fsync + os.replace`). Warns if `RobloxPlayerBeta.exe` is running, since Roblox overwrites `GlobalBasicSettings_13.xml` on exit; changes apply after restarting Roblox.
- **Macro hardening:** Rejects `.`, `..`, trailing dots, and Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), enforces `macros/` path containment, caps file size at `256 KB` (`262,144` bytes) and `500` steps (during recording, manual adds, save, load, and playback), rejects `bool`/`NaN`/`inf` values, records keyboard and mouse click steps only while Roblox is focused, checks target focus per step during playback (releasing held keys on focus loss when a target window is supplied), and serializes runs via a shared input lock with `AntiAfkEngine`.
- **Auto-Reconnect URL validation:** Strictly parses with `urlparse`/`parse_qs`, blocking whitespace, control chars, userinfo, custom ports, fragments, and path traversal. Allows only official formats (`https://www.roblox.com/games/<id>[/<slug>]`, `https://www.roblox.com/games/start?placeId=...`, `roblox://placeId=<id>`, and `roblox://experiences/start?placeId=<id>` with validated optional `gameInstanceId`, `launchData`, and `linkCode`). Starting with an invalid reconnect URL aborts (or rolls back cleanly) instead of silently running without reconnect, and delayed reconnect macro triggers re-check running state and trigger mode before executing.
- **Discord Webhooks:** Restricts hosts to `discord.com`, `discordapp.com`, `canary.discord.com`, and `ptb.discord.com`, enforces `/api[/vN]/webhooks/<id>/<token>` (optional `wait` and numeric `thread_id` query params only), uses `ssl.create_default_context()` with redirects disabled, backs off on HTTP `429` using capped `Retry-After`, truncates embeds (`title <= 256`, `description <= 2000`, combined `<= 6000`), and never writes full URLs to logs.
- **User-Safe & Shutdown:** Guards `GetLastInputInfo` math against small negative 32-bit tick skew, marks synthetic input during `release_all_keys()`, and stops/joins worker and macro threads *before* releasing keys, closing the CPU limiter, and restoring hidden windows.
- **Crash recovery for `Hide Game`:** Registers a best-effort `atexit` restore hook, scans for orphaned hidden `RobloxPlayerBeta.exe` windows on startup, and provides a manual **Recover** button in `System` if the app was force-killed.

## Requirements

- **OS:** Windows 10 or Windows 11 (Windows 11 recommended for `Acrylic` / `Mica` backdrops)
- **Python:** 3.10+ (when running from source or building)

## Getting Started

### Download (Windows)

Download `RobloxAntiAFK.exe` from [**Releases**](https://github.com/zyoleina/Anti-AFK/releases/latest) (or [direct download](https://github.com/zyoleina/Anti-AFK/releases/latest/download/RobloxAntiAFK.exe)).

- Keep your existing `config.json` in the same folder when updating.
- Optional: verify the SHA256 checksum from the release notes using `Get-FileHash .\RobloxAntiAFK.exe` in PowerShell.

### Run from Source

```powershell
git clone https://github.com/zyoleina/Anti-AFK.git
cd Anti-AFK
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

### Build Standalone Executable

Stop any running instance first, then build with PyInstaller using the included spec (`upx=False`, `console=False`):

```cmd
taskkill /F /IM RobloxAntiAFK.exe
pyinstaller --clean RobloxAntiAFK.spec
```

Output binary: `dist\RobloxAntiAFK.exe` (keep your existing `dist\config.json` intact if rebuilding over an earlier release).

### Run Unit Tests

```cmd
python -m unittest discover -s tests -v
```

Latest verified suite: **<TEST_COUNT> / <TEST_COUNT> passing** on Python `3.14.4`.

## Configuration & Privacy

- When frozen, `config.json` is stored next to `RobloxAntiAFK.exe` and saved atomically (`temp + fsync + os.replace`). Invalid in-progress UI edits are skipped from saving (with a warning logged) so they do not wipe existing settings; corrupted or rejected files loaded from disk are backed up to `config.json.bak` before resetting to defaults.
- `config.json`, `macros/`, `*.bak`, `*.log`, `dist/`, and `build/` are ignored by `.gitignore`.
- **Do not share `config.json` publicly** — `webhook_url` is stored in plaintext locally, even though it is masked in the UI and excluded from logs.

## Project Structure

```text
Anti-AFK/
├── app/
│   ├── __init__.py         # Package metadata & __version__
│   ├── config.py           # AppConfig schema, validation & atomic config persistence
│   ├── engine.py           # Keep-alive worker loop & shared input lock
│   ├── macros.py           # Hardened JSON macro store, player & focus-aware recorder
│   ├── process_tools.py    # CPU limiter, RAM cleaner, UserSafeTracker & visibility ctrl
│   ├── reconnect.py        # Strict Roblox URL parser & hide-aware reconnect monitor
│   ├── roblox_settings.py  # Atomic GlobalBasicSettings_13.xml FPS cap reader/writer
│   ├── theme.py            # Dark palette & DWM backdrop/title-bar styling
│   ├── tray.py             # System tray integration (pystray)
│   ├── ui.py               # PySide6 main window, 5 tabs & MiniOverlayWindow
│   ├── webhooks.py         # Hardened Discord webhook client & embed builder
│   └── win32_utils.py      # Win32 helpers, global hotkeys & persistent HICON handles
├── assets/
│   ├── icon.ico            # Multi-size Windows icon (16×16 to 256×256)
│   └── icon.png            # Source icon graphic
├── tests/
│   └── test_anti_afk.py    # <TEST_COUNT> mocked unit tests
├── .gitignore
├── LICENSE
├── main.py                 # Application entry point
├── requirements.txt        # Python dependencies
└── RobloxAntiAFK.spec      # PyInstaller build specification
```

## Troubleshooting

- **Old icon stuck in Explorer / Task Manager:** Windows caches `.exe` icons by path. Rename the `.exe` temporarily to confirm, or clear the shell icon cache from an elevated Command Prompt:
  ```cmd
  taskkill /f /im explorer.exe
  del /a /f /q "%localappdata%\IconCache.db"
  del /a /f /q "%localappdata%\Microsoft\Windows\Explorer\iconcache*"
  start explorer.exe
  ```
- **CPU limit feels stuck:** If the UI reports a reset error, restart `RobloxPlayerBeta.exe` (or end it via Task Manager) so Windows destroys the bound Job Object.
- **FPS Capper reverts on restart:** Close Roblox *before* changing `FramerateCap`, because Roblox flushes its in-memory settings back to XML when exiting.
- **Roblox stayed invisible after a force-kill:** Relaunch Anti-AFK (startup recovery runs automatically) or click **Recover** under `System → Target Window Visibility`.
- **Antivirus false positive on `.exe`:** PyInstaller `--onefile` binaries can still trigger heuristic alerts even with `upx=False`. Inspect the source and build locally if preferred.

## Contributing

Issues and pull requests are welcome. Before opening a PR:

1. Keep the single-window, zero-injection scope intact.
2. Add or update unit tests in `tests/test_anti_afk.py`.
3. Confirm `python -m unittest discover -s tests -v` passes.

## Development Note

This project was built with AI coding assistance for drafting, refactoring, and static audit passes. Architecture decisions, safety boundaries, unit test verification (`<TEST_COUNT> / <TEST_COUNT>` passing), and release builds were directed, reviewed, and tested manually.

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [`LICENSE`](LICENSE) file for details.

Third-party runtime dependencies remain under their own licenses: **PySide6 / Qt** (LGPLv3 / GPLv2 / GPLv3, or commercial), **PySideSix-Frameless-Window** (LGPLv3), **pystray** (LGPL-3.0-or-later), **Pillow** (MIT-CMU), and **pydirectinput-rgx** (MIT).

## Disclaimer

This project is an independent utility and is **not affiliated with, endorsed by, or sponsored by Roblox Corporation**. Use it responsibly and follow the Terms of Service of the platform and any individual experience.
