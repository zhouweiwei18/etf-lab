"""按标的、周期独立的下跌感知年度软集成 (v0.9.0)。测试年锁定权重，底层专家逐日因果重训。"""
from collections import Counter
import math
from statistics import mean

from .evaluation import FREQUENCY, MODEL_VERSION, evaluate, nonoverlap, score
from .predictor import predict_series
from .regime import V2_CANDIDATES

SELECTOR = "adaptive-v2"
START = "2022-01-01"
MIN_VALIDATION = 120
METRIC_KEYS = ("accuracy", "balanced", "downside_recall", "bearish", "brier")


def candidates(spec):
    return (MODEL_VERSION, *V2_CANDIDATES)


def combine(probs, weights):
    total = sum(float(w) for w in weights.values() if w > 0)
    if total <= 0:
        return float(probs[MODEL_VERSION])
    return sum(float(w) * float(probs[k]) for k, w in weights.items() if w > 0) / total


def choose(rows, names, year):
    """内层验证只能读年初前已兑现的标签，按准确率、平衡准确率与 Brier 效用平滑加权。"""
    cutoff = f"{year}-01-01"
    valid = [r for r in rows if START <= r["day"] < r["target"] < cutoff]
    hits = {name: sum((r["p"][name] >= .5) == r["y"] for r in valid) for name in names}
    ready = len(valid) >= MIN_VALIDATION
    if not ready:
        weights = {n: (1.0 if n == MODEL_VERSION else 0.0) for n in names}
        return dict(year=year, model=MODEL_VERSION, weights=weights, ready=False, n=len(valid),
                    hits=hits, scores={n: 0.0 for n in names},
                    last_target=valid[-1]["target"] if valid else None)

    utility = {}
    for name in names:
        m = score(valid, name)
        bal = m["balanced"] if m["balanced"] is not None else 0.5
        utility[name] = 0.40 * m["accuracy"] + 0.40 * bal - 1.20 * m["brier"]

    model = max(names, key=utility.get)
    mx = max(utility.values())
    if mx - min(utility.values()) < 1e-12:
        weights = {n: (1.0 if n == MODEL_VERSION else 0.0) for n in names}
    else:
        exps = {n: math.exp(12.0 * (utility[n] - mx)) for n in names}
        total = sum(exps.values())
        weights = {n: round(exps[n] / total, 6) for n in names}

    return dict(year=year, model=model, weights=weights, ready=True, n=len(valid),
                hits=hits, scores={k: round(v, 6) for k, v in utility.items()},
                last_target=valid[-1]["target"] if valid else None)


def metrics(rows):
    result = {"n": len(rows)}
    for key in (MODEL_VERSION, SELECTOR, FREQUENCY, "always-up"):
        values = score(rows, key)
        result[key] = {k: values.get(k) for k in METRIC_KEYS}
    return result


def walk_forward(spec, rows, year):
    """外层按预测年分组。内层逐日训练后的预测组成验证集，测试标签只用于事后评分。"""
    names = candidates(spec)
    prior = [r for r in rows if START <= r["day"] < r["target"] < f"{year}-01-01"]
    plan = choose(prior, names, year)
    folds, paired = [], []
    for test_year in range(int(START[:4]) + 1, year):
        choice = choose(prior, names, test_year)
        if not choice["ready"]:
            continue
        test = []
        for r in prior:
            if int(r["day"][:4]) != test_year:
                continue
            probs = {k: r["p"][k] for k in (MODEL_VERSION, FREQUENCY, "always-up")}
            probs[SELECTOR] = combine(r["p"], choice["weights"])
            test.append(dict(r, p=probs, model=choice["model"]))
        if test:
            folds.append(dict(validation=choice, first=test[0]["day"], last=test[-1]["day"],
                              test=metrics(test)))
            paired.extend(test)
    plan.update(version=SELECTOR, folds=folds, eligible=False)
    if paired:
        # 复用正式多重比较、分块误差下界及强信号同日对照门槛。
        gate = evaluate(paired)[SELECTOR]
        separate = nonoverlap(paired)
        plan.update(test=metrics(paired), nonoverlap=metrics(separate), lower=gate["lower"],
                    eligible=bool(gate["eligible"] and len(folds) >= 3 and plan["ready"]))
    return plan, paired


