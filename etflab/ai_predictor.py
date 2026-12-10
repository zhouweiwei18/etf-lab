"""纯 Python 无未来函数定量 AI 预测与预测命中率复盘引擎。"""
import json
import math
from datetime import date, datetime, time as wall_time

from .domain import SHANGHAI

FACTOR_NAMES = [
    ("ret_5", "5日短线动量"),
    ("ret_20", "20日中期动量"),
    ("ret_60", "60日趋势动量"),
    ("ma20_dev", "MA20 均线偏离"),
    ("ma60_dev", "MA60 均线偏离"),
    ("ma120_dev", "MA120 均线偏离"),
    ("rsi_14", "14日 RSI 强弱"),
    ("vol_ratio", "5日/20日量能比"),
]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _sigmoid(z: float) -> float:
    z = _clamp(z, -20.0, 20.0)
    return 1.0 / (1.0 + math.exp(-z))


def _build_features(klines: list[dict], index: int) -> list[float] | None:
    if index < 60 or index >= len(klines):
        return None
    closes = [float(row["adjusted_close"]) for row in klines[:index + 1]]
    volumes = [float(row.get("volume") or 0.0) for row in klines[:index + 1]]
    c = closes[-1]
    if c <= 0 or closes[-6] <= 0 or closes[-21] <= 0 or closes[-61] <= 0:
        return None

    ret_5 = c / closes[-6] - 1.0
    ret_20 = c / closes[-21] - 1.0
    ret_60 = c / closes[-61] - 1.0

    ma20 = sum(closes[-20:]) / 20.0
    ma60 = sum(closes[-60:]) / 60.0
    ma120_window = closes[-120:] if len(closes) >= 120 else closes
    ma120 = sum(ma120_window) / len(ma120_window)

    ma20_dev = c / ma20 - 1.0 if ma20 > 0 else 0.0
    ma60_dev = c / ma60 - 1.0 if ma60 > 0 else 0.0
    ma120_dev = c / ma120 - 1.0 if ma120 > 0 else 0.0

    gains = 0.0
    losses = 0.0
    for prev, curr in zip(closes[-15:-1], closes[-14:]):
        diff = curr - prev
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    if gains + losses == 0:
        rsi_norm = 0.0
    else:
        rsi = 100.0 * gains / (gains + losses)
        rsi_norm = (rsi - 50.0) / 50.0

    v5 = sum(volumes[-5:]) / 5.0
    v20 = sum(volumes[-20:]) / 20.0
    vol_ratio = _clamp((v5 / v20 - 1.0) if v20 > 0 else 0.0, -1.0, 2.0)

    return [ret_5, ret_20, ret_60, ma20_dev, ma60_dev, ma120_dev, rsi_norm, vol_ratio]


def _standardize(matrix: list[list[float]], query: list[float]) -> tuple[list[list[float]], list[float], list[float], list[float]]:
    cols = len(query)
    n = len(matrix)
    means = [sum(row[j] for row in matrix) / n for j in range(cols)]
    stds = []
    for j in range(cols):
        var = sum((row[j] - means[j]) ** 2 for row in matrix) / n
        stds.append(math.sqrt(var) if var > 1e-12 else 1.0)
    norm_x = [[_clamp((row[j] - means[j]) / stds[j], -4.0, 4.0) for j in range(cols)] for row in matrix]
    norm_q = [_clamp((query[j] - means[j]) / stds[j], -4.0, 4.0) for j in range(cols)]
    return norm_x, norm_q, means, stds


def _fit_logistic(x_rows: list[list[float]], y_rows: list[int], l2: float = 4.0, steps: int = 120) -> tuple[list[float], float]:
    n = len(x_rows)
    d = len(x_rows[0])
    w = [0.0] * d
    b = 0.0
    lr = 0.25
    for _ in range(steps):
        grad_w = [0.0] * d
        grad_b = 0.0
        for x, y in zip(x_rows, y_rows):
            pred = _sigmoid(sum(wi * xi for wi, xi in zip(w, x)) + b)
            err = pred - y
            grad_b += err
            for j in range(d):
                grad_w[j] += err * x[j]
        b -= lr * (grad_b / n)
        for j in range(d):
            w[j] -= lr * (grad_w[j] / n + (l2 / n) * w[j])
    return w, b


