"""v1.0.0 并行校准方向 (forecasthub-v2) 与未来高波动风险预警台账 (volrisk-v1)。"""

from __future__ import annotations

from datetime import datetime
import json
import math
from pathlib import Path
from statistics import mean

import numpy as np

from .audit import compatible, manifest
from .market_data import AssetSpec, SHANGHAI, align_context_index
from .regime import _clip, _sigmoid, fit_weighted_logistic_irls

V2_MODEL_VERSION = "forecasthub-v2"
VOL_RISK_VERSION = "volrisk-v1"
VOL_RISK_HORIZONS = (10, 20)
NO_EDGE_SYMBOLS = frozenset({"CN.000688"})


def make_v2_direction(spec: AssetSpec, v1_pred: dict, horizon: int) -> dict:
    """基于 <=2024 实证锁定规则生成校准方向：无优势市场观望，有效市场向频率收缩并收紧阈值。"""
    p_v1 = float(v1_pred["up_probability"])
    freq = float(v1_pred["comparisons"]["frequency"])
    exp_v1 = float(v1_pred["expected_return"])

    if spec.market == "US" or spec.symbol in NO_EDGE_SYMBOLS:
        up_prob = round(freq, 6)
        exp_ret = round(0.25 * exp_v1, 6)
        return {
            "up_probability": up_prob,
            "expected_return": exp_ret,
            "direction": "bullish" if up_prob >= 0.5 else "bearish",
            "tier": "abstain",
            "conviction": 0.0,
            "signal_mode": "abstain_no_edge",
            "shrink_k": 0.0,
        }

    k = 0.50 if (spec.ext_lead_symbol == "MACRO.GOLD" and int(horizon) == 20) else 0.25
    up_prob = round(_clip(freq + k * (p_v1 - freq), 0.05, 0.95), 6)
    exp_ret = round(_clip(k * exp_v1, -0.18, 0.18), 6)
    conflict = bool(v1_pred.get("has_conflict")) or ((up_prob - 0.5) * exp_ret < -1e-6)
    dev = abs(up_prob - 0.5)
    if not conflict and dev >= 0.06:
        tier = "high"
    elif not conflict and dev >= 0.03:
        tier = "medium"
    else:
        tier = "abstain"
    conviction = round(_clip(dev * 4.0 * (0.5 if conflict else 1.0), 0.0, 1.0), 4)
    return {
        "up_probability": up_prob,
        "expected_return": exp_ret,
        "direction": "bullish" if up_prob >= 0.5 else "bearish",
        "tier": tier,
        "conviction": conviction,
        "signal_mode": "calibrated",
        "shrink_k": k,
    }


def _prep_ctx(context_data: dict[str, list[dict]], key: str) -> tuple[list[str], np.ndarray]:
    rows = context_data.get(key) or []
    if not rows:
        return [], np.empty(0, dtype=np.float64)
    return [r["day"] for r in rows], np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)


