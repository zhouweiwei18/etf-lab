CREATE TABLE IF NOT EXISTS account (
    id TEXT PRIMARY KEY, initial_cash INTEGER NOT NULL CHECK(initial_cash > 0),
    cash INTEGER NOT NULL CHECK(cash >= 0), state TEXT NOT NULL DEFAULT 'active',
    strategy TEXT
);
CREATE TABLE IF NOT EXISTS online_benchmark (
    account TEXT PRIMARY KEY REFERENCES account(id),
    benchmark TEXT UNIQUE NOT NULL REFERENCES account(id)
);
CREATE TABLE IF NOT EXISTS acceptance_trial (
    account TEXT PRIMARY KEY REFERENCES account(id),
    execution_day TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES account(id),
    signal TEXT NOT NULL, security TEXT NOT NULL, day TEXT NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('buy', 'sell')), qty INTEGER NOT NULL CHECK(qty > 0),
    remaining INTEGER NOT NULL CHECK(remaining >= 0 AND remaining <= qty),
    price TEXT NOT NULL, effective TEXT NOT NULL, window_start TEXT NOT NULL, window_end TEXT NOT NULL,
    rule TEXT NOT NULL, gross TEXT NOT NULL DEFAULT '0', fee INTEGER NOT NULL DEFAULT 0,
    frozen INTEGER NOT NULL DEFAULT 0 CHECK(frozen >= 0), state TEXT NOT NULL, reason TEXT,
    UNIQUE(account, signal, side, security)
);
CREATE TABLE IF NOT EXISTS order_commission (
    order_id TEXT PRIMARY KEY REFERENCES orders(id),
    rate_bps INTEGER NOT NULL CHECK(rate_bps >= 0),
    minimum_cents INTEGER NOT NULL CHECK(minimum_cents >= 0)
);
CREATE TABLE IF NOT EXISTS lot (
    id INTEGER PRIMARY KEY, account TEXT NOT NULL REFERENCES account(id),
    security TEXT NOT NULL, day TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK(qty >= 0), cost INTEGER NOT NULL CHECK(cost >= 0)
);
CREATE TABLE IF NOT EXISTS allocation (
    order_id TEXT NOT NULL REFERENCES orders(id), lot_id INTEGER NOT NULL REFERENCES lot(id),
    qty INTEGER NOT NULL CHECK(qty > 0), PRIMARY KEY(order_id, lot_id)
);
CREATE TABLE IF NOT EXISTS consumption (
    account TEXT NOT NULL REFERENCES account(id), security TEXT NOT NULL, start TEXT NOT NULL,
    revision TEXT NOT NULL, used INTEGER NOT NULL CHECK(used >= 0),
    PRIMARY KEY(account, security, start)
);
CREATE TABLE IF NOT EXISTS fill (
    order_id TEXT NOT NULL REFERENCES orders(id), bar TEXT NOT NULL, processed TEXT NOT NULL,
    revision TEXT NOT NULL, qty INTEGER NOT NULL CHECK(qty > 0), price TEXT NOT NULL,
    gross INTEGER NOT NULL, fee INTEGER NOT NULL, pnl INTEGER,
    PRIMARY KEY(order_id, bar)
);
CREATE TABLE IF NOT EXISTS cashflow (
    account TEXT NOT NULL REFERENCES account(id), event TEXT NOT NULL,
    amount INTEGER NOT NULL, PRIMARY KEY(account, event)
);
CREATE TABLE IF NOT EXISTS entitlement (
    account TEXT NOT NULL REFERENCES account(id), event TEXT NOT NULL,
    security TEXT NOT NULL, qty INTEGER NOT NULL, amount INTEGER NOT NULL,
    stage TEXT NOT NULL, PRIMARY KEY(account, event)
);
CREATE TABLE IF NOT EXISTS mark (
    account TEXT NOT NULL REFERENCES account(id), day TEXT NOT NULL, cash INTEGER NOT NULL,
    holdings INTEGER NOT NULL, receivable INTEGER NOT NULL, final INTEGER NOT NULL,
    input TEXT NOT NULL, PRIMARY KEY(account, day)
);
CREATE TABLE IF NOT EXISTS pending_mark_position (
    account TEXT NOT NULL, day TEXT NOT NULL, positions TEXT NOT NULL,
    PRIMARY KEY(account, day), FOREIGN KEY(account, day) REFERENCES mark(account,day)
);
CREATE TABLE IF NOT EXISTS signal (
    id TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES account(id),
    day TEXT NOT NULL, version TEXT NOT NULL, data TEXT NOT NULL,
    UNIQUE(account, day)
);
CREATE TABLE IF NOT EXISTS command (
    id INTEGER PRIMARY KEY, account TEXT NOT NULL,
    action TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
    recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, result TEXT
);
CREATE TABLE IF NOT EXISTS operation (
    kind TEXT NOT NULL, instance TEXT NOT NULL, day TEXT NOT NULL, slot TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(kind, instance, day, slot)
);
CREATE TABLE IF NOT EXISTS reconcile_issue (
    id INTEGER PRIMARY KEY, account TEXT NOT NULL REFERENCES account(id),
    recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, differences TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS study_job (
    id INTEGER PRIMARY KEY, snapshot TEXT NOT NULL, mode TEXT NOT NULL, strategy TEXT NOT NULL,
    first TEXT NOT NULL, last TEXT NOT NULL, capital INTEGER NOT NULL, slippage INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued', result TEXT,
    snapshot_sha256 TEXT, client_request_id TEXT, request_fingerprint TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_study_job_client_req
    ON study_job(client_request_id) WHERE client_request_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watchlist (
    symbol TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ai_forecast (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    symbol TEXT NOT NULL,
    base_day TEXT NOT NULL,
    base_price REAL NOT NULL,
    base_adjusted_price REAL,
    horizon_days INTEGER NOT NULL,
    source TEXT NOT NULL,
    direction TEXT NOT NULL,
    up_probability REAL,
    expected_return REAL,
    confidence INTEGER,
    summary TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    is_intraday INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    target_day TEXT,
    actual_price REAL,
    actual_return REAL,
    hit INTEGER
);
