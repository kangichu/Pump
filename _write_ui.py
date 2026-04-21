"""
Temporary helper — writes the redesigned UI panel files.
Run once then delete.
"""
import pathlib, textwrap

ROOT = pathlib.Path(__file__).parent

# ─────────────────────────────────────────────────────────────────────────────
# connection_panel.py
# ─────────────────────────────────────────────────────────────────────────────
CONNECTION_PANEL = '''\
"""
ConnectionPanel — side-by-side MySQL and PostgreSQL connection forms.

Each database has its own Connect and Test Connection buttons with a
live status indicator. Both DBs can be connected independently.

Signals
-------
mysql_connected(MySQLConnector)
    Emitted when MySQL connects successfully.
pg_connected(PostgresConnector)
    Emitted when PostgreSQL connects successfully.
connected(MySQLConnector, PostgresConnector)
    Emitted when BOTH databases are connected (in the same session).
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.database.mysql_connector import MySQLConnector
from app.database.postgres_connector import PostgresConnector
from app.models.migration_config import ConnectionConfig, MigrationConfig
from app.utils.logger import logger

_STYLES = {
    "idle":       "color: #888888;",
    "connecting": "color: #f0a500; font-weight: bold;",
    "connected":  "color: #28a745; font-weight: bold;",
    "error":      "color: #dc3545; font-weight: bold;",
}
_ICONS = {
    "idle":       "o",
    "connecting": "~",
    "connected":  "●",
    "error":      "x",
}


class _DBForm(QGroupBox):
    """Connection form for one database with its own Connect / Test buttons."""

    connect_clicked = Signal()
    test_clicked = Signal()

    def __init__(self, title: str, default_port: int, parent=None) -> None:
        super().__init__(title, parent)

        self._host = QLineEdit("localhost")
        self._port = QSpinBox()
        self._port.setRange(1, 65535)
        self._port.setValue(default_port)
        self._user = QLineEdit()
        self._password = QLineEdit()
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._database = QLineEdit()
        self._schema = QLineEdit("public")

        form = QFormLayout()
        form.addRow("Host:", self._host)
        form.addRow("Port:", self._port)
        form.addRow("User:", self._user)
        form.addRow("Password:", self._password)
        form.addRow("Database:", self._database)
        form.addRow("Schema:", self._schema)

        self._status_label = QLabel(f"{_ICONS[\'idle\']} Not connected")
        self._status_label.setStyleSheet(_STYLES["idle"])

        self._connect_btn = QPushButton("Connect")
        self._connect_btn.setFixedHeight(30)
        self._connect_btn.clicked.connect(self.connect_clicked)

        self._test_btn = QPushButton("Test Connection")
        self._test_btn.setFixedHeight(30)
        self._test_btn.clicked.connect(self.test_clicked)

        btn_row = QHBoxLayout()
        btn_row.addWidget(self._connect_btn)
        btn_row.addWidget(self._test_btn)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(self._status_label)
        root.addLayout(btn_row)

    def set_status(self, state: str, message: str = "") -> None:
        icon = _ICONS.get(state, "o")
        display = f"{icon} {message}" if message else icon
        self._status_label.setText(display)
        self._status_label.setStyleSheet(_STYLES.get(state, ""))
        busy = state == "connecting"
        self._connect_btn.setEnabled(not busy)
        self._test_btn.setEnabled(not busy)

    def get_config(self) -> ConnectionConfig:
        return ConnectionConfig(
            host=self._host.text().strip(),
            port=self._port.value(),
            user=self._user.text().strip(),
            password=self._password.text(),
            database=self._database.text().strip(),
            schema=self._schema.text().strip() or "public",
        )

    def set_config(self, cfg: ConnectionConfig) -> None:
        self._host.setText(cfg.host)
        self._port.setValue(cfg.port)
        self._user.setText(cfg.user)
        self._password.setText(cfg.password)
        self._database.setText(cfg.database)
        self._schema.setText(cfg.schema)


class ConnectionPanel(QWidget):
    """
    Two _DBForm widgets (MySQL + PostgreSQL) each with its own
    Connect and Test Connection buttons.

    Signals
    -------
    mysql_connected(MySQLConnector)
    pg_connected(PostgresConnector)
    connected(MySQLConnector, PostgresConnector)   -- both connected
    """

    mysql_connected = Signal(object)
    pg_connected = Signal(object)
    connected = Signal(object, object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._mysql_conn: MySQLConnector | None = None
        self._pg_conn: PostgresConnector | None = None

        self._mysql_form = _DBForm("MySQL (Source)", 3306)
        self._pg_form = _DBForm("PostgreSQL (Target)", 5432)

        self._mysql_form.connect_clicked.connect(self._on_connect_mysql)
        self._mysql_form.test_clicked.connect(self._on_test_mysql)
        self._pg_form.connect_clicked.connect(self._on_connect_pg)
        self._pg_form.test_clicked.connect(self._on_test_pg)

        forms_row = QHBoxLayout()
        forms_row.addWidget(self._mysql_form)
        forms_row.addWidget(self._pg_form)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(forms_row)

    def _on_connect_mysql(self) -> None:
        cfg = self._mysql_form.get_config()
        if not cfg.user or not cfg.database:
            QMessageBox.warning(self, "Missing Fields", "MySQL: User and Database are required.")
            return
        self._mysql_form.set_status("connecting", "Connecting...")
        try:
            if self._mysql_conn:
                try:
                    self._mysql_conn.disconnect()
                except Exception:
                    pass
            conn = MySQLConnector(cfg.host, cfg.port, cfg.user, cfg.password, cfg.database)
            conn.connect()
            self._mysql_conn = conn
            self._mysql_form.set_status("connected", f"Connected -- {cfg.database}")
            logger.info(f"MySQL connected: {cfg.database}@{cfg.host}:{cfg.port}")
            self.mysql_connected.emit(conn)
            self._emit_both_if_ready()
        except Exception as exc:
            self._mysql_form.set_status("error", str(exc)[:80])
            logger.error(f"MySQL connect error: {exc}")
            QMessageBox.critical(self, "MySQL Connection Error", str(exc))

    def _on_test_mysql(self) -> None:
        cfg = self._mysql_form.get_config()
        if not cfg.user or not cfg.database:
            QMessageBox.warning(self, "Missing Fields", "MySQL: User and Database are required.")
            return
        self._mysql_form.set_status("connecting", "Testing...")
        try:
            tmp = MySQLConnector(cfg.host, cfg.port, cfg.user, cfg.password, cfg.database)
            tmp.connect()
            tmp.disconnect()
            self._mysql_form.set_status("idle", "Test passed")
            QMessageBox.information(self, "MySQL Test", "Connection test successful.")
        except Exception as exc:
            self._mysql_form.set_status("error", str(exc)[:80])
            QMessageBox.critical(self, "MySQL Test Failed", str(exc))

    def _on_connect_pg(self) -> None:
        cfg = self._pg_form.get_config()
        if not cfg.user or not cfg.database:
            QMessageBox.warning(self, "Missing Fields", "PostgreSQL: User and Database are required.")
            return
        self._pg_form.set_status("connecting", "Connecting...")
        try:
            if self._pg_conn:
                try:
                    self._pg_conn.disconnect()
                except Exception:
                    pass
            conn = PostgresConnector(
                cfg.host, cfg.port, cfg.user, cfg.password, cfg.database, schema=cfg.schema
            )
            conn.connect()
            self._pg_conn = conn
            self._pg_form.set_status("connected", f"Connected -- {cfg.database}/{cfg.schema}")
            logger.info(f"PostgreSQL connected: {cfg.database}/{cfg.schema}@{cfg.host}:{cfg.port}")
            self.pg_connected.emit(conn)
            self._emit_both_if_ready()
        except Exception as exc:
            self._pg_form.set_status("error", str(exc)[:80])
            logger.error(f"PostgreSQL connect error: {exc}")
            QMessageBox.critical(self, "PostgreSQL Connection Error", str(exc))

    def _on_test_pg(self) -> None:
        cfg = self._pg_form.get_config()
        if not cfg.user or not cfg.database:
            QMessageBox.warning(self, "Missing Fields", "PostgreSQL: User and Database are required.")
            return
        self._pg_form.set_status("connecting", "Testing...")
        try:
            tmp = PostgresConnector(
                cfg.host, cfg.port, cfg.user, cfg.password, cfg.database, schema=cfg.schema
            )
            tmp.connect()
            tmp.disconnect()
            self._pg_form.set_status("idle", "Test passed")
            QMessageBox.information(self, "PostgreSQL Test", "Connection test successful.")
        except Exception as exc:
            self._pg_form.set_status("error", str(exc)[:80])
            QMessageBox.critical(self, "PostgreSQL Test Failed", str(exc))

    def _emit_both_if_ready(self) -> None:
        if self._mysql_conn and self._pg_conn:
            self.connected.emit(self._mysql_conn, self._pg_conn)

    def load_config(self, cfg: MigrationConfig) -> None:
        self._mysql_form.set_config(cfg.mysql)
        self._pg_form.set_config(cfg.postgres)

    def build_config(self) -> tuple[ConnectionConfig, ConnectionConfig]:
        return self._mysql_form.get_config(), self._pg_form.get_config()
'''

