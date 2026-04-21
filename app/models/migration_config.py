"""
Migration configuration — serializable to / from JSON.
Stores connection parameters, table selections, and mapping overrides.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ConnectionConfig:
    host: str = "localhost"
    port: int = 3306
    user: str = ""
    password: str = ""
    database: str = ""
    schema: str = "public"   # PostgreSQL schema (ignored for MySQL)


@dataclass
class MigrationConfig:
    mysql: ConnectionConfig = field(default_factory=ConnectionConfig)
    postgres: ConnectionConfig = field(default_factory=lambda: ConnectionConfig(port=5432))

    # Table-level overrides:  source_table → target_table
    table_overrides: dict[str, str] = field(default_factory=dict)

    # Column-level overrides: source_table → {source_col: target_col}
    column_overrides: dict[str, dict[str, str]] = field(default_factory=dict)

    # Tables that are selected for migration
    selected_tables: list[str] = field(default_factory=list)

    batch_size: int = 1000
    truncate_before_insert: bool = True
    disable_fk_during_migration: bool = True
    dry_run: bool = False
    direction: str = "mysql_to_pg"  # "mysql_to_pg" or "pg_to_mysql"

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Serialize to JSON file."""
        data = asdict(self)
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "MigrationConfig":
        """Deserialize from JSON file."""
        data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
        cfg = cls()
        cfg.mysql = ConnectionConfig(**data.get("mysql", {}))
        cfg.postgres = ConnectionConfig(**data.get("postgres", {}))
        cfg.table_overrides = data.get("table_overrides", {})
        cfg.column_overrides = data.get("column_overrides", {})
        cfg.selected_tables = data.get("selected_tables", [])
        cfg.batch_size = data.get("batch_size", 1000)
        cfg.truncate_before_insert = data.get("truncate_before_insert", True)
        cfg.disable_fk_during_migration = data.get("disable_fk_during_migration", True)
        cfg.dry_run = data.get("dry_run", False)
        cfg.direction = data.get("direction", "mysql_to_pg")
        return cfg
