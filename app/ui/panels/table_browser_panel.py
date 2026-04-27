"""
TableBrowserPanel — side-by-side table browsers for source and target databases.

Two modes (toggle button at top):
  Preview  — click any table to load a data preview in the InfoPanel on the right.
  Compare  — click one table from Source and one from Target; the right panel shows
             a column-by-column schema diff (name, type, nullable, status).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.mysql_connector import MySQLConnector
from app.database.postgres_connector import PostgresConnector
from app.ui.panels.info_panel import InfoPanel
from app.utils.logger import logger


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _col_display_type(col: dict) -> str:
    """Best human-readable type string from a column metadata dict."""
    return (
        col.get("column_type")          # MySQL full type e.g. "varchar(255)"
        or col.get("udt_name")          # PG internal e.g. "int4"
        or col.get("data_type", "")
    )


# ---------------------------------------------------------------------------
# Single-side table list with search
# ---------------------------------------------------------------------------

class _TableList(QWidget):
    """A labelled, searchable table list for one database."""

    table_clicked = Signal(str)  # table name

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self._all_rows: list[tuple[str, int]] = []

        self._label = QLabel(title)
        self._label.setStyleSheet("font-weight: bold; font-size: 13px; padding: 4px 0;")

        self._count_label = QLabel("")
        self._count_label.setStyleSheet("color: #888; font-size: 11px;")

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search tables…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_filter)

        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["Table", "Rows"])
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.cellClicked.connect(self._on_cell_clicked)

        header_row = QHBoxLayout()
        header_row.addWidget(self._label, stretch=1)
        header_row.addWidget(self._count_label)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)
        root.addLayout(header_row)
        root.addWidget(self._search)
        root.addWidget(self._table)

    def load_tables(self, tables: list[str], row_counts: dict[str, int]) -> None:
        self._all_rows = [(t, row_counts.get(t, 0)) for t in tables]
        self._count_label.setText(f"{len(tables)} tables")
        self._apply_filter()

    def highlight(self, table_name: str | None) -> None:
        """Highlight the row matching *table_name* (or clear all highlights)."""
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            if item is None:
                continue
            is_match = table_name and item.text() == table_name
            bg = QColor("#2e3d5c") if is_match else QColor(0, 0, 0, 0)
            for col in range(self._table.columnCount()):
                cell = self._table.item(row, col)
                if cell:
                    cell.setBackground(bg)

    def _apply_filter(self) -> None:
        q = self._search.text().strip().lower()
        visible = [(n, c) for n, c in self._all_rows if not q or q in n.lower()]
        self._table.blockSignals(True)
        self._table.setRowCount(len(visible))
        for i, (name, count) in enumerate(visible):
            self._table.setItem(i, 0, QTableWidgetItem(name))
            cnt_item = QTableWidgetItem(str(count))
            cnt_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(i, 1, cnt_item)
        self._table.blockSignals(False)

    def _on_cell_clicked(self, row: int, _col: int) -> None:
        item = self._table.item(row, 0)
        if item:
            self.table_clicked.emit(item.text())

    def get_row_count_for(self, table_name: str) -> int:
        for name, count in self._all_rows:
            if name == table_name:
                return count
        return 0


# ---------------------------------------------------------------------------
# Compare panel
# ---------------------------------------------------------------------------

_STATUS_MATCH     = "✓ Match"
_STATUS_TYPE_DIFF = "~ Type diff"
_STATUS_SRC_ONLY  = "← Src only"
_STATUS_TGT_ONLY  = "→ Tgt only"

_ROW_COLORS = {
    _STATUS_MATCH:     (QColor("#1d3a1d"), QColor("#7ecf7e")),
    _STATUS_TYPE_DIFF: (QColor("#3a2e10"), QColor("#ffc84d")),
    _STATUS_SRC_ONLY:  (QColor("#1a2a40"), QColor("#8ab4f8")),
    _STATUS_TGT_ONLY:  (QColor("#1a301a"), QColor("#4caf7a")),
}


class _ComparePanel(QWidget):
    """Column-by-column schema comparison for two tables."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._src_lbl = QLabel("Source: —")
        self._src_lbl.setStyleSheet(
            "font-weight: bold; font-size: 13px; color: #8ab4f8; padding: 4px 8px;"
        )
        self._tgt_lbl = QLabel("Target: —")
        self._tgt_lbl.setStyleSheet(
            "font-weight: bold; font-size: 13px; color: #4caf7a; padding: 4px 8px;"
        )

        self._hint = QLabel("Select one table from Source and one from Target.")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setStyleSheet("color: #556; font-size: 12px; padding: 8px;")

        header_row = QHBoxLayout()
        header_row.addWidget(self._src_lbl, 1)
        header_row.addWidget(self._tgt_lbl, 1)

        # Legend
        legend = QHBoxLayout()
        legend.setSpacing(16)
        legend.addStretch()
        for status, (_, fg) in _ROW_COLORS.items():
            dot = QLabel(f"● {status}")
            dot.setStyleSheet(f"color: {fg.name()}; font-size: 10px;")
            legend.addWidget(dot)
        legend.addStretch()

        self._grid = QTableWidget(0, 5)
        self._grid.setHorizontalHeaderLabels(
            ["Source Column", "Src Type", "Status", "Target Column", "Tgt Type"]
        )
        hdr = self._grid.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._grid.setAlternatingRowColors(False)
        self._grid.verticalHeader().setVisible(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(4)
        root.addLayout(header_row)
        root.addLayout(legend)
        root.addWidget(self._hint)
        root.addWidget(self._grid, stretch=1)

    def compare(
        self,
        src_conn, src_table: str, src_count: int,
        tgt_conn, tgt_table: str, tgt_count: int,
    ) -> None:
        self._src_lbl.setText(f"Source: {src_table}  ({src_count:,} rows)")
        self._tgt_lbl.setText(f"Target: {tgt_table}  ({tgt_count:,} rows)")
        self._hint.hide()

        try:
            src_cols: list[dict] = src_conn.get_columns(src_table) if hasattr(src_conn, "get_columns") else []
        except Exception as exc:
            logger.warning(f"Could not fetch source columns for {src_table}: {exc}")
            src_cols = []
        try:
            tgt_cols: list[dict] = tgt_conn.get_columns(tgt_table) if hasattr(tgt_conn, "get_columns") else []
        except Exception as exc:
            logger.warning(f"Could not fetch target columns for {tgt_table}: {exc}")
            tgt_cols = []

        if not src_cols and not tgt_cols:
            self._hint.setText("Column metadata not available for these connectors.")
            self._hint.show()
            self._grid.setRowCount(0)
            return

        # Build name-keyed maps (preserve original case, match case-insensitively)
        src_map: dict[str, dict] = {c["name"].lower(): c for c in src_cols}
        tgt_map: dict[str, dict] = {c["name"].lower(): c for c in tgt_cols}

        # Ordered union: source order first, then target-only columns
        all_keys = list(dict.fromkeys(list(src_map) + list(tgt_map)))

        self._grid.setRowCount(len(all_keys))
        for row, key in enumerate(all_keys):
            s = src_map.get(key)
            t = tgt_map.get(key)

            src_name  = s["name"]                   if s else ""
            src_type  = _col_display_type(s)        if s else ""
            tgt_name  = t["name"]                   if t else ""
            tgt_type  = _col_display_type(t)        if t else ""

            if s and t:
                src_dt = (s.get("data_type") or "").lower().strip()
                tgt_dt = (t.get("data_type") or "").lower().strip()
                status = _STATUS_MATCH if src_dt == tgt_dt else _STATUS_TYPE_DIFF
            elif s:
                status = _STATUS_SRC_ONLY
            else:
                status = _STATUS_TGT_ONLY

            bg, fg = _ROW_COLORS[status]
            for col, text in enumerate([src_name, src_type, status, tgt_name, tgt_type]):
                item = QTableWidgetItem(text)
                item.setBackground(bg)
                item.setForeground(fg)
                if col == 2:  # status centred
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
                    )
                self._grid.setItem(row, col, item)

    def clear(self) -> None:
        self._src_lbl.setText("Source: —")
        self._tgt_lbl.setText("Target: —")
        self._hint.setText("Select one table from Source and one from Target.")
        self._hint.show()
        self._grid.setRowCount(0)


