"""Result of a table or column matching operation."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MatchResult:
    source_name: str
    target_name: str | None        # None if no match found
    confidence: float              # 0.0 – 100.0
    is_manual_override: bool = False

    def is_matched(self) -> bool:
        return self.target_name is not None

    def __str__(self) -> str:
        if self.target_name:
            return f"{self.source_name} → {self.target_name} ({self.confidence:.1f}%)"
        return f"{self.source_name} → (no match)"
