"""
MatchingService — pairs MySQL tables/columns to their PostgreSQL counterparts.

Strategy:
    1. Exact name match (case-insensitive)          → confidence 100
    2. snake_case / camelCase normalised exact match → confidence 95
    3. Rapidfuzz token_sort_ratio fuzzy match        → confidence = ratio score

Table matches below MIN_TABLE_CONFIDENCE are reported as unmatched.
Column matches below MIN_COLUMN_CONFIDENCE are ignored (column skipped).
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz, process

from app.models.match_result import MatchResult
from app.utils.logger import logger

MIN_TABLE_CONFIDENCE: float = 60.0
MIN_COLUMN_CONFIDENCE: float = 50.0


def _normalise(name: str) -> str:
    """Convert camelCase / PascalCase / snake_case to lower-cased tokens joined by space."""
    # Insert space before capital letters
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    # Replace underscores/hyphens with spaces
    s = re.sub(r"[_\-]", " ", s)
    return s.lower().strip()


class MatchingService:
    """
    Matches source (MySQL) tables and columns to target (PostgreSQL) equivalents.
    Supports manual override injection.
    """

    def __init__(self) -> None:
        self._table_overrides: dict[str, str] = {}     # source → target (manual)
        self._column_overrides: dict[str, dict[str, str]] = {}  # table → {src_col: tgt_col}

    # ------------------------------------------------------------------
    # Override registration
    # ------------------------------------------------------------------

    def set_table_override(self, source: str, target: str) -> None:
        """Register a manual table mapping."""
        self._table_overrides[source] = target

    def set_column_override(self, table: str, source_col: str, target_col: str) -> None:
        """Register a manual column mapping for a specific table."""
        self._column_overrides.setdefault(table, {})[source_col] = target_col

    def load_overrides(
        self,
        table_overrides: dict[str, str],
        column_overrides: dict[str, dict[str, str]],
    ) -> None:
        """Bulk-load override maps (e.g. from a saved MigrationConfig)."""
        self._table_overrides.update(table_overrides)
        for tbl, col_map in column_overrides.items():
            self._column_overrides.setdefault(tbl, {}).update(col_map)

    # ------------------------------------------------------------------
    # Table matching
    # ------------------------------------------------------------------

    def match_tables(
        self,
        source_tables: list[str],
        target_tables: list[str],
    ) -> list[MatchResult]:
        """
        Match each source table to the best target table.

        Returns a list of MatchResult objects (one per source table).
        """
        results: list[MatchResult] = []
        target_norm = {_normalise(t): t for t in target_tables}
        target_lower = {t.lower(): t for t in target_tables}

        for src in source_tables:
            # 1. Manual override
            if src in self._table_overrides:
                tgt = self._table_overrides[src]
                results.append(MatchResult(src, tgt, 100.0, is_manual_override=True))
                continue

            # 2. Exact case-insensitive match
            if src.lower() in target_lower:
                tgt = target_lower[src.lower()]
                results.append(MatchResult(src, tgt, 100.0))
                continue

            # 3. Normalised exact match
            src_norm = _normalise(src)
            if src_norm in target_norm:
                tgt = target_norm[src_norm]
                results.append(MatchResult(src, tgt, 95.0))
                continue

            # 4. Fuzzy match
            candidates = list(target_norm.keys())
            if candidates:
                best_norm, score, _ = process.extractOne(
                    src_norm, candidates, scorer=fuzz.token_sort_ratio
                )
                if score >= MIN_TABLE_CONFIDENCE:
                    tgt = target_norm[best_norm]
                    results.append(MatchResult(src, tgt, float(score)))
                    continue

            # No match
            logger.warning(f"No match found for source table '{src}'")
            results.append(MatchResult(src, None, 0.0))

        return results

    # ------------------------------------------------------------------
    # Column matching
    # ------------------------------------------------------------------

    def match_columns(
        self,
        source_columns: list[str],
        target_columns: list[str],
        table_name: str = "",
    ) -> dict[str, str | None]:
        """
        Return a mapping of source_column → target_column (or None if unmatched).

        Columns are matched per-table using the same strategy as tables.
        """
        overrides = self._column_overrides.get(table_name, {})
        target_norm = {_normalise(c): c for c in target_columns}
        target_lower = {c.lower(): c for c in target_columns}
        result: dict[str, str | None] = {}

        for src in source_columns:
            # Manual override
            if src in overrides:
                result[src] = overrides[src]
                continue

            # Exact
            if src.lower() in target_lower:
                result[src] = target_lower[src.lower()]
                continue

            # Normalised exact
            src_norm = _normalise(src)
            if src_norm in target_norm:
                result[src] = target_norm[src_norm]
                continue

            # Fuzzy
            candidates = list(target_norm.keys())
            if candidates:
                best_norm, score, _ = process.extractOne(
                    src_norm, candidates, scorer=fuzz.token_sort_ratio
                )
                if score >= MIN_COLUMN_CONFIDENCE:
                    result[src] = target_norm[best_norm]
                    continue

            result[src] = None  # unmatched — will be skipped during migration

        return result
