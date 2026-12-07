#!/usr/bin/env python3
"""Recommendation series of one workload per suite, for plot_workloads.R.

In each suite, the chosen workload is the one whose reference changed its target the most. Each side keeps every
recommendation it published (raw values; CPU in millicores, memory in MiB; target, lower and upper). Differences
in the one-to-one comparison are only counted in the message.

Usage: extract_workload_series.py <run_dir_suite1> <run_dir_suite2> <workload_list_suite2> <out.csv>
"""
import csv
import os
import runpy
import sys

BUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_sequences.py")
FIELDS = (("target", 0, 1), ("lower", 2, 3), ("upper", 4, 5))  # (name, CPU index, memory index)

run_suite1, run_suite2, list_suite2, out_file = sys.argv[1:5]
rows = []

for suite, run_dir, workload_list in (("1", run_suite1, None), ("2", run_suite2, list_suite2)):
    sys.argv = ["build_sequences.py", run_dir] + ([workload_list] if workload_list else [])
    build = runpy.run_path(BUILD)
    sequences, pairs = build["sequences"], build["pairs"]

    def target_changes(key):
        targets = [values[:2] for _, values in sequences[key]]
        return sum(previous != current for previous, current in zip(targets, targets[1:]))

    key_a, key_b = max(pairs, key=lambda pair: target_changes(pair[0]))
    differences = sum(a != b for (_, a), (_, b) in zip(sequences[key_a], sequences[key_b]))

    for side, key in (("Reference", key_a), ("VHAPE", key_b)):
        for elapsed, values in sequences[key]:
            for field, cpu_index, memory_index in FIELDS:
                rows.append((suite, side, round(elapsed, 1), "cpu", float(values[cpu_index]) * 1000, field))
                rows.append((suite, side, round(elapsed, 1), "memory", float(values[memory_index]) / 2**20, field))

    print(f"suite {suite}: {len(sequences[key_a])} recommendations, {target_changes(key_a)} target changes, "
          f"{differences} different", file=sys.stderr)

with open(out_file, "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["suite", "side", "elapsed", "resource", "value", "field"])
    writer.writerows(rows)
