"""冻结已审阅的市场清单及逐 Bar 观测，供独立回测或回放使用。"""
import json
from datetime import date, datetime, time
from pathlib import Path

from .domain import SHANGHAI, SUPPORTED
from .online import _datetime, _observations, _reference, bar_matches_reference, capture_rows


def freeze(root: Path, destination: Path, first: date, last: date, cutoff: datetime):
    payload = json.loads((root / "online-feed.json").read_text())
    calendar = [date.fromisoformat(item) for item in payload["calendar"]]
    if (sorted(set(calendar)) != calendar or first > last or first not in calendar or last not in calendar
            or not payload["calendar_source"] or cutoff.utcoffset() is None):
        raise ValueError("日历、选定区间或截止时刻无效")
    listed = {symbol: value for symbol, value in payload["listed"].items() if symbol in SUPPORTED}
    rules = {symbol: [item for item in records if item["verified"] is True and item["source"]]
             for symbol, records in payload["rules"].items() if symbol in listed}
    days = []
    for day in calendar:
        if not first <= day <= last:
            continue
        source = payload["days"].get(str(day), {})
        opening_cutoff = min(cutoff, datetime.combine(day, time(9, 30), SHANGHAI))
        references = _reference(source.get("references", {}), day)
        market = {}
        for symbol, daily in source.get("daily", {}).items():
            if (symbol in listed and daily["verified"] is True
                    and _datetime(daily["available"]) <= cutoff):
                market[symbol] = {key: daily[key] for key in ("close", "adjusted", "available")}
                market[symbol]["verified"] = True
        for symbol, reference in references.items():
            if symbol not in listed:
                continue
            row = market.setdefault(symbol, {"close": "0", "adjusted": "0", "verified": False,
                                             "available": cutoff.isoformat()})
            row.update({"reference": str(reference.reference), "lower": str(reference.lower),
                        "upper": str(reference.upper), "tradable": reference.active,
                        "reference_verified": True})
            opening = source.get("open", {}).get(symbol, {})
            if (opening.get("verified") is True and opening.get("source")
                    and _datetime(opening["available"]) <= opening_cutoff):
                row.update({"open": opening["price"], "open_verified": True,
                            "open_available": opening["available"],
                            "open_tradable": opening.get("active") is True})
        for row in [*source.get("minutes", []), *capture_rows(root, day)]:
            if row["security"] not in references or row["security"] not in market or row["source"] != payload["source"]:
                continue
            item = next(_observations([row]))
            ref = references.get(row["security"])
            if item.bar.available <= cutoff and item.eligible() and bar_matches_reference(item.bar, ref):
                market[row["security"]].setdefault("minutes", []).append({
                    key: row[key] for key in ("end", "available", "low", "high", "close", "volume",
                                              "status_known", "complete", "halted", "revision")
                })
        actions = [event for event in source.get("cash_events", [])
                   if event["verified"] is True and _datetime(event["effective"]) <= cutoff
                   and event["security"] in listed]
        complete = source.get("equity_verified") is True and all(
            market.get(symbol, {}).get("verified") is True for symbol in listed
            if date.fromisoformat(listed[symbol]) <= day
        )
        days.append({"day": str(day), "verified": complete, "market": market, "cash_events": actions})
    result = {"calendar_source": payload["calendar_source"], "source": payload["source"],
              "cutoff": cutoff.isoformat(), "listed": listed, "rules": rules,
              "unsupported_actions": [day for day in payload["unsupported_actions"]
                                      if first <= date.fromisoformat(day) <= last], "sessions": days}
    with destination.open("x") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
    return result
