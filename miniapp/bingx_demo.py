"""VST-only balance reader. No live fallback and no exchange writes."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

import requests
from cryptography.fernet import InvalidToken

if __package__:
    from .bingx_account import AccountUnavailable, _cipher
else:
    from bingx_account import AccountUnavailable, _cipher

_PURPOSE = "bingx-vst-balance-v1"
_HOST = "https://open-api-vst.bingx.com"
_BALANCE_PATH = "/openApi/swap/v3/user/balance"
_CACHE_TTL = timedelta(seconds=30)


class DemoBalanceUnavailable(RuntimeError):
    pass


def _seal(user_id, key, secret):
    try:
        # A distinct envelope prevents swapping demo and live credentials, even
        # though the application's existing encryption key protects both tables.
        data = {"purpose": _PURPOSE, "subject": int(user_id), "vst_access": [key, secret]}
        return _cipher().encrypt(json.dumps(data).encode()).decode()
    except AccountUnavailable:
        raise DemoBalanceUnavailable("demo_encryption_unavailable") from None


def _unseal(user_id, token):
    try:
        data = json.loads(_cipher().decrypt(token.encode()))
        if data["purpose"] != _PURPOSE or data["subject"] != int(user_id):
            raise ValueError()
        key, secret = data["vst_access"]
        if not isinstance(key, str) or not isinstance(secret, str):
            raise ValueError()
        return key, secret
    except (AccountUnavailable, InvalidToken, AttributeError, KeyError, TypeError, ValueError):
        raise DemoBalanceUnavailable("demo_credentials_unavailable") from None


def read_balance(key, secret, *, request_get=None, clock=time.time):
    """Fetch only the perpetual wallet balance from the official VST origin."""
    get = request_get or requests.get
    params = urlencode({"recvWindow": 5000, "timestamp": int(clock() * 1000)})
    signature = hmac.new(secret.encode(), params.encode(), hashlib.sha256).hexdigest()
    try:
        response = get(
            f"{_HOST}{_BALANCE_PATH}?{params}&signature={signature}",
            headers={"X-BX-APIKEY": key, "X-SOURCE-KEY": "BX-AI-SKILL"},
            timeout=8,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise ValueError()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("code") not in (0, "0"):
            raise ValueError()
        rows = payload["data"]
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError()
        # Some deployments label this settlement asset USDT. It is virtual
        # here because the authenticated request never leaves the VST origin.
        virtual = [row for row in rows if row.get("asset") == "VST"]
        matching = virtual or [row for row in rows if row.get("asset") == "USDT"]
        if len(matching) != 1:
            raise ValueError()
        balance = Decimal(str(matching[0]["balance"]))
        if not balance.is_finite() or not 0 <= balance < 10**24:
            raise ValueError()
        return balance
    except (requests.RequestException, InvalidOperation, ValueError, KeyError, TypeError):
        raise DemoBalanceUnavailable("demo_balance_unavailable") from None


def _status(row=None):
    if row is None:
        return {"connected": False, "balance": None, "unit": "VST", "checked_at": None, "stale": False}
    balance, checked_at, attempted_at = row
    return {"connected": True, "balance": float(balance), "unit": "VST",
            "checked_at": checked_at.isoformat(), "stale": attempted_at > checked_at}


def connect(connection, user_id, key, secret):
    credentials = _seal(user_id, key, secret)
    balance = read_balance(key, secret)
    row = connection.execute(
        """INSERT INTO bingx_demo_accounts (telegram_user_id, credentials, balance, checked_at, attempted_at)
           VALUES (%s, %s, %s, NOW(), NOW())
           ON CONFLICT (telegram_user_id) DO UPDATE SET credentials=EXCLUDED.credentials,
             balance=EXCLUDED.balance, checked_at=NOW(), attempted_at=NOW()
           RETURNING balance, checked_at, attempted_at""",
        (user_id, credentials, balance),
    ).fetchone()
    return _status(row)


def status(connection, user_id):
    # Serializes refreshes of the same VST connection without locking any live account data.
    row = connection.execute(
        """SELECT balance, checked_at, attempted_at, credentials FROM bingx_demo_accounts
           WHERE telegram_user_id=%s FOR UPDATE""", (user_id,),
    ).fetchone()
    if row is None or datetime.now(timezone.utc) - row[2] < _CACHE_TTL:
        return _status(row[:3] if row is not None else None)
    try:
        balance = read_balance(*_unseal(user_id, row[3]))
    except DemoBalanceUnavailable:
        # Preserve the last confirmed value and distinguish a sync failure from zero.
        result = connection.execute(
            """UPDATE bingx_demo_accounts SET attempted_at=NOW() WHERE telegram_user_id=%s
               RETURNING balance, checked_at, attempted_at""", (user_id,),
        ).fetchone()
    else:
        result = connection.execute(
            """UPDATE bingx_demo_accounts SET balance=%s, checked_at=NOW(), attempted_at=NOW()
               WHERE telegram_user_id=%s RETURNING balance, checked_at, attempted_at""", (balance, user_id),
        ).fetchone()
    return _status(result)


def disconnect(connection, user_id):
    connection.execute("DELETE FROM bingx_demo_accounts WHERE telegram_user_id=%s", (user_id,))
    return _status()
