"""
SSH tunnel configuration for remote database connections.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class SSHConfig:
    enabled: bool = False
    host: str = ""
    port: int = 22
    user: str = ""
    auth_type: Literal["password", "key"] = "password"
    password: str = ""          # used when auth_type == "password"
    key_path: str = ""          # path to private key file; stored as plaintext

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "auth_type": self.auth_type,
            "password": self.password,
            "key_path": self.key_path,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SSHConfig":
        return cls(
            enabled=bool(d.get("enabled", False)),
            host=d.get("host", ""),
            port=int(d.get("port", 22)),
            user=d.get("user", ""),
            auth_type=d.get("auth_type", "password"),
            password=d.get("password", ""),
            key_path=d.get("key_path", ""),
        )
