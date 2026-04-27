"""
MySQL database connector.
Wraps mysql-connector-python and queries information_schema for introspection.
Supports optional SSH tunneling via sshtunnel/paramiko.
"""
from __future__ import annotations

from typing import Any

import mysql.connector
from mysql.connector import MySQLConnection

from app.database.base_connector import BaseConnector


class MySQLConnector(BaseConnector):
    """Connects to a MySQL database and exposes schema + data via a unified API."""

    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        ssh_config=None,  # app.models.ssh_config.SSHConfig | None
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._database = database
        self._ssh_config = ssh_config
        self._conn: MySQLConnection | None = None
        self._tunnel = None  # SSHTunnelForwarder instance

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open a connection to the MySQL server (via SSH tunnel if configured)."""
        connect_host = self._host
        connect_port = self._port

        if self._ssh_config and self._ssh_config.enabled:
            self._tunnel = _open_ssh_tunnel(self._ssh_config, self._host, self._port)
            self._tunnel.start()
            connect_host = "127.0.0.1"
            connect_port = self._tunnel.local_bind_port

        self._conn = mysql.connector.connect(
            host=connect_host,
            port=connect_port,
            user=self._user,
            password=self._password,
            database=self._database,
            connection_timeout=10,
        )

    def disconnect(self) -> None:
        """Close the connection and SSH tunnel if open."""
        if self._conn and self._conn.is_connected():
            self._conn.close()
        self._conn = None
        if self._tunnel:
            try:
                self._tunnel.stop()
            except Exception:
                pass
            self._tunnel = None

    def fork(self) -> "MySQLConnector":
        """Return a new independently-connected instance (safe for background threads)."""
        inst = MySQLConnector(self._host, self._port, self._user, self._password, self._database, self._ssh_config)
        inst.connect()
        return inst

    @property
    def is_connected(self) -> bool:
        return self._conn is not None and self._conn.is_connected()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _cursor(self):
        """Return a fresh dictionary cursor. Reconnects if needed."""
        if not self.is_connected:
            self.connect()
        return self._conn.cursor(dictionary=True)  # type: ignore[union-attr]

    def _fetchall(self, sql: str, params: tuple = ()) -> list[dict]:
        cursor = self._cursor()
        try:
            cursor.execute(sql, params)
            return cursor.fetchall()
        finally:
            cursor.close()

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    def get_tables(self) -> list[str]:
        """Return all table names in the current database."""
        rows = self._fetchall(
            """
            SELECT TABLE_NAME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = %s
              AND TABLE_TYPE = 'BASE TABLE'
            ORDER BY TABLE_NAME
            """,
            (self._database,),
        )
        return [r["TABLE_NAME"] for r in rows]

    def get_row_count(self, table: str) -> int:
        """Return an exact row count via COUNT(*)."""
        cursor = self._cursor()
        try:
            cursor.execute(f"SELECT COUNT(*) AS cnt FROM `{table}`")  # nosec – table name is introspected, not user input
            row = cursor.fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            cursor.close()

    def get_columns(self, table: str) -> list[dict[str, Any]]:
        """Return column metadata for *table* from information_schema."""
        rows = self._fetchall(
            """
            SELECT
                COLUMN_NAME        AS name,
                DATA_TYPE          AS data_type,
                COLUMN_TYPE        AS column_type,
                IS_NULLABLE        AS is_nullable,
                COLUMN_DEFAULT     AS `default`,
                EXTRA              AS extra,
                CHARACTER_MAXIMUM_LENGTH AS max_length,
                NUMERIC_PRECISION  AS numeric_precision,
                NUMERIC_SCALE      AS numeric_scale,
                ORDINAL_POSITION   AS ordinal_position
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s
              AND TABLE_NAME   = %s
            ORDER BY ORDINAL_POSITION
            """,
            (self._database, table),
        )
        for r in rows:
            r["is_nullable"] = r["is_nullable"] == "YES"
        return rows

    def get_foreign_keys(self, table: str) -> list[dict[str, Any]]:
        """Return FK relationships where *table* is the child (referencing) table."""
        return self._fetchall(
            """
            SELECT
                kcu.CONSTRAINT_NAME        AS constraint_name,
                kcu.COLUMN_NAME            AS column_name,
                kcu.REFERENCED_TABLE_NAME  AS referenced_table,
                kcu.REFERENCED_COLUMN_NAME AS referenced_column
            FROM information_schema.KEY_COLUMN_USAGE kcu
            JOIN information_schema.TABLE_CONSTRAINTS tc
              ON  tc.CONSTRAINT_NAME  = kcu.CONSTRAINT_NAME
              AND tc.TABLE_SCHEMA     = kcu.TABLE_SCHEMA
              AND tc.TABLE_NAME       = kcu.TABLE_NAME
            WHERE kcu.TABLE_SCHEMA          = %s
              AND kcu.TABLE_NAME            = %s
              AND tc.CONSTRAINT_TYPE        = 'FOREIGN KEY'
              AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
            """,
            (self._database, table),
        )

    def get_all_foreign_keys(self, tables: list[str]) -> list[dict[str, Any]]:
        """Return all FK relationships for *tables* in a single bulk query.

        Each row contains:
            from_table       — the child table (the one with the FK column)
            column_name      — the FK column on the child table
            referenced_table — the parent table being pointed to
            referenced_column — the PK/UK column on the parent table
            constraint_name  — the FK constraint identifier

        This is preferred over calling get_foreign_keys() per-table because it
        avoids 150+ round-trips and has no per-table silent-failure risk.
        """
        if not tables:
            return []
        placeholders = ", ".join(["%s"] * len(tables))
        return self._fetchall(
            f"""
            SELECT
                kcu.TABLE_NAME             AS from_table,
                kcu.CONSTRAINT_NAME        AS constraint_name,
                kcu.COLUMN_NAME            AS column_name,
                kcu.REFERENCED_TABLE_NAME  AS referenced_table,
                kcu.REFERENCED_COLUMN_NAME AS referenced_column
            FROM information_schema.KEY_COLUMN_USAGE kcu
            JOIN information_schema.TABLE_CONSTRAINTS tc
              ON  tc.CONSTRAINT_NAME  = kcu.CONSTRAINT_NAME
              AND tc.TABLE_SCHEMA     = kcu.TABLE_SCHEMA
              AND tc.TABLE_NAME       = kcu.TABLE_NAME
            WHERE kcu.TABLE_SCHEMA          = %s
              AND kcu.TABLE_NAME            IN ({placeholders})
              AND tc.CONSTRAINT_TYPE        = 'FOREIGN KEY'
              AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
            """,  # nosec – placeholders, not string interpolation
            (self._database, *tables),
        )

    def get_referencing_tables(self, table: str) -> list[dict[str, Any]]:
        """Return FK relationships where other tables reference *table* (incoming FKs)."""
        return self._fetchall(
            """
            SELECT
                kcu.TABLE_NAME             AS referencing_table,
                kcu.COLUMN_NAME            AS column_name,
                kcu.REFERENCED_COLUMN_NAME AS referenced_column,
                kcu.CONSTRAINT_NAME        AS constraint_name
            FROM information_schema.KEY_COLUMN_USAGE kcu
            JOIN information_schema.TABLE_CONSTRAINTS tc
              ON  tc.CONSTRAINT_NAME  = kcu.CONSTRAINT_NAME
              AND tc.TABLE_SCHEMA     = kcu.TABLE_SCHEMA
              AND tc.TABLE_NAME       = kcu.TABLE_NAME
            WHERE kcu.TABLE_SCHEMA          = %s
              AND kcu.REFERENCED_TABLE_NAME = %s
              AND tc.CONSTRAINT_TYPE        = 'FOREIGN KEY'
            """,
            (self._database, table),
        )

    # ------------------------------------------------------------------
    # Data access
    # ------------------------------------------------------------------

    def get_column_names(self, table: str) -> list[str]:
        """Return an ordered list of column names for *table*."""
        return [c["name"] for c in self.get_columns(table)]

    def fetch_rows(self, table: str, offset: int, limit: int) -> list[tuple]:
        """Fetch *limit* rows from *table* starting at *offset*."""
        cursor = self._cursor()
        try:
            cursor.execute(
                f"SELECT * FROM `{table}` LIMIT %s OFFSET %s",  # nosec
                (limit, offset),
            )
            return cursor.fetchall()
        finally:
            cursor.close()

    # ------------------------------------------------------------------
    # Server-level introspection (class methods — no DB selected yet)
    # ------------------------------------------------------------------

    @classmethod
    def get_available_databases(
        cls,
        host: str,
        port: int,
        user: str,
        password: str,
        ssh_config=None,
    ) -> list[str]:
        """Return user-accessible databases on the server, excluding system DBs."""
        import mysql.connector as _mc  # local import to keep top-level clean
        _SYSTEM = {"information_schema", "performance_schema", "mysql", "sys"}
        tunnel = None
        connect_host, connect_port = host, port
        if ssh_config and ssh_config.enabled:
            tunnel = _open_ssh_tunnel(ssh_config, host, port)
            tunnel.start()
            connect_host = "127.0.0.1"
            connect_port = tunnel.local_bind_port
        try:
            conn = _mc.connect(
                host=connect_host, port=connect_port,
                user=user, password=password,
                connection_timeout=10,
            )
            try:
                cur = conn.cursor()
                cur.execute("SHOW DATABASES")
                return [row[0] for row in cur.fetchall() if row[0] not in _SYSTEM]
            finally:
                conn.close()
        finally:
            if tunnel:
                try:
                    tunnel.stop()
                except Exception:
                    pass

    def drop_table(self, table: str) -> None:
        """DROP TABLE IF EXISTS for the named table in the current database."""
        cursor = self._cursor()
        try:
            cursor.execute(f"DROP TABLE IF EXISTS `{table}`")  # nosec
            self._conn.commit()  # type: ignore[union-attr]
        finally:
            cursor.close()

    def truncate_table(self, table: str) -> None:
        """TRUNCATE TABLE — removes all rows without logging individual deletions."""
        cursor = self._cursor()
        try:
            cursor.execute(f"TRUNCATE TABLE `{table}`")  # nosec
            self._conn.commit()  # type: ignore[union-attr]
        finally:
            cursor.close()

    def table_exists(self, table: str) -> bool:
        """Return True if *table* exists in the current database."""
        cursor = self._cursor()
        try:
            cursor.execute(
                "SELECT COUNT(*) AS cnt FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND TABLE_TYPE = 'BASE TABLE'",
                (self._database, table),
            )
            row = cursor.fetchone()
            return bool(row and row["cnt"] > 0)
        finally:
            cursor.close()

    def bulk_insert(self, table: str, columns: list, rows: list) -> None:
        """Bulk-insert *rows* into *table* using executemany."""
        if not rows:
            return
        col_list = ", ".join(f"`{c}`" for c in columns)  # nosec
        placeholders = ", ".join(["%s"] * len(columns))
        sql = f"INSERT INTO `{table}` ({col_list}) VALUES ({placeholders})"  # nosec
        cursor = self._cursor()
        try:
            # rows may be dicts or tuples; normalise to tuples
            if rows and isinstance(rows[0], dict):
                rows = [tuple(r.get(c) for c in columns) for r in rows]
            cursor.executemany(sql, rows)
            self._conn.commit()  # type: ignore[union-attr]
        except Exception:
            self._conn.rollback()  # type: ignore[union-attr]
            raise
        finally:
            cursor.close()


# ---------------------------------------------------------------------------
# SSH tunnel helper (shared by connector and class-level methods)
# ---------------------------------------------------------------------------

def _open_ssh_tunnel(ssh_config, remote_host: str, remote_port: int):
    """Build an SSHTunnelForwarder for *ssh_config* → *remote_host*:*remote_port*."""
    from sshtunnel import SSHTunnelForwarder  # type: ignore[import]

    kwargs: dict = {
        "ssh_address_or_host": (ssh_config.host, ssh_config.port),
        "ssh_username": ssh_config.user,
        "remote_bind_address": (remote_host, remote_port),
    }
    if ssh_config.auth_type == "key":
        kwargs["ssh_pkey"] = ssh_config.key_path
    else:
        kwargs["ssh_password"] = ssh_config.password

    return SSHTunnelForwarder(**kwargs)
