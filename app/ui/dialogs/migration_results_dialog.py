"""
MigrationResultsDialog — post-migration row-count verification table.

Opens automatically after migration finishes. Compares:
  • MySQL row counts (captured during migration)
  • PostgreSQL row counts (queried after migration)

Status per row:
  ✓  OK       — PG rows == MySQL rows (or both 0)
  ⚠  Empty    — PG rows == 0 but MySQL rows > 0
  ✗  Mismatch — PG rows > 0 but < MySQL rows
  ✗  Failed   — table appears in failed_tables list
  ⏭  Skipped  — no target table was matched
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

_SS = """
QDialog { background: #1a1d2e; color: #c8d0e0; }
QTableWidget {
    background: #1e2130;
    gridline-color: #252840;
    border: none;
    color: #c8d0e0;
    font-size: 12px;
}
QTableWidget::item { padding: 4px 8px; }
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
    padding: 6px 18px; font-size: 13px;
}
QPushButton:hover { background: #383d60; }
QPushButton#CloseBtn { background: #0078d4; color: white; border: none; font-weight: bold; }
QPushButton#CloseBtn:hover { background: #006abc; }
QLabel { color: #9aa0b4; }
"""

_GREEN  = "#1a3a22"
_AMBER  = "#3a2e00"
_RED    = "#3a1a1a"
_SKIP   = "#252535"
_FG_OK  = "#28a745"
_FG_WRN = "#f0a500"
_FG_ERR = "#dc3545"
_FG_SKP = "#555568"


def _item(text: str, fg: str = "#c8d0e0", bg: str = "#1e2130") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setForeground(Qt.GlobalColor.white)  # overridden by delegate; set via setForeground below
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    from PySide6.QtGui import QColor, QBrush
    it.setForeground(QBrush(QColor(fg)))
    it.setBackground(QBrush(QColor(bg)))
    return it


class MigrationResultsDialog(QDialog):
    """
    Shows per-table migration results with row-count comparison.

    Parameters
    ----------
    summary : MigrationSummary
        Completed summary with mysql_row_counts, pg_row_counts, tgt_table_map.
    parent : QWidget, optional
    """

    repump_requested = Signal(list)   # list[str] of source table names

    def __init__(self, summary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Migration Results")
        self.setMinimumSize(920, 520)
        self.setStyleSheet(_SS)
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        self._summary = summary
        self._problem_tables: list[str] = []   # populated in _populate
        self._build_ui()

    def _build_ui(self) -> None:
        s = self._summary

        # ── Header stats ──────────────────────────────────────────────
        ok = s.tables_succeeded - len([
            t for t in s.tgt_table_map
            if s.pg_row_counts.get(t, 0) == 0 and s.mysql_row_counts.get(t, 0) > 0
        ])
        empty   = sum(1 for t in s.tgt_table_map
                      if s.pg_row_counts.get(t, 0) == 0
                      and s.mysql_row_counts.get(t, 0) > 0)
        mismatch = sum(1 for t in s.tgt_table_map
                       if 0 < s.pg_row_counts.get(t, 0) < s.mysql_row_counts.get(t, 0))
        failed   = s.tables_failed
        total    = s.tables_attempted

        summary_text = (
            f"<b>Migration complete.</b> &nbsp; "
            f"<span style='color:{_FG_OK}'>{s.tables_succeeded}/{total} succeeded</span>"
            f" &nbsp;|&nbsp; "
            f"<span style='color:{_FG_WRN}'>{empty} empty</span>"
            f" &nbsp;|&nbsp; "
            f"<span style='color:{_FG_ERR}'>{mismatch} mismatch, {failed} failed</span>"
            f" &nbsp;|&nbsp; "
            f"Rows: {s.rows_migrated:,} migrated, {s.rows_failed:,} failed"
        )
        hdr = QLabel(summary_text)
        hdr.setTextFormat(Qt.TextFormat.RichText)
        hdr.setStyleSheet("font-size: 13px; padding: 4px 0;")
        hdr.setWordWrap(True)

        # ── Table ─────────────────────────────────────────────────────
        cols = ["Source Table", "Target Table", "MySQL Rows", "PG Rows", "Status", "Action"]
        self._tbl = QTableWidget(0, len(cols))
        self._tbl.setHorizontalHeaderLabels(cols)
        self._tbl.verticalHeader().setVisible(False)
        hh = self._tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self._tbl.setAlternatingRowColors(False)
        self._tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

        # ── Buttons ───────────────────────────────────────────────────
        copy_btn = QPushButton("Copy Report")
        copy_btn.clicked.connect(self._copy_report)

        self._repump_all_btn = QPushButton("↻  Repump All Issues")
        self._repump_all_btn.setToolTip("Re-pump all Empty, Mismatch, and Failed tables")
        self._repump_all_btn.setEnabled(False)
        self._repump_all_btn.setStyleSheet(
            "QPushButton { background: #6b2f0a; color: #f0c080; border: 1px solid #a04010; "
            "border-radius: 4px; padding: 6px 14px; font-weight: bold; } "
            "QPushButton:hover { background: #8a3a0c; } "
            "QPushButton:disabled { background: #2a2a3a; color: #555; border-color: #333; }"
        )
        self._repump_all_btn.clicked.connect(self._on_repump_all)

        self._populate()

        close_btn = QPushButton("Close")
        close_btn.setObjectName("CloseBtn")
        close_btn.setFixedHeight(34)
        close_btn.clicked.connect(self.accept)

        btn_row = QHBoxLayout()
        btn_row.addWidget(copy_btn)
        btn_row.addWidget(self._repump_all_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        root.addWidget(hdr)
        root.addWidget(self._tbl, stretch=1)
        root.addLayout(btn_row)

    def _populate(self) -> None:
        s = self._summary
        tbl = self._tbl
        self._problem_tables = []

        # Build full row list: matched + skipped + failed-only
        all_src = set(s.mysql_row_counts.keys()) | set(s.failed_tables) | set(s.tgt_table_map.keys())

        rows_data = []
        for src in sorted(all_src):
            tgt = s.tgt_table_map.get(src)
            m_cnt = s.mysql_row_counts.get(src, 0)
            p_cnt = s.pg_row_counts.get(src, 0)
            failed = src in s.failed_tables
            is_problem = False

            if failed:
                status, fg, bg = "✗  Failed", _FG_ERR, _RED
                is_problem = True
            elif tgt is None:
                status, fg, bg = "⏭  Skipped", _FG_SKP, _SKIP
            elif p_cnt == 0 and m_cnt > 0:
                status, fg, bg = "⚠  Empty", _FG_WRN, _AMBER
                is_problem = True
            elif 0 < p_cnt < m_cnt:
                status, fg, bg = "✗  Mismatch", _FG_ERR, _RED
                is_problem = True
            else:
                status, fg, bg = "✓  OK", _FG_OK, _GREEN

            if is_problem:
                self._problem_tables.append(src)

            rows_data.append((src, tgt or "—", m_cnt, p_cnt, status, fg, bg, is_problem))

        tbl.setRowCount(len(rows_data))
        for row_idx, (src, tgt, m, p, sts, fg, bg, is_problem) in enumerate(rows_data):
            tbl.setItem(row_idx, 0, _item(src, fg=fg, bg=bg))
            tbl.setItem(row_idx, 1, _item(tgt, fg=fg, bg=bg))
            tbl.setItem(row_idx, 2, _item(f"{m:,}", fg=fg, bg=bg))
            tbl.setItem(row_idx, 3, _item(f"{p:,}", fg=fg, bg=bg))
            tbl.setItem(row_idx, 4, _item(sts, fg=fg, bg=bg))
            tbl.setRowHeight(row_idx, 28)
            if is_problem:
                btn = QPushButton("↻")
                btn.setToolTip(f"Repump '{src}'")
                btn.setFixedWidth(36)
                btn.setStyleSheet(
                    "QPushButton { background: #6b2f0a; color: #f0c080; border: 1px solid #a04010; "
                    "border-radius: 3px; font-weight: bold; padding: 2px 4px; } "
                    "QPushButton:hover { background: #8a3a0c; }"
                )
                src_capture = src
                btn.clicked.connect(
                    lambda _=False, t=src_capture: self._on_repump_single(t)
                )
                tbl.setCellWidget(row_idx, 5, btn)
            else:
                tbl.setItem(row_idx, 5, _item("", bg=bg))

        if self._problem_tables:
            self._repump_all_btn.setEnabled(True)
            self._repump_all_btn.setText(f"↻  Repump All Issues  ({len(self._problem_tables)})")

    def _on_repump_single(self, table: str) -> None:
        self.repump_requested.emit([table])
        self.accept()

    def _on_repump_all(self) -> None:
        if self._problem_tables:
            self.repump_requested.emit(list(self._problem_tables))
            self.accept()

    def _copy_report(self) -> None:
        from PySide6.QtWidgets import QApplication
        s = self._summary
        lines = ["Source Table\tTarget Table\tMySQL Rows\tPG Rows\tStatus"]
        for src in sorted(set(s.mysql_row_counts) | set(s.failed_tables) | set(s.tgt_table_map)):
            tgt = s.tgt_table_map.get(src, "—")
            m = s.mysql_row_counts.get(src, 0)
            p = s.pg_row_counts.get(src, 0)
            if src in s.failed_tables:
                sts = "Failed"
            elif tgt == "—":
                sts = "Skipped"
            elif p == 0 and m > 0:
                sts = "Empty"
            elif 0 < p < m:
                sts = "Mismatch"
            else:
                sts = "OK"
            lines.append(f"{src}\t{tgt}\t{m}\t{p}\t{sts}")
        QApplication.clipboard().setText("\n".join(lines))
