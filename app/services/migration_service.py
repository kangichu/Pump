"""
MigrationService — generic source → target migration orchestrator.

Works with any BaseConnector pair (MySQL→PG, PG→MySQL, MySQL→MySQL, PG→PG).
The caller specifies source_type / target_type to drive type conversion.

Signal contract (callbacks injected at construction):
    on_table_start(table_name: str, total_rows: int)
    on_batch_done(table_name: str, rows_done: int, total_rows: int)
    on_table_done(table_name: str, rows_migrated: int, failed: int)
    on_log(level: str, message: str)
"""
from __future__ import annotations

from typing import Any, Callable

from app.database.base_connector import BaseConnector
from app.models.match_result import MatchResult
from app.models.migration_config import MigrationConfig
from app.services.dependency_service import DependencyService
from app.services.matching_service import MatchingService
from app.services.type_converter import TypeConverter
from app.utils.chunker import row_batch_iterator
from app.utils.logger import logger

# Keep legacy imports working for code that does:
#   from app.database.mysql_connector import MySQLConnector
#   from app.database.postgres_connector import PostgresConnector
from app.database.mysql_connector import MySQLConnector  # noqa: F401
from app.database.postgres_connector import PostgresConnector  # noqa: F401


class MigrationSummary:
    """Accumulates statistics across a migration run."""

    def __init__(self) -> None:
        self.tables_attempted: int = 0
        self.tables_succeeded: int = 0
        self.tables_failed: int = 0
        self.rows_migrated: int = 0
        self.rows_failed: int = 0
        self.failed_tables: list[str] = []
        # Row counts captured during migration (for post-run verification)
        self.mysql_row_counts: dict[str, int] = {}   # src_table → count
        self.tgt_table_map: dict[str, str] = {}       # src_table → tgt_table
        self.pg_row_counts: dict[str, int] = {}       # src_table → pg count (populated after)
        self.error: str = ""                          # set if service raised unhandled exception
        self.cancelled: bool = False                  # set if stopped by the user

    def __str__(self) -> str:
        return (
            f"Tables: {self.tables_succeeded}/{self.tables_attempted} succeeded, "
            f"{self.tables_failed} failed | "
            f"Rows: {self.rows_migrated} migrated, {self.rows_failed} failed"
        )