def train_task(spec, data, horizon, year):
    # 物理裁剪所有输入序列，年度计划不读取应用年行情。
    past = {k: [r for r in series if r["day"] < f"{year}-01-01"] for k, series in data.items()}
    rows = past[spec.symbol]
    indices = [i for i in range(300, len(rows) - horizon) if rows[i]["day"] >= START]
    forecasts = predict_series(spec, rows, past, horizon, indices) if indices else []
    samples = [dict(day=p["day"], target=p["target_day"], y=p["actual_up"], tier=p["tier"],
                    p={MODEL_VERSION: p["up_probability"], **p["comparisons"]}) for p in forecasts]
    return walk_forward(spec, samples, year)


def shadow(plan, latest):
    """只有年度外层测试通过才允许并行冻结，永不覆盖正式模型。"""
    if not plan.get("eligible") or plan.get("version") != SELECTOR or plan["year"] != int(latest["day"][:4]):
        return {}
    probs = {MODEL_VERSION: latest["up_probability"], **latest["comparisons"]}
    if "weights" in plan:
        return {SELECTOR: combine(probs, plan["weights"])}
    return {SELECTOR: probs[plan["model"]]}


def summarize(plans):
    """与原实验保持一致，按标的、周期和年份等权，同时给出实际记录数。"""
    folds = [f for plan in plans for f in plan["folds"]]
    if not folds:
        return {}
    def aggregate(items):
        return {key: {k: mean(values) if (values := [t[key][k] for t in items if t[key].get(k) is not None]) else None
                      for k in METRIC_KEYS}
                for key in (MODEL_VERSION, SELECTOR, FREQUENCY, "always-up")}
    controls = [p["holdout"]["test"] for p in plans if p.get("holdout")]
    return dict(n=sum(f["test"]["n"] for f in folds), folds=len(folds),
                holdout_n=sum(c["n"] for c in controls), holdout=aggregate(controls),
                selected=dict(Counter(f["validation"]["model"] for f in folds)),
                test=aggregate([f["test"] for f in folds]),
                nonoverlap=aggregate([p["nonoverlap"] for p in plans if p.get("nonoverlap")]))


def fixed_holdout(spec, data, horizon, year):
    """额外压力测试。训练、校准和条件频率全部冻结两个自然年，最后一年只评分。"""
    from .evaluation import comparisons
    from .predictor import build_feature_matrix, predict_at_index, _daily_history

    past = {k: [r for r in series if r["day"] < f"{year}-01-01"] for k, series in data.items()}
    rows = past[spec.symbol]
    split = f"{year - 2}-01-01"
    cutoff = sum(r["day"] < split for r in rows) - 1
    if cutoff < 300 + horizon:
        return None
    bundle = build_feature_matrix(spec, rows, past)
    fits = bundle["_fits"] = {}
    for i in range(max(300, cutoff - 179), cutoff, 2):
        if i + horizon <= cutoff:
            predict_at_index(bundle, i, horizon)
    history = _daily_history(list(fits), fits, bundle["closes"], horizon)
    del bundle["_fits"]
    samples = []
    for i in range(cutoff + 1, len(rows) - horizon):
        pred = predict_at_index(bundle, i, horizon, history, fit_through=cutoff)
        if not pred:
            continue
        p = pred["up_probability"]
        probs = comparisons(spec, bundle, i, horizon, p, fit_through=cutoff)
        samples.append(dict(day=rows[i]["day"], target=rows[i + horizon]["day"],
                            y=int(rows[i + horizon]["adjusted_close"] > rows[i]["adjusted_close"]),
                            p={MODEL_VERSION: p, **probs}))
    choice = choose(samples, candidates(spec), year - 1)
    test = [r for r in samples if r["day"] >= f"{year - 1}-01-01"]
    if not choice["ready"] or not test:
        return None
    for r in test:
        r["p"][SELECTOR] = combine(r["p"], choice["weights"])
    return dict(train_end=rows[cutoff]["day"], validation=choice, first=test[0]["day"],
                last=test[-1]["day"], test=metrics(test))
