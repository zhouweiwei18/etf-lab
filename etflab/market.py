"""行情原始记录和标准化版本。输入时点与可信度由适配器和采集方确认。"""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .domain import SUPPORTED
from .ledger import stamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS receipt (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, received TEXT NOT NULL,
    digest TEXT NOT NULL, raw BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS quote (
    security TEXT NOT NULL, period TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
    version TEXT NOT NULL, received TEXT NOT NULL, available TEXT NOT NULL,
    receipt INTEGER NOT NULL REFERENCES receipt(id), fields TEXT NOT NULL,
    PRIMARY KEY (security,period,start,version)
);
CREATE TABLE IF NOT EXISTS quarantine (
    id INTEGER PRIMARY KEY, receipt INTEGER NOT NULL REFERENCES receipt(id), reason TEXT NOT NULL,
    fields TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Quote:
    security: str
    period: str
    start: datetime
    end: datetime
    available: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    complete: bool

    def error(self, received):
        if self.security not in SUPPORTED or self.period not in ("1d", "5m"):
            return "未知标的或周期"
        if not self.start < self.end <= self.available or received > self.available:
            return "区间或可用时点无效"
        if not (0 < self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high):
            return "OHLC 关系无效"
        if self.volume < 0 or self.volume != int(self.volume) or not self.complete:
            return "成交量无效或 Bar 未完成"
        return None

    def normalized(self):
        return {
            "open": str(self.open), "high": str(self.high), "low": str(self.low),
            "close": str(self.close), "volume": int(self.volume),
        }


class MarketStore:
    def __init__(self, path: Path):
        self.path = path

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        finally:
            db.close()

    def save(self, source, received, raw, records):
        if not source or not raw:
            raise ValueError("缺少原始来源或负载")
        received_text = stamp(received)
        digest = hashlib.sha256(raw).hexdigest()
        inserted = quarantined = 0
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                receipt = db.execute("INSERT INTO receipt(source,received,digest,raw) VALUES(?,?,?,?)",
                                     (source, received_text, digest, raw)).lastrowid
                for quote in records:
                    reason = quote.error(received)
                    if reason:
                        db.execute("INSERT INTO quarantine(receipt,reason,fields) VALUES(?,?,?)",
                                   (receipt, reason, json.dumps(vars(quote), default=str)))
                        quarantined += 1
                        continue
                    fields = json.dumps(quote.normalized(), sort_keys=True)
                    key = hashlib.sha256(json.dumps([source, fields]).encode()).hexdigest()
                    inserted += db.execute("INSERT OR IGNORE INTO quote VALUES(?,?,?,?,?,?,?,?,?)", (
                        quote.security, quote.period, stamp(quote.start), stamp(quote.end), key,
                        received_text, stamp(quote.available), receipt, fields,
                    )).rowcount
        finally:
            db.close()
        return {"inserted": inserted, "quarantined": quarantined, "receipt": receipt}

    def observed(self, security, period, as_of):
        db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in db.execute("""
              SELECT * FROM quote WHERE security=? AND period=? AND available<=?
              ORDER BY start, available, receipt
            """, (security, period, stamp(as_of)))]
        finally:
            db.close()
