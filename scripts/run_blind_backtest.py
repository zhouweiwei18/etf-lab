"""运行 14 只中美指数与场内外基金的多年严格样本外滚动盲测并生成报告。"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
from statistics import mean
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from forecast_hub.backtest import evaluate_symbol_horizon
from forecast_hub.market_data import ALL_DEFAULT_SPECS, DEFAULT_TARGET_SPECS, fetch_all_research_data
from forecast_hub.predictor import HORIZONS

OUT_DIR = ROOT / "data" / "forecast_hub_cache"
_WORKER_DATA = None


def _init_worker():
    global _WORKER_DATA
    _WORKER_DATA = fetch_all_research_data(refresh=False)


def _run_one(args: tuple[str, int, int]) -> dict:
    symbol, horizon, step = args
    return evaluate_symbol_horizon(ALL_DEFAULT_SPECS[symbol], _WORKER_DATA, horizon, step=step)


def _fmt_pct(val: float | None, signed: bool = False) -> str:
    if val is None:
        return "—"
    return f"{val:+.1%}" if signed else f"{val:.1%}"


def _fmt_pp(a: float | None, b: float | None) -> str:
    if a is None or b is None:
        return "—"
    return f"{(a - b) * 100:+.1f} pp"


def build_markdown_report(results: list[dict], elapsed_sec: float) -> str:
    lines: list[str] = []
    lines.append("# 中美核心指数与场内外基金：多年历史样本外准确率盲测报告")
    lines.append("")
    lines.append("> **严格无未来函数声明**：所有预测均在历史每一评估日 `t` 严格只使用 `<= t` 可观测数据训练；跨市场对齐时，A 股/国内基金在 `D` 日收盘预测仅读取严格早于 `D` (`< D`) 的隔夜美股与全球指标；训练集样本严格满足 `i + H <= t`；历史回放用于研究，已查看的样本不能当作未知未来。")
    lines.append("")
    lines.append(f"- 覆盖标的：**14 只**（A 股核心指数 5 只、美股核心指数 3 只、场内 ETF 3 只、场外公募基金 3 只）")
    lines.append(f"- 测试周期：`T+5`、`T+10`、`T+20`（滚动步长 `step=2` 个交易日，另附严格非重叠窗口核验）")
    lines.append(f"- 耗时：`{elapsed_sec:.1f}s`")
    lines.append("")

    # 1. 分周期总览汇总
    lines.append("## 一、总体对比总览（按预测周期均值）")
    lines.append("")
    lines.append("| 周期 | 朴素基准全量 | 旧版 8 因子全量 | 新模型全量 | 新模型中+高把握 (覆盖率) | 新模型高把握出手 (覆盖率) | 高把握 vs 同日基准 | 高把握非重叠窗口 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")

    for h in (5, 10, 20):
        sub = [r for r in results if r["horizon"] == h]
        def avg_acc(mname):
            vals = [r["models"][mname]["binary_acc"] for r in sub if r["models"][mname]["binary_acc"] is not None]
            return mean(vals) if vals else None
        def avg_cov(mname):
            vals = [r["models"][mname]["coverage"] for r in sub]
            return mean(vals) if vals else 0.0
        def avg_no_ov(mname):
            vals = [r["models"][mname]["non_overlap_acc"] for r in sub if r["models"][mname]["non_overlap_acc"] is not None]
            return mean(vals) if vals else None

        b_acc = avg_acc("Baseline-Naive")
        l_acc = avg_acc("Legacy-8Factor")
        f_acc = avg_acc("ForecastHub-Full")
        mh_acc = avg_acc("ForecastHub-MidHigh")
        hi_acc = avg_acc("ForecastHub-HighConviction")
        matching = [r["comparison"]["frequency"]["high_accuracy"] for r in sub
                    if r["comparison"]["frequency"]["high_accuracy"] is not None]
        lines.append(
            f"| T+{h} | {_fmt_pct(b_acc)} | {_fmt_pct(l_acc)} | {_fmt_pct(f_acc)} | "
            f"{_fmt_pct(mh_acc)} ({avg_cov('ForecastHub-MidHigh'):.1%}) | "
            f"{_fmt_pct(hi_acc)} ({avg_cov('ForecastHub-HighConviction'):.1%}) | "
            f"{_fmt_pp(hi_acc, mean(matching) if matching else None)} | {_fmt_pct(avg_no_ov('ForecastHub-HighConviction'))} |"
        )
    lines.append("")

    # 2. 按资产类别汇总 (取 T+10 与 T+20 重点 + T+5)
    type_names = {
        "cn_index": "A股核心指数 (5只)",
        "us_index": "美股核心指数 (3只)",
        "cn_etf": "场内 ETF (3只)",
        "cn_fund": "场外公募基金 (3只)",
    }
    lines.append("## 二、按四类资产分层对比（识别“哪类好测、哪类难测”）")
    lines.append("")
    lines.append("| 资产类别 | 周期 | 朴素基准 | 旧版 8 因子 | 新模型全量 | 新模型平衡准确率 | 高把握准确率 (覆盖率) | 一直持有 vs 信号仓位最大回撤 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for atype, label in type_names.items():
        for h in (5, 10, 20):
            sub = [r for r in results if r["asset_type"] == atype and r["horizon"] == h]
            if not sub:
                continue
            b = mean(r["models"]["Baseline-Naive"]["binary_acc"] for r in sub)
            l = mean(r["models"]["Legacy-8Factor"]["binary_acc"] for r in sub)
            f = mean(r["models"]["ForecastHub-Full"]["binary_acc"] for r in sub)
            bal_vals = [r["models"]["ForecastHub-Full"]["balanced_acc"] for r in sub if r["models"]["ForecastHub-Full"]["balanced_acc"] is not None]
            bal = mean(bal_vals) if bal_vals else None
            hi_vals = [r["models"]["ForecastHub-HighConviction"]["binary_acc"] for r in sub if r["models"]["ForecastHub-HighConviction"]["binary_acc"] is not None]
            hi = mean(hi_vals) if hi_vals else None
            hi_cov = mean(r["models"]["ForecastHub-HighConviction"]["coverage"] for r in sub)
            bh_mdd = mean(r["nav_check"]["bh_mdd"] for r in sub if r["nav_check"]["bh_mdd"] is not None)
            sig_mdd = mean(r["nav_check"]["sig_mdd"] for r in sub if r["nav_check"]["sig_mdd"] is not None)
            lines.append(
                f"| {label} | T+{h} | {_fmt_pct(b)} | {_fmt_pct(l)} | {_fmt_pct(f)} | "
                f"{_fmt_pct(bal)} | {_fmt_pct(hi)} ({hi_cov:.1%}) | {_fmt_pct(bh_mdd)} → {_fmt_pct(sig_mdd)} |"
            )
    lines.append("")

    # 3. 逐标的明细（以 T+10 和 T+20 展示完整明细，附 T+5 摘要）
    for h in (10, 20, 5):
        lines.append(f"## 三、逐标的详细盲测成绩（T+{h}）")
        lines.append("")
        lines.append("| 标的 | 名称 | 盲测区间 | 样本数 | 基准 | 旧版8因子 | 新模型全量 (平衡) | 看多/看空胜率 | 高把握 (样本/覆盖) | 非重叠准确率 | 信号仓位年化/回撤 vs 满仓 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for r in [x for x in results if x["horizon"] == h]:
            m_b = r["models"]["Baseline-Naive"]
            m_l = r["models"]["Legacy-8Factor"]
            m_f = r["models"]["ForecastHub-Full"]
            m_hi = r["models"]["ForecastHub-HighConviction"]
            nav = r["nav_check"]
            lines.append(
                f"| `{r['symbol']}` | {r['name']} | {r['eval_start']}~{r['eval_end']} | {r['eval_count']} | "
                f"{_fmt_pct(m_b['binary_acc'])} | {_fmt_pct(m_l['binary_acc'])} | "
                f"{_fmt_pct(m_f['binary_acc'])} ({_fmt_pct(m_f['balanced_acc'])}) | "
                f"{_fmt_pct(m_f['bullish_prec'])} / {_fmt_pct(m_f['bearish_prec'])} | "
                f"{_fmt_pct(m_hi['binary_acc'])} ({m_hi['samples']}/{m_hi['coverage']:.0%}) | "
                f"{_fmt_pct(m_hi['non_overlap_acc'])} ({m_hi['non_overlap_samples']}) | "
                f"{_fmt_pct(nav['sig_ann'], True)}/{_fmt_pct(nav['sig_mdd'])} vs {_fmt_pct(nav['bh_ann'], True)}/{_fmt_pct(nav['bh_mdd'])} |"
            )
        lines.append("")

    return "\n".join(lines)


def main():
    t0 = time.perf_counter()
    print("1. 确认本地缓存历史数据就绪...")
    fetch_all_research_data(refresh=False)
    jobs = [(spec.symbol, h, 2) for spec in DEFAULT_TARGET_SPECS for h in HORIZONS]
    workers = min(8, max(2, (os.cpu_count() or 4) - 1))
    print(f"2. 使用 {workers} 进程并行运行 14 标的 × 3 周期（共 {len(jobs)} 组）严格样本外滚动盲测...")
    order = {(sym, h): idx for idx, (sym, h, _) in enumerate(jobs)}
    results_map: dict[tuple[str, int], dict] = {}
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker) as pool:
        futs = [pool.submit(_run_one, job) for job in jobs]
        done = 0
        for fut in as_completed(futs):
            res = fut.result()
            results_map[(res["symbol"], res["horizon"])] = res
            done += 1
            if done % 6 == 0 or done == len(jobs):
                print(f"   进度 {done}/{len(jobs)} ({time.perf_counter() - t0:.1f}s)")
    results = [results_map[(sym, h)] for sym, h, _ in jobs]
    elapsed = time.perf_counter() - t0
    print(f"3. 盲测完成，耗时 {elapsed:.1f}s。写出结果文件...")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / "blind_test_results.json"
    md_path = OUT_DIR / "blind_test_report.md"
    json_path.write_text(json.dumps({"elapsed_sec": round(elapsed, 2), "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    md_text = build_markdown_report(results, elapsed)
    md_path.write_text(md_text, encoding="utf-8")
    print(f"已写入:\n  {json_path}\n  {md_path}")


if __name__ == "__main__":
    main()
