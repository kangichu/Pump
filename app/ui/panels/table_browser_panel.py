"""
TableBrowserPanel — side-by-side table browsers for MySQL and PostgreSQL.

Click any table in either list to load a data preview in the InfoPanel
on the right.  Each table list has a live search box.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSplitter,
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


# ---------------------------------------------------------------------------
# Main panel
# ---------------------------------------------------------------------------

class TableBrowserPanel(QWidget):
    """
    Side-by-side searchable table browsers with an InfoPanel on the right.

    Layout: [MySQL list | PG list] (left, 2/5) | InfoPanel (right, 3/5)

    Usage
    -----
    Call set_mysql(connector) and/or set_pg(connector) once connected.
    Clicking any table loads up to 200 rows in the InfoPanel.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._mysql_conn: MySQLConnector | None = None
        self._pg_conn: PostgresConnector | None = None

        self._mysql_list = _TableList("MySQL (Source)")
        self._pg_list = _TableList("PostgreSQL (Target)")
        self._info = InfoPanel()

        self._mysql_list.table_clicked.connect(self._load_mysql)
        self._pg_list.table_clicked.connect(self._load_pg)

        lists_splitter = QSplitter(Qt.Orientation.Horizontal)
        lists_splitter.addWidget(self._mysql_list)
        lists_splitter.addWidget(self._pg_list)
        lists_splitter.setStretchFactor(0, 1)
        lists_splitter.setStretchFactor(1, 1)

        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.addWidget(lists_splitter)
        main_splitter.addWidget(self._info)
        main_splitter.setStretchFactor(0, 2)
        main_splitter.setStretchFactor(1, 3)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(main_splitter)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_mysql(self, conn: MySQLConnector) -> None:
        self._mysql_conn = conn
        try:
            tables = conn.get_tables()
            counts = {t: self._safe_count(conn, t) for t in tables}
            self._mysql_list.load_tables(tables, counts)
        except Exception as exc:
            logger.error(f"Failed to load MySQL tables for browser: {exc}")

    def set_pg(self, conn: PostgresConnector) -> None:
        self._pg_conn = conn
        try:
            tables = conn.get_tables()
            counts = {t: self._safe_count(conn, t) for t in tables}
            self._pg_list.load_tables(tables, counts)
        except Exception as exc:
            logger.error(f"Failed to load PostgreSQL tables for browser: {exc}")

    @staticmethod
    def _safe_count(conn, table: str) -> int:
        try:
            return conn.get_row_count(table)
        except Exception:
            return 0

    def _load_mysql(self, table: str) -> None:
        if self._mysql_conn:
            self._info.load_table(self._mysql_conn, table, "MySQL")

    def _load_pg(self, table: str) -> None:
        if self._pg_conn:
            self._info.load_table(self._pg_conn, table, "PostgreSQL")
