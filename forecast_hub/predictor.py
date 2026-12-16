"""严格无未来函数的多特征、三机理专家动态集成与高把握分层预测引擎。"""

from __future__ import annotations

from collections import deque
import math
import numpy as np

from .evaluation import comparisons
from .market_data import AssetSpec, align_context_index

HORIZONS = (5, 10, 20)
MIN_WARMUP_BARS = 200
MAX_TRAIN_SAMPLES = 1800
HALF_LIFE_DAYS = 750.0


def _clip(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _sigmoid(z: float) -> float:
    z = _clip(z, -20.0, 20.0)
    return 1.0 / (1.0 + math.exp(-z))


def _percentile_rank_signed(val: float, window: np.ndarray) -> float:
    """将当前值在历史窗口中的分位映射到 [-1, 1]。"""
    if len(window) < 20:
        return 0.0
    rank = float(np.mean(window <= val))
    return _clip(2.0 * rank - 1.0, -1.0, 1.0)


def _compute_rsi_series(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    rsi = np.zeros(n, dtype=np.float64)
    if n <= period:
        return rsi
    diffs = np.diff(closes, prepend=closes[0])
    for t in range(period, n):
        seg = diffs[t - period + 1 : t + 1]
        gains = float(np.sum(seg[seg >= 0.0]))
        losses = float(-np.sum(seg[seg < 0.0]))
        if gains + losses > 1e-12:
            raw = 100.0 * gains / (gains + losses)
            rsi[t] = (raw - 50.0) / 50.0
    return rsi


def _prepare_ctx_arrays(rows: list[dict]) -> tuple[list[str], np.ndarray, np.ndarray]:
    if not rows:
        return [], np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)
    days = [r["day"] for r in rows]
    adj = np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)
    vol = np.array([float(r["volume"] or 0.0) for r in rows], dtype=np.float64)
    return days, adj, vol


