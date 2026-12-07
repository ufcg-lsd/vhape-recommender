#!/usr/bin/env python3
"""Builds the recommendation sequences of both recommenders of a run.

For each pair (A = <deployment>, B = <deployment>--b, container), the sequence of distinct consecutive
recommendations (target/lower/upper of CPU and memory, as exact numbers) published by A and by B in the first
HI seconds since t0. When run directly, it aligns the two sequences (difflib) and reports how many values match
and the B - A publication delay. The other analysis scripts import it to get `sequences` and `pairs`.

Usage: build_sequences.py <run_dir> [workload_list]
  HI (env var, seconds): end of the analysed window, default 172800 (48 h).
  workload_list: optional file with one <namespace>/<deployment> per line, to restrict the pairs.
"""
import csv
import difflib
import os
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

FIELDS = ["target_cpu", "target_memory", "lower_cpu", "lower_memory", "upper_cpu", "upper_memory"]

# Kubernetes quantity suffixes, parsed exactly
SUFFIXES = {
    "m": Decimal("0.001"),
    "k": Decimal(10) ** 3, "M": Decimal(10) ** 6, "G": Decimal(10) ** 9,
    "T": Decimal(10) ** 12, "P": Decimal(10) ** 15, "E": Decimal(10) ** 18,
    "Ki": Decimal(2) ** 10, "Mi": Decimal(2) ** 20, "Gi": Decimal(2) ** 30,
    "Ti": Decimal(2) ** 40, "Pi": Decimal(2) ** 50, "Ei": Decimal(2) ** 60,
}


def to_seconds(timestamp):
    """ISO timestamp (UTC, any precision) -> epoch seconds."""
    timestamp = re.sub(r"(\.\d{6})\d+", r"\1", timestamp.strip()).replace("Z", "+00:00")
    return datetime.fromisoformat(timestamp).timestamp()


def parse_quantity(text):
    """Kubernetes quantity ("25m", "250Mi", "511772986") -> Decimal, or None if empty."""
    if not text:
        return None
    for suffix in sorted(SUFFIXES, key=len, reverse=True):
        if text.endswith(suffix):
            return Decimal(text[:-len(suffix)]) * SUFFIXES[suffix]
    return Decimal(text)


run_dir = sys.argv[1]
workloads = {line.strip() for line in open(sys.argv[2])} if len(sys.argv) > 2 else None
HI = float(os.environ.get("HI", 172800))
t0 = to_seconds(open(f"{run_dir}/emulation-start.txt").read())

# (namespace, vpa object, container) -> [(seconds since t0, recommendation values)], only when the values change
sequences = defaultdict(list)
for row in csv.DictReader(open(f"{run_dir}/collection/vpa.csv")):
    elapsed = to_seconds(row["query_start"]) - t0
    if elapsed > HI:
        continue
    values = tuple(parse_quantity(row[field]) for field in FIELDS)
    sequence = sequences[(row["namespace"], row["vpa"], row["container"])]
    if not sequence or sequence[-1][1] != values:
        sequence.append((elapsed, values))

# pairs of keys (A, B): the object of A is named after the Deployment, the object of B adds "--b"
pairs = []
for key_a in sequences:
    namespace, vpa_name, container = key_a
    key_b = (namespace, vpa_name + "--b", container)
    if vpa_name.endswith("--b") or key_b not in sequences:
        continue
    if workloads is not None and f"{namespace}/{vpa_name}" not in workloads:
        continue
    pairs.append((key_a, key_b))


if __name__ == "__main__":
    count_a = count_b = matched = identical_pairs = 0
    delays = []
    differing_fields = defaultdict(int)

    for key_a, key_b in pairs:
        seq_a, seq_b = sequences[key_a], sequences[key_b]
        values_a = [values for _, values in seq_a]
        values_b = [values for _, values in seq_b]
        count_a += len(values_a)
        count_b += len(values_b)
        if values_a == values_b:
            identical_pairs += 1

        matcher = difflib.SequenceMatcher(None, values_a, values_b, autojunk=False)
        for block in matcher.get_matching_blocks():
            for i in range(block.size):
                matched += 1
                delays.append(seq_b[block.b + i][0] - seq_a[block.a + i][0])
        for operation, a_start, a_end, b_start, b_end in matcher.get_opcodes():
            if operation != "replace":
                continue
            for value_a, value_b in zip(values_a[a_start:a_end], values_b[b_start:b_end]):
                for i, field in enumerate(FIELDS):
                    if value_a[i] != value_b[i]:
                        differing_fields[field] += 1

    delays.sort()
    percentile = lambda p: delays[min(len(delays) - 1, int(p * len(delays)))]
    print(f"{run_dir} (up to {HI / 3600:.1f} h, {len(pairs)} pairs)")
    print(f"  pairs with identical sequence: {identical_pairs}/{len(pairs)} ({100 * identical_pairs / len(pairs):.2f}%)")
    print(f"  published values: A {count_a}, B {count_b}; matched {matched} "
          f"({100 * matched / max(count_a, count_b):.4f}% of the larger)")
    print(f"  B-A delay of matched values (s): median {statistics.median(delays):.2f} | p99 {percentile(.99):.2f} "
          f"| max {delays[-1]:.2f} | min {delays[0]:.2f}")
    if differing_fields:
        print("  fields in replaced values:", dict(differing_fields))
