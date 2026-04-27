# Pump — Database Migration Tool

A production-grade desktop GUI for migrating data between databases with dependency-aware, layer-by-layer execution, multi-target support, and a full post-migration verification report.

Supports **MySQL → PostgreSQL**, **PostgreSQL → PostgreSQL**, and any combination of saved connections.

---

## Requirements

- Python 3.10+
- Windows 10/11 (64-bit)
- Access to source and target databases

---

## Setup (development / run from source)

**1. Create a virtual environment**

```powershell
python -m venv venv
```

**2. Install dependencies**

```powershell
.\venv\Scripts\pip install -r requirements.txt
```

> First install extracts ~245 MB of PySide6 — this takes a minute or two.

---

## Running

**GUI mode (default)**

```powershell
.\venv\Scripts\python main.py
```

A branded splash screen is shown while the app loads. The main window opens automatically once ready.

**CLI mode (headless)**

```powershell
.\venv\Scripts\python main.py --cli --config path\to\config.json
```

**CLI dry run (no data written)**

```powershell
.\venv\Scripts\python main.py --cli --config path\to\config.json --dry-run
```

---

## GUI Workflow

### Connections tab

1. Click **Add Connection** to register a source or target database (MySQL or PostgreSQL).
2. Connections are saved to `_saved_connections.json` — they persist between sessions.
3. Connections can be edited, deleted, or re-tested at any time.

### Browse tab

- Select a **Source** and **Target** connection from the dropdowns, then click **Activate Connections**.
- **Preview mode** — click any table name to see a live data preview on the right.
- **Compare mode** — click one Source table and one Target table to see a column-by-column schema diff (type, nullability, match status highlighted by colour).

### Migrate tab

1. Select a **Source** and **Target** connection and click **Activate Connections**.
2. Click **Auto Match Tables** — tables are matched by name using fuzzy matching (rapidfuzz).
3. Optionally click **Map Overrides** to manually fix any mismatched table or column mappings.
4. Click **Analyze Dependencies** — foreign-key graph is computed and tables are sorted into execution layers. The table list reorders to reflect the plan.
5. Set **Batch Size** (default 1 000 rows per batch) and toggle **Dry Run** if needed.
6. Click **Pump Data** to start. A live progress bar and per-table status are shown.
7. Click **Stop** at any time to cancel cleanly — already-completed tables are not rolled back.
8. When migration finishes a **results dialog** opens showing per-table row counts (source vs target) and a status column (OK / Empty / Mismatch / Failed). Problem tables can be re-pumped directly from that dialog.

---

## How It Works

### Dependency ordering

- Kahn's topological sort groups tables into layers — all parents in Layer N before children in Layer N+1.
- Tarjan's SCC algorithm detects genuine circular FK relationships (e.g. `users ↔ business_roles`) and orders them as a group.

### FK constraint handling (PostgreSQL targets)

Three strategies are tried in order, falling back automatically:

| Strategy | Requires | Effect |
|---|---|---|
| `SET session_replication_role = 'replica'` | SUPERUSER | Suppresses all FK trigger checks for the session |
| Drop all FK constraints | Table ownership | Physically removes all FKs, re-adds them after migration |
| `SET CONSTRAINTS ALL DEFERRED` | DEFERRABLE constraints | Defers checks to commit time |

All dropped constraints are restored after migration regardless of whether the migration succeeded or failed.

### Retry logic

- Each table gets up to **4 attempts** (1 initial + 3 retries).
- After every clean attempt (no insert exceptions), a `SELECT COUNT(*)` is run on the target and compared to the source count. A mismatch triggers another retry.
- On each retry the target table is truncated and all batches are re-fetched from source.

### Other details

- `DELETE FROM` is used instead of `TRUNCATE` so parent tables can be cleared without cascading to children.
- Sequences are reset to `MAX(id)` after each table.
- Duplicate target column mappings are detected and skipped to prevent "column specified more than once" errors.
- All activity is written to `logs/pump.log`.

---

## Building a distributable

### Step 1 — Build the standalone EXE bundle

```powershell
.\venv\Scripts\python build.py
```

This cleans any previous build, runs PyInstaller with `pump.spec`, and produces:

```
dist\Pump\Pump.exe   ← launch this directly, or zip the whole dist\Pump\ folder
```

### Step 2 — Build a Windows installer (optional)

Requires [Inno Setup 6](https://jrsoftware.org/isdl.php) to be installed first.

```powershell
.\venv\Scripts\python build.py --installer
```

Produces:

```
installer_output\Pump-Setup-1.0.0.exe
```

This is a standard Windows setup wizard with:
- Program Files installation
- Start Menu shortcut
- Optional desktop shortcut
- Clean uninstaller

### Changing the version number

Edit the `#define AppVersion` line near the top of `installer.iss`.

### Adding an application icon

1. Place a `pump.ico` file in the project root (or an `assets/` subfolder).
2. In `pump.spec` uncomment the `icon=` line and point it at the file.
3. In `installer.iss` the icon is picked up automatically from the installed `Pump.exe`.

---

## File structure

```
Pump/
├── main.py                  Entry point (GUI + CLI)
├── build.py                 One-click build script
├── pump.spec                PyInstaller spec
├── installer.iss            Inno Setup installer script
├── requirements.txt
├── _saved_connections.json  Persisted connection registry
├── logs/
│   └── pump.log
└── app/
    ├── database/            Connectors (MySQL, PostgreSQL, base)
    ├── models/              Config / data models
    ├── services/            Migration, dependency, matching logic
    ├── ui/
    │   ├── main_window.py
    │   ├── splash_screen.py
    │   ├── dialogs/         Connection, mapping, results dialogs
    │   └── panels/          Browse, migrate, progress, log panels
    └── utils/               Logger, resource manager, watcher
```
