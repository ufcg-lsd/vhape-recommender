#!/usr/bin/env python3
"""Sum of the recommendations of all active workloads over time, for plot_cluster.R.

Reference and VHAPE, CPU in millicores and memory in MiB, target, lower and upper. Each side uses its own
publication times and every value it published (raw), sampled every 60 s from 0 to 48 h. A workload counts at an
instant if any of its pods had a metrics sample in the previous 120 s. Differences in the one-to-one comparison
are only counted in the message.

Usage: extract_cluster_total.py <run_dir_suite1> <run_dir_suite2> <workload_list_suite2> <out.csv> [workload_list_suite1]
"""
import bisect
import csv
import os
import runpy
import sys

BUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_sequences.py")
FIELDS = (("target", 0, 1), ("lower", 2, 3), ("upper", 4, 5))  # (name, CPU index, memory index)
GRID = list(range(0, 172801, 60))  # one instant per minute, 0 to 48 h

run_suite1, run_suite2, list_suite2, out_file = sys.argv[1:5]
list_suite1 = sys.argv[5] if len(sys.argv) > 5 else None
rows = []

for suite, run_dir, workload_list in (("1", run_suite1, list_suite1), ("2", run_suite2, list_suite2)):
    sys.argv = ["build_sequences.py", run_dir] + ([workload_list] if workload_list else [])
    build = runpy.run_path(BUILD)
    sequences, pairs = build["sequences"], build["pairs"]
    to_seconds, t0 = build["to_seconds"], build["t0"]

    # (namespace, deployment) -> minutes (since t0) with at least one metrics sample of its pods
    active_minutes = {}
    with open(f"{run_dir}/collection/metrics.csv") as metrics:
        for row in csv.DictReader(metrics):
            deployment = row["pod"].rsplit("-", 2)[0]
            minute = int((to_seconds(row["timestamp"]) - t0) // 60)
            active_minutes.setdefault((row["namespace"], deployment), set()).add(minute)

    totals = {(side, resource, field): [0.0] * len(GRID)
              for side in ("Reference", "VHAPE") for resource in ("cpu", "memory") for field, _, _ in FIELDS}
    differences = 0

    for key_a, key_b in pairs:
        seq_a, seq_b = sequences[key_a], sequences[key_b]
        differences += sum(a != b for (_, a), (_, b) in zip(seq_a, seq_b))
        minutes = active_minutes.get((key_a[0], key_a[1]), set())

        for side, sequence in (("Reference", seq_a), ("VHAPE", seq_b)):
            times = [elapsed for elapsed, _ in sequence]
            for i, instant in enumerate(GRID):
                minute = instant // 60
                if not (minute in minutes or minute - 1 in minutes or minute - 2 in minutes):
                    continue  # workload not active in the previous 120 s
                last = bisect.bisect_right(times, instant)  # recommendations published up to this instant
                if last == 0:
                    continue
                values = sequence[last - 1][1]
                for field, cpu_index, memory_index in FIELDS:
                    totals[(side, "cpu", field)][i] += float(values[cpu_index]) * 1000
                    totals[(side, "memory", field)][i] += float(values[memory_index]) / 2**20

    for (side, resource, field), series in totals.items():
        for instant, total in zip(GRID, series):
            rows.append((suite, side, instant, resource, round(total, 3), field))

    print(f"suite {suite}: {len(pairs)} workloads, {differences} different recommendations", file=sys.stderr)

with open(out_file, "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["suite", "side", "elapsed", "resource", "value", "field"])
    writer.writerows(rows)
