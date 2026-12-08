"""Local credentials for the Plus module and package catalog."""

from __future__ import annotations

import os

from .plus import PROVIDERS


_SESSION: dict[str, str] = {}


def _keyring():
    import gi

    gi.require_version("Secret", "1")
    from gi.repository import Secret

    schema = Secret.Schema.new(
        "pl.aprus.apedi.Plus",
        Secret.SchemaFlags.NONE,
        {"credential": Secret.SchemaAttributeType.STRING},
    )
    return Secret, schema


def get(credential: str) -> str:
    if credential in _SESSION:
        return _SESSION[credential]
    try:
        secret, schema = _keyring()
        value = secret.password_lookup_sync(schema, {"credential": credential}, None)
        if value:
            return value
    except Exception:
        pass
    variable = next((env for provider, _label, env in PROVIDERS if provider == credential), None)
    return os.environ.get(variable, "") if variable else ""


def save(credential: str, value: str) -> bool:
    _SESSION[credential] = value
    try:
        secret, schema = _keyring()
        attributes = {"credential": credential}
        if value:
            return secret.password_store_sync(
                schema, attributes, secret.COLLECTION_DEFAULT,
                f"Apedi Plus ({credential})", value, None,
            )
        secret.password_clear_sync(schema, attributes, None)
        return True
    except Exception:
        return False
