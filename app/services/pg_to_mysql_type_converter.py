"""
PgToMysqlTypeConverter — maps PostgreSQL types to MySQL DDL types and
converts Python values produced by psycopg2 to values suitable for
mysql-connector-python.
"""
from __future__ import annotations

from typing import Any


class PgToMysqlTypeConverter:
    """Bidirectional type bridge: PostgreSQL → MySQL."""

    # Map of pg udt_name / data_type → MySQL DDL type template.
    # Keys are lower-case udt_name values from information_schema.columns.
    _TYPE_MAP: dict[str, str] = {
        # Integers
        "int2": "SMALLINT",
        "int4": "INT",
        "int8": "BIGINT",
        "smallint": "SMALLINT",
        "integer": "INT",
        "bigint": "BIGINT",
        "serial": "INT",
        "bigserial": "BIGINT",
        # Floating point
        "float4": "FLOAT",
        "float8": "DOUBLE",
        "real": "FLOAT",
        "double precision": "DOUBLE",
        # Exact numeric
        "numeric": "DECIMAL({precision},{scale})",
        "decimal": "DECIMAL({precision},{scale})",
        "money": "DECIMAL(19,2)",
        # Boolean
        "bool": "TINYINT(1)",
        "boolean": "TINYINT(1)",
        # Character
        "varchar": "VARCHAR({length})",
        "character varying": "VARCHAR({length})",
        "bpchar": "CHAR({length})",
        "char": "CHAR({length})",
        "text": "LONGTEXT",
        "name": "VARCHAR(64)",
        # Date / time
        "date": "DATE",
        "time": "TIME",
        "timetz": "TIME",
        "timestamp": "DATETIME(6)",
        "timestamptz": "DATETIME(6)",
        "interval": "VARCHAR(64)",
        # JSON
        "json": "LONGTEXT",
        "jsonb": "LONGTEXT",
        # UUID
        "uuid": "VARCHAR(36)",
        # Binary
        "bytea": "LONGBLOB",
        # Network / misc (stored as text in MySQL)
        "inet": "VARCHAR(45)",
        "cidr": "VARCHAR(45)",
        "macaddr": "VARCHAR(17)",
        "bit": "BIT",
        "varbit": "VARBINARY(255)",
        "tsvector": "LONGTEXT",
        "tsquery": "LONGTEXT",
        "xml": "LONGTEXT",
        "point": "VARCHAR(64)",
        "line": "VARCHAR(128)",
        "lseg": "VARCHAR(128)",
        "path": "VARCHAR(256)",
        "box": "VARCHAR(128)",
        "polygon": "VARCHAR(512)",
        "circle": "VARCHAR(64)",
    }

    def convert_type(
        self,
        udt_name: str,
        max_length: int | None = None,
        precision: int | None = None,
        scale: int | None = None,
    ) -> str:
        """
        Return a MySQL DDL type string for the given PostgreSQL *udt_name*.

        Falls back to LONGTEXT for unknown types.
        """
        key = (udt_name or "text").lower()
        template = self._TYPE_MAP.get(key, "LONGTEXT")

        if "{length}" in template:
            l = max_length or 255
            return template.format(length=l)
        if "{precision}" in template:
            p = precision or 10
            s = scale or 2
            return template.format(precision=p, scale=s)
        return template

    def convert_value(self, val: Any, pg_udt: str, mysql_type: str) -> Any:
        """
        Convert a Python value from psycopg2 to one accepted by
        mysql-connector-python.

        Most types pass through unchanged; a few need explicit coercion.
        """
        if val is None:
            return None

        pg_udt_lower = (pg_udt or "").lower()
        mysql_upper = (mysql_type or "").upper()

        # Boolean → TINYINT(1)
        if pg_udt_lower in ("bool", "boolean") or "TINYINT" in mysql_upper:
            if isinstance(val, bool):
                return int(val)
            try:
                return int(bool(val))
            except Exception:
                return 0

        # UUID → VARCHAR
        if pg_udt_lower == "uuid":
            return str(val)

        # JSON / jsonb → LONGTEXT
        if pg_udt_lower in ("json", "jsonb"):
            import json as _json
            if isinstance(val, (dict, list)):
                return _json.dumps(val)
            return str(val)

        # bytea → LONGBLOB (psycopg2 returns memoryview)
        if pg_udt_lower == "bytea":
            if isinstance(val, memoryview):
                return bytes(val)
            return val

        # Timestamps — psycopg2 returns datetime, MySQL connector accepts them directly
        # Numeric types — pass through (Python Decimal is accepted by mysql-connector)
        return val
