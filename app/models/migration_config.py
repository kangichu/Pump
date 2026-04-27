"""
Migration configuration — serializable to / from JSON.
Stores named connection references, table selections, and mapping overrides.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Legacy shim — kept so that existing code that imports ConnectionConfig
# (e.g. connection_status_panel, connection_dialog) still compiles while
# we migrate the UI.  New code should use app.models.connection.Connection.
# ---------------------------------------------------------------------------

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
    # Named connection references (from ConnectionRegistry / CredentialsStore)
    source_connection: str = ""
    target_connections: list[str] = field(default_factory=list)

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

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Serialize to JSON file."""
        data: dict[str, Any] = {
            "source_connection": self.source_connection,
            "target_connections": self.target_connections,
            "table_overrides": self.table_overrides,
            "column_overrides": self.column_overrides,
            "selected_tables": self.selected_tables,
            "batch_size": self.batch_size,
            "truncate_before_insert": self.truncate_before_insert,
            "disable_fk_during_migration": self.disable_fk_during_migration,
            "dry_run": self.dry_run,
        }
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "MigrationConfig":
        """Deserialize from JSON file."""
        data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
        cfg = cls()
        cfg.source_connection = data.get("source_connection", "")
        cfg.target_connections = data.get("target_connections", [])
        cfg.table_overrides = data.get("table_overrides", {})
        cfg.column_overrides = data.get("column_overrides", {})
        cfg.selected_tables = data.get("selected_tables", [])
        cfg.batch_size = data.get("batch_size", 1000)
        cfg.truncate_before_insert = data.get("truncate_before_insert", True)
        cfg.disable_fk_during_migration = data.get("disable_fk_during_migration", True)
        cfg.dry_run = data.get("dry_run", False)
        return cfg