class MigrationService:
    """
    Orchestrates a generic source → target migration run.

    Parameters
    ----------
    source      : BaseConnector  (any type — mysql or postgres)
    target      : BaseConnector  (any type — mysql or postgres)
    source_type : "mysql" | "postgres"
    target_type : "mysql" | "postgres"
    config      : MigrationConfig
    on_table_start : callback(table: str, total: int)
    on_batch_done  : callback(table: str, done: int, total: int)
    on_table_done  : callback(table: str, migrated: int, failed: int)

    Backward-compatible: if called with (mysql, postgres, config, …) the legacy
    positional signature is still accepted via _compat detection.
    """

    def __init__(
        self,
        source: BaseConnector,
        target: BaseConnector,
        config: MigrationConfig,
        on_table_start: Callable[[str, int], None] | None = None,
        on_batch_done: Callable[[str, int, int], None] | None = None,
        on_table_done: Callable[[str, int, int], None] | None = None,
        source_type: str = "mysql",
        target_type: str = "postgres",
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
        self._type_converter = TypeConverter()

        # Convenience aliases for code that still references _mysql / _postgres
        self._mysql = source
        self._postgres = target

        # Load any saved overrides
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

        # Build table match map  source_table → target_table | None
        match_results: list[MatchResult] = self._match_service.match_tables(
            source_tables, target_tables
        )
        table_map: dict[str, str | None] = {
            r.source_name: r.target_name for r in match_results
        }
        # Store src→tgt mapping in summary for post-run verification
        summary.tgt_table_map = {k: v for k, v in table_map.items() if v is not None}

        # Compute dependency layers
        layers = self._dep_service.compute_layers(source_tables)
        has_cycles = bool(self._dep_service.detected_cycles)

        # Log the computed order so the user can verify it before rows move
        total_edges = sum(len(deps) for deps in self._dep_service._graph.values())
        logger.info(f"FK graph: {total_edges} dependency edges. {len(layers)} execution layer(s) computed.")
        for layer_idx, layer_tables in enumerate(layers):
            logger.info(f"  Layer {layer_idx}: {', '.join(layer_tables)}")

        # Disable FK constraints on target if requested (or if cycles detected)
        fk_disabled = False
        if self._config.disable_fk_during_migration or has_cycles:
            try:
                if not self._config.dry_run:
                    self._disable_target_fk()
                fk_disabled = True
                logger.info("FK constraint handling applied for migration session.")
            except Exception as exc:
                raise RuntimeError(
                    f"Cannot disable FK constraints on target: {exc}\n"
                    "The PostgreSQL user needs SUPERUSER privilege.\n"
                    "Grant it with:  ALTER USER <user> WITH SUPERUSER;\n"
                    "Or run manually before pumping: SET session_replication_role = 'replica';"
                ) from exc

        try:
            for layer_idx, layer_tables in enumerate(layers):
                for src_table in layer_tables:
                    if self._cancel_check():
                        summary.cancelled = True
                        logger.info("Migration cancelled by user.")
                        break
                    tgt_table = table_map.get(src_table)
                    if tgt_table is None:
                        logger.warning(
                            f"Skipping '{src_table}' — no matching target table."
                        )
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
                    logger.info("FK constraints re-enabled.")
                except Exception as exc:
                    logger.error(f"Could not re-enable FK constraints: {exc}")

        logger.info(f"Migration complete. {summary}")
        return summary

    def _disable_target_fk(self) -> None:
        if self._target_type == "postgres":
            self._target.disable_fk_constraints()  # type: ignore[attr-defined]
        else:
            cursor = self._target._cursor()
            try:
                cursor.execute("SET FOREIGN_KEY_CHECKS=0")
                self._target._conn.commit()
            finally:
                cursor.close()

    def _enable_target_fk(self) -> None:
        if self._target_type == "postgres":
            self._target.enable_fk_constraints()  # type: ignore[attr-defined]
        else:
            cursor = self._target._cursor()
            try:
                cursor.execute("SET FOREIGN_KEY_CHECKS=1")
                self._target._conn.commit()
            finally:
                cursor.close()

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

        # Column mapping
        try:
            src_cols = self._source.get_column_names(src_table)
            tgt_cols = self._target.get_column_names(tgt_table)
            col_map = self._match_service.match_columns(src_cols, tgt_cols, src_table)
            active_src = [c for c in src_cols if col_map.get(c) is not None]
            active_tgt = [col_map[c] for c in active_src]  # type: ignore[index]
            seen_tgt: set[str] = set()
            deduped_src: list[str] = []
            deduped_tgt: list[str] = []
            for s, t in zip(active_src, active_tgt):
                if t not in seen_tgt:
                    seen_tgt.add(t)
                    deduped_src.append(s)
                    deduped_tgt.append(t)
                else:
                    logger.warning(
                        f"Duplicate target column '{t}' in '{src_table}' "
                        f"(source column '{s}' skipped to avoid INSERT error)."
                    )
            active_src, active_tgt = deduped_src, deduped_tgt
        except Exception as exc:
            import traceback as _tb
            logger.error(
                f"Column mapping failed for '{src_table}': {exc}\n{_tb.format_exc()}"
            )
            # Recover psycopg2 connection from any aborted-transaction state
            if self._target_type == "postgres":
                try:
                    self._target._conn.rollback()
                except Exception:
                    pass
            summary.tables_failed += 1
            summary.failed_tables.append(src_table)
            self._on_table_done(src_table, 0, row_count)
            return

        # Fetch column metadata for type conversion
        try:
            src_col_meta = {
                c["name"]: c for c in self._source.get_columns(src_table)
            }
            tgt_col_meta = {
                c["name"]: c for c in self._target.get_columns(tgt_table)
            }
        except Exception as exc:
            logger.warning(
                f"Could not fetch column metadata for type conversion: {exc}"
            )
            src_col_meta = {}
            tgt_col_meta = {}

        _MAX_ATTEMPTS = 4  # 1 initial attempt + 3 retries
        rows_migrated = 0
        rows_failed = 0

        def _fetch(offset: int, limit: int) -> list[tuple]:
            return self._source.fetch_rows(src_table, offset, limit)

        for attempt in range(_MAX_ATTEMPTS):
            if attempt == 0:
                if self._config.truncate_before_insert and not self._config.dry_run:
                    try:
                        self._target.truncate_table(tgt_table)
                        logger.info(f"Truncated '{tgt_table}'")
                    except Exception as exc:
                        logger.error(f"Truncate failed for '{tgt_table}': {exc}")
            else:
                logger.warning(
                    f"Retrying '{src_table}' — attempt {attempt + 1} of {_MAX_ATTEMPTS} "
                    f"({rows_failed} rows failed on previous attempt)."
                )
                if not self._config.dry_run:
                    try:
                        self._target.truncate_table(tgt_table)
                    except Exception as exc:
                        logger.error(
                            f"Could not truncate '{tgt_table}' for retry: {exc}"
                        )
                        break
                    if self._target_type == "postgres":
                        try:
                            self._target._conn.rollback()
                        except Exception:
                            pass
                self._on_table_start(src_table, row_count)

            rows_migrated = 0
            rows_failed = 0
            batch_cancelled = False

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
                        self._insert_rows(tgt_table, active_tgt, converted)
                        rows_migrated += len(converted)
                    except Exception as exc:
                        logger.error(
                            f"Batch insert failed for '{tgt_table}' offset {offset}: {exc}"
                        )
                        if self._target_type == "postgres":
                            try:
                                self._target._conn.rollback()
                            except Exception:
                                pass
                        rows_failed += len(converted)
                elif self._config.dry_run:
                    rows_migrated += len(converted)

                self._on_batch_done(src_table, offset + len(batch), row_count)

            # Verify actual row count in target matches source after a clean attempt
            if rows_failed == 0 and not batch_cancelled and not self._config.dry_run:
                try:
                    tgt_count = self._target.get_row_count(tgt_table)
                    if tgt_count != row_count:
                        rows_failed = abs(row_count - tgt_count)
                        logger.warning(
                            f"'{src_table}': row-count mismatch — source {row_count}, "
                            f"target {tgt_count} (attempt {attempt + 1} of {_MAX_ATTEMPTS}). Retrying..."
                        )
                except Exception as exc:
                    logger.warning(f"Could not verify row count for '{tgt_table}': {exc}")

            if batch_cancelled or rows_failed == 0 or self._config.dry_run:
                break

        # Reset sequences for PostgreSQL SERIAL/BIGSERIAL columns
        if not self._config.dry_run and self._target_type == "postgres":
            self._reset_sequences(tgt_table, tgt_col_meta)

        # Capture final target row count for the results dialog
        if not self._config.dry_run:
            try:
                summary.pg_row_counts[src_table] = self._target.get_row_count(tgt_table)
            except Exception:
                summary.pg_row_counts[src_table] = rows_migrated
        else:
            summary.pg_row_counts[src_table] = rows_migrated

        self._on_table_done(src_table, rows_migrated, rows_failed)
        summary.rows_migrated += rows_migrated
        summary.rows_failed += rows_failed

        if batch_cancelled:
            return True

        if rows_failed > 0:
            logger.warning(
                f"'{src_table}': {rows_migrated} migrated, {rows_failed} failed "
                f"(gave up after {_MAX_ATTEMPTS} attempt(s))."
            )
            summary.tables_failed += 1
            summary.failed_tables.append(src_table)
        else:
            logger.info(f"'{src_table}': {rows_migrated} rows migrated successfully.")
            summary.tables_succeeded += 1
        return False

    def _insert_rows(self, tgt_table: str, columns: list[str], rows: list) -> None:
        """Insert rows into the target using the correct method for target type."""
        if self._target_type == "postgres":
            self._target.insert_rows(tgt_table, columns, rows)  # type: ignore[attr-defined]
        else:
            self._target.bulk_insert(tgt_table, columns, rows)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _convert_batch(
        self,
        batch: list[Any],
        src_cols: list[str],
        tgt_cols: list[str],
        src_meta: dict,
        tgt_meta: dict,
    ) -> tuple[list[tuple], int]:
        """Convert a batch of source rows into target-ready tuples."""
        converted: list[tuple] = []
        failed = 0

        for raw_row in batch:
            try:
                if isinstance(raw_row, dict):
                    src_values = [raw_row.get(c) for c in src_cols]
                else:
                    all_src = list(raw_row)
                    src_values = all_src[: len(src_cols)]

                row_values: list[Any] = []
                for i, (src_col, tgt_col) in enumerate(zip(src_cols, tgt_cols)):
                    val = src_values[i] if i < len(src_values) else None
                    # Type conversion (passthrough for same-type pairs)
                    if self._source_type == self._target_type:
                        row_values.append(val)
                        continue
                    s_meta = src_meta.get(src_col, {})
                    t_meta = tgt_meta.get(tgt_col, {})
                    pg_type = t_meta.get("data_type", "text").upper()
                    mysql_ct = s_meta.get("column_type", s_meta.get("data_type", ""))
                    val = self._type_converter.convert_value(val, mysql_ct, pg_type)
                    row_values.append(val)

                converted.append(tuple(row_values))
            except Exception as exc:
                logger.error(f"Row conversion error: {exc} | row={raw_row}")
                failed += 1

        return converted, failed

    def _reset_sequences(self, table: str, tgt_col_meta: dict) -> None:
        """Reset sequences for any SERIAL/BIGSERIAL columns in *table* (PG target only)."""
        for col_name, meta in tgt_col_meta.items():
            if meta.get("sequence_name"):
                try:
                    self._target.reset_sequence(table, col_name)  # type: ignore[attr-defined]
                    logger.debug(f"Sequence reset for '{table}'.'{col_name}'")
                except Exception as exc:
                    logger.warning(
                        f"Could not reset sequence for '{table}'.'{col_name}': {exc}"
                    )