def _roc_auc(scores: np.ndarray | list[float], ys: np.ndarray | list[int | float]) -> float | None:
    s = np.asarray(scores, dtype=np.float64)
    y = np.asarray(ys, dtype=np.int64)
    pos = s[y == 1]
    neg = s[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    return float(np.mean(pos[:, None] > neg[None, :]) + 0.5 * np.mean(pos[:, None] == neg[None, :]))


def build_vol_risk_bundle(
    spec: AssetSpec,
    rows: list[dict],
    context_data: dict[str, list[dict]],
) -> dict:
    """构建 7 维严格因果波动风险特征：[vol_20, vol_ratio_20_60, dd60, ma60_dev, vix_pct, vix_term, hyg_ief_ret20]。"""
    n = len(rows)
    days = [r["day"] for r in rows]
    c = np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)
    daily_rets = np.zeros(n, dtype=np.float64)
    if n > 1:
        ok = c[:-1] > 0.0
        daily_rets[1:][ok] = c[1:][ok] / c[:-1][ok] - 1.0

    vol20 = np.full(n, 0.16, dtype=np.float64)
    vol60 = np.full(n, 0.16, dtype=np.float64)
    ma60 = np.zeros(n, dtype=np.float64)
    for t in range(19, n):
        vol20[t] = max(0.03, float(np.std(daily_rets[t - 19 : t + 1], ddof=1)) * math.sqrt(252.0))
    for t in range(59, n):
        vol60[t] = max(0.03, float(np.std(daily_rets[t - 59 : t + 1], ddof=1)) * math.sqrt(252.0))
        ma60[t] = float(np.mean(c[t - 59 : t + 1]))

    vix_d, vix_c = _prep_ctx(context_data, "MACRO.VIX")
    v3m_d, v3m_c = _prep_ctx(context_data, "MACRO.VIX3M")
    hyg_d, hyg_c = _prep_ctx(context_data, "MACRO.HYG")
    ief_d, ief_c = _prep_ctx(context_data, "MACRO.IEF")

    v3m_map = dict(zip(v3m_d, v3m_c))
    vterm_d: list[str] = []
    vterm_vals: list[float] = []
    for d, v in zip(vix_d, vix_c):
        v3 = v3m_map.get(d)
        if v3 and v3 > 0.0:
            vterm_d.append(d)
            vterm_vals.append(v / v3 - 1.0)
    vterm_arr = np.asarray(vterm_vals, dtype=np.float64)

    ief_map = dict(zip(ief_d, ief_c))
    spread_d: list[str] = []
    spread_vals: list[float] = []
    for d, h_val in zip(hyg_d, hyg_c):
        i_val = ief_map.get(d)
        if i_val and i_val > 0.0:
            spread_d.append(d)
            spread_vals.append(h_val / i_val)
    spread_arr = np.asarray(spread_vals, dtype=np.float64)

    feats = np.zeros((n, 7), dtype=np.float64)
    valid = np.zeros(n, dtype=bool)
    for t in range(200, n):
        if c[t] <= 0.0 or ma60[t] <= 0.0:
            continue
        vol_ratio = _clip(vol20[t] / vol60[t] - 1.0, -0.7, 1.5)
        peak60 = float(np.max(c[t - 59 : t + 1]))
        dd60 = _clip(c[t] / peak60 - 1.0, -0.6, 0.0) if peak60 > 0.0 else 0.0
        ma60_dev = _clip(c[t] / ma60[t] - 1.0, -0.5, 0.5)

        day_t = days[t]
        kv = align_context_index(spec.market, day_t, "US", vix_d)
        vix_pct = (
            _clip(2.0 * float(np.mean(vix_c[max(0, kv - 251) : kv + 1] <= vix_c[kv])) - 1.0, -1.0, 1.0)
            if kv >= 30 else 0.0
        )
        kvt = align_context_index(spec.market, day_t, "US", vterm_d)
        vix_term = _clip(float(vterm_arr[kvt]), -0.4, 0.6) if kvt >= 0 else 0.0
        ksp = align_context_index(spec.market, day_t, "US", spread_d)
        hyg_ief = (
            _clip(float(spread_arr[ksp] / spread_arr[ksp - 20] - 1.0), -0.25, 0.25)
            if ksp >= 20 and spread_arr[ksp - 20] > 0.0 else 0.0
        )

        feats[t] = [_clip(vol20[t], 0.03, 1.2), vol_ratio, dd60, ma60_dev, vix_pct, vix_term, hyg_ief]
        valid[t] = True

    return {
        "features": feats,
        "valid_mask": valid,
        "closes": c,
        "daily_rets": daily_rets,
        "vol20": vol20,
        "days": days,
    }


