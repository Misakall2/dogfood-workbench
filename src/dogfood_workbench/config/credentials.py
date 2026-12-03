"""Cross-platform credential store using OS keyring with env var fallback.

Secrets are never written into config.toml or state.json.
"""

from __future__ import annotations

import os

import keyring
from keyring.errors import KeyringError

SERVICE_NAME = "dogfood-workbench"


class CredentialStore:
    """Resolve secrets from environment variables first, then OS keyring."""

    def __init__(self, service_name: str = SERVICE_NAME) -> None:
        self.service_name = service_name

    def get_secret(self, key: str, env_var: str | None = None) -> str | None:
        if env_var:
            val = os.environ.get(env_var)
            if val:
                return val.strip()
        try:
            val = keyring.get_password(self.service_name, key)
            return val.strip() if val else None
        except KeyringError:
            return None

    def set_secret(self, key: str, value: str) -> None:
        keyring.set_password(self.service_name, key, value)

    def delete_secret(self, key: str) -> None:
        try:
            keyring.delete_password(self.service_name, key)
        except KeyringError:
            pass

    def has_secret(self, key: str, env_var: str | None = None) -> bool:
        return bool(self.get_secret(key, env_var=env_var))
