# AGENTS.md

## Project
MikroTik/SwOS real-time desktop monitor (Python 3.10+, PySide6 + pyqtgraph), Windows-first.
Entry point: `main.py`. Profile-based flow: `Login SNMP Mikrotik` setup → `Connect` → dashboard → `Disconnect` → setup.

## Commands
- Run (windowless): double-click `run.vbs` (or `run.bat` for console/debug).
- Run from source: `.\.venv\Scripts\python.exe main.py [--demo] [--config other.yaml] [--verbose]`
- Tests: `.\.venv\Scripts\python.exe -m pytest tests` (83 tests, ~6s). Single: `... -k <name>` or `tests\test_profiles.py`.
- Syntax check: `python -m py_compile main.py app\*.py`
- Build portable EXE: `build_exe.bat` (PyInstaller one-file windowed → `Release\`).
- Venv setup: `python -m venv .venv && .venv\Scripts\python.exe -m pip install -r requirements.txt`

## Architecture
- `app/collector.py` — `MonitorState`, `SnmpCollector`, `ApiCollector`, `DemoCollector`, `build_collectors`. All I/O on worker threads; UI reads immutable `Snapshot`.
- `app/ui.py` — `MonitorWindow`, `HeaderBar`, `TrafficChart`, `TitleBar`, `FramelessMixin`, QSS. Window is frameless; do not add native title bar.
- `app/setup.py` — `SetupWindow` profile manager (IP, login, password, community, API port, device mode V6/V7/SwOS, identity, interface scan/use).
- `app/profiles.py` — `ProfileStore` (JSON `routers.json`, DPAPI-encrypted passwords via `app/secrets.py`).
- `app/snmp_client.py` — stdlib SNMPv2c GET/GETNEXT/GETBULK client (no pysnmp). Swap backend via `get()`/`walk()`.
- `app/paths.py` — source vs frozen (PyInstaller) path resolution. Writable files must use `app_dir()`/`user_dir()`, never hardcode project root.
- `app/metrics.py`, `app/ping.py`, `app/routeros_api.py`, `app/config.py`.

## Quirks
- Fonts: do NOT load custom fonts via `QFontDatabase` (crashes on this PySide6 build). Use Segoe UI / Consolas fallbacks; TTFs live in `app/fonts/` but are unused.
- `MonitorWindow` is recreated on every Connect (fresh state). Do not reuse a stale instance.
- SwOS profiles (`device_type == "swos"`) hide SYSTEM and ACTIVE USERS cards; `users_source = "N/A"`.
- SNMP collector counts PPPoE sessions via `<pppoe-*>` IF-MIB interfaces; hotspot via `mtxrHotspotActiveUserCount`.
- `routers.json` and `config.yaml` are git-ignored (contain credentials). Passwords are DPAPI-encrypted per Windows user.
- PyInstaller build bundles `qtawesome` data and `librouteros`; spec is not committed (`.spec` ignored).
- No pytest config file; pytest discovers `tests/` automatically. Tests import `app.*` (run from project root).