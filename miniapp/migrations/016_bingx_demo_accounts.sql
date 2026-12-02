-- Virtual accounts do not share credentials, balances or trade tracking with live BingX.
CREATE TABLE IF NOT EXISTS bingx_demo_accounts (
    telegram_user_id BIGINT PRIMARY KEY,
    credentials TEXT NOT NULL,
    balance NUMERIC(38, 12) NOT NULL CHECK (balance >= 0),
    checked_at TIMESTAMPTZ NOT NULL,
    attempted_at TIMESTAMPTZ NOT NULL
);
