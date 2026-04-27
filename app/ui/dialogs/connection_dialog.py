"""
SingleConnectionDialog — popup for connecting to one database (MySQL or PostgreSQL).

Flow (MySQL)
------------
1. Enter credentials → Click "Connect"
2. Available databases populate the dropdown automatically.
3. Select a database.
4. "Save & Close" to name/save a profile and close, or "Done" to close without saving.

Flow (PostgreSQL)
-----------------
1. Enter credentials + type a database name manually → Click "Connect"
2. Available schemas populate the dropdown automatically.
3. Select a schema → "Save & Close" or "Done" to finish.

Profile Load at the top pre-fills the form from a saved profile.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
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
from app.models.migration_config import ConnectionConfig
from app.utils.credentials_store import CredentialsStore
from app.utils.logger import logger

_DARK = """
QDialog {
    background: #1e2130;
    color: #c8d0e0;
}
QGroupBox {
    border: 1px solid #2e3250;
    border-radius: 6px;
    margin-top: 8px;
    color: #8899bb;
    font-weight: bold;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QLineEdit, QSpinBox, QComboBox {
    background: #252840;
    border: 1px solid #3a3f60;
    border-radius: 4px;
    color: #d4dff8;
    padding: 3px 6px;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #4e9eff;
}
QPushButton {
    background: #2e3250;
    color: #c8d0e0;
    border: 1px solid #3a3f60;
    border-radius: 4px;
    padding: 4px 14px;
}
QPushButton:hover { background: #383d60; }
QPushButton:disabled { color: #555; border-color: #2a2d3a; }
QLabel { color: #9aa0b4; }
"""

_BTN_BLUE = (
    "QPushButton { background: #0078d4; color: white; border: none; "
    "border-radius: 4px; font-weight: bold; padding: 5px 18px; } "
    "QPushButton:hover { background: #006abc; } "
    "QPushButton:disabled { background: #1e3050; color: #445; border: none; }"
)
_BTN_GREEN = (
    "QPushButton { background: #1a7a3c; color: white; border: none; "
    "border-radius: 4px; font-weight: bold; padding: 5px 18px; } "
    "QPushButton:hover { background: #165e2e; } "
    "QPushButton:disabled { background: #182a20; color: #445; border: none; }"
)


class SingleConnectionDialog(QDialog):
    """
    Modal popup to connect to ONE database (MySQL or PostgreSQL).

    Parameters
    ----------
    db_type : "mysql" | "pg"
    prefill : ConnectionConfig, optional  — pre-fills fields
    parent  : QWidget, optional
    """

    def __init__(
        self,
        db_type: str,
        prefill: ConnectionConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db_type = db_type.lower()
        self._connector = None
        self._store = CredentialsStore()

        title = "Connect to MySQL" if self._db_type == "mysql" else "Connect to PostgreSQL"
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        self.setStyleSheet(_DARK)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        self._build_ui(prefill)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self, prefill: ConnectionConfig | None) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(16, 16, 16, 16)

        # ── Saved Profiles (load only) ────────────────────────────────
        prof_box = QGroupBox("Saved Profiles")
        pb = QHBoxLayout(prof_box)
        self._profile_combo = QComboBox()
        self._profile_combo.setPlaceholderText("Select profile…")
        self._profile_combo.setMinimumWidth(180)
        self._load_btn = QPushButton("Load")
        self._load_btn.clicked.connect(self._on_load_profile)
        pb.addWidget(self._profile_combo, stretch=1)
        pb.addWidget(self._load_btn)
        root.addWidget(prof_box)
        self._refresh_profiles()

        # ── Credentials form ──────────────────────────────────────────
        creds_box = QGroupBox("Connection Details")
        form = QFormLayout(creds_box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(8)

        self._host = QLineEdit("localhost")
        default_port = 3306 if self._db_type == "mysql" else 5432
        self._port = QSpinBox()
        self._port.setRange(1, 65535)
        self._port.setValue(default_port)
        self._user = QLineEdit()
        self._password = QLineEdit()
        self._password.setEchoMode(QLineEdit.EchoMode.Password)

        form.addRow("Host:", self._host)
        form.addRow("Port:", self._port)
        form.addRow("User:", self._user)
        form.addRow("Password:", self._password)
        root.addWidget(creds_box)

        # ── Database / Schema pickers ─────────────────────────────────
        picker_box = QGroupBox("Database  &  Schema")
        pf = QFormLayout(picker_box)
        pf.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        pf.setSpacing(8)

        if self._db_type == "mysql":
            # Populated automatically after Connect
            self._db_combo = QComboBox()
            self._db_combo.setEnabled(False)
            self._db_combo.setPlaceholderText("— click Connect to fetch —")
            pf.addRow("Database:", self._db_combo)
        else:
            # PG: DB entered manually; schemas fetched after Connect
            self._db_edit = QLineEdit("postgres")
            pf.addRow("Database:", self._db_edit)
            self._schema_combo = QComboBox()
            self._schema_combo.setEnabled(False)
            self._schema_combo.setPlaceholderText("— click Connect to fetch —")
            pf.addRow("Schema:", self._schema_combo)

        root.addWidget(picker_box)

        # ── Status ────────────────────────────────────────────────────
        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet("color: #888; font-size: 11px;")
        root.addWidget(self._status_lbl)

        # ── Buttons ───────────────────────────────────────────────────
        self._connect_btn = QPushButton("→  Connect")
        self._connect_btn.setStyleSheet(_BTN_BLUE)
        self._connect_btn.setFixedHeight(34)
        self._connect_btn.clicked.connect(self._on_connect)

        self._done_btn = QPushButton("Done")
        self._done_btn.setFixedHeight(34)
        self._done_btn.setEnabled(False)
        self._done_btn.clicked.connect(self.accept)

        self._save_close_btn = QPushButton("✔  Save & Close")
        self._save_close_btn.setStyleSheet(_BTN_GREEN)
        self._save_close_btn.setFixedHeight(34)
        self._save_close_btn.setEnabled(False)
        self._save_close_btn.clicked.connect(self._on_save_and_close)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setFixedHeight(34)
        cancel_btn.clicked.connect(self.reject)

        btn_row = QHBoxLayout()
        btn_row.addWidget(cancel_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._connect_btn)
        btn_row.addWidget(self._done_btn)
        btn_row.addWidget(self._save_close_btn)
        root.addLayout(btn_row)

        # Apply prefill
        if prefill:
            self._apply_prefill(prefill)

        # Enable Done/Save when selection changes
        if self._db_type == "mysql":
            self._db_combo.currentTextChanged.connect(self._update_accept_buttons)
        else:
            self._schema_combo.currentTextChanged.connect(self._update_accept_buttons)

    def _apply_prefill(self, cfg: ConnectionConfig) -> None:
        self._host.setText(cfg.host)
        self._port.setValue(cfg.port)
        self._user.setText(cfg.user)
        self._password.setText(cfg.password)
        if self._db_type == "mysql":
            if cfg.database:
                self._db_combo.addItem(cfg.database)
                self._db_combo.setCurrentText(cfg.database)
                self._db_combo.setEnabled(True)
        else:
            if cfg.database:
                self._db_edit.setText(cfg.database)
            if cfg.schema:
                self._schema_combo.addItem(cfg.schema)
                self._schema_combo.setCurrentText(cfg.schema)
                self._schema_combo.setEnabled(True)

    def _update_accept_buttons(self, _text: str = "") -> None:
        """Enable Done and Save & Close once connected and a DB/schema is selected."""
        if not self._connector:
            return
        if self._db_type == "mysql":
            ready = bool(self._db_combo.currentText().strip())
        else:
            ready = bool(self._schema_combo.currentText().strip())
        self._done_btn.setEnabled(ready)
        self._save_close_btn.setEnabled(ready)

    # ------------------------------------------------------------------
    # Profile management
    # ------------------------------------------------------------------

    def _refresh_profiles(self) -> None:
        self._profile_combo.clear()
        for name in self._store.list_profiles():
            self._profile_combo.addItem(name)

    def _on_load_profile(self) -> None:
        name = self._profile_combo.currentText()
        if not name:
            return
        result = self._store.load_profile(name)
        if result is None:
            return
        mysql_d, pg_d = result
        d = mysql_d if self._db_type == "mysql" else pg_d
        self._host.setText(d.get("host", "localhost"))
        self._port.setValue(int(d.get("port", 3306 if self._db_type == "mysql" else 5432)))
        self._user.setText(d.get("user", ""))
        self._password.setText(d.get("password", ""))
        if self._db_type == "mysql":
            db = d.get("database", "")
            if db:
                if self._db_combo.findText(db) < 0:
                    self._db_combo.addItem(db)
                self._db_combo.setCurrentText(db)
                self._db_combo.setEnabled(True)
        else:
            self._db_edit.setText(d.get("database", "postgres"))
            schema = d.get("schema", "public")
            if schema:
                if self._schema_combo.findText(schema) < 0:
                    self._schema_combo.addItem(schema)
                self._schema_combo.setCurrentText(schema)
                self._schema_combo.setEnabled(True)

        # Mark as ready-to-connect so Done/Save & Close are enabled immediately.
        # accept() will establish the real connection when the user clicks Done.
        self._connector = "_pending"
        self._update_accept_buttons()

    def _on_save_and_close(self) -> None:
        """Save current config as a named profile, then close the dialog."""
        suggested = self._profile_combo.currentText() or ""
        name, ok = QInputDialog.getText(
            self, "Save Profile", "Profile name:", text=suggested
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        d = {
            "host": self._host.text().strip(),
            "port": self._port.value(),
            "user": self._user.text().strip(),
            "password": self._password.text(),
            "database": (
                self._db_combo.currentText()
                if self._db_type == "mysql"
                else self._db_edit.text().strip()
            ),
            "schema": (
                self._schema_combo.currentText().strip()
                if self._db_type == "pg"
                else "public"
            ),
        }
        if self._db_type == "mysql":
            self._store.save_profile(name, d, {})
        else:
            self._store.save_profile(name, {}, d)
        self._refresh_profiles()
        logger.info(f"Profile '{name}' saved.")
        self.accept()

    # ------------------------------------------------------------------
    # Connect — probes server & populates DB/Schema dropdown
    # ------------------------------------------------------------------

    def _on_connect(self) -> None:
        host = self._host.text().strip()
        port = self._port.value()
        user = self._user.text().strip()
        pw = self._password.text()

        if not user:
            self._status("error", "User is required.")
            return

        self._connect_btn.setEnabled(False)
        self._status("info", "Connecting…")

        try:
            if self._db_type == "mysql":
                dbs = MySQLConnector.get_available_databases(host, port, user, pw)
                current = self._db_combo.currentText()
                self._db_combo.clear()
                self._db_combo.addItems(dbs)
                if current and self._db_combo.findText(current) >= 0:
                    self._db_combo.setCurrentText(current)
                elif dbs:
                    self._db_combo.setCurrentIndex(0)
                self._db_combo.setEnabled(True)
                self._connector = "_pending"
                self._status("ok", f"{len(dbs)} database(s) found — select one below.")
                logger.info(f"MySQL server reached {host}:{port}, {len(dbs)} DBs available.")
            else:
                db = self._db_edit.text().strip()
                if not db:
                    self._status("error", "Enter a database name first.")
                    self._connect_btn.setEnabled(True)
                    return
                schemas = PostgresConnector.get_available_schemas(host, port, user, pw, db)
                current = self._schema_combo.currentText()
                self._schema_combo.clear()
                self._schema_combo.addItems(schemas)
                if current and self._schema_combo.findText(current) >= 0:
                    self._schema_combo.setCurrentText(current)
                elif "public" in schemas:
                    self._schema_combo.setCurrentText("public")
                elif schemas:
                    self._schema_combo.setCurrentIndex(0)
                self._schema_combo.setEnabled(True)
                self._connector = "_pending"
                self._status("ok", f"{len(schemas)} schema(s) found — select one below.")
                logger.info(f"PG server reached {host}:{port}/{db}, {len(schemas)} schemas.")

            self._connect_btn.setEnabled(True)
            self._connect_btn.setText("↺  Re-connect")
            self._update_accept_buttons()

        except Exception as exc:
            self._connector = None
            self._connect_btn.setEnabled(True)
            self._status("error", str(exc)[:140])
            QMessageBox.critical(self, "Connection Failed", str(exc))

    # ------------------------------------------------------------------
    # Override accept — build the real connector before closing
    # ------------------------------------------------------------------

    def accept(self) -> None:
        if self._connector == "_pending":
            host = self._host.text().strip()
            port = self._port.value()
            user = self._user.text().strip()
            pw = self._password.text()
            try:
                if self._db_type == "mysql":
                    db = self._db_combo.currentText().strip()
                    conn = MySQLConnector(host, port, user, pw, db)
                    conn.connect()
                    self._connector = conn
                else:
                    db = self._db_edit.text().strip()
                    schema = self._schema_combo.currentText().strip() or "public"
                    conn = PostgresConnector(host, port, user, pw, db, schema=schema)
                    conn.connect()
                    self._connector = conn
            except Exception as exc:
                self._status("error", f"Final connect failed: {exc}")
                QMessageBox.critical(self, "Connection Failed", str(exc))
                return
        super().accept()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _status(self, kind: str, msg: str) -> None:
        colors = {"ok": "#28a745", "error": "#dc3545", "info": "#f0a500"}
        color = colors.get(kind, "#888")
        self._status_lbl.setStyleSheet(f"color: {color}; font-size: 11px;")
        self._status_lbl.setText(msg)

    @property
    def connector(self):
        """The connected MySQLConnector or PostgresConnector, or None."""
        c = self._connector
        return None if c == "_pending" else c

    def get_config(self) -> ConnectionConfig:
        """Return the connection parameters as a ConnectionConfig."""
        if self._db_type == "mysql":
            db = self._db_combo.currentText().strip()
            schema = "public"
        else:
            db = self._db_edit.text().strip()
            schema = self._schema_combo.currentText().strip()
        return ConnectionConfig(
            host=self._host.text().strip(),
            port=self._port.value(),
            user=self._user.text().strip(),
            password=self._password.text(),
            database=db,
            schema=schema,
        )


# ===========================================================================
# ConnectionDialog — unified add / edit dialog for a named Connection
# ===========================================================================

class ConnectionDialog(QDialog):
    """
    Modal dialog for adding or editing a named :class:`Connection`.

    If *connection* is supplied the dialog opens in edit mode with all
    fields pre-filled.  On accept() the connection is saved via *registry*.

    Parameters
    ----------
    registry   : ConnectionRegistry
    connection : Connection | None  — None = new connection
    parent     : QWidget | None
    """

    def __init__(
        self,
        registry,
        connection=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        from app.models.connection import Connection
        from app.utils.connection_registry import ConnectionRegistry

        self._registry: ConnectionRegistry = registry
        self._edit_conn: Connection | None = connection

        self.setWindowTitle("Edit Connection" if connection else "Add Connection")
        self.setMinimumWidth(520)
        self.setStyleSheet(_DARK)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        self._build_ui()
        if connection:
            self._populate(connection)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(16, 16, 16, 16)

        # ── Name & Type ───────────────────────────────────────────────
        gen_box = QGroupBox("Connection")
        gf = QFormLayout(gen_box)
        gf.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        gf.setSpacing(8)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("e.g. Production MySQL")
        self._type_combo = QComboBox()
        self._type_combo.addItems(["MySQL", "PostgreSQL"])
        self._type_combo.currentIndexChanged.connect(self._on_type_changed)

        gf.addRow("Name:", self._name_edit)
        gf.addRow("Type:", self._type_combo)
        root.addWidget(gen_box)

        # ── Connection details ────────────────────────────────────────
        conn_box = QGroupBox("Database Details")
        cf = QFormLayout(conn_box)
        cf.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        cf.setSpacing(8)

        self._host_edit = QLineEdit("localhost")
        self._port_spin = QSpinBox()
        self._port_spin.setRange(1, 65535)
        self._port_spin.setValue(3306)
        self._user_edit = QLineEdit()
        self._pw_edit = QLineEdit()
        self._pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._pw_edit.setPlaceholderText("(leave blank to keep existing)")
        self._db_edit = QLineEdit()
        self._db_edit.setPlaceholderText("database name")
        self._schema_row_label = QLabel("Schema:")
        self._schema_edit = QLineEdit("public")
        self._schema_edit.setVisible(False)
        self._schema_row_label.setVisible(False)

        cf.addRow("Host:", self._host_edit)
        cf.addRow("Port:", self._port_spin)
        cf.addRow("User:", self._user_edit)
        cf.addRow("Password:", self._pw_edit)
        cf.addRow("Database:", self._db_edit)
        cf.addRow(self._schema_row_label, self._schema_edit)
        root.addWidget(conn_box)

        # ── SSH Tunnel ────────────────────────────────────────────────
        self._ssh_box = QGroupBox("SSH Tunnel")
        self._ssh_box.setCheckable(True)
        self._ssh_box.setChecked(False)
        sf = QFormLayout(self._ssh_box)
        sf.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        sf.setSpacing(8)

        self._ssh_host_edit = QLineEdit()
        self._ssh_port_spin = QSpinBox()
        self._ssh_port_spin.setRange(1, 65535)
        self._ssh_port_spin.setValue(22)
        self._ssh_user_edit = QLineEdit()

        # Auth type (inline radio-like toggle using combo for simplicity)
        from PySide6.QtWidgets import QComboBox as _CB
        self._ssh_auth_combo = _CB()
        self._ssh_auth_combo.addItems(["Password", "Key File"])
        self._ssh_auth_combo.currentIndexChanged.connect(self._on_ssh_auth_changed)

        self._ssh_pw_edit = QLineEdit()
        self._ssh_pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._ssh_key_row_lbl = QLabel("Key File:")
        self._ssh_key_edit = QLineEdit()
        self._ssh_key_edit.setPlaceholderText("path to private key (.pem / id_rsa …)")
        self._ssh_key_browse_btn = QPushButton("…")
        self._ssh_key_browse_btn.setFixedWidth(32)
        self._ssh_key_browse_btn.clicked.connect(self._browse_key_file)

        key_row = QWidget()
        kl = QHBoxLayout(key_row)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(4)
        kl.addWidget(self._ssh_key_edit, stretch=1)
        kl.addWidget(self._ssh_key_browse_btn)

        self._ssh_key_row_lbl.setVisible(False)
        key_row.setVisible(False)
        self._ssh_key_row_widget = key_row

        sf.addRow("SSH Host:", self._ssh_host_edit)
        sf.addRow("SSH Port:", self._ssh_port_spin)
        sf.addRow("SSH User:", self._ssh_user_edit)
        sf.addRow("Auth Type:", self._ssh_auth_combo)
        sf.addRow("SSH Password:", self._ssh_pw_edit)
        sf.addRow(self._ssh_key_row_lbl, self._ssh_key_row_widget)
        root.addWidget(self._ssh_box)

        # ── Status ────────────────────────────────────────────────────
        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet("color: #888; font-size: 11px;")
        root.addWidget(self._status_lbl)

        # ── Buttons ───────────────────────────────────────────────────
        self._test_btn = QPushButton("⚡  Test Connection")
        self._test_btn.setStyleSheet(_BTN_BLUE)
        self._test_btn.clicked.connect(self._on_test)

        self._save_btn = QPushButton("✔  Save")
        self._save_btn.setStyleSheet(_BTN_GREEN)
        self._save_btn.clicked.connect(self.accept)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)

        btn_row = QHBoxLayout()
        btn_row.addWidget(cancel_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._test_btn)
        btn_row.addWidget(self._save_btn)
        root.addLayout(btn_row)

    # ------------------------------------------------------------------
    # Populate (edit mode)
    # ------------------------------------------------------------------

    def _populate(self, conn) -> None:
        self._name_edit.setText(conn.name)
        idx = 0 if conn.db_type == "mysql" else 1
        self._type_combo.setCurrentIndex(idx)
        self._host_edit.setText(conn.host)
        self._port_spin.setValue(conn.port)
        self._user_edit.setText(conn.user)
        # Password left blank — tooltip explains
        self._db_edit.setText(conn.database)
        self._schema_edit.setText(conn.schema or "public")

        ssh = conn.ssh
        self._ssh_box.setChecked(ssh.enabled)
        self._ssh_host_edit.setText(ssh.host)
        self._ssh_port_spin.setValue(ssh.port)
        self._ssh_user_edit.setText(ssh.user)
        self._ssh_auth_combo.setCurrentIndex(0 if ssh.auth_type == "password" else 1)
        self._ssh_key_edit.setText(ssh.key_path)

    # ------------------------------------------------------------------
    # Type / auth change handlers
    # ------------------------------------------------------------------

    def _on_type_changed(self, idx: int) -> None:
        is_pg = idx == 1
        self._schema_edit.setVisible(is_pg)
        self._schema_row_label.setVisible(is_pg)
        self._port_spin.setValue(5432 if is_pg else 3306)

    def _on_ssh_auth_changed(self, idx: int) -> None:
        use_key = idx == 1
        self._ssh_pw_edit.setVisible(not use_key)
        self._ssh_key_row_lbl.setVisible(use_key)
        self._ssh_key_row_widget.setVisible(use_key)

    def _browse_key_file(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Private Key File", "", "Key files (*.pem *.key *id_rsa *id_ed25519);;All files (*)"
        )
        if path:
            self._ssh_key_edit.setText(path)

    # ------------------------------------------------------------------
    # Test button
    # ------------------------------------------------------------------

    def _on_test(self) -> None:
        conn = self._build_connection(test_only=True)
        if conn is None:
            return
        try:
            from app.utils.connection_registry import ConnectionRegistry
            tmp = ConnectionRegistry.__new__(ConnectionRegistry)
            tmp._store = self._registry._store
            tmp._connectors = {}
            connector = tmp._make_connector(conn)
            connector.connect()
            tables = connector.get_tables()
            connector.disconnect()
            self._status("ok", f"Connected — {len(tables)} table(s) visible.")
        except Exception as exc:
            logger.error(f"Test connection failed: {exc}")
            self._status("error", str(exc)[:140])

    # ------------------------------------------------------------------
    # Accept (Save)
    # ------------------------------------------------------------------

    def accept(self) -> None:
        conn = self._build_connection()
        if conn is None:
            return
        try:
            if self._edit_conn and self._edit_conn.name != conn.name:
                self._registry.rename_connection(self._edit_conn.name, conn)
            else:
                self._registry.save_connection(conn)
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))
            return
        super().accept()

    # ------------------------------------------------------------------
    # Build Connection from form fields
    # ------------------------------------------------------------------

    def _build_connection(self, test_only: bool = False):
        from app.models.connection import Connection
        from app.models.ssh_config import SSHConfig

        name = self._name_edit.text().strip()
        if not name:
            self._status("error", "Name is required.")
            return None

        db_type = "mysql" if self._type_combo.currentIndex() == 0 else "postgres"
        host = self._host_edit.text().strip()
        port = self._port_spin.value()
        user = self._user_edit.text().strip()
        pw = self._pw_edit.text()
        database = self._db_edit.text().strip()
        schema = self._schema_edit.text().strip() or "public"

        # In edit mode with blank password, keep the existing password
        if not pw and self._edit_conn and not test_only:
            existing = self._registry.get_connection(self._edit_conn.name)
            pw = existing.password if existing else ""

        ssh_enabled = self._ssh_box.isChecked()
        ssh = SSHConfig(
            enabled=ssh_enabled,
            host=self._ssh_host_edit.text().strip(),
            port=self._ssh_port_spin.value(),
            user=self._ssh_user_edit.text().strip(),
            auth_type="password" if self._ssh_auth_combo.currentIndex() == 0 else "key",
            password=self._ssh_pw_edit.text(),
            key_path=self._ssh_key_edit.text().strip(),
        )

        return Connection(
            name=name,
            db_type=db_type,
            host=host,
            port=port,
            user=user,
            password=pw,
            database=database,
            schema=schema,
            ssh=ssh,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _status(self, kind: str, msg: str) -> None:
        colors = {"ok": "#28a745", "error": "#dc3545", "info": "#f0a500"}
        self._status_lbl.setStyleSheet(
            f"color: {colors.get(kind, '#888')}; font-size: 11px;"
        )
        self._status_lbl.setText(msg)