def predict_vol_risk_series(
    spec: AssetSpec,
    rows: list[dict],
    context_data: dict[str, list[dict]],
    horizon_days: int,
    eval_indices: list[int],
) -> list[dict]:
    """严格因果滚动预测未来 H 个交易日实现波动率是否高于近一年中位水平。"""
    bundle = build_vol_risk_bundle(spec, rows, context_data)
    feats: np.ndarray = bundle["features"]
    valid: np.ndarray = bundle["valid_mask"]
    closes: np.ndarray = bundle["closes"]
    rets: np.ndarray = bundle["daily_rets"]
    vol20: np.ndarray = bundle["vol20"]
    days: list[str] = bundle["days"]
    n = len(rows)

    fut_vol = np.full(n, np.nan, dtype=np.float64)
    for t in range(n - horizon_days):
        if closes[t] > 0.0 and closes[t + horizon_days] > 0.0:
            fut_vol[t] = float(np.std(rets[t + 1 : t + horizon_days + 1], ddof=1)) * math.sqrt(252.0)

    trailing_med = np.full(n, np.nan, dtype=np.float64)
    y_high_vol = np.full(n, np.nan, dtype=np.float64)
    for t in range(200, n):
        past_vols = fut_vol[max(60, t - 251 - horizon_days) : max(0, t - horizon_days + 1)]
        past_vols = past_vols[~np.isnan(past_vols)]
        if len(past_vols) >= 40:
            med = float(np.median(past_vols))
            trailing_med[t] = med
            if not np.isnan(fut_vol[t]):
                y_high_vol[t] = 1.0 if fut_vol[t] > med else 0.0

    results: list[dict] = []
    for t in sorted(eval_indices):
        if t < 252 or t >= n or not valid[t] or np.isnan(trailing_med[t]):
            continue
        max_tr = t - horizon_days
        if max_tr < 200:
            continue
        start = max(200, max_tr - 1800 + 1)
        cand = np.arange(start, max_tr + 1)
        idx = cand[valid[cand] & ~np.isnan(y_high_vol[cand])]
        if len(idx) < 80:
            continue
        y_tr = y_high_vol[idx]
        base_rate = float(np.mean(y_tr))
        if len(set(y_tr.tolist())) < 2:
            prob = _clip(base_rate, 0.05, 0.95)
        else:
            x_tr = feats[idx]
            q = feats[t]
            ages = (t - idx).astype(np.float64)
            sw = np.exp(-ages * (math.log(2.0) / 600.0))
            sw = sw * (len(idx) / (horizon_days * max(1e-9, float(sw.sum()))))
            w_sum = max(1e-9, float(sw.sum()))
            means = (sw @ x_tr) / w_sum
            var = (sw @ ((x_tr - means) ** 2)) / w_sum
            stds = np.where(var > 1e-12, np.sqrt(var), 1.0)
            xs = np.clip((x_tr - means) / stds, -3.5, 3.5)
            qs = np.clip((q - means) / stds, -3.5, 3.5)
            w_vec, b = fit_weighted_logistic_irls(xs, y_tr, sw, l2=15.0, steps=8)
            prob = _clip(_sigmoid(float(np.dot(w_vec, qs)) + b), 0.05, 0.95)

        risk_level = "high" if prob >= 0.65 else ("watch" if prob >= 0.50 else "calm")
        item = {
            "day": days[t],
            "eval_idx": t,
            "horizon": horizon_days,
            "high_vol_prob": round(prob, 6),
            "base_rate": round(base_rate, 6),
            "risk_level": risk_level,
            "current_vol_20": round(float(vol20[t]), 6),
            "baseline_median_vol": round(float(trailing_med[t]), 6),
        }
        if t + horizon_days < n and not np.isnan(fut_vol[t]) and not np.isnan(y_high_vol[t]):
            item.update({
                "target_day": days[t + horizon_days],
                "actual_vol": round(float(fut_vol[t]), 6),
                "actual_high_vol": int(y_high_vol[t]),
                "actual_return": float(closes[t + horizon_days] / closes[t] - 1.0),
            })
        results.append(item)
    return results


