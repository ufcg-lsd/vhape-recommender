#!/usr/bin/env python3
"""Compares the CPU and memory used by the recommenders in the two scenarios of suite 3: Tiny and the upstream VPA
together, and a single VHAPE."""

import argparse
import csv
import glob
import os
import sys
from collections import defaultdict
from datetime import datetime

NAMESPACE = "kube-system"
RECOMMENDER_MARK = "recommender"
CPU_FILE = "container_cpu_usage_seconds_total.csv"
MEMORY_FILE = "container_memory_working_set_bytes.csv"
MILLICORES_PER_CORE = 1000
BYTES_PER_MIB = 2**20
P95 = 0.95
EXPECTED = {"suite3-tiny-vpa": {"tiny-recommender", "vpa-recommender"}, "suite3-vhape": {"vhape-recommender"}}


def deployment_of(pod_name):
    """The pods of a Deployment are named <deployment>-<ReplicaSet hash>-<pod hash>."""
    return pod_name.rsplit("-", 2)[0]


def recommender_sample(fields):
    """A row of a Klue usage CSV -> (recommender, timestamp, value) for the pod-level series of a recommender pod, or
    None for any other row."""
    if len(fields) < 6 or fields[-4] != NAMESPACE or RECOMMENDER_MARK not in fields[-2]:
        return None
    cgroups = [field for field in fields if field.startswith("/kubepods")]
    if not cgroups or not cgroups[0].endswith(".slice"):  # a container's cgroup ends with .scope
        return None
    return deployment_of(fields[-2]), float(fields[1]), float(fields[2])


def series_by_recommender(rows, t0):
    """Rows of a Klue usage CSV -> {recommender: [(timestamp, value)]} sorted by time, from t0 on."""
    series = defaultdict(dict)
    for fields in rows:
        sample = recommender_sample(fields)
        if sample and sample[1] >= t0:
            recommender, timestamp, value = sample
            series[recommender][timestamp] = value
    return {recommender: sorted(samples.items()) for recommender, samples in series.items()}


def cpu_rates(cumulative):
    """[(timestamp, cumulative CPU seconds)] -> [(timestamp, millicores)] between consecutive samples; a counter reset
    (the pod restarted) is skipped."""
    return [(t1, (v1 - v0) / (t1 - t0) * MILLICORES_PER_CORE)
            for (t0, v0), (t1, v1) in zip(cumulative, cumulative[1:]) if t1 > t0 and v1 >= v0]


def in_mib(samples):
    return [(timestamp, value / BYTES_PER_MIB) for timestamp, value in samples]


def summed(*series):
    """Sum, at each timestamp present in every series, of their values."""
    by_time = [dict(samples) for samples in series]
    common = set.intersection(*(set(samples) for samples in by_time))
    return [(timestamp, sum(samples[timestamp] for samples in by_time)) for timestamp in sorted(common)]


def nearest_rank(sorted_values, fraction):
    return sorted_values[min(len(sorted_values) - 1, int(fraction * len(sorted_values)))]


def statistics_of(samples):
    """(mean, P95, maximum) of the values of a series."""
    values = sorted(value for _, value in samples)
    return sum(values) / len(values), nearest_rank(values, P95), values[-1]


def reduction_percent(baseline, value):
    return 100 * (baseline - value) / baseline


# --- reading a run

def read_t0(output_dir):
    with open(os.path.join(output_dir, "emulation-start.txt")) as f:
        return datetime.fromisoformat(f.read().strip().replace("Z", "+00:00")).timestamp()


def klue_output(output_dir):
    directories = sorted(glob.glob(os.path.join(output_dir, "klue", "output_csv_*")))
    directories = [directory for directory in directories if os.path.isdir(directory)]
    if not directories:
        sys.exit(f"{output_dir}: no klue/output_csv_* directory")
    return directories[-1]


def read_usage(output_dir):
    """{resource: {recommender: [(timestamp, value)]}} of a run, CPU in millicores and memory in MiB."""
    t0, directory = read_t0(output_dir), klue_output(output_dir)
    usage = {}
    for resource, file_name, convert in (("cpu", CPU_FILE, cpu_rates), ("memory", MEMORY_FILE, in_mib)):
        with open(os.path.join(directory, file_name)) as f:
            rows = csv.reader(f)
            next(rows)
            series = series_by_recommender(rows, t0)
        usage[resource] = {recommender: convert(samples) for recommender, samples in series.items()}
    return usage


# --- command line

def main():
    parser = argparse.ArgumentParser(
        description="Prints the mean, P95 and maximum CPU (millicores) and memory (MiB) of each recommender in the two "
                    "scenarios of suite 3, and how much less VHAPE uses than Tiny and the upstream VPA together.")
    parser.add_argument("--tiny-vpa-emulation", required=True,
                        help="output directory of run_experiment.py for the scenario suite3-tiny-vpa")
    parser.add_argument("--vhape-emulation", required=True,
                        help="output directory of run_experiment.py for the scenario suite3-vhape")
    args = parser.parse_args()

    tiny_vpa, vhape = read_usage(args.tiny_vpa_emulation), read_usage(args.vhape_emulation)
    for scenario, usage in (("suite3-tiny-vpa", tiny_vpa), ("suite3-vhape", vhape)):
        if set(usage["cpu"]) != EXPECTED[scenario]:
            sys.exit(f"{scenario}: expected the recommenders {sorted(EXPECTED[scenario])}, "
                     f"found {sorted(usage['cpu'])}")
    for resource, unit in (("cpu", "millicores"), ("memory", "MiB")):
        rows = {**tiny_vpa[resource], "Tiny + VPA": summed(*tiny_vpa[resource].values()), **vhape[resource]}
        print(f"\n{f'{resource} ({unit})':22} {'mean':>9} {'P95':>9} {'max':>9}")
        for name, samples in rows.items():
            print(f"  {name:20} " + " ".join(f"{value:9.1f}" for value in statistics_of(samples)))
        baseline, single = statistics_of(rows["Tiny + VPA"]), statistics_of(vhape[resource]["vhape-recommender"])
        reductions = (reduction_percent(b, v) for b, v in zip(baseline, single))
        print(f"  {'VHAPE reduction':20} " + " ".join(f"{reduction:8.1f}%" for reduction in reductions))


if __name__ == "__main__":
    main()
