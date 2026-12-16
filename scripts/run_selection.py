"""基于固定输入快照逐交易日训练及选模，不写正式预测台账。"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forecast_hub.annual import profile, export_archive
from forecast_hub.market_data import load_watchlist_specs
from forecast_hub.predictor import HORIZONS
from forecast_hub.selection import train_task, summarize, fixed_holdout


def init(snapshot):
    global DATA
    DATA = json.loads(snapshot.read_text())


def run(job):
    spec, h, year = job
    plan, paired = train_task(spec, DATA, h, year)
    plan["holdout"] = fixed_holdout(spec, DATA, h, year)
    print(spec.symbol, h, plan["model"], len(paired), flush=True)
    return spec.symbol, h, plan, paired


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--year", type=int, required=True, help="应用年，所有研究行情严格早于该年")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    targets = load_watchlist_specs()
    jobs = [(s, h, args.year) for s in targets for h in HORIZONS]
    with ProcessPoolExecutor(max_workers=min(os.cpu_count() or 1, 6), initializer=init, initargs=(args.snapshot,)) as pool:
        results = list(pool.map(run, jobs))
    args.output.mkdir(parents=True, exist_ok=True)
    plans = {}
    for symbol, h, plan, pairs in results:
        plans.setdefault(symbol, {})[str(h)] = plan
        (args.output / f"{symbol}-{h}.json").write_text(json.dumps(pairs, allow_nan=False))
    inputs = json.loads(args.snapshot.read_text())
    archive = {f"{s.symbol}:{args.year}": profile(s, args.year, inputs, plans[s.symbol]) for s in targets}
    export_archive(archive, args.output / "annual_selection.json")
    summary = summarize([p for _, _, p, _ in results])
    summary["horizons"] = {str(h): summarize([p for _, k, p, _ in results if k == h]) for h in HORIZONS}
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
    (args.output / "plans.json").write_text(json.dumps(plans, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