def evaluate_vol_risk_symbol(
    spec: AssetSpec,
    data: dict[str, list[dict]],
    horizon_days: int,
    *,
    step: int = 2,
    macro_warmup_day: str = "2018-01-01",
) -> dict:
    """运行单个标的的波动风险样本外盲测，输出 AUC、BSS、预警命中率与控仓回撤。"""
    rows = data[spec.symbol]
    n = len(rows)
    start_eval = 300
    if rows and rows[0]["day"] < macro_warmup_day:
        for idx in range(300, max(300, n - horizon_days)):
            if rows[idx]["day"] >= macro_warmup_day:
                start_eval = idx
                break
    eval_indices = list(range(start_eval, n - horizon_days, step))
    preds = [p for p in predict_vol_risk_series(spec, rows, data, horizon_days, eval_indices) if "actual_high_vol" in p]
    if not preds:
        return {"eval_count": 0, "auc": None, "bss": None}

    ps = np.array([p["high_vol_prob"] for p in preds], dtype=np.float64)
    bs = np.array([p["base_rate"] for p in preds], dtype=np.float64)
    ys = np.array([p["actual_high_vol"] for p in preds], dtype=np.int64)
    brier = float(np.mean((ps - ys) ** 2))
    bbrier = float(np.mean((bs - ys) ** 2))
    bss = round(1.0 - brier / bbrier, 6) if bbrier > 0.0 else None
    acc = round(float(np.mean((ps >= 0.5) == ys)), 4)
    auc = _roc_auc(ps, ys)

    high_mask = ps >= 0.65
    high_rate = round(float(np.mean(high_mask)), 4)
    high_prec = round(float(np.mean(ys[high_mask])), 4) if high_mask.any() else None

    nov: list[dict] = []
    last_idx = -(10**9)
    for p in preds:
        if p["eval_idx"] - last_idx >= horizon_days:
            last_idx = p["eval_idx"]
            nov.append(p)
    nov_auc = _roc_auc([p["high_vol_prob"] for p in nov], [p["actual_high_vol"] for p in nov]) if len(nov) >= 10 else None

    bh_ann = sig_ann = bh_mdd = sig_mdd = None
    if len(nov) >= 5:
        bh_nav = sig_nav = bh_pk = sig_pk = 1.0
        bh_mdd_v = sig_mdd_v = 0.0
        for p in nov:
            ret = p["actual_return"]
            w = 0.5 if p["risk_level"] == "high" else 1.0
            bh_nav *= max(0.05, 1.0 + ret)
            sig_nav *= max(0.05, 1.0 + w * ret)
            bh_pk = max(bh_pk, bh_nav)
            sig_pk = max(sig_pk, sig_nav)
            bh_mdd_v = min(bh_mdd_v, bh_nav / bh_pk - 1.0)
            sig_mdd_v = min(sig_mdd_v, sig_nav / sig_pk - 1.0)
        yrs = len(nov) * horizon_days / 252.0
        bh_ann = round(bh_nav ** (1.0 / max(0.2, yrs)) - 1.0, 4)
        sig_ann = round(sig_nav ** (1.0 / max(0.2, yrs)) - 1.0, 4)
        bh_mdd = round(bh_mdd_v, 4)
        sig_mdd = round(sig_mdd_v, 4)

    recent_oos = [
        {
            "base_day": p["day"],
            "target_day": p["target_day"],
            "high_vol_prob": p["high_vol_prob"],
            "risk_level": p["risk_level"],
            "current_vol_20": p["current_vol_20"],
            "baseline_median_vol": p["baseline_median_vol"],
            "actual_vol": p["actual_vol"],
            "actual_high_vol": p["actual_high_vol"],
            "hit": int((p["high_vol_prob"] >= 0.5) == bool(p["actual_high_vol"])),
        }
        for p in preds[-20:][::-1]
    ]

    return {
        "eval_start": preds[0]["day"],
        "eval_end": preds[-1]["day"],
        "eval_count": len(preds),
        "base_rate": round(float(np.mean(ys)), 4),
        "auc": round(auc, 4) if auc is not None else None,
        "non_overlap_samples": len(nov),
        "non_overlap_auc": round(nov_auc, 4) if nov_auc is not None else None,
        "accuracy": acc,
        "brier": round(brier, 5),
        "bss": bss,
        "high_warn_rate": high_rate,
        "high_warn_prec": high_prec,
        "bh_ann": bh_ann,
        "sig_ann": sig_ann,
        "bh_mdd": bh_mdd,
        "sig_mdd": sig_mdd,
        "recent_oos": recent_oos,
    }


