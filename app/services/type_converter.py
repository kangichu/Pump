"""
MySQL → PostgreSQL data type conversion.

Handles the most common MySQL types and translates them to their
PostgreSQL equivalents.  Unknown types fall back to TEXT with a warning.
"""
from __future__ import annotations

import re
from typing import Any

from app.utils.logger import logger

# ---------------------------------------------------------------------------
# Static type mapping (MySQL data_type → PostgreSQL type string)
# ---------------------------------------------------------------------------

_TYPE_MAP: dict[str, str] = {
    # Numeric
    "tinyint": "SMALLINT",
    "smallint": "SMALLINT",
    "mediumint": "INTEGER",
    "int": "INTEGER",
    "integer": "INTEGER",
    "bigint": "BIGINT",
    "float": "REAL",
    "double": "DOUBLE PRECISION",
    "decimal": "NUMERIC",
    "numeric": "NUMERIC",
    # Boolean (tinyint(1) is handled separately below)
    # String
    "char": "CHAR",
    "varchar": "VARCHAR",
    "tinytext": "TEXT",
    "text": "TEXT",
    "mediumtext": "TEXT",
    "longtext": "TEXT",
    "binary": "BYTEA",
    "varbinary": "BYTEA",
    "tinyblob": "BYTEA",
    "blob": "BYTEA",
    "mediumblob": "BYTEA",
    "longblob": "BYTEA",
    # Date / time
    "date": "DATE",
    "datetime": "TIMESTAMP",
    "timestamp": "TIMESTAMP",
    "time": "TIME",
    "year": "SMALLINT",
    # JSON
    "json": "JSONB",
    # Enum / Set (mapped to TEXT; create CHECK constraints manually if needed)
    "enum": "TEXT",
    "set": "TEXT",
    # Geometric / other
    "geometry": "TEXT",
    "point": "TEXT",
    "linestring": "TEXT",
    "polygon": "TEXT",
    "bit": "BIT",
}


class TypeConverter:
    """
    Converts MySQL column metadata into a PostgreSQL-compatible type string.
    Also converts individual cell values where the types differ semantically.
    """

    def mysql_to_pg_type(self, column_type: str, data_type: str, extra: str = "") -> str:
        """
        Return a PostgreSQL DDL type string for a MySQL column.

        Parameters
        ----------
        column_type:
            The full column type string as reported by MySQL, e.g. ``varchar(255)``,
            ``tinyint(1)``, ``decimal(10,2)``.
        data_type:
            The base data type from information_schema, e.g. ``varchar``, ``tinyint``.
        extra:
            The EXTRA column from information_schema, e.g. ``auto_increment``.
        """
        dt = data_type.lower()
        ct = column_type.lower()

        # AUTO_INCREMENT → SERIAL / BIGSERIAL
        if "auto_increment" in extra.lower():
            return "BIGSERIAL" if dt == "bigint" else "SERIAL"

        # TINYINT(1) → BOOLEAN
        if dt == "tinyint" and ct == "tinyint(1)":
            return "BOOLEAN"

        # DECIMAL / NUMERIC with precision/scale
        if dt in ("decimal", "numeric"):
            match = re.search(r"\((\d+),\s*(\d+)\)", ct)
            if match:
                return f"NUMERIC({match.group(1)},{match.group(2)})"
            return "NUMERIC"

        # VARCHAR / CHAR with length
        if dt in ("varchar", "char"):
            match = re.search(r"\((\d+)\)", ct)
            if match:
                return f"{dt.upper()}({match.group(1)})"
            return dt.upper()

        # BIT with width
        if dt == "bit":
            match = re.search(r"\((\d+)\)", ct)
            if match:
                return f"BIT({match.group(1)})"
            return "BIT"

        pg_type = _TYPE_MAP.get(dt)
        if pg_type is None:
            logger.warning(
                f"Unknown MySQL type '{column_type}' — falling back to TEXT"
            )
            return "TEXT"

        return pg_type

    def convert_value(self, value: Any, mysql_column_type: str, pg_type: str) -> Any:
        """
        Convert a single cell value from its MySQL representation to the
        appropriate Python type expected by psycopg2.

        Handles the most common semantic differences:
            TINYINT(1) / BOOLEAN → Python bool
            JSON → string (psycopg2 accepts str for JSONB)
        """
        if value is None:
            return None

        pg = pg_type.upper()
        ct = mysql_column_type.lower()

        # Boolean coercion
        if pg == "BOOLEAN":
            if isinstance(value, bool):
                return value
            try:
                int_val = int(value)
                return int_val != 0
            except (TypeError, ValueError):
                return None

        # JSON → ensure it is a string for psycopg2 JSON adapter
        if pg == "JSONB" and not isinstance(value, str):
            import json
            try:
                return json.dumps(value)
            except (TypeError, ValueError):
                return str(value)

        # Bytes → bytes (psycopg2 handles BYTEA natively)
        if pg == "BYTEA":
            if isinstance(value, (bytes, bytearray)):
                return bytes(value)
            return value

        return value
