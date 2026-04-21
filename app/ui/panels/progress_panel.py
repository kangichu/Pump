"""
ProgressPanel — displays per-table and overall migration progress bars.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QGroupBox,
    QLabel,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class ProgressPanel(QWidget):
    """
    Shows:
    - An overall progress bar (tables completed / total)
    - A scrollable area of per-table progress bars updated in real time
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        # Overall
        overall_group = QGroupBox("Overall Progress")
        self._overall_bar = QProgressBar()
        self._overall_bar.setFormat("%v / %m tables (%p%)")
        self._overall_label = QLabel("Idle")
        overall_layout = QVBoxLayout(overall_group)
        overall_layout.addWidget(self._overall_label)
        overall_layout.addWidget(self._overall_bar)

        # Per-table (scrollable)
        per_table_group = QGroupBox("Per-Table Progress")
        self._per_table_widget = QWidget()
        self._per_table_layout = QVBoxLayout(self._per_table_widget)
        self._per_table_layout.setSpacing(4)
        self._per_table_layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._per_table_widget)
        per_table_inner = QVBoxLayout(per_table_group)
        per_table_inner.addWidget(scroll)

        root = QVBoxLayout(self)
        root.addWidget(overall_group)
        root.addWidget(per_table_group, stretch=1)

        # Internal tracking
        self._table_bars: dict[str, QProgressBar] = {}
        self._total_tables: int = 0
        self._done_tables: int = 0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def reset(self, total_tables: int) -> None:
        """Prepare for a new migration run."""
        self._total_tables = total_tables
        self._done_tables = 0
        self._overall_bar.setRange(0, total_tables)
        self._overall_bar.setValue(0)
        self._overall_label.setText(f"0 / {total_tables} tables")
        self._table_bars.clear()
        # Clear per-table layout
        while self._per_table_layout.count() > 1:  # keep the stretch
            item = self._per_table_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def on_table_start(self, table_name: str, total_rows: int) -> None:
        """Add a progress bar for *table_name*."""
        label = QLabel(f"  {table_name}")
        bar = QProgressBar()
        bar.setRange(0, max(total_rows, 1))
        bar.setValue(0)
        bar.setFormat(f"{table_name}  %v / %m rows (%p%)")

        # Insert before the trailing stretch
        idx = self._per_table_layout.count() - 1
        self._per_table_layout.insertWidget(idx, label)
        self._per_table_layout.insertWidget(idx + 1, bar)
        self._table_bars[table_name] = bar

    def on_batch_done(self, table_name: str, rows_done: int, total_rows: int) -> None:
        """Update a per-table bar."""
        if table_name in self._table_bars:
            bar = self._table_bars[table_name]
            bar.setRange(0, max(total_rows, 1))
            bar.setValue(min(rows_done, total_rows))

    def on_table_done(self, table_name: str, rows_migrated: int, rows_failed: int) -> None:
        """Mark a table as complete and advance the overall bar."""
        if table_name in self._table_bars:
            bar = self._table_bars[table_name]
            bar.setValue(bar.maximum())

        self._done_tables += 1
        self._overall_bar.setValue(self._done_tables)
        self._overall_label.setText(
            f"{self._done_tables} / {self._total_tables} tables"
        )
