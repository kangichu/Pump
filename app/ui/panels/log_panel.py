"""
LogPanel — auto-scrolling, color-coded log viewer.
Connects to AppLogger's Qt signal and also accepts direct append calls.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

LEVEL_COLORS: dict[str, str] = {
    "DEBUG": "#888888",
    "INFO": "#cccccc",
    "WARNING": "#f0ad4e",
    "ERROR": "#d9534f",
    "CRITICAL": "#ff0000",
}


class LogPanel(QWidget):
    """Read-only scrolling log panel with per-severity colour coding."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        self._view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._view.setMaximumBlockCount(5000)   # prevent memory creep

        clear_btn = QPushButton("Clear")
        clear_btn.setFixedWidth(80)
        clear_btn.clicked.connect(self._view.clear)

        toolbar = QHBoxLayout()
        toolbar.addStretch()
        toolbar.addWidget(clear_btn)

        root = QVBoxLayout(self)
        root.addLayout(toolbar)
        root.addWidget(self._view)

        # Dark background
        self._view.setStyleSheet(
            "QPlainTextEdit { background: #1e1e1e; color: #cccccc; "
            "font-family: Consolas, Menlo, monospace; font-size: 12px; }"
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def connect_logger(self, app_logger) -> None:
        """Wire `app_logger.log_signal` to this panel."""
        sig = app_logger.log_signal
        if sig is not None:
            sig.connect(self._on_log)

    @Slot(str, str)
    def _on_log(self, level: str, message: str) -> None:
        self.append_line(level, message)

    def append_line(self, level: str, message: str) -> None:
        """Append a line with the appropriate colour for *level*."""
        colour = LEVEL_COLORS.get(level.upper(), "#cccccc")
        cursor = self._view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        fmt = QTextCharFormat()
        fmt.setForeground(QColor(colour))
        cursor.setCharFormat(fmt)
        cursor.insertText(f"[{level}] {message}\n")

        # Auto-scroll to bottom
        self._view.setTextCursor(cursor)
        self._view.ensureCursorVisible()
