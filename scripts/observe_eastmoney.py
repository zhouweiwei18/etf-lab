"""在单个真实交易日保存东财 5 分钟原始响应及可选的已核验观测。"""
import argparse
import base64
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date, datetime, time as wall_time, timedelta
from pathlib import Path

from akshare.utils import http

from etflab.domain import SHANGHAI
from etflab.eastmoney import SEC_IDS, URL, normalize


def observe(security, day):
    params = {"fields1": "f1,f2,f3,f4,f5,f6",
              "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
              "klt": "5", "fqt": "0", "secid": SEC_IDS[security],
              "beg": day.strftime("%Y%m%d"), "end": day.strftime("%Y%m%d")}
    started = datetime.now(SHANGHAI)
    try:
        response = http.get(URL, params=params, timeout=3)
        received = datetime.now(SHANGHAI)
        return {"security": security, "source": URL, "started": started.isoformat(),
                "received": received.isoformat(), "status": response.status_code,
                "body_b64": base64.b64encode(response.content).decode("ascii")}
    except Exception as exc:
        return {"security": security, "source": URL, "started": started.isoformat(),
                "received": datetime.now(SHANGHAI).isoformat(),
                "error": type(exc).__name__, "detail": str(exc)[:250]}


def windows(day):
    return [(datetime.combine(day, wall_time(9, 40), SHANGHAI),
             datetime.combine(day, wall_time(9, 55, 30), SHANGHAI)),
            (datetime.combine(day, wall_time(10), SHANGHAI),
             datetime.combine(day, wall_time(10, 15, 30), SHANGHAI))]


def capture(day, out, retention_evidence, contract_path=None, root=None):
    now = datetime.now(SHANGHAI)
    first, last = windows(day)[0][0], windows(day)[-1][1]
    if now.date() != day or now >= last or first - now > timedelta(minutes=20):
        raise ValueError("仅可在指定真实交易日 09:20 至采集结束前启动")
    with ExitStack() as stack:
        evidence = stack.enter_context(out.open("x"))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))
        normalized = notes = None
        if contract_path is not None:
            if root is None:
                raise ValueError("规范化采集需要指定运行目录")
            contract = json.loads(contract_path.read_text())
            directory = root / "observations"
            directory.mkdir(exist_ok=True, parents=True)
            normalized = stack.enter_context((directory / f"{day}.jsonl").open("x"))
            notes = stack.enter_context((directory / f"{day}.rejected.jsonl").open("x"))
        for start, end in windows(day):
            sample_at = max(start, datetime.now(SHANGHAI))
            while sample_at <= end:
                now = datetime.now(SHANGHAI)
                if now > end:
                    break
                if sample_at > now:
                    time.sleep((sample_at - now).total_seconds())
                futures = [pool.submit(observe, security, day) for security in SEC_IDS]
                rows = [future.result() for future in futures]
                for entry in rows:
                    entry["retention_evidence"] = retention_evidence
                    evidence.write(json.dumps(entry, ensure_ascii=False) + "\n")
                evidence.flush()
                os.fsync(evidence.fileno())
                if any(row.get("status") in (401, 403, 429) or "error" in row for row in rows):
                    raise RuntimeError("行情访问失败，当前采集已终止，保留现场证据")
                if normalized is not None:
                    _publish(rows, contract, day, root, normalized, notes)
                after = datetime.now(SHANGHAI)
                sample_at += timedelta(seconds=5)
                if sample_at < after:
                    sample_at = after + timedelta(seconds=5)
    return out


def _publish(responses, contract, day, root, normalized, notes):
    try:
        feed = json.loads((root / "online-feed.json").read_text())
        if feed["source"] != URL or day.isoformat() not in feed["calendar"] or not feed["calendar_source"]:
            raise ValueError("采集日或来源不在已核验清单内")
        session = feed["days"][day.isoformat()]
    except (OSError, KeyError, ValueError) as exc:
        notes.write(json.dumps({"reason": str(exc)}, ensure_ascii=False) + "\n")
        notes.flush()
        return
    for response in responses:
        try:
            rows, rejected = normalize(response, contract, day, session["references"],
                                       session.get("bar_status", {}), lambda: datetime.now(SHANGHAI))
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            rows, rejected = [], [{"security": response["security"], "reason": str(exc)}]
        for row in rows:
            normalized.write(json.dumps(row, ensure_ascii=False) + "\n")
        for rejection in rejected:
            notes.write(json.dumps(rejection, ensure_ascii=False) + "\n")
    normalized.flush()
    notes.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verified_trading_day", type=date.fromisoformat)
    parser.add_argument("new_evidence_file", type=Path)
    parser.add_argument("--root", type=Path, help="在线调度目录")
    parser.add_argument("--contract", type=Path, help="已核验的行情来源契约，可选")
    parser.add_argument("--retention-evidence", required=True, help="确认原始响应允许留存的出处")
    args = parser.parse_args()
    if not args.retention_evidence.strip():
        parser.error("原始响应留存出处不能为空")
    print(capture(args.verified_trading_day, args.new_evidence_file, args.retention_evidence,
                  args.contract, args.root))
