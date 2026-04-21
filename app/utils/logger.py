"""
Dual-sink logger: rotating file log + Qt signal for live UI output.

Usage:
    logger = AppLogger()
    logger.info("Migration started")
    logger.error("Failed row", exc_info=True)

    # Wire Qt signal to a slot in the UI:
    logger.log_signal.connect(my_log_panel.append_line)
"""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

try:
    from PySide6.QtCore import QObject, Signal

    class _SignalCarrier(QObject):
        log_signal = Signal(str, str)   # (level, message)

    _QT_AVAILABLE = True
except ImportError:
    _QT_AVAILABLE = False

LOG_DIR = Path(__file__).resolve().parent.parent.parent / "logs"


class AppLogger:
    """
    Centralised logger with rotating file output and optional Qt signal emission.

    Parameters
    ----------
    name : str
        Logger name (appears in log records).
    log_dir : Path | None
        Directory for log files. Defaults to <project_root>/logs/.
    """

    def __init__(self, name: str = "pump", log_dir: Path | None = None) -> None:
        self._log_dir = log_dir or LOG_DIR
        self._log_dir.mkdir(parents=True, exist_ok=True)

        self._logger = logging.getLogger(name)
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False

        if not self._logger.handlers:
            self._setup_file_handler()
            self._setup_console_handler()

        self._qt_carrier: "_SignalCarrier | None" = None
        if _QT_AVAILABLE:
            self._qt_carrier = _SignalCarrier()

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def _setup_file_handler(self) -> None:
        log_file = self._log_dir / "pump.log"
        handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        self._logger.addHandler(handler)

    def _setup_console_handler(self) -> None:
        handler = logging.StreamHandler()
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        self._logger.addHandler(handler)

    # ------------------------------------------------------------------
    # Qt signal wiring
    # ------------------------------------------------------------------

    @property
    def log_signal(self):
        """PySide6 Signal(str, str) emitted as (level, message). None if Qt unavailable."""
        if self._qt_carrier:
            return self._qt_carrier.log_signal
        return None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def debug(self, msg: str, **kwargs) -> None:
        self._logger.debug(msg, **kwargs)
        self._emit("DEBUG", msg)

    def info(self, msg: str, **kwargs) -> None:
        self._logger.info(msg, **kwargs)
        self._emit("INFO", msg)

    def warning(self, msg: str, **kwargs) -> None:
        self._logger.warning(msg, **kwargs)
        self._emit("WARNING", msg)

    def error(self, msg: str, **kwargs) -> None:
        self._logger.error(msg, **kwargs)
        self._emit("ERROR", msg)

    def critical(self, msg: str, **kwargs) -> None:
        self._logger.critical(msg, **kwargs)
        self._emit("CRITICAL", msg)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _emit(self, level: str, msg: str) -> None:
        if self._qt_carrier:
            self._qt_carrier.log_signal.emit(level, msg)


# Module-level singleton used throughout the application
logger = AppLogger()
