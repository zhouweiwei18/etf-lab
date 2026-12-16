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
    return "\n".join(lines) + "\n"
