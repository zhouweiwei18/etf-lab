import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from .domain import BAR_DEADLINE, Bar, Rule, cents, commission, local_day, price_tick

OPEN = "('pending','partial')"


def stamp(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("缺少时区")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class Ledger:
    def __init__(self, path: Path):
        self.path = path

    def connect(self, readonly=False):
        if readonly:
            db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        else:
            db = sqlite3.connect(self.path, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = self.connect()
        try:
            db.execute("PRAGMA journal_mode=WAL")
            schema = Path(__file__).with_name("schema.sql").read_text()
            db.executescript("BEGIN IMMEDIATE;\n" + schema + "\nCOMMIT;")
            self._migrate(db)
        finally:
            db.close()

    @staticmethod
    def _migrate(db):
        def ensure_columns(table: str, specs: dict[str, str]):
            existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
            for col, col_type in specs.items():
                if col not in existing:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")

        db.execute("BEGIN IMMEDIATE")
        try:
            ensure_columns("study_job", {
                "snapshot_sha256": "TEXT",
                "client_request_id": "TEXT",
                "request_fingerprint": "TEXT",
            })
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_study_job_client_req "
                "ON study_job(client_request_id) WHERE client_request_id IS NOT NULL"
            )
            ensure_columns("ai_forecast", {
                "base_adjusted_price": "REAL",
                "is_intraday": "INTEGER NOT NULL DEFAULT 0",
                "updated_at": "TEXT",
            })
            db.commit()
        except BaseException:
            db.rollback()
            raise

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def rows(self, query, params=()):
        db = self.connect(readonly=True)
        try:
            return [dict(row) for row in db.execute(query, params)]
        finally:
            db.close()

    def create_account(self, account: str, cash: int):
        with self.transaction() as db:
            db.execute("INSERT INTO account(id, initial_cash, cash) VALUES(?,?,?)", (account, cash, cash))
            db.execute("INSERT INTO cashflow VALUES(?,?,?)", (account, "initial", cash))

    @staticmethod
    def available(db, account):
        return db.execute("""
            SELECT cash - COALESCE((SELECT SUM(frozen) FROM orders WHERE account=?), 0)
            FROM account WHERE id=?
        """, (account, account)).fetchone()[0]

    @staticmethod
    def _reserve(gross, limit, remaining, fee, calculate_fee):
        upper = gross + limit * remaining
        return cents(upper) - cents(gross) + calculate_fee(upper) - fee

    def submit(self, account: str, signal: str, security: str, side: str, qty: int,
               limit: Decimal, effective: datetime, window_start: datetime,
               window_end: datetime, rule: Rule):
        day = local_day(window_start)
        if (side not in ("buy", "sell") or qty <= 0 or limit <= 0
                or not rule.applies(security, day) or qty % rule.lot or limit % rule.tick
                or local_day(effective) != day or local_day(window_end) != day
                or not window_start < window_end):
            raise ValueError("非法委托参数或规则")
        key = hashlib.sha256(json.dumps([account, signal, security, side]).encode()).hexdigest()
        with self.transaction() as db:
            previous = db.execute("SELECT * FROM orders WHERE id=?", (key,)).fetchone()
            if previous:
                return key
            state = db.execute("SELECT state FROM account WHERE id=?", (account,)).fetchone()[0]
            used_side = db.execute("""
                SELECT 1 FROM orders WHERE account=? AND day=? AND security=? AND side=?
            """, (account, str(day), security, side)).fetchone()
            frozen = self._reserve(Decimal(0), limit, qty, 0, rule.fee) if side == "buy" else 0
            allocations = self._sellable(db, account, security, day, rule) if side == "sell" else []
            reason = None
            if state != "active" or effective >= window_end or used_side:
                reason = "账户非运行、委托迟到或当日同侧已提交"
            elif side == "buy" and frozen > self.available(db, account):
                reason = "可用资金不足"
            elif side == "sell" and sum(row["free"] for row in allocations) < qty:
                reason = "可卖份额不足"
            db.execute("""
                INSERT INTO orders(id, account, signal, security, day, side, qty, remaining, price,
                                   effective, window_start, window_end, rule, frozen, state, reason)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (key, account, signal, security, str(day), side, qty, qty, str(limit),
                  stamp(effective), stamp(window_start), stamp(window_end), rule.version,
                  0 if reason else frozen, "rejected" if reason else "pending", reason))
            db.execute("INSERT INTO order_commission VALUES(?,?,?)", (key, rule.fee_bps, rule.min_fee))
            if not reason and side == "sell":
                left = qty
                for row in allocations:
                    take = min(left, row["free"])
                    if take:
                        db.execute("INSERT INTO allocation VALUES(?,?,?)", (key, row["id"], take))
                        left -= take
                    if not left:
                        break
        return key

    @staticmethod
    def _sellable(db, account, security, day, rule):
        operator = "<=" if rule.same_day_sell else "<"
        return db.execute(f"""
            SELECT lot.id, qty - COALESCE((SELECT SUM(qty) FROM allocation WHERE lot_id=lot.id),0) free
            FROM lot WHERE account=? AND security=? AND day {operator} ?
            ORDER BY day,id
        """, (account, security, str(day))).fetchall()

    @staticmethod
    def _close(db, order, state, reason):
        db.execute("UPDATE orders SET state=?, reason=?, frozen=0 WHERE id=?",
                   (state, reason, order))
        db.execute("DELETE FROM allocation WHERE order_id=?", (order,))

    def cancel(self, account, order):
        with self.transaction() as db:
            if db.execute(f"SELECT 1 FROM orders WHERE id=? AND account=? AND state IN {OPEN}",
                          (order, account)).fetchone():
                self._close(db, order, "cancelled", "主动撤单")

    def expire(self, now):
        deadline = stamp(now - BAR_DEADLINE)
        with self.transaction() as db:
            orders = db.execute(f"SELECT id FROM orders WHERE window_end < ? AND state IN {OPEN}",
                                (deadline,)).fetchall()
            for order in orders:
                self._close(db, order["id"], "expired", "交易窗口已结束")

    def process_bar(self, account: str, bar: Bar, now: datetime, rule: Rule,
                    slippage_bps: int = 5, before_commit=None):
        if not bar.eligible(now) or not rule.applies(bar.security, local_day(bar.start)):
            return 0
        start, end = stamp(bar.start), stamp(bar.end)
        with self.transaction() as db:
            if db.execute("SELECT state FROM account WHERE id=?", (account,)).fetchone()[0] != "active":
                return 0
            created = db.execute("INSERT OR IGNORE INTO consumption VALUES(?,?,?,?,0)",
                                 (account, bar.security, start, bar.revision)).rowcount
            if not created:
                return 0
            cap = bar.volume // (100 * rule.lot) * rule.lot
            used = 0
            orders = db.execute(f"""
                SELECT * FROM orders WHERE account=? AND security=? AND state IN {OPEN}
                AND effective<=? AND window_start<=? AND window_end>=? AND rule=?
                ORDER BY effective,id
            """, (account, bar.security, start, start, end, rule.version)).fetchall()
            for order in orders:
                qty = min(cap - used, order["remaining"])
                buy = order["side"] == "buy"
                bound = bar.upper if buy else bar.lower
                if not qty or bar.low == bar.high == bound:
                    continue
                slip = Decimal(slippage_bps) / 10000
                price = price_tick(bar.close * (1 + slip if buy else 1 - slip), rule.tick, buy)
                limit = Decimal(order["price"])
                if not bar.low <= price <= bar.high or (price > limit if buy else price < limit):
                    continue
                self._fill(db, order, qty, price, start, bar.revision, now, rule)
                used += qty
            db.execute("UPDATE consumption SET used=? WHERE account=? AND security=? AND start=?",
                       (used, account, bar.security, start))
            if before_commit:
                before_commit()
            return used

    def process_open(self, account, security, opening, lower, upper, status_known,
                     halted, at, revision, rule, slippage_bps=5):
        """仅用于日线近似。输入只包含开盘时已知的行情和交易状态。"""
        if (not status_known or halted or not 0 < lower <= opening <= upper
                or not rule.applies(security, local_day(at))):
            return 0
        event = stamp(at)
        with self.transaction() as db:
            created = db.execute("INSERT OR IGNORE INTO consumption VALUES(?,?,?,?,0)",
                                 (account, security, event, revision)).rowcount
            if not created:
                return 0
            return self._match_open(db, account, security, opening, lower, upper, at,
                                    revision, rule, slippage_bps)

    def _match_open(self, db, account, security, opening, lower, upper, at, revision, rule, slip_bps):
        event = stamp(at)
        slip = Decimal(slip_bps) / 10000
        total = 0
        orders = db.execute(f"""
            SELECT o.* FROM orders o JOIN account a ON a.id=o.account
            WHERE a.state='active' AND o.account=? AND o.security=? AND o.state IN {OPEN}
              AND o.effective<=? AND o.window_start<=? AND o.window_end>? AND o.rule=?
            ORDER BY o.side DESC, o.effective, o.id
        """, (account, security, event, event, event, rule.version)).fetchall()
        for order in orders:
            buy = order["side"] == "buy"
            if opening == (upper if buy else lower):
                continue
            price = price_tick(opening * (1 + slip if buy else 1 - slip), rule.tick, buy)
            limit = Decimal(order["price"])
            if not lower <= price <= upper or (price > limit if buy else price < limit):
                continue
            self._fill(db, order, order["remaining"], price, event, revision, at, rule)
            total += order["remaining"]
        db.execute("UPDATE consumption SET used=? WHERE account=? AND security=? AND start=?",
                   (total, account, security, event))
        return total

    def _fill(self, db, order, qty, price, bar_start, revision, now, rule):
        old_gross = Decimal(order["gross"])
        gross = old_gross + qty * price
        delta = cents(gross) - cents(old_gross)
        terms = db.execute("SELECT rate_bps,minimum_cents FROM order_commission WHERE order_id=?",
                           (order["id"],)).fetchone()
        if terms:
            def calculate_fee(notional):
                return commission(notional, terms["rate_bps"], terms["minimum_cents"])
        else:
            calculate_fee = rule.fee
        fee = calculate_fee(gross)
        debit_fee = fee - order["fee"]
        remaining = order["remaining"] - qty
        buy = order["side"] == "buy"
        frozen = self._reserve(gross, Decimal(order["price"]), remaining, fee, calculate_fee) if buy else 0
        account = order["account"]
        pnl = None
        if buy:
            charge = delta + debit_fee
            if charge + frozen > order["frozen"]:
                raise RuntimeError("订单专属冻结资金不足")
            db.execute("INSERT INTO lot(account,security,day,qty,cost) VALUES(?,?,?,?,?)",
                       (account, order["security"], order["day"], qty, charge))
            cash_delta = -charge
        else:
            cash_delta = delta - debit_fee
            pnl = cash_delta - self._consume_lots(db, order["id"], qty)
        db.execute("UPDATE account SET cash=cash+? WHERE id=?", (cash_delta, account))
        db.execute("INSERT INTO cashflow VALUES(?,?,?)",
                   (account, f"fill:{order['id']}:{bar_start}", cash_delta))
        db.execute("INSERT INTO fill VALUES(?,?,?,?,?,?,?,?,?)",
                   (order["id"], bar_start, stamp(now), revision, qty, str(price), delta, debit_fee, pnl))
        db.execute("UPDATE orders SET remaining=?,gross=?,fee=?,frozen=?,state=? WHERE id=?",
                   (remaining, str(gross), fee, frozen, "partial" if remaining else "filled", order["id"]))
        if self.available(db, account) < 0:
            raise RuntimeError("可用资金为负")

    @staticmethod
    def _consume_lots(db, order, qty):
        cost = 0
        rows = db.execute("""
            SELECT l.*, a.qty reserved FROM allocation a JOIN lot l ON l.id=a.lot_id
            WHERE a.order_id=? ORDER BY l.day,l.id
        """, (order,)).fetchall()
        for row in rows:
            take = min(qty, row["reserved"])
            amount = int((Decimal(row["cost"]) * take / row["qty"]).to_integral_value())
            cost += amount
            db.execute("UPDATE lot SET qty=qty-?,cost=cost-? WHERE id=?", (take, amount, row["id"]))
            if take == row["reserved"]:
                db.execute("DELETE FROM allocation WHERE order_id=? AND lot_id=?", (order, row["id"]))
            else:
                db.execute("UPDATE allocation SET qty=qty-? WHERE order_id=? AND lot_id=?",
                           (take, order, row["id"]))
            qty -= take
            if qty == 0:
                return cost
        raise RuntimeError("委托冻结份额不足")

    def reconcile(self, account):
        with self.transaction() as db:
            expected, actual, state = db.execute("""
                SELECT (SELECT COALESCE(SUM(amount),0) FROM cashflow WHERE account=a.id), cash, state
                FROM account a WHERE id=?
            """, (account,)).fetchone()
            differences = []
            if expected != actual:
                differences.append({"项目": "现金与流水", "账本": actual, "应有": expected})
            available = self.available(db, account)
            if available < 0:
                differences.append({"项目": "可用资金", "账本": available, "最低": 0})
            differences.extend(self._check_orders(db, account))
            differences.extend(self._check_inventory(db, account))
            differences.extend(self._check_consumption(db, account))
            if differences and state != "frozen":
                db.execute("UPDATE account SET state='frozen' WHERE id=?", (account,))
                db.execute("INSERT INTO reconcile_issue(account,differences) VALUES(?,?)",
                           (account, json.dumps(differences, ensure_ascii=False)))
            return not differences and state != "frozen"

    @staticmethod
    def _check_orders(db, account):
        rows = db.execute("""
            SELECT o.id,o.qty,o.remaining,o.fee,o.gross,o.frozen,o.price,o.side,o.state,
                   c.rate_bps,c.minimum_cents,COALESCE(SUM(f.qty),0) AS filled,
                   COALESCE(SUM(f.fee),0) AS charged,COALESCE(SUM(f.gross),0) AS traded,
                   (SELECT COALESCE(SUM(qty),0) FROM allocation WHERE order_id=o.id) AS allocated
            FROM orders o LEFT JOIN order_commission c ON c.order_id=o.id
            LEFT JOIN fill f ON f.order_id=o.id WHERE o.account=? GROUP BY o.id
        """, (account,))
        for row in rows:
            pending = row["state"] in ("pending", "partial")
            try:
                gross, limit = Decimal(row["gross"]), Decimal(row["price"])
                if not gross.is_finite() or not limit.is_finite() or gross < 0 or limit <= 0:
                    raise ValueError
            except (ValueError, ArithmeticError):
                yield {"项目": "成交金额或委托限价格式无效", "委托": row["id"]}
                continue
            should_allocate = row["remaining"] if pending and row["side"] == "sell" else 0
            should_freeze = 0
            if row["rate_bps"] is not None:
                scheduled_fee = commission(gross, row["rate_bps"], row["minimum_cents"])
                if scheduled_fee != row["fee"]:
                    yield {"项目": "订单累计佣金", "委托": row["id"], "账本": row["fee"], "应有": scheduled_fee}
            if pending and row["side"] == "buy":
                if row["rate_bps"] is None:
                    should_freeze = row["frozen"]  # 旧账本没有可复算的订单费率，保留原冻结金额。
                else:
                    upper = gross + limit * row["remaining"]
                    fee_at_limit = commission(upper, row["rate_bps"], row["minimum_cents"])
                    should_freeze = cents(upper) - cents(gross) + fee_at_limit - row["fee"]
            for item, actual, expected in (
                ("委托剩余份额", row["remaining"], row["qty"] - row["filled"]),
                ("成交费用", row["fee"], row["charged"]),
                ("成交金额", cents(gross), row["traded"]),
                ("冻结份额", row["allocated"], should_allocate),
                ("冻结资金", row["frozen"], should_freeze),
            ):
                if actual != expected:
                    yield {"项目": item, "委托": row["id"], "账本": actual, "应有": expected}

    @staticmethod
    def _check_inventory(db, account):
        rows = db.execute("""
            WITH movement AS (
              SELECT o.security,SUM(CASE o.side WHEN 'buy' THEN f.qty ELSE -f.qty END) AS qty
              FROM fill f JOIN orders o ON o.id=f.order_id WHERE o.account=? GROUP BY o.security
            ), inventory AS (SELECT security,SUM(qty) AS qty FROM lot WHERE account=? GROUP BY security),
            securities AS (SELECT security FROM movement UNION SELECT security FROM inventory)
            SELECT s.security,COALESCE(i.qty,0) AS actual,COALESCE(m.qty,0) AS expected
            FROM securities s LEFT JOIN inventory i ON i.security=s.security
            LEFT JOIN movement m ON m.security=s.security WHERE COALESCE(i.qty,0)!=COALESCE(m.qty,0)
        """, (account, account))
        for row in rows:
            yield {"项目": "持仓份额", "证券": row["security"], "账本": row["actual"], "应有": row["expected"]}
        locks = db.execute("""
            SELECT l.id,l.qty, SUM(a.qty) AS reserved
            FROM lot l JOIN allocation a ON a.lot_id=l.id JOIN orders o ON o.id=a.order_id
            WHERE l.account=? OR o.account=? GROUP BY l.id
            HAVING SUM(a.qty)>l.qty OR SUM(o.account!=l.account OR o.security!=l.security)>0
        """, (account, account))
        for row in locks:
            yield {"项目": "批次冻结冲突", "批次": row["id"], "冻结": row["reserved"], "持仓": row["qty"]}

    @staticmethod
    def _check_consumption(db, account):
        rows = db.execute("""
            WITH executions AS (
              SELECT o.security,f.bar AS start,f.revision,SUM(f.qty) AS filled
              FROM fill f JOIN orders o ON o.id=f.order_id WHERE o.account=?
              GROUP BY o.security,f.bar,f.revision
            ), progress AS (SELECT security,start,revision,used FROM consumption WHERE account=?),
            events AS (
              SELECT security,start,revision FROM executions
              UNION SELECT security,start,revision FROM progress
            )
            SELECT e.security,e.start,e.revision,COALESCE(p.used,0) AS used,COALESCE(x.filled,0) AS filled
            FROM events e LEFT JOIN progress p USING(security,start,revision)
                          LEFT JOIN executions x USING(security,start,revision)
            WHERE COALESCE(p.used,0)!=COALESCE(x.filled,0)
        """, (account, account))
        for row in rows:
            yield {"项目": "Bar 消费进度", "证券": row["security"], "Bar": row["start"],
                   "修订": row["revision"], "账本": row["used"], "应有": row["filled"]}

    def register_dividend_as_of(self, account, event, security, per_share, reg_day):
        """按登记日历史持仓补记权益登记（用于跳过登记日调度后的幂等恢复）。"""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM entitlement WHERE account=? AND event=?",
                             (account, event)).fetchone()
            if row:
                return
            qty = db.execute("""
                SELECT COALESCE(SUM(CASE WHEN o.side='buy' THEN f.qty ELSE -f.qty END), 0)
                FROM fill f JOIN orders o ON o.id=f.order_id
                WHERE o.account=? AND o.security=? AND o.day<=?
            """, (account, security, str(reg_day))).fetchone()[0]
            qty = max(0, int(qty))
            db.execute("INSERT INTO entitlement VALUES(?,?,?,?,?,?)",
                       (account, event, security, qty, cents(per_share * qty), "registered"))

    def dividend(self, account, event, security, stage, per_share):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM entitlement WHERE account=? AND event=?",
                             (account, event)).fetchone()
            if stage == "registered":
                if not row:
                    qty = db.execute("SELECT COALESCE(SUM(qty),0) FROM lot WHERE account=? AND security=?",
                                     (account, security)).fetchone()[0]
                    db.execute("INSERT INTO entitlement VALUES(?,?,?,?,?,?)",
                               (account, event, security, qty, cents(per_share * qty), stage))
                return
            if not row or row["security"] != security or row["amount"] != cents(per_share * row["qty"]):
                raise ValueError("权益事件缺少登记或口径不一致")
            if stage == "receivable" and row["stage"] == "registered":
                db.execute("UPDATE entitlement SET stage=? WHERE account=? AND event=?",
                           (stage, account, event))
            elif stage == "paid" and row["stage"] == "receivable":
                db.execute("UPDATE account SET cash=cash+? WHERE id=?", (row["amount"], account))
                db.execute("INSERT INTO cashflow VALUES(?,?,?)",
                           (account, "dividend:" + event, row["amount"]))
                db.execute("UPDATE entitlement SET stage=? WHERE account=? AND event=?",
                           (stage, account, event))
            elif stage not in ("receivable", "paid") or row["stage"] == "registered":
                raise ValueError("权益事件顺序错误")

    def mark(self, account, day, prices, input_version, complete=True, *, preserve_equity=False):
        with self.transaction() as db:
            recorded = db.execute("""
                SELECT cash+holdings+receivable amount FROM mark WHERE account=? AND day=? AND final=1
            """, (account, str(day))).fetchone()
            if recorded:
                return recorded["amount"]
            cash = db.execute("SELECT cash FROM account WHERE id=?", (account,)).fetchone()[0]
            receivable = db.execute("""
                SELECT COALESCE(SUM(amount),0) FROM entitlement WHERE account=? AND stage='receivable'
            """, (account,)).fetchone()[0]
            lots = db.execute("""
                SELECT security, SUM(qty) qty FROM lot WHERE account=? AND qty>0 GROUP BY security
            """, (account,)).fetchall()
            valid = complete and all(lot["security"] in prices for lot in lots)
            holdings = sum(cents(prices[lot["security"]] * lot["qty"])
                           for lot in lots if lot["security"] in prices)
            db.execute("""
                INSERT INTO mark VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(account,day) DO UPDATE SET cash=excluded.cash,holdings=excluded.holdings,
                  receivable=excluded.receivable,final=excluded.final,input=excluded.input WHERE mark.final=0
            """, (account, str(day), cash, holdings, receivable, int(valid), input_version))
            if preserve_equity and not valid:
                positions = json.dumps({lot["security"]: lot["qty"] for lot in lots}, sort_keys=True)
                db.execute("""
                    INSERT INTO pending_mark_position VALUES(?,?,?)
                    ON CONFLICT(account,day) DO UPDATE SET positions=excluded.positions
                """, (account, str(day), positions))
            else:
                db.execute("DELETE FROM pending_mark_position WHERE account=? AND day=?", (account, str(day)))
            return cash + holdings + receivable if valid else None

    def finalize_delayed_mark(self, account, day, prices, input_version):
        with self.transaction() as db:
            frozen = db.execute("""
                SELECT positions FROM pending_mark_position WHERE account=? AND day=?
            """, (account, str(day))).fetchone()
            if not frozen:
                return False
            positions = json.loads(frozen["positions"])
            if set(positions) - prices.keys():
                return False
            holdings = sum(cents(prices[symbol] * qty) for symbol, qty in positions.items())
            updated = db.execute("""
                UPDATE mark SET holdings=?,final=1,input=? WHERE account=? AND day=? AND final=0
            """, (holdings, input_version, account, str(day))).rowcount
            if updated:
                db.execute("DELETE FROM pending_mark_position WHERE account=? AND day=?", (account, str(day)))
            return updated == 1

    def backup(self, destination):
        with TemporaryDirectory(prefix=".backup-", dir=destination.parent) as work:
            staged = Path(work) / "book.db"
            with closing(self.connect(readonly=True)) as source, closing(sqlite3.connect(staged)) as target:
                source.backup(target)
                if (target.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                        or target.execute("PRAGMA foreign_key_check").fetchone()):
                    raise RuntimeError("备份完整性检查失败")
            os.link(staged, destination)
