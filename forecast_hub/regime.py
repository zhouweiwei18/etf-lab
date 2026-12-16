"""周期自适应正则化与下跌风险感知核心特征引擎 (v0.9.0)。"""

from __future__ import annotations

import math
import numpy as np

from .market_data import AssetSpec, align_context_index

REGIME = "regime-v2"
DOWNSIDE = "downside-v2"
HORIZON = "horizon-v2"
V2_CANDIDATES = (REGIME, DOWNSIDE, HORIZON)


def _clip(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _sigmoid(z: float) -> float:
    z = _clip(z, -20.0, 20.0)
    return 1.0 / (1.0 + math.exp(-z))


def fit_weighted_logistic_irls(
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


def _prep_series(rows: list[dict]) -> tuple[list[str], np.ndarray]:
    if not rows:
        return [], np.empty(0, dtype=np.float64)
    return [r["day"] for r in rows], np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)


def build_core_features(
    spec: AssetSpec,
    rows: list[dict],
    context_data: dict[str, list[dict]],
) -> tuple[np.ndarray, np.ndarray]:
    """构建 6 维低方差因果核心特征（波动比、回撤、长均线偏离、月动量及 2 项跨市场宏观指标）。"""
    n = len(rows)
    days = [r["day"] for r in rows]
    c = np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)
    rets = np.zeros(n, dtype=np.float64)
    if n > 1:
        ok = c[:-1] > 0.0
        rets[1:][ok] = c[1:][ok] / c[:-1][ok] - 1.0

    vix_d, vix_c = _prep_series(context_data.get("MACRO.VIX") or [])
    tnx_d, tnx_c = _prep_series(context_data.get("MACRO.TNX") or [])
    fx_d, fx_c = _prep_series(context_data.get("MACRO.USDCNY") or [])
    ext_sym = spec.ext_lead_symbol or "US.SPX"
    ext_d, ext_c = _prep_series(context_data.get(ext_sym) or [])

    vol20 = np.full(n, 0.16, dtype=np.float64)
    vol60 = np.full(n, 0.16, dtype=np.float64)
    ma200 = np.zeros(n, dtype=np.float64)
    for t in range(19, n):
        vol20[t] = max(0.03, float(np.std(rets[t - 19 : t + 1], ddof=1)) * math.sqrt(252.0))
    for t in range(59, n):
        vol60[t] = max(0.03, float(np.std(rets[t - 59 : t + 1], ddof=1)) * math.sqrt(252.0))
    for t in range(199, n):
        ma200[t] = float(np.mean(c[t - 199 : t + 1]))

    feats = np.zeros((n, 6), dtype=np.float64)
    valid = np.zeros(n, dtype=bool)
    for t in range(200, n):
        if c[t] <= 0.0 or c[t - 60] <= 0.0 or ma200[t] <= 0.0:
            continue
        vol_ratio = _clip(vol20[t] / vol60[t] - 1.0, -0.7, 1.5)
        peak60 = float(np.max(c[t - 59 : t + 1]))
        dd60 = _clip(c[t] / peak60 - 1.0, -0.6, 0.0) if peak60 > 0.0 else 0.0
        ma200_dev = _clip(c[t] / ma200[t] - 1.0, -0.6, 0.8)
        ret20 = _clip(c[t] / c[t - 20] - 1.0, -0.5, 0.5)

        day_t = days[t]
        kv = align_context_index(spec.market, day_t, "US", vix_d)
        if spec.market == "US":
            m1 = _clip(vix_c[kv] / vix_c[kv - 20] - 1.0, -0.8, 1.5) if kv >= 20 and vix_c[kv - 20] > 0.0 else 0.0
            kt = align_context_index(spec.market, day_t, "US", tnx_d)
            m2 = _clip(tnx_c[kt] - tnx_c[kt - 20], -1.5, 1.5) if kt >= 20 else 0.0
        elif spec.ext_lead_symbol == "MACRO.GOLD":
            ke = align_context_index(spec.market, day_t, "US", ext_d)
            m1 = _clip(ext_c[ke] / ext_c[ke - 20] - 1.0, -0.3, 0.3) if ke >= 20 and ext_c[ke - 20] > 0.0 else 0.0
            kf = align_context_index(spec.market, day_t, "US", fx_d)
            m2 = _clip(fx_c[kf] / fx_c[kf - 20] - 1.0, -0.1, 0.1) if kf >= 20 and fx_c[kf - 20] > 0.0 else 0.0
        else:
            ke = align_context_index(spec.market, day_t, "US", ext_d)
            m1 = _clip(ext_c[ke] / ext_c[ke - 20] - 1.0, -0.3, 0.3) if ke >= 20 and ext_c[ke - 20] > 0.0 else 0.0
            m2 = (
                _clip(2.0 * float(np.mean(vix_c[max(0, kv - 251) : kv + 1] <= vix_c[kv])) - 1.0, -1.0, 1.0)
                if kv >= 30 else 0.0
            )

        feats[t] = [vol_ratio, dd60, ma200_dev, ret20, m1, m2]
        valid[t] = True
    return feats, valid


