"""每日拉取最新行情、结算到期预测、冻结今日预测并导出静态网页看板数据。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from forecast_hub.live import refresh_live
from forecast_hub.market_data import fetch_watchlist_and_context
from forecast_hub.tracker import DEFAULT_SITE_DIR, update_and_export


def main() -> None:
    parser = argparse.ArgumentParser(description="更新 Forecast Hub 台账与静态看板数据")
    parser.add_argument("--refresh", action="store_true", help="强制联网拉取最新收盘数据")
    parser.add_argument("--rebuild-audit", action="store_true", help="重算全部关注标的的 8 年样本外盲测底牌")
    parser.add_argument("--site-dir", type=Path, default=DEFAULT_SITE_DIR, help="静态看板输出目录")
    args = parser.parse_args()

    t0 = time.perf_counter()
    print(f"1. 加载自选清单与历史行情 (refresh={args.refresh})...")
    partial = False
    if args.refresh:
        targets, data, partial = refresh_live()
    else:
        targets, data = fetch_watchlist_and_context()
    print(f"2. 已就绪 {len(targets)} 只关注标的及跨市场辅助序列，正在结算与更新预测台账...")
    if partial:
        # 只持久化正常标的的台账，不能用残缺样本覆盖完整审计与网页。
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            bundle = update_and_export(targets, data, site_dir=folder, audit_path=folder / "audit.json")
        print("::warning::部分标的暂停更新，保留上一版完整看板，等待后续调度补偿")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                print("partial=true", file=out)
    else:
        bundle = update_and_export(targets, data, site_dir=args.site_dir, rebuild_audit=args.rebuild_audit)
    summary = bundle["summary"]
    print(
        f"3. 完成 ({time.perf_counter() - t0:.1f}s)："
        f"新冻结 {summary['new_frozen']} 条，新到期结算 {summary['newly_settled']} 条，"
        f"累计实盘定量记录 {summary['quant_live']['total']} 条。"
    )
    if partial and not os.environ.get("GITHUB_OUTPUT"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
