"""固定自选池输入快照并重放，保留原 14 标的研究命令。"""
from concurrent.futures import ProcessPoolExecutor
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forecast_hub.audit import digest, manifest
from forecast_hub.backtest import evaluate_symbol_horizon
from forecast_hub.market_data import fetch_watchlist_and_context, load_watchlist_specs
from forecast_hub.predictor import HORIZONS
from forecast_hub.tracker import load_or_update_blind_audit, DEFAULT_AUDIT_PATH


def init(path):
    global DATA
    DATA = json.loads(path.read_text())


def run(job):
    spec, h = job
    result = evaluate_symbol_horizon(spec, DATA, h, step=2)
    print(spec.symbol, h, result["eval_count"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path, help="使用已有输入快照离线复验")
    parser.add_argument("--output", type=Path, default=ROOT / "data/watchlist_audit")
    parser.add_argument("--update-summary", action="store_true")
    args = parser.parse_args()
    if args.snapshot:
        targets = load_watchlist_specs()
        data = json.loads(args.snapshot.read_text())
    else:
        targets, data = fetch_watchlist_and_context()
    meta = manifest(targets, data)
    folder = args.output / digest(meta)
    folder.mkdir(parents=True, exist_ok=True)
    snapshot = folder / "inputs.json"
    snapshot.write_text(json.dumps(data, allow_nan=False))
    jobs = [(s, h) for s in targets for h in HORIZONS]
    with ProcessPoolExecutor(max_workers=min(6, os.cpu_count() or 1), initializer=init, initargs=(snapshot,)) as pool:
        results = list(pool.map(run, jobs))
    raw = folder / "results.json"
    raw.write_text(json.dumps(dict(manifest=meta, results=results), allow_nan=False))
    summary = folder / "summary.json"
    load_or_update_blind_audit(targets, data, audit_path=summary, raw_backtest_path=raw)
    if args.update_summary:
        DEFAULT_AUDIT_PATH.write_bytes(summary.read_bytes())
    print(folder)


if __name__ == "__main__":
    main()
