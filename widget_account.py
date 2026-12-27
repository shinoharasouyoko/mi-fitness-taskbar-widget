"""Account selection shared by the widget and the local QR login helper."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass

from mi_fitness_mcp.auth import load_mi_fitness_token
from mi_fitness_mcp.config import load_config
from mi_fitness_mcp.security import load_api_key_secret


@dataclass(frozen=True, repr=False)
class Account:
    user_id: str
    token: str
    region: str


class MultipleAccounts(Exception):
    """The dashboard has used more than one active QR account."""


def widget_account() -> Account | None:
    cfg = load_config()
    uid, token = load_mi_fitness_token()
    if uid and token:
        return Account(uid, token, cfg.region)
    # Never replace a configured or incomplete default account with a QR login.
    if uid or token or cfg.mode != "not_configured" or not cfg.database_path.is_file():
        return None

    # v0.6.5 stores dashboard logins separately. Only consider activated QR
    # records. The secret stays in the OS keyring, not in widget.ini.
    uri = cfg.database_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='api_keys'").fetchone():
            return None
        rows = db.execute(
            "SELECT user_id, region, key FROM api_keys "
            "WHERE label='qr-login' AND revoked=0 AND last_used_at IS NOT NULL "
            "ORDER BY last_used_at DESC, created_at DESC"
        ).fetchall()
    if not rows:
        return None
    if len({(uid, region) for uid, region, _ in rows}) != 1:
        raise MultipleAccounts
    uid, region, key = rows[0]
    if not uid or not region or not key:
        return None
    token = load_api_key_secret(key)
    return Account(uid, token, region) if token else None
