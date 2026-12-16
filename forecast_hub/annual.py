"""年度选模档案。按基准日所属年锁定，同一年度内不按后续成绩重选。"""
import json
from pathlib import Path

from .audit import digest, signature
from .predictor import HORIZONS
from .selection import SELECTOR, fixed_holdout, train_task


def profile(spec, year, data, tasks):
    """只记录截止上年末的输入摘要；年度内数据供应商修订不触发重新择优。"""
    inputs = {}
    for key, series in data.items():
        past = [r for r in series if r["day"] < f"{year}-01-01"]
        if past:
            inputs[key] = {"end": past[-1]["day"], "n": len(past), "hash": digest(past)}
    return dict(year=year, version=SELECTOR, signature=policy_id(spec),
                snapshot=digest(inputs), tasks=tasks, checksum=digest(tasks))


def policy_id(spec):
    return digest([
        signature([spec]),
        Path(__file__).with_name("selection.py").read_text(),
        Path(__file__).with_name("regime.py").read_text(),
    ])


def annual_plans(targets, data, path):
    archive = json.loads(path.read_text()) if path.exists() else {}
    current = {}
    changed = False
    for spec in targets:
        symbol = spec.symbol
        year = int(data[symbol][-1]["day"][:4])
        key = f"{symbol}:{year}"
        entry = archive.get(key)
        if entry is None:
            tasks = {}
            for h in HORIZONS:
                plan, _ = train_task(spec, data, h, year)
                plan["holdout"] = fixed_holdout(spec, data, h, year)
                tasks[str(h)] = plan
            entry = archive[key] = profile(spec, year, data, tasks)
            changed = True
        tasks = entry["tasks"]
        if (entry["signature"] != policy_id(spec) or entry["checksum"] != digest(tasks)
                or entry["version"] != SELECTOR or entry["year"] != year
                or set(tasks) != {str(h) for h in HORIZONS}
                or any(p["year"] != year or p["version"] != SELECTOR for p in tasks.values())):
            raise ValueError(f"{key} 年度选模版本或校验不匹配，请核对历史快照和选模代码")
        current[symbol] = tasks
    if changed:
        export_archive(archive, path)
    return current


def export_archive(archive, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(archive, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)
