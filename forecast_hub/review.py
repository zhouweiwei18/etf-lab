"""每次构建自动生成研究复盘，滚动区间按实际到期日统计。"""
from datetime import date, timedelta

from .evaluation import MODEL_VERSION, score


def make_review(bundle):
    today = date.fromisoformat(bundle["generated_at"][:10])
    lines = ["# 预测复盘", "", f'{today} · {MODEL_VERSION} · 排除迟发与历史回放', "",
             "方向按涨与未涨（含持平）结算。概率误差改善率相对同日历史频率，正值更好。",
             "周、月、季、半年分别取最近 7、30、90、180 个自然日。窗口会重叠，不能据此自动换模。",
             "", "|标的|周期|按时命中/到期|周|月|季|半年|非重叠窗口|判断|",
             "|---|---|---|---|---|---|---|---|---|"]
    issues = []
    for s in bundle["symbols"]:
        sym = s["symbol"]
        if s["missing_days"]:
            issues.append(f'{sym} 缺少预测的行情日共 {len(s["missing_days"])} 天，最近 {s["missing_days"][-1]}')
        if (today - date.fromisoformat(s["latest_day"])).days > 4:
            issues.append(f'{sym} 收盘数据超过四个自然日，需核对休市与数据源')
        for h, review in s["review"].items():
            stat = s["live_stats"][h]
            rows = [dict(target=r["target_day"], y=int(r["actual_return"] > 0),
                         p={MODEL_VERSION: r["up_probability"], **r["comparisons"]})
                    for r in s["live_records"] if r["source"] == "quant" and r["model_version"] == MODEL_VERSION
                    and r["horizon"] == int(h) and r["status"] == "settled" and r.get("late") is False
                    and r.get("comparisons")]
            values = []
            for span in (7, 30, 90, 180):
                start = (today - timedelta(days=span-1)).isoformat()
                result = score([r for r in rows if start <= r["target"] <= str(today)])
                values.append(f'{result["bss"]:+.1%} ({result["n"]})' if result["bss"] is not None else "—")
            lines.append(f'|{sym}|T+{h}|{stat["hits"]}/{stat["settled"]}|{"|".join(values)}|'
                         f'{review["windows"]}|{review["trend"]}|')
            issues.extend(f"{sym} T+{h} {alert}" for alert in review["alerts"])
            for name, metrics in review["ranking"].items():
                if metrics.get("review"):
                    issues.append(f"{sym} T+{h} {name} 通过前瞻初筛，需复核，正式版本未改变")
    lines += ["", "## 需关注", "", *(f"- {item}" for item in issues or ["暂无触发项，样本不足不代表已验证"])]
    lines.extend(["", *vol_risk_report(bundle["symbols"])])
    lines.extend(["", *selection_report(bundle["symbols"])])
    return "\n".join(lines) + "\n"


def vol_risk_report(symbols):
    """汇总未来 10/20 日波动风险预警与 forecasthub-v2 校准方向。"""
    level_zh = {"high": "高波警戒", "watch": "波动升温", "calm": "波动平稳"}
    lines = ["## 波动风险预警 (volrisk-v1) 与 v2 校准方向", "",
             "|标的|周期|当前波动风险|高波概率|年化20日/中位数|盲测 AUC / BSS|控仓回撤|v2 校准方向|",
             "|---|---|---|---|---|---|---|---|"]
    for s in symbols:
        vr = s.get("vol_risk") or {}
        for h in ("10", "20"):
            lat = (vr.get("latest") or {}).get(h) or {}
            aud = (vr.get("audit") or {}).get(h) or {}
            v2 = (s.get("latest_v2") or {}).get(h) or {}
            lvl = level_zh.get(lat.get("risk_level"), "—")
            prob = f'{lat["high_vol_prob"]:.1%}' if lat.get("high_vol_prob") is not None else "—"
            vols = (f'{lat["current_vol_20"]:.1%} / {lat["baseline_median_vol"]:.1%}'
                    if lat.get("current_vol_20") is not None else "—")
            auc = f'{aud["non_overlap_auc"]:.3f}' if aud.get("non_overlap_auc") is not None else "—"
            bss = f'{aud["bss"]:+.3f}' if aud.get("bss") is not None else "—"
            mdd = (f'{aud["bh_mdd"]:.1%}→{aud["sig_mdd"]:.1%}'
                   if aud.get("bh_mdd") is not None and aud.get("sig_mdd") is not None else "—")
            if v2.get("signal_mode") == "abstain_no_edge":
                v2_txt = "无方向优势 · 观望"
            elif v2:
                d_zh = "偏涨" if v2["direction"] == "bullish" else "偏跌"
                p_dir = v2["up_probability"] if v2["direction"] == "bullish" else 1.0 - v2["up_probability"]
                v2_txt = f'{d_zh} {p_dir:.1%} ({v2["tier"]})'
            else:
                v2_txt = "—"
            lines.append(f'|{s["symbol"]}|T+{h}|{lvl}|{prob}|{vols}|{auc} / {bss}|{mdd}|{v2_txt}|')
    return lines


def selection_report(symbols):
    """历史选模对照单独成表，避免混入前瞻成绩。"""
    from .selection import SELECTOR, summarize
    labels = {MODEL_VERSION: "正式三专家", "frequency": "历史频率", "shrink-v1": "概率收缩",
              "us-vix-v1": "美股波动率", "cn-volume-v1": "A 股成交量", "gold-lead-v1": "隔夜黄金",
              "adaptive-v2": "年度软集成 v2", "regime-v2": "周期正则核心因子",
              "downside-v2": "下跌风险感知", "horizon-v2": "中长周期融合"}
    lines = ["## 年度选模 · 历史测试", "",
             "滚动测试按预测年锁定权重，日常训练只读取当时已到期标签。固定测试在验证年之前停止参数更新，次年只评分。均不计入前瞻成绩。",
             "", "|标的|周期|应用年|主选/主权|滚动测试数|命中(正式 → v2)|下跌识别(正式 → v2)|固定测试(正式 → v2)|资格|",
             "|---|---|---|---|---|---|---|---|---|"]
    groups = {}
    def rates(scores, metric="accuracy"):
        if not scores or scores[MODEL_VERSION].get(metric) is None or scores.get(SELECTOR, {}).get(metric) is None:
            return "—"
        return f'{scores[MODEL_VERSION][metric]:.2%} → {scores[SELECTOR][metric]:.2%}'
    for s in symbols:
        for h, p in s["selection"].items():
            groups.setdefault(p["year"], []).append(p)
            status = "并行验证" if p["eligible"] else "仅研究"
            model = labels.get(p["model"], p["model"]) if p["ready"] else "样本不足"
            test = p.get("test", {})
            holdout = p.get("holdout") or {}
            lines.append(f'|{s["symbol"]}|T+{h}|{p["year"]}|{model}|{test.get("n", 0)}|'
                         f'{rates(test, "accuracy")}|{rates(test, "downside_recall")}|'
                         f'{rates(holdout.get("test"), "accuracy")}|{status}|')
    for year, plans in groups.items():
        summary = summarize(plans)
        if summary:
            lines.extend(["", f'{year} 年计划 · 按标的、周期、测试年等权。滚动 {summary["n"]} 条，'
                          f'命中 {rates(summary["test"], "accuracy")}，'
                          f'平衡 {rates(summary["test"], "balanced")}，'
                          f'下跌识别 {rates(summary["test"], "downside_recall")}。'
                          f'固定 {summary["holdout_n"]} 条，命中 {rates(summary["holdout"], "accuracy")}。'])
    return lines
