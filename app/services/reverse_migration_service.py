"""
ReverseMigrationService — generic source → target migration orchestrator.

Historically PostgreSQL → MySQL, but now accepts any BaseConnector pair.
When source_type == "postgres" and target_type == "mysql", the DDL
auto-create path is used (create MySQL table from PG schema on the fly).
For other type combinations, the target table must already exist.
"""
from __future__ import annotations

from typing import Any, Callable

from app.database.base_connector import BaseConnector
from app.models.match_result import MatchResult
from app.models.migration_config import MigrationConfig
from app.services.dependency_service import DependencyService
from app.services.matching_service import MatchingService
from app.services.migration_service import MigrationSummary
from app.services.pg_to_mysql_type_converter import PgToMysqlTypeConverter
from app.utils.chunker import row_batch_iterator
from app.utils.logger import logger

# Legacy imports kept for backward compat
from app.database.mysql_connector import MySQLConnector  # noqa: F401
from app.database.postgres_connector import PostgresConnector  # noqa: F401


class ReverseMigrationService:
    """
    Orchestrates a generic source → target migration run.

    Parameters
    ----------
    source      : BaseConnector  (any type)
    target      : BaseConnector  (any type)
    source_type : "mysql" | "postgres"
    target_type : "mysql" | "postgres"
    config      : MigrationConfig
    on_table_start : callback(table: str, total: int)
    on_batch_done  : callback(table: str, done: int, total: int)
    on_table_done  : callback(table: str, migrated: int, failed: int)

    Backward-compatible: legacy (postgres, mysql, config) positional call still
    accepted; source_type defaults to "postgres", target_type to "mysql".
    """

    def __init__(
        self,
        source: BaseConnector,
        target: BaseConnector,
        config: MigrationConfig,
        on_table_start: Callable[[str, int], None] | None = None,
        on_batch_done: Callable[[str, int, int], None] | None = None,
        on_table_done: Callable[[str, int, int], None] | None = None,
        source_type: str = "postgres",
        target_type: str = "mysql",
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        self._source = source
        self._target = target
        self._source_type = source_type
        self._target_type = target_type
        self._config = config
        self._on_table_start = on_table_start or (lambda *_: None)
        self._on_batch_done = on_batch_done or (lambda *_: None)
        self._on_table_done = on_table_done or (lambda *_: None)
        self._cancel_check = cancel_check or (lambda: False)

        self._dep_service = DependencyService(source)
        self._match_service = MatchingService()
        self._type_converter = PgToMysqlTypeConverter()

        # Convenience aliases
        self._postgres = source
        self._mysql = target

        self._match_service.load_overrides(
            config.table_overrides, config.column_overrides
        )

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self) -> MigrationSummary:
        """Execute the full migration and return a MigrationSummary."""
        summary = MigrationSummary()

        source_tables = self._config.selected_tables or self._source.get_tables()
        target_tables = self._target.get_tables()

        match_results: list[MatchResult] = self._match_service.match_tables(
            source_tables, target_tables
        )
        table_map: dict[str, str | None] = {
            r.source_name: r.target_name for r in match_results
        }
        summary.tgt_table_map = {k: v for k, v in table_map.items() if v is not None}

        layers = self._dep_service.compute_layers(source_tables)

        # Disable FK checks on target
        fk_disabled = False
        try:
            if not self._config.dry_run:
                self._disable_target_fk()
            fk_disabled = True
        except Exception as exc:
            logger.warning(f"Could not disable FK checks on target: {exc}")

        try:
            for layer_idx, layer_tables in enumerate(layers):
                logger.info(f"--- Layer {layer_idx} ({len(layer_tables)} tables) ---")
                for src_table in layer_tables:
                    if self._cancel_check():
                        summary.cancelled = True
                        logger.info("Migration cancelled by user.")
                        break
                    tgt_table = table_map.get(src_table)
                    if tgt_table is None:
                        logger.warning(f"Skipping '{src_table}' — no matching target table.")
                        continue
                    cancelled = self._migrate_table(src_table, tgt_table, summary)
                    if cancelled:
                        summary.cancelled = True
                        logger.info("Migration cancelled by user mid-table.")
                        break
                if summary.cancelled:
                    break
        finally:
            if fk_disabled:
                try:
                    if not self._config.dry_run:
                        self._enable_target_fk()
                    logger.info("FK checks re-enabled on target.")
                except Exception as exc:
                    logger.error(f"Could not re-enable FK checks: {exc}")

        logger.info(f"Reverse migration complete. {summary}")
        return summary

    def _disable_target_fk(self) -> None:
        if self._target_type == "mysql":
            cursor = self._target._cursor()
            try:
                cursor.execute("SET FOREIGN_KEY_CHECKS=0")
                self._target._conn.commit()
            finally:
                cursor.close()
        else:
            self._target.disable_fk_constraints()  # type: ignore[attr-defined]

    def _enable_target_fk(self) -> None:
        if self._target_type == "mysql":
            cursor = self._target._cursor()
            try:
                cursor.execute("SET FOREIGN_KEY_CHECKS=1")
                self._target._conn.commit()
            finally:
                cursor.close()
        else:
            self._target.enable_fk_constraints()  # type: ignore[attr-defined]

        logger.info(f"Reverse migration complete. {summary}")
        return summary

    # ------------------------------------------------------------------
    # Per-table migration
    # ------------------------------------------------------------------

    def _migrate_table(
        self, src_table: str, tgt_table: str, summary: MigrationSummary
    ) -> bool:
        """Migrate one table. Returns True if cancelled mid-run."""
        summary.tables_attempted += 1
        logger.info(f"Migrating '{src_table}' → '{tgt_table}'")

        try:
            row_count = self._source.get_row_count(src_table)
        except Exception as exc:
            logger.error(f"Cannot get row count for '{src_table}': {exc}")
            summary.tables_failed += 1
            summary.failed_tables.append(src_table)
            return

        summary.mysql_row_counts[src_table] = row_count
        self._on_table_start(src_table, row_count)

        # Auto-create target table if missing (PG→MySQL DDL generation only)
        if (
            self._source_type == "postgres"
            and self._target_type == "mysql"
            and not self._target.table_exists(tgt_table)
        ):
            try:
                self._create_mysql_table(src_table, tgt_table)
            except Exception as exc:
                logger.error(f"Could not create target table '{tgt_table}': {exc}")
                summary.tables_failed += 1
                summary.failed_tables.append(src_table)
                self._on_table_done(src_table, 0, row_count)
                return

        # Column mapping
        try:
            src_cols = self._source.get_column_names(src_table)
            tgt_cols = self._target.get_column_names(tgt_table)
            col_map = self._match_service.match_columns(src_cols, tgt_cols, src_table)
            active_src = [c for c in src_cols if col_map.get(c) is not None]
            active_tgt = [col_map[c] for c in active_src]  # type: ignore[index]
        except Exception as exc:
            logger.error(f"Column mapping failed for '{src_table}': {exc}")
            summary.tables_failed += 1
            summary.failed_tables.append(src_table)
            self._on_table_done(src_table, 0, row_count)
            return

        # Fetch column metadata for conversion
        try:
            src_col_meta = {c["name"]: c for c in self._source.get_columns(src_table)}
            tgt_col_meta = {c["name"]: c for c in self._target.get_columns(tgt_table)}
        except Exception as exc:
            logger.warning(f"Could not fetch column metadata: {exc}")
            src_col_meta = {}
            tgt_col_meta = {}

        # Truncate if requested
        if self._config.truncate_before_insert and not self._config.dry_run:
            try:
                self._target.truncate_table(tgt_table)
                logger.info(f"Truncated '{tgt_table}'")
            except Exception as exc:
                logger.error(f"Truncate failed for '{tgt_table}': {exc}")

        rows_migrated = 0
        rows_failed = 0
        batch_cancelled = False

        def _fetch(offset: int, limit: int) -> list:
            return self._source.fetch_rows(src_table, offset, limit)

        for batch, offset, total in row_batch_iterator(
            _fetch, row_count, self._config.batch_size
        ):
            if self._cancel_check():
                batch_cancelled = True
                break
            converted, failed = self._convert_batch(
                batch, active_src, active_tgt, src_col_meta, tgt_col_meta
            )
            rows_failed += failed

            if converted and not self._config.dry_run:
                try:
                    self._target.bulk_insert(tgt_table, active_tgt, converted)  # type: ignore[attr-defined]
                    rows_migrated += len(converted)
                except Exception as exc:
                    logger.error(f"Bulk insert failed for '{tgt_table}' offset {offset}: {exc}")
                    rows_failed += len(converted)
            elif self._config.dry_run:
                rows_migrated += len(converted)

            self._on_batch_done(src_table, offset + len(batch), row_count)

        self._on_table_done(src_table, rows_migrated, rows_failed)
        summary.rows_migrated += rows_migrated
        summary.rows_failed += rows_failed

        if batch_cancelled:
            return True

        if rows_failed > 0:
            logger.warning(f"'{src_table}': {rows_migrated} migrated, {rows_failed} failed.")
            summary.tables_failed += 1
            summary.failed_tables.append(src_table)
        else:
            logger.info(f"'{src_table}': {rows_migrated} rows migrated successfully.")
            summary.tables_succeeded += 1
        return False

    # ------------------------------------------------------------------
    # DDL helpers
    # ------------------------------------------------------------------

    def _create_mysql_table(self, src_pg_table: str, tgt_mysql_table: str) -> None:
        """Generate and execute a CREATE TABLE DDL in MySQL from PG column metadata."""
        pg_cols = self._source.get_columns(src_pg_table)
        col_defs: list[str] = []
        pk_col: str | None = None

        for col in pg_cols:
            name = col["name"]
            udt = col.get("udt_name", col.get("data_type", "text"))
            nullable = col.get("is_nullable", True)
            default_val = col.get("default")
            max_len = col.get("max_length")
            precision = col.get("numeric_precision")
            scale = col.get("numeric_scale")

            mysql_type = self._type_converter.convert_type(udt, max_len, precision, scale)

            is_serial = (
                udt in ("int4", "int8", "serial", "bigserial")
                and isinstance(default_val, str)
                and "nextval" in (default_val or "")
            )
            if is_serial and pk_col is None:
                pk_col = name
                col_defs.append(
                    f"  `{name}` {mysql_type} NOT NULL AUTO_INCREMENT"
                )
                continue

            null_clause = "NULL" if nullable else "NOT NULL"
            col_defs.append(f"  `{name}` {mysql_type} {null_clause}")

        pk_clause = f",\n  PRIMARY KEY (`{pk_col}`)" if pk_col else ""
        ddl = (
            f"CREATE TABLE IF NOT EXISTS `{tgt_mysql_table}` (\n"
            + ",\n".join(col_defs)
            + pk_clause
            + "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )

        cursor = self._target._cursor()
        try:
            cursor.execute(ddl)
            self._target._conn.commit()
            logger.info(f"Created MySQL table '{tgt_mysql_table}'")
        finally:
            cursor.close()

    # ------------------------------------------------------------------
    # Row conversion
    # ------------------------------------------------------------------

    def _convert_batch(
        self,
        batch: list[Any],
        src_cols: list[str],
        tgt_cols: list[str],
        src_meta: dict,
        tgt_meta: dict,
    ) -> tuple[list[tuple], int]:
        converted: list[tuple] = []
        failed = 0

        for raw_row in batch:
            try:
                if isinstance(raw_row, dict):
                    src_values = [raw_row.get(c) for c in src_cols]
                else:
                    src_values = list(raw_row)[: len(src_cols)]

                row_values: list[Any] = []
                for i, (src_col, tgt_col) in enumerate(zip(src_cols, tgt_cols)):
                    val = src_values[i] if i < len(src_values) else None
                    # Passthrough for same-type migrations
                    if self._source_type == self._target_type:
                        row_values.append(val)
                        continue
                    s = src_meta.get(src_col, {})
                    t = tgt_meta.get(tgt_col, {})
                    pg_udt = s.get("udt_name", s.get("data_type", "text"))
                    mysql_type = t.get("column_type", t.get("data_type", "text"))
                    val = self._type_converter.convert_value(val, pg_udt, mysql_type)
                    row_values.append(val)

                converted.append(tuple(row_values))
            except Exception as exc:
                logger.error(f"Row conversion error: {exc} | row={raw_row}")
                failed += 1

        return converted, failed