# ─────────────────────────────────────────────────────────────────────────────
# table_browser_panel.py  (new file)
# ─────────────────────────────────────────────────────────────────────────────
TABLE_BROWSER_PANEL = '''\
"""
TableBrowserPanel — side-by-side table browsers for MySQL and PostgreSQL.

Click any table in either list to load a data preview (first 200 rows)
in the panel below.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal, QThread, QObject
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.mysql_connector import MySQLConnector
from app.database.postgres_connector import PostgresConnector
from app.utils.logger import logger

_PREVIEW_LIMIT = 200


# ---------------------------------------------------------------------------
# Background fetch worker
# ---------------------------------------------------------------------------

class _FetchWorker(QObject):
    done = Signal(list, list)   # columns, rows

    def __init__(self, connector, table: str, is_pg: bool) -> None:
        super().__init__()
        self._connector = connector
        self._table = table
        self._is_pg = is_pg

    def run(self) -> None:
        try:
            cols = self._connector.get_column_names(self._table)
            rows_raw = self._connector.fetch_rows(self._table, 0, _PREVIEW_LIMIT)
            if rows_raw and isinstance(rows_raw[0], dict):
                rows = [[str(r.get(c, "")) for c in cols] for r in rows_raw]
            else:
                rows = [[str(v) for v in r] for r in rows_raw]
            self.done.emit(cols, rows)
        except Exception as exc:
            logger.error(f"Data fetch error for {self._table}: {exc}")
            self.done.emit([], [])


# ---------------------------------------------------------------------------
# Single-side table list widget
# ---------------------------------------------------------------------------

class _TableList(QWidget):
    """A labelled table list for one database."""

    table_clicked = Signal(str)   # table name

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)

        self._label = QLabel(title)
        self._label.setStyleSheet("font-weight: bold; font-size: 13px; padding: 4px 0;")

        self._count_label = QLabel("")
        self._count_label.setStyleSheet("color: #888; font-size: 11px;")

        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["Table", "Rows"])
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.cellClicked.connect(self._on_cell_clicked)

        header_row = QHBoxLayout()
        header_row.addWidget(self._label)
        header_row.addStretch()
        header_row.addWidget(self._count_label)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addLayout(header_row)
        root.addWidget(self._table)

    def load_tables(self, tables: list[str], row_counts: dict[str, int]) -> None:
        self._table.setRowCount(len(tables))
        for i, name in enumerate(tables):
            name_item = QTableWidgetItem(name)
            self._table.setItem(i, 0, name_item)
            cnt = row_counts.get(name, "")
            cnt_item = QTableWidgetItem(str(cnt) if cnt != "" else "")
            cnt_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(i, 1, cnt_item)
        self._count_label.setText(f"{len(tables)} tables")

    def _on_cell_clicked(self, row: int, _col: int) -> None:
        item = self._table.item(row, 0)
        if item:
            self.table_clicked.emit(item.text())


# ---------------------------------------------------------------------------
# Data preview widget
# ---------------------------------------------------------------------------

class _DataPreview(QWidget):
    """Shows a sample of rows from the selected table."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._label = QLabel("Select a table to preview data")
        self._label.setStyleSheet("color: #888; padding: 4px 0;")

        self._grid = QTableWidget(0, 0)
        self._grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._grid.setAlternatingRowColors(True)
        self._grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._grid.horizontalHeader().setStretchLastSection(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self._label)
        root.addWidget(self._grid)

    def set_loading(self, table: str) -> None:
        self._label.setText(f"Loading {table}...")
        self._grid.setRowCount(0)
        self._grid.setColumnCount(0)

    def populate(self, table: str, db_label: str, cols: list[str], rows: list[list]) -> None:
        self._label.setText(
            f"{db_label}  ·  {table}  ·  {len(rows)} row(s) shown"
            + (f"  (first {_PREVIEW_LIMIT})" if len(rows) == _PREVIEW_LIMIT else "")
        )
        self._grid.blockSignals(True)
        self._grid.setColumnCount(len(cols))
        self._grid.setHorizontalHeaderLabels(cols)
        self._grid.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            for c_idx, val in enumerate(row):
                item = QTableWidgetItem(val)
                self._grid.setItem(r_idx, c_idx, item)
        self._grid.blockSignals(False)

    def clear(self) -> None:
        self._label.setText("Select a table to preview data")
        self._grid.setRowCount(0)
        self._grid.setColumnCount(0)


# ---------------------------------------------------------------------------
# Main panel
# ---------------------------------------------------------------------------

class TableBrowserPanel(QWidget):
    """
    Side-by-side table browsers with a shared data preview at the bottom.

    Usage
    -----
    Call set_mysql(connector) and/or set_pg(connector) once connected.
    Clicking any table loads up to 200 rows in the preview area.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._mysql_conn: MySQLConnector | None = None
        self._pg_conn: PostgresConnector | None = None
        self._fetch_thread: QThread | None = None
        self._fetch_worker: _FetchWorker | None = None

        self._mysql_list = _TableList("MySQL (Source)")
        self._pg_list = _TableList("PostgreSQL (Target)")
        self._preview = _DataPreview()

        self._mysql_list.table_clicked.connect(lambda t: self._load_preview(t, "mysql"))
        self._pg_list.table_clicked.connect(lambda t: self._load_preview(t, "pg"))

        lists_splitter = QSplitter(Qt.Orientation.Horizontal)
        lists_splitter.addWidget(self._mysql_list)
        lists_splitter.addWidget(self._pg_list)
        lists_splitter.setStretchFactor(0, 1)
        lists_splitter.setStretchFactor(1, 1)

        v_splitter = QSplitter(Qt.Orientation.Vertical)
        v_splitter.addWidget(lists_splitter)
        v_splitter.addWidget(self._preview)
        v_splitter.setStretchFactor(0, 2)
        v_splitter.setStretchFactor(1, 3)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(v_splitter)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_mysql(self, conn: MySQLConnector) -> None:
        self._mysql_conn = conn
        try:
            tables = conn.get_tables()
            counts: dict[str, int] = {}
            for t in tables:
                try:
                    counts[t] = conn.get_row_count(t)
                except Exception:
                    counts[t] = 0
            self._mysql_list.load_tables(tables, counts)
        except Exception as exc:
            logger.error(f"Failed to load MySQL tables for browser: {exc}")

    def set_pg(self, conn: PostgresConnector) -> None:
        self._pg_conn = conn
        try:
            tables = conn.get_tables()
            counts: dict[str, int] = {}
            for t in tables:
                try:
                    counts[t] = conn.get_row_count(t)
                except Exception:
                    counts[t] = 0
            self._pg_list.load_tables(tables, counts)
        except Exception as exc:
            logger.error(f"Failed to load PostgreSQL tables for browser: {exc}")

    # ------------------------------------------------------------------
    # Preview loading
    # ------------------------------------------------------------------

    def _load_preview(self, table: str, db: str) -> None:
        connector = self._mysql_conn if db == "mysql" else self._pg_conn
        if connector is None:
            return

        db_label = "MySQL" if db == "mysql" else "PostgreSQL"
        self._preview.set_loading(table)

        # Cancel previous fetch
        if self._fetch_thread and self._fetch_thread.isRunning():
            self._fetch_thread.quit()
            self._fetch_thread.wait(500)

        self._fetch_thread = QThread()
        self._fetch_worker = _FetchWorker(connector, table, is_pg=(db == "pg"))
        self._fetch_worker.moveToThread(self._fetch_thread)

        self._fetch_thread.started.connect(self._fetch_worker.run)
        self._fetch_worker.done.connect(
            lambda cols, rows: self._preview.populate(table, db_label, cols, rows)
        )
        self._fetch_worker.done.connect(self._fetch_thread.quit)

        self._fetch_thread.start()
'''

