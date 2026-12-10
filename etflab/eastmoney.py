"""从已持久化的东财响应提取有来源证明的在线观测。"""
import base64
import hashlib
import json
from datetime import datetime, time
from decimal import Decimal

from .admission import expected_starts
from .domain import BAR_DEADLINE, FIVE_MINUTES, SHANGHAI, SUPPORTED, local_day

URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
SEC_IDS = dict(zip(SUPPORTED, ("1.510300", "0.159934")))


def _time(value):
    parsed = datetime.fromisoformat(value)
    local_day(parsed)
    return parsed


def _validated_contract(contract, day, at):
    scale = contract["shares_per_unit"]
    if (contract["source"] != URL or contract["timestamp"] not in ("start", "end")
            or type(scale) is not int or scale not in (1, 100)
            or contract["completed_after_end"] is not True
            or not all(isinstance(contract.get(key), str) and contract[key].strip() for key in
                       ("timing_evidence", "volume_evidence", "retention_evidence", "completion_evidence"))
            or not _time(contract["verified_at"]) <= at
            or not contract["first_day"] <= day.isoformat() <= contract["last_day"]):
        raise ValueError("采集来源、留存、时间、成交量或完整性未完成核验")
    return scale


def _data(response, symbol):
    if response.get("status") != 200 or response["source"] != URL or symbol not in SEC_IDS:
        raise ValueError("响应来源、证券或 HTTP 状态不受支持")
    raw = base64.b64decode(response["body_b64"], validate=True)
    payload = json.loads(raw)
    body = payload.get("data")
    if payload.get("rc") != 0 or not isinstance(body, dict) or body.get("code") != symbol.split(".")[1]:
        raise ValueError("行情响应的证券代码或业务状态不匹配")
    rows = body.get("klines")
    if not isinstance(rows, list):
        raise ValueError("响应缺少分时记录")
    return raw, rows


def normalize(response, contract, day, references, statuses, clock):
    """clock 返回完成检查时的实际时刻。调用方先持久化完整 response。"""
    symbol = response["security"]
    received = _time(response["received"])
    started = _time(response["started"])
    initial = clock()
    if local_day(started) != day or local_day(received) != day or not started <= received <= initial:
        raise ValueError("原始响应时点与采集日不匹配")
    scale = _validated_contract(contract, day, initial)
    raw, lines = _data(response, symbol)
    digest = hashlib.sha256(raw).hexdigest()
    reference = references.get(symbol, {})
    if (reference.get("verified") is not True or reference.get("active") is not True
            or not reference.get("source") or "available" not in reference
            or _time(reference["available"]) > datetime.combine(day, time(9, 30), SHANGHAI)):
        return [], [{"reason": "缺少经过核验的盘前价限", "security": symbol}]
    lower, upper = Decimal(reference["lower"]), Decimal(reference["upper"])
    bar_starts = set(expected_starts(day))
    by_start = {}
    for line in lines:
        fields = line.split(",")
        if len(fields) != 11:
            raise ValueError("分时记录字段数变化")
        published = datetime.fromisoformat(fields[0])
        if published.tzinfo is not None:
            raise ValueError("分时时间字段格式变化")
        published = published.replace(tzinfo=SHANGHAI)
        start = published - FIVE_MINUTES if contract["timestamp"] == "end" else published
        if start not in bar_starts:
            continue
        if start in by_start:
            raise ValueError("同一响应含相互竞争的 Bar 版本")
        by_start[start] = fields
    observations, rejected = [], []
    for start, fields in sorted(by_start.items()):
        end = start + FIVE_MINUTES
        state = statuses.get(start.isoformat(), {}).get(symbol, {})
        if started < end:
            reason = "请求发起时 Bar 尚未结束"
        elif (state.get("verified") is not True or not state.get("source") or "available" not in state
              or _time(state["available"]) < end or _time(state["available"]) > initial):
            reason = "缺少覆盖整根 Bar 的已核验交易状态"
        else:
            reason = None
        if reason is not None:
            rejected.append({"reason": reason, "security": symbol, "start": start.isoformat()})
            continue
        try:
            opening, close, high, low, volume = map(Decimal, fields[1:6])
            volume *= scale
            valid = all(value.is_finite() for value in (opening, close, high, low, volume, lower, upper))
            if not valid or not 0 < lower <= low <= min(opening, close) <= max(opening, close) <= high <= upper:
                raise ValueError("分时价格超出价限或 OHLC 关系错误")
            if volume <= 0 or volume != int(volume):
                raise ValueError("分时成交份额无效")
            if type(state.get("halted")) is not bool:
                raise ValueError("停牌状态未明确")
        except (ValueError, ArithmeticError) as exc:
            rejected.append({"reason": str(exc), "security": symbol, "start": start.isoformat()})
            continue
        available = clock()
        if not received <= available or available > end + BAR_DEADLINE:
            rejected.append({"reason": "校验时刻越过 Bar 时限", "security": symbol, "start": start.isoformat()})
            continue
        observations.append({
            "security": symbol, "source": URL, "start": start.isoformat(), "end": end.isoformat(),
            "received": received.isoformat(), "available": available.isoformat(), "open": str(opening),
            "close": str(close), "high": str(high), "low": str(low), "lower": str(lower),
            "upper": str(upper), "volume": int(volume),
            "revision": hashlib.sha256(",".join(fields).encode("utf-8")).hexdigest(), "raw_sha256": digest,
            "status_source": state["source"], "status_known": True, "halted": state["halted"],
            "complete": True, "time_confirmed": True, "interval_confirmed": True,
            "units_confirmed": True, "retention_confirmed": True, "inferred": False,
        })
    return observations, rejected
