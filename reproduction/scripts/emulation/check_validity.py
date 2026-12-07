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

MAX_GAP_S = {"metrics": 2.0, "vpa": 2.0, "hpa": 5.0}
MIN_HOURS = float(os.environ.get("MIN_HOURS", 3))
COMPONENTS = ("vpa-recommender", "vhape-recommender", "tiny-recommender",  # "vpa-recommender" also matches vpa-recommender-b
              "metrics-server", "kube-controller-manager", "prometheus-k8s")


def to_seconds(timestamp):
    """ISO timestamp (UTC, any precision) -> epoch seconds."""
    timestamp = re.sub(r"(\.\d{6})\d+", r"\1", timestamp.strip().replace("Z", "+00:00"))
    return datetime.fromisoformat(timestamp).timestamp()


def main():
    out = sys.argv[1].rstrip("/")
    t0 = to_seconds(open(f"{out}/emulation-start.txt").read())
    reasons, info = [], []

    # restarts
    pods = json.load(open(f"{out}/logs/pods-end.json"))["items"]
    component_pods = [pod for pod in pods if any(name in pod["metadata"]["name"] for name in COMPONENTS)]
    for pod in component_pods:
        for container in pod.get("status", {}).get("containerStatuses", []):
            if container.get("restartCount", 0) > 0:
                reasons.append(f"restart: {pod['metadata']['name']}/{container['name']} = {container['restartCount']}")
    info.append(f"component pods checked: {len(component_pods)}")

    # collector errors and gaps
    queries = list(csv.DictReader(open(f"{out}/collection/queries.csv")))
    errors = sum(1 for row in queries if row["error"].strip())
    if errors:
        reasons.append(f"collector with {errors} errors")
    for source, limit in MAX_GAP_S.items():
        starts = sorted(to_seconds(row["query_start"]) for row in queries if row["source"] == source)
        gaps = [later - earlier for earlier, later in zip(starts, starts[1:])]
        largest = max(gaps) if gaps else float("inf")
        above = sum(1 for gap in gaps if gap > limit)
        info.append(f"collector {source}: {len(starts)} queries, largest gap {largest:.1f} s (limit {limit:g}), above {above}")
        if above:
            reasons.append(f"collector {source}: {above} gaps > {limit:g} s (largest {largest:.1f} s)")

    # continuous recommender logs: one "Recommender Run" line per cycle
    for log_file in sorted(glob.glob(f"{out}/logs/*-continuous.log")):
        name = os.path.basename(log_file)
        cycles = sorted({to_seconds(line.split()[0]) for line in open(log_file)
                         if "Recommender Run" in line and line[:4].isdigit()})
        after_t0 = [cycle for cycle in cycles if cycle > t0]
        largest = max((later - earlier for earlier, later in zip(after_t0, after_t0[1:])), default=float("inf"))
        info.append(f"recommender {name}: {len(after_t0)} cycles after t0, largest gap {largest:.1f} s")
        if largest > 90:
            reasons.append(f"log {name} with a {largest:.0f} s hole")
    if not glob.glob(f"{out}/logs/*-continuous.log"):
        reasons.append("no continuous recommender log")
    for reconnections in sorted(glob.glob(f"{out}/logs/reconnections-*.txt")):
        info.append(f"reconnections {os.path.basename(reconnections)}: {sum(1 for _ in open(reconnections))}")

    # Klue target CSV coverage (2nd column = epoch seconds)

    klue_dir = open(f"{out}/klue-dir.txt").read().strip()
    target_csv = glob.glob(f"{klue_dir}/*target.csv")
    if not target_csv:
        reasons.append("no Klue target CSV")
    else:
        last = 0.0
        with open(target_csv[0]) as f:
            next(f)
            for line in f:
                last = max(last, float(line.split(",", 2)[1]))
        hours = (last - t0) / 3600
        info.append(f"Klue target up to {hours:.2f} h since t0")
        if hours < MIN_HOURS:
            reasons.append(f"Klue target covers only {hours:.2f} h")

    # clock offset (chrony) at start and end

    for name in ("vm-start.txt", "vm-end.txt"):
        match = re.search(r"System time\s*:\s*([\d.]+) seconds", open(f"{out}/{name}").read())
        offset = float(match[1]) if match else None
        info.append(f"chrony {name}: {offset}")
        if offset is None or offset > 0.1:
            reasons.append(f"clock in {name}: {offset}")

    verdict = "INVALID" if reasons else "VALID"
    report = "\n".join([verdict] + [f"reason: {reason}" for reason in reasons] + info) + "\n"
    open(f"{out}/validity.txt", "w").write(report)
    print(report, end="")


if __name__ == "__main__":
    main()
