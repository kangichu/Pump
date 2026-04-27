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

from PySide6.QtCore import Qt, QThread, Signal, QObject, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QApplication,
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
from app.services.multi_target_migration_service import MultiTargetMigrationService
from app.ui.dialogs.connection_dialog import SingleConnectionDialog
from app.ui.dialogs.mapping_dialog import MappingDialog
from app.ui.dialogs.match_choice_dialog import MatchChoiceDialog, AUTO, MANUAL
from app.ui.dialogs.migration_results_dialog import MigrationResultsDialog
from app.ui.panels.connection_manager_panel import ConnectionManagerPanel
from app.ui.panels.connection_status_panel import ConnectionStatusPanel  # legacy
from app.ui.panels.info_panel import InfoPanel
from app.ui.panels.log_panel import LogPanel
from app.ui.panels.progress_panel import ProgressPanel
from app.ui.panels.table_browser_panel import TableBrowserPanel
from app.ui.panels.table_panel import TablePanel
from app.utils.connection_registry import ConnectionRegistry
from app.utils.logger import logger


# ---------------------------------------------------------------------------
# Background worker for migration (runs in separate thread)
# ---------------------------------------------------------------------------

class _MigrationWorker(QObject):
    table_start  = Signal(str, int)
    batch_done   = Signal(str, int, int)
    table_done   = Signal(str, int, int)
    finished     = Signal(object)   # list[MigrationSummary]
    fatal_error  = Signal(str)
    target_start = Signal(str, int, int)   # target_name, idx, total
    target_done  = Signal(str, object)     # target_name, MigrationSummary

    def __init__(
        self,
        registry: "ConnectionRegistry",
        source_name: str,
        target_names: list[str],
        config: MigrationConfig,
    ) -> None:
        super().__init__()
        self._registry = registry
        self._source_name = source_name
        self._target_names = target_names
        self._config = config
        self._cancel_requested = False

    def cancel(self) -> None:
        """Signal that the migration should be cancelled."""
        self._cancel_requested = True

    def _cancel_check(self) -> bool:
        """Check if cancellation has been requested (called from migration service)."""
        return self._cancel_requested

    def run(self) -> None:
        try:
            source = self._registry.get_connector(self._source_name)
            source_type = self._registry.db_type_of(self._source_name)
        except Exception as exc:
            self.fatal_error.emit(f"Source connector not available: {exc}")
            self.finished.emit([])
            return

        targets = []
        for name in self._target_names:
            try:
                connector = self._registry.get_connector(name)
                db_type = self._registry.db_type_of(name)
                targets.append((connector, name, db_type))
            except Exception as exc:
                logger.error(f"Target '{name}' connector not available: {exc}")

        if not targets:
            self.fatal_error.emit("No target connectors available.")
            self.finished.emit([])
            return

        svc = MultiTargetMigrationService(
            source=source,
            source_name=self._source_name,
            source_type=source_type,
            targets=targets,
            config=self._config,
            on_target_start=self.target_start.emit,
            on_target_done=self.target_done.emit,
            on_table_start=self.table_start.emit,
            on_batch_done=self.batch_done.emit,
            on_table_done=self.table_done.emit,
            cancel_check=self._cancel_check,
        )
        try:
            summaries = svc.run()
            self.finished.emit(summaries)
        except RuntimeError as exc:
            logger.error(f"Migration aborted: {exc}")
            self.fatal_error.emit(str(exc))
            self.finished.emit([])
        except Exception as exc:
            logger.error(f"Migration crashed: {exc}", exc_info=True)
            self.finished.emit([])


# ---------------------------------------------------------------------------
# Busy indicator — animated progress bar in the status bar
# ---------------------------------------------------------------------------

