"""拉取两只 ETF 的历史研究样本，目录由用户指定。"""
import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import akshare
import requests

from etflab.domain import SHANGHAI

SINA_KLINE = "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20sample=/CN_MarketDataService.getKLineData"


def load_sina_minute(raw):
    payload = raw.decode("utf-8")
    return json.loads(payload[payload.index("([") + 1:payload.rindex("])") + 1])


def verify_pair(daily_path, minute_path):
    with daily_path.open(newline="") as file:
        daily = {row["date"]: row for row in csv.DictReader(file)}
    raw = minute_path.read_bytes()
    groups = defaultdict(list)
    for row in load_sina_minute(raw):
        groups[row["day"][:10]].append(row)
    return {
        "daily_rows": len(daily),
        "minute_sha256": hashlib.sha256(raw).hexdigest(),
        "sessions": [
            {"day": day, "bars": len(rows), "first": rows[0]["day"], "last": rows[-1]["day"],
             "minute_total_volume": sum(int(row["volume"]) for row in rows),
             "daily_volume": daily[day]["volume"], "last_price": rows[-1]["close"],
             "daily_close": daily[day]["close"]}
            for day, rows in sorted(groups.items()) if day in daily
        ],
    }


def collect(target):
    target.mkdir(parents=True, exist_ok=False)
    summary = {"source": "新浪，历史行情", "retrieved_at": datetime.now(SHANGHAI).isoformat(),
               "symbols": {}}
    for symbol in ("sh510300", "sz159934"):
        daily_path = target / f"{symbol}-sina-day.csv"
        minute_path = target / f"{symbol}-sina-5m.jsonp"
        frame = akshare.fund_etf_hist_sina(symbol=symbol)
        frame.to_csv(daily_path, index=False)
        response = requests.get(SINA_KLINE, params={"symbol": symbol, "scale": 5, "ma": "no", "datalen": 100},
                                timeout=10)
        response.raise_for_status()
        load_sina_minute(response.content)
        minute_path.write_bytes(response.content)
        summary["symbols"][symbol] = verify_pair(daily_path, minute_path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    collect(parser.parse_args().new_directory)
