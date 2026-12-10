"""从本机审核后的行情清单冻结可重跑的研究快照。"""
import argparse
from datetime import date, datetime
from pathlib import Path

from etflab.snapshot import freeze


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("last", type=date.fromisoformat)
    parser.add_argument("cutoff", type=datetime.fromisoformat, help="带时区的输入截止时点")
    parser.add_argument("destination", type=Path, help="新快照路径，包含策略预热交易日")
    parser.add_argument("--root", type=Path, default=Path("data"))
    args = parser.parse_args()
    snapshot = freeze(args.root, args.destination, args.first, args.last, args.cutoff)
    print(f"{len(snapshot['sessions'])} 个交易日已冻结至 {args.destination}")
