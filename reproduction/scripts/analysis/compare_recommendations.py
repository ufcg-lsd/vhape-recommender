#!/usr/bin/env python3
"""Compares the recommendations of the two recommenders of a run of suite 1 or 2."""

import argparse
import csv
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

FIELDS = ("target_cpu", "target_memory", "lower_cpu", "lower_memory", "upper_cpu", "upper_memory")
HORIZON_S = 48 * 3600  # the paper analyses the first 48 h of each emulation
VHAPE_OBJECT_SUFFIX = "--b"

QUANTITY_SUFFIXES = {
    "m": Decimal("0.001"),
    "k": Decimal(10) ** 3, "M": Decimal(10) ** 6, "G": Decimal(10) ** 9,
    "T": Decimal(10) ** 12, "P": Decimal(10) ** 15, "E": Decimal(10) ** 18,
    "Ki": Decimal(2) ** 10, "Mi": Decimal(2) ** 20, "Gi": Decimal(2) ** 30,
    "Ti": Decimal(2) ** 40, "Pi": Decimal(2) ** 50, "Ei": Decimal(2) ** 60,
}


# --- values

def to_seconds(timestamp):
    """ISO timestamp in UTC, with any number of decimals -> epoch seconds."""
    # datetime keeps microseconds, so the nanoseconds written by Kubernetes are cut off
    timestamp = re.sub(r"(\.\d{6})\d+", r"\1", timestamp.strip()).replace("Z", "+00:00")
    return datetime.fromisoformat(timestamp).timestamp()


def parse_quantity(text):
    """Kubernetes quantity ("25m", "250Mi", "511772986") -> Decimal, or None when empty."""
    if not text:
        return None
    # longest suffix first, so "Mi" is not read as "M" followed by an "i"
    for suffix in sorted(QUANTITY_SUFFIXES, key=len, reverse=True):
        if text.endswith(suffix):
            return Decimal(text[:-len(suffix)]) * QUANTITY_SUFFIXES[suffix]
    return Decimal(text)


# --- sequences

def build_sequences(vpa_rows, t0, horizon_s=HORIZON_S):
    """Rows of vpa.csv -> {(namespace, object, container): [(seconds since t0, recommendation)]}, one item per change of
    recommendation published up to horizon_s."""
    sequences = defaultdict(list)
    for row in vpa_rows:
        elapsed = to_seconds(row["query_start"]) - t0
        if elapsed > horizon_s:
            continue
        recommendation = tuple(parse_quantity(row[field]) for field in FIELDS)
        sequence = sequences[(row["namespace"], row["vpa"], row["container"])]
        if not sequence or sequence[-1][1] != recommendation:
            sequence.append((elapsed, recommendation))
    return sequences


def pair_keys(sequences, workloads=None):
    """[(key of A, key of B)] for each container with a sequence on both sides; only the listed workloads, if given."""
    pairs = []
    for key_a in sequences:
        namespace, object_name, container = key_a
        if object_name.endswith(VHAPE_OBJECT_SUFFIX):
            continue
        key_b = (namespace, object_name + VHAPE_OBJECT_SUFFIX, container)
        if key_b not in sequences:
            continue
        if workloads is not None and f"{namespace}/{object_name}" not in workloads:
            continue
        pairs.append((key_a, key_b))
    return pairs


def recommendations(sequence):
    return [recommendation for _, recommendation in sequence]


def positional_differences(recommendations_a, recommendations_b):
    """Positions k where the k-th recommendations differ, plus one for each recommendation only the longer side has."""
    extra = abs(len(recommendations_a) - len(recommendations_b))
    return sum(a != b for a, b in zip(recommendations_a, recommendations_b)) + extra


# --- compare: the recommendation-preservation table

@dataclass
class Comparison:
    pairs: int = 0
    pairs_with_different_length: int = 0
    identical_pairs: int = 0
    values: int = 0
    different_values: int = 0

    @property
    def equal_percent(self):
        return 100 * (1 - self.different_values / self.values)


def compare(sequences, pairs):
    """k-th to k-th comparison of every pair, the six values of a recommendation together."""
    result = Comparison(pairs=len(pairs))
    for key_a, key_b in pairs:
        recommendations_a, recommendations_b = recommendations(sequences[key_a]), recommendations(sequences[key_b])
        differences = positional_differences(recommendations_a, recommendations_b)
        result.pairs_with_different_length += len(recommendations_a) != len(recommendations_b)
        result.identical_pairs += differences == 0
        result.values += max(len(recommendations_a), len(recommendations_b))
        result.different_values += differences
    return result


# --- reading a run

def read_t0(output_dir):
    """Start of the emulation (Klue logged "Starting emulation."), in epoch seconds."""
    with open(f"{output_dir}/emulation-start.txt") as f:
        return to_seconds(f.read())


def read_csv(path):
    with open(path) as f:
        yield from csv.DictReader(f)


def read_workload_list(path):
    """Set of "<namespace>/<deployment>", one per line of the file; None when there is no file."""
    if path is None:
        return None
    with open(path) as f:
        return {line.strip() for line in f}


def load_pairs(output_dir, workload_list=None, horizon_s=HORIZON_S):
    """Sequences of a run and the pairs to compare. Exits with a message when the run has no pair."""
    sequences = build_sequences(read_csv(f"{output_dir}/collection/vpa.csv"), read_t0(output_dir), horizon_s)
    pairs = pair_keys(sequences, read_workload_list(workload_list))
    if not pairs:
        sys.exit(f"{output_dir}: no pair of objects <deployment> and <deployment>{VHAPE_OBJECT_SUFFIX} to compare")
    return sequences, pairs


# --- command line

def print_comparison(output_dir, result):
    print(f"{output_dir}: pairs {result.pairs}, different lengths {result.pairs_with_different_length}, "
          f"identical {result.identical_pairs}; values {result.values}, different {result.different_values} "
          f"({result.equal_percent:.5f}% equal)")


def argument_parser():
    parser = argparse.ArgumentParser(
        description="Compares the k-th recommendation of the baseline (A) with the k-th of VHAPE (B), for every "
                    "workload of a run of suite 1 or 2, and prints how many are equal.")
    parser.add_argument("--emulation", required=True, help="output directory of run_experiment.py")
    parser.add_argument("--workload-list",
                        help="file with one <namespace>/<deployment> per line; only these workloads are compared")
    parser.add_argument("--hours", type=float, default=HORIZON_S / 3600,
                        help="compare the first HOURS of the emulation (default: %(default)g)")
    return parser


def main():
    args = argument_parser().parse_args()
    horizon_s = args.hours * 3600
    print_comparison(args.emulation, compare(*load_pairs(args.emulation, args.workload_list, horizon_s)))


if __name__ == "__main__":
    main()
