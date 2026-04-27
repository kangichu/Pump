"""
PostgreSQL database connector.
Wraps psycopg2 and queries information_schema + pg_catalog for introspection.
Supports optional SSH tunneling via sshtunnel/paramiko.
"""
from __future__ import annotations

from typing import Any

import psycopg2
import psycopg2.extras

from app.database.base_connector import BaseConnector
from app.utils.logger import logger


class PostgresConnector(BaseConnector):
    """Connects to a PostgreSQL database and exposes schema + data via a unified API."""

    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        schema: str = "public",
        ssh_config=None,  # app.models.ssh_config.SSHConfig | None
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._database = database
        self._schema = schema
        self._ssh_config = ssh_config
        self._conn = None
        self._tunnel = None  # SSHTunnelForwarder instance

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open a connection to the PostgreSQL server (via SSH tunnel if configured)."""
        connect_host = self._host
        connect_port = self._port

        if self._ssh_config and self._ssh_config.enabled:
            from app.database.mysql_connector import _open_ssh_tunnel
            self._tunnel = _open_ssh_tunnel(self._ssh_config, self._host, self._port)
            self._tunnel.start()
            connect_host = "127.0.0.1"
            connect_port = self._tunnel.local_bind_port

        self._conn = psycopg2.connect(
            host=connect_host,
            port=connect_port,
            user=self._user,
            password=self._password,
            dbname=self._database,
            connect_timeout=10,
        )
        self._conn.autocommit = False

    def disconnect(self) -> None:
        """Close the connection and SSH tunnel if open."""
        if self._conn and not self._conn.closed:
            self._conn.close()
        self._conn = None
        if self._tunnel:
            try:
                self._tunnel.stop()
            except Exception:
                pass
            self._tunnel = None

    def fork(self) -> "PostgresConnector":
        """Return a new independently-connected instance (safe for background threads)."""
        inst = PostgresConnector(
            self._host, self._port, self._user, self._password,
            self._database, self._schema, self._ssh_config,
        )
        inst.connect()
        return inst

    @property
    def is_connected(self) -> bool:
        return self._conn is not None and not self._conn.closed

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _cursor(self):
        """Return a fresh RealDictCursor. Reconnects if needed."""
        if not self.is_connected:
            self.connect()
        return self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)  # type: ignore[union-attr]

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
        """Return all base-table names in the target schema."""
        rows = self._fetchall(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = %s
              AND table_type   = 'BASE TABLE'
            ORDER BY table_name
            """,
            (self._schema,),
        )
        return [r["table_name"] for r in rows]

    def get_row_count(self, table: str) -> int:
        """Return exact row count via COUNT(*)."""
        cursor = self._cursor()
        try:
            cursor.execute(
                f'SELECT COUNT(*) AS cnt FROM "{self._schema}"."{table}"'  # nosec
            )
            row = cursor.fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            cursor.close()

    def get_columns(self, table: str) -> list[dict[str, Any]]:
        """Return column metadata from information_schema."""
        rows = self._fetchall(
            """
            SELECT
                c.column_name                              AS name,
                c.data_type                                AS data_type,
                c.udt_name                                 AS udt_name,
                c.is_nullable                              AS is_nullable,
                c.column_default                           AS default,
                c.character_maximum_length                 AS max_length,
                c.numeric_precision                        AS numeric_precision,
                c.numeric_scale                            AS numeric_scale,
                c.ordinal_position                         AS ordinal_position,
                pg_get_serial_sequence(
                    format('%%I.%%I', c.table_schema, c.table_name),
                    c.column_name
                )                                          AS sequence_name
            FROM information_schema.columns c
            WHERE c.table_schema = %s
              AND c.table_name   = %s
            ORDER BY c.ordinal_position
            """,
            (self._schema, table),
        )
        result = [dict(r) for r in rows]
        for r in result:
            r["is_nullable"] = r.get("is_nullable") == "YES"
        return result

    def get_foreign_keys(self, table: str) -> list[dict[str, Any]]:
        """Return FK relationships where *table* is the child."""
        return [
            dict(r)
            for r in self._fetchall(
                """
                SELECT
                    tc.constraint_name,
                    kcu.column_name,
                    ccu.table_name   AS referenced_table,
                    ccu.column_name  AS referenced_column
                FROM information_schema.table_constraints   tc
                JOIN information_schema.key_column_usage    kcu
                  ON kcu.constraint_name = tc.constraint_name
                 AND kcu.table_schema    = tc.table_schema
                JOIN information_schema.constraint_column_usage ccu
                  ON ccu.constraint_name = tc.constraint_name
                 AND ccu.table_schema    = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema    = %s
                  AND tc.table_name      = %s
                """,
                (self._schema, table),
            )
        ]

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
                f'SELECT * FROM "{self._schema}"."{table}" LIMIT %s OFFSET %s',  # nosec
                (limit, offset),
            )
            return cursor.fetchall()
        finally:
            cursor.close()

    # ------------------------------------------------------------------
    # PostgreSQL-specific helpers
    # ------------------------------------------------------------------

    def disable_fk_constraints(self) -> None:
        """Disable FK constraint checking for the current session.

        Attempts three strategies in order:
        1. SET session_replication_role = 'replica'  (requires SUPERUSER)
        2. Temporarily DROP all FK constraints      (requires table ownership)
        3. SET CONSTRAINTS ALL DEFERRED             (last resort, DEFERRABLE only)

        If all three fail, raises RuntimeError.
        """
        # Strategy 1: session_replication_role (SUPERUSER required)
        cursor = self._cursor()
        try:
            cursor.execute("SET session_replication_role = 'replica'")
            self._conn.commit()  # type: ignore[union-attr]
            self._fk_mode = "replica"
            return
        except Exception:
            try:
                self._conn.rollback()  # type: ignore[union-attr]
            except Exception:
                pass
        finally:
            cursor.close()

        # Strategy 2: Temporarily drop all FK constraints and restore them after
        try:
            self._dropped_fk_constraints = self._drop_all_fk_constraints()
            self._fk_mode = "dropped"
            logger.warning(
                "session_replication_role unavailable (no SUPERUSER). "
                f"Temporarily dropped {len(self._dropped_fk_constraints)} FK constraint(s) — "
                "will be restored after migration."
            )
            return
        except Exception as exc2:
            try:
                self._conn.rollback()  # type: ignore[union-attr]
            except Exception:
                pass
            logger.warning(f"Could not drop FK constraints ({exc2}). Trying DEFERRED fallback.")

        # Strategy 3: SET CONSTRAINTS ALL DEFERRED (last resort)
        cursor3 = self._cursor()
        try:
            cursor3.execute("SET CONSTRAINTS ALL DEFERRED")
            self._conn.commit()  # type: ignore[union-attr]
            self._fk_mode = "deferred"
            logger.warning(
                "Using SET CONSTRAINTS ALL DEFERRED as final fallback — "
                "only DEFERRABLE constraints will be deferred."
            )
        except Exception as exc3:
            try:
                self._conn.rollback()  # type: ignore[union-attr]
            except Exception:
                pass
            raise RuntimeError(
                f"Could not disable FK constraints: {exc3}"
            ) from exc3
        finally:
            cursor3.close()

    def enable_fk_constraints(self) -> None:
        """Re-enable FK constraint checking for the current session."""
        mode = getattr(self, "_fk_mode", "replica")
        if mode == "none":
            return  # nothing was disabled
        if mode == "dropped":
            constraints = getattr(self, "_dropped_fk_constraints", [])
            self._restore_fk_constraints(constraints)
            self._dropped_fk_constraints = []
            return
        cursor = self._cursor()
        try:
            if mode == "replica":
                cursor.execute("SET session_replication_role = 'origin'")
            else:  # deferred
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            self._conn.commit()  # type: ignore[union-attr]
        finally:
            cursor.close()

    def _drop_all_fk_constraints(self) -> list[tuple[str, str, str]]:
        """
        Query all FK constraints in this schema, drop them, and return their
        definitions as [(constraint_name, table_name, constraint_def), ...].
        """
        cursor = self._cursor()
        try:
            cursor.execute(
                """
                SELECT
                    conname AS constraint_name,
                    conrelid::regclass::text AS table_name,
                    pg_get_constraintdef(oid, true) AS constraint_def
                FROM pg_constraint
                WHERE contype = 'f'
                AND connamespace = (SELECT oid FROM pg_namespace WHERE nspname = %s)
                ORDER BY conrelid::regclass::text, conname
                """,
                (self._schema,),
            )
            rows = cursor.fetchall()
            constraints = [
                (str(row["constraint_name"]), str(row["table_name"]), str(row["constraint_def"]))
                for row in rows
            ]
        finally:
            cursor.close()

        for constraint_name, table_name, _ in constraints:
            cur = self._cursor()
            try:
                cur.execute(
                    f'ALTER TABLE {table_name} DROP CONSTRAINT IF EXISTS "{constraint_name}"'
                )
            finally:
                cur.close()

        self._conn.commit()  # type: ignore[union-attr]
        return constraints

    def _restore_fk_constraints(self, constraints: list[tuple[str, str, str]]) -> None:
        """Re-add FK constraints that were temporarily dropped."""
        failed = 0
        for constraint_name, table_name, constraint_def in constraints:
            cur = self._cursor()
            try:
                cur.execute(
                    f'ALTER TABLE {table_name} ADD CONSTRAINT "{constraint_name}" {constraint_def}'
                )
                self._conn.commit()  # type: ignore[union-attr]
            except Exception as exc:
                try:
                    self._conn.rollback()  # type: ignore[union-attr]
                except Exception:
                    pass
                logger.warning(
                    f"Could not restore FK '{constraint_name}' on '{table_name}': {exc}"
                )
                failed += 1
            finally:
                cur.close()
        if failed:
            logger.warning(
                f"Failed to restore {failed} of {len(constraints)} FK constraint(s). "
                "Manual cleanup may be needed."
            )
        else:
            logger.info(f"Restored {len(constraints)} FK constraint(s).")

    def reset_sequence(self, table: str, column: str = "id") -> None:
        """Reset the sequence for *column* to MAX(column) to avoid PK conflicts."""
        cursor = self._cursor()
        try:
            cursor.execute(
                f"""
                SELECT setval(
                    pg_get_serial_sequence('{self._schema}.{table}', %s),
                    COALESCE((SELECT MAX("{column}") FROM "{self._schema}"."{table}"), 1)
                )
                """,  # nosec – schema/table names are introspected
                (column,),
            )
            self._conn.commit()  # type: ignore[union-attr]
        except Exception:
            self._conn.rollback()  # type: ignore[union-attr]
        finally:
            cursor.close()

    def truncate_table(self, table: str) -> None:
        """Clear all rows from *table* without cascading to child tables.
        Uses DELETE rather than TRUNCATE so that tables referenced by FK
        constraints in other tables can be cleared without wiping those children.
        session_replication_role = 'replica' is already set for the session,
        so FK trigger checks on DELETE are suppressed. Sequences are reset
        separately by _reset_sequences after rows are inserted."""
        cursor = self._cursor()
        try:
            cursor.execute(
                f'DELETE FROM "{self._schema}"."{table}"'  # nosec
            )
            self._conn.commit()  # type: ignore[union-attr]
        finally:
            cursor.close()

    def insert_rows(
        self,
        table: str,
        columns: list[str],
        rows: list[tuple],
    ) -> None:
        """Bulk-insert *rows* into *table* using execute_values for performance."""
        if not rows:
            return
        col_list = ", ".join(f'"{c}"' for c in columns)
        sql = f'INSERT INTO "{self._schema}"."{table}" ({col_list}) VALUES %s'  # nosec
        cursor = self._cursor()
        try:
            psycopg2.extras.execute_values(cursor, sql, rows, page_size=500)
            self._conn.commit()  # type: ignore[union-attr]
        except Exception:
            self._conn.rollback()  # type: ignore[union-attr]
            raise
        finally:
            cursor.close()

    def drop_table(self, table: str) -> None:
        """DROP TABLE IF EXISTS … CASCADE for the named table in the current schema."""
        cursor = self._cursor()
        try:
            cursor.execute(
                f'DROP TABLE IF EXISTS "{self._schema}"."{table}" CASCADE'  # nosec
            )
            self._conn.commit()  # type: ignore[union-attr]
        except Exception:
            self._conn.rollback()  # type: ignore[union-attr]
            raise
        finally:
            cursor.close()

    # ------------------------------------------------------------------
    # Server-level introspection (class methods — no DB selected yet)
    # ------------------------------------------------------------------

    @classmethod
    def get_available_databases(
        cls, host: str, port: int, user: str, password: str
    ) -> list[str]:
        """Return user-accessible databases on the server, excluding templates."""
        import psycopg2 as _pg  # local import
        conn = _pg.connect(
            host=host, port=port, user=user, password=password,
            dbname="postgres", connect_timeout=10,
        )
        conn.autocommit = True
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT datname FROM pg_database "
                "WHERE NOT datistemplate AND datname <> 'postgres' "
                "ORDER BY datname"
            )
            return [row[0] for row in cur.fetchall()]
        finally:
            conn.close()

    @classmethod
    def get_available_schemas(
        cls,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        ssh_config=None,
    ) -> list[str]:
        """Return non-system schemas in *database*."""
        import psycopg2 as _pg  # local import
        _SYSTEM = {"information_schema", "pg_catalog", "pg_toast"}
        tunnel = None
        connect_host, connect_port = host, port
        if ssh_config and ssh_config.enabled:
            from app.database.mysql_connector import _open_ssh_tunnel
            tunnel = _open_ssh_tunnel(ssh_config, host, port)
            tunnel.start()
            connect_host = "127.0.0.1"
            connect_port = tunnel.local_bind_port
        try:
            conn = _pg.connect(
                host=connect_host, port=connect_port,
                user=user, password=password,
                dbname=database, connect_timeout=10,
            )
            conn.autocommit = True
            try:
                cur = conn.cursor()
                cur.execute(
                    "SELECT schema_name FROM information_schema.schemata "
                    "ORDER BY schema_name"
                )
                return [row[0] for row in cur.fetchall()
                        if row[0] not in _SYSTEM and not row[0].startswith("pg_")]
            finally:
                conn.close()
        finally:
            if tunnel:
                try:
                    tunnel.stop()
                except Exception:
                    pass
