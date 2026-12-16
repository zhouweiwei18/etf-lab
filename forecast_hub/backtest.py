"""对比盲测评估器：Baseline-Naive vs Legacy-8Factor vs ForecastHub-Full vs HighConviction。"""

from __future__ import annotations

import math
from statistics import mean

import numpy as np

from .market_data import AssetSpec, DEFAULT_TARGET_SPECS
from .evaluation import MODEL_VERSION, evaluate
from .predictor import HORIZONS, predict_series


def _legacy_build_features(klines: list[dict], index: int) -> list[float] | None:
    if index < 60 or index >= len(klines):
        return None
    closes = [float(row["adjusted_close"]) for row in klines[max(0, index - 119) : index + 1]]
    volumes = [float(row.get("volume") or 0.0) for row in klines[max(0, index - 119) : index + 1]]
    c = closes[-1]
    if c <= 0 or closes[-6] <= 0 or closes[-21] <= 0 or closes[-61] <= 0:
        return None
    ret_5 = c / closes[-6] - 1.0
    ret_20 = c / closes[-21] - 1.0
    ret_60 = c / closes[-61] - 1.0
    ma20 = sum(closes[-20:]) / 20.0
    ma60 = sum(closes[-60:]) / 60.0
    ma120 = sum(closes[-120:]) / len(closes[-120:])
    ma20_dev = c / ma20 - 1.0 if ma20 > 0 else 0.0
    ma60_dev = c / ma60 - 1.0 if ma60 > 0 else 0.0
    ma120_dev = c / ma120 - 1.0 if ma120 > 0 else 0.0
    gains = sum(max(0.0, curr - prev) for prev, curr in zip(closes[-15:-1], closes[-14:]))
    losses = sum(max(0.0, prev - curr) for prev, curr in zip(closes[-15:-1], closes[-14:]))
    rsi_norm = 0.0 if (gains + losses == 0) else ((100.0 * gains / (gains + losses)) - 50.0) / 50.0
    v5 = sum(volumes[-5:]) / 5.0
    v20 = sum(volumes[-20:]) / 20.0
    vol_ratio = max(-1.0, min(2.0, (v5 / v20 - 1.0) if v20 > 0 else 0.0))
    return [ret_5, ret_20, ret_60, ma20_dev, ma60_dev, ma120_dev, rsi_norm, vol_ratio]


def legacy_precompute(klines: list[dict]) -> list[list[float] | None]:
    return [_legacy_build_features(klines, i) for i in range(len(klines))]


def legacy_predict_at_index(
    klines: list[dict],
    eval_index: int,
    horizon_days: int,
    *,
    precomputed_features: list[list[float] | None],
) -> dict | None:
    query = precomputed_features[eval_index]
    if query is None:
        return None
    x_train, y_cls, y_reg = [], [], []
    for i in range(60, eval_index - horizon_days + 1):
        feat = precomputed_features[i]
        if feat is None:
            continue
        c0 = float(klines[i]["adjusted_close"])
        c1 = float(klines[i + horizon_days]["adjusted_close"])
        if c0 <= 0 or c1 <= 0:
            continue
        fwd_ret = max(-0.30, min(0.30, c1 / c0 - 1.0))
        x_train.append(feat)
        y_cls.append(1.0 if fwd_ret > 0 else 0.0)
        y_reg.append(fwd_ret)
    if len(x_train) < 35:
        return None

    x_arr = np.asarray(x_train, dtype=np.float64)
    q_arr = np.asarray(query, dtype=np.float64)
    y_c = np.asarray(y_cls, dtype=np.float64)
    y_r = np.asarray(y_reg, dtype=np.float64)

    means = np.mean(x_arr, axis=0)
    var = np.mean((x_arr - means) ** 2, axis=0)
    stds = np.where(var > 1e-12, np.sqrt(var), 1.0)
    x_std = np.clip((x_arr - means) / stds, -4.0, 4.0)
    q_std = np.clip((q_arr - means) / stds, -4.0, 4.0)

    n, d = x_std.shape
    w = np.zeros(d, dtype=np.float64)
    b = 0.0
    lr = 0.25
    for _ in range(120):
        z = np.clip(x_std @ w + b, -20.0, 20.0)
        err = 1.0 / (1.0 + np.exp(-z)) - y_c
        b -= lr * float(np.mean(err))
        w -= lr * ((x_std.T @ err) / n + (4.0 / n) * w)
    logit = float(np.dot(w, q_std)) + b
    up_prob = max(0.05, min(0.95, 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, logit))))))

    y_mean = float(np.mean(y_r))
    xtx = x_std.T @ x_std
    xtx[np.arange(d), np.arange(d)] += 12.0
    w_reg = np.linalg.solve(xtx, x_std.T @ (y_r - y_mean))
    exp_ret = max(-0.15, min(0.15, float(np.dot(w_reg, q_std)) + y_mean))
    return {"up_probability": up_prob, "expected_return": exp_ret}


