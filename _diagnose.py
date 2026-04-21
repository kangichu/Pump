"""
Standalone diagnostic script for the column-mapping bug.

Usage (from the Pump directory, with venv activated):
    python _diagnose.py --mysql-pw SECRET1 --pg-pw SECRET2

It will run through every step the migration does for the first matched table
and print a detailed traceback if anything fails.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import traceback


def main() -> None:
    parser = argparse.ArgumentParser(description="Pump column-mapping diagnostic")
    parser.add_argument("--mysql-pw", required=True, help="MySQL password")
    parser.add_argument("--pg-pw", required=True, help="PostgreSQL password")
    parser.add_argument(
        "--table", default=None, help="Specific MySQL table to test (default: first matched)"
    )
    args = parser.parse_args()

    # Load saved connection info
    creds_path = pathlib.Path("_connections.json")
    if not creds_path.exists():
        print("ERROR: _connections.json not found — run the app and save credentials first.")
        sys.exit(1)

    creds = json.loads(creds_path.read_text(encoding="utf-8"))
    mc = creds["mysql"]
    pc = creds["postgres"]

    print("=== Pump Column-Mapping Diagnostic ===\n")
    print(f"MySQL:     {mc['user']}@{mc['host']}:{mc['port']}/{mc['database']}")
    print(f"Postgres:  {pc['user']}@{pc['host']}:{pc['port']}/{pc['database']} schema={pc.get('schema','public')}")
    print()

    # ── MySQL connector ────────────────────────────────────────────────
    sys.path.insert(0, ".")
    from app.database.mysql_connector import MySQLConnector
    from app.database.postgres_connector import PostgresConnector
    from app.services.matching_service import MatchingService

    mysql = MySQLConnector(
        host=mc["host"],
        port=int(mc["port"]),
        user=mc["user"],
        password=args.mysql_pw,
        database=mc["database"],
    )
    pg = PostgresConnector(
        host=pc["host"],
        port=int(pc["port"]),
        user=pc["user"],
        password=args.pg_pw,
        database=pc["database"],
        schema=pc.get("schema", "public"),
    )

    # ── Connect ────────────────────────────────────────────────────────
    print("Connecting to MySQL …", end=" ", flush=True)
    try:
        mysql.connect()
        print("OK")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    print("Connecting to PostgreSQL …", end=" ", flush=True)
    try:
        pg.connect()
        print("OK")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    # ── List tables ────────────────────────────────────────────────────
    print("\nFetching MySQL table list …", end=" ", flush=True)
    try:
        src_tables = mysql.get_tables()
        print(f"{len(src_tables)} tables")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    print("Fetching PG table list …", end=" ", flush=True)
    try:
        tgt_tables = pg.get_tables()
        print(f"{len(tgt_tables)} tables")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    # ── Pick a table ───────────────────────────────────────────────────
    ms = MatchingService()
    matches = ms.match_tables(src_tables, tgt_tables)
    matched = [m for m in matches if m.target_name is not None]

    if args.table:
        hit = next((m for m in matched if m.source_name == args.table), None)
        if hit is None:
            print(f"\nERROR: no match found for table '{args.table}'")
            sys.exit(1)
        test_match = hit
    else:
        if not matched:
            print("\nERROR: no matched tables found at all")
            sys.exit(1)
        test_match = matched[0]

    src_table = test_match.source_name
    tgt_table = test_match.target_name
    print(f"\nTesting table: '{src_table}' → '{tgt_table}' (confidence {test_match.confidence:.1f}%)\n")

    # ── Step 1: MySQL get_columns ──────────────────────────────────────
    print("Step 1: mysql.get_column_names(src) …", end=" ", flush=True)
    try:
        src_cols = mysql.get_column_names(src_table)
        print(f"OK → {src_cols[:5]}")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    # ── Step 2: PG get_columns ─────────────────────────────────────────
    print("Step 2: pg.get_column_names(tgt) …", end=" ", flush=True)
    try:
        tgt_cols = pg.get_column_names(tgt_table)
        print(f"OK → {tgt_cols[:5]}")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    # ── Step 3: match_columns ─────────────────────────────────────────
    print("Step 3: match_columns …", end=" ", flush=True)
    try:
        col_map = ms.match_columns(src_cols, tgt_cols, src_table)
        print(f"OK → {len(col_map)} mappings")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    # ── Step 4: filter active pairs ───────────────────────────────────
    print("Step 4: filter active_src / active_tgt …", end=" ", flush=True)
    try:
        active_src = [c for c in src_cols if col_map.get(c) is not None]
        active_tgt = [col_map[c] for c in active_src]
        print(f"OK → {len(active_src)} pairs")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    # ── Step 5: PG raw _fetchall for full metadata ────────────────────
    print("Step 5: pg.get_columns(tgt) raw dict …", end=" ", flush=True)
    try:
        pg_meta = pg.get_columns(tgt_table)
        print(f"OK → {len(pg_meta)} columns, keys={list(pg_meta[0].keys()) if pg_meta else '[]'}")
    except Exception:
        print("FAILED")
        traceback.print_exc()
        sys.exit(1)

    print("\n=== All steps passed! ===")
    print(f"Active source columns: {active_src}")
    print(f"Active target columns: {active_tgt}")

    mysql.disconnect()
    pg.disconnect()


if __name__ == "__main__":
    main()
