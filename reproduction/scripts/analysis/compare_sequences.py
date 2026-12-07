#!/usr/bin/env python3
"""One-to-one sequence comparison (the recommendation-preservation table).

For each pair, the k-th distinct recommendation of A is compared with the k-th of B (all six fields). If the two
sequences have different lengths, the extra values count as different.

Usage: compare_sequences.py <run_dir> [workload_list]   (HI env var in seconds, default 172800)
"""
import os
import runpy
import sys

build = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_sequences.py"))
sequences, pairs = build["sequences"], build["pairs"]

pairs_with_different_length = total_values = different_values = identical_pairs = 0
for key_a, key_b in pairs:
    values_a = [values for _, values in sequences[key_a]]
    values_b = [values for _, values in sequences[key_b]]
    if len(values_a) != len(values_b):
        pairs_with_different_length += 1

    differences = sum(a != b for a, b in zip(values_a, values_b)) + abs(len(values_a) - len(values_b))
    total_values += max(len(values_a), len(values_b))
    different_values += differences
    if differences == 0:
        identical_pairs += 1

equal_percent = 100 * (1 - different_values / total_values)
print(f"{sys.argv[1]}: pairs {len(pairs)}, different lengths {pairs_with_different_length}, "
      f"identical {identical_pairs}; values {total_values}, different {different_values} ({equal_percent:.5f}% equal)")