# ---------------------------------------------------------------------------
# Main panel
# ---------------------------------------------------------------------------

class TableBrowserPanel(QWidget):
    """
    Side-by-side searchable table browsers with an InfoPanel / ComparePanel on the right.

    Usage
    -----
    Call set_source(connector) and/or set_target(connector) once connected.

    Modes
    -----
    Preview  (default) — click any table to load a data preview.
    Compare            — click one source table and one target table; the right
                         pane shows a column-by-column schema diff.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._source_conn = None
        self._target_conn = None

        # Compare-mode state
        self._cmp_src: str | None = None
        self._cmp_tgt: str | None = None
        self._compare_mode = False

        # ── Mode toggle ──────────────────────────────────────────────
        self._btn_preview = QPushButton("Preview")
        self._btn_compare = QPushButton("Compare ↔")
        for btn in (self._btn_preview, self._btn_compare):
            btn.setCheckable(True)
            btn.setFixedHeight(26)
        self._btn_preview.setChecked(True)
        self._btn_preview.setStyleSheet(self._active_style())
        self._btn_compare.setStyleSheet(self._inactive_style())
        self._btn_preview.clicked.connect(lambda: self._set_mode(False))
        self._btn_compare.clicked.connect(lambda: self._set_mode(True))

        self._mode_hint = QLabel("")
        self._mode_hint.setStyleSheet("color: #556; font-size: 11px; padding: 0 8px;")

        mode_bar = QHBoxLayout()
        mode_bar.setContentsMargins(4, 4, 4, 0)
        mode_bar.setSpacing(4)
        mode_bar.addWidget(self._btn_preview)
        mode_bar.addWidget(self._btn_compare)
        mode_bar.addWidget(self._mode_hint, stretch=1)

        # ── Table lists ──────────────────────────────────────────────
        self._source_list = _TableList("Source")
        self._target_list = _TableList("Target")

        self._source_list.table_clicked.connect(self._on_source_clicked)
        self._target_list.table_clicked.connect(self._on_target_clicked)

        lists_splitter = QSplitter(Qt.Orientation.Horizontal)
        lists_splitter.addWidget(self._source_list)
        lists_splitter.addWidget(self._target_list)
        lists_splitter.setStretchFactor(0, 1)
        lists_splitter.setStretchFactor(1, 1)

        # ── Right pane ───────────────────────────────────────────────
        self._info = InfoPanel()
        self._compare_panel = _ComparePanel()

        self._right_stack = QStackedWidget()
        self._right_stack.addWidget(self._info)           # index 0
        self._right_stack.addWidget(self._compare_panel)  # index 1

        # ── Main splitter ────────────────────────────────────────────
        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.addWidget(lists_splitter)
        main_splitter.addWidget(self._right_stack)
        main_splitter.setStretchFactor(0, 2)
        main_splitter.setStretchFactor(1, 3)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(mode_bar)
        root.addWidget(main_splitter, stretch=1)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_source(self, conn) -> None:
        self._source_conn = conn
        try:
            tables = conn.get_tables()
            counts = {t: self._safe_count(conn, t) for t in tables}
            self._source_list.load_tables(tables, counts)
        except Exception as exc:
            logger.error(f"Failed to load source tables for browser: {exc}")

    def set_mysql(self, conn) -> None:  # legacy alias
        self.set_source(conn)

    def set_target(self, conn) -> None:
        self._target_conn = conn
        try:
            tables = conn.get_tables()
            counts = {t: self._safe_count(conn, t) for t in tables}
            self._target_list.load_tables(tables, counts)
        except Exception as exc:
            logger.error(f"Failed to load target tables for browser: {exc}")

    def set_pg(self, conn) -> None:  # legacy alias
        self.set_target(conn)

    # ------------------------------------------------------------------
    # Mode toggle
    # ------------------------------------------------------------------

    def _set_mode(self, compare: bool) -> None:
        self._compare_mode = compare
        self._btn_preview.setChecked(not compare)
        self._btn_compare.setChecked(compare)
        self._btn_preview.setStyleSheet(
            self._active_style() if not compare else self._inactive_style()
        )
        self._btn_compare.setStyleSheet(
            self._active_style() if compare else self._inactive_style()
        )
        if compare:
            self._right_stack.setCurrentIndex(1)
            self._mode_hint.setText(
                "Click a table in Source, then a table in Target to compare schemas."
            )
            # Reset pending selections
            self._cmp_src = None
            self._cmp_tgt = None
            self._source_list.highlight(None)
            self._target_list.highlight(None)
            self._compare_panel.clear()
        else:
            self._right_stack.setCurrentIndex(0)
            self._mode_hint.setText("")
            self._source_list.highlight(None)
            self._target_list.highlight(None)

    # ------------------------------------------------------------------
    # Click handlers
    # ------------------------------------------------------------------

    def _on_source_clicked(self, table: str) -> None:
        if self._compare_mode:
            self._cmp_src = table
            self._source_list.highlight(table)
            self._update_mode_hint()
            self._try_compare()
        else:
            if self._source_conn:
                self._info.load_table(self._source_conn, table, "source")

    def _on_target_clicked(self, table: str) -> None:
        if self._compare_mode:
            self._cmp_tgt = table
            self._target_list.highlight(table)
            self._update_mode_hint()
            self._try_compare()
        else:
            if self._target_conn:
                self._info.load_table(self._target_conn, table, "target")

    def _try_compare(self) -> None:
        if self._cmp_src and self._cmp_tgt and self._source_conn and self._target_conn:
            src_count = self._source_list.get_row_count_for(self._cmp_src)
            tgt_count = self._target_list.get_row_count_for(self._cmp_tgt)
            self._compare_panel.compare(
                self._source_conn, self._cmp_src, src_count,
                self._target_conn, self._cmp_tgt, tgt_count,
            )

    def _update_mode_hint(self) -> None:
        if self._cmp_src and self._cmp_tgt:
            self._mode_hint.setText(
                f"Comparing  {self._cmp_src}  ↔  {self._cmp_tgt}"
            )
        elif self._cmp_src:
            self._mode_hint.setText(
                f"Source: '{self._cmp_src}' selected — now click a Target table."
            )
        elif self._cmp_tgt:
            self._mode_hint.setText(
                f"Target: '{self._cmp_tgt}' selected — now click a Source table."
            )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_count(conn, table: str) -> int:
        try:
            return conn.get_row_count(table)
        except Exception:
            return 0

    @staticmethod
    def _active_style() -> str:
        return (
            "QPushButton { background: #2e3d5c; color: #a8c4f8; border: 1px solid #4a6090;"
            " border-radius: 4px; padding: 2px 12px; font-size: 11px; font-weight: bold; }"
        )

    @staticmethod
    def _inactive_style() -> str:
        return (
            "QPushButton { background: #1e2235; color: #556; border: 1px solid #2a2f48;"
            " border-radius: 4px; padding: 2px 12px; font-size: 11px; }"
            "QPushButton:hover { background: #252840; color: #88a0c8; }"
        )

