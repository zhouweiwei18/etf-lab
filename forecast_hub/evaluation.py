"""所有评分在同一标的、周期和基准日配对。候选不替换正式预测。"""
from collections import defaultdict
from statistics import mean

import numpy as np

from .regime import predict_regime_candidates

MODEL_VERSION = "forecasthub-v1"
FREQUENCY = "frequency"
CALIBRATED = "shrink-v1"


def comparisons(spec, bundle, t, h, probability, *, fit_through=None):
    """只从已到期的历史标签估算上涨频率、分市场条件频率及 v2 核心候选。"""
    c = bundle["closes"]
    cutoff = t if fit_through is None else min(t, fit_through)
    start = max(60, cutoff - h - 1800)
    idx = np.arange(start, cutoff - h + 1)
    y = c[idx + h] > c[idx]
    base = float(y.mean())
    if spec.market == "US":
        name, feature = "us-vix-v1", "vix_pct_252"
    elif spec.ext_lead_symbol == "MACRO.GOLD":
        name, feature = "gold-lead-v1", "ext_lead_ret_5d"
    else:
        name, feature = "cn-volume-v1", "cn_turnover_pct_120"
    x = bundle["features"][:, bundle["feature_names"].index(feature)]
    same = (idx >= 200) & ((x[idx] > 0) == (x[t] > 0))
    conditional = float((y[same].sum() + 100 * base) / (same.sum() + 100))
    out = {
        FREQUENCY: base, "always-up": 1.0, "ma20": float(c[t] >= c[t-19:t+1].mean()),
        "momentum20": float(c[t] >= c[t-20]), "reversal5": float(c[t] < c[t-5]),
        CALIBRATED: (probability + base) / 2, name: conditional,
    }
    if "core_features" in bundle:
        out.update(predict_regime_candidates(bundle, t, h, base, fit_through=fit_through))
    return out


def skill(loss, baseline):
    return round(1 - loss / baseline, 6) if baseline > 0 else None


def nonoverlap(rows):
    out = []
    for row in rows:
        if not out or row["day"] >= out[-1]["target"]:
            out.append(row)
    return out


def score(rows, name=MODEL_VERSION):
    if not rows:
        return dict(n=0, accuracy=None, bss=None, edge=None)
    p = np.array([r["p"][name] for r in rows])
    b = np.array([r["p"][FREQUENCY] for r in rows])
    y = np.array([r["y"] for r in rows])
    correct = (p >= .5) == y
    rate = float(correct.mean())
    loss = float(np.mean((p-y)**2))
    baseline = float(np.mean((b-y)**2))
    bins = []
    for k in range(10):
        mask = np.minimum((p * 10).astype(int), 9) == k
        if mask.any():
            bins.append(dict(n=int(mask.sum()), forecast=float(p[mask].mean()), actual=float(y[mask].mean())))
    return dict(n=len(rows), accuracy=rate, brier=loss, bss=skill(loss, baseline),
                edge=rate-float(((b >= .5) == y).mean()), calibration=bins,
                balanced=float((correct[y == 1].mean()+correct[y == 0].mean())/2) if len(set(y)) == 2 else None,
                downside_recall=float(correct[y == 0].mean()) if (y == 0).any() else None,
                bearish=float(correct[p < .5].mean()) if (p < .5).any() else None)


