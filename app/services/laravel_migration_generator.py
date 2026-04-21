"""
LaravelMigrationGenerator — produces Laravel PHP migration files
from existing MySQL or PostgreSQL table schemas.

Usage:
    gen = LaravelMigrationGenerator()
    filename, php = gen.generate_from_mysql(mysql_connector, "users")
    # write php to filename in chosen directory
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any


class LaravelMigrationGenerator:
    """Generates Laravel-compatible PHP migration file content from DB column metadata."""

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    def generate_from_mysql(
        self, connector: Any, table: str
    ) -> tuple[str, str]:
        """
        Generate a Laravel migration for a MySQL *table*.

        Returns (filename, php_content).
        """
        cols = connector.get_columns(table)
        indexes = self._get_mysql_indexes(connector, table)
        blueprint_lines = self._mysql_blueprint(cols, indexes)
        return self._render(table, blueprint_lines)

    def generate_from_pg(
        self, connector: Any, table: str
    ) -> tuple[str, str]:
        """
        Generate a Laravel migration for a PostgreSQL *table*.

        Returns (filename, php_content).
        """
        cols = connector.get_columns(table)
        indexes = self._get_pg_indexes(connector, table)
        blueprint_lines = self._pg_blueprint(cols, indexes)
        return self._render(table, blueprint_lines)

    # ------------------------------------------------------------------ #
    # MySQL → Blueprint                                                    #
    # ------------------------------------------------------------------ #

    def _mysql_blueprint(
        self, cols: list[dict], indexes: dict[str, list[str]]
    ) -> list[str]:
        lines: list[str] = []
        col_names = [c["name"] for c in cols]

        # Detect id shorthand
        id_done = self._maybe_id_shorthand_mysql(cols, lines)

        # Detect timestamps shorthand
        has_ts = {"created_at", "updated_at"}.issubset(set(col_names))
        ts_cols_added = False

        for col in cols:
            name = col["name"]

            if id_done and name == "id":
                continue
            if has_ts and name in ("created_at", "updated_at"):
                if not ts_cols_added:
                    lines.append("            $table->timestamps();")
                    ts_cols_added = True
                continue

            bp = self._mysql_col_to_blueprint(col, indexes.get(name, []))
            if bp:
                lines.append(f"            {bp}")

        return lines

    def _maybe_id_shorthand_mysql(self, cols: list[dict], lines: list[str]) -> bool:
        """Append $table->id() if the table has a classic auto-increment 'id' column."""
        for col in cols:
            if (
                col["name"] == "id"
                and "int" in col.get("data_type", "").lower()
                and "auto_increment" in col.get("extra", "").lower()
            ):
                lines.append("            $table->id();")
                return True
        return False

    def _mysql_col_to_blueprint(self, col: dict, indexes: list[str]) -> str:
        """Convert a MySQL column dict to a Laravel Blueprint method call string."""
        name = col["name"]
        dt = col.get("data_type", "").lower()
        col_type = col.get("column_type", "").lower()
        nullable = col.get("is_nullable", False)
        default = col.get("default")
        extra = col.get("extra", "").lower()
        max_len = col.get("max_length")

        method, args = self._mysql_type_to_blueprint(dt, col_type, max_len, name)
        return self._build_chain(method, args, name, nullable, default, indexes)

    def _mysql_type_to_blueprint(
        self, dt: str, col_type: str, max_len: Any, name: str
    ) -> tuple[str, str]:
        if "tinyint(1)" in col_type:
            return "boolean", f"'{name}'"
        if dt in ("tinyint", "smallint", "mediumint"):
            return "integer", f"'{name}'"
        if dt == "int":
            return "integer", f"'{name}'"
        if dt == "bigint":
            return "bigInteger", f"'{name}'"
        if dt == "float":
            return "float", f"'{name}'"
        if dt == "double":
            return "double", f"'{name}'"
        if dt == "decimal":
            # Extract precision/scale from column_type e.g. "decimal(10,2)"
            m = re.match(r"decimal\((\d+),(\d+)\)", col_type)
            if m:
                return "decimal", f"'{name}', {m.group(1)}, {m.group(2)}"
            return "decimal", f"'{name}'"
        if dt == "date":
            return "date", f"'{name}'"
        if dt == "time":
            return "time", f"'{name}'"
        if dt in ("datetime", "timestamp"):
            return "dateTime", f"'{name}'"
        if dt in ("char",):
            return "char", f"'{name}', {max_len or 255}"
        if dt == "varchar":
            length = max_len or 255
            if length == 255:
                return "string", f"'{name}'"
            return "string", f"'{name}', {length}"
        if dt in ("tinytext", "mediumtext", "longtext", "text"):
            return "longText", f"'{name}'"
        if dt == "json":
            return "json", f"'{name}'"
        if dt in ("blob", "mediumblob", "longblob", "binary", "varbinary"):
            return "binary", f"'{name}'"
        if dt in ("enum", "set"):
            # Extract values from column_type e.g. "enum('a','b')"
            m = re.match(r"\w+\((.+)\)$", col_type)
            vals = m.group(1) if m else ""
            return "enum", f"'{name}', [{vals}]"
        return "string", f"'{name}'"

    # ------------------------------------------------------------------ #
    # PostgreSQL → Blueprint                                               #
    # ------------------------------------------------------------------ #

    def _pg_blueprint(
        self, cols: list[dict], indexes: dict[str, list[str]]
    ) -> list[str]:
        lines: list[str] = []
        col_names = [c["name"] for c in cols]

        id_done = self._maybe_id_shorthand_pg(cols, lines)
        has_ts = {"created_at", "updated_at"}.issubset(set(col_names))
        ts_cols_added = False

        for col in cols:
            name = col["name"]
            if id_done and name == "id":
                continue
            if has_ts and name in ("created_at", "updated_at"):
                if not ts_cols_added:
                    lines.append("            $table->timestamps();")
                    ts_cols_added = True
                continue
            bp = self._pg_col_to_blueprint(col, indexes.get(name, []))
            if bp:
                lines.append(f"            {bp}")

        return lines

    def _maybe_id_shorthand_pg(self, cols: list[dict], lines: list[str]) -> bool:
        for col in cols:
            if col["name"] == "id":
                udt = col.get("udt_name", col.get("data_type", "")).lower()
                default = str(col.get("default") or "")
                if udt in ("int4", "int8", "serial", "bigserial") or "nextval" in default:
                    lines.append("            $table->id();")
                    return True
        return False

    def _pg_col_to_blueprint(self, col: dict, indexes: list[str]) -> str:
        name = col["name"]
        udt = col.get("udt_name", col.get("data_type", "")).lower()
        nullable = col.get("is_nullable", False)
        default = col.get("default")
        max_len = col.get("max_length")
        precision = col.get("numeric_precision")
        scale = col.get("numeric_scale")

        method, args = self._pg_type_to_blueprint(udt, name, max_len, precision, scale)
        return self._build_chain(method, args, name, nullable, default, indexes)

    def _pg_type_to_blueprint(
        self,
        udt: str,
        name: str,
        max_len: Any,
        precision: Any,
        scale: Any,
    ) -> tuple[str, str]:
        if udt in ("bool", "boolean"):
            return "boolean", f"'{name}'"
        if udt in ("int2", "smallint"):
            return "smallInteger", f"'{name}'"
        if udt in ("int4", "integer", "serial"):
            return "integer", f"'{name}'"
        if udt in ("int8", "bigint", "bigserial"):
            return "bigInteger", f"'{name}'"
        if udt in ("float4", "real"):
            return "float", f"'{name}'"
        if udt in ("float8", "double precision"):
            return "double", f"'{name}'"
        if udt in ("numeric", "decimal"):
            p = precision or 8
            s = scale or 2
            return "decimal", f"'{name}', {p}, {s}"
        if udt in ("varchar", "character varying"):
            length = max_len or 255
            if length == 255:
                return "string", f"'{name}'"
            return "string", f"'{name}', {length}"
        if udt in ("bpchar", "char"):
            return "char", f"'{name}', {max_len or 1}"
        if udt == "text":
            return "longText", f"'{name}'"
        if udt == "date":
            return "date", f"'{name}'"
        if udt in ("time", "timetz"):
            return "time", f"'{name}'"
        if udt in ("timestamp", "timestamptz"):
            return "dateTime", f"'{name}'"
        if udt == "uuid":
            return "uuid", f"'{name}'"
        if udt in ("json", "jsonb"):
            return "json", f"'{name}'"
        if udt == "bytea":
            return "binary", f"'{name}'"
        return "string", f"'{name}'"

    # ------------------------------------------------------------------ #
    # Shared helpers                                                       #
    # ------------------------------------------------------------------ #

    def _build_chain(
        self,
        method: str,
        args: str,
        name: str,
        nullable: bool,
        default: Any,
        indexes: list[str],
    ) -> str:
        chain = f"$table->{method}({args})"
        if nullable:
            chain += "->nullable()"
        if default is not None and str(default) != "":
            safe = self._php_default(default)
            if safe is not None:
                chain += f"->default({safe})"
        if "unique" in indexes:
            chain += "->unique()"
        chain += ";"
        return chain

    def _php_default(self, val: Any) -> str | None:
        """Convert a Python default value to a PHP literal."""
        if val is None:
            return "null"
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, (int, float)):
            return str(val)
        s = str(val)
        # Skip PostgreSQL function defaults like nextval(...)
        if re.match(r"[a-z_]+\s*\(", s):
            return None
        # Wrap string in single quotes, escape internal quotes
        s = s.replace("'", "\\'")
        return f"'{s}'"

    # ------------------------------------------------------------------ #
    # Index introspection                                                  #
    # ------------------------------------------------------------------ #

    def _get_mysql_indexes(self, connector: Any, table: str) -> dict[str, list[str]]:
        """Return {column_name: [index_type, ...]} for *table*."""
        try:
            rows = connector._fetchall(
                "SHOW INDEX FROM `" + table + "`"  # nosec
            )
        except Exception:
            return {}
        result: dict[str, list[str]] = {}
        for row in rows:
            col = row.get("Column_name", "")
            non_unique = row.get("Non_unique", 1)
            key_name = row.get("Key_name", "")
            if key_name == "PRIMARY":
                continue
            if not non_unique:  # non_unique == 0  → unique
                result.setdefault(col, []).append("unique")
        return result

    def _get_pg_indexes(self, connector: Any, table: str) -> dict[str, list[str]]:
        """Return {column_name: [index_type, ...]} for *table*."""
        try:
            rows = connector._fetchall(
                """
                SELECT a.attname AS column_name,
                       ix.indisunique AS is_unique
                FROM   pg_index ix
                JOIN   pg_class t  ON t.oid  = ix.indrelid
                JOIN   pg_class i  ON i.oid  = ix.indexrelid
                JOIN   pg_attribute a ON a.attrelid = t.oid
                                     AND a.attnum = ANY(ix.indkey)
                WHERE  t.relname = %s
                  AND  NOT ix.indisprimary
                """,
                (table,),
            )
        except Exception:
            return {}
        result: dict[str, list[str]] = {}
        for row in rows:
            col = row.get("column_name", "")
            if row.get("is_unique"):
                result.setdefault(col, []).append("unique")
        return result

    # ------------------------------------------------------------------ #
    # PHP file render                                                      #
    # ------------------------------------------------------------------ #

    def _render(self, table: str, blueprint_lines: list[str]) -> tuple[str, str]:
        """Produce (filename, php_content) from rendered blueprint lines."""
        timestamp = datetime.now().strftime("%Y_%m_%d_%H%M%S")
        filename = f"{timestamp}_create_{table}_table.php"
        class_name = "Create" + "".join(p.capitalize() for p in table.split("_")) + "Table"
        bp = "\n".join(blueprint_lines) if blueprint_lines else "            // no columns detected"
        php = f"""<?php

use Illuminate\\Database\\Migrations\\Migration;
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;

return new class extends Migration
{{
    /**
     * Run the migrations.
     */
    public function up(): void
    {{
        Schema::create('{table}', function (Blueprint $table) {{
{bp}
        }});
    }}

    /**
     * Reverse the migrations.
     */
    public function down(): void
    {{
        Schema::dropIfExists('{table}');
    }}
}};
"""
        return filename, php
