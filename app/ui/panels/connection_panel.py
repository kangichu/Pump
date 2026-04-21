"""
ConnectionPanel — side-by-side MySQL and PostgreSQL connection forms
with saved-profile management (encrypted passwords).

Profiles are stored via CredentialsStore in _saved_connections.json.

Signals
-------
mysql_connected(MySQLConnector)
pg_connected(PostgresConnector)
connected(MySQLConnector, PostgresConnector)
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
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
from app.utils.credentials_store import CredentialsStore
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

        self._status_label = QLabel(f"{_ICONS['idle']} Not connected")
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

    def set_config_from_dict(self, d: dict) -> None:
        self._host.setText(d.get("host", "localhost"))
        port = d.get("port", self._port.value())
        self._port.setValue(int(port))
        self._user.setText(d.get("user", ""))
        self._password.setText(d.get("password", ""))
        self._database.setText(d.get("database", ""))
        self._schema.setText(d.get("schema", "public"))

    def to_dict(self) -> dict:
        return {
            "host":     self._host.text().strip(),
            "port":     self._port.value(),
            "user":     self._user.text().strip(),
            "password": self._password.text(),
            "database": self._database.text().strip(),
            "schema":   self._schema.text().strip() or "public",
        }


class ConnectionPanel(QWidget):
    """
    Two _DBForm widgets (MySQL + PostgreSQL) each with its own
    Connect and Test Connection buttons, plus a saved-profile bar.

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
        self._store = CredentialsStore()

        self._mysql_form = _DBForm("MySQL (Source)", 3306)
        self._pg_form = _DBForm("PostgreSQL (Target)", 5432)

        self._mysql_form.connect_clicked.connect(self._on_connect_mysql)
        self._mysql_form.test_clicked.connect(self._on_test_mysql)
        self._pg_form.connect_clicked.connect(self._on_connect_pg)
        self._pg_form.test_clicked.connect(self._on_test_pg)

        # ── Profile bar ───────────────────────────────────────────────
        self._profile_combo = QComboBox()
        self._profile_combo.setPlaceholderText("Select saved profile…")
        self._profile_combo.setMinimumWidth(200)

        self._load_profile_btn  = QPushButton("Load")
        self._save_profile_btn  = QPushButton("Save Connection…")
        self._delete_profile_btn = QPushButton("Delete")

        self._load_profile_btn.setFixedHeight(28)
        self._save_profile_btn.setFixedHeight(28)
        self._delete_profile_btn.setFixedHeight(28)
        self._save_profile_btn.setStyleSheet(
            "QPushButton { background: #0078d4; color: white; } "
            "QPushButton:hover { background: #006abc; }"
        )

        self._load_profile_btn.clicked.connect(self._on_load_profile)
        self._save_profile_btn.clicked.connect(self._on_save_profile)
        self._delete_profile_btn.clicked.connect(self._on_delete_profile)

        profile_bar = QHBoxLayout()
        profile_bar.setContentsMargins(0, 0, 0, 4)
        profile_bar.addWidget(QLabel("Saved connections:"))
        profile_bar.addWidget(self._profile_combo)
        profile_bar.addWidget(self._load_profile_btn)
        profile_bar.addWidget(self._delete_profile_btn)
        profile_bar.addStretch()
        profile_bar.addWidget(self._save_profile_btn)

        # ── Forms row ─────────────────────────────────────────────────
        forms_row = QHBoxLayout()
        forms_row.addWidget(self._mysql_form)
        forms_row.addWidget(self._pg_form)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)
        root.addLayout(profile_bar)
        root.addLayout(forms_row)

        self._refresh_profiles()

    # ------------------------------------------------------------------
    # Profile management
    # ------------------------------------------------------------------

    def _refresh_profiles(self) -> None:
        current = self._profile_combo.currentText()
        self._profile_combo.clear()
        for name in self._store.list_profiles():
            self._profile_combo.addItem(name)
        idx = self._profile_combo.findText(current)
        if idx >= 0:
            self._profile_combo.setCurrentIndex(idx)

    def _on_load_profile(self) -> None:
        name = self._profile_combo.currentText()
        if not name:
            QMessageBox.warning(self, "No Profile", "Select a profile from the dropdown first.")
            return
        result = self._store.load_profile(name)
        if result is None:
            QMessageBox.warning(self, "Not Found", f"Profile '{name}' not found.")
            return
        mysql_d, pg_d = result
        self._mysql_form.set_config_from_dict(mysql_d)
        self._pg_form.set_config_from_dict(pg_d)
        logger.info(f"Loaded connection profile '{name}'.")

    def _on_save_profile(self) -> None:
        default = self._profile_combo.currentText() or ""
        name, ok = QInputDialog.getText(
            self, "Save Connection Profile",
            "Profile name:", text=default
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        self._store.save_profile(name, self._mysql_form.to_dict(), self._pg_form.to_dict())
        self._refresh_profiles()
        idx = self._profile_combo.findText(name)
        if idx >= 0:
            self._profile_combo.setCurrentIndex(idx)
        logger.info(f"Connection profile '{name}' saved (password encrypted).")
        QMessageBox.information(self, "Saved", f"Profile '{name}' saved successfully.")

    def _on_delete_profile(self) -> None:
        name = self._profile_combo.currentText()
        if not name:
            return
        confirm = QMessageBox.question(
            self, "Delete Profile",
            f"Delete profile '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self._store.delete_profile(name)
            self._refresh_profiles()
            logger.info(f"Connection profile '{name}' deleted.")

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

    def load_profile_data(self, mysql: dict, pg: dict) -> None:
        self._mysql_form.set_config_from_dict(mysql)
        self._pg_form.set_config_from_dict(pg)

    def build_config(self) -> tuple[ConnectionConfig, ConnectionConfig]:
        return self._mysql_form.get_config(), self._pg_form.get_config()
