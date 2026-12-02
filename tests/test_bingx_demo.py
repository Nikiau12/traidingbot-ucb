import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import psycopg
import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from miniapp import app, bingx_account, bingx_demo
from test_personal_trading import database


def exchange_reply(rows, *, code=0, status=200):
    return SimpleNamespace(status_code=status, json=lambda: {"code": code, "data": rows})


def test_vst_reader_is_signed_get_only_and_ignores_live_url():
    def fake_get(url, *, headers, timeout, allow_redirects):
        parsed = urlsplit(url)
        assert parsed.scheme == "https"
        assert parsed.netloc == "open-api-vst.bingx.com"
        assert parsed.path == "/openApi/swap/v3/user/balance"
        assert not allow_redirects and timeout == 8
        assert headers["X-BX-APIKEY"] == "demo-test-key"
        params = "recvWindow=5000&timestamp=123456"
        expected = hmac.new(b"demo-test-secret", params.encode(), hashlib.sha256).hexdigest()
        assert parse_qs(parsed.query)["signature"] == [expected]
        assert parsed.query == f"{params}&signature={expected}"
        return exchange_reply([{"asset": "USDT", "balance": "110000"}, {"asset": "VST", "balance": "0"}])

    assert bingx_demo.read_balance("demo-test-key", "demo-test-secret", request_get=fake_get,
                                   clock=lambda: 123.456) == Decimal(0)


def test_usdt_asset_from_vst_origin_is_virtual():
    rows = [{"asset": "USDT", "balance": "200.00000001", "availableMargin": "190.00"}]
    assert bingx_demo.read_balance("key", "secret", request_get=lambda *_a, **_kw: exchange_reply(rows)) == Decimal("200.00000001")


@pytest.mark.parametrize("reply", [
    exchange_reply([{"asset": "USDC", "balance": "200"}]),
    exchange_reply([{"asset": "VST", "balance": "NaN"}]),
    exchange_reply([{"asset": "VST", "balance": "-1"}]),
    exchange_reply([{"asset": "VST", "balance": "100"}, {"asset": "VST", "balance": "200"}]),
    exchange_reply([], status=302),
    exchange_reply([], code=100004),
])
def test_bad_or_unsupported_balance_is_not_treated_as_zero(reply):
    with pytest.raises(bingx_demo.DemoBalanceUnavailable, match="demo_balance_unavailable"):
        bingx_demo.read_balance("key", "secret", request_get=lambda *_a, **_kw: reply)


def test_demo_network_error_is_redacted_and_does_not_fall_back():
    calls = []

    def unavailable(url, **_kwargs):
        calls.append(urlsplit(url).netloc)
        raise requests.ConnectionError("error while fetching private signature SECRET-MARKER")

    with pytest.raises(bingx_demo.DemoBalanceUnavailable) as error:
        bingx_demo.read_balance("key", "secret", request_get=unavailable)
    assert calls == ["open-api-vst.bingx.com"]
    assert "SECRET-MARKER" not in str(error.value)
    assert error.value.__suppress_context__


def test_credentials_are_bound_to_demo_purpose_and_one_telegram_user(monkeypatch):
    monkeypatch.setenv("BINGX_CREDENTIALS_KEY", Fernet.generate_key().decode())
    demo = bingx_demo._seal(1, "demo-key", "demo-secret")
    assert "demo-secret" not in demo
    assert bingx_demo._unseal(1, demo) == ("demo-key", "demo-secret")
    with pytest.raises(bingx_demo.DemoBalanceUnavailable):
        bingx_demo._unseal(2, demo)
    with pytest.raises(bingx_account.AccountUnavailable):
        bingx_account.decrypt_credentials(1, demo)
    with pytest.raises(bingx_demo.DemoBalanceUnavailable):
        bingx_demo._unseal(1, bingx_account.encrypt_credentials(1, "live-key", "live-secret"))