def _classify_tri(ret: float, threshold: float = 0.015) -> str:
    if abs(ret) < threshold - 1e-15:
        return "neutral"
    return "bullish" if ret > 0 else "bearish"


def _compute_metrics(records: list[dict], total_evals: int, horizon_days: int) -> dict:
    n = len(records)
    if n == 0:
        return {
            "samples": 0,
            "coverage": 0.0,
            "binary_acc": None,
            "balanced_acc": None,
            "bullish_count": 0,
            "bullish_prec": None,
            "bearish_count": 0,
            "bearish_prec": None,
            "tri_acc": None,
            "brier": None,
            "mae": None,
            "non_overlap_samples": 0,
            "non_overlap_acc": None,
        }

    tp = fp = tn = fn = 0
    tri_hits = 0
    briers = []
    maes = []
    for r in records:
        pred_up = r["prob"] >= 0.5
        act_up = bool(r["actual_up"])
        if pred_up and act_up:
            tp += 1
        elif pred_up and not act_up:
            fp += 1
        elif not pred_up and not act_up:
            tn += 1
        else:
            fn += 1

        if _classify_tri(r["exp_ret"]) == _classify_tri(r["actual_ret"]):
            tri_hits += 1
        briers.append((r["prob"] - r["actual_up"]) ** 2)
        maes.append(abs(r["exp_ret"] - r["actual_ret"]))

    tpr = tp / (tp + fn) if (tp + fn) > 0 else None
    tnr = tn / (tn + fp) if (tn + fp) > 0 else None
    balanced_acc = (0.5 * (tpr + tnr)) if (tpr is not None and tnr is not None) else None

    # 非重叠窗口（相邻选中点至少间隔 horizon_days 个交易日）
    non_ov_hits = 0
    non_ov_n = 0
    last_idx = -10**9
    for r in records:
        if r["eval_idx"] - last_idx >= horizon_days:
            last_idx = r["eval_idx"]
            non_ov_n += 1
            if (r["prob"] >= 0.5) == bool(r["actual_up"]):
                non_ov_hits += 1

    return {
        "samples": n,
        "coverage": round(n / max(1, total_evals), 4),
        "binary_acc": round((tp + tn) / n, 4),
        "balanced_acc": round(balanced_acc, 4) if balanced_acc is not None else None,
        "bullish_count": tp + fp,
        "bullish_prec": round(tp / (tp + fp), 4) if (tp + fp) > 0 else None,
        "bearish_count": tn + fn,
        "bearish_prec": round(tn / (tn + fn), 4) if (tn + fn) > 0 else None,
        "tri_acc": round(tri_hits / n, 4),
        "brier": round(mean(briers), 4),
        "mae": round(mean(maes), 4),
        "non_overlap_samples": non_ov_n,
        "non_overlap_acc": round(non_ov_hits / non_ov_n, 4) if non_ov_n > 0 else None,
    }


def _simulate_non_overlapping_signal_nav(records: list[dict], horizon_days: int) -> dict:
    """用严格非重叠 H 日窗口检验信号仓位管理相对一直满仓的回撤/收益表现（不含交易费用，仅作信号含金量验证）。"""
    if not records:
        return {"periods": 0, "bh_ann": None, "sig_ann": None, "bh_mdd": None, "sig_mdd": None}
    periods = []
    last_idx = -10**9
    for r in records:
        if r["eval_idx"] - last_idx >= horizon_days:
            last_idx = r["eval_idx"]
            periods.append(r)
    if len(periods) < 5:
        return {"periods": len(periods), "bh_ann": None, "sig_ann": None, "bh_mdd": None, "sig_mdd": None}

    bh_nav = 1.0
    sig_nav = 1.0
    bh_peak = 1.0
    sig_peak = 1.0
    bh_mdd = 0.0
    sig_mdd = 0.0

    for r in periods:
        ret = r["actual_ret"]
        tier = r.get("tier", "abstain")
        prob = r["prob"]
        if tier in ("high", "medium"):
            weight = 1.0 if prob >= 0.5 else 0.0
        else:
            weight = 0.5
        bh_nav *= max(0.05, 1.0 + ret)
        sig_nav *= max(0.05, 1.0 + weight * ret)
        bh_peak = max(bh_peak, bh_nav)
        sig_peak = max(sig_peak, sig_nav)
        bh_mdd = min(bh_mdd, bh_nav / bh_peak - 1.0)
        sig_mdd = min(sig_mdd, sig_nav / sig_peak - 1.0)

    years = len(periods) * horizon_days / 252.0
    bh_ann = bh_nav ** (1.0 / max(0.2, years)) - 1.0
    sig_ann = sig_nav ** (1.0 / max(0.2, years)) - 1.0
    return {
        "periods": len(periods),
        "years": round(years, 2),
        "bh_cum": round(bh_nav - 1.0, 4),
        "sig_cum": round(sig_nav - 1.0, 4),
        "bh_ann": round(bh_ann, 4),
        "sig_ann": round(sig_ann, 4),
        "bh_mdd": round(bh_mdd, 4),
        "sig_mdd": round(sig_mdd, 4),
    }