# ─────────────────────────────────────────────────────────────────────────────
# Write files
# ─────────────────────────────────────────────────────────────────────────────
(ROOT / "app/ui/panels/connection_panel.py").write_text(CONNECTION_PANEL, encoding="utf-8")
print("Written: connection_panel.py")

# table_browser_panel.py is maintained directly (not generated here)

# ─────────────────────────────────────────────────────────────────────────────
# info_panel.py  (new file)
# ─────────────────────────────────────────────────────────────────────────────
INFO_PANEL = '''\
"""
InfoPanel — dual-mode right-side panel.

MODE_DATA: QTableWidget showing up to 200 rows from the clicked table.
MODE_LOG : Dark QPlainTextEdit showing operation output / log messages.

The panel auto-switches to log mode when ERROR/WARNING messages arrive
and back to data mode the next time load_table() is called.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

_PREVIEW_LIMIT = 200

_LEVEL_COLORS: dict[str, str] = {
    "DEBUG":    "#888888",
    "INFO":     "#cccccc",
    "WARNING":  "#ffa94d",
    "ERROR":    "#ff6b6b",
    "CRITICAL": "#ff0000",
}


class DataFetchWorker(QObject):
    done = Signal(list, list)  # columns, rows

    def __init__(self, connector, table: str) -> None:
        super().__init__()
        self._connector = connector
        self._table = table

    def run(self) -> None:
        try:
            cols = self._connector.get_column_names(self._table)
            rows_raw = self._connector.fetch_rows(self._table, 0, _PREVIEW_LIMIT)
            if rows_raw and isinstance(rows_raw[0], dict):
                rows = [[str(r.get(c, "")) for c in cols] for r in rows_raw]
            else:
                rows = [[str(v) for v in r] for r in rows_raw]
            self.done.emit(cols, rows)
        except Exception as exc:
            from app.utils.logger import logger
            logger.error(f"Data fetch error for {self._table}: {exc}")
            self.done.emit([], [])


class InfoPanel(QWidget):
    """Dual-mode panel: data grid or log terminal."""

    MODE_DATA = 0
    MODE_LOG  = 1

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._fetch_thread: QThread | None = None
        self._fetch_worker: DataFetchWorker | None = None

        self._header = QLabel("Select a table to preview data")
        self._header.setStyleSheet("color: #777; font-size: 11px; padding: 2px 4px;")

        clear_btn = QPushButton("Clear")
        clear_btn.setFixedHeight(22)
        clear_btn.setFlat(True)
        clear_btn.clicked.connect(self._clear_log)

        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.addWidget(self._header, stretch=1)
        hdr_row.addWidget(clear_btn)

        # -- Data grid --
        self._grid = QTableWidget(0, 0)
        self._grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._grid.setAlternatingRowColors(True)
        self._grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._grid.horizontalHeader().setStretchLastSection(True)

        # -- Log terminal --
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._log.setMaximumBlockCount(2000)
        self._log.setStyleSheet(
            "QPlainTextEdit { background:#1e1e1e; color:#cccccc;"
            " font-family:Consolas,Menlo,monospace; font-size:11px; border:none; }"
        )

        self._stack = QStackedWidget()
        self._stack.addWidget(self._grid)   # index 0
        self._stack.addWidget(self._log)    # index 1

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)
        root.addLayout(hdr_row)
        root.addWidget(self._stack, stretch=1)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_table(self, connector, table: str, db_label: str) -> None:
        """Fetch and display table data in the background."""
        self._header.setText(f"Loading {db_label} \u00b7 {table} \u2026")
        self._stack.setCurrentIndex(self.MODE_DATA)
        if self._fetch_thread and self._fetch_thread.isRunning():
            self._fetch_thread.quit()
            self._fetch_thread.wait(300)
        self._fetch_thread = QThread()
        self._fetch_worker = DataFetchWorker(connector, table)
        self._fetch_worker.moveToThread(self._fetch_thread)
        self._fetch_thread.started.connect(self._fetch_worker.run)
        self._fetch_worker.done.connect(
            lambda cols, rows: self._show_data(db_label, table, cols, rows)
        )
        self._fetch_worker.done.connect(self._fetch_thread.quit)
        self._fetch_thread.start()

    def set_log_mode(self, title: str = "Output") -> None:
        """Switch to the log terminal and clear it, ready for operation output."""
        self._header.setText(title)
        self._log.clear()
        self._stack.setCurrentIndex(self.MODE_LOG)

    @Slot(str, str)
    def append_log(self, level: str, message: str) -> None:
        """Append a coloured log line.  ERROR/WARNING auto-switch to log mode."""
        lvl = level.upper()
        if lvl in ("ERROR", "WARNING", "CRITICAL"):
            if self._stack.currentIndex() != self.MODE_LOG:
                self._stack.setCurrentIndex(self.MODE_LOG)
                self._header.setText("Errors / Warnings")
        color = _LEVEL_COLORS.get(lvl, "#cccccc")
        cursor = self._log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor.setCharFormat(fmt)
        cursor.insertText(f"[{level}] {message}\\n")
        self._log.setTextCursor(cursor)
        self._log.ensureCursorVisible()

    def connect_logger(self, app_logger) -> None:
        """Connect the application logger signal to append_log."""
        sig = getattr(app_logger, "log_signal", None)
        if sig is not None:
            sig.connect(self.append_log)

    def clear(self) -> None:
        """Reset to data mode with empty grid."""
        self._header.setText("Select a table to preview data")
        self._grid.setRowCount(0)
        self._grid.setColumnCount(0)
        self._log.clear()
        self._stack.setCurrentIndex(self.MODE_DATA)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _show_data(self, db_label: str, table: str, cols: list, rows: list) -> None:
        suffix = f"  (first {_PREVIEW_LIMIT})" if len(rows) == _PREVIEW_LIMIT else ""
        self._header.setText(f"{db_label} \u00b7 {table} \u00b7 {len(rows)} rows{suffix}")
        self._grid.blockSignals(True)
        self._grid.setColumnCount(len(cols))
        self._grid.setHorizontalHeaderLabels(cols)
        self._grid.setRowCount(len(rows))
        for r_i, row in enumerate(rows):
            for c_i, val in enumerate(row):
                self._grid.setItem(r_i, c_i, QTableWidgetItem(str(val)))
        self._grid.blockSignals(False)
        self._stack.setCurrentIndex(self.MODE_DATA)

    def _clear_log(self) -> None:
        self._log.clear()
'''

(ROOT / "app/ui/panels/info_panel.py").write_text(INFO_PANEL, encoding="utf-8")
print("Written: info_panel.py")

print("Done.")
