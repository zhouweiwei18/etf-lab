"""按标的、周期独立的年度选模。测试年锁定选择，底层专家逐日因果重训。"""
from collections import Counter
from statistics import mean

from .evaluation import CALIBRATED, FREQUENCY, MODEL_VERSION, evaluate, nonoverlap, score
from .predictor import predict_series

SELECTOR = "adaptive-v1"
START = "2022-01-01"
MIN_VALIDATION = 120


def candidates(spec):
    regional = ("us-vix-v1" if spec.market == "US" else
                "gold-lead-v1" if spec.ext_lead_symbol == "MACRO.GOLD" else "cn-volume-v1")
    return MODEL_VERSION, FREQUENCY, CALIBRATED, regional


def choose(rows, names, year):
    """内层验证只能读年初前已兑现的标签。平手按候选顺序，优先保留正式模型。"""
    cutoff = f"{year}-01-01"
    valid = [r for r in rows if START <= r["day"] < r["target"] < cutoff]
    hits = {name: sum((r["p"][name] >= .5) == r["y"] for r in valid) for name in names}
    ready = len(valid) >= MIN_VALIDATION
    return dict(year=year, model=max(names, key=hits.get) if ready else MODEL_VERSION,
                ready=ready, n=len(valid), hits=hits,
                last_target=valid[-1]["target"] if valid else None)


def metrics(rows):
    result = {"n": len(rows)}
    for key in (MODEL_VERSION, SELECTOR, FREQUENCY, "always-up"):
        values = score(rows, key)
        result[key] = {k: values[k] for k in ("accuracy", "balanced", "brier")}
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
            probs[SELECTOR] = r["p"][choice["model"]]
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
    indices = [i for i in range(300, len(rows)-horizon) if rows[i]["day"] >= START]
    forecasts = predict_series(spec, rows, past, horizon, indices) if indices else []
    samples = [dict(day=p["day"], target=p["target_day"], y=p["actual_up"], tier=p["tier"],
                    p={MODEL_VERSION: p["up_probability"], **p["comparisons"]}) for p in forecasts]
    return walk_forward(spec, samples, year)


def shadow(plan, latest):
    """只有年度外层测试通过才允许并行冻结，永不覆盖正式模型。"""
    if not plan.get("eligible") or plan.get("version") != SELECTOR or plan["year"] != int(latest["day"][:4]):
        return {}
    name = plan["model"]
    prob = latest["up_probability"] if name == MODEL_VERSION else latest["comparisons"][name]
    return {SELECTOR: prob}


def summarize(plans):
    """与原实验保持一致，按标的、周期和年份等权，同时给出实际记录数。"""
    folds = [f for plan in plans for f in plan["folds"]]
    if not folds:
        return {}
    def aggregate(items):
        return {key: {k: mean(values) if (values := [t[key][k] for t in items if t[key][k] is not None]) else None
                      for k in ("accuracy", "balanced", "brier")}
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
    split = f"{year-2}-01-01"
    cutoff = sum(r["day"] < split for r in rows) - 1
    if cutoff < 300 + horizon:
        return None
    bundle = build_feature_matrix(spec, rows, past)
    fits = bundle["_fits"] = {}
    for i in range(max(300, cutoff-179), cutoff, 2):
        if i+horizon <= cutoff:
            predict_at_index(bundle, i, horizon)
    history = _daily_history(list(fits), fits, bundle["closes"], horizon)
    del bundle["_fits"]
    samples = []
    for i in range(cutoff+1, len(rows)-horizon):
        pred = predict_at_index(bundle, i, horizon, history, fit_through=cutoff)
        if not pred:
            continue
        p = pred["up_probability"]
        probs = comparisons(spec, bundle, i, horizon, p, fit_through=cutoff)
        samples.append(dict(day=rows[i]["day"], target=rows[i+horizon]["day"],
                            y=int(rows[i+horizon]["adjusted_close"] > rows[i]["adjusted_close"]),
                            p={MODEL_VERSION: p, **probs}))
    choice = choose(samples, candidates(spec), year-1)
    test = [r for r in samples if r["day"] >= f"{year-1}-01-01"]
    if not choice["ready"] or not test:
        return None
    for r in test:
        r["p"][SELECTOR] = r["p"][choice["model"]]
    return dict(train_end=rows[cutoff]["day"], validation=choice, first=test[0]["day"],
                last=test[-1]["day"], test=metrics(test))
