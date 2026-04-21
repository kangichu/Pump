"""
Abstract base class for database connectors.
All connector implementations must adhere to this interface.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseConnector(ABC):
    """Defines the contract every database connector must fulfil."""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @abstractmethod
    def connect(self) -> None:
        """Open a connection to the database."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close the connection and free resources."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if an active connection exists."""

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    @abstractmethod
    def get_tables(self) -> list[str]:
        """Return all table names in the target schema/database."""

    @abstractmethod
    def get_row_count(self, table: str) -> int:
        """Return the approximate or exact row count for *table*."""

    @abstractmethod
    def get_columns(self, table: str) -> list[dict[str, Any]]:
        """
        Return column metadata for *table*.

        Each dict contains at minimum:
            name        str
            data_type   str
            is_nullable bool
            default     Any | None
            extra       str   (e.g. 'auto_increment' in MySQL)
        """

    @abstractmethod
    def get_foreign_keys(self, table: str) -> list[dict[str, Any]]:
        """
        Return foreign-key relationships where *table* is the child.

        Each dict contains:
            constraint_name     str
            column_name         str
            referenced_table    str
            referenced_column   str
        """

    # ------------------------------------------------------------------
    # Data access
    # ------------------------------------------------------------------

    @abstractmethod
    def fetch_rows(self, table: str, offset: int, limit: int) -> list[tuple]:
        """Fetch *limit* rows from *table* starting at *offset*."""

    @abstractmethod
    def get_column_names(self, table: str) -> list[str]:
        """Return an ordered list of column names for *table*."""