def build_feature_matrix(
    spec: AssetSpec,
    rows: list[dict],
    context_data: dict[str, list[dict]],
) -> dict:
    """在每个历史时点 t 严格仅使用 <= t（及跨时区对齐可观测）的数据预计算特征矩阵。"""
    n = len(rows)
    days = [r["day"] for r in rows]
    closes = np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)
    vols_raw = np.array(
        [float(r["volume"]) if r.get("volume") is not None else -1.0 for r in rows],
        dtype=np.float64,
    )
    # 固定预热期确定维度，不能由未来成交量决定历史模型结构。
    has_volume = spec.asset_type != "cn_fund" and bool(np.sum(vols_raw[:MIN_WARMUP_BARS] > 0.0) >= int(0.6 * MIN_WARMUP_BARS))

    daily_rets = np.zeros(n, dtype=np.float64)
    if n > 1:
        valid_prev = closes[:-1] > 0.0
        daily_rets[1:][valid_prev] = closes[1:][valid_prev] / closes[:-1][valid_prev] - 1.0

    rsi_14 = _compute_rsi_series(closes, 14)

    # 准备对齐的上下文序列
    vix_days, vix_vals, _ = _prepare_ctx_arrays(context_data.get("MACRO.VIX") or [])
    tnx_days, tnx_vals, _ = _prepare_ctx_arrays(context_data.get("MACRO.TNX") or [])
    fx_days, fx_vals, _ = _prepare_ctx_arrays(context_data.get("MACRO.USDCNY") or [])
    ext_sym = spec.ext_lead_symbol or "US.SPX"
    ext_days, ext_vals, _ = _prepare_ctx_arrays(context_data.get(ext_sym) or [])
    hs300_days, hs300_vals, _ = _prepare_ctx_arrays(context_data.get("CN.000300") or [])
    sh_days, _, sh_vol = _prepare_ctx_arrays(context_data.get("CN.000001") or [])
    cyb_days, _, cyb_vol = _prepare_ctx_arrays(context_data.get("CN.399006") or [])

    # 预计算 A 股合并成交量序列（按 CN.000001 日期对齐）
    cn_turn_5d = np.zeros(len(sh_days), dtype=np.float64)
    if len(sh_days) > 5:
        cyb_map = dict(zip(cyb_days, cyb_vol))
        comb = np.array([sh_vol[i] + cyb_map.get(sh_days[i], 0.0) for i in range(len(sh_days))], dtype=np.float64)
        csum = np.cumsum(np.insert(comb, 0, 0.0))
        for k in range(4, len(sh_days)):
            cn_turn_5d[k] = (csum[k + 1] - csum[k - 4]) / 5.0

    feature_names = [
        "ret_5", "ret_10", "ret_20", "ret_60", "ret_120",
        "ma20_dev", "ma60_dev", "ma200_dev", "trend_tstat_60",
        "rsi_14", "drawdown_60", "drawdown_252", "pos_in_252_range",
        "vol_20", "vol_ratio_20_60",
    ]
    if has_volume:
        feature_names.append("vol_z_60")
    if spec.market == "US":
        feature_names.extend(["vix_pct_252", "vix_chg_5d", "tnx_chg_20d", "usdcny_chg_20d"])
    else:
        feature_names.extend(["cn_turnover_pct_120", "rel_hs300_20d", "usdcny_chg_20d", "ext_lead_ret_5d", "us_vix_pct_252"])
    feature_names.extend(["oversold_panic", "overheated_volume"])

    d_dim = len(feature_names)
    features = np.zeros((n, d_dim), dtype=np.float64)
    valid_mask = np.zeros(n, dtype=bool)
    vols_20d = np.full(n, 0.16, dtype=np.float64)

    for t in range(MIN_WARMUP_BARS, n):
        c = closes[t]
        if c <= 0 or closes[t - 120] <= 0 or closes[t - 200] <= 0:
            continue
        ret_5 = _clip(c / closes[t - 5] - 1.0, -0.4, 0.4)
        ret_10 = _clip(c / closes[t - 10] - 1.0, -0.5, 0.5)
        ret_20 = _clip(c / closes[t - 20] - 1.0, -0.6, 0.6)
        ret_60 = _clip(c / closes[t - 60] - 1.0, -0.8, 1.0)
        ret_120 = _clip(c / closes[t - 120] - 1.0, -0.8, 1.5)

        ma20 = float(np.mean(closes[t - 19 : t + 1]))
        ma60 = float(np.mean(closes[t - 59 : t + 1]))
        ma200 = float(np.mean(closes[t - 199 : t + 1]))
        ma20_dev = _clip(c / ma20 - 1.0, -0.4, 0.4) if ma20 > 0 else 0.0
        ma60_dev = _clip(c / ma60 - 1.0, -0.5, 0.5) if ma60 > 0 else 0.0
        ma200_dev = _clip(c / ma200 - 1.0, -0.6, 0.8) if ma200 > 0 else 0.0

        r60 = daily_rets[t - 59 : t + 1]
        std60 = float(np.std(r60, ddof=1))
        trend_tstat_60 = _clip(float(np.mean(r60)) / (std60 + 1e-6), -1.0, 1.0)

        rsi_val = float(rsi_14[t])
        peak_60 = float(np.max(closes[t - 59 : t + 1]))
        w252 = closes[max(0, t - 251) : t + 1]
        peak_252 = float(np.max(w252))
        trough_252 = float(np.min(w252))
        dd_60 = _clip(c / peak_60 - 1.0, -0.7, 0.0) if peak_60 > 0 else 0.0
        dd_252 = _clip(c / peak_252 - 1.0, -0.8, 0.0) if peak_252 > 0 else 0.0
        pos_252 = (
            _clip(2.0 * ((c - trough_252) / (peak_252 - trough_252)) - 1.0, -1.0, 1.0)
            if peak_252 > trough_252 + 1e-12 else 0.0
        )

        r20 = daily_rets[t - 19 : t + 1]
        vol20 = float(np.std(r20, ddof=1)) * math.sqrt(252.0)
        vol60 = std60 * math.sqrt(252.0)
        vols_20d[t] = max(0.04, vol20)
        vol_ratio = _clip(vol20 / (vol60 + 1e-4) - 1.0, -0.8, 2.0)

        row_feats = [
            ret_5, ret_10, ret_20, ret_60, ret_120,
            ma20_dev, ma60_dev, ma200_dev, trend_tstat_60,
            rsi_val, dd_60, dd_252, pos_252,
            _clip(vol20, 0.0, 1.5), vol_ratio,
        ]

        if has_volume:
            v5 = float(np.mean(np.maximum(0.0, vols_raw[t - 4 : t + 1])))
            v60 = float(np.mean(np.maximum(0.0, vols_raw[t - 59 : t + 1])))
            vol_z = _clip(math.log((v5 + 1.0) / (v60 + 1.0)), -2.0, 2.0) if v60 > 0 else 0.0
            row_feats.append(vol_z)

        day_t = days[t]
        k_vix = align_context_index(spec.market, day_t, "US", vix_days)
        vix_pct = _percentile_rank_signed(vix_vals[k_vix], vix_vals[max(0, k_vix - 251) : k_vix + 1]) if k_vix >= 29 else 0.0

        k_fx = align_context_index(spec.market, day_t, "US", fx_days)
        fx_chg = _clip(fx_vals[k_fx] / fx_vals[k_fx - 20] - 1.0, -0.1, 0.1) if k_fx >= 20 and fx_vals[k_fx - 20] > 0 else 0.0

        if spec.market == "US":
            vix_chg5 = _clip(vix_vals[k_vix] / vix_vals[k_vix - 5] - 1.0, -1.0, 1.5) if k_vix >= 5 and vix_vals[k_vix - 5] > 0 else 0.0
            k_tnx = align_context_index(spec.market, day_t, "US", tnx_days)
            tnx_chg = _clip(tnx_vals[k_tnx] - tnx_vals[k_tnx - 20], -1.5, 1.5) if k_tnx >= 20 else 0.0
            row_feats.extend([vix_pct, vix_chg5, tnx_chg, fx_chg])
            oversold_panic = max(0.0, -rsi_val) * max(0.0, vix_pct)
            overheated_vol = max(0.0, rsi_val) * max(0.0, -vix_pct)
        else:
            k_sh = align_context_index(spec.market, day_t, "CN", sh_days)
            cn_turn_pct = (
                _percentile_rank_signed(cn_turn_5d[k_sh], cn_turn_5d[max(0, k_sh - 119) : k_sh + 1])
                if k_sh >= 35 else 0.0
            )
            if spec.symbol == "CN.000300":
                rel_hs300 = 0.0
            else:
                k_hs = align_context_index(spec.market, day_t, "CN", hs300_days)
                if k_hs >= 20 and hs300_vals[k_hs - 20] > 0:
                    hs_ret20 = hs300_vals[k_hs] / hs300_vals[k_hs - 20] - 1.0
                    rel_hs300 = _clip(ret_20 - hs_ret20, -0.4, 0.4)
                else:
                    rel_hs300 = 0.0
            k_ext = align_context_index(spec.market, day_t, "US", ext_days)
            ext_ret5 = _clip(ext_vals[k_ext] / ext_vals[k_ext - 5] - 1.0, -0.25, 0.25) if k_ext >= 5 and ext_vals[k_ext - 5] > 0 else 0.0
            row_feats.extend([cn_turn_pct, rel_hs300, fx_chg, ext_ret5, vix_pct])
            oversold_panic = max(0.0, -rsi_val) * max(0.0, max(-dd_252 * 4.0, vix_pct))
            overheated_vol = max(0.0, rsi_val) * max(0.0, cn_turn_pct)

        row_feats.extend([oversold_panic, overheated_vol])
        features[t, :] = row_feats
        valid_mask[t] = True

    return {
        "feature_names": feature_names,
        "features": features,
        "valid_mask": valid_mask,
        "closes": closes,
        "vols_20d": vols_20d,
        "days": days,
    }


