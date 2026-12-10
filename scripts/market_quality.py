"""从真实采集日期和本机证据读取行情覆盖率、延迟和修订。"""
import argparse
import json
from datetime import date
from pathlib import Path

from etflab.online import observe_market_quality


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sessions", nargs="+", type=date.fromisoformat)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--stable", action="store_true", help="使用 20 日行情门槛")
    args = parser.parse_args()
    feed = json.loads((args.root / "online-feed.json").read_text())
    report = observe_market_quality(args.root, feed, args.sessions, stable=args.stable)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