def paired_lower(rows, name, reference):
    """非重叠时间序列上按连续四段循环分块，单侧 95%，为 24 组 × 6 候选 × 2 对照校正。"""
    if len(rows) < 40:
        return None
    delta = np.asarray([(r["p"][reference]-r["y"])**2 - (r["p"][name]-r["y"])**2 for r in rows])
    blocks = sum(np.roll(delta, i) for i in range(4)) / 4
    samples = np.random.default_rng(42).choice(blocks, size=(20000, len(rows)//4)).mean(axis=1)
    return float(np.quantile(samples, .05/288))


def evaluate(rows):
    if not rows:
        return {}
    separate = nonoverlap(rows)
    high = [r for r in rows if r["tier"] == "high"]
    years = defaultdict(list)
    for r in rows:
        years[r["day"][:4]].append(r)
    results = {}
    for name in rows[0]["p"]:
        metrics = score(rows, name)
        metrics["annual"] = {year: score(group, name)["bss"] for year, group in years.items()}
        metrics["high_accuracy"] = score(high, name)["accuracy"]
        if name == CALIBRATED or name.endswith(("-v1", "-v2")) and name != MODEL_VERSION:
            lower = [paired_lower(separate, name, ref) for ref in (FREQUENCY, MODEL_VERSION)]
            metrics["lower"] = lower
            metrics["eligible"] = (
                len(nonoverlap(high)) >= 20 and len(years) >= 3 and all(x is not None and x > 0 for x in lower)
                and sum((v or 0) > 0 for v in metrics["annual"].values()) > len(years)/2
                and metrics["edge"] > 0 and metrics["accuracy"] >= results[MODEL_VERSION]["accuracy"]
                and bool(high) and metrics["high_accuracy"] >= results[FREQUENCY]["high_accuracy"]
            )
        results[name] = metrics
    return results


def live_review(records, horizon):
    """限单标的。旧记录没有冻结对照时仅计方向，不补造历史预测。"""
    settled = [r for r in records if r["horizon"] == horizon and r.get("late") is False
               and r["status"] == "settled" and r.get("actual_return") is not None]
    official = {r["base_day"]: r for r in settled
                if r["source"] == "quant" and r["model_version"] == MODEL_VERSION and r.get("comparisons")}
    pairs = []
    for day, r in sorted(official.items()):
        pairs.append(dict(day=day, target=r["target_day"], y=int(r["actual_return"] > 0),
                          tier=r["tier"], p={MODEL_VERSION: r["up_probability"], **r["comparisons"]}))
    windows_all = nonoverlap(pairs)
    before, recent = windows_all[-40:-20], windows_all[-20:]
    previous, current = score(before), score(recent)
    trend = "样本不足"
    if len(recent) == 20 and current["bss"] is not None and current["bss"] <= 0:
        trend = "近期未胜基准"
    elif len(before) == 20 and previous["bss"] is not None and current["bss"] is not None:
        if current["bss"] > previous["bss"] and current["edge"] >= previous["edge"]:
            trend = "近期改善"
        elif current["bss"] < previous["bss"] and current["edge"] <= previous["edge"]:
            trend = "近期退化"
        else:
            trend = "改善不明确"
    ranking = {}
    for name in sorted({key for row in pairs for key in row["p"]}):
        subset = [r for r in pairs if name in r["p"]]
        ranking[name] = score(subset, name)
        if name.endswith(("-v1", "-v2")) and name != MODEL_VERSION:
            windows = nonoverlap(subset)
            lower = [paired_lower(windows, name, ref) for ref in (FREQUENCY, MODEL_VERSION)]
            ranking[name]["review"] = (all(v is not None and v > 0 for v in lower)
                                       and ranking[name]["edge"] > 0
                                       and ranking[name]["accuracy"] >= score(subset)["accuracy"])
    ai = defaultdict(list)
    for r in settled:
        if r["source"] != "llm" or r["base_day"] not in official:
            continue
        q = official[r["base_day"]]
        if r["target_day"] != q["target_day"] or r["actual_return"] != q["actual_return"]:
            continue
        ai[r["model_version"]].append(dict(y=int(q["actual_return"] > 0), p={
            FREQUENCY: q["comparisons"][FREQUENCY], MODEL_VERSION: q["up_probability"],
            "ai": r["up_probability"], "blend": (r["up_probability"] + q["up_probability"])/2}))
    alerts = []
    if trend in ("近期退化", "近期未胜基准"):
        alerts.append(trend)
    high = [r for r in pairs if r["tier"] == "high"]
    if len(nonoverlap(high)) >= 20 and score(high)["edge"] <= 0:
        alerts.append("强信号未胜同日基准")
    if len(windows_all) >= 20 and current["bss"] is not None and current["bss"] < 0:
        alerts.append("最近20个非重叠窗口概率误差高于基准")
    return dict(alerts=alerts, trend=trend, windows=len(windows_all), previous=previous, recent=current,
                high=score([r for r in pairs if r["tier"] == "high"]), ranking=ranking,
                ai={model: {key: score(rows, key) for key in ("ai", MODEL_VERSION, "blend")}
                    for model, rows in ai.items()})
