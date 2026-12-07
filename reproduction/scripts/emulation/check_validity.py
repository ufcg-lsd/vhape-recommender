#!/usr/bin/env python3
"""Validity check of a stopped run (criteria fixed before running).

- 0 restarts of the recommenders, metrics-server, kube-controller-manager and Prometheus (logs/pods-end.json).
- collector without errors; largest gap between queries <= 2 s (metrics-server, VPA) and <= 5 s (HPA).
- continuous recommender logs without holes: no gap > 90 s between cycles after t0; reconnections are reported.
- Klue target CSV covering >= MIN_HOURS (default 3) since t0.
- clock: |chrony offset| < 0.1 s at start and end.
Writes <out_dir>/validity.txt (VALID or INVALID + reasons + numbers) and prints it.
Usage: check_validity.py <out_dir>
"""
import csv
import glob
import json
import os
import re
import sys
from datetime import datetime

GAP = {"metrics": 2.0, "vpa": 2.0, "hpa": 5.0}
MIN_HOURS = float(os.environ.get("MIN_HOURS", 3))
COMPONENTS = ("vpa-recommender", "vhape-recommender", "tiny-recommender",  # "vpa-recommender" also matches vpa-recommender-b
              "metrics-server", "kube-controller-manager", "prometheus-k8s")


def t(s):
    s = s.strip().replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    return datetime.fromisoformat(s).timestamp()


def main():
    out = sys.argv[1].rstrip("/")
    t0 = t(open(f"{out}/emulation-start.txt").read())
    reasons, info = [], []

    pods = json.load(open(f"{out}/logs/pods-end.json"))["items"]
    for p in pods:
        n = p["metadata"]["name"]
        if any(c in n for c in COMPONENTS):
            for c in p.get("status", {}).get("containerStatuses", []):
                if c.get("restartCount", 0) > 0:
                    reasons.append(f"restart: {n}/{c['name']} = {c['restartCount']}")
    info.append(f"component pods checked: {sum(1 for p in pods if any(c in p['metadata']['name'] for c in COMPONENTS))}")

    queries = list(csv.DictReader(open(f"{out}/collection/queries.csv")))
    errors = sum(1 for r in queries if r["error"].strip())
    if errors:
        reasons.append(f"collector with {errors} errors")
    for src, lim in GAP.items():
        starts = sorted(t(r["query_start"]) for r in queries if r["source"] == src)
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        g = max(gaps) if gaps else float("inf")
        above = sum(1 for x in gaps if x > lim)
        info.append(f"collector {src}: {len(starts)} queries, largest gap {g:.1f} s (limit {lim:g}), above {above}")
        if above:
            reasons.append(f"collector {src}: {above} gaps > {lim:g} s (largest {g:.1f} s)")

    for rec_log in sorted(glob.glob(f"{out}/logs/*-continuous.log")):
        name = os.path.basename(rec_log)
        runs = sorted({t(l.split()[0]) for l in open(rec_log)
                       if "Recommender Run" in l and l[:4].isdigit()})
        after = [x for x in runs if x > t0]
        gmax = max((b - a for a, b in zip(after, after[1:])), default=float("inf"))
        info.append(f"recommender {name}: {len(after)} cycles after t0, largest gap {gmax:.1f} s")
        if gmax > 90:
            reasons.append(f"log {name} with a {gmax:.0f} s hole")
    if not glob.glob(f"{out}/logs/*-continuous.log"):
        reasons.append("no continuous recommender log")
    for rec in sorted(glob.glob(f"{out}/logs/reconnections-*.txt")):
        info.append(f"reconnections {os.path.basename(rec)}: {sum(1 for _ in open(rec))}")

    kdir = open(f"{out}/klue-dir.txt").read().strip()
    target = glob.glob(f"{kdir}/*target.csv")
    if not target:
        reasons.append("no Klue target CSV")
    else:
        last = 0.0
        with open(target[0]) as f:
            next(f)
            for line in f:
                last = max(last, float(line.split(",", 2)[1]))
        cov = (last - t0) / 3600
        info.append(f"Klue target up to {cov:.2f} h since t0")
        if cov < MIN_HOURS:
            reasons.append(f"Klue target covers only {cov:.2f} h")

    for name in ("vm-start.txt", "vm-end.txt"):
        m = re.search(r"System time\s*:\s*([\d.]+) seconds", open(f"{out}/{name}").read())
        off = float(m[1]) if m else None
        info.append(f"chrony {name}: {off}")
        if off is None or off > 0.1:
            reasons.append(f"clock in {name}: {off}")

    res = "INVALID" if reasons else "VALID"
    txt = "\n".join([res] + [f"reason: {r}" for r in reasons] + info) + "\n"
    open(f"{out}/validity.txt", "w").write(txt)
    print(txt, end="")


if __name__ == "__main__":
    main()
