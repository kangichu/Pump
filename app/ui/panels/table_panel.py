"""
TablePanel — displays tables with checkboxes, row counts, match status,
and dependency layer.

Signals
-------
selection_changed(list[str])   — list of currently selected source table names
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.match_result import MatchResult

# Column indices
COL_CHECK = 0
COL_NAME = 1
COL_ROWS = 2
COL_MATCH = 3
COL_CONFIDENCE = 4
COL_LAYER = 5

HEADERS = ["", "Table", "Rows", "Match", "Confidence", "Layer"]


class TablePanel(QWidget):
    """
    Table list panel with:
    - Checkbox per row
    - Row counts
    - Match status and confidence
    - Dependency layer
    - "Show only tables with data" toggle
    """

    selection_changed = Signal(list)
    table_clicked = Signal(str)          # emitted when a row is clicked (table name)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._all_rows: list[dict] = []   # internal cache

        # Toolbar
        self._filter_cb = QCheckBox("Show only tables with data")
        self._filter_cb.setChecked(True)
        self._filter_cb.toggled.connect(self._apply_filter)

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("Search tables…")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.textChanged.connect(self._apply_filter)

        self._select_all_btn = QPushButton("Select All")
        self._select_all_btn.clicked.connect(self._select_all)
        self._deselect_all_btn = QPushButton("Deselect All")
        self._deselect_all_btn.clicked.connect(self._deselect_all)

        toolbar = QHBoxLayout()
        toolbar.addWidget(self._filter_cb)
        toolbar.addStretch()
        toolbar.addWidget(self._select_all_btn)
        toolbar.addWidget(self._deselect_all_btn)

        # Table widget
        self._table = QTableWidget(0, len(HEADERS))
        self._table.setHorizontalHeaderLabels(HEADERS)
        self._table.horizontalHeader().setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(COL_MATCH, QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        self._table.cellClicked.connect(self._on_row_clicked)

        root = QVBoxLayout(self)
        root.addLayout(toolbar)
        root.addWidget(self._search_edit)
        root.addWidget(self._table)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def populate(
        self,
        tables: list[str],
        row_counts: dict[str, int],
        match_results: list[MatchResult] | None = None,
        layer_map: dict[str, int] | None = None,
    ) -> None:
        """Fill the table list.  Call after connecting and optionally matching."""
        match_map: dict[str, MatchResult] = {}
        if match_results:
            match_map = {r.source_name: r for r in match_results}

        self._all_rows = [
            {
                "name": t,
                "rows": row_counts.get(t, 0),
                "match": match_map.get(t),
                "layer": (layer_map or {}).get(t, -1),
                "selected": True,
            }
            for t in tables
        ]
        self._apply_filter()

    def update_match(self, match_results: list[MatchResult]) -> None:
        """Refresh match columns after auto-match runs."""
        match_map = {r.source_name: r for r in match_results}
        for row_data in self._all_rows:
            row_data["match"] = match_map.get(row_data["name"])
        self._apply_filter()

    def update_layers(self, layer_map: dict[str, int]) -> None:
        """Refresh layer column after dependency analysis."""
        for row_data in self._all_rows:
            row_data["layer"] = layer_map.get(row_data["name"], -1)
        self._apply_filter()

    def get_selected_tables(self) -> list[str]:
        """Return the names of all ticked tables."""
        return [r["name"] for r in self._all_rows if r["selected"]]

    def get_unmatched_tables(self) -> list[str]:
        """Return names of tables that have no match (for bulk migration generation)."""
        result = []
        for r in self._all_rows:
            match: MatchResult | None = r.get("match")
            if match is None or not match.is_matched():
                result.append(r["name"])
        return result

    def set_selected_tables(self, tables: list[str]) -> None:
        """Check exactly the given tables, uncheck all others."""
        table_set = set(tables)
        for row_data in self._all_rows:
            row_data["selected"] = row_data["name"] in table_set
        self._apply_filter()
        self.selection_changed.emit(self.get_selected_tables())

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _apply_filter(self) -> None:
        """Re-render visible rows respecting the data filter and search text."""
        show_only_data = self._filter_cb.isChecked()
        q = self._search_edit.text().strip().lower()
        visible = [
            r for r in self._all_rows
            if (not show_only_data or r["rows"] > 0)
            and (not q or q in r["name"].lower())
        ]
        # Once dependency layers are known, sort by layer then name so parent
        # tables appear above their children — mirroring the FK relationship
        # hierarchy. Tables not yet analysed (layer -1) stay at the bottom.
        if any(r["layer"] >= 0 for r in visible):
            visible = sorted(
                visible,
                key=lambda r: (r["layer"] if r["layer"] >= 0 else float("inf"), r["name"]),
            )
        self._render(visible)

    def _render(self, rows: list[dict]) -> None:
        self._table.blockSignals(True)
        self._table.setRowCount(len(rows))

        for i, row_data in enumerate(rows):
            # Checkbox
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(
                Qt.CheckState.Checked if row_data["selected"] else Qt.CheckState.Unchecked
            )
            chk.setData(Qt.ItemDataRole.UserRole, row_data["name"])
            self._table.setItem(i, COL_CHECK, chk)

            # Name
            self._table.setItem(i, COL_NAME, QTableWidgetItem(row_data["name"]))

            # Rows
            rows_item = QTableWidgetItem(str(row_data["rows"]))
            rows_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(i, COL_ROWS, rows_item)

            # Match
            match: MatchResult | None = row_data.get("match")
            if match and match.is_matched():
                match_text = match.target_name or ""
                override_flag = " [M]" if match.is_manual_override else ""
                self._table.setItem(i, COL_MATCH, QTableWidgetItem(match_text + override_flag))
                conf_item = QTableWidgetItem(f"{match.confidence:.1f}%")
            else:
                self._table.setItem(i, COL_MATCH, QTableWidgetItem("—"))
                conf_item = QTableWidgetItem("—")
            conf_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(i, COL_CONFIDENCE, conf_item)

            # Layer
            layer = row_data.get("layer", -1)
            layer_text = str(layer) if layer >= 0 else "—"
            layer_item = QTableWidgetItem(layer_text)
            layer_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(i, COL_LAYER, layer_item)

        self._table.blockSignals(False)

    def _on_row_clicked(self, row: int, col: int) -> None:
        """Emit table_clicked with the name of the row's source table.
        Checkbox column clicks are intentionally ignored — the user is toggling
        selection, not navigating to a table preview."""
        if col == COL_CHECK:
            return
        item = self._table.item(row, COL_NAME)
        if item:
            self.table_clicked.emit(item.text())

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != COL_CHECK:
            return
        table_name: str = item.data(Qt.ItemDataRole.UserRole)
        checked = item.checkState() == Qt.CheckState.Checked
        for row_data in self._all_rows:
            if row_data["name"] == table_name:
                row_data["selected"] = checked
                break
        self.selection_changed.emit(self.get_selected_tables())

    def _select_all(self) -> None:
        for row_data in self._all_rows:
            row_data["selected"] = True
        self._apply_filter()
        self.selection_changed.emit(self.get_selected_tables())

    def _deselect_all(self) -> None:
        for row_data in self._all_rows:
            row_data["selected"] = False
        self._apply_filter()
        self.selection_changed.emit(self.get_selected_tables())

    def navigate_to(self, table_name: str) -> None:
        """Highlight and scroll to the row with the given table name."""
        for row_idx in range(self._table.rowCount()):
            item = self._table.item(row_idx, COL_NAME)
            if item and item.text() == table_name:
                self._table.selectRow(row_idx)
                self._table.scrollToItem(item)
                return
