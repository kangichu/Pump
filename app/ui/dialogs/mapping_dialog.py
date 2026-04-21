"""
MappingDialog — popup dialog for manually overriding table and column mappings.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

COL_SRC = 0
COL_TGT = 1


class MappingDialog(QDialog):
    """
    Displays two QTableWidgets:
    1. Table-level mapping overrides  (source table → target table dropdown)
    2. Column-level mapping overrides (source col → target col dropdown)
       for the currently selected table
    """

    def __init__(
        self,
        source_tables: list[str],
        target_tables: list[str],
        existing_table_overrides: dict[str, str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Manual Table Mapping Overrides")
        self.setMinimumSize(700, 500)

        self._source_tables = source_tables
        self._target_tables = ["(auto)"] + target_tables
        self._overrides: dict[str, str] = dict(existing_table_overrides)

        # Table mapping widget
        group = QGroupBox("Table Overrides  (leave 'auto' to use auto-matching)")
        self._tbl = QTableWidget(len(source_tables), 2)
        self._tbl.setHorizontalHeaderLabels(["Source Table", "Target Table"])
        self._tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._dropdowns: dict[str, QComboBox] = {}

        for i, src in enumerate(source_tables):
            self._tbl.setItem(i, COL_SRC, QTableWidgetItem(src))
            combo = QComboBox()
            combo.addItems(self._target_tables)
            # Pre-select existing override
            if src in existing_table_overrides:
                idx = combo.findText(existing_table_overrides[src])
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            self._tbl.setCellWidget(i, COL_TGT, combo)
            self._dropdowns[src] = combo

        group_layout = QVBoxLayout(group)
        group_layout.addWidget(self._tbl)

        # Buttons
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.addWidget(group)
        root.addWidget(btns)

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    def _accept(self) -> None:
        self._overrides = {}
        for src, combo in self._dropdowns.items():
            selected = combo.currentText()
            if selected != "(auto)":
                self._overrides[src] = selected
        self.accept()

    # ------------------------------------------------------------------
    # Result
    # ------------------------------------------------------------------

    def get_overrides(self) -> dict[str, str]:
        """Return the mapping of source_table → target_table for all manual overrides."""
        return self._overrides