def _fit_weighted_logistic_irls(
    x: np.ndarray, y: np.ndarray, sample_w: np.ndarray, l2: float = 10.0, steps: int = 6
) -> tuple[np.ndarray, float]:
    """加权 L2 逻辑回归（截距不惩罚，IRLS/牛顿法快速求解）。"""
    n, d = x.shape
    x_aug = np.empty((n, d + 1), dtype=np.float64)
    x_aug[:, :d] = x
    x_aug[:, d] = 1.0

    w = np.zeros(d + 1, dtype=np.float64)
    p_base = float(np.clip(np.sum(sample_w * y) / max(1e-9, np.sum(sample_w)), 0.1, 0.9))
    w[d] = math.log(p_base / (1.0 - p_base))

    reg = np.zeros(d + 1, dtype=np.float64)
    reg[:d] = l2

    for _ in range(steps):
        z = np.clip(x_aug @ w, -18.0, 18.0)
        p = 1.0 / (1.0 + np.exp(-z))
        grad = x_aug.T @ (sample_w * (p - y)) + reg * w
        hess_diag = sample_w * np.maximum(1e-4, p * (1.0 - p))
        h_mat = (x_aug.T * hess_diag) @ x_aug
        h_mat[np.arange(d + 1), np.arange(d + 1)] += reg + 1e-6
        try:
            delta = np.linalg.solve(h_mat, grad)
        except np.linalg.LinAlgError:
            break
        w -= delta
        if float(np.max(np.abs(delta))) < 1e-4:
            break
    return w[:d], float(w[d])


