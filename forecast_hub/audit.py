"""固定审计快照，不把历史回放当成实时预测。"""
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess

import numpy as np


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def signature(targets):
    return digest(dict(specs=[asdict(s) for s in targets], step=2,
                       sources={file: sha256(Path(__file__).with_name(file).read_bytes()).hexdigest()
                                for file in ("predictor.py", "market_data.py", "backtest.py", "evaluation.py", "regime.py", "v2.py")}))


def manifest(targets, data):
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                            cwd=Path(__file__).parent).stdout.strip()
    return dict(signature=signature(targets), git_base=commit, python=platform.python_version(),
                numpy=np.__version__, step=2,
                inputs={k: dict(n=len(v), end=v[-1]["day"], sha256=digest(v)) for k, v in data.items() if v})


def compatible(meta, targets, data):
    if meta.get("signature") != signature(targets) or not meta.get("inputs"):
        return False
    for key, src in meta["inputs"].items():
        rows = data.get(key, [])
        if len(rows) < src["n"] or digest(rows[:src["n"]]) != src["sha256"]:
            return False
    return True
