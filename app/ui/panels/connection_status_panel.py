"""
ConnectionStatusPanel — read-only connection status cards.

Shows MySQL and PostgreSQL connection status with an
"Edit Connections" button that opens SingleConnectionDialog popups.

Signals
-------
mysql_connected(MySQLConnector)
pg_connected(PostgresConnector)
connected(MySQLConnector, PostgresConnector)
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.database.mysql_connector import MySQLConnector
from app.database.postgres_connector import PostgresConnector
from app.models.migration_config import ConnectionConfig, MigrationConfig
from app.utils.logger import logger

_CARD_SS = """
QFrame#ConnCard {
    background: #252840;
    border: 1px solid #2e3250;
    border-radius: 8px;
}
"""

_PANEL_SS = """
QWidget#ConnStatusPanel {
    background: #1a1d2e;
}
"""


class _ConnCard(QFrame):
    """Single DB status card."""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ConnCard")
        self.setStyleSheet(_CARD_SS)
        self.setMinimumHeight(130)

        self._title = QLabel(title)
        self._title.setStyleSheet(
            "color: #7080a8; font-size: 11px; font-weight: bold; letter-spacing: 1px;"
        )

        self._icon = QLabel("○")
        self._icon.setStyleSheet("color: #556; font-size: 32px;")
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._detail = QLabel("Not connected")
        self._detail.setStyleSheet("color: #556070; font-size: 11px;")
        self._detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._detail.setWordWrap(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        lay.addWidget(self._title)
        lay.addStretch()
        lay.addWidget(self._icon)
        lay.addWidget(self._detail)
        lay.addStretch()

    def set_connected(self, detail: str) -> None:
        self._icon.setText("●")
        self._icon.setStyleSheet("color: #28a745; font-size: 32px;")
        self._detail.setText(detail)
        self._detail.setStyleSheet("color: #28a745; font-size: 11px;")

    def set_disconnected(self) -> None:
        self._icon.setText("○")
        self._icon.setStyleSheet("color: #556; font-size: 32px;")
        self._detail.setText("Not connected")
        self._detail.setStyleSheet("color: #556070; font-size: 11px;")


class ConnectionStatusPanel(QWidget):
    """
    Shows two status cards (MySQL / PG) and an "Edit Connections" button.

    The actual connection logic lives in SingleConnectionDialog, which
    is opened by MainWindow via the edit_requested signal.

    Signals
    -------
    edit_requested  — user clicked "Edit Connections"
    """

    mysql_connected = Signal(object)      # MySQLConnector
    pg_connected = Signal(object)         # PostgresConnector
    connected = Signal(object, object)    # (MySQLConnector, PostgresConnector)
    edit_mysql_requested = Signal()
    edit_pg_requested = Signal()
    mysql_disconnected = Signal()
    pg_disconnected = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ConnStatusPanel")
        self.setStyleSheet(_PANEL_SS)

        self._mysql_conn: MySQLConnector | None = None
        self._pg_conn: PostgresConnector | None = None
        self._mysql_cfg: ConnectionConfig | None = None
        self._pg_cfg: ConnectionConfig | None = None

        self._mysql_card = _ConnCard("MYSQL  (SOURCE)")
        self._pg_card = _ConnCard("POSTGRESQL  (TARGET)")

        _btn_ss = (
            "QPushButton {{ background: {bg}; color: white; font-weight: bold; "
            "border-radius: 5px; font-size: 13px; }} "
            "QPushButton:hover {{ background: {hov}; }} "
            "QPushButton:disabled {{ background: #2a2d3a; color: #555; }}"
        )

        mysql_btn = QPushButton("✎  Edit MySQL")
        mysql_btn.setFixedHeight(38)
        mysql_btn.setStyleSheet(_btn_ss.format(bg="#0078d4", hov="#006abc"))
        mysql_btn.clicked.connect(self.edit_mysql_requested)

        self._mysql_disc_btn = QPushButton("✕  Disconnect MySQL")
        self._mysql_disc_btn.setFixedHeight(38)
        self._mysql_disc_btn.setStyleSheet(_btn_ss.format(bg="#8b2020", hov="#6e1414"))
        self._mysql_disc_btn.setEnabled(False)
        self._mysql_disc_btn.clicked.connect(self._on_disconnect_mysql)

        pg_btn = QPushButton("✎  Edit PostgreSQL")
        pg_btn.setFixedHeight(38)
        pg_btn.setStyleSheet(_btn_ss.format(bg="#5a3e99", hov="#4a3280"))
        pg_btn.clicked.connect(self.edit_pg_requested)

        self._pg_disc_btn = QPushButton("✕  Disconnect PG")
        self._pg_disc_btn.setFixedHeight(38)
        self._pg_disc_btn.setStyleSheet(_btn_ss.format(bg="#8b2020", hov="#6e1414"))
        self._pg_disc_btn.setEnabled(False)
        self._pg_disc_btn.clicked.connect(self._on_disconnect_pg)

        mysql_row = QHBoxLayout()
        mysql_row.setSpacing(6)
        mysql_row.addWidget(mysql_btn)
        mysql_row.addWidget(self._mysql_disc_btn)

        pg_row = QHBoxLayout()
        pg_row.setSpacing(6)
        pg_row.addWidget(pg_btn)
        pg_row.addWidget(self._pg_disc_btn)

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(16)
        buttons_row.addLayout(mysql_row)
        buttons_row.addLayout(pg_row)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        cards_row.addWidget(self._mysql_card)
        cards_row.addWidget(self._pg_card)

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 60, 40, 40)
        root.setSpacing(20)
        root.addStretch()
        root.addLayout(cards_row)
        root.addLayout(buttons_row)
        root.addStretch()

    # ------------------------------------------------------------------
    # Public API — called by MainWindow after dialog connects
    # ------------------------------------------------------------------

    def set_mysql(self, conn: MySQLConnector, cfg: ConnectionConfig) -> None:
        self._mysql_conn = conn
        self._mysql_cfg = cfg
        self._mysql_card.set_connected(f"{cfg.database}@{cfg.host}:{cfg.port}")
        self._mysql_disc_btn.setEnabled(True)
        self.mysql_connected.emit(conn)
        self._emit_both_if_ready()

    def set_pg(self, conn: PostgresConnector, cfg: ConnectionConfig) -> None:
        self._pg_conn = conn
        self._pg_cfg = cfg
        self._pg_card.set_connected(f"{cfg.database}/{cfg.schema}@{cfg.host}:{cfg.port}")
        self._pg_disc_btn.setEnabled(True)
        self.pg_connected.emit(conn)
        self._emit_both_if_ready()

    def _emit_both_if_ready(self) -> None:
        if self._mysql_conn and self._pg_conn:
            self.connected.emit(self._mysql_conn, self._pg_conn)

    def _on_disconnect_mysql(self) -> None:
        try:
            if self._mysql_conn:
                self._mysql_conn.disconnect()
        except Exception:
            pass
        self._mysql_conn = None
        self._mysql_cfg = None
        self._mysql_card.set_disconnected()
        self._mysql_disc_btn.setEnabled(False)
        self.mysql_disconnected.emit()

    def _on_disconnect_pg(self) -> None:
        try:
            if self._pg_conn:
                self._pg_conn.disconnect()
        except Exception:
            pass
        self._pg_conn = None
        self._pg_cfg = None
        self._pg_card.set_disconnected()
        self._pg_disc_btn.setEnabled(False)
        self.pg_disconnected.emit()

    # ------------------------------------------------------------------
    # Back-compat shim — _on_load_config still calls load_config
    # ------------------------------------------------------------------

    def load_config(self, cfg: MigrationConfig) -> None:
        """Store config so it can be offered as prefill in the edit dialog."""
        self._mysql_cfg = cfg.mysql
        self._pg_cfg = cfg.postgres

    def get_mysql_prefill(self) -> ConnectionConfig | None:
        return self._mysql_cfg

    def get_pg_prefill(self) -> ConnectionConfig | None:
        return self._pg_cfg

    def build_config(self) -> tuple[ConnectionConfig, ConnectionConfig]:
        """Return current connection parameters (for config save)."""
        from app.models.migration_config import ConnectionConfig as CC
        m = self._mysql_cfg or CC()
        p = self._pg_cfg or CC(port=5432)
        return m, p
