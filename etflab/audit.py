"""按设计的在线三日或二十日级别核对留存的行情与账本证据。"""
import base64
import hashlib
import json
from datetime import date

from .admission import assess, expected_starts
from .domain import BAR_DEADLINE, SUPPORTED, first_window_bars, local_day, trade_windows
from .ledger import Ledger, stamp
from .online import (_datetime, _observations, _reference, _verified_execution_bars,
                     capture_rows, observe_market_quality)


def _raw_index(raw_files):
    index = {}
    for path in raw_files:
        with path.open() as source:
            for line in source:
                entry = json.loads(line)
                if entry.get("status") == 200 and entry.get("retention_evidence"):
                    body = base64.b64decode(entry["body_b64"], validate=True)
                    raw_hash = hashlib.sha256(body).hexdigest()
                    response = json.loads(body)
                    if response.get("rc") == 0 and response.get("data"):
                        index[entry["security"], entry["source"], entry["received"], raw_hash] = {
                            hashlib.sha256(row.encode()).hexdigest() for row in response["data"]["klines"]
                        }
    return index


def _backed_observations(root, days, source, index):
    result = []
    for day in days:
        for row in capture_rows(root, day):
            key = (row["security"], row["source"], row["received"], row.get("raw_sha256"))
            if row["source"] == source and row["revision"] in index.get(key, ()):
                observation = next(_observations([row]))
                if local_day(observation.bar.start) == day and local_day(observation.received) == day:
                    result.append(observation)
    return result


def audit_online(root, sessions, accounts, raw_files, *, stable=False, launch_sessions=(), launch_accounts=()):
    feed = json.loads((root / "online-feed.json").read_text())
    proof_days = [date.fromisoformat(item) for item in feed["admission_sessions"]]
    required = 20 if stable else 3
    report = {"status": "unverified", "required_sessions": required, "days": [str(day) for day in sessions]}
    if stable:
        if not sessions or len(launch_sessions) != 3 or not launch_accounts or max(launch_sessions) >= sessions[0]:
            report["reason"] = "20 日观察须在此前的三日在线闭环通过后执行"
            return report
        launch = audit_online(root, list(launch_sessions), launch_accounts, raw_files)
        report["launch"] = launch
        if launch["status"] != "pass":
            report["reason"] = "此前三日在线闭环尚未通过"
            return report
    approved = observe_market_quality(root, feed, proof_days)
    if (len(sessions) != required or not accounts or approved["status"] != "pass"
            or proof_days[-1] >= sessions[0]):
        return report
    quality = observe_market_quality(root, feed, sessions, stable=stable)
    if quality["status"] == "unverified":
        return report
    raw = _raw_index(raw_files)
    if assess(proof_days, _backed_observations(root, proof_days, feed["source"], raw))["status"] != "pass":
        report["reason"] = "准入观测缺少可核对的原始响应"
        return report
    archived_by_day = {day: _backed_observations(root, [day], feed["source"], raw) for day in sessions}
    report["market"] = assess(sessions, [item for rows in archived_by_day.values() for item in rows], stable=stable)
    ledger = Ledger(root / "online.db")
    missing_reconcile, unexpected_windows, invalid_fills = [], [], []
    missing_heartbeat, missing_raw_days = [], []
    total_fills = 0
    for day in sessions:
        if not archived_by_day[day]:
            missing_raw_days.append(str(day))
        heartbeats = {row["slot"]: _datetime(row["result"]) for row in ledger.rows("""
            SELECT slot,result FROM operation WHERE kind='heartbeat' AND instance='scheduler'
                AND day=? AND slot IN ('buy','sell')
        """, (str(day),))}
        if not any(side in heartbeats and start <= heartbeats[side] <= end + BAR_DEADLINE
                   for side, start, end in trade_windows(day)):
            missing_heartbeat.append(str(day))
        references = _reference(feed.get("days", {}).get(str(day), {}).get("references", {}), day)
        eligible = list(_verified_execution_bars(archived_by_day[day], references))
        observations = {(bar.security, stamp(bar.start), bar.revision): bar
                        for _, start, end in trade_windows(day)
                        for bar in first_window_bars(eligible, start, end)}
        for account in accounts:
            if not ledger.rows("""
                SELECT 1 FROM operation WHERE kind='reconcile' AND instance=?
                     AND day=? AND slot='postclose' AND result='通过'
            """, (account, str(day))):
                missing_reconcile.append(f"{day} {account}")
            logged = {row["slot"] for row in ledger.rows("""
                SELECT slot FROM operation WHERE kind='window' AND instance=? AND day=?
            """, (account, str(day)))}
            if logged != {f"{symbol} {start:%H:%M}" for start in expected_starts(day) for symbol in SUPPORTED}:
                unexpected_windows.append(f"{day} {account}")
            fills = ledger.rows("""
                SELECT f.order_id,f.bar,f.processed,f.revision,o.security,o.effective,o.window_start,o.window_end,
                       COALESCE(c.used,0) AS consumed
                FROM fill f JOIN orders o ON o.id=f.order_id
                LEFT JOIN consumption c ON c.account=o.account AND c.security=o.security
                    AND c.start=f.bar AND c.revision=f.revision
                WHERE o.account=? AND o.day=? ORDER BY f.processed
            """, (account, str(day)))
            total_fills += len(fills)
            for row in fills:
                key = (row["security"], row["bar"], row["revision"])
                processed = _datetime(row["processed"])
                bar = observations.get(key)
                if (not row["consumed"] or bar is None
                        or not max(_datetime(row["effective"]), _datetime(row["window_start"])) <= bar.start
                        or bar.end > _datetime(row["window_end"])
                        or not bar.available <= processed <= bar.end + BAR_DEADLINE):
                    invalid_fills.append(f"{row['order_id']} {row['bar']}")
    report.update({"fills": total_fills, "untraceable_or_late_fills": invalid_fills,
                   "missing_intraday_heartbeat": missing_heartbeat, "missing_daily_raw": missing_raw_days,
                   "missing_daily_reconcile": missing_reconcile, "unexpected_window_coverage": unexpected_windows})
    if (stable or total_fills) and not (missing_reconcile or unexpected_windows or invalid_fills
                                     or missing_heartbeat or missing_raw_days) and (
        not stable or report["market"]["status"] == "pass"
    ):
        report["status"] = "pass"
    return report
