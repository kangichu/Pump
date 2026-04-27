"""
ConnectionManagerPanel — full connection manager (Page 0 of the main window).

Replaces ConnectionStatusPanel.  Shows a table of all saved connections with
live status indicators.  Toolbar buttons: Add, Edit, Delete, Test Connection.

Signals
-------
connection_updated()   — emitted whenever connections are added / edited / deleted
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from app.utils.connection_registry import ConnectionRegistry
from app.utils.logger import logger

_PANEL_SS = """
QWidget#ConnMgrPanel {
    background: #1a1d2e;
}
QTableWidget {
    background: #1e2235;
    color: #c8cfe8;
    gridline-color: #2a2f48;
    border: 1px solid #2a2f48;
    border-radius: 6px;
    font-size: 12px;
}
QTableWidget::item {
    padding: 6px 10px;
}
QTableWidget::item:selected {
    background: #2e3560;
    color: #ffffff;
}
QHeaderView::section {
    background: #252840;
    color: #7080a8;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
    padding: 6px 10px;
    border: none;
    border-bottom: 1px solid #2a2f48;
}
QPushButton {
    background: #252840;
    color: #c8cfe8;
    border: 1px solid #2e3250;
    border-radius: 5px;
    padding: 5px 14px;
    font-size: 12px;
}
QPushButton:hover {
    background: #2e3560;
    border-color: #4a5280;
}
QPushButton:pressed {
    background: #1a1d2e;
}
QPushButton:disabled {
    color: #445;
    border-color: #252840;
}
"""

_COLS = ["Name", "Type", "Host", "Database", "SSH", "Status", ""]
_COL_NAME    = 0
_COL_TYPE    = 1
_COL_HOST    = 2
_COL_DB      = 3
_COL_SSH     = 4
_COL_STATUS  = 5
_COL_ACTIONS = 6


class ConnectionManagerPanel(QWidget):
    connection_updated = Signal()
    busy_requested = Signal(str)   # message
    busy_done = Signal()

    def __init__(self, registry: ConnectionRegistry, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ConnMgrPanel")
        self.setStyleSheet(_PANEL_SS)
        self._registry = registry

        # --- Toolbar ---
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self._btn_add = QPushButton("＋  Add")
        self._btn_edit = QPushButton("✎  Edit")
        self._btn_delete = QPushButton("✕  Delete")
        self._btn_test = QPushButton("⚡  Test")
        self._btn_connect_all = QPushButton("⚡  Connect All")
        self._btn_connect_all.setStyleSheet(
            "QPushButton { background: #1e3020; color: #e8b84b; border: 1px solid #3a4a28;"
            " border-radius: 5px; padding: 5px 14px; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { background: #263d28; color: #ffd87a; border-color: #5a7038; }"
            "QPushButton:pressed { background: #1a2818; }"
        )

        for btn in (self._btn_add, self._btn_edit, self._btn_delete, self._btn_test):
            toolbar.addWidget(btn)
        toolbar.addWidget(self._btn_connect_all)
        toolbar.addStretch()

        self._lbl_hint = QLabel("Select a connection to edit or test it.")
        self._lbl_hint.setStyleSheet("color: #445570; font-size: 11px;")
        toolbar.addWidget(self._lbl_hint)

        # --- Table ---
        self._table = QTableWidget(0, len(_COLS))
        self._table.setHorizontalHeaderLabels(_COLS)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(40)
        self._table.setAlternatingRowColors(True)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(True)
        hdr.resizeSection(_COL_NAME, 160)
        hdr.resizeSection(_COL_TYPE, 90)
        hdr.resizeSection(_COL_HOST, 160)
        hdr.resizeSection(_COL_DB, 140)
        hdr.resizeSection(_COL_SSH, 50)
        hdr.resizeSection(_COL_STATUS, 110)
        hdr.resizeSection(_COL_ACTIONS, 110)

        # --- Layout ---
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(12)

        title = QLabel("Connections")
        title.setStyleSheet("color: #a0aac8; font-size: 16px; font-weight: bold;")
        lay.addWidget(title)
        lay.addLayout(toolbar)
        lay.addWidget(self._table)

        # --- Signals ---
        self._btn_add.clicked.connect(self._on_add)
        self._btn_edit.clicked.connect(self._on_edit)
        self._btn_delete.clicked.connect(self._on_delete)
        self._btn_test.clicked.connect(self._on_test)
        self._btn_connect_all.clicked.connect(self._on_connect_all)
        self._table.itemSelectionChanged.connect(self._update_button_states)
        self._table.doubleClicked.connect(self._on_edit)

        self._update_button_states()
        self.refresh()

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        """Reload all connections from the registry."""
        self._table.setRowCount(0)
        for conn in self._registry.get_all_connections():
            row = self._table.rowCount()
            self._table.insertRow(row)

            items = [
                conn.name,
                conn.db_type.upper(),
                conn.host,
                conn.database,
                "✔" if conn.ssh.enabled else "—",
            ]
            for col, text in enumerate(items):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._table.setItem(row, col, item)

            # Status column (connected / disconnected)
            self._set_status_cell(row, conn.name)
            # Per-row connect/disconnect button
            self._set_action_cell(row, conn.name)

        self._update_button_states()

    def _set_status_cell(self, row: int, name: str) -> None:
        if self._registry.is_connected(name):
            item = QTableWidgetItem("● Connected")
            item.setForeground(Qt.GlobalColor.green)
        else:
            item = QTableWidgetItem("○ —")
            item.setForeground(Qt.GlobalColor.darkGray)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self._table.setItem(row, _COL_STATUS, item)

    def _set_action_cell(self, row: int, name: str) -> None:
        connected = self._registry.is_connected(name)
        btn = QPushButton("Disconnect" if connected else "Connect")
        btn.setFlat(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton { background: transparent; border: none;"
            " color: #4caf7a; font-size: 12px; font-weight: bold; padding: 0 8px; }"
            "QPushButton:hover { color: #7ee8a2; }"
            if connected else
            "QPushButton { background: transparent; border: none;"
            " color: #e8b84b; font-size: 12px; font-weight: bold; padding: 0 8px; }"
            "QPushButton:hover { color: #ffd87a; }"
        )
        btn.clicked.connect(lambda _=False, n=name: self._on_toggle_connect(n))
        container = QWidget()
        hl = QHBoxLayout(container)
        hl.setContentsMargins(4, 0, 4, 0)
        hl.addWidget(btn)
        self._table.setCellWidget(row, _COL_ACTIONS, container)

    # ------------------------------------------------------------------
    # Toolbar actions
    # ------------------------------------------------------------------

    def _on_add(self) -> None:
        from app.ui.dialogs.connection_dialog import ConnectionDialog
        dlg = ConnectionDialog(registry=self._registry, parent=self)
        if dlg.exec():
            self.refresh()
            self.connection_updated.emit()

    def _on_edit(self) -> None:
        name = self._selected_name()
        if not name:
            return
        conn = self._registry.get_connection(name)
        if conn is None:
            return
        from app.ui.dialogs.connection_dialog import ConnectionDialog
        dlg = ConnectionDialog(registry=self._registry, connection=conn, parent=self)
        if dlg.exec():
            self.refresh()
            self.connection_updated.emit()

    def _on_delete(self) -> None:
        name = self._selected_name()
        if not name:
            return
        reply = QMessageBox.question(
            self,
            "Delete Connection",
            f"Delete connection '{name}'?\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                self._registry.delete_connection(name)
            except Exception as exc:
                QMessageBox.warning(self, "Delete Failed", str(exc))
                return
            self.refresh()
            self.connection_updated.emit()

    def _on_connect_all(self) -> None:
        errors = []
        connected = 0
        self.busy_requested.emit("Connecting all…")
        try:
            for conn in self._registry.get_all_connections():
                if self._registry.is_connected(conn.name):
                    continue
                try:
                    self._registry.connect(conn.name)
                    connected += 1
                except Exception as exc:
                    errors.append(f"'{conn.name}': {exc}")
        finally:
            self.busy_done.emit()
        self.refresh()
        self.connection_updated.emit()
        if errors:
            QMessageBox.warning(
                self, "Connect All — Errors",
                f"{connected} connected.\n\nFailed:\n" + "\n".join(errors),
            )

    def _on_toggle_connect(self, name: str) -> None:
        if self._registry.is_connected(name):
            self.busy_requested.emit(f"Disconnecting '{name}'…")
            try:
                self._registry.disconnect(name)
                logger.info(f"Disconnected '{name}'.")
            except Exception as exc:
                QMessageBox.warning(self, "Disconnect Failed", str(exc))
            finally:
                self.busy_done.emit()
        else:
            self.busy_requested.emit(f"Connecting '{name}'…")
            try:
                self._registry.connect(name)
                logger.info(f"Connected '{name}'.")
            except Exception as exc:
                logger.error(f"Connect '{name}' failed: {exc}")
                QMessageBox.critical(self, "Connection Failed", str(exc))
            finally:
                self.busy_done.emit()
        self.refresh()
        self.connection_updated.emit()

    def _on_test(self) -> None:
        name = self._selected_name()
        if not name:
            return
        try:
            connector = self._registry.connect(name)
            tables = connector.get_tables()
            QMessageBox.information(
                self,
                "Test Successful",
                f"Connected to '{name}' — {len(tables)} table(s) visible.",
            )
        except Exception as exc:
            logger.error(f"Test connection '{name}' failed: {exc}")
            QMessageBox.critical(self, "Connection Failed", str(exc))
        finally:
            # Disconnect after test; user will re-connect via "Activate" button
            try:
                self._registry.disconnect(name)
            except Exception:
                pass
        self.refresh()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _selected_name(self) -> str | None:
        row = self._table.currentRow()
        if row < 0:
            return None
        item = self._table.item(row, _COL_NAME)
        return item.text() if item else None

    def _update_button_states(self) -> None:
        has_sel = self._table.currentRow() >= 0
        self._btn_edit.setEnabled(has_sel)
        self._btn_delete.setEnabled(has_sel)
        self._btn_test.setEnabled(has_sel)