def test_routes_fail_without_signed_session_and_validation_never_echoes_credentials(monkeypatch):
    monkeypatch.setattr(app, "DEMO_MODE", False)
    monkeypatch.setattr(app, "DATABASE_URL", "")
    with TestClient(app.app) as client:
        for method in ("GET", "POST", "DELETE"):
            result = client.request(method, "/api/bingx-demo-account",
                                    **({"json": {"api_key": "test-key", "api_secret": "test-secret"}} if method == "POST" else {}))
            assert result.status_code == 401
        malformed = client.post("/api/bingx-demo-account", json={"api_key": ["secret-marker"]})
        assert malformed.status_code == 422 and "secret-marker" not in malformed.text


def _session(user, token):
    params = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user})}
    data = "\n".join(f"{key}={value}" for key, value in sorted(params.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret, data.encode(), hashlib.sha256).hexdigest()
    return {"X-Telegram-Init-Data": urlencode(params)}


def test_post_get_refresh_failure_and_delete_do_not_touch_live_account(database, monkeypatch):
    token = "isolated-test-token"
    monkeypatch.setattr(app, "BOT_TOKEN", token)
    monkeypatch.setattr(app, "DEMO_MODE", False)
    balances = iter([Decimal("100000"), Decimal("0"), bingx_demo.DemoBalanceUnavailable("offline")])
    calls = []

    def actual_vst(key, secret):
        assert (key, secret) == ("demo-user1-key", "demo-user1-secret")
        calls.append(key)
        value = next(balances)
        if isinstance(value, Exception):
            raise value
        return value

    def never_live(*_args, **_kwargs):
        pytest.fail("The demo connection must not instantiate the live client")

    monkeypatch.setattr(bingx_demo, "read_balance", actual_vst)
    monkeypatch.setattr(bingx_account, "BingxAccountClient", never_live)
    with psycopg.connect(database) as connection:
        connection.execute(
            """INSERT INTO bingx_accounts (telegram_user_id, credentials, key_hint, balance)
               VALUES (1, %s, 'test', 400)""",
            (bingx_account.encrypt_credentials(1, "live-key", "live-secret"),),
        )
        live_before = connection.execute("SELECT * FROM bingx_accounts").fetchall()
        profiles_before = connection.execute("SELECT * FROM user_profiles ORDER BY telegram_user_id").fetchall()

    route = "/api/bingx-demo-account"
    owner, other = _session(1, token), _session(2, token)

    def expire_cache():
        with psycopg.connect(database) as connection:
            connection.execute("""UPDATE bingx_demo_accounts SET checked_at=NOW()-INTERVAL '1 minute',
                                  attempted_at=NOW()-INTERVAL '1 minute'""")

    client = TestClient(app.app)
    try:
        connected = client.post(route, headers=owner, json={
            "api_key": "demo-user1-key", "api_secret": "demo-user1-secret",
        })
        assert connected.status_code == 200 and connected.json()["balance"] == 100000
        assert connected.headers["Cache-Control"] == "no-store"
        assert "demo-user1" not in connected.text
        assert client.get(route, headers=owner).json()["unit"] == "VST"
        assert len(calls) == 1
        assert client.get(route, headers=other).json()["connected"] is False
        assert client.delete(route, headers=other).json()["connected"] is False
        expire_cache()
        zero = client.get(route, headers=owner).json()
        assert zero["balance"] == 0 and zero["stale"] is False
        expire_cache()
        stale = client.get(route, headers=owner).json()
        assert stale["balance"] == 0 and stale["stale"] is True
        assert client.get(route, headers=owner).json()["stale"] is True
        assert len(calls) == 3
        with psycopg.connect(database) as connection:
            stored = connection.execute("SELECT credentials FROM bingx_demo_accounts").fetchone()[0]
            assert "demo-user1" not in stored
        assert client.delete(route, headers=owner).json()["connected"] is False
        assert client.get(route, headers=owner).json()["balance"] is None
    finally:
        client.close()

    with psycopg.connect(database) as connection:
        assert connection.execute("SELECT * FROM bingx_accounts").fetchall() == live_before
        assert connection.execute("SELECT * FROM user_profiles ORDER BY telegram_user_id").fetchall() == profiles_before
