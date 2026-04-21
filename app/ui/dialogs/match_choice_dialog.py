"""
MatchChoiceDialog — shown when the user clicks "Pump Data" without first matching.

Presents three options:
  • Auto-Match Now   — runs MatchingService automatically
  • Manual Mapping   — opens MappingDialog for manual overrides
  • Cancel           — aborts pump
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

AUTO   = "auto"
MANUAL = "manual"
CANCEL = "cancel"

_SS = """
QDialog {
    background: #1e2130;
    color: #c8d0e0;
}
QPushButton {
    padding: 8px 22px;
    border-radius: 5px;
    font-size: 13px;
    border: 1px solid #3a3f60;
    background: #2e3250;
    color: #c8d0e0;
}
QPushButton:hover { background: #383d60; }
QPushButton#AutoBtn {
    background: #0078d4; color: white; border: none; font-weight: bold;
}
QPushButton#AutoBtn:hover { background: #006abc; }
QPushButton#CancelBtn { color: #888; }
QLabel { color: #9aa0b4; }
"""


class MatchChoiceDialog(QDialog):
    """
    Blocking dialog that asks whether to auto-match or manually map
    before pumping data.

    After exec(), read `.choice` — one of AUTO, MANUAL, or CANCEL.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tables Not Matched")
        self.setStyleSheet(_SS)
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        self.setFixedWidth(440)

        self.choice = CANCEL

        icon = QLabel("⚠️")
        icon.setStyleSheet("font-size: 36px;")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)

        msg = QLabel(
            "<b>Tables have not been matched yet.</b><br><br>"
            "Before pumping data, you need to define how source tables in <b>MySQL</b> "
            "map to target tables in <b>PostgreSQL</b>.<br><br>"
            "Choose an option:"
        )
        msg.setWordWrap(True)
        msg.setTextFormat(Qt.TextFormat.RichText)
        msg.setStyleSheet("color: #aab4cc; line-height: 1.5;")

        auto_btn = QPushButton("⚡  Auto-Match Now")
        auto_btn.setObjectName("AutoBtn")
        auto_btn.setFixedHeight(38)
        auto_btn.clicked.connect(self._on_auto)

        manual_btn = QPushButton("✏️  Manual Mapping…")
        manual_btn.setFixedHeight(38)
        manual_btn.clicked.connect(self._on_manual)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("CancelBtn")
        cancel_btn.clicked.connect(self.reject)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addWidget(auto_btn)
        btn_row.addWidget(manual_btn)
        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(16)
        root.addWidget(icon)
        root.addWidget(msg)
        root.addLayout(btn_row)

    def _on_auto(self) -> None:
        self.choice = AUTO
        self.accept()

    def _on_manual(self) -> None:
        self.choice = MANUAL
        self.accept()
