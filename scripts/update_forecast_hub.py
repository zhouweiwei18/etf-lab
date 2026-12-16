"""每日拉取最新行情、结算到期预测、冻结今日预测并导出静态网页看板数据。"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
    targets, data = fetch_watchlist_and_context(refresh=args.refresh)
    print(f"2. 已就绪 {len(targets)} 只关注标的及跨市场辅助序列，正在结算与更新预测台账...")
    bundle = update_and_export(targets, data, site_dir=args.site_dir, rebuild_audit=args.rebuild_audit)
    summary = bundle["summary"]
    print(
        f"3. 完成 ({time.perf_counter() - t0:.1f}s)："
        f"新冻结 {summary['new_frozen']} 条，新到期结算 {summary['newly_settled']} 条，"
        f"累计实盘定量记录 {summary['quant_live']['total']} 条，看板输出至 {args.site_dir}。"
    )


if __name__ == "__main__":
    main()
