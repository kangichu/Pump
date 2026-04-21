"""
Encrypted local credential storage for Pump connection profiles.

Passwords are XOR-encrypted with a keystream derived from a machine-local
random key stored in _pump.key.  The named profiles are kept in
_saved_connections.json.  Both files live in the project root next to main.py.

This is lightweight local-storage protection (not a network security
boundary).  The key never leaves the machine.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from pathlib import Path

_ROOT = Path(__file__).parent.parent.parent   # project root


class CredentialsStore:
    """Singleton-friendly encrypted profile store."""

    _KEY_FILE   = _ROOT / "_pump.key"
    _STORE_FILE = _ROOT / "_saved_connections.json"

    def __init__(self) -> None:
        self._key      = self._load_or_create_key()
        self._profiles = self._load_profiles()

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
    # Profile persistence
    # ------------------------------------------------------------------

    def _load_profiles(self) -> dict:
        try:
            if self._STORE_FILE.exists():
                return json.loads(self._STORE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
        return {}

    def _save_profiles(self) -> None:
        self._STORE_FILE.write_text(
            json.dumps(self._profiles, indent=2), encoding="utf-8"
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def list_profiles(self) -> list[str]:
        return sorted(self._profiles.keys())

    def save_profile(self, name: str, mysql: dict, pg: dict) -> None:
        """Persist a named profile.  Passwords are encrypted at rest."""
        self._profiles[name] = {
            "mysql": {**mysql, "password": self._encrypt(mysql.get("password", ""))},
            "pg":    {**pg,    "password": self._encrypt(pg.get("password", ""))},
        }
        self._save_profiles()

    def load_profile(self, name: str) -> tuple[dict, dict] | None:
        """Return (mysql_dict, pg_dict) with decrypted passwords, or None."""
        entry = self._profiles.get(name)
        if not entry:
            return None
        mysql = {**entry["mysql"], "password": self._decrypt(entry["mysql"].get("password", ""))}
        pg    = {**entry["pg"],    "password": self._decrypt(entry["pg"].get("password", ""))}
        return mysql, pg

    def delete_profile(self, name: str) -> None:
        if name in self._profiles:
            del self._profiles[name]
            self._save_profiles()