def _fit_weighted_ridge(
    x: np.ndarray, y: np.ndarray, sample_w: np.ndarray, l2: float = 20.0
) -> tuple[np.ndarray, float]:
    n, d = x.shape
    w_sum = max(1e-9, float(np.sum(sample_w)))
    y_mean = float(np.sum(sample_w * y) / w_sum)
    yc = y - y_mean
    xtw = x.T * sample_w
    xtx = xtw @ x
    xtx[np.arange(d), np.arange(d)] += l2
    xty = xtw @ yc
    try:
        w = np.linalg.solve(xtx, xty)
    except np.linalg.LinAlgError:
        w = np.zeros(d, dtype=np.float64)
    return w, y_mean


def _knn_regime_analog(
    x_std: np.ndarray,
    q_std: np.ndarray,
    train_indices: np.ndarray,
    y_cls: np.ndarray,
    y_ret: np.ndarray,
    key_col_indices: list[int],
    horizon_days: int,
) -> tuple[float, float]:
    """去重叠历史相似状态近邻专家。"""
    sub_x = x_std[:, key_col_indices]
    sub_q = q_std[key_col_indices]
    dists_sq = np.sum((sub_x - sub_q) ** 2, axis=1)
    order = np.argsort(dists_sq)

    min_sep = max(3, horizon_days // 2)
    selected_pos: list[int] = []
    selected_days: list[int] = []
    target_k = min(35, len(order))

    for pos in order:
        idx_day = int(train_indices[pos])
        if all(abs(idx_day - prev_day) > min_sep for prev_day in selected_days):
            selected_pos.append(int(pos))
            selected_days.append(idx_day)
            if len(selected_pos) >= target_k:
                break

    if not selected_pos:
        return 0.5, 0.0

    sel_d = dists_sq[selected_pos]
    scale = max(0.5, float(np.median(sel_d)))
    weights = np.exp(-0.5 * sel_d / scale)
    w_sum = max(1e-9, float(np.sum(weights)))
    prob = float(np.sum(weights * y_cls[selected_pos]) / w_sum)
    ret = float(np.sum(weights * y_ret[selected_pos]) / w_sum)
    return _clip(prob, 0.08, 0.92), _clip(ret, -0.20, 0.20)


_STUMP_THRESHOLDS = np.array([-1.4, -0.8, -0.35, 0.0, 0.35, 0.8, 1.4], dtype=np.float64)


def _fit_boosted_stumps(
    x_std: np.ndarray,
    q_std: np.ndarray,
    y_cls: np.ndarray,
    sample_w: np.ndarray,
    *,
    n_rounds: int = 20,
    lr: float = 0.14,
) -> float:
    """向量化浅层梯度提升决策树桩专家（带最小叶节点约束防过拟合）。"""
    n, d = x_std.shape
    w_norm = sample_w / max(1e-9, float(np.sum(sample_w)))
    p_base = float(np.clip(np.sum(w_norm * y_cls), 0.15, 0.85))
    f_train = np.full(n, math.log(p_base / (1.0 - p_base)), dtype=np.float64)
    f_query = math.log(p_base / (1.0 - p_base))

    # left_mask: (n, d * B)
    left_mask = (x_std[:, :, None] <= _STUMP_THRESHOLDS[None, None, :]).reshape(n, -1).astype(np.float64)
    q_left = (q_std[:, None] <= _STUMP_THRESHOLDS[None, :]).reshape(-1)
    min_leaf_w = max(0.08, 20.0 / max(1, n))

    w_left_sum = w_norm @ left_mask
    w_right_sum = 1.0 - w_left_sum
    valid_splits = (w_left_sum >= min_leaf_w) & (w_right_sum >= min_leaf_w)
    if not np.any(valid_splits):
        return p_base

    reg_leaf = 0.04
    for _ in range(n_rounds):
        p = 1.0 / (1.0 + np.exp(-np.clip(f_train, -15.0, 15.0)))
        grad = w_norm * (p - y_cls)  # sum over left gives negative gain numerator
        hess = w_norm * np.maximum(1e-4, p * (1.0 - p))

        g_total = float(np.sum(grad))
        h_total = float(np.sum(hess))
        g_left = grad @ left_mask
        h_left = hess @ left_mask
        g_right = g_total - g_left
        h_right = h_total - h_left

        gain = (
            (g_left ** 2) / (h_left + reg_leaf)
            + (g_right ** 2) / (h_right + reg_leaf)
            - (g_total ** 2) / (h_total + reg_leaf)
        )
        gain = np.where(valid_splits, gain, -1.0)
        best = int(np.argmax(gain))
        if gain[best] <= 1e-7:
            break

        val_left = _clip(-g_left[best] / (h_left[best] + reg_leaf), -2.5, 2.5)
        val_right = _clip(-g_right[best] / (h_right[best] + reg_leaf), -2.5, 2.5)
        is_left = left_mask[:, best] > 0.5
        f_train += lr * np.where(is_left, val_left, val_right)
        f_query += lr * (val_left if q_left[best] else val_right)

    return _clip(_sigmoid(f_query), 0.08, 0.92)


def _select_knn_columns(feature_names: list[str]) -> list[int]:
    wanted = {
        "ma200_dev", "drawdown_252", "rsi_14", "vol_ratio_20_60",
        "ret_20", "vix_pct_252", "cn_turnover_pct_120", "ext_lead_ret_5d",
    }
    cols = [i for i, name in enumerate(feature_names) if name in wanted]
    return cols if cols else list(range(min(6, len(feature_names))))


def _combine_and_calibrate(
    p1: float,
    p2: float,
    p3: float,
    r1: float,
    r2: float,
    revealed_history: deque | list,
    *,
    q_vol_h: float = 0.03,
) -> dict:
    """利用截至 eval_idx 已完全揭晓的样本外记录，做因果动态权重与轻微基率校准。"""
    if len(revealed_history) >= 30:
        briers = np.zeros(3, dtype=np.float64)
        base_brier = 0.0
        for item in revealed_history:
            y = item["actual_up"]
            briers[0] += (item["p1"] - y) ** 2
            briers[1] += (item["p2"] - y) ** 2
            briers[2] += (item["p3"] - y) ** 2
            base_brier += (item["base_rate"] - y) ** 2
        m = float(len(revealed_history))
        briers /= m
        base_brier /= m
        skills = np.clip(base_brier - briers, -0.10, 0.10)
        exps = np.exp(16.0 * (skills - np.max(skills)))
        weights = exps / np.sum(exps)
    else:
        weights = np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0], dtype=np.float64)

    p_raw = float(weights[0] * p1 + weights[1] * p2 + weights[2] * p3)
    w12 = weights[0] + weights[1]
    raw_reg_ret = float((weights[0] * r1 + weights[1] * r2) / max(1e-9, w12))

    # 温和的因果样本外偏差收缩（保留高置信信号）
    if len(revealed_history) >= 30:
        actuals_arr = np.array([x["actual_up"] for x in revealed_history], dtype=np.float64)
        preds_arr = np.array([x["p_raw"] for x in revealed_history], dtype=np.float64)
        base_rate = float(np.clip(np.mean(actuals_arr), 0.25, 0.75))
        mean_pred = float(np.clip(np.mean(preds_arr), 0.20, 0.80))
        logit_p = math.log(p_raw / (1.0 - p_raw))
        logit_mean = math.log(mean_pred / (1.0 - mean_pred))
        logit_base = math.log(base_rate / (1.0 - base_rate))
        bias_w = min(0.75, len(revealed_history) / (len(revealed_history) + 25.0))
        cal_logit = logit_base + 0.85 * ((logit_p - logit_base) - bias_w * (logit_mean - logit_base))
        p_ens = _clip(_sigmoid(cal_logit), 0.08, 0.92)
    else:
        p_ens = p_raw

    implied_ret = (2.0 * p_ens - 1.0) * q_vol_h * 0.90
    exp_ret = _clip(0.45 * raw_reg_ret + 0.55 * implied_ret, -0.18, 0.18)

    probs = (p1, p2, p3)
    sign_dir = 1.0 if p_ens >= 0.5 else -1.0
    has_conflict = any((p - 0.5) * sign_dir < -0.04 for p in probs) or ((p_ens - 0.5) * exp_ret < -1e-6)
    agree_count = sum(1 for p in probs if (p - 0.5) * sign_dir > 0.01)
    edge = abs(p_ens - 0.5) * 2.0
    conviction = round(_clip(edge * (0.45 + 0.55 * (agree_count / 3.0)) * (0.5 if has_conflict else 1.0), 0.0, 1.0), 4)

    if not has_conflict and agree_count >= 2 and abs(p_ens - 0.5) >= 0.08:
        tier = "high"
    elif not has_conflict and abs(p_ens - 0.5) >= 0.045:
        tier = "medium"
    else:
        tier = "abstain"

    return {
        "p_raw": round(p_raw, 6),
        "up_probability": round(p_ens, 6),
        "expected_return": round(exp_ret, 6),
        "experts": {"linear": round(p1, 6), "knn": round(p2, 6), "stumps": round(p3, 6)},
        "weights": [round(float(x), 4) for x in weights],
        "conviction": conviction,
        "tier": tier,
        "has_conflict": has_conflict,
        "agree_count": agree_count,
        "direction": "bullish" if p_ens >= 0.5 else "bearish",
    }


