"""核对线上账本对账、窗口记录和实际成交的原始行情引用。"""
import argparse
import json
from datetime import date
from pathlib import Path

from etflab.audit import audit_online


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sessions", nargs="+", type=date.fromisoformat)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--account", action="append", required=True, help="纳入验收的在线账户，可重复")
    parser.add_argument("--raw", type=Path, action="append", required=True, help="实际采集的原始响应文件，可重复")
    parser.add_argument("--stable", action="store_true", help="核对连续 20 日稳定性")
    parser.add_argument("--launch-session", type=date.fromisoformat, action="append", default=[],
                        help="此前三日在线闭环的交易日，可重复")
    parser.add_argument("--launch-account", action="append", default=[], help="此前三日验收使用的账户，可重复")
    args = parser.parse_args()
    report = audit_online(args.root, args.sessions, args.account, args.raw, stable=args.stable,
                          launch_sessions=args.launch_session, launch_accounts=args.launch_account)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
