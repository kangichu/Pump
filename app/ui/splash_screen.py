"""
SplashScreen — shown while MainWindow loads.

Displays a branded splash with app name, version, and a short loading message.
Closes automatically once the main window is ready.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QSplashScreen, QApplication


class SplashScreen(QSplashScreen):
    """
    Branded splash screen for the Pump tool.

    Usage
    -----
        splash = SplashScreen()
        splash.show()
        app.processEvents()
        # ... do your heavy init ...
        splash.finish(main_window)
    """

    WIDTH  = 560
    HEIGHT = 320

    # Colour palette (matches the dark UI theme)
    _BG_TOP    = QColor("#12152a")
    _BG_BOT    = QColor("#1a1d2e")
    _ACCENT    = QColor("#0078d4")
    _ACCENT2   = QColor("#00b4d8")
    _TEXT_MAIN = QColor("#e8eaf0")
    _TEXT_SUB  = QColor("#7080a8")
    _TEXT_VER  = QColor("#9aa0b4")
    _BORDER    = QColor("#2a2f50")

    def __init__(self) -> None:
        from PySide6.QtGui import QPixmap
        px = QPixmap(self.WIDTH, self.HEIGHT)
        px.fill(Qt.GlobalColor.transparent)
        super().__init__(px, Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self._message = "Starting…"

        # Draw the initial frame
        self._redraw()

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    def set_message(self, text: str) -> None:
        """Update the status line and repaint."""
        self._message = text
        self._redraw()
        QApplication.processEvents()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _redraw(self) -> None:
        from PySide6.QtGui import QPixmap
        px = QPixmap(self.WIDTH, self.HEIGHT)
        px.fill(Qt.GlobalColor.transparent)

        p = QPainter(px)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        W, H = self.WIDTH, self.HEIGHT

        # ── Background gradient ───────────────────────────────────────
        grad = QLinearGradient(0, 0, 0, H)
        grad.setColorAt(0.0, self._BG_TOP)
        grad.setColorAt(1.0, self._BG_BOT)
        path = QPainterPath()
        path.addRoundedRect(0, 0, W, H, 14, 14)
        p.fillPath(path, grad)

        # ── Border ────────────────────────────────────────────────────
        p.setPen(QPen(self._BORDER, 1.5))
        p.drawPath(path)

        # ── Accent stripe (top) ───────────────────────────────────────
        stripe_grad = QLinearGradient(0, 0, W, 0)
        stripe_grad.setColorAt(0.0, self._ACCENT)
        stripe_grad.setColorAt(1.0, self._ACCENT2)
        stripe_path = QPainterPath()
        stripe_path.addRoundedRect(0, 0, W, 5, 3, 3)
        p.fillPath(stripe_path, stripe_grad)

        # ── Pump "P" icon (circle + letter) ──────────────────────────
        cx, cy, r = 56, 120, 30
        icon_grad = QLinearGradient(cx - r, cy - r, cx + r, cy + r)
        icon_grad.setColorAt(0.0, self._ACCENT)
        icon_grad.setColorAt(1.0, self._ACCENT2)
        p.setBrush(icon_grad)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(cx - r, cy - r, r * 2, r * 2)

        font_icon = QFont("Segoe UI", 22, QFont.Weight.Bold)
        p.setFont(font_icon)
        p.setPen(QPen(QColor("#ffffff")))
        p.drawText(cx - r, cy - r, r * 2, r * 2, Qt.AlignmentFlag.AlignCenter, "P")

        # ── App title ─────────────────────────────────────────────────
        font_title = QFont("Segoe UI", 34, QFont.Weight.Bold)
        p.setFont(font_title)
        p.setPen(QPen(self._TEXT_MAIN))
        p.drawText(100, 80, W - 110, 70, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Pump")

        # ── Subtitle ──────────────────────────────────────────────────
        font_sub = QFont("Segoe UI", 12)
        p.setFont(font_sub)
        p.setPen(QPen(self._TEXT_SUB))
        p.drawText(102, 130, W - 120, 30, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "Database Migration Tool")

        # ── Divider ───────────────────────────────────────────────────
        p.setPen(QPen(self._BORDER, 1))
        p.drawLine(30, 185, W - 30, 185)

        # ── Status message ────────────────────────────────────────────
        font_status = QFont("Segoe UI", 10)
        p.setFont(font_status)
        p.setPen(QPen(self._TEXT_VER))
        p.drawText(30, 195, W - 60, 30, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self._message)

        # ── Version / credit ──────────────────────────────────────────
        font_ver = QFont("Segoe UI", 9)
        p.setFont(font_ver)
        p.setPen(QPen(self._TEXT_SUB))
        p.drawText(30, H - 36, W - 60, 24, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "Tandish Housing Platform")
        p.drawText(30, H - 36, W - 60, 24, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   "v1.0")

        p.end()

        self.setPixmap(px)
