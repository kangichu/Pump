"""
MainWindow — the top-level QMainWindow for the Pump migration tool.

Layout:
  ┌────────────┬────────────────────────────────────────┐
  │            │                                        │
  │  Sidebar   │   QStackedWidget (active panel)        │
  │            │                                        │
  │ Connections│  Page 0 – ConnectionPanel              │
  │  Browse    │  Page 1 – TableBrowserPanel            │
  │  Migrate   │  Page 2 – toolbar + table + progress   │
  │            │                                        │
  └────────────┴────────────────────────────────────────┘
"""
from __future__ import annotations

from pathlib import Path
import warnings

from PySide6.QtCore import Qt, QThread, Signal, QObject
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app.database.mysql_connector import MySQLConnector
from app.database.postgres_connector import PostgresConnector
from app.models.migration_config import MigrationConfig
from app.services.dependency_service import DependencyService
from app.services.matching_service import MatchingService
from app.services.migration_service import MigrationService, MigrationSummary
from app.services.reverse_migration_service import ReverseMigrationService
from app.ui.dialogs.connection_dialog import SingleConnectionDialog
from app.ui.dialogs.mapping_dialog import MappingDialog
from app.ui.dialogs.match_choice_dialog import MatchChoiceDialog, AUTO, MANUAL
from app.ui.dialogs.migration_results_dialog import MigrationResultsDialog
from app.ui.panels.connection_status_panel import ConnectionStatusPanel
from app.ui.panels.info_panel import InfoPanel
from app.ui.panels.log_panel import LogPanel
from app.ui.panels.progress_panel import ProgressPanel
from app.ui.panels.table_browser_panel import TableBrowserPanel
from app.ui.panels.table_panel import TablePanel
from app.utils.logger import logger


# ---------------------------------------------------------------------------
# Background worker for migration (runs in separate thread)
# ---------------------------------------------------------------------------

class _MigrationWorker(QObject):
    table_start  = Signal(str, int)
    batch_done   = Signal(str, int, int)
    table_done   = Signal(str, int, int)
    finished     = Signal(object)   # MigrationSummary
    fatal_error  = Signal(str)      # hard-stop error message

    def __init__(
        self,
        mysql: MySQLConnector,
        postgres: PostgresConnector,
        config: MigrationConfig,
    ) -> None:
        super().__init__()
        self._mysql = mysql
        self._postgres = postgres
        self._config = config

    def run(self) -> None:
        if getattr(self._config, "direction", "mysql_to_pg") == "pg_to_mysql":
            svc = ReverseMigrationService(
                self._postgres,
                self._mysql,
                self._config,
                on_table_start=self.table_start.emit,
                on_batch_done=self.batch_done.emit,
                on_table_done=self.table_done.emit,
            )
        else:
            svc = MigrationService(
                self._mysql,
                self._postgres,
                self._config,
                on_table_start=self.table_start.emit,
                on_batch_done=self.batch_done.emit,
                on_table_done=self.table_done.emit,
            )
        try:
            summary = svc.run()
            self.finished.emit(summary)
        except RuntimeError as exc:
            # Hard-stop errors (e.g. FK disable failed) — surface to the user
            logger.error(f"Migration aborted: {exc}")
            self.fatal_error.emit(str(exc))
            from app.services.migration_service import MigrationSummary
            self.finished.emit(MigrationSummary())
        except Exception as exc:
            logger.error(f"Migration crashed: {exc}", exc_info=True)
            from app.services.migration_service import MigrationSummary
            self.finished.emit(MigrationSummary())


# ---------------------------------------------------------------------------
# Sidebar navigation button
# ---------------------------------------------------------------------------