def evaluate_symbol_horizon(
    spec: AssetSpec,
    data: dict[str, list[dict]],
    horizon_days: int,
    *,
    step: int = 2,
    macro_warmup_day: str = "2017-12-15",
) -> dict:
    rows = data[spec.symbol]
    n = len(rows)
    if n < 350 + horizon_days:
        raise ValueError(f"{spec.symbol} 样本不足以盲测: {n}")

    start_eval = 300
    if rows[0]["day"] < macro_warmup_day:
        for idx in range(300, n - horizon_days):
            if rows[idx]["day"] >= macro_warmup_day:
                start_eval = idx
                break
    end_eval = n - horizon_days - 1
    eval_indices = list(range(start_eval, end_eval + 1, step))

    # 1. 新模型序列预测
    hub_preds = predict_series(spec, rows, data, horizon_days, eval_indices)
    hub_by_idx = {r["eval_idx"]: r for r in hub_preds}

    # 2. 旧版 8 因子模型预计算
    legacy_feats = legacy_precompute(rows)

    daily = []
    closes = np.asarray([r["adjusted_close"] for r in rows])
    returns = closes[horizon_days:] / closes[:-horizon_days] - 1
    baseline_recs = []
    legacy_recs = []
    legacy_conf_recs = []
    hub_full_recs = []
    hub_midhigh_recs = []
    hub_high_recs = []

    aligned_evals = []
    for idx in eval_indices:
        hub_r = hub_by_idx.get(idx)
        if hub_r is None or "actual_up" not in hub_r:
            continue
        leg_r = legacy_predict_at_index(rows, idx, horizon_days, precomputed_features=legacy_feats)
        if leg_r is None:
            continue

        aligned_evals.append(idx)
        act_up = hub_r["actual_up"]
        act_ret = hub_r["actual_return"]

        baseline_recs.append(dict(eval_idx=idx, prob=hub_r["comparisons"]["frequency"],
                                  exp_ret=float(np.mean(returns[max(60, idx-horizon_days-1800):idx-horizon_days+1])),
                                  actual_up=act_up, actual_ret=act_ret))
        daily.append(dict(day=hub_r["day"], target=hub_r["target_day"], y=act_up, tier=hub_r["tier"],
                          p={MODEL_VERSION: hub_r["up_probability"], **hub_r["comparisons"]},
                          expected=hub_r["expected_return"], actual=act_ret))

        legacy_item = {
            "eval_idx": idx,
            "prob": float(leg_r["up_probability"]),
            "exp_ret": float(leg_r["expected_return"]),
            "actual_up": act_up,
            "actual_ret": act_ret,
        }
        legacy_recs.append(legacy_item)
        if legacy_item["prob"] >= 0.56 or legacy_item["prob"] <= 0.44:
            legacy_conf_recs.append(legacy_item)

        hub_item = {
            "eval_idx": idx,
            "prob": float(hub_r["up_probability"]),
            "exp_ret": float(hub_r["expected_return"]),
            "tier": hub_r["tier"],
            "actual_up": act_up,
            "actual_ret": act_ret,
        }
        hub_full_recs.append(hub_item)
        if hub_r["tier"] in ("high", "medium"):
            hub_midhigh_recs.append(hub_item)
        if hub_r["tier"] == "high":
            hub_high_recs.append(hub_item)

    total_n = len(aligned_evals)
    return {
        "symbol": spec.symbol,
        "name": spec.name,
        "asset_type": spec.asset_type,
        "market": spec.market,
        "horizon": horizon_days,
        "eval_start": rows[aligned_evals[0]]["day"] if aligned_evals else None,
        "eval_end": rows[aligned_evals[-1]]["day"] if aligned_evals else None,
        "eval_count": total_n,
        "daily": daily,
        "comparison": evaluate(daily),
        "baseline_up_rate": round(sum(r["actual_up"] for r in baseline_recs) / max(1, total_n), 4),
        "models": {
            "Baseline-Naive": _compute_metrics(baseline_recs, total_n, horizon_days),
            "Legacy-8Factor": _compute_metrics(legacy_recs, total_n, horizon_days),
            "Legacy-Confident": _compute_metrics(legacy_conf_recs, total_n, horizon_days),
            "ForecastHub-Full": _compute_metrics(hub_full_recs, total_n, horizon_days),
            "ForecastHub-MidHigh": _compute_metrics(hub_midhigh_recs, total_n, horizon_days),
            "ForecastHub-HighConviction": _compute_metrics(hub_high_recs, total_n, horizon_days),
        },
        "nav_check": _simulate_non_overlapping_signal_nav(hub_full_recs, horizon_days),
    }


def run_full_blind_backtest(
    data: dict[str, list[dict]],
    *,
    targets: tuple[AssetSpec, ...] = DEFAULT_TARGET_SPECS,
    horizons: tuple[int, ...] = HORIZONS,
    step: int = 2,
) -> list[dict]:
    results = []
    for spec in targets:
        for h in horizons:
            results.append(evaluate_symbol_horizon(spec, data, h, step=step))
    return results
