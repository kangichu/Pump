"""
Named database connection definition.

A Connection captures everything needed to open a single database
connection (direct TCP or through an SSH tunnel).  Connections are
stored in CredentialsStore and referenced by name in MigrationConfig.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.models.ssh_config import SSHConfig


@dataclass
class Connection:
    name: str = ""
    db_type: Literal["mysql", "postgres"] = "mysql"

    # ── Database credentials ───────────────────────────────────────────
    host: str = "localhost"
    port: int = 3306
    user: str = ""
    password: str = ""          # stored encrypted in CredentialsStore
    database: str = ""
    schema: str = "public"      # PostgreSQL only

    # ── Optional SSH tunnel ────────────────────────────────────────────
    ssh: SSHConfig = field(default_factory=SSHConfig)

    # ------------------------------------------------------------------
    # Serialization (passwords are excluded — CredentialsStore handles
    # encryption; the caller must inject the decrypted password back in)
    # ------------------------------------------------------------------

    def to_dict(self, *, include_password: bool = False) -> dict:
        d = {
            "name": self.name,
            "db_type": self.db_type,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "database": self.database,
            "schema": self.schema,
            "ssh": self.ssh.to_dict(),
        }
        if include_password:
            d["password"] = self.password
            if "ssh" in d:
                d["ssh"]["password"] = self.ssh.password
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Connection":
        ssh_raw = d.get("ssh", {})
        return cls(
            name=d.get("name", ""),
            db_type=d.get("db_type", "mysql"),
            host=d.get("host", "localhost"),
            port=int(d.get("port", 3306)),
            user=d.get("user", ""),
            password=d.get("password", ""),
            database=d.get("database", ""),
            schema=d.get("schema", "public"),
            ssh=SSHConfig.from_dict(ssh_raw) if ssh_raw else SSHConfig(),
        )
