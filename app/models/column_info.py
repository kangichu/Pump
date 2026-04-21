"""Column-level metadata dataclass."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ColumnInfo:
    name: str
    data_type: str               # raw DB type string
    column_type: str = ""        # full type declaration, e.g. "tinyint(1)"
    is_nullable: bool = True
    default: Any = None
    extra: str = ""              # e.g. "auto_increment"
    max_length: int | None = None
    numeric_precision: int | None = None
    numeric_scale: int | None = None
    sequence_name: str | None = None   # PostgreSQL sequence, if any

    def is_auto_increment(self) -> bool:
        return "auto_increment" in self.extra.lower()

    def is_boolean_tinyint(self) -> bool:
        return self.column_type.lower().startswith("tinyint(1)")
