#!/usr/bin/env python3
"""Collects, every second, the metrics-server samples, the HPA status and the VPA recommendations of a cluster.

metrics.csv: one row per new metrics-server sample per container (new = that container's `timestamp` changed since
  the previous query; the metrics-server keeps a sample until the next measurement, so polling every 1 s catches each
  sample once). Values as the API returns them (cpu in n/u/m, memory in Ki/Mi).
hpa.csv: one row per change in each HPA status (current and desired replicas, lastScaleTime, current metrics) or in
  the target's spec.replicas; the first observation of each HPA is also written.
vpa.csv: one row per change in the recommendation of each container of each VPA object (target, lower, upper and
  uncappedTarget, CPU and memory, as the API returns them); the first observation is also written.
queries.csv: one row per query (start, end, items, error), to measure precision and find gaps.
Times are UTC with milliseconds, from the VM clock: query_start before the request, query_end after the response.
Usage: collect_metrics.py <out_dir>  (stop with Ctrl+C or kill; files are written line by line)
"""
import csv
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

INTERVAL_S = 1.0
TIMEOUT_S = 20


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Output:
    def __init__(self, path, header):
        # "x": fail if the file exists (never mix two runs in one CSV)
        self.f = open(path, "x", newline="", buffering=1)
        self.w = csv.writer(self.f)
        self.lock = threading.Lock()
        self.w.writerow(header)

    def row(self, values):
        with self.lock:
            self.w.writerow(values)


def kubectl_json(args):
    r = subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip().replace("\n", " ")[:300])
    return json.loads(r.stdout)


def loop(name, query, process, queries):
    while True:
        start_mono = time.monotonic()
        start = now()
        try:
            data = query()
            end = now()
            n = process(data, start, end)
            queries.row([name, start, end, n, ""])
        except Exception as e:  # the error is recorded and polling goes on
            queries.row([name, start, now(), 0, str(e)[:300]])
        time.sleep(max(0.0, INTERVAL_S - (time.monotonic() - start_mono)))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = sys.argv[1]
    os.makedirs(out)  # fails if the folder exists
    metrics = Output(os.path.join(out, "metrics.csv"),
                     ["query_start", "query_end", "namespace", "pod", "container", "timestamp", "window",
                      "cpu", "memory"])
    hpa = Output(os.path.join(out, "hpa.csv"),
                 ["query_start", "query_end", "namespace", "hpa", "target", "spec_replicas", "current_replicas",
                  "desired_replicas", "last_scale_time", "current_metrics"])
    vpa = Output(os.path.join(out, "vpa.csv"),
                 ["query_start", "query_end", "namespace", "vpa", "container",
                  "target_cpu", "target_memory", "lower_cpu", "lower_memory", "upper_cpu", "upper_memory",
                  "uncapped_cpu", "uncapped_memory"])
    queries = Output(os.path.join(out, "queries.csv"), ["source", "query_start", "query_end", "items", "error"])

    last_ts = {}

    def process_metrics(d, start, end):
        n = 0
        for it in d.get("items", []):
            m = it["metadata"]
            for c in it.get("containers", []):
                key = (m["namespace"], m["name"], c["name"])
                ts = it.get("timestamp", "")
                if last_ts.get(key) != ts:
                    last_ts[key] = ts
                    u = c.get("usage", {})
                    metrics.row([start, end, *key, ts, it.get("window", ""), u.get("cpu", ""), u.get("memory", "")])
                    n += 1
        return n

    last_hpa = {}

    def query_hpa():
        # the target's spec.replicas comes from the Deployments, in the same round
        return kubectl_json(["get", "hpa", "-A", "-o", "json"]), kubectl_json(["get", "deploy", "-A", "-o", "json"])

    def process_hpa(data, start, end):
        h, dep = data
        spec = {(x["metadata"]["namespace"], x["metadata"]["name"]): x["spec"].get("replicas") for x in dep["items"]}
        n = 0
        for it in h.get("items", []):
            m, s, st = it["metadata"], it["spec"], it.get("status", {})
            target = s.get("scaleTargetRef", {}).get("name", "")
            state = (spec.get((m["namespace"], target)), st.get("currentReplicas"), st.get("desiredReplicas"),
                     st.get("lastScaleTime", ""), json.dumps(st.get("currentMetrics", []), separators=(",", ":")))
            key = (m["namespace"], m["name"])
            if last_hpa.get(key) != state:
                last_hpa[key] = state
                hpa.row([start, end, *key, target, *state])
                n += 1
        return n

    last_vpa = {}

    def process_vpa(d, start, end):
        n = 0
        for it in d.get("items", []):
            m = it["metadata"]
            recs = it.get("status", {}).get("recommendation", {}).get("containerRecommendations", [])
            for r in recs:
                state = tuple(r.get(field, {}).get(res, "")
                              for field in ("target", "lowerBound", "upperBound", "uncappedTarget")
                              for res in ("cpu", "memory"))
                key = (m["namespace"], m["name"], r.get("containerName", ""))
                if last_vpa.get(key) != state:
                    last_vpa[key] = state
                    vpa.row([start, end, *key, *state])
                    n += 1
        return n

    sources = [
        ("metrics", lambda: kubectl_json(["get", "--raw", "/apis/metrics.k8s.io/v1beta1/pods"]), process_metrics),
        ("hpa", query_hpa, process_hpa),
        ("vpa", lambda: kubectl_json(["get", "verticalpodautoscalers", "-A", "-o", "json"]), process_vpa),
    ]
    for name, q, p in sources:
        threading.Thread(target=loop, args=(name, q, p, queries), daemon=True).start()
    print(f"{now()} collecting into {out} every {INTERVAL_S:g} s; Ctrl+C to stop", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print(f"{now()} stopped", flush=True)


if __name__ == "__main__":
    main()