def predict_regime_candidates(
    bundle: dict,
    t: int,
    h: int,
    p_freq: float,
    *,
    fit_through: int | None = None,
) -> dict[str, float]:
    """按有效样本量 (N/H) 自适应正则并联合估计周期趋势与下跌风险概率。"""
    core_features: np.ndarray = bundle["core_features"]
    core_valid: np.ndarray = bundle["core_valid"]
    closes: np.ndarray = bundle["closes"]

    cutoff = t if fit_through is None else min(t, fit_through)
    max_tr = cutoff - h
    if max_tr < 200 or not core_valid[t]:
        return {REGIME: p_freq, DOWNSIDE: p_freq, HORIZON: p_freq}

    start = max(200, max_tr - 1800 + 1)
    idx = np.arange(start, max_tr + 1)
    idx = idx[core_valid[idx]]
    if len(idx) < 80:
        return {REGIME: p_freq, DOWNSIDE: p_freq, HORIZON: p_freq}

    good = (closes[idx] > 0.0) & (closes[idx + h] > 0.0)
    idx = idx[good]
    if len(idx) < 80:
        return {REGIME: p_freq, DOWNSIDE: p_freq, HORIZON: p_freq}

    y = (closes[idx + h] > closes[idx]).astype(np.float64)
    x = core_features[idx]
    q = core_features[t]
    ages = (cutoff - idx).astype(np.float64)

    # 重叠 H 日标签的有效独立样本量近似为 N / H，随周期自然增强 L2 正则强度
    sw = np.exp(-ages * (math.log(2.0) / 500.0))
    sw = sw * (len(idx) / (h * max(1e-9, float(sw.sum()))))
    w_sum = max(1e-9, float(sw.sum()))
    means = (sw @ x) / w_sum
    var = (sw @ ((x - means) ** 2)) / w_sum
    stds = np.where(var > 1e-12, np.sqrt(var), 1.0)
    xs = np.clip((x - means) / stds, -3.5, 3.5)
    qs = np.clip((q - means) / stds, -3.5, 3.5)

    w_reg, b_reg = fit_weighted_logistic_irls(xs, y, sw, l2=12.0, steps=8)
    p_regime = _clip(_sigmoid(float(np.dot(w_reg, qs)) + b_reg), 0.10, 0.90)

    # 类别平衡加权判别器 + 近期状态因果频率先验，提升下跌市与高漂移市场的双向识别
    p_pos = float(np.clip((sw * y).sum() / w_sum, 0.15, 0.85))
    cw = np.where(y > 0.5, 0.5 / p_pos, 0.5 / (1.0 - p_pos))
    w_bal, b_bal = fit_weighted_logistic_irls(xs, y, sw * cw, l2=12.0, steps=8)
    z_bal = float(np.dot(w_bal, qs)) + b_bal

    sw_fast = np.exp(-ages * (math.log(2.0) / 180.0))
    eff_fast = float(sw_fast.sum()) / h
    raw_fast = float((sw_fast * y).sum() / max(1e-9, float(sw_fast.sum())))
    p_ewm = float((eff_fast * raw_fast + 8.0 * p_freq) / (eff_fast + 8.0))
    p_ewm_c = _clip(p_ewm, 0.15, 0.85)
    logit_ewm = math.log(p_ewm_c / (1.0 - p_ewm_c))

    p_downside = _clip(_sigmoid(0.75 * z_bal + 0.55 * logit_ewm), 0.10, 0.90)
    p_horizon = _clip(0.40 * p_regime + 0.35 * p_ewm + 0.25 * p_downside, 0.10, 0.90)

    return {REGIME: p_regime, DOWNSIDE: p_downside, HORIZON: p_horizon}
