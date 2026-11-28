"""Turn Locust's <prefix>_stats.csv files into one table: p50/p95 and error rate per metric and user level.
Usage: python loadtest/summarize.py results/before_u10 results/before_u50 ..."""

import csv
import json
import os
import sys
from pathlib import Path

KEYS = ["first_content", "first_content [new]", "answer", "answer [new]", "first_event",
        "/api/ask/stream", "/api/ask/stream [new]", "/api/forms/[id]", "/api/cases/[id]/form", "/api/cases/[id]/pdf", "Aggregated"]


def load(prefix: str) -> dict:
    root_path = os.path.realpath(os.getcwd())
    
    stats_file = Path(f"{prefix}_stats.csv").resolve()
    stats_path = str(stats_file)
    if not stats_path.startswith(root_path + os.sep) and stats_path != root_path:
        raise ValueError("Invalid path")
    rows = {r["Name"]: r for r in csv.DictReader(stats_file.read_text("utf-8").splitlines())}
    
    out = {}
    for k in KEYS:
        r = rows.get(k)
        if not r or int(r["Request Count"]) == 0:
            continue
        n, f = int(r["Request Count"]), int(r["Failure Count"])
        out[k] = {"n": n, "fail": f, "err_pct": round(100 * f / n, 2),
                  "p50_ms": float(r["50%"] or 0), "p95_ms": float(r["95%"] or 0), "max_ms": float(r["Max Response Time"])}
    fails = []
    try:
        fail_file = Path(f"{prefix}_failures.csv").resolve()
        fail_path = str(fail_file)
        if not fail_path.startswith(root_path + os.sep) and fail_path != root_path:
            raise ValueError("Invalid path")
        fails = [(r["Name"], r["Error"][:90], r["Occurrences"])
                 for r in csv.DictReader(fail_file.read_text("utf-8").splitlines())]
    except FileNotFoundError:
        pass
    return {"metrics": out, "failures": fails}


if __name__ == "__main__":
    allres = {}
    for prefix in sys.argv[1:]:
        res = allres[prefix] = load(prefix)
        print(f"\n== {prefix}")
        for k, m in res["metrics"].items():
            print(f"  {k:24s} n={m['n']:5d} err={m['err_pct']:5.1f}%  p50={m['p50_ms']/1000:6.2f}s  "
                  f"p95={m['p95_ms']/1000:6.2f}s  max={m['max_ms']/1000:6.2f}s")
        for f in res["failures"]:
            print("  FAIL", *f)
    
    summary_path = os.path.realpath("summary.json" if len(sys.argv) < 2 else sys.argv[1] + "_summary.json")
    root_path = os.path.realpath(os.getcwd())
    if not summary_path.startswith(root_path + os.sep) and summary_path != root_path:
        raise ValueError("Invalid path")
    
    with open(summary_path, "w") as f:
        json.dump(allres, f, indent=1)
