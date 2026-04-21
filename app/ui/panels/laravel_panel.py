"""
LaravelPanel — browse Laravel PHP migration files and manage DB tables.

Features
--------
• "Select Folder" — pick a migrations directory; files are scanned recursively
• Table shows: Filename | Table Name | Action | Columns | MySQL Status | PG Status | Delete
• MySQL/PG status columns show "Exists (N rows)" or "Not found" (requires connection)
• "Delete" per row drops the table from both MySQL AND PostgreSQL (with confirmation)
• "Refresh Status" re-queries both DBs
• Works without connections (statuses show "No connection")
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.laravel_migration_parser import LaravelMigration, LaravelMigrationParser
from app.utils.logger import logger

_SS = """
QWidget#LaravelPanel {
    background: #1a1d2e;
}
QTableWidget {
    background: #1e2130;
    gridline-color: #252840;
    border: none;
    color: #c8d0e0;
    font-size: 12px;
}
QTableWidget::item { padding: 3px 8px; }
QHeaderView::section {
    background: #252840;
    color: #7080a8;
    border: none;
    border-bottom: 1px solid #3a3f60;
    padding: 5px 8px;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 0.5px;
}
QPushButton {
    background: #2e3250; color: #c8d0e0;
    border: 1px solid #3a3f60; border-radius: 4px;
    padding: 5px 14px; font-size: 12px;
}
QPushButton:hover { background: #383d60; }
QPushButton#SelectBtn { background: #0078d4; color: white; border: none; font-weight: bold; }
QPushButton#SelectBtn:hover { background: #006abc; }
QPushButton#DelBtn { background: #7a1a1a; color: #ffc8c8; border: none; }
QPushButton#DelBtn:hover { background: #9e2020; }
QLabel { color: #9aa0b4; }
QLabel#PathLabel { color: #4a5470; font-size: 11px; }
QLabel#BannerLabel {
    background: #2e2a10;
    color: #f0a500;
    padding: 6px 14px;
    border-radius: 4px;
    font-size: 11px;
}
"""

COL_FILE   = 0
COL_TABLE  = 1
COL_ACTION = 2
COL_COLS   = 3
COL_MYSQL  = 4
COL_PG     = 5
COL_DEL    = 6

_COLS = ["Filename", "Table Name", "Action", "Columns", "MySQL Status", "PG Status", "Delete"]


def _ro_item(text: str, fg: str = "#c8d0e0", bg: str = "#1e2130") -> QTableWidgetItem:
    from PySide6.QtGui import QBrush, QColor
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    it.setForeground(QBrush(QColor(fg)))
    it.setBackground(QBrush(QColor(bg)))
    return it


class LaravelPanel(QWidget):
    """Browse Laravel PHP migrations and manage corresponding DB tables."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("LaravelPanel")
        self.setStyleSheet(_SS)

        self._mysql = None
        self._pg = None
        self._migrations: list[LaravelMigration] = []
        self._folder: str | None = None

        self._build_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        # ── Top bar ───────────────────────────────────────────────────
        self._select_btn = QPushButton("📁  Select Migrations Folder")
        self._select_btn.setObjectName("SelectBtn")
        self._select_btn.setFixedHeight(34)
        self._select_btn.clicked.connect(self._on_select_folder)

        self._refresh_btn = QPushButton("↻  Refresh Status")
        self._refresh_btn.setFixedHeight(34)
        self._refresh_btn.clicked.connect(self._on_refresh)

        self._path_lbl = QLabel("No folder selected")
        self._path_lbl.setObjectName("PathLabel")
        self._path_lbl.setWordWrap(True)

        top_bar = QHBoxLayout()
        top_bar.addWidget(self._select_btn)
        top_bar.addWidget(self._refresh_btn)
        top_bar.addWidget(self._path_lbl, stretch=1)

        # ── Connection banner ─────────────────────────────────────────
        self._banner = QLabel("⚠  Connect to MySQL and/or PostgreSQL to see table statuses and enable Delete.")
        self._banner.setObjectName("BannerLabel")
        self._banner.setWordWrap(True)
        self._banner.setVisible(True)

        # ── Stats bar ─────────────────────────────────────────────────
        self._stats_lbl = QLabel("")
        self._stats_lbl.setStyleSheet("color: #5a6070; font-size: 11px;")

        # ── Table ─────────────────────────────────────────────────────
        self._table = QTableWidget(0, len(_COLS))
        self._table.setHorizontalHeaderLabels(_COLS)
        self._table.verticalHeader().setVisible(False)
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(COL_FILE,   QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(COL_TABLE,  QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(COL_ACTION, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(COL_COLS,   QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(COL_MYSQL,  QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(COL_PG,     QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(COL_DEL,    QHeaderView.ResizeMode.ResizeToContents)
        self._table.setColumnWidth(COL_TABLE, 160)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

        # ── Root layout ───────────────────────────────────────────────
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        root.addLayout(top_bar)
        root.addWidget(self._banner)
        root.addWidget(self._stats_lbl)
        root.addWidget(self._table, stretch=1)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_mysql(self, connector) -> None:
        self._mysql = connector
        self._update_banner()
        if self._migrations:
            self._populate()

    def set_pg(self, connector) -> None:
        self._pg = connector
        self._update_banner()
        if self._migrations:
            self._populate()

    def get_migrations_folder(self) -> str | None:
        """Return the currently loaded migrations folder path, or None."""
        return self._folder

    def get_parsed_migrations(self) -> list:
        """Return the list of parsed LaravelMigration objects (empty list if none loaded)."""
        return list(self._migrations)

    # ------------------------------------------------------------------
    # Folder selection / refresh
    # ------------------------------------------------------------------

    def _on_select_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Select Laravel Migrations Folder",
            self._folder or "",
        )
        if not folder:
            return
        self._folder = folder
        self._path_lbl.setText(folder)
        self._load_folder()

    def _load_folder(self) -> None:
        if not self._folder:
            return
        self._migrations = LaravelMigrationParser.parse_folder(self._folder)
        logger.info(f"Laravel: parsed {len(self._migrations)} migration files from {self._folder}")
        self._populate()

    def _on_refresh(self) -> None:
        if self._folder:
            self._load_folder()

    # ------------------------------------------------------------------
    # Table population
    # ------------------------------------------------------------------

    def _populate(self) -> None:
        self._table.setRowCount(0)
        self._table.setRowCount(len(self._migrations))

        exists_pg = 0
        exists_mysql = 0

        for row_idx, m in enumerate(self._migrations):
            table_name = m.table_name or "—"

            # MySQL status
            mysql_text, mysql_fg = self._db_status(self._mysql, table_name, db="mysql")
            if "Exists" in mysql_text:
                exists_mysql += 1

            # PG status
            pg_text, pg_fg = self._db_status(self._pg, table_name, db="pg")
            if "Exists" in pg_text:
                exists_pg += 1

            # Action colour
            action_fg = "#28a745" if m.table_action == "create" else "#f0a500"

            self._table.setItem(row_idx, COL_FILE,   _ro_item(m.filename))
            self._table.setItem(row_idx, COL_TABLE,  _ro_item(table_name))
            self._table.setItem(row_idx, COL_ACTION, _ro_item(m.table_action, fg=action_fg))
            self._table.setItem(row_idx, COL_COLS,   _ro_item(str(len(m.columns))))
            self._table.setItem(row_idx, COL_MYSQL,  _ro_item(mysql_text, fg=mysql_fg))
            self._table.setItem(row_idx, COL_PG,     _ro_item(pg_text,    fg=pg_fg))

            # Delete button
            del_btn = QPushButton("Delete")
            del_btn.setObjectName("DelBtn")
            del_btn.setFixedHeight(24)
            del_btn.setEnabled(
                bool(m.table_name) and (self._mysql is not None or self._pg is not None)
            )
            del_btn.clicked.connect(lambda _, r=row_idx: self._on_delete(r))
            self._table.setCellWidget(row_idx, COL_DEL, del_btn)
            self._table.setRowHeight(row_idx, 30)

        total = len(self._migrations)
        self._stats_lbl.setText(
            f"{total} migration files  •  MySQL: {exists_mysql} tables found  •  PG: {exists_pg} tables found"
        )

    def _db_status(self, connector, table_name: str, db: str) -> tuple[str, str]:
        """Return (text, fg_color) for a DB status cell."""
        if table_name == "—":
            return "No table", "#555568"
        if connector is None:
            return "No connection", "#555568"
        try:
            tables = connector.get_tables()
            if table_name in tables:
                try:
                    cnt = connector.get_row_count(table_name)
                    return f"Exists  ({cnt:,} rows)", "#28a745"
                except Exception:
                    return "Exists", "#28a745"
            else:
                return "Not found", "#dc3545"
        except Exception as exc:
            return f"Error: {exc}"[:30], "#f0a500"

    # ------------------------------------------------------------------
    # Delete table
    # ------------------------------------------------------------------

    def _on_delete(self, row_idx: int) -> None:
        m = self._migrations[row_idx]
        table = m.table_name
        if not table:
            return

        targets = []
        if self._mysql is not None:
            targets.append("MySQL")
        if self._pg is not None:
            targets.append("PostgreSQL")
        if not targets:
            QMessageBox.warning(self, "No Connection", "Connect to at least one database first.")
            return

        target_str = " and ".join(targets)
        confirm = QMessageBox.question(
            self,
            "Confirm Delete",
            f"<b>Drop table '{table}'</b> from {target_str}?<br><br>"
            f"<span style='color:#dc3545'>This cannot be undone. All data will be lost.</span>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        errors = []
        if self._mysql is not None:
            try:
                self._mysql.drop_table(table)
                logger.info(f"Dropped MySQL table: {table}")
            except Exception as exc:
                errors.append(f"MySQL: {exc}")
                logger.error(f"Failed to drop MySQL table '{table}': {exc}")

        if self._pg is not None:
            try:
                self._pg.drop_table(table)
                logger.info(f"Dropped PG table: {table}")
            except Exception as exc:
                errors.append(f"PostgreSQL: {exc}")
                logger.error(f"Failed to drop PG table '{table}': {exc}")

        if errors:
            QMessageBox.critical(self, "Drop Error", "\n".join(errors))
        else:
            QMessageBox.information(self, "Deleted", f"Table '{table}' dropped from {target_str}.")

        # Refresh the row statuses
        self._refresh_row(row_idx)

    def _refresh_row(self, row_idx: int) -> None:
        m = self._migrations[row_idx]
        table_name = m.table_name or "—"
        mysql_text, mysql_fg = self._db_status(self._mysql, table_name, db="mysql")
        pg_text,    pg_fg    = self._db_status(self._pg,    table_name, db="pg")
        self._table.setItem(row_idx, COL_MYSQL, _ro_item(mysql_text, fg=mysql_fg))
        self._table.setItem(row_idx, COL_PG,    _ro_item(pg_text,    fg=pg_fg))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _update_banner(self) -> None:
        both = self._mysql is not None or self._pg is not None
        self._banner.setVisible(not both)