class _BusyBar(QWidget):
    """Slim indeterminate progress bar that pulses a highlight block left→right."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(3)
        self._pos: float = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 fps
        self._timer.timeout.connect(self._tick)
        self.hide()

    def start(self) -> None:
        self._pos = 0.0
        self.show()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._pos = (self._pos + 0.008) % 1.2
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        w = self.width()
        painter = QPainter(self)
        painter.fillRect(0, 0, w, self.height(), QColor("#1a1d2e"))
        block_w = int(w * 0.35)
        x = int((self._pos - 0.35) * w)
        grad = QLinearGradient(x, 0, x + block_w, 0)
        grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        grad.setColorAt(0.3, QColor("#4e9eff"))
        grad.setColorAt(0.7, QColor("#4e9eff"))
        grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(x, 0, block_w, self.height(), grad)
        painter.end()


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
        self.setWindowTitle("Pump — Database Migration Tool")
        self.resize(1280, 800)

        self._registry = ConnectionRegistry()
        self._config = MigrationConfig()
        self._match_results = []
        self._layer_map: dict[str, int] = {}
        self._migration_thread: QThread | None = None
        self._worker: _MigrationWorker | None = None
        self._has_matched: bool = False
        self._last_summary: MigrationSummary | None = None

        self._build_ui()
        self._wire_logger()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        # ── Panels / pages ────────────────────────────────────────────
        self._conn_panel = ConnectionManagerPanel(self._registry)
        self._conn_panel.connection_updated.connect(self._on_connections_updated)
        self._conn_panel.busy_requested.connect(self._start_busy)
        self._conn_panel.busy_done.connect(self._stop_busy)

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
        _sub = QLabel("Database Migration")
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

        self._status_source = QLabel("Source: —")
        self._status_targets = QLabel("Targets: —")
        for lbl in (self._status_source, self._status_targets):
            lbl.setStyleSheet("color: #555568; font-size: 10px; padding: 3px 16px; background: transparent;")
            lbl.setWordWrap(True)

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
        sidebar_layout.addWidget(self._status_source)
        sidebar_layout.addWidget(self._status_targets)

        # ── Stacked pages ─────────────────────────────────────────────
        self._stack = QStackedWidget()

        # Page 0 – Connections (manager)
        self._stack.addWidget(self._conn_panel)

        # Page 1 – Browse
        browse_page = QWidget()
        bl = QVBoxLayout(browse_page)
        bl.setContentsMargins(4, 4, 4, 4)
        bl.addWidget(self._browser_panel)
        self._stack.addWidget(browse_page)

        # Page 2 – Migrate (toolbar + table + progress)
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
        # Shared source/target bar sits above the stack, visible on Browse + Migrate
        self._source_target_bar = self._build_source_target_bar()
        self._source_target_bar.setVisible(False)  # hidden on Connections page (default)

        right_container = QWidget()
        right_vbox = QVBoxLayout(right_container)
        right_vbox.setContentsMargins(0, 0, 0, 0)
        right_vbox.setSpacing(0)
        right_vbox.addWidget(self._source_target_bar)
        right_vbox.addWidget(self._stack, stretch=1)

        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(sidebar)
        root_layout.addWidget(right_container, stretch=1)

        self.setCentralWidget(root)

        # ── Status bar with busy indicator ────────────────────────────
        status_bar = QStatusBar()
        self._busy_bar = _BusyBar()
        self._busy_bar.setMinimumWidth(200)
        self._busy_label = QLabel("")
        self._busy_label.setStyleSheet("color: #7090c0; font-size: 11px; padding: 0 8px;")
        status_bar.addPermanentWidget(self._busy_label)
        status_bar.addPermanentWidget(self._busy_bar)
        self.setStatusBar(status_bar)

    def _on_nav_changed(self, idx: int) -> None:
        self._stack.setCurrentIndex(idx)
        # Show source/target bar on Browse (1) and Migrate (2), hide on Connections (0)
        self._source_target_bar.setVisible(idx != 0)
        if idx in (1, 2):
            self._refresh_source_target_combos()

    # ------------------------------------------------------------------
    # Source / target selection bar
    # ------------------------------------------------------------------

    def _build_source_target_bar(self) -> QWidget:
        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        bar = QWidget()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(4, 4, 4, 4)
        bl.setSpacing(12)

        bl.addWidget(QLabel("Source:"))
        self._source_combo = QComboBox()
        self._source_combo.setMinimumWidth(180)
        self._source_combo.setToolTip("Active source connection")
        bl.addWidget(self._source_combo)

        bl.addSpacing(16)
        bl.addWidget(QLabel("Targets:"))

        self._targets_list = QListWidget()
        self._targets_list.setFixedHeight(70)
        self._targets_list.setMinimumWidth(220)
        self._targets_list.setToolTip("Select one or more target connections")
        bl.addWidget(self._targets_list)

        self._activate_btn = QPushButton("⚡  Activate Connections")
        self._activate_btn.clicked.connect(self._on_activate_connections)
        bl.addWidget(self._activate_btn)
        bl.addStretch()

        return bar

    def _refresh_source_target_combos(self) -> None:
        from PySide6.QtWidgets import QListWidgetItem
        names = self._registry.list_connections()
        # Source combo
        current_src = self._source_combo.currentText()
        self._source_combo.clear()
        self._source_combo.addItems(names)
        if current_src in names:
            self._source_combo.setCurrentText(current_src)
        # Targets list (checkboxes)
        checked = {
            self._targets_list.item(i).text()
            for i in range(self._targets_list.count())
            if self._targets_list.item(i).checkState() == Qt.CheckState.Checked
        }
        self._targets_list.clear()
        for name in names:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if name in checked else Qt.CheckState.Unchecked
            )
            self._targets_list.addItem(item)

    def _on_connections_updated(self) -> None:
        """Called when ConnectionManagerPanel emits connection_updated."""
        self._refresh_source_target_combos()

    def _on_activate_connections(self) -> None:
        """Open (connect) source and all checked target connections."""
        source_name = self._source_combo.currentText()
        target_names = [
            self._targets_list.item(i).text()
            for i in range(self._targets_list.count())
            if self._targets_list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not source_name:
            QMessageBox.warning(self, "No Source", "Select a source connection first.")
            return
        if not target_names:
            QMessageBox.warning(self, "No Targets", "Check at least one target connection.")
            return

        self._start_busy(f"Connecting to {source_name} + {len(target_names)} target(s)…")
        try:
            errors = []
            try:
                self._registry.connect(source_name)
            except Exception as exc:
                errors.append(f"Source '{source_name}': {exc}")
            for name in target_names:
                try:
                    self._registry.connect(name)
                except Exception as exc:
                    errors.append(f"Target '{name}': {exc}")
        finally:
            self._stop_busy()

        if errors:
            QMessageBox.warning(self, "Connection Errors", "\n".join(errors))
        else:
            n = len(target_names)
            self.statusBar().showMessage(
                f"Activated: source='{source_name}', {n} target(s)", 5000
            )
            self._status_source.setText(f"Src: {source_name}")
            self._status_source.setStyleSheet(
                "color: #28a745; font-size: 10px; padding: 3px 16px; background: transparent;"
            )
            self._status_targets.setText(f"Tgt: {n} conn.")
            self._status_targets.setStyleSheet(
                "color: #28a745; font-size: 10px; padding: 3px 16px; background: transparent;"
            )
            self._match_btn.setEnabled(True)
            self._dep_btn.setEnabled(True)
            self._map_btn.setEnabled(True)
            # Update browser panel
            try:
                self._browser_panel.set_source(self._registry.get_connector(source_name))
            except Exception:
                pass
            if target_names:
                try:
                    self._browser_panel.set_target(self._registry.get_connector(target_names[0]))
                except Exception:
                    pass

        self._conn_panel.refresh()

    def _selected_source_name(self) -> str:
        return self._source_combo.currentText()

    def _selected_target_names(self) -> list[str]:
        return [
            self._targets_list.item(i).text()
            for i in range(self._targets_list.count())
            if self._targets_list.item(i).checkState() == Qt.CheckState.Checked
        ]

    # ------------------------------------------------------------------
    # Legacy connection dialog helpers (kept for potential direct use)
    # ------------------------------------------------------------------

    def _open_mysql_dialog(self) -> None:
        pass  # Replaced by ConnectionManagerPanel

    def _open_pg_dialog(self) -> None:
        pass  # Replaced by ConnectionManagerPanel

    def _build_toolbar(self) -> QWidget:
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

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setEnabled(False)
        self._stop_btn.setFixedHeight(BTN_H)
        self._stop_btn.setMinimumWidth(BTN_W)
        self._stop_btn.setStyleSheet(
            "QPushButton { background: #d90000; color: white; font-weight: bold; padding: 0 8px; } "
            "QPushButton:disabled { background: #555; padding: 0 8px; }"
        )
        self._stop_btn.clicked.connect(self._on_stop)

        # ── Row 1: analysis tools ────────────────────────────────────
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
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
        row2.addWidget(self._stop_btn)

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
    # Busy indicator helpers
    # ------------------------------------------------------------------

    def _start_busy(self, message: str) -> None:
        self._busy_label.setText(message)
        self._busy_bar.start()
        QApplication.processEvents()

    def _stop_busy(self) -> None:
        self._busy_bar.stop()
        self._busy_label.setText("")

    # ------------------------------------------------------------------
    # Legacy connection slots (no-ops; kept so old signal wires don't crash)
    # ------------------------------------------------------------------

    def _on_mysql_connected(self, mysql: MySQLConnector) -> None:
        pass

    def _on_pg_connected(self, postgres: PostgresConnector) -> None:
        pass

    def _on_mysql_disconnected(self) -> None:
        pass

    def _on_pg_disconnected(self) -> None:
        pass

    def _on_connected(self, mysql: MySQLConnector, postgres: PostgresConnector) -> None:
        pass

    def _on_connected(self, mysql: MySQLConnector, postgres: PostgresConnector) -> None:
        pass

    def _get_active_source(self):
        """Return the active source connector (or None)."""
        name = self._selected_source_name() if hasattr(self, '_source_combo') else ""
        if not name:
            return None
        return self._registry.get_connector(name) if self._registry.is_connected(name) else None

    def _get_active_targets(self):
        """Return list of active (connected) target connectors."""
        names = self._selected_target_names() if hasattr(self, '_targets_list') else []
        return [
            self._registry.get_connector(n)
            for n in names
            if self._registry.is_connected(n)
        ]

    # ------------------------------------------------------------------
    # Slots: toolbar actions
    # ------------------------------------------------------------------

    def _on_table_navigate(self, connector, table: str) -> None:
        """Navigate the table list to *table* and load its data + relations."""
        self._table_panel.navigate_to(table)
        self._migrate_info.load_table(connector, table, "source")

    def _on_auto_match(self) -> None:
        src_conn = self._get_active_source()
        if not src_conn:
            QMessageBox.warning(self, "No Source", "Activate a source connection first.")
            return
        tgt_conns = self._get_active_targets()
        if not tgt_conns:
            QMessageBox.warning(self, "No Targets", "Activate at least one target connection.")
            return
        self._migrate_info.set_log_mode("Auto Match — running…")
        self._start_busy("Auto-matching tables…")
        try:
            src = src_conn.get_tables()
            tgt = tgt_conns[0].get_tables()
            svc = MatchingService()
            svc.load_overrides(self._config.table_overrides, self._config.column_overrides)
            self._match_results = svc.match_tables(src, tgt)
            self._table_panel.update_match(self._match_results)
            matched = sum(1 for r in self._match_results if r.is_matched())
            logger.info(f"Auto-match complete: {matched}/{len(self._match_results)} tables matched.")
            self.statusBar().showMessage(f"Auto-match: {matched}/{len(self._match_results)} matched.")
            self._has_matched = True
            row_counts = {}
            for t in src:
                try:
                    row_counts[t] = src_conn.get_row_count(t)
                except Exception:
                    row_counts[t] = 0
            self._table_panel.populate(src, row_counts)
            self._table_panel.update_match(self._match_results)
            self._pump_btn.setEnabled(True)
        except Exception as exc:
            logger.error(f"Auto match failed: {exc}")
        finally:
            self._stop_busy()

    def _on_analyze_deps(self) -> None:
        src_conn = self._get_active_source()
        if not src_conn:
            return
        self._migrate_info.set_log_mode("Dependency Analysis — running…")
        self._start_busy("Analyzing dependencies…")
        try:
            selected = self._table_panel.get_selected_tables()
            svc = DependencyService(src_conn)
            self._layer_map = svc.get_table_layer_map(selected)
            self._table_panel.update_layers(self._layer_map)
            num_layers = max(self._layer_map.values(), default=-1) + 1
            logger.info(f"Dependency analysis complete: {num_layers} execution layers.")
            for cycle in svc.detected_cycles:
                logger.warning(cycle)
            self.statusBar().showMessage(f"Dependencies: {num_layers} execution layers.")
        except Exception as exc:
            logger.error(f"Dependency analysis failed: {exc}")
        finally:
            self._stop_busy()

    def _on_map_overrides(self) -> None:
        src_conn = self._get_active_source()
        tgt_conns = self._get_active_targets()
        if not src_conn or not tgt_conns:
            return
        src = src_conn.get_tables()
        tgt = tgt_conns[0].get_tables()
        dlg = MappingDialog(src, tgt, self._config.table_overrides, self)
        if dlg.exec() == MappingDialog.DialogCode.Accepted:
            self._config.table_overrides = dlg.get_overrides()
            logger.info(f"Table overrides updated: {len(self._config.table_overrides)} manual mappings.")
            self._has_matched = True

    def _on_pump(self) -> None:
        source_name = self._selected_source_name() if hasattr(self, '_source_combo') else ""
        target_names = self._selected_target_names() if hasattr(self, '_targets_list') else []

        if not source_name or not self._registry.is_connected(source_name):
            QMessageBox.warning(self, "No Source", "Activate a source connection first.")
            return
        active_targets = [n for n in target_names if self._registry.is_connected(n)]
        if not active_targets:
            QMessageBox.warning(self, "No Targets", "Activate at least one target connection.")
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
                    return
            elif choice_dlg.choice == MANUAL:
                self._on_map_overrides()
                if not self._has_matched:
                    return
            else:
                return

        # Navigate to Migrate page
        self._nav_migrate.setChecked(True)
        self._stack.setCurrentIndex(2)

        dry = self._dry_run_cb.isChecked()
        if not dry:
            confirm = QMessageBox.question(
                self,
                "Confirm Migration",
                f"Migrate {len(selected)} table(s) from '{source_name}' to {len(active_targets)} target(s)?\n"
                "This will truncate and rewrite the target tables.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return

        # Build runtime config snapshot
        cfg = MigrationConfig(
            source_connection=source_name,
            target_connections=active_targets,
            table_overrides=self._config.table_overrides,
            column_overrides=self._config.column_overrides,
            selected_tables=selected,
            batch_size=self._batch_spin.value(),
            truncate_before_insert=True,
            disable_fk_during_migration=True,
            dry_run=dry,
        )

        self._progress_panel.reset(len(selected))
        self._pump_btn.setEnabled(False)
        self._stop_btn.setEnabled(False)
        self._migrate_info.set_log_mode(f"Migration — {'DRY RUN' if dry else 'LIVE'} · {len(selected)} tables")

        # Compute and display execution order before any data moves
        try:
            src_conn = self._registry.get_connector(source_name)
            _dep = DependencyService(src_conn)
            _layers = _dep.compute_layers(selected)
            _edges = sum(len(v) for v in _dep._graph.values())
            logger.info(f"FK graph: {_edges} dependency edge(s). {len(_layers)} execution layer(s).")
            for _i, _layer in enumerate(_layers):
                logger.info(f"  Layer {_i}: {', '.join(_layer)}")
        except Exception as _exc:
            logger.warning(f"Layer preview failed: {_exc}")

        # Run in background thread
        self._migration_thread = QThread()
        self._worker = _MigrationWorker(self._registry, source_name, active_targets, cfg)
        self._worker.moveToThread(self._migration_thread)

        self._migration_thread.started.connect(self._worker.run)
        self._worker.table_start.connect(self._progress_panel.on_table_start)
        self._worker.batch_done.connect(self._progress_panel.on_batch_done)
        self._worker.table_done.connect(self._progress_panel.on_table_done)
        self._worker.finished.connect(self._on_migration_finished)
        self._worker.finished.connect(self._migration_thread.quit)
        self._worker.fatal_error.connect(self._on_migration_fatal_error)

        self._migration_thread.start()
        self._stop_btn.setEnabled(True)
        self._start_busy(f"Migration running… {len(selected)} table(s)")
        logger.info(f"Migration started ({'DRY RUN' if dry else 'LIVE'}), {len(selected)} tables.")

    def _on_migration_fatal_error(self, message: str) -> None:
        """Called when the migration worker hits a hard-stop error (e.g. FK disable failed)."""
        self._stop_btn.setEnabled(False)
        self._stop_busy()
        QMessageBox.critical(self, "Migration Aborted", message)

    def _on_migration_finished(self, summaries) -> None:
        self._stop_btn.setEnabled(False)
        self._stop_busy()
        self._pump_btn.setEnabled(True)
        # summaries is list[MigrationSummary] from MultiTargetMigrationService
        if not summaries:
            logger.info("Migration finished with no results.")
            self.statusBar().showMessage("Migration finished (no results).")
            return
        # Use last summary for report (or aggregate in the future)
        summary = summaries[-1] if summaries else None
        if summary:
            logger.info(f"Migration finished: {summary}")
            self.statusBar().showMessage(f"Done: {summary}")
            self._last_summary = summary
            self._view_report_btn.setEnabled(True)
            self._update_pump_failed_btn(summary)
            dlg = MigrationResultsDialog(summary, self)
            dlg.repump_requested.connect(self._on_repump_tables)
            dlg.exec()

    def _on_stop(self) -> None:
        """Stop the currently running migration."""
        if self._worker:
            logger.info("Stop requested by user.")
            self._worker.cancel()
            self._stop_btn.setEnabled(False)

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
    # Config persistence
    # ------------------------------------------------------------------

    def _on_save_config(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Migration Config", "", "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            self._config.source_connection = self._selected_source_name()
            self._config.target_connections = self._selected_target_names()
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
            self._batch_spin.setValue(cfg.batch_size)
            self._dry_run_cb.setChecked(cfg.dry_run)
            logger.info(f"Config loaded from {path}")
        except Exception as exc:
            logger.error(f"Load config failed: {exc}")
            QMessageBox.critical(self, "Load Error", str(exc))