def _solve_linear_system(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    aug = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        aug[col], aug[pivot] = aug[pivot], aug[col]
        denom = aug[col][col]
        if abs(denom) < 1e-12:
            denom = 1e-12
        for j in range(col, n + 1):
            aug[col][j] /= denom
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            for j in range(col, n + 1):
                aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _fit_ridge(x_rows: list[list[float]], y_rows: list[float], l2: float = 12.0) -> tuple[list[float], float]:
    n = len(x_rows)
    d = len(x_rows[0])
    y_mean = sum(y_rows) / n
    y_centered = [y - y_mean for y in y_rows]
    xtx = [[0.0] * d for _ in range(d)]
    xty = [0.0] * d
    for x, yc in zip(x_rows, y_centered):
        for i in range(d):
            xty[i] += x[i] * yc
            for j in range(d):
                xtx[i][j] += x[i] * x[j]
    for i in range(d):
        xtx[i][i] += l2
    w = _solve_linear_system(xtx, xty)
    return w, y_mean


def _volatility_20d(klines: list[dict], index: int) -> float | None:
    if index < 20:
        return None
    closes = [float(row["adjusted_close"]) for row in klines[index - 20:index + 1]]
    rets = [b / a - 1.0 for a, b in zip(closes, closes[1:]) if a > 0]
    if len(rets) < 10:
        return None
    mean_r = sum(rets) / len(rets)
    var = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


def _direction_from_prob(prob: float) -> str:
    if prob >= 0.56:
        return "bullish"
    if prob <= 0.44:
        return "bearish"
    return "neutral"


def _predict_at_index(klines: list[dict], eval_index: int, horizon_days: int) -> dict | None:
    """严格只使用 eval_index 及之前可观测数据训练与预测（i + horizon_days <= eval_index）。"""
    query = _build_features(klines, eval_index)
    if query is None:
        return None

    x_train: list[list[float]] = []
    y_cls: list[int] = []
    y_reg: list[float] = []
    for i in range(60, eval_index - horizon_days + 1):
        feat = _build_features(klines, i)
        if feat is None:
            continue
        c0 = float(klines[i]["adjusted_close"])
        c1 = float(klines[i + horizon_days]["adjusted_close"])
        if c0 <= 0 or c1 <= 0:
            continue
        fwd_ret = _clamp(c1 / c0 - 1.0, -0.30, 0.30)
        x_train.append(feat)
        y_cls.append(1 if fwd_ret > 0 else 0)
        y_reg.append(fwd_ret)

    if len(x_train) < 35:
        return None

    x_std, q_std, _, _ = _standardize(x_train, query)
    w_cls, b_cls = _fit_logistic(x_std, y_cls)
    w_reg, b_reg = _fit_ridge(x_std, y_reg)

    logit = sum(wi * xi for wi, xi in zip(w_cls, q_std)) + b_cls
    up_prob = _clamp(_sigmoid(logit), 0.05, 0.95)
    exp_ret = _clamp(sum(wi * xi for wi, xi in zip(w_reg, q_std)) + b_reg, -0.15, 0.15)
    return {
        "up_probability": up_prob,
        "expected_return": exp_ret,
        "weights_cls": w_cls,
        "query_raw": query,
        "query_std": q_std,
        "train_samples": len(x_train),
    }


def predict_symbol(symbol: str, klines: list[dict], *, horizon_days: int = 5) -> dict:
    if len(klines) < 110:
        raise ValueError(f"{symbol} 历史日线样本不足（当前 {len(klines)} 天，至少需要 110 天）")

    latest_idx = len(klines) - 1
    latest = _predict_at_index(klines, latest_idx, horizon_days)
    if latest is None:
        raise ValueError(f"{symbol} 有效训练样本不足，暂无法生成定量预测")

    # Walk-Forward 样本外滚动验证（每 2 个交易日抽样评估一次，保证响应在几十毫秒内）
    oos_total = 0
    oos_correct = 0
    oos_bullish_total = 0
    oos_bullish_correct = 0
    start_eval = max(105, latest_idx - 120)
    for idx in range(start_eval, latest_idx - horizon_days + 1, 2):
        pred = _predict_at_index(klines, idx, horizon_days)
        if pred is None:
            continue
        c0 = float(klines[idx]["adjusted_close"])
        c1 = float(klines[idx + horizon_days]["adjusted_close"])
        actual_up = c1 > c0
        pred_dir = _direction_from_prob(pred["up_probability"])
        if pred_dir != "neutral":
            oos_total += 1
            if (pred_dir == "bullish" and actual_up) or (pred_dir == "bearish" and not actual_up):
                oos_correct += 1
        if pred_dir == "bullish":
            oos_bullish_total += 1
            if actual_up:
                oos_bullish_correct += 1

    up_prob = latest["up_probability"]
    exp_ret = latest["expected_return"]
    direction = _direction_from_prob(up_prob)
    vol20 = _volatility_20d(klines, latest_idx)
    risk_level = "high" if (vol20 is not None and vol20 >= 0.28) else ("medium" if (vol20 is not None and vol20 >= 0.16) else "low")
    composite_score = int(round(_clamp(up_prob * 100.0, 0.0, 100.0)))

    factors = []
    for j, (key, label) in enumerate(FACTOR_NAMES):
        raw_val = latest["query_raw"][j]
        contrib = latest["weights_cls"][j] * latest["query_std"][j]
        if key == "rsi_14":
            display_val = f"{raw_val * 50.0 + 50.0:.1f}"
        elif key == "vol_ratio":
            display_val = f"{raw_val + 1.0:.2f}x"
        else:
            display_val = f"{raw_val * 100:+.2f}%"
        impact = "bullish" if contrib > 0.08 else ("bearish" if contrib < -0.08 else "neutral")
        factors.append({
            "key": key,
            "name": label,
            "value_display": display_val,
            "contribution": round(contrib, 3),
            "impact": impact,
        })
    factors.sort(key=lambda item: abs(item["contribution"]), reverse=True)

    base_row = klines[latest_idx]
    direction_cn = {"bullish": "偏多", "bearish": "偏空", "neutral": "中性"}[direction]
    summary = (
        f"模型基于 {latest['train_samples']} 个历史样本滚动训练，预测未来 {horizon_days} 日上涨概率 "
        f"{up_prob:.1%}（{direction_cn}），预期收益率 {exp_ret:+.2%}。"
    )
    return {
        "symbol": symbol,
        "base_day": base_row["day"],
        "base_price": float(base_row["close"]),
        "base_adjusted_price": float(base_row["adjusted_close"]),
        "horizon_days": horizon_days,
        "direction": direction,
        "up_probability": round(up_prob, 4),
        "expected_return": round(exp_ret, 4),
        "composite_score": composite_score,
        "volatility_20d": round(vol20, 4) if vol20 is not None else None,
        "risk_level": risk_level,
        "train_samples": latest["train_samples"],
        "oos_samples": oos_total,
        "oos_accuracy": round(oos_correct / oos_total, 4) if oos_total > 0 else None,
        "oos_bullish_samples": oos_bullish_total,
        "oos_bullish_precision": round(oos_bullish_correct / oos_bullish_total, 4) if oos_bullish_total > 0 else None,
        "factors": factors,
        "summary": summary,
    }


def _is_session_closed(day_str: str, now: datetime) -> bool:
    session_day = date.fromisoformat(day_str)
    current = now.astimezone(SHANGHAI)
    if session_day < current.date():
        return True
    if session_day == current.date():
        return current.time() >= wall_time(15, 5)
    return False


def record_quant_forecast_if_needed(ledger, forecast: dict, *, now: datetime | None = None) -> int | None:
    if not ledger.path.is_file():
        return None
    current_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    now_iso = current_now.isoformat(timespec="seconds")
    is_intraday = 0 if _is_session_closed(forecast["base_day"], current_now) else 1
    base_adj = forecast.get("base_adjusted_price", forecast["base_price"])
    detail = json.dumps(
        {"oos_accuracy": forecast["oos_accuracy"], "factors": forecast["factors"]},
        ensure_ascii=False,
    )
    with ledger.transaction() as db:
        existing = db.execute(
            "SELECT id, is_intraday, hit FROM ai_forecast WHERE symbol=? AND base_day=? AND horizon_days=? AND source='quant'",
            (forecast["symbol"], forecast["base_day"], forecast["horizon_days"]),
        ).fetchone()
        if existing:
            if existing["is_intraday"] == 1 and existing["hit"] is None:
                db.execute(
                    """
                    UPDATE ai_forecast SET
                        base_price=?, base_adjusted_price=?, direction=?, up_probability=?,
                        expected_return=?, confidence=?, summary=?, detail_json=?,
                        is_intraday=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        forecast["base_price"],
                        base_adj,
                        forecast["direction"],
                        forecast["up_probability"],
                        forecast["expected_return"],
                        forecast["composite_score"],
                        forecast["summary"],
                        detail,
                        is_intraday,
                        now_iso,
                        existing["id"],
                    ),
                )
            return existing["id"]
        return db.execute(
            """
            INSERT INTO ai_forecast(
                created_at, symbol, base_day, base_price, base_adjusted_price, horizon_days, source,
                direction, up_probability, expected_return, confidence, summary, detail_json,
                is_intraday, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                now_iso,
                forecast["symbol"],
                forecast["base_day"],
                forecast["base_price"],
                base_adj,
                forecast["horizon_days"],
                "quant",
                forecast["direction"],
                forecast["up_probability"],
                forecast["expected_return"],
                forecast["composite_score"],
                forecast["summary"],
                detail,
                is_intraday,
                now_iso,
            ),
        ).lastrowid


def record_llm_forecast(
    ledger,
    *,
    symbol: str,
    base_day: str,
    base_price: float,
    base_adjusted_price: float | None = None,
    horizon_days: int,
    analysis: dict,
    now: datetime | None = None,
) -> int | None:
    if not ledger.path.is_file():
        return None
    current_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    now_iso = current_now.isoformat(timespec="seconds")
    is_intraday = 0 if _is_session_closed(base_day, current_now) else 1
    with ledger.transaction() as db:
        return db.execute(
            """
            INSERT INTO ai_forecast(
                created_at, symbol, base_day, base_price, base_adjusted_price, horizon_days, source,
                direction, up_probability, expected_return, confidence, summary, detail_json,
                is_intraday, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                now_iso,
                symbol,
                base_day,
                base_price,
                base_adjusted_price if base_adjusted_price is not None else base_price,
                horizon_days,
                "deepseek",
                analysis["stance"],
                None,
                None,
                analysis["confidence"],
                analysis["headline"],
                json.dumps(analysis, ensure_ascii=False),
                is_intraday,
                now_iso,
            ),
        ).lastrowid


def backfill_forecasts(ledger, symbol: str, klines: list[dict], *, now: datetime | None = None) -> int:
    if not ledger.path.is_file() or not klines:
        return 0
    current_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    days = [row["day"] for row in klines]
    day_to_idx = {row["day"]: idx for idx, row in enumerate(klines)}
    updated = 0
    with ledger.transaction() as db:
        pending = db.execute(
            "SELECT id, base_day, base_price, base_adjusted_price, horizon_days, direction "
            "FROM ai_forecast WHERE symbol=? AND hit IS NULL",
            (symbol,),
        ).fetchall()
        for row in pending:
            idx = day_to_idx.get(row["base_day"])
            if idx is None:
                continue
            target_idx = idx + row["horizon_days"]
            if target_idx >= len(days):
                continue
            target_row = klines[target_idx]
            if not _is_session_closed(target_row["day"], current_now):
                continue
            actual_price = float(target_row["close"])
            actual_adj = float(target_row["adjusted_close"])
            base_adj = (
                float(row["base_adjusted_price"])
                if row["base_adjusted_price"] is not None
                else float(klines[idx]["adjusted_close"])
            )
            if base_adj <= 0 or actual_adj <= 0:
                continue
            actual_return = actual_adj / base_adj - 1.0
            direction = row["direction"]
            if direction == "bullish":
                hit = 1 if actual_return > 0 else 0
            elif direction == "bearish":
                hit = 1 if actual_return < 0 else 0
            else:
                hit = 1 if abs(actual_return) < 0.015 else 0
            db.execute(
                "UPDATE ai_forecast SET target_day=?, actual_price=?, actual_return=?, hit=? WHERE id=?",
                (target_row["day"], actual_price, round(actual_return, 4), hit, row["id"]),
            )
            updated += 1
    return updated


def list_forecasts(ledger, *, symbol: str | None = None, limit: int = 50) -> dict:
    if not ledger.path.is_file():
        return {"forecasts": [], "stats": {"total": 0, "evaluated": 0, "hits": 0, "hit_rate": None}}
    if symbol:
        rows = ledger.rows(
            "SELECT * FROM ai_forecast WHERE symbol=? ORDER BY id DESC LIMIT ?",
            (symbol, limit),
        )
        stat_rows = ledger.rows(
            "SELECT COUNT(*) AS total, SUM(CASE WHEN hit IS NOT NULL THEN 1 ELSE 0 END) AS evaluated, "
            "SUM(CASE WHEN hit=1 THEN 1 ELSE 0 END) AS hits FROM ai_forecast WHERE symbol=?",
            (symbol,),
        )
    else:
        rows = ledger.rows(
            "SELECT * FROM ai_forecast ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        stat_rows = ledger.rows(
            "SELECT COUNT(*) AS total, SUM(CASE WHEN hit IS NOT NULL THEN 1 ELSE 0 END) AS evaluated, "
            "SUM(CASE WHEN hit=1 THEN 1 ELSE 0 END) AS hits FROM ai_forecast"
        )
    st = stat_rows[0] if stat_rows else {"total": 0, "evaluated": 0, "hits": 0}
    evaluated = st["evaluated"] or 0
    hits = st["hits"] or 0
    return {
        "forecasts": rows,
        "stats": {
            "total": st["total"] or 0,
            "evaluated": evaluated,
            "hits": hits,
            "hit_rate": round(hits / evaluated, 4) if evaluated > 0 else None,
        },
    }
