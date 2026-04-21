"""Table-level metadata dataclass."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.models.column_info import ColumnInfo


@dataclass
class TableInfo:
    name: str
    row_count: int = 0
    columns: list[ColumnInfo] = field(default_factory=list)
    foreign_keys: list[dict] = field(default_factory=list)   # raw FK dicts from connector
    dependency_layer: int = -1   # assigned by DependencyService
    is_selected: bool = True

    def has_data(self) -> bool:
        return self.row_count > 0