def predict_at_index(
    feat_bundle: dict,
    eval_idx: int,
    horizon_days: int,
    revealed_history: deque | list | None = None,
    *, fit_through: int | None = None,
) -> dict | None:
    """严格仅使用 eval_idx 及以前（训练样本满足 i + horizon_days <= eval_idx）进行预测。"""
    valid_mask: np.ndarray = feat_bundle["valid_mask"]
    if eval_idx < MIN_WARMUP_BARS or eval_idx >= len(valid_mask) or not valid_mask[eval_idx]:
        return None

    features: np.ndarray = feat_bundle["features"]
    closes: np.ndarray = feat_bundle["closes"]
    vols_20d: np.ndarray = feat_bundle["vols_20d"]
    feature_names: list[str] = feat_bundle["feature_names"]

    cutoff = eval_idx if fit_through is None else min(eval_idx, fit_through)
    max_train_end = cutoff - horizon_days
    if max_train_end < MIN_WARMUP_BARS:
        return None

    start_idx = max(MIN_WARMUP_BARS, max_train_end - MAX_TRAIN_SAMPLES + 1)
    candidate_idx = np.arange(start_idx, max_train_end + 1)
    valid_train = valid_mask[candidate_idx]
    train_idx = candidate_idx[valid_train]
    if len(train_idx) < 80:
        return None

    c0 = closes[train_idx]
    c1 = closes[train_idx + horizon_days]
    good = (c0 > 0.0) & (c1 > 0.0)
    train_idx = train_idx[good]
    if len(train_idx) < 80:
        return None

    fwd_ret = np.clip(c1[good] / c0[good] - 1.0, -0.35, 0.35)
    y_cls = (fwd_ret > 0.0).astype(np.float64)
    # 波动率归一化后的目标收益，防止高波年份主宰岭回归系数
    vol_h = np.maximum(0.015, vols_20d[train_idx] * math.sqrt(horizon_days / 252.0))
    y_norm_ret = np.clip(fwd_ret / vol_h, -3.5, 3.5)

    x_train = features[train_idx]
    q_raw = features[eval_idx]

    # 指数时间衰减样本权重
    ages = (cutoff - train_idx).astype(np.float64)
    sample_w = np.exp(-ages * (math.log(2.0) / HALF_LIFE_DAYS))

    # 仅使用训练集计算均值方差
    w_sum = max(1e-9, float(np.sum(sample_w)))
    means = (sample_w @ x_train) / w_sum
    var = (sample_w @ ((x_train - means) ** 2)) / w_sum
    stds = np.where(var > 1e-12, np.sqrt(var), 1.0)

    x_std = np.clip((x_train - means) / stds, -3.5, 3.5)
    q_std = np.clip((q_raw - means) / stds, -3.5, 3.5)

    # 专家 1: 加权正则化线性模型
    w_cls, b_cls = _fit_weighted_logistic_irls(x_std, y_cls, sample_w, l2=12.0)
    p1 = _clip(_sigmoid(float(np.dot(w_cls, q_std)) + b_cls), 0.08, 0.92)
    w_reg, b_reg = _fit_weighted_ridge(x_std, y_norm_ret, sample_w, l2=25.0)
    q_vol_h = max(0.015, float(vols_20d[eval_idx]) * math.sqrt(horizon_days / 252.0))
    r1 = _clip((float(np.dot(w_reg, q_std)) + b_reg) * q_vol_h, -0.18, 0.18)

    # 专家 2: 去重叠相似状态近邻
    knn_cols = _select_knn_columns(feature_names)
    p2, r2 = _knn_regime_analog(x_std, q_std, train_idx, y_cls, fwd_ret, knn_cols, horizon_days)

    # 专家 3: 浅层梯度提升树桩
    p3 = _fit_boosted_stumps(x_std, q_std, y_cls, sample_w, n_rounds=18, lr=0.14)

    # 仅缓存与动态权重无关的专家输出，回放各日分别重建当时的校准窗口。
    if "_fits" in feat_bundle:
        feat_bundle["_fits"][eval_idx] = (p1, p2, p3, r1, r2, q_vol_h, len(train_idx))
    res = _combine_and_calibrate(
        p1,
        p2,
        p3,
        r1,
        r2,
        revealed_history if revealed_history is not None else (),
        q_vol_h=q_vol_h,
    )
    res["train_samples"] = int(len(train_idx))
    res["day"] = feat_bundle["days"][eval_idx]
    res["base_price"] = float(closes[eval_idx])
    return res


