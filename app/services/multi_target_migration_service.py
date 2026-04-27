"""
MultiTargetMigrationService — orchestrates a sequential one-to-many pump.

Runs one source connector against N target connectors in order.
Each target pair uses MigrationService or ReverseMigrationService depending
on the source_type / target_type combination.  All targets share the same
table_overrides and column_overrides from the shared MigrationConfig.
"""
from __future__ import annotations

from typing import Any, Callable

from app.database.base_connector import BaseConnector
from app.models.migration_config import MigrationConfig
from app.services.migration_service import MigrationService, MigrationSummary
from app.services.reverse_migration_service import ReverseMigrationService
from app.utils.logger import logger


class MultiTargetMigrationService:
    """
    Run source → [target1, target2, …] sequentially.

    Parameters
    ----------
    source          : BaseConnector
    source_name     : str  — display name of the source connection
    source_type     : "mysql" | "postgres"
    targets         : list of (connector, name, db_type) tuples
    config          : MigrationConfig  — shared for all target runs
    on_target_start : callback(target_name: str, idx: int, total: int)
    on_target_done  : callback(target_name: str, summary: MigrationSummary)
    on_table_start  : callback(table: str, total_rows: int)
    on_batch_done   : callback(table: str, done: int, total: int)
    on_table_done   : callback(table: str, migrated: int, failed: int)
    """

    def __init__(
        self,
        source: BaseConnector,
        source_name: str,
        source_type: str,
        targets: list[tuple[BaseConnector, str, str]],  # (connector, name, db_type)
        config: MigrationConfig,
        on_target_start: Callable[[str, int, int], None] | None = None,
        on_target_done: Callable[[str, MigrationSummary], None] | None = None,
        on_table_start: Callable[[str, int], None] | None = None,
        on_batch_done: Callable[[str, int, int], None] | None = None,
        on_table_done: Callable[[str, int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        self._source = source
        self._source_name = source_name
        self._source_type = source_type
        self._targets = targets
        self._config = config
        self._on_target_start = on_target_start or (lambda *_: None)
        self._on_target_done = on_target_done or (lambda *_: None)
        self._on_table_start = on_table_start or (lambda *_: None)
        self._on_batch_done = on_batch_done or (lambda *_: None)
        self._on_table_done = on_table_done or (lambda *_: None)
        self._cancel_check = cancel_check or (lambda: False)

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self) -> list[MigrationSummary]:
        """
        Run each target in sequence.

        Returns a list of MigrationSummary objects (one per target, in order).
        """
        summaries: list[MigrationSummary] = []
        total = len(self._targets)

        for idx, (target_conn, target_name, target_type) in enumerate(self._targets):
            if self._cancel_check():
                logger.info("Migration cancelled before starting next target.")
                break
            self._on_target_start(target_name, idx, total)
            logger.info(
                f"[{idx + 1}/{total}] Starting pump: "
                f"'{self._source_name}' ({self._source_type}) → "
                f"'{target_name}' ({target_type})"
            )

            try:
                service = self._make_service(target_conn, target_type)
                summary = service.run()
            except Exception as exc:
                logger.error(
                    f"[{idx + 1}/{total}] Target '{target_name}' failed with unhandled exception: {exc}"
                )
                summary = MigrationSummary()
                summary.error = str(exc)

            logger.info(
                f"[{idx + 1}/{total}] Target '{target_name}' finished: {summary}"
            )
            self._on_target_done(target_name, summary)
            summaries.append(summary)

        return summaries

    # ------------------------------------------------------------------
    # Service factory
    # ------------------------------------------------------------------

    def _make_service(
        self, target: BaseConnector, target_type: str
    ) -> MigrationService | ReverseMigrationService:
        """
        Pick MigrationService (MySQL→PG) or ReverseMigrationService (PG→MySQL),
        or either one for same-type pairs.  Both now accept generic BaseConnector.
        """
        src = self._source_type
        tgt = target_type

        # MySQL → PostgreSQL or MySQL → MySQL: use MigrationService
        # PostgreSQL → PostgreSQL: also use MigrationService (has passthrough)
        # PostgreSQL → MySQL: use ReverseMigrationService (has DDL auto-create)
        if src == "postgres" and tgt == "mysql":
            return ReverseMigrationService(
                source=self._source,
                target=target,
                config=self._config,
                on_table_start=self._on_table_start,
                on_batch_done=self._on_batch_done,
                on_table_done=self._on_table_done,
                source_type=src,
                target_type=tgt,
                cancel_check=self._cancel_check,
            )
        else:
            return MigrationService(
                source=self._source,
                target=target,
                config=self._config,
                on_table_start=self._on_table_start,
                on_batch_done=self._on_batch_done,
                on_table_done=self._on_table_done,
                source_type=src,
                target_type=tgt,
                cancel_check=self._cancel_check,
            )
