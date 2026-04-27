"""
Pump — MySQL → PostgreSQL Migration Tool
Entry point.

GUI mode (default):
    python main.py

CLI mode (headless, requires a saved config):
    python main.py --cli --config migration.json [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure the project root is on the Python path so 'app.*' imports work
sys.path.insert(0, str(Path(__file__).resolve().parent))


def run_gui() -> None:
    from PySide6.QtWidgets import QApplication
    from app.ui.splash_screen import SplashScreen
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Pump")
    app.setOrganizationName("Tandish")

    splash = SplashScreen()
    splash.show()
    app.processEvents()

    splash.set_message("Loading connectors…")
    from app.database import mysql_connector, postgres_connector  # noqa: F401

    splash.set_message("Loading services…")
    from app.services import migration_service, dependency_service  # noqa: F401

    splash.set_message("Building UI…")
    window = MainWindow()

    splash.finish(window)
    window.show()
    sys.exit(app.exec())


def run_cli(config_path: str, dry_run: bool) -> None:
    """Headless migration from a saved JSON config."""
    from app.database.mysql_connector import MySQLConnector
    from app.database.postgres_connector import PostgresConnector
    from app.models.migration_config import MigrationConfig
    from app.services.migration_service import MigrationService
    from app.utils.logger import logger

    logger.info(f"[CLI] Loading config from {config_path}")
    cfg = MigrationConfig.load(config_path)
    if dry_run:
        cfg.dry_run = True

    mysql = MySQLConnector(
        cfg.mysql.host, cfg.mysql.port,
        cfg.mysql.user, cfg.mysql.password, cfg.mysql.database,
    )
    postgres = PostgresConnector(
        cfg.postgres.host, cfg.postgres.port,
        cfg.postgres.user, cfg.postgres.password, cfg.postgres.database,
        schema=cfg.postgres.schema,
    )

    try:
        mysql.connect()
        postgres.connect()
    except Exception as exc:
        logger.error(f"[CLI] Connection failed: {exc}")
        sys.exit(1)

    svc = MigrationService(mysql, postgres, cfg)
    try:
        summary = svc.run()
        logger.info(f"[CLI] {summary}")
        print(summary)
    finally:
        mysql.disconnect()
        postgres.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pump — MySQL to PostgreSQL migration tool"
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Run in headless CLI mode (requires --config)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="",
        help="Path to a saved migration JSON config file",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate migration without writing any rows (CLI mode only)",
    )
    args = parser.parse_args()

    if args.cli:
        if not args.config:
            print("ERROR: --cli mode requires --config <path>", file=sys.stderr)
            sys.exit(1)
        run_cli(args.config, args.dry_run)
    else:
        run_gui()


if __name__ == "__main__":
    main()