def predict_series(
    spec: AssetSpec,
    rows: list[dict],
    context_data: dict[str, list[dict]],
    horizon_days: int,
    eval_indices: list[int],
) -> list[dict]:
    """按时间顺序走步预测，严格因果维护历史专家绩效与基准校准。"""
    bundle = build_feature_matrix(spec, rows, context_data)
    closes: np.ndarray = bundle["closes"]
    days: list[str] = bundle["days"]

    fits = bundle["_fits"] = {}
    results = []
    for t in sorted(eval_indices):
        # 与 v1 每日入口一致，前 179 日隔日取样，最后单独预测 t。
        indices = [*range(max(300, t - 179), t, 2), t]
        for i in indices:
            if i not in fits:
                fits[i] = None
                predict_at_index(bundle, i, horizon_days)
        if not fits[t]:
            continue
        past = [i for i in indices[:-1] if fits[i] and i + horizon_days <= t]
        history = _daily_history(past, fits, closes, horizon_days)
        p1, p2, p3, r1, r2, vol, count = fits[t]
        pred = _combine_and_calibrate(p1, p2, p3, r1, r2, history, q_vol_h=vol)
        pred.update(day=days[t], eval_idx=t, base_price=float(closes[t]), train_samples=count)
        pred["comparisons"] = comparisons(spec, bundle, t, horizon_days, pred["up_probability"])
        if t + horizon_days < len(closes):
            ret = float(closes[t + horizon_days] / closes[t] - 1.0)
            pred.update(target_day=days[t + horizon_days], actual_return=ret, actual_up=int(ret > 0))
        results.append(pred)
    return results


def _daily_history(past, fits, closes, h):
    """批量复现 v1 窗口内每个专家当时已揭晓的误差和校准前概率。"""
    if not past:
        return []
    idx = np.asarray(past)
    probs = np.asarray([fits[i][:3] for i in past])
    rounded = np.asarray([[round(x, 6) for x in row] for row in probs.tolist()])
    y = (closes[idx + h] > closes[idx]).astype(int)
    n = np.searchsorted(idx + h, idx, side="right")
    denom = np.maximum(n, 1)
    base = np.where(n >= 20, np.r_[0, y.cumsum()][n] / denom, 0.5)
    errors = (base - y)[:, None] ** 2 - (rounded - y[:, None]) ** 2
    skill = np.vstack([np.zeros(3), errors.cumsum(axis=0)])[n] / denom[:, None]
    skill[n < 30] = 0
    weights = np.exp(16 * np.clip(skill, -0.1, 0.1))
    raw = (weights * probs).sum(axis=1) / weights.sum(axis=1)
    return [dict(p1=a, p2=b, p3=c, p_raw=round(float(p), 6), base_rate=float(rate), actual_up=int(up))
            for (a, b, c), p, rate, up in zip(rounded, raw, base, y)]
