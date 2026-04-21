"""
InfoPanel — triple-mode right-side panel.

MODE_DATA      (0): QTableWidget showing up to 200 rows from the clicked table.
MODE_LOG       (1): Dark QPlainTextEdit showing operation output / log messages.
MODE_RELATIONS (2): Scrollable FK relationship inspector — shows which tables
                    this table references (outgoing FKs) and which tables
                    reference this table (incoming FKs), each as clickable nav links.

The panel auto-switches to log mode when ERROR/WARNING messages arrive and back
to data mode the next time load_table() is called.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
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


# ---------------------------------------------------------------------------
# Background workers
# ---------------------------------------------------------------------------

class DataFetchWorker(QObject):
    done = Signal(list, list)  # columns, rows

    def __init__(self, connector, table: str) -> None:
        super().__init__()
        self._connector = connector
        self._table = table

    def run(self) -> None:
        conn = self._connector.fork() if hasattr(self._connector, "fork") else self._connector
        try:
            cols = conn.get_column_names(self._table)
            rows_raw = conn.fetch_rows(self._table, 0, _PREVIEW_LIMIT)
            if rows_raw and isinstance(rows_raw[0], dict):
                rows = [[str(r.get(c, "")) for c in cols] for r in rows_raw]
            else:
                rows = [[str(v) for v in r] for r in rows_raw]
            self.done.emit(cols, rows)
        except Exception as exc:
            from app.utils.logger import logger
            logger.error(f"Data fetch error for {self._table}: {exc}")
            self.done.emit([], [])
        finally:
            if conn is not self._connector:
                try:
                    conn.disconnect()
                except Exception:
                    pass


class RelationsFetchWorker(QObject):
    """Fetches outgoing and incoming FK relationships for a table."""
    done = Signal(list, list)  # outgoing_fks, incoming_fks

    def __init__(self, connector, table: str) -> None:
        super().__init__()
        self._connector = connector
        self._table = table

    def run(self) -> None:
        # Get a thread-safe connector — fork if available, fall back to original
        conn = self._connector
        _forked = False
        if hasattr(self._connector, "fork"):
            try:
                conn = self._connector.fork()
                _forked = True
            except Exception as exc:
                from app.utils.logger import logger
                logger.warning(f"Fork failed for relations fetch ({self._table}), sharing connector: {exc}")

        outgoing: list[dict] = []
        incoming: list[dict] = []
        try:
            if hasattr(conn, "get_foreign_keys"):
                outgoing = conn.get_foreign_keys(self._table) or []
        except Exception as exc:
            from app.utils.logger import logger
            logger.warning(f"FK fetch error for {self._table}: {exc}")
        try:
            if hasattr(conn, "get_referencing_tables"):
                incoming = conn.get_referencing_tables(self._table) or []
        except Exception as exc:
            from app.utils.logger import logger
            logger.warning(f"Referencing tables fetch error for {self._table}: {exc}")
        finally:
            if _forked:
                try:
                    conn.disconnect()
                except Exception:
                    pass
        self.done.emit(outgoing, incoming)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _section_label(text: str, color: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(
        f"color: {color}; font-size: 11px; font-weight: bold;"
        " padding: 6px 4px 2px 4px; background: transparent;"
    )
    return lbl


def _dim_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet("color: #555; font-size: 11px; padding: 2px 8px; background: transparent;")
    return lbl


def _nav_button(label: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(label)
    btn.setFlat(True)
    btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    btn.setStyleSheet(
        "QPushButton { text-align: left; padding: 4px 8px; color: #9ab0d8;"
        " background: transparent; border: none; font-size: 11px; }"
        "QPushButton:hover { color: #d0e4ff; background: #1e2438; border-radius: 3px; }"
    )
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


def _separator() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setStyleSheet("color: #2a2d40; margin: 2px 0;")
    return line


# ---------------------------------------------------------------------------
# RelationsWidget
# ---------------------------------------------------------------------------

class RelationsWidget(QWidget):
    """Scrollable widget showing outgoing + incoming FK links as clickable buttons."""

    table_navigate = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._table_name: str = ""

        self._inner = QWidget()
        self._layout = QVBoxLayout(self._inner)
        self._layout.setContentsMargins(4, 4, 4, 12)
        self._layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._inner)
        scroll.setStyleSheet("QScrollArea { border: none; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    def set_table(self, table: str) -> None:
        """Store which table the next relations result belongs to."""
        self._table_name = table

    @Slot(list, list)
    def on_relations_ready(self, outgoing: list, incoming: list) -> None:
        """Slot called (on the main thread via Qt queued connection) when FK data is ready."""
        self.populate(self._table_name, outgoing, incoming)

    def populate(self, table: str, outgoing: list[dict], incoming: list[dict]) -> None:
        """Clear and rebuild the relations layout for *table*."""
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # ── Outgoing FKs (this table → other tables) ────────────────
        self._layout.addWidget(_section_label("⬆  This table references", "#4caf7d"))
        self._layout.addWidget(_separator())

        if outgoing:
            for fk in outgoing:
                ref_table = fk.get("referenced_table", "?")
                col       = fk.get("column_name", "?")
                ref_col   = fk.get("referenced_column", "?")
                label     = f"→  {ref_table}   ({col} → {ref_col})"
                btn = _nav_button(label, f"Navigate to {ref_table}")
                btn.clicked.connect(
                    lambda _=False, t=ref_table: self.table_navigate.emit(t)
                )
                self._layout.addWidget(btn)
        else:
            self._layout.addWidget(_dim_label("None"))

        # spacer between sections
        spacer = QWidget()
        spacer.setFixedHeight(8)
        self._layout.addWidget(spacer)

        # ── Incoming FKs (other tables → this table) ─────────────────
        self._layout.addWidget(_section_label("⬇  Tables that reference this", "#e6a020"))
        self._layout.addWidget(_separator())

        if incoming:
            for fk in incoming:
                src_table = fk.get("referencing_table", "?")
                col       = fk.get("column_name", "?")
                ref_col   = fk.get("referenced_column", "?")
                label     = f"←  {src_table}   ({col} → {ref_col})"
                btn = _nav_button(label, f"Navigate to {src_table}")
                btn.clicked.connect(
                    lambda _=False, t=src_table: self.table_navigate.emit(t)
                )
                self._layout.addWidget(btn)
        else:
            self._layout.addWidget(_dim_label("None"))

        self._layout.addStretch()


# ---------------------------------------------------------------------------
# InfoPanel
# ---------------------------------------------------------------------------

class InfoPanel(QWidget):
    """Triple-mode panel: data grid, log terminal, or FK relationship view."""

    MODE_DATA      = 0
    MODE_LOG       = 1
    MODE_RELATIONS = 2

    table_navigate = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._current_table: str = ""
        self._current_connector = None
        self._fetch_thread: QThread | None = None
        self._fetch_worker: DataFetchWorker | None = None
        self._rel_thread: QThread | None = None
        self._rel_worker: RelationsFetchWorker | None = None

        # ── Header row ──────────────────────────────────────────────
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

        # ── Mode toggle buttons ──────────────────────────────────────
        _toggle_style = (
            "QPushButton { padding: 0 10px; border: 1px solid #333; border-radius: 3px;"
            " background: #1a1d2e; color: #888; font-size: 11px; }"
            "QPushButton:checked { background: #2a3550; color: #d0e0ff; border-color: #4a6090; }"
            "QPushButton:hover:!checked { background: #1e2438; color: #aaa; }"
        )

        self._data_btn = QPushButton("📊 Data")
        self._data_btn.setCheckable(True)
        self._data_btn.setChecked(True)
        self._data_btn.setFixedHeight(24)
        self._data_btn.setStyleSheet(_toggle_style)

        self._rel_btn = QPushButton("🔗 Relationships")
        self._rel_btn.setCheckable(True)
        self._rel_btn.setFixedHeight(24)
        self._rel_btn.setStyleSheet(_toggle_style)

        self._toggle_group = QButtonGroup(self)
        self._toggle_group.setExclusive(True)
        self._toggle_group.addButton(self._data_btn, 0)
        self._toggle_group.addButton(self._rel_btn,  1)
        # Connect each button individually (idClicked can be unreliable in some PySide6 builds)
        self._data_btn.clicked.connect(lambda: self._on_toggle(0))
        self._rel_btn.clicked.connect(lambda: self._on_toggle(1))

        self._toggle_row = QWidget()
        toggle_layout = QHBoxLayout(self._toggle_row)
        toggle_layout.setContentsMargins(0, 2, 0, 2)
        toggle_layout.setSpacing(4)
        toggle_layout.addWidget(self._data_btn)
        toggle_layout.addWidget(self._rel_btn)
        toggle_layout.addStretch()
        self._toggle_row.setVisible(False)

        # ── Data grid ───────────────────────────────────────────────
        self._grid = QTableWidget(0, 0)
        self._grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._grid.setAlternatingRowColors(True)
        self._grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._grid.horizontalHeader().setStretchLastSection(True)

        # ── Log terminal ─────────────────────────────────────────────
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._log.setMaximumBlockCount(2000)
        self._log.setStyleSheet(
            "QPlainTextEdit { background:#1e1e1e; color:#cccccc;"
            " font-family:Consolas,Menlo,monospace; font-size:11px; border:none; }"
        )

        # ── Relations view ───────────────────────────────────────────
        self._relations = RelationsWidget()
        self._relations.table_navigate.connect(self.table_navigate)

        # ── Stacked widget ───────────────────────────────────────────
        self._stack = QStackedWidget()
        self._stack.addWidget(self._grid)       # index 0 = MODE_DATA
        self._stack.addWidget(self._log)        # index 1 = MODE_LOG
        self._stack.addWidget(self._relations)  # index 2 = MODE_RELATIONS

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)
        root.addLayout(hdr_row)
        root.addWidget(self._toggle_row)
        root.addWidget(self._stack, stretch=1)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_table(self, connector, table: str, db_label: str) -> None:
        """Fetch and display table data; also load FK relationships in background."""
        self._current_table = table
        self._current_connector = connector

        self._header.setText(f"Loading {db_label} · {table} …")
        self._toggle_row.setVisible(True)
        self._data_btn.setChecked(True)
        self._stack.setCurrentIndex(self.MODE_DATA)

        # Data fetch
        if self._fetch_thread is not None:
            if self._fetch_thread.isRunning():
                # Disconnect old worker's signal so stale results don't update
                # the panel after we've moved on to a different table.
                try:
                    self._fetch_worker.done.disconnect()
                except RuntimeError:
                    pass
                self._fetch_thread.quit()
                self._fetch_thread.wait()  # must fully stop before C++ object is released
            self._fetch_thread.deleteLater()
            self._fetch_thread = None
        self._fetch_thread = QThread()
        self._fetch_worker = DataFetchWorker(connector, table)
        self._fetch_worker.moveToThread(self._fetch_thread)
        self._fetch_thread.started.connect(self._fetch_worker.run)
        self._fetch_worker.done.connect(
            lambda cols, rows: self._show_data(db_label, table, cols, rows)
        )
        self._fetch_worker.done.connect(self._fetch_thread.quit)
        self._fetch_thread.start()

        # Relations fetch (parallel)
        if self._rel_thread is not None:
            if self._rel_thread.isRunning():
                try:
                    self._rel_worker.done.disconnect()
                except RuntimeError:
                    pass
                self._rel_thread.quit()
                self._rel_thread.wait()
            self._rel_thread.deleteLater()
            self._rel_thread = None
        self._relations.set_table(table)
        self._rel_thread = QThread()
        self._rel_worker = RelationsFetchWorker(connector, table)
        self._rel_worker.moveToThread(self._rel_thread)
        self._rel_thread.started.connect(self._rel_worker.run)
        # Connect to a proper @Slot on a QObject so Qt uses a queued (main-thread) connection
        self._rel_worker.done.connect(self._relations.on_relations_ready)
        self._rel_worker.done.connect(self._rel_thread.quit)
        self._rel_thread.start()

    def set_log_mode(self, title: str = "Output") -> None:
        """Switch to the log terminal and clear it, ready for operation output."""
        self._header.setText(title)
        self._log.clear()
        self._toggle_row.setVisible(False)
        self._stack.setCurrentIndex(self.MODE_LOG)

    @Slot(str, str)
    def append_log(self, level: str, message: str) -> None:
        """Append a coloured log line. ERROR/WARNING auto-switch to log mode."""
        lvl = level.upper()
        if lvl in ("ERROR", "WARNING", "CRITICAL"):
            if self._stack.currentIndex() != self.MODE_LOG:
                self._toggle_row.setVisible(False)
                self._stack.setCurrentIndex(self.MODE_LOG)
                self._header.setText("Errors / Warnings")
        color = _LEVEL_COLORS.get(lvl, "#cccccc")
        cursor = self._log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor.setCharFormat(fmt)
        cursor.insertText(f"[{level}] {message}\n")
        self._log.setTextCursor(cursor)
        self._log.ensureCursorVisible()

    def connect_logger(self, app_logger) -> None:
        """Connect the application logger signal to append_log."""
        sig = getattr(app_logger, "log_signal", None)
        if sig is not None:
            sig.connect(self.append_log)

    def clear(self) -> None:
        """Reset to data mode with empty grid."""
        self._current_table = ""
        self._current_connector = None
        self._header.setText("Select a table to preview data")
        self._grid.setRowCount(0)
        self._grid.setColumnCount(0)
        self._log.clear()
        self._toggle_row.setVisible(False)
        self._stack.setCurrentIndex(self.MODE_DATA)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _on_toggle(self, btn_id: int) -> None:
        if btn_id == 0:
            self._stack.setCurrentIndex(self.MODE_DATA)
        else:
            self._stack.setCurrentIndex(self.MODE_RELATIONS)

    def _show_data(self, db_label: str, table: str, cols: list, rows: list) -> None:
        suffix = f"  (first {_PREVIEW_LIMIT})" if len(rows) == _PREVIEW_LIMIT else ""
        self._header.setText(f"{db_label} · {table} · {len(rows)} rows{suffix}")
        self._grid.blockSignals(True)
        self._grid.setColumnCount(len(cols))
        self._grid.setHorizontalHeaderLabels(cols)
        self._grid.setRowCount(len(rows))
        for r_i, row in enumerate(rows):
            for c_i, val in enumerate(row):
                self._grid.setItem(r_i, c_i, QTableWidgetItem(str(val)))
        self._grid.blockSignals(False)
        # Only update view if not in log mode
        if self._stack.currentIndex() != self.MODE_LOG:
            self._stack.setCurrentIndex(self.MODE_DATA)
            self._data_btn.setChecked(True)

    def _clear_log(self) -> None:
        self._log.clear()

