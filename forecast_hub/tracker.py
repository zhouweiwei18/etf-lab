"""每日预测冻结台账、到期自动结算、可选大模型研判与静态看板数据构建器。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import shutil
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import numpy as np

from .annual import annual_plans
from .selection import shadow
from .review import make_review
from .audit import compatible, manifest
from .evaluation import FREQUENCY, MODEL_VERSION, live_review
from .backtest import evaluate_symbol_horizon
from .market_data import AssetSpec, NEW_YORK, SHANGHAI, align_context_index
from .predictor import HORIZONS, predict_series
from .v2 import (
    V2_MODEL_VERSION,
    VOL_RISK_HORIZONS,
    VOL_RISK_VERSION,
    calc_vol_risk_live_stats,
    load_or_update_vol_risk_audit,
    load_vol_risk_records,
    make_v2_direction,
    predict_vol_risk_series,
    save_vol_risk_records,
    settle_vol_risk_records,
)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS_PATH = ROOT / "forecast_hub" / "records" / "forecasts.jsonl"
DEFAULT_V2_RECORDS_PATH = ROOT / "forecast_hub" / "records" / "forecasts_v2.jsonl"
DEFAULT_VOL_RISK_RECORDS_PATH = ROOT / "forecast_hub" / "records" / "vol_risk.jsonl"
DEFAULT_AUDIT_PATH = ROOT / "forecast_hub" / "records" / "blind_audit_summary.json"
DEFAULT_VOL_RISK_AUDIT_PATH = ROOT / "forecast_hub" / "records" / "vol_risk_audit.json"
DEFAULT_RAW_BACKTEST_PATH = ROOT / "data" / "forecast_hub_cache" / "blind_test_results.json"
DEFAULT_SITE_DIR = ROOT / "data" / "forecast_hub_site"
TEMPLATE_INDEX_HTML = ROOT / "site" / "index.html"



def _next_weekday_iso(day_str: str) -> str:
    d = date.fromisoformat(day_str) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


def is_prediction_late(market: str, base_day: str, now_utc: datetime) -> bool:
    """判断生成预测时刻是否已越过下一交易日开盘 09:30（越过则标为迟发，不计入严格前瞻胜率）。"""
    tz = NEW_YORK if market == "US" else SHANGHAI
    now_local = now_utc.astimezone(tz)
    next_bday = _next_weekday_iso(base_day)
    today_local = now_local.date().isoformat()
    if today_local > next_bday:
        return True
    if today_local == next_bday and (now_local.hour, now_local.minute) >= (9, 30):
        return True
    return False


def load_records(path: Path = DEFAULT_RECORDS_PATH) -> list[dict]:
    if not path.is_file():
        return []
    items: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        items.append(json.loads(text))
    return items


def save_records(records: list[dict], path: Path = DEFAULT_RECORDS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(r, ensure_ascii=False, allow_nan=False) for r in records)
    if content:
        content += "\n"
    # 旧台账仅允许 pending → settled，一旦结算禁止再改。
    indexed = {r["id"]: r for r in records}
    if len(indexed) != len(records):
        raise ValueError("重复预测 ID")
    for old in load_records(path):
        new = indexed.get(old["id"])
        if old == new:
            continue
        fields = {"status", "target_day", "actual_price", "actual_return", "hit", "settled_at"}
        if (not new or old["status"] != "pending" or new["status"] != "settled"
                or any(new.get(k) is None for k in fields)
                or {k: v for k, v in old.items() if k not in fields} !=
                   {k: v for k, v in new.items() if k not in fields}):
            raise ValueError("禁止删除或修改冻结预测")
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def settle_records(
    records: list[dict],
    data: dict[str, list[dict]],
    *,
    now_utc: datetime | None = None,
) -> int:
    """扫描待到期记录，使用对应标的已收盘复权序列自动结算收益与命中状态。"""
    now_utc = now_utc or datetime.now(SHANGHAI)
    now_iso = now_utc.astimezone(SHANGHAI).isoformat(timespec="seconds")
    day_index_cache: dict[str, dict[str, int]] = {}
    settled_count = 0

    for rec in records:
        if rec.get("status") != "pending":
            continue
        sym = rec["symbol"]
        rows = data.get(sym) or []
        if not rows:
            continue
        idx_map = day_index_cache.setdefault(sym, {r["day"]: i for i, r in enumerate(rows)})
        base_idx = idx_map.get(rec["base_day"])
        if base_idx is None:
            continue
        target_idx = base_idx + int(rec["horizon"])
        if target_idx >= len(rows):
            continue
        target_row = rows[target_idx]
        base_adj = float(rows[base_idx]["adjusted_close"])
        target_adj = float(target_row["adjusted_close"])
        if base_adj <= 0 or target_adj <= 0:
            continue
        actual_ret = target_adj / base_adj - 1.0
        direction = rec["direction"]
        hit = int((direction == "bullish") == (actual_ret > 0))
        rec["status"] = "settled"
        rec["target_day"] = target_row["day"]
        rec["actual_price"] = round(float(target_row["close"]), 6)
        rec["actual_return"] = actual_ret
        rec["hit"] = hit
        rec["settled_at"] = now_iso
        settled_count += 1
    return settled_count


def _compute_reliability_grade(stats: dict) -> tuple[str, str]:
    if stats["non_overlap_samples"] < 40 or stats["bss"] is None:
        return "insufficient", "历史样本不足"
    if stats["bss"] <= 0:
        return "caution", "历史概率未胜基准"
    if stats["full_acc"] <= stats["baseline_acc"]:
        return "caution", "历史方向未胜基准"
    if stats["high_acc"] <= stats["high_base"] or stats["high_acc"] <= stats["high_up"]:
        return "caution", "强信号未胜双基准"
    return "candidate", "历史有优势 · 待验证"


def _compact_audit_entry(raw_res: dict) -> dict:
    m_b = raw_res["models"]["Baseline-Naive"]
    m_l = raw_res["models"]["Legacy-8Factor"]
    m_f = raw_res["models"]["ForecastHub-Full"]
    m_h = raw_res["models"]["ForecastHub-HighConviction"]
    nav = raw_res["nav_check"]
    entry = {
        "comparison": {
            name: {k: v for k, v in metrics.items() if k not in ("annual", "calibration") or name == MODEL_VERSION}
            for name, metrics in raw_res["comparison"].items()
        },
        "bss": raw_res["comparison"][MODEL_VERSION]["bss"],
        "high_base": raw_res["comparison"][FREQUENCY]["high_accuracy"],
        "high_up": raw_res["comparison"]["always-up"]["high_accuracy"],
        "eval_start": raw_res["eval_start"],
        "eval_end": raw_res["eval_end"],
        "eval_count": raw_res["eval_count"],
        "baseline_acc": m_b["binary_acc"],
        "legacy_acc": m_l["binary_acc"],
        "full_acc": m_f["binary_acc"],
        "balanced_acc": m_f["balanced_acc"],
        "bullish_prec": m_f["bullish_prec"],
        "bearish_prec": m_f["bearish_prec"],
        "high_acc": m_h["binary_acc"],
        "high_coverage": m_h["coverage"],
        "high_samples": m_h["samples"],
        "non_overlap_acc": m_h["non_overlap_acc"],
        "non_overlap_samples": m_h["non_overlap_samples"],
        "bh_mdd": nav.get("bh_mdd"),
        "sig_mdd": nav.get("sig_mdd"),
        "bh_ann": nav.get("bh_ann"),
        "sig_ann": nav.get("sig_ann"),
    }
    grade, label = _compute_reliability_grade(entry)
    entry["reliability_grade"] = grade
    entry["reliability_label"] = label
    return entry


def load_or_update_blind_audit(
    targets: tuple[AssetSpec, ...],
    data: dict[str, list[dict]],
    *,
    audit_path: Path = DEFAULT_AUDIT_PATH,
    raw_backtest_path: Path = DEFAULT_RAW_BACKTEST_PATH,
    rebuild: bool = False,
) -> dict:
    if not rebuild and audit_path.is_file():
        existing = json.loads(audit_path.read_text(encoding="utf-8"))
        complete = all(str(h) in existing.get("symbols", {}).get(s.symbol, {}) for s in targets for h in HORIZONS)
        if complete and existing.get("model_version") == MODEL_VERSION and compatible(existing.get("manifest", {}), targets, data):
            return existing

    seeds = {}
    if not rebuild and raw_backtest_path.is_file():
        raw = json.loads(raw_backtest_path.read_text(encoding="utf-8"))
        if raw.get("manifest") and raw["manifest"] == manifest(targets, data):
            seeds = {(r["symbol"], r["horizon"]): r for r in raw["results"]}

    audit_map = {}
    for spec in targets:
        audit_map[spec.symbol] = {}
        for h in HORIZONS:
            result = seeds.get((spec.symbol, h)) or evaluate_symbol_horizon(spec, data, h, step=2)
            audit_map[spec.symbol][str(h)] = _compact_audit_entry(result)
    out = dict(model_version=MODEL_VERSION, manifest=manifest(targets, data),
               updated_at=datetime.now(SHANGHAI).isoformat(timespec="seconds"), symbols=audit_map)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def compute_recent_and_latest(
    spec: AssetSpec,
    data: dict[str, list[dict]],
    *,
    lookback_evals: int = 180,
) -> dict[int, dict]:
    """为单个标的运行最近一段因果滚动预测，返回各周期最新预测、误差分位带和近 30 期已到期样本外复盘。"""
    rows = data[spec.symbol]
    n = len(rows)
    out: dict[int, dict] = {}
    for h in HORIZONS:
        start = max(300, n - lookback_evals)
        eval_indices = list(range(start, n - 1, 2))
        if (n - 1) not in eval_indices:
            eval_indices.append(n - 1)
        preds = predict_series(spec, rows, data, h, eval_indices)
        if not preds:
            continue
        latest = preds[-1]
        expired = [p for p in preds[:-1] if "actual_return" in p]
        residuals = [p["actual_return"] - p["expected_return"] for p in expired[-60:]]
        if len(residuals) >= 15:
            q20 = float(np.percentile(residuals, 20))
            q80 = float(np.percentile(residuals, 80))
        else:
            q20, q80 = -0.025 * math.sqrt(h / 5.0), 0.025 * math.sqrt(h / 5.0)
        p20_ret = round(max(-0.35, min(0.35, latest["expected_return"] + q20)), 6)
        p80_ret = round(max(-0.35, min(0.35, latest["expected_return"] + q80)), 6)

        recent_oos = []
        for p in expired[-30:][::-1]:
            pred_up = p["up_probability"] >= 0.5
            hit = int(pred_up == bool(p["actual_up"]))
            recent_oos.append({
                "base_day": p["day"],
                "target_day": p["target_day"],
                "up_probability": p["up_probability"],
                "expected_return": p["expected_return"],
                "direction": p["direction"],
                "tier": p["tier"],
                "conviction": p["conviction"],
                "actual_return": p["actual_return"],
                "hit": hit,
            })

        out[h] = {
            "latest": latest,
            "p20_ret": min(p20_ret, p80_ret),
            "p80_ret": max(p20_ret, p80_ret),
            "recent_oos": recent_oos,
        }
    return out


def _extract_json_object(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 响应中未找到有效 JSON 对象")
    return json.loads(cleaned[start : end + 1])


def maybe_run_llm_forecast(
    spec: AssetSpec,
    data: dict[str, list[dict]],
    records_by_id: dict[str, dict],
    *,
    now_utc: datetime | None,
) -> list[dict]:
    """若环境变量配置了 FORECAST_LLM_API_KEY，则独立调用大模型生成 5/10/20 日情景预测（绝不传入定量预测）。"""
    api_key = os.getenv("FORECAST_LLM_API_KEY", "").strip()
    if not api_key:
        return []
    base_url = os.getenv("FORECAST_LLM_BASE_URL", "https://api.deepseek.com").strip().rstrip("/")
    model = os.getenv("FORECAST_LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat"

    rows = data[spec.symbol]
    base_row = rows[-1]
    base_day = base_row["day"]
    needed_horizons = [
        h for h in HORIZONS
        if f"{spec.symbol}:{base_day}:T{h}:llm:{model}" not in records_by_id
    ]
    if not needed_horizons:
        return []

    recent = []
    slice_rows = rows[-31:]
    for i in range(1, len(slice_rows)):
        prev_adj = float(slice_rows[i - 1]["adjusted_close"])
        curr = slice_rows[i]
        chg = (float(curr["adjusted_close"]) / prev_adj - 1.0) if prev_adj > 0 else 0.0
        recent.append({
            "day": curr["day"],
            "close": round(float(curr["close"]), 4),
            "chg_pct": round(chg * 100.0, 2),
        })

    # 只传可观测公开宏观上下文，绝不传任何定量模型预测
    vix_rows = data.get("MACRO.VIX") or []
    fx_rows = data.get("MACRO.USDCNY") or []
    k_vix = align_context_index(spec.market, base_day, "US", [r["day"] for r in vix_rows])
    k_fx = align_context_index(spec.market, base_day, "US", [r["day"] for r in fx_rows])
    context_summary = {
        "vix_latest": round(float(vix_rows[k_vix]["adjusted_close"]), 2) if k_vix >= 0 else None,
        "usdcny_latest": round(float(fx_rows[k_fx]["adjusted_close"]), 4) if k_fx >= 0 else None,
    }

    prompt = (
        "你是独立的金融市场研究助手。仅根据给出的公开收盘日线与宏观环境，"
        "独立判断该标的未来 5、10、20 个交易日的收益方向与幅度。"
        "严格返回 JSON 对象：{\"nodes\": [{\"days\": 5, \"change\": 0.012, \"confidence\": 62, \"reason\": \"简短中文依据\"}, ...]}。"
        "其中 days 必须为 5、10、20；change 为小数收益率（如 0.015 表示 +1.5%）；confidence 为预测方向的概率，取 50~100 整数。"
    )
    user_payload = {
        "symbol": spec.symbol,
        "name": spec.name,
        "asset_type": spec.asset_type,
        "base_day": base_day,
        "base_price": round(float(base_row["close"]), 4),
        "recent_daily": recent[-25:],
        "macro_context": context_summary,
    }
    endpoint = base_url if base_url.endswith("/chat/completions") else (
        f"{base_url}/chat/completions" if base_url.endswith("/v1") else f"{base_url}/v1/chat/completions"
    )
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        "max_tokens": 900,
        "temperature": 0.2,
    }).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        raw_content = payload["choices"][0]["message"]["content"]
        nodes = _extract_json_object(raw_content).get("nodes") or []
    except Exception:
        print(f"[llm] {spec.symbol} 调用失败，已跳过")
        return []

    now_utc = now_utc or datetime.now(SHANGHAI)
    now_iso = now_utc.astimezone(SHANGHAI).isoformat(timespec="seconds")
    late = is_prediction_late(spec.market, base_day, now_utc)
    if not isinstance(nodes, list):
        return []
    created: list[dict] = []
    for h in needed_horizons:
        match = [n for n in nodes if isinstance(n, dict) and n.get("days") == h]
        if len(match) != 1:
            continue
        node = match[0]
        rate = node.get("change")
        conf = node.get("confidence", 50)
        if not isinstance(rate, (int, float)) or not math.isfinite(rate) or abs(rate) > 0.5:
            continue
        if not isinstance(conf, (int, float)) or not math.isfinite(conf) or not 50 <= conf <= 100:
            continue
        conf_val = max(0, min(100, int(round(conf))))
        direction = "bullish" if rate >= 0 else "bearish"
        tier = "high" if conf_val >= 70 else ("medium" if conf_val >= 55 else "abstain")
        rec = {
            "id": f"{spec.symbol}:{base_day}:T{h}:llm:{model}",
            "symbol": spec.symbol,
            "name": spec.name,
            "asset_type": spec.asset_type,
            "market": spec.market,
            "base_day": base_day,
            "base_price": float(base_row["close"]),
            "base_adjusted_price": float(base_row["adjusted_close"]),
            "horizon": h,
            "source": "llm",
            "model_version": model,
            "generated_at": now_iso,
            "late": late,
            "up_probability": round(0.5 + (conf_val - 50) / 100.0 * (1 if rate >= 0 else -1), 4),
            "expected_return": round(float(rate), 6),
            "target_ref_price": round(float(base_row["close"]) * (1.0 + float(rate)), 6),
            "direction": direction,
            "conviction": round(abs(conf_val - 50) / 50.0, 4),
            "tier": tier,
            "reason": str(node.get("reason") or "")[:120],
            "status": "pending",
            "target_day": None,
            "actual_price": None,
            "actual_return": None,
            "hit": None,
            "settled_at": None,
        }
        created.append(rec)
    return created


def _calc_live_stats(recs: list[dict]) -> dict:
    total = len(recs)
    settled = [r for r in recs if r.get("status") == "settled" and r.get("hit") is not None]
    strict = [r for r in settled if r.get("late") is False]
    hits = sum(int(r["hit"]) for r in settled)
    strict_hits = sum(int(r["hit"]) for r in strict)
    return {
        "total": total,
        "pending": sum(1 for r in recs if r.get("status") == "pending"),
        "settled": len(settled),
        "hits": hits,
        "hit_rate": round(hits / len(settled), 4) if settled else None,
        "strict_settled": len(strict),
        "strict_hits": strict_hits,
        "strict_hit_rate": round(strict_hits / len(strict), 4) if strict else None,
    }


def update_and_export(
    targets: tuple[AssetSpec, ...],
    data: dict[str, list[dict]],
    *,
    records_path: Path = DEFAULT_RECORDS_PATH,
    v2_records_path: Path | None = None,
    vol_risk_records_path: Path | None = None,
    audit_path: Path = DEFAULT_AUDIT_PATH,
    vol_risk_audit_path: Path | None = None,
    raw_backtest_path: Path = DEFAULT_RAW_BACKTEST_PATH,
    site_dir: Path = DEFAULT_SITE_DIR,
    rebuild_audit: bool = False,
    now_utc: datetime | None = None,
) -> dict:
    """执行：1) 结算到期台账 2) 计算最新预测与波动风险并幂等冻结 3) 生成盲测底牌 4) 导出静态看板数据。"""
    fixed_time = now_utc
    now_utc = now_utc or datetime.now(SHANGHAI)
    v2_records_path = v2_records_path or (
        DEFAULT_V2_RECORDS_PATH if records_path == DEFAULT_RECORDS_PATH else records_path.with_name("forecasts_v2.jsonl")
    )
    vol_risk_records_path = vol_risk_records_path or (
        DEFAULT_VOL_RISK_RECORDS_PATH
        if records_path == DEFAULT_RECORDS_PATH else records_path.with_name("vol_risk.jsonl")
    )
    vol_risk_audit_path = vol_risk_audit_path or (
        DEFAULT_VOL_RISK_AUDIT_PATH if audit_path == DEFAULT_AUDIT_PATH else audit_path.with_name("vol_risk_audit.json")
    )

    for spec in targets:
        series = data.get(spec.symbol, [])
        if (not series or any(a["day"] >= b["day"] for a, b in zip(series, series[1:]))
                or any(not math.isfinite(r["adjusted_close"]) or r["adjusted_close"] <= 0 for r in series)):
            raise ValueError(f"{spec.symbol} 行情缺失、乱序或无效，停止冻结")
    records = load_records(records_path)
    v2_records = load_records(v2_records_path)
    vol_records = load_vol_risk_records(vol_risk_records_path)
    for spec in targets:
        latest_day = data[spec.symbol][-1]["day"]
        frozen_days = [
            r["base_day"]
            for r in (*records, *v2_records, *vol_records)
            if r["symbol"] == spec.symbol and r.get("source") in ("quant", "volrisk")
        ]
        if frozen_days and latest_day < max(frozen_days):
            raise ValueError(
                f"{spec.symbol} 最新行情日 {latest_day} 早于台账已冻结日 {max(frozen_days)}，疑似数据源回退，停止冻结"
            )
    settled_n = settle_records(records, data, now_utc=now_utc)
    v2_settled_n = settle_records(v2_records, data, now_utc=now_utc)
    vol_settled_n = settle_vol_risk_records(vol_records, data, now_utc=now_utc)
    records_by_id = {r["id"]: r for r in records}
    v2_by_id = {r["id"]: r for r in v2_records}
    vol_by_id = {r["id"]: r for r in vol_records}

    audit = load_or_update_blind_audit(
        targets,
        data,
        audit_path=audit_path,
        raw_backtest_path=raw_backtest_path,
        rebuild=rebuild_audit,
    )
    vol_audit = load_or_update_vol_risk_audit(
        targets,
        data,
        audit_path=vol_risk_audit_path,
        rebuild=rebuild_audit,
    )

    plans = annual_plans(targets, data, records_path.with_name("annual_selection.json"))
    new_frozen = 0
    v2_new_frozen = 0
    vol_new_frozen = 0
    per_symbol_latest: dict[str, dict[int, dict]] = {}
    per_symbol_v2_latest: dict[str, dict[int, dict]] = {}
    per_symbol_vol_latest: dict[str, dict[int, dict]] = {}
    for spec in targets:
        computed = compute_recent_and_latest(spec, data)
        per_symbol_latest[spec.symbol] = computed
        per_symbol_v2_latest[spec.symbol] = {}
        per_symbol_vol_latest[spec.symbol] = {}
        rows = data[spec.symbol]
        base_row = rows[-1]
        base_day = base_row["day"]
        generated = fixed_time or datetime.now(SHANGHAI)
        now_iso = generated.astimezone(SHANGHAI).isoformat(timespec="seconds")
        late = is_prediction_late(spec.market, base_day, generated)

        for h in HORIZONS:
            item = computed.get(h)
            if item is None:
                continue
            lat = item["latest"]
            v2_dir = make_v2_direction(spec, lat, h)
            per_symbol_v2_latest[spec.symbol][h] = v2_dir

            v2_id = f"{spec.symbol}:{base_day}:T{h}:quant:{V2_MODEL_VERSION}"
            if v2_id not in v2_by_id:
                v2_rec = {
                    "id": v2_id,
                    "symbol": spec.symbol,
                    "name": spec.name,
                    "asset_type": spec.asset_type,
                    "market": spec.market,
                    "base_day": base_day,
                    "base_price": float(base_row["close"]),
                    "base_adjusted_price": float(base_row["adjusted_close"]),
                    "horizon": h,
                    "source": "quant",
                    "model_version": V2_MODEL_VERSION,
                    "generated_at": now_iso,
                    "late": late,
                    "up_probability": v2_dir["up_probability"],
                    "expected_return": v2_dir["expected_return"],
                    "target_ref_price": round(float(base_row["close"]) * (1.0 + v2_dir["expected_return"]), 6),
                    "direction": v2_dir["direction"],
                    "conviction": v2_dir["conviction"],
                    "tier": v2_dir["tier"],
                    "signal_mode": v2_dir["signal_mode"],
                    "shrink_k": v2_dir["shrink_k"],
                    "comparisons": {"frequency": lat["comparisons"]["frequency"]},
                    "audit_signature": audit["manifest"]["signature"],
                    "status": "pending",
                    "target_day": None,
                    "actual_price": None,
                    "actual_return": None,
                    "hit": None,
                    "settled_at": None,
                }
                v2_records.append(v2_rec)
                v2_by_id[v2_id] = v2_rec
                v2_new_frozen += 1

            rec_id = f"{spec.symbol}:{base_day}:T{h}:quant:{MODEL_VERSION}"
            if rec_id not in records_by_id:
                plan = plans[spec.symbol][str(h)]
                extra = shadow(plan, lat)
                rec = {
                    "id": rec_id,
                    "symbol": spec.symbol,
                    "name": spec.name,
                    "asset_type": spec.asset_type,
                    "market": spec.market,
                    "base_day": base_day,
                    "base_price": float(base_row["close"]),
                    "base_adjusted_price": float(base_row["adjusted_close"]),
                    "horizon": h,
                    "source": "quant",
                    "model_version": MODEL_VERSION,
                    "generated_at": now_iso,
                    "late": late,
                    "up_probability": lat["up_probability"],
                    "expected_return": lat["expected_return"],
                    "target_ref_price": round(float(base_row["close"]) * (1.0 + lat["expected_return"]), 6),
                    "direction": lat["direction"],
                    "conviction": lat["conviction"],
                    "tier": lat["tier"],
                    "experts": lat["experts"],
                    "comparisons": extra | {k: v for k, v in lat["comparisons"].items()
                                    if not k.endswith(("-v1", "-v2")) or audit["symbols"][spec.symbol][str(h)]["comparison"][k]["eligible"]},
                    "audit_signature": audit["manifest"]["signature"],
                    "status": "pending",
                    "target_day": None,
                    "actual_price": None,
                    "actual_return": None,
                    "hit": None,
                    "settled_at": None,
                }
                if extra:
                    rec["selected_model"] = plan["model"]
                    rec["selection_year"] = plan["year"]
                records.append(rec)
                records_by_id[rec_id] = rec
                new_frozen += 1

        # 未来 10/20 日波动风险预警冻结
        for h in VOL_RISK_HORIZONS:
            v_preds = predict_vol_risk_series(spec, rows, data, h, [len(rows) - 1])
            if not v_preds:
                continue
            v_lat = v_preds[-1]
            per_symbol_vol_latest[spec.symbol][h] = v_lat
            vol_id = f"{spec.symbol}:{base_day}:T{h}:volrisk:{VOL_RISK_VERSION}"
            if vol_id not in vol_by_id:
                v_rec = {
                    "id": vol_id,
                    "symbol": spec.symbol,
                    "name": spec.name,
                    "asset_type": spec.asset_type,
                    "market": spec.market,
                    "base_day": base_day,
                    "horizon": h,
                    "source": "volrisk",
                    "model_version": VOL_RISK_VERSION,
                    "generated_at": now_iso,
                    "late": late,
                    "high_vol_prob": v_lat["high_vol_prob"],
                    "base_rate": v_lat["base_rate"],
                    "risk_level": v_lat["risk_level"],
                    "current_vol_20": v_lat["current_vol_20"],
                    "baseline_median_vol": v_lat["baseline_median_vol"],
                    "status": "pending",
                    "target_day": None,
                    "actual_vol": None,
                    "actual_high_vol": None,
                    "actual_return": None,
                    "hit": None,
                    "settled_at": None,
                }
                vol_records.append(v_rec)
                vol_by_id[vol_id] = v_rec
                vol_new_frozen += 1

        # 可选独立大模型研判
        llm_recs = maybe_run_llm_forecast(spec, data, records_by_id, now_utc=fixed_time)
        for lrec in llm_recs:
            records.append(lrec)
            records_by_id[lrec["id"]] = lrec
            new_frozen += 1


    # 组装前端看板 JSON
    symbol_bundles = []
    for spec in targets:
        rows = data[spec.symbol]
        adj_arr = np.array([float(r["adjusted_close"]) for r in rows], dtype=np.float64)
        tail_start = max(0, len(rows) - 90)
        series = []
        for idx in range(tail_start, len(rows)):
            r = rows[idx]
            prev_adj = float(rows[idx - 1]["adjusted_close"]) if idx > 0 else float(r["adjusted_close"])
            chg = (float(r["adjusted_close"]) / prev_adj - 1.0) if prev_adj > 0 else 0.0
            ma20 = float(np.mean(adj_arr[max(0, idx - 19) : idx + 1]))
            ma60 = float(np.mean(adj_arr[max(0, idx - 59) : idx + 1]))
            # 按最新真实价比例缩放展示均线（对齐图上最新收盘价）
            scale = float(r["close"]) / float(r["adjusted_close"]) if float(r["adjusted_close"]) > 0 else 1.0
            series.append({
                "day": r["day"],
                "close": round(float(r["close"]), 4),
                "adjusted_close": round(float(r["adjusted_close"]), 4),
                "chg_pct": round(chg * 100.0, 2),
                "ma20": round(ma20 * scale, 4),
                "ma60": round(ma60 * scale, 4),
            })

        base_close = float(rows[-1]["close"])
        prev_close = float(rows[-2]["adjusted_close"]) if len(rows) >= 2 else float(rows[-1]["adjusted_close"])
        last_chg = (float(rows[-1]["adjusted_close"]) / prev_close - 1.0) if prev_close > 0 else 0.0

        sym_live_all = [r for r in records if r["symbol"] == spec.symbol]
        sym_live_all.sort(key=lambda x: (x["base_day"], x["horizon"], x["generated_at"]), reverse=True)

        latest_by_h: dict[str, dict] = {}
        audit_by_h: dict[str, dict] = {}
        sym_audit = (audit.get("symbols") or {}).get(spec.symbol) or {}
        comp = per_symbol_latest.get(spec.symbol) or {}

        for h in HORIZONS:
            hk = str(h)
            c_item = comp.get(h)
            if c_item:
                lat = c_item["latest"]
                # 查找当日是否已有冻结记录（确保图表、卡片与台账完全一致）
                frozen_id = f"{spec.symbol}:{rows[-1]['day']}:T{h}:quant:{MODEL_VERSION}"
                frozen = records_by_id.get(frozen_id)
                latest_by_h[hk] = {
                    "base_day": rows[-1]["day"],
                    "base_price": round(base_close, 4),
                    "up_probability": frozen["up_probability"] if frozen else lat["up_probability"],
                    "expected_return": frozen["expected_return"] if frozen else lat["expected_return"],
                    "target_ref_price": round(
                        base_close * (1.0 + (frozen["expected_return"] if frozen else lat["expected_return"])), 4
                    ),
                    "p20_ret": c_item["p20_ret"],
                    "p80_ret": c_item["p80_ret"],
                    "p20_price": round(base_close * (1.0 + c_item["p20_ret"]), 4),
                    "p80_price": round(base_close * (1.0 + c_item["p80_ret"]), 4),
                    "direction": frozen["direction"] if frozen else lat["direction"],
                    "tier": frozen["tier"] if frozen else lat["tier"],
                    "conviction": frozen["conviction"] if frozen else lat["conviction"],
                    "experts": frozen.get("experts", lat["experts"]) if frozen else lat["experts"],
                    "late": frozen.get("late", False) if frozen else False,
                    "generated_at": frozen["generated_at"] if frozen else now_iso,
                }
            a_item = dict(sym_audit.get(hk) or {})
            if c_item:
                a_item["recent_oos"] = c_item["recent_oos"]
            audit_by_h[hk] = a_item

        official = [r for r in sym_live_all if r["source"] == "quant" and r["model_version"] == MODEL_VERSION]
        days = {}
        for r in official:
            days.setdefault(r["base_day"], set()).add(r["horizon"])
        first = min(days, default=rows[-1]["day"])
        missing = [r["day"] for r in rows if r["day"] >= first and not set(HORIZONS) <= days.get(r["day"], set())]
        live_stats_by_h = {
            str(h): _calc_live_stats([r for r in official if int(r["horizon"]) == h and r.get("late") is False])
            for h in HORIZONS
        }

        sym_v2_all = [r for r in v2_records if r["symbol"] == spec.symbol]
        sym_v2_all.sort(key=lambda x: (x["base_day"], x["horizon"], x["generated_at"]), reverse=True)
        latest_v2_by_h: dict[str, dict] = {}
        v2_comp = per_symbol_v2_latest.get(spec.symbol) or {}
        for h in HORIZONS:
            hk = str(h)
            v2_id = f"{spec.symbol}:{rows[-1]['day']}:T{h}:quant:{V2_MODEL_VERSION}"
            f_v2 = v2_by_id.get(v2_id)
            c_v2 = v2_comp.get(h)
            if f_v2 or c_v2:
                src = f_v2 or c_v2
                latest_v2_by_h[hk] = {
                    "base_day": rows[-1]["day"],
                    "up_probability": src["up_probability"],
                    "expected_return": src["expected_return"],
                    "target_ref_price": round(base_close * (1.0 + src["expected_return"]), 4),
                    "direction": src["direction"],
                    "tier": src["tier"],
                    "conviction": src["conviction"],
                    "signal_mode": src["signal_mode"],
                    "shrink_k": src["shrink_k"],
                    "late": src.get("late", False),
                }
        v2_live_stats = {
            str(h): _calc_live_stats([r for r in sym_v2_all if int(r["horizon"]) == h and r.get("late") is False])
            for h in HORIZONS
        }

        sym_vol_all = [r for r in vol_records if r["symbol"] == spec.symbol]
        sym_vol_all.sort(key=lambda x: (x["base_day"], x["horizon"], x["generated_at"]), reverse=True)
        vol_latest_by_h: dict[str, dict] = {}
        vol_comp = per_symbol_vol_latest.get(spec.symbol) or {}
        sym_vol_audit = (vol_audit.get("symbols") or {}).get(spec.symbol) or {}
        for h in VOL_RISK_HORIZONS:
            hk = str(h)
            vid = f"{spec.symbol}:{rows[-1]['day']}:T{h}:volrisk:{VOL_RISK_VERSION}"
            f_vol = vol_by_id.get(vid)
            c_vol = vol_comp.get(h)
            if f_vol or c_vol:
                src = f_vol or c_vol
                vol_latest_by_h[hk] = {
                    "base_day": rows[-1]["day"],
                    "high_vol_prob": src["high_vol_prob"],
                    "base_rate": src["base_rate"],
                    "risk_level": src["risk_level"],
                    "current_vol_20": src["current_vol_20"],
                    "baseline_median_vol": src["baseline_median_vol"],
                    "late": src.get("late", False),
                }
        vol_live_stats = {
            str(h): calc_vol_risk_live_stats([r for r in sym_vol_all if int(r["horizon"]) == h])
            for h in VOL_RISK_HORIZONS
        }

        symbol_bundles.append({
            "symbol": spec.symbol,
            "name": spec.name,
            "asset_type": spec.asset_type,
            "market": spec.market,
            "latest_day": rows[-1]["day"],
            "latest_price": round(base_close, 4),
            "latest_chg_pct": round(last_chg * 100.0, 2),
            "history_start": rows[0]["day"],
            "history_count": len(rows),
            "series": series,
            "latest": latest_by_h,
            "latest_v2": latest_v2_by_h,
            "audit": audit_by_h,
            "live_stats": live_stats_by_h,
            "v2_live_stats": v2_live_stats,
            "live_records": [{k: v for k, v in r.items() if k not in ("reason", "experts",
                                                                   "audit_signature")} for r in sym_live_all],
            "missing_days": missing,
            "selection": plans[spec.symbol],
            "review": {str(h): live_review(sym_live_all, h) for h in HORIZONS},
            "vol_risk": {
                "latest": vol_latest_by_h,
                "audit": sym_vol_audit,
                "live_stats": vol_live_stats,
                "live_records": sym_vol_all,
            },
        })

    quant_all = [r for r in records if r["source"] == "quant" and r["model_version"] == MODEL_VERSION and r.get("late") is False]
    v2_all = [r for r in v2_records if r["source"] == "quant" and r["model_version"] == V2_MODEL_VERSION and r.get("late") is False]
    llm_all = [r for r in records if r["source"] == "llm"]
    high_vol_alerts = sum(
        1 for s in symbol_bundles
        if (s["vol_risk"]["latest"].get("10") or {}).get("risk_level") == "high"
        or (s["vol_risk"]["latest"].get("20") or {}).get("risk_level") == "high"
    )
    bundle = {
        "generated_at": (fixed_time or datetime.now(SHANGHAI)).astimezone(SHANGHAI).isoformat(timespec="seconds"),
        "model_version": MODEL_VERSION,
        "v2_model_version": V2_MODEL_VERSION,
        "vol_risk_version": VOL_RISK_VERSION,
        "llm_enabled": bool(os.getenv("FORECAST_LLM_API_KEY", "").strip()),
        "summary": {
            "watchlist_count": len(symbol_bundles),
            "new_frozen": new_frozen,
            "newly_settled": settled_n,
            "quant_live": _calc_live_stats(quant_all),
            "by_horizon": {str(h): _calc_live_stats([r for r in quant_all if r["horizon"] == h]) for h in HORIZONS},
            "v2_live": {
                "new_frozen": v2_new_frozen,
                "newly_settled": v2_settled_n,
                "overall": _calc_live_stats(v2_all),
                "by_horizon": {str(h): _calc_live_stats([r for r in v2_all if r["horizon"] == h]) for h in HORIZONS},
            },
            "vol_risk_summary": {
                "new_frozen": vol_new_frozen,
                "newly_settled": vol_settled_n,
                "high_alert_symbols": high_vol_alerts,
                "overall": calc_vol_risk_live_stats(vol_records),
                "by_horizon": {
                    str(h): calc_vol_risk_live_stats([r for r in vol_records if int(r["horizon"]) == h])
                    for h in VOL_RISK_HORIZONS
                },
            },
            "llm_live": {m: _calc_live_stats([r for r in llm_all if r["model_version"] == m and r.get("late") is False])
                         for m in sorted({r["model_version"] for r in llm_all})},
        },
        "symbols": symbol_bundles,
    }

    site_dir.mkdir(parents=True, exist_ok=True)
    if TEMPLATE_INDEX_HTML.is_file() and site_dir.resolve() != TEMPLATE_INDEX_HTML.parent.resolve():
        shutil.copy2(TEMPLATE_INDEX_HTML, site_dir / "index.html")
    (site_dir / "review.md").write_text(make_review(bundle), encoding="utf-8")
    json_str = json.dumps(bundle, ensure_ascii=False, indent=2, allow_nan=False)
    save_records(records, records_path)
    save_records(v2_records, v2_records_path)
    save_vol_risk_records(vol_records, vol_risk_records_path)
    (site_dir / "dashboard_data.json").write_text(json_str, encoding="utf-8")
    (site_dir / "dashboard_data.js").write_text(
        f"window.FORECAST_HUB_DATA = {json.dumps(bundle, ensure_ascii=False)};\n",
        encoding="utf-8",
    )
    return bundle
