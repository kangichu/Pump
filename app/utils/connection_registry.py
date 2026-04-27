"""
ConnectionRegistry — manages all named database connections.

Maintains a cache of live BaseConnector instances keyed by connection name.
The registry reads/writes named connections via CredentialsStore and
instantiates the correct connector type (MySQL or PostgreSQL) based on
Connection.db_type.  SSH tunnels are handled transparently by the connectors.
"""
from __future__ import annotations

from app.database.base_connector import BaseConnector
from app.models.connection import Connection
from app.utils.credentials_store import CredentialsStore
from app.utils.logger import logger


class ConnectionRegistry:
    """
    Singleton-friendly registry for named database connections.

    Usage:
        registry = ConnectionRegistry()
        conn = registry.connect("My Prod MySQL")   # opens + caches
        connector = registry.get_connector("My Prod MySQL")
        registry.disconnect("My Prod MySQL")
    """

    def __init__(self) -> None:
        self._store = CredentialsStore()
        self._active: dict[str, BaseConnector] = {}

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def connect(self, name: str) -> BaseConnector:
        """Connect to the named connection and cache the connector.
        Returns the cached instance if already connected."""
        if name in self._active and self._active[name].is_connected:
            return self._active[name]

        conn = self._store.load_connection(name)
        if conn is None:
            raise KeyError(f"Connection '{name}' not found in store.")

        connector = self._make_connector(conn)
        connector.connect()
        self._active[name] = connector
        logger.info(f"Connected: {name} ({conn.db_type}@{conn.host}:{conn.port}/{conn.database})")
        return connector

    def disconnect(self, name: str) -> None:
        """Disconnect and remove a named connection from the cache."""
        if name in self._active:
            try:
                self._active[name].disconnect()
            except Exception as exc:
                logger.warning(f"Error disconnecting '{name}': {exc}")
            del self._active[name]
            logger.info(f"Disconnected: {name}")

    def disconnect_all(self) -> None:
        """Disconnect all cached connections."""
        for name in list(self._active.keys()):
            self.disconnect(name)

    def get_connector(self, name: str) -> BaseConnector:
        """Return the cached connector for *name*, or raise if not connected."""
        connector = self._active.get(name)
        if connector is None or not connector.is_connected:
            raise RuntimeError(
                f"Connection '{name}' is not active. Call connect() first."
            )
        return connector

    def is_connected(self, name: str) -> bool:
        connector = self._active.get(name)
        return connector is not None and connector.is_connected

    # ------------------------------------------------------------------
    # Connection definition management (delegates to CredentialsStore)
    # ------------------------------------------------------------------

    def list_connections(self) -> list[str]:
        """Return all saved connection names."""
        return self._store.list_connections()

    def get_all_connections(self) -> list[Connection]:
        """Return all saved Connection definitions (with decrypted passwords)."""
        result = []
        for name in self._store.list_connections():
            conn = self._store.load_connection(name)
            if conn is not None:
                result.append(conn)
        return result

    def get_connection(self, name: str) -> Connection | None:
        return self._store.load_connection(name)

    def save_connection(self, conn: Connection) -> None:
        self._store.save_connection(conn)

    def delete_connection(self, name: str) -> None:
        """Disconnect if active, then delete from store."""
        self.disconnect(name)
        self._store.delete_connection(name)

    def rename_connection(self, old_name: str, new_conn: Connection) -> None:
        """Save under new name and remove old entry (disconnect first if needed)."""
        self.disconnect(old_name)
        self._store.delete_connection(old_name)
        self._store.save_connection(new_conn)

    # ------------------------------------------------------------------
    # Factory
    # ------------------------------------------------------------------

    def _make_connector(self, conn: Connection) -> BaseConnector:
        if conn.db_type == "mysql":
            from app.database.mysql_connector import MySQLConnector
            return MySQLConnector(
                host=conn.host,
                port=conn.port,
                user=conn.user,
                password=conn.password,
                database=conn.database,
                ssh_config=conn.ssh if conn.ssh.enabled else None,
            )
        elif conn.db_type == "postgres":
            from app.database.postgres_connector import PostgresConnector
            return PostgresConnector(
                host=conn.host,
                port=conn.port,
                user=conn.user,
                password=conn.password,
                database=conn.database,
                schema=conn.schema,
                ssh_config=conn.ssh if conn.ssh.enabled else None,
            )
        else:
            raise ValueError(f"Unknown db_type: {conn.db_type!r}")

    def db_type_of(self, name: str) -> str:
        """Return the db_type for a named connection ('mysql' or 'postgres')."""
        conn = self._store.load_connection(name)
        if conn is None:
            raise KeyError(f"Connection '{name}' not found.")
        return conn.db_type
