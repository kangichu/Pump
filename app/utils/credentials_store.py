"""
Encrypted local credential storage for named database connections.

Passwords and SSH passwords are XOR-encrypted with a keystream derived
from a machine-local random key stored in _pump.key.  The connections are
kept in _saved_connections.json.  Both files live in the project root.

Storage format (v2):
{
  "_format": "v2",
  "Connection Name": {
    "db_type": "mysql" | "postgres",
    "host": "...", "port": 3306, "user": "...",
    "encrypted_password": "...",
    "database": "...", "schema": "public",
    "ssh": {
      "enabled": false, "host": "", "port": 22, "user": "",
      "auth_type": "password",
      "encrypted_password": "...",
      "key_path": "..."
    }
  }
}

On first load, a v1 file (keyed as {profile: {mysql: {...}, pg: {...}}}) is
auto-migrated: each pair becomes two separate connections named
"{profile} - MySQL" and "{profile} - PostgreSQL".
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from pathlib import Path

from app.models.connection import Connection
from app.models.ssh_config import SSHConfig

_ROOT = Path(__file__).parent.parent.parent   # project root


class CredentialsStore:
    """Encrypted named-connection store."""

    _KEY_FILE   = _ROOT / "_pump.key"
    _STORE_FILE = _ROOT / "_saved_connections.json"

    def __init__(self) -> None:
        self._key   = self._load_or_create_key()
        self._store = self._load_store()

    # ------------------------------------------------------------------
    # Key management
    # ------------------------------------------------------------------

    def _load_or_create_key(self) -> bytes:
        if self._KEY_FILE.exists():
            try:
                raw = base64.b64decode(self._KEY_FILE.read_bytes())
                if len(raw) == 32:
                    return raw
            except Exception:
                pass
        key = secrets.token_bytes(32)
        self._KEY_FILE.write_bytes(base64.b64encode(key))
        return key

    # ------------------------------------------------------------------
    # Encryption helpers (XOR keystream via SHA-256 chain)
    # ------------------------------------------------------------------

    def _keystream(self, length: int) -> bytes:
        stream = b""
        seed   = self._key
        while len(stream) < length:
            seed    = hashlib.sha256(seed).digest()
            stream += seed
        return stream[:length]

    def _encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        data = plaintext.encode("utf-8")
        ks   = self._keystream(len(data))
        return base64.b64encode(bytes(a ^ b for a, b in zip(data, ks))).decode("ascii")

    def _decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        try:
            cipher = base64.b64decode(ciphertext.encode("ascii"))
            ks     = self._keystream(len(cipher))
            return bytes(a ^ b for a, b in zip(cipher, ks)).decode("utf-8")
        except Exception:
            return ""

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load_store(self) -> dict:
        """Load v2 store, migrating from v1 if necessary."""
        try:
            if self._STORE_FILE.exists():
                data = json.loads(self._STORE_FILE.read_text(encoding="utf-8"))
                if data.get("_format") == "v2":
                    return data
                # v1 migration
                return self._migrate_v1(data)
        except Exception:
            pass
        return {"_format": "v2"}

    def _migrate_v1(self, old: dict) -> dict:
        """Convert legacy {profile: {mysql, pg}} format to v2."""
        new: dict = {"_format": "v2"}
        for profile_name, entry in old.items():
            if not isinstance(entry, dict):
                continue
            mysql = entry.get("mysql", {})
            pg    = entry.get("pg", {})
            if mysql and any(mysql.get(k) for k in ("host", "user", "database")):
                m_name = f"{profile_name} - MySQL"
                new[m_name] = {
                    "db_type": "mysql",
                    "host": mysql.get("host", "localhost"),
                    "port": int(mysql.get("port", 3306)),
                    "user": mysql.get("user", ""),
                    "encrypted_password": mysql.get("password", ""),  # already encrypted
                    "database": mysql.get("database", ""),
                    "schema": "public",
                    "ssh": _empty_ssh_dict(),
                }
            if pg and any(pg.get(k) for k in ("host", "user", "database")):
                p_name = f"{profile_name} - PostgreSQL"
                new[p_name] = {
                    "db_type": "postgres",
                    "host": pg.get("host", "localhost"),
                    "port": int(pg.get("port", 5432)),
                    "user": pg.get("user", ""),
                    "encrypted_password": pg.get("password", ""),
                    "database": pg.get("database", ""),
                    "schema": pg.get("schema", "public"),
                    "ssh": _empty_ssh_dict(),
                }
        # Persist the migrated store immediately
        self._STORE_FILE.write_text(json.dumps(new, indent=2), encoding="utf-8")
        return new

    def _save_store(self) -> None:
        self._STORE_FILE.write_text(
            json.dumps(self._store, indent=2), encoding="utf-8"
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def list_connections(self) -> list[str]:
        return sorted(k for k in self._store if k != "_format")

    # Back-compat alias used by old connection_dialog.py
    def list_profiles(self) -> list[str]:
        return self.list_connections()

    def save_connection(self, conn: Connection) -> None:
        """Persist a named connection.  Passwords are encrypted at rest."""
        ssh_dict = {
            "enabled": conn.ssh.enabled,
            "host": conn.ssh.host,
            "port": conn.ssh.port,
            "user": conn.ssh.user,
            "auth_type": conn.ssh.auth_type,
            "encrypted_password": self._encrypt(conn.ssh.password),
            "key_path": conn.ssh.key_path,
        }
        self._store[conn.name] = {
            "db_type": conn.db_type,
            "host": conn.host,
            "port": conn.port,
            "user": conn.user,
            "encrypted_password": self._encrypt(conn.password),
            "database": conn.database,
            "schema": conn.schema,
            "ssh": ssh_dict,
        }
        self._save_store()

    def load_connection(self, name: str) -> Connection | None:
        """Return a Connection with decrypted passwords, or None if not found."""
        entry = self._store.get(name)
        if not entry or not isinstance(entry, dict):
            return None
        ssh_raw = entry.get("ssh", {})
        ssh = SSHConfig(
            enabled=bool(ssh_raw.get("enabled", False)),
            host=ssh_raw.get("host", ""),
            port=int(ssh_raw.get("port", 22)),
            user=ssh_raw.get("user", ""),
            auth_type=ssh_raw.get("auth_type", "password"),
            password=self._decrypt(ssh_raw.get("encrypted_password", "")),
            key_path=ssh_raw.get("key_path", ""),
        )
        return Connection(
            name=name,
            db_type=entry.get("db_type", "mysql"),
            host=entry.get("host", "localhost"),
            port=int(entry.get("port", 3306)),
            user=entry.get("user", ""),
            password=self._decrypt(entry.get("encrypted_password", "")),
            database=entry.get("database", ""),
            schema=entry.get("schema", "public"),
            ssh=ssh,
        )

    def delete_connection(self, name: str) -> None:
        if name in self._store:
            del self._store[name]
            self._save_store()

    # Back-compat alias used by old connection_dialog.py
    def delete_profile(self, name: str) -> None:
        self.delete_connection(name)

    # ------------------------------------------------------------------
    # Legacy save_profile shim — kept so old SingleConnectionDialog code
    # does not break while we transition the UI.
    # ------------------------------------------------------------------

    def save_profile(self, name: str, mysql: dict, pg: dict) -> None:
        """Legacy API: save a paired MySQL+PostgreSQL profile as two connections."""
        from app.models.connection import Connection
        from app.models.ssh_config import SSHConfig
        if mysql and any(mysql.get(k) for k in ("host", "user", "database")):
            m = Connection(
                name=f"{name} - MySQL",
                db_type="mysql",
                host=mysql.get("host", "localhost"),
                port=int(mysql.get("port", 3306)),
                user=mysql.get("user", ""),
                password=mysql.get("password", ""),
                database=mysql.get("database", ""),
                schema="public",
            )
            self.save_connection(m)
        if pg and any(pg.get(k) for k in ("host", "user", "database")):
            p = Connection(
                name=f"{name} - PostgreSQL",
                db_type="postgres",
                host=pg.get("host", "localhost"),
                port=int(pg.get("port", 5432)),
                user=pg.get("user", ""),
                password=pg.get("password", ""),
                database=pg.get("database", ""),
                schema=pg.get("schema", "public"),
            )
            self.save_connection(p)

    def load_profile(self, name: str) -> tuple[dict, dict] | None:
        """Legacy API: try to load paired profile; looks for '{name} - MySQL' etc."""
        m = self.load_connection(f"{name} - MySQL")
        p = self.load_connection(f"{name} - PostgreSQL")
        if m is None and p is None:
            return None
        def _to_dict(c: Connection | None, default_port: int) -> dict:
            if c is None:
                return {"host": "localhost", "port": default_port, "user": "", "password": "", "database": "", "schema": "public"}
            return {"host": c.host, "port": c.port, "user": c.user, "password": c.password, "database": c.database, "schema": c.schema}
        return _to_dict(m, 3306), _to_dict(p, 5432)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _empty_ssh_dict() -> dict:
    return {"enabled": False, "host": "", "port": 22, "user": "", "auth_type": "password", "encrypted_password": "", "key_path": ""}
