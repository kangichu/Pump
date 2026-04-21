"""
LaravelMigrationParser — parse Laravel PHP migration files via regex.

Extracts table names and column definitions from Schema::create / Schema::table
calls. No PHP execution; purely text-based.

Usage
-----
from app.services.laravel_migration_parser import LaravelMigrationParser

migrations = LaravelMigrationParser.parse_folder("/path/to/migrations")
for m in migrations:
    print(m.filename, m.table_name, m.columns)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


# Matches Schema::create('table', ...) or Schema::table('table', ...)
_RX_SCHEMA = re.compile(
    r"Schema\s*::\s*(?:create|table)\s*\(\s*['\"]([^'\"]+)['\"]\s*,",
    re.IGNORECASE,
)

# Matches $table->columnType('name', ...) or $table->columnType('name')
_RX_COL = re.compile(
    r"\$table\s*->\s*(\w+)\s*\(\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)
# Matches ->foreign('col')->references('ref_col')->on('ref_table')
_RX_FK_EXPLICIT = re.compile(
    r"->\s*foreign\s*\(\s*['\"]([^'\"]+)['\"]\s*\)"
    r"(?:[^;]*?->\s*references\s*\(\s*['\"]([^'\"]+)['\"]\s*\))?"
    r"(?:[^;]*?->\s*on\s*\(\s*['\"]([^'\"]+)['\"]\s*\))?",
    re.IGNORECASE | re.DOTALL,
)

# Matches ->foreignId('col_id')->constrained('table') or ->constrained()
_RX_FK_FOREIGN_ID = re.compile(
    r"->\s*foreignId\s*\(\s*['\"]([^'\"]+)['\"]\s*\)"
    r"(?:[^;]*?->\s*constrained\s*\(\s*(?:['\"]([^'\"]+)['\"])?\s*\))?",
    re.IGNORECASE | re.DOTALL,
)

# Matches ->foreignUuid('col') (similar treatment to foreignId)
_RX_FK_FOREIGN_UUID = re.compile(
    r"->\s*foreignUuid\s*\(\s*['\"]([^'\"]+)['\"]\s*\)"
    r"(?:[^;]*?->\s*constrained\s*\(\s*(?:['\"]([^'\"]+)['\"])?\s*\))?",
    re.IGNORECASE | re.DOTALL,
)
# Column types that are not actually column definitions
_NON_COL_METHODS = {
    "primary", "unique", "index", "foreign", "timestamps",
    "softDeletes", "rememberToken", "nullableTimestamps",
    "engine", "charset", "collation", "temporary",
    "dropColumn", "renameColumn", "dropIndex", "dropForeign",
    "dropUnique", "dropPrimary", "morphs", "nullableMorphs",
    "uuidMorphs", "nullableUuidMorphs",
}

# Maps Laravel column method → rough SQL type (for display)
_TYPE_MAP = {
    "id":              "BIGINT UNSIGNED",
    "bigIncrements":   "BIGINT UNSIGNED",
    "increments":      "INT UNSIGNED",
    "tinyIncrements":  "TINYINT UNSIGNED",
    "smallIncrements": "SMALLINT UNSIGNED",
    "mediumIncrements":"MEDIUMINT UNSIGNED",
    "bigInteger":      "BIGINT",
    "integer":         "INT",
    "tinyInteger":     "TINYINT",
    "smallInteger":    "SMALLINT",
    "mediumInteger":   "MEDIUMINT",
    "unsignedBigInteger": "BIGINT UNSIGNED",
    "unsignedInteger": "INT UNSIGNED",
    "float":           "FLOAT",
    "double":          "DOUBLE",
    "decimal":         "DECIMAL",
    "boolean":         "TINYINT(1)",
    "string":          "VARCHAR",
    "char":            "CHAR",
    "text":            "TEXT",
    "mediumText":      "MEDIUMTEXT",
    "longText":        "LONGTEXT",
    "tinyText":        "TINYTEXT",
    "json":            "JSON",
    "jsonb":           "JSONB",
    "binary":          "BLOB",
    "date":            "DATE",
    "dateTime":        "DATETIME",
    "dateTimeTz":      "DATETIME",
    "time":            "TIME",
    "timeTz":          "TIME",
    "timestamp":       "TIMESTAMP",
    "timestampTz":     "TIMESTAMP",
    "year":            "YEAR",
    "uuid":            "CHAR(36)",
    "ipAddress":       "VARCHAR(45)",
    "macAddress":      "VARCHAR(17)",
    "enum":            "ENUM",
    "set":             "SET",
    "geometry":        "GEOMETRY",
    "point":           "POINT",
    "lineString":      "LINESTRING",
    "polygon":         "POLYGON",
    "geometryCollection": "GEOMETRYCOLLECTION",
    "multiPoint":      "MULTIPOINT",
    "multiLineString": "MULTILINESTRING",
    "multiPolygon":    "MULTIPOLYGON",
    "morphs":          "(col_id, col_type)",
    "rememberToken":   "VARCHAR(100)",
    "softDeletes":     "TIMESTAMP NULL (deleted_at)",
    "timestamps":      "TIMESTAMP (created_at, updated_at)",
    "nullableMorphs":  "(col_id, col_type) NULLABLE",
    "foreignId":       "BIGINT UNSIGNED",
    "foreignUuid":     "CHAR(36)",
    "nullableTimestamps": "TIMESTAMP NULL",
}


@dataclass
class ForeignKeyDef:
    """Represents a foreign-key relationship declared in a migration."""
    column: str
    referenced_table: str
    referenced_column: str = "id"


@dataclass
class ColumnDef:
    name: str
    laravel_type: str
    sql_type: str


@dataclass
class LaravelMigration:
    filename: str
    filepath: str
    table_name: str | None
    table_action: str              # "create" | "alter" | "unknown"
    columns: list[ColumnDef] = field(default_factory=list)
    foreign_keys: list["ForeignKeyDef"] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        return self.table_name or "—"


class LaravelMigrationParser:
    """Regex-based parser for Laravel PHP migration files."""

    @staticmethod
    def parse_file(path: str | Path) -> LaravelMigration:
        path = Path(path)
        text = path.read_text(encoding="utf-8", errors="replace")

        # Find first Schema::create or Schema::table
        m = _RX_SCHEMA.search(text)
        table_name = m.group(1) if m else None
        if m:
            action_raw = re.search(
                r"Schema\s*::\s*(create|table)\s*\(", text, re.IGNORECASE
            )
            action = "create" if (action_raw and action_raw.group(1).lower() == "create") else "alter"
        else:
            action = "unknown"

        # Extract column definitions
        columns: list[ColumnDef] = []
        for col_m in _RX_COL.finditer(text):
            method = col_m.group(1)
            col_name = col_m.group(2)
            if method.lower() in {m.lower() for m in _NON_COL_METHODS}:
                continue
            sql_type = _TYPE_MAP.get(method, method.upper())
            columns.append(ColumnDef(name=col_name, laravel_type=method, sql_type=sql_type))

        # Also handle $table->timestamps() and $table->softDeletes() (no name arg)
        for special_m in re.finditer(r"\$table\s*->\s*(timestamps|softDeletes|rememberToken)\s*\(", text):
            method = special_m.group(1)
            sql_type = _TYPE_MAP.get(method, "")
            if sql_type:
                columns.append(ColumnDef(name=f"({method})", laravel_type=method, sql_type=sql_type))

        # Extract foreign key relationships
        foreign_keys: list[ForeignKeyDef] = []

        # Explicit: ->foreign('col')->references('ref')->on('table')
        for fk_m in _RX_FK_EXPLICIT.finditer(text):
            col = fk_m.group(1)
            ref_col = fk_m.group(2) or "id"
            ref_table = fk_m.group(3)
            if col and ref_table:
                foreign_keys.append(ForeignKeyDef(
                    column=col,
                    referenced_table=ref_table,
                    referenced_column=ref_col,
                ))

        # Implicit: ->foreignId('col_id') or ->foreignUuid('col_id') with optional ->constrained('table')
        for rx in (_RX_FK_FOREIGN_ID, _RX_FK_FOREIGN_UUID):
            for fk_m in rx.finditer(text):
                col = fk_m.group(1)
                explicit_table = fk_m.group(2) if fk_m.lastindex and fk_m.lastindex >= 2 else None
                if explicit_table:
                    ref_table = explicit_table
                elif col.endswith("_id"):
                    # Infer table name by stripping _id suffix and pluralising (simple heuristic)
                    base = col[:-3]  # strip _id
                    ref_table = base + "s" if not base.endswith("s") else base
                else:
                    continue  # can't infer
                # Avoid double-counting with explicit ->foreign() declarations
                already = any(fk.column == col for fk in foreign_keys)
                if not already:
                    foreign_keys.append(ForeignKeyDef(
                        column=col,
                        referenced_table=ref_table,
                        referenced_column="id",
                    ))

        return LaravelMigration(
            filename=path.name,
            filepath=str(path),
            table_name=table_name,
            table_action=action,
            columns=columns,
            foreign_keys=foreign_keys,
        )

    @staticmethod
    def parse_folder(folder: str | Path) -> list[LaravelMigration]:
        """
        Recursively find all *.php files in *folder* and parse them.
        Returns results sorted by filename.
        """
        folder = Path(folder)
        results: list[LaravelMigration] = []
        for php_file in sorted(folder.rglob("*.php")):
            try:
                results.append(LaravelMigrationParser.parse_file(php_file))
            except Exception:
                pass  # skip unreadable files silently
        return results
