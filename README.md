# Pump — MySQL → PostgreSQL Migration Tool

A desktop GUI for production-grade MySQL to PostgreSQL migrations with dependency-aware, layer-by-layer execution.

## Requirements

- Python 3.10+
- Access to source MySQL database and target PostgreSQL database

## Setup

**1. Create a virtual environment**

```powershell
python -m venv venv
```

**2. Install dependencies**

```powershell
.\venv\Scripts\pip install -r requirements.txt
```

> First install extracts ~245 MB of PySide6 — this takes a minute or two.

## Running

cd "D:\My Projects\Housing\Tandish\Tandish\Projects\Pump"; .\venv\Scripts\python main.py

**GUI mode (default)**

```powershell
.\venv\Scripts\python main.py
```

**CLI mode (headless)**

```powershell
.\venv\Scripts\python main.py --cli --config path\to\config.json
```

**Dry run (no data written)**

```powershell
.\venv\Scripts\python main.py --cli --config path\to\config.json --dry-run
```

## GUI Workflow

1. Enter MySQL connection details (top-left) and click **Connect**
2. Enter PostgreSQL connection details (top-right) and click **Connect**
3. Click **Auto Match** — tables are matched by name using fuzzy matching and layered by foreign-key dependency order
4. Review matches in the table list; use **Map Overrides** to fix any mismatches manually
5. Click **Analyze** to inspect row counts and confirm the migration plan
6. Set **Batch Size** (default 1000 rows per batch)
7. Toggle **Dry Run** if you want a test pass without writing data
8. Click **Pump Data** to start the migration

## How It Works

- Tables are sorted into dependency layers using a two-pass topological sort: Kahn's algorithm for the acyclic portion, then Tarjan's SCC algorithm on any remaining tables to correctly order even those downstream of genuine circular FK relationships
- Genuine FK cycles (irreducible loops between tables) are identified and logged precisely — only the true cycle members are flagged, not every table in the schema
- Foreign key constraints on the target are disabled during migration (`session_replication_role = replica`) and re-enabled after
- Each table is cleared with `DELETE FROM` before re-insert so that tables referenced by FK constraints in other tables can be wiped without cascading to their children
- If a batch insert fails, the table is automatically retried up to 3 times — partial data is removed before each retry
- Duplicate target column mappings are detected and skipped before INSERT to prevent "column specified more than once" errors
- Sequences are reset to `MAX(id)` after each table
- Data is transferred in configurable batch sizes to keep memory usage flat
- After running **Analyze Dependencies**, the table list reorders to match the execution plan — parent tables appear above their children
- All activity is logged to `logs/pump.log`