def load_vol_risk_records(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save_vol_risk_records(records: list[dict], path: Path) -> None:
    """不可篡改保护：只允许 pending -> settled，禁止删改既有冻结字段或重复 ID。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(r, ensure_ascii=False, allow_nan=False) for r in records)
    if content:
        content += "\n"
    indexed = {r["id"]: r for r in records}
    if len(indexed) != len(records):
        raise ValueError("重复波动风险记录 ID")
    settle_fields = {"status", "target_day", "actual_vol", "actual_high_vol", "actual_return", "hit", "settled_at"}
    for old in load_vol_risk_records(path):
        new = indexed.get(old["id"])
        if old == new:
            continue
        if (
            not new
            or old.get("status") != "pending"
            or new.get("status") != "settled"
            or any(new.get(k) is None for k in settle_fields)
            or {k: v for k, v in old.items() if k not in settle_fields}
            != {k: v for k, v in new.items() if k not in settle_fields}
        ):
            raise ValueError("禁止删除或修改冻结波动风险记录")
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def settle_vol_risk_records(
    records: list[dict],
    data: dict[str, list[dict]],
    *,
    now_utc: datetime | None = None,
) -> int:
    now_utc = now_utc or datetime.now(SHANGHAI)
    now_iso = now_utc.astimezone(SHANGHAI).isoformat(timespec="seconds")
    idx_cache: dict[str, dict[str, int]] = {}
    settled_count = 0
    for rec in records:
        if rec.get("status") != "pending":
            continue
        sym = rec["symbol"]
        rows = data.get(sym) or []
        if not rows:
            continue
        idx_map = idx_cache.setdefault(sym, {r["day"]: i for i, r in enumerate(rows)})
        base_idx = idx_map.get(rec["base_day"])
        if base_idx is None:
            continue
        h = int(rec["horizon"])
        target_idx = base_idx + h
        if target_idx >= len(rows):
            continue
        adj = [float(r["adjusted_close"]) for r in rows[base_idx : target_idx + 1]]
        if any(v <= 0.0 for v in adj):
            continue
        rets = [adj[k] / adj[k - 1] - 1.0 for k in range(1, len(adj))]
        actual_vol = round(float(np.std(rets, ddof=1)) * math.sqrt(252.0), 6)
        actual_ret = adj[-1] / adj[0] - 1.0
        actual_high = int(actual_vol > float(rec["baseline_median_vol"]))
        hit = int((float(rec["high_vol_prob"]) >= 0.5) == bool(actual_high))
        rec["status"] = "settled"
        rec["target_day"] = rows[target_idx]["day"]
        rec["actual_vol"] = actual_vol
        rec["actual_high_vol"] = actual_high
        rec["actual_return"] = actual_ret
        rec["hit"] = hit
        rec["settled_at"] = now_iso
        settled_count += 1
    return settled_count


def calc_vol_risk_live_stats(recs: list[dict]) -> dict:
    settled = [r for r in recs if r.get("status") == "settled" and r.get("hit") is not None]
    strict = [r for r in settled if r.get("late") is False]
    hits = sum(int(r["hit"]) for r in strict)
    bss = None
    if strict:
        ps = np.array([float(r["high_vol_prob"]) for r in strict], dtype=np.float64)
        bs = np.array([float(r["base_rate"]) for r in strict], dtype=np.float64)
        ys = np.array([int(r["actual_high_vol"]) for r in strict], dtype=np.float64)
        brier = float(np.mean((ps - ys) ** 2))
        bbrier = float(np.mean((bs - ys) ** 2))
        if bbrier > 0.0:
            bss = round(1.0 - brier / bbrier, 4)
    return {
        "total": len(recs),
        "pending": sum(1 for r in recs if r.get("status") == "pending"),
        "settled": len(strict),
        "hits": hits,
        "hit_rate": round(hits / len(strict), 4) if strict else None,
        "bss": bss,
    }


def load_or_update_vol_risk_audit(
    targets: tuple[AssetSpec, ...],
    data: dict[str, list[dict]],
    *,
    audit_path: Path,
    rebuild: bool = False,
) -> dict:
    if not rebuild and audit_path.is_file():
        existing = json.loads(audit_path.read_text(encoding="utf-8"))
        complete = all(
            str(h) in existing.get("symbols", {}).get(s.symbol, {})
            for s in targets for h in VOL_RISK_HORIZONS
        )
        if complete and existing.get("model_version") == VOL_RISK_VERSION and compatible(existing.get("manifest", {}), targets, data):
            return existing

    audit_map = {}
    for spec in targets:
        audit_map[spec.symbol] = {
            str(h): evaluate_vol_risk_symbol(spec, data, h, step=2)
            for h in VOL_RISK_HORIZONS
        }
    out = {
        "model_version": VOL_RISK_VERSION,
        "manifest": manifest(targets, data),
        "updated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "symbols": audit_map,
    }
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