class _NavButton(QPushButton):
    """Checkable sidebar nav item styled for the dark sidebar panel."""

    def __init__(self, icon: str, label: str, parent=None) -> None:
        super().__init__(f"  {icon}   {label}", parent)
        self.setCheckable(True)
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("""
            QPushButton {
                text-align: left;
                padding: 0 12px;
                border: none;
                border-left: 3px solid transparent;
                border-radius: 0;
                font-size: 13px;
                background: transparent;
                color: #9aa0b4;
            }
            QPushButton:checked {
                background: rgba(255,255,255,0.08);
                color: #ffffff;
                border-left: 3px solid #4e9eff;
                font-weight: bold;
            }
            QPushButton:hover:!checked {
                background: rgba(255,255,255,0.045);
                color: #c8d0e0;
            }
        """)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Pump — MySQL → PostgreSQL Migration Tool")
        self.resize(1280, 800)

        self._mysql: MySQLConnector | None = None
        self._postgres: PostgresConnector | None = None
        self._config = MigrationConfig()
        self._match_results = []
        self._layer_map: dict[str, int] = {}
        self._migration_thread: QThread | None = None
        self._worker: _MigrationWorker | None = None
        self._has_matched: bool = False   # gate for pump
        self._direction: str = "mysql_to_pg"  # updated by direction combo
        self._last_summary: MigrationSummary | None = None

        self._build_ui()
        self._wire_logger()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        # ── Panels / pages ────────────────────────────────────────────
        self._conn_panel = ConnectionStatusPanel()
        self._conn_panel.mysql_connected.connect(self._on_mysql_connected)
        self._conn_panel.pg_connected.connect(self._on_pg_connected)
        self._conn_panel.connected.connect(self._on_connected)
        self._conn_panel.edit_mysql_requested.connect(self._open_mysql_dialog)
        self._conn_panel.edit_pg_requested.connect(self._open_pg_dialog)
        self._conn_panel.mysql_disconnected.connect(self._on_mysql_disconnected)
        self._conn_panel.pg_disconnected.connect(self._on_pg_disconnected)

        self._browser_panel = TableBrowserPanel()
        self._table_panel = TablePanel()
        self._progress_panel = ProgressPanel()
        self._migrate_info = InfoPanel()

        # ── Left sidebar ─────────────────────────────────────────────
        sidebar = QFrame()
        sidebar.setObjectName("AppSidebar")
        sidebar.setFixedWidth(155)
        sidebar.setStyleSheet("""
            QFrame#AppSidebar {
                background: #23263a;
                border-right: 1px solid #15172a;
            }
        """)

        _title = QLabel("⚡ Pump")
        _title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _title.setStyleSheet(
            "color: #e8ecf8; font-size: 17px; font-weight: bold;"
            " padding: 18px 0 2px 0; background: transparent;"
        )
        _sub = QLabel("MySQL → PostgreSQL")
        _sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _sub.setStyleSheet("color: #5a6070; font-size: 10px; padding-bottom: 14px; background: transparent;")

        self._nav_conn    = _NavButton("🔌", "Connections")
        self._nav_browse  = _NavButton("📂", "Browse")
        self._nav_migrate = _NavButton("🚀", "Migrate")
        self._nav_conn.setChecked(True)

        nav_group = QButtonGroup(self)
        nav_group.setExclusive(True)
        nav_group.addButton(self._nav_conn,    0)
        nav_group.addButton(self._nav_browse,  1)
        nav_group.addButton(self._nav_migrate, 2)
        nav_group.idClicked.connect(self._on_nav_changed)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #2a2d40; margin: 6px 12px;")

        self._status_mysql = QLabel("MySQL:  —")
        self._status_pg    = QLabel("PG:  —")
        for lbl in (self._status_mysql, self._status_pg):
            lbl.setStyleSheet("color: #555568; font-size: 10px; padding: 3px 16px; background: transparent;")

        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 12)
        sidebar_layout.setSpacing(0)
        sidebar_layout.addWidget(_title)
        sidebar_layout.addWidget(_sub)
        sidebar_layout.addWidget(sep)
        sidebar_layout.addWidget(self._nav_conn)
        sidebar_layout.addWidget(self._nav_browse)
        sidebar_layout.addWidget(self._nav_migrate)
        sidebar_layout.addStretch()
        sidebar_layout.addWidget(self._status_mysql)
        sidebar_layout.addWidget(self._status_pg)

        # ── Stacked pages ─────────────────────────────────────────────
        self._stack = QStackedWidget()

        # Page 0 – Connections (status card)
        self._stack.addWidget(self._conn_panel)

        # Page 1 – Browse
        browse_page = QWidget()
        bl = QVBoxLayout(browse_page)
        bl.setContentsMargins(4, 4, 4, 4)
        bl.addWidget(self._browser_panel)
        self._stack.addWidget(browse_page)

        # Page 2 – Migrate
        migrate_page = QWidget()
        ml = QVBoxLayout(migrate_page)
        ml.setContentsMargins(4, 4, 4, 4)
        ml.setSpacing(4)
        ml.addWidget(self._build_toolbar())

        right_splitter = QSplitter(Qt.Orientation.Vertical)
        right_splitter.addWidget(self._progress_panel)
        right_splitter.addWidget(self._migrate_info)
        right_splitter.setStretchFactor(0, 1)
        right_splitter.setStretchFactor(1, 2)

        migrate_splitter = QSplitter(Qt.Orientation.Horizontal)
        migrate_splitter.addWidget(self._table_panel)
        migrate_splitter.addWidget(right_splitter)
        migrate_splitter.setStretchFactor(0, 2)
        migrate_splitter.setStretchFactor(1, 1)
        ml.addWidget(migrate_splitter, stretch=1)
        self._stack.addWidget(migrate_page)

        # ── Root layout ───────────────────────────────────────────────
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(sidebar)
        root_layout.addWidget(self._stack, stretch=1)

        self.setCentralWidget(root)
        self.setStatusBar(QStatusBar())

    def _on_nav_changed(self, idx: int) -> None:
        self._stack.setCurrentIndex(idx)

    # ------------------------------------------------------------------
    # Connection dialog flow
    # ------------------------------------------------------------------

    def _open_mysql_dialog(self) -> None:
        """Open MySQL connection dialog independently."""
        dlg = SingleConnectionDialog("mysql", prefill=self._conn_panel.get_mysql_prefill(), parent=self)
        if dlg.exec() != SingleConnectionDialog.DialogCode.Accepted:
            return
        conn = dlg.connector
        cfg = dlg.get_config()
        if conn is None:
            return
        self._conn_panel.set_mysql(conn, cfg)

    def _open_pg_dialog(self) -> None:
        """Open PostgreSQL connection dialog independently."""
        dlg = SingleConnectionDialog("pg", prefill=self._conn_panel.get_pg_prefill(), parent=self)
        if dlg.exec() != SingleConnectionDialog.DialogCode.Accepted:
            return
        conn = dlg.connector
        cfg = dlg.get_config()
        if conn is None:
            return
        self._conn_panel.set_pg(conn, cfg)

    def _build_toolbar(self) -> QWidget:
        self._direction_combo = QComboBox()
        self._direction_combo.addItem("MySQL → PostgreSQL", "mysql_to_pg")
        self._direction_combo.addItem("PostgreSQL → MySQL", "pg_to_mysql")
        self._direction_combo.currentIndexChanged.connect(self._on_direction_changed)

        self._match_btn = QPushButton("Auto Match Tables")
        self._match_btn.setEnabled(False)
        self._match_btn.clicked.connect(self._on_auto_match)

        self._dep_btn = QPushButton("Analyze Dependencies")
        self._dep_btn.setEnabled(False)
        self._dep_btn.clicked.connect(self._on_analyze_deps)

        self._map_btn = QPushButton("Map Overrides…")
        self._map_btn.setEnabled(False)
        self._map_btn.clicked.connect(self._on_map_overrides)

        self._dry_run_cb = QCheckBox("Dry Run")
        self._dry_run_cb.setToolTip("Simulate migration without writing any data")

        self._batch_spin = QSpinBox()
        self._batch_spin.setRange(100, 100_000)
        self._batch_spin.setValue(1000)
        self._batch_spin.setSuffix(" rows/batch")

        # ── Action buttons — uniform size ───────────────────────────
        BTN_H = 30
        BTN_W = 120
        BTN_STYLE = "QPushButton { padding: 0 8px; }"

        self._view_report_btn = QPushButton("📋 View Report")
        self._view_report_btn.setEnabled(False)
        self._view_report_btn.setToolTip("View the last migration results")
        self._view_report_btn.setFixedHeight(BTN_H)
        self._view_report_btn.setMinimumWidth(BTN_W)
        self._view_report_btn.setStyleSheet(BTN_STYLE)
        self._view_report_btn.clicked.connect(self._on_show_report)

        self._pump_failed_btn = QPushButton("↻ Pump Failed")
        self._pump_failed_btn.setEnabled(False)
        self._pump_failed_btn.setToolTip("Select all Empty/Failed/Mismatch tables from the last run and pump them")
        self._pump_failed_btn.setFixedHeight(BTN_H)
        self._pump_failed_btn.setMinimumWidth(BTN_W)
        self._pump_failed_btn.setStyleSheet(
            "QPushButton { background: #6b2f0a; color: #f0c080; border: 1px solid #a04010; font-weight: bold; padding: 0 8px; } "
            "QPushButton:hover { background: #8a3a0c; } "
            "QPushButton:disabled { background: #2a2a3a; color: #555; border: 1px solid #333; }"
        )
        self._pump_failed_btn.clicked.connect(self._on_pump_failed)

        self._save_btn = QPushButton("Save Config")
        self._save_btn.setFixedHeight(BTN_H)
        self._save_btn.setMinimumWidth(BTN_W)
        self._save_btn.setStyleSheet(BTN_STYLE)
        self._save_btn.clicked.connect(self._on_save_config)

        self._load_btn = QPushButton("Load Config")
        self._load_btn.setFixedHeight(BTN_H)
        self._load_btn.setMinimumWidth(BTN_W)
        self._load_btn.setStyleSheet(BTN_STYLE)
        self._load_btn.clicked.connect(self._on_load_config)

        self._pump_btn = QPushButton("Pump Data")
        self._pump_btn.setEnabled(False)
        self._pump_btn.setFixedHeight(BTN_H)
        self._pump_btn.setMinimumWidth(BTN_W)
        self._pump_btn.setStyleSheet(
            "QPushButton { background: #0078d4; color: white; font-weight: bold; padding: 0 8px; } "
            "QPushButton:disabled { background: #555; padding: 0 8px; }"
        )
        self._pump_btn.clicked.connect(self._on_pump)

        # ── Row 1: analysis tools ────────────────────────────────────
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.addWidget(QLabel("Direction:"))
        row1.addWidget(self._direction_combo)
        row1.addSpacing(8)
        row1.addWidget(self._match_btn)
        row1.addWidget(self._dep_btn)
        row1.addWidget(self._map_btn)
        row1.addSpacing(8)
        row1.addWidget(QLabel("Batch:"))
        row1.addWidget(self._batch_spin)
        row1.addSpacing(8)
        row1.addWidget(self._dry_run_cb)
        row1.addStretch()

        # ── Row 2: action buttons ─────────────────────────────────────
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.addWidget(self._view_report_btn)
        row2.addWidget(self._pump_failed_btn)
        row2.addStretch()
        row2.addWidget(self._save_btn)
        row2.addWidget(self._load_btn)
        row2.addSpacing(8)
        row2.addWidget(self._pump_btn)

        vbox = QVBoxLayout()
        vbox.setContentsMargins(4, 6, 4, 6)
        vbox.setSpacing(10)
        vbox.addLayout(row1)
        vbox.addLayout(row2)

        container = QWidget()
        container.setLayout(vbox)
        return container

    def _wire_logger(self) -> None:
        self._migrate_info.connect_logger(logger)

    # ------------------------------------------------------------------
    # Slots: connection
    # ------------------------------------------------------------------

    def _on_mysql_connected(self, mysql: MySQLConnector) -> None:
        self._status_mysql.setText("MySQL:  \u2713 Connected")
        self._status_mysql.setStyleSheet(
            "color: #28a745; font-size: 10px; padding: 3px 16px; background: transparent;"
        )
        self._browser_panel.set_mysql(mysql)
        self._has_matched = False

    def _on_pg_connected(self, postgres: PostgresConnector) -> None:
        self._status_pg.setText("PG:  ✓ Connected")
        self._status_pg.setStyleSheet(
            "color: #28a745; font-size: 10px; padding: 3px 16px; background: transparent;"
        )
        self._browser_panel.set_pg(postgres)
        self._has_matched = False

    def _on_mysql_disconnected(self) -> None:
        self._mysql = None
        self._has_matched = False
        self._status_mysql.setText("MySQL:  —")
        self._status_mysql.setStyleSheet(
            "color: #555568; font-size: 10px; padding: 3px 16px; background: transparent;"
        )
        self._match_btn.setEnabled(False)
        self._dep_btn.setEnabled(False)
        self._map_btn.setEnabled(False)
        self._pump_btn.setEnabled(False)
        logger.info("MySQL disconnected.")

    def _on_pg_disconnected(self) -> None:
        self._postgres = None
        self._has_matched = False
        self._status_pg.setText("PG:  —")
        self._status_pg.setStyleSheet(
            "color: #555568; font-size: 10px; padding: 3px 16px; background: transparent;"
        )
        self._match_btn.setEnabled(False)
        self._dep_btn.setEnabled(False)
        self._map_btn.setEnabled(False)
        self._pump_btn.setEnabled(False)
        logger.info("PostgreSQL disconnected.")

    def _on_connected(self, mysql: MySQLConnector, postgres: PostgresConnector) -> None:
        """Both DBs connected — enable migrate workflow and switch to Browse."""
        self._mysql = mysql
        self._postgres = postgres
        self._has_matched = False

        # Wire table click → data preview in migrate info panel
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            try:
                self._table_panel.table_clicked.disconnect()
            except RuntimeError:
                pass
        self._table_panel.table_clicked.connect(
            lambda t: self._migrate_info.load_table(mysql, t, "MySQL")
        )

        # Wire FK relationship navigation
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            try:
                self._migrate_info.table_navigate.disconnect()
            except RuntimeError:
                pass
        self._migrate_info.table_navigate.connect(
            lambda t: self._on_table_navigate(mysql, t)
        )

        # Load tables and row counts for the migration mapping panel
        try:
            src_tables = mysql.get_tables()
            row_counts = {}
            for t in src_tables:
                try:
                    row_counts[t] = mysql.get_row_count(t)
                except Exception:
                    row_counts[t] = 0

            self._table_panel.populate(src_tables, row_counts)
        except Exception as exc:
            logger.error(f"Failed to load tables: {exc}")
            return

        self._match_btn.setEnabled(True)
        self._dep_btn.setEnabled(True)
        self._map_btn.setEnabled(True)
        self._pump_btn.setEnabled(True)

        # Auto-navigate to Browse
        self._nav_browse.setChecked(True)
        self._stack.setCurrentIndex(1)
        self.statusBar().showMessage(f"Connected — {len(src_tables)} source tables loaded.")

    # ------------------------------------------------------------------
    # Slots: toolbar actions
    # ------------------------------------------------------------------

    def _on_table_navigate(self, mysql: MySQLConnector, table: str) -> None:
        """Navigate the table list to *table* and load its data + relations."""
        self._table_panel.navigate_to(table)
        self._migrate_info.load_table(mysql, table, "MySQL")

    def _on_auto_match(self) -> None:
        if not self._mysql or not self._postgres:
            return
        self._migrate_info.set_log_mode("Auto Match — running…")
        try:
            if self._direction == "pg_to_mysql":
                src = self._postgres.get_tables()
                tgt = self._mysql.get_tables()
            else:
                src = self._mysql.get_tables()
                tgt = self._postgres.get_tables()
            svc = MatchingService()
            svc.load_overrides(self._config.table_overrides, self._config.column_overrides)
            self._match_results = svc.match_tables(src, tgt)
            self._table_panel.update_match(self._match_results)
            matched = sum(1 for r in self._match_results if r.is_matched())
            logger.info(f"Auto-match complete: {matched}/{len(self._match_results)} tables matched.")
            self.statusBar().showMessage(f"Auto-match: {matched}/{len(self._match_results)} matched.")
            self._has_matched = True
        except Exception as exc:
            logger.error(f"Auto match failed: {exc}")

    def _on_analyze_deps(self) -> None:
        src_connector = self._postgres if self._direction == "pg_to_mysql" else self._mysql
        if not src_connector:
            return
        self._migrate_info.set_log_mode("Dependency Analysis — running…")
        try:
            selected = self._table_panel.get_selected_tables()
            svc = DependencyService(src_connector)
            self._layer_map = svc.get_table_layer_map(selected)
            self._table_panel.update_layers(self._layer_map)
            num_layers = max(self._layer_map.values(), default=-1) + 1
            logger.info(f"Dependency analysis complete: {num_layers} execution layers (live DB).")
            for cycle in svc.detected_cycles:
                logger.warning(cycle)
            self.statusBar().showMessage(f"Dependencies: {num_layers} execution layers.")
        except Exception as exc:
            logger.error(f"Dependency analysis failed: {exc}")

    def _on_map_overrides(self) -> None:
        if not self._mysql or not self._postgres:
            return
        src = self._mysql.get_tables()
        tgt = self._postgres.get_tables()
        dlg = MappingDialog(src, tgt, self._config.table_overrides, self)
        if dlg.exec() == MappingDialog.DialogCode.Accepted:
            self._config.table_overrides = dlg.get_overrides()
            logger.info(f"Table overrides updated: {len(self._config.table_overrides)} manual mappings.")
            self._has_matched = True

    def _on_pump(self) -> None:
        if not self._mysql or not self._postgres:
            QMessageBox.warning(self, "Not Connected", "Connect to both databases first.")
            return

        selected = self._table_panel.get_selected_tables()
        if not selected:
            QMessageBox.warning(self, "No Tables", "Select at least one table to migrate.")
            return

        # ── Match gate ────────────────────────────────────────────────
        if not self._has_matched:
            choice_dlg = MatchChoiceDialog(self)
            choice_dlg.exec()
            if choice_dlg.choice == AUTO:
                self._on_auto_match()
                if not self._has_matched:
                    return   # auto-match failed
            elif choice_dlg.choice == MANUAL:
                self._on_map_overrides()
                if not self._has_matched:
                    return   # dialog cancelled
            else:
                return   # Cancel

        # Navigate to Migrate page so user sees progress
        self._nav_migrate.setChecked(True)
        self._stack.setCurrentIndex(2)

        dry = self._dry_run_cb.isChecked()
        if not dry:
            direction_label = (
                "to PostgreSQL" if self._direction == "mysql_to_pg" else "to MySQL"
            )
            confirm = QMessageBox.question(
                self,
                "Confirm Migration",
                f"Migrate {len(selected)} table(s) {direction_label}?\n"
                "This will truncate and rewrite the target tables.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return

        # Build runtime config snapshot
        mysql_cfg, pg_cfg = self._conn_panel.build_config()
        cfg = MigrationConfig(
            mysql=mysql_cfg,
            postgres=pg_cfg,
            table_overrides=self._config.table_overrides,
            column_overrides=self._config.column_overrides,
            selected_tables=selected,
            batch_size=self._batch_spin.value(),
            truncate_before_insert=True,
            disable_fk_during_migration=True,
            dry_run=dry,
            direction=self._direction,
        )

        self._progress_panel.reset(len(selected))
        self._pump_btn.setEnabled(False)
        self._migrate_info.set_log_mode(f"Migration — {'DRY RUN' if dry else 'LIVE'} · {len(selected)} tables")

        # Compute and display execution order before any data moves
        try:
            from app.services.dependency_service import DependencyService
            _src = self._postgres if self._direction == "pg_to_mysql" else self._mysql
            _dep = DependencyService(_src)
            _layers = _dep.compute_layers(selected)
            _edges = sum(len(v) for v in _dep._graph.values())
            logger.info(f"FK graph: {_edges} dependency edge(s). {len(_layers)} execution layer(s).")
            for _i, _layer in enumerate(_layers):
                logger.info(f"  Layer {_i}: {', '.join(_layer)}")
        except Exception as _exc:
            logger.warning(f"Layer preview failed: {_exc}")

        # Run in background thread
        self._migration_thread = QThread()
        self._worker = _MigrationWorker(self._mysql, self._postgres, cfg)
        self._worker.moveToThread(self._migration_thread)

        self._migration_thread.started.connect(self._worker.run)
        self._worker.table_start.connect(self._progress_panel.on_table_start)
        self._worker.batch_done.connect(self._progress_panel.on_batch_done)
        self._worker.table_done.connect(self._progress_panel.on_table_done)
        self._worker.finished.connect(self._on_migration_finished)
        self._worker.finished.connect(self._migration_thread.quit)
        self._worker.fatal_error.connect(self._on_migration_fatal_error)

        self._migration_thread.start()
        logger.info(f"Migration started ({'DRY RUN' if dry else 'LIVE'}), {len(selected)} tables.")

    def _on_migration_fatal_error(self, message: str) -> None:
        """Called when the migration worker hits a hard-stop error (e.g. FK disable failed)."""
        QMessageBox.critical(self, "Migration Aborted", message)

    def _on_migration_finished(self, summary: MigrationSummary) -> None:
        self._pump_btn.setEnabled(True)
        logger.info(f"Migration finished: {summary}")
        self.statusBar().showMessage(f"Done: {summary}")

        # Post-run verification — query target DB row counts
        if summary.tgt_table_map:
            if self._direction == "pg_to_mysql" and self._mysql:
                for src_table, tgt_table in summary.tgt_table_map.items():
                    try:
                        summary.pg_row_counts[src_table] = self._mysql.get_row_count(tgt_table)
                    except Exception:
                        summary.pg_row_counts[src_table] = 0
            elif self._postgres and self._direction == "mysql_to_pg":
                for src_table, tgt_table in summary.tgt_table_map.items():
                    try:
                        summary.pg_row_counts[src_table] = self._postgres.get_row_count(tgt_table)
                    except Exception:
                        summary.pg_row_counts[src_table] = 0

        self._last_summary = summary
        self._view_report_btn.setEnabled(True)
        self._update_pump_failed_btn(summary)

        dlg = MigrationResultsDialog(summary, self)
        dlg.repump_requested.connect(self._on_repump_tables)
        dlg.exec()

    def _on_show_report(self) -> None:
        if self._last_summary is None:
            return
        dlg = MigrationResultsDialog(self._last_summary, self)
        dlg.repump_requested.connect(self._on_repump_tables)
        dlg.exec()

    def _on_repump_tables(self, tables: list) -> None:
        """Pre-select *tables* in the table panel and navigate to Migrate for review."""
        if not tables:
            return
        self._table_panel.set_selected_tables(tables)
        self._has_matched = True   # already matched from the prior run
        self._nav_migrate.setChecked(True)
        self._stack.setCurrentIndex(2)
        self.statusBar().showMessage(
            f"{len(tables)} table(s) selected — review, then click Pump Data."
        )
        logger.info(f"Repump: {len(tables)} table(s) pre-selected: {', '.join(tables)}")

    def _on_pump_failed(self) -> None:
        """Select all problem tables from the last run and pump them immediately."""
        if not self._last_summary:
            return
        problem = self._get_problem_tables(self._last_summary)
        if not problem:
            return
        self._table_panel.set_selected_tables(problem)
        self._has_matched = True
        self._nav_migrate.setChecked(True)
        self._stack.setCurrentIndex(2)
        logger.info(f"Pump Failed: {len(problem)} table(s) selected, starting pump.")
        self._on_pump()

    def _get_problem_tables(self, summary) -> list:
        """Return source tables that are Empty, Mismatch, or Failed from *summary*."""
        problems = []
        all_src = set(summary.mysql_row_counts) | set(summary.failed_tables) | set(summary.tgt_table_map)
        for src in sorted(all_src):
            m = summary.mysql_row_counts.get(src, 0)
            p = summary.pg_row_counts.get(src, 0)
            if src in summary.failed_tables or (m > 0 and p < m):
                problems.append(src)
        return problems

    def _update_pump_failed_btn(self, summary) -> None:
        """Enable/disable and label the Pump Failed button based on *summary*."""
        problems = self._get_problem_tables(summary)
        if problems:
            self._pump_failed_btn.setText(f"↻ Pump Failed ({len(problems)})")
            self._pump_failed_btn.setEnabled(True)
        else:
            self._pump_failed_btn.setText("↻ Pump Failed")
            self._pump_failed_btn.setEnabled(False)

    # ------------------------------------------------------------------
    # Direction change
    # ------------------------------------------------------------------

    def _on_direction_changed(self, idx: int) -> None:
        self._direction = self._direction_combo.itemData(idx)
        self._has_matched = False  # require re-matching after direction change
        label = "MySQL → PostgreSQL" if self._direction == "mysql_to_pg" else "PostgreSQL → MySQL"
        logger.info(f"Migration direction set to: {label}")
        self.statusBar().showMessage(f"Direction: {label}  (re-run Auto Match to update)")

    # ------------------------------------------------------------------
    # Config persistence
    # ------------------------------------------------------------------

    def _on_save_config(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Migration Config", "", "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            mysql_cfg, pg_cfg = self._conn_panel.build_config()
            self._config.mysql = mysql_cfg
            self._config.postgres = pg_cfg
            self._config.selected_tables = self._table_panel.get_selected_tables()
            self._config.batch_size = self._batch_spin.value()
            self._config.dry_run = self._dry_run_cb.isChecked()
            self._config.save(path)
            logger.info(f"Config saved to {path}")
        except Exception as exc:
            logger.error(f"Save config failed: {exc}")
            QMessageBox.critical(self, "Save Error", str(exc))

    def _on_load_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Migration Config", "", "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            cfg = MigrationConfig.load(path)
            self._config = cfg
            self._conn_panel.load_config(cfg)
            self._batch_spin.setValue(cfg.batch_size)
            self._dry_run_cb.setChecked(cfg.dry_run)
            logger.info(f"Config loaded from {path}")
        except Exception as exc:
            logger.error(f"Load config failed: {exc}")
            QMessageBox.critical(self, "Load Error", str(exc))
