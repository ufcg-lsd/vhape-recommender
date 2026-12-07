"""Records, during a run of suite 1 or 2, the recommendations of the VerticalPodAutoscaler objects in vpa.csv.

The objects are read from the Kubernetes API every second, and a row is written whenever the recommendation of a
container first appears or changes.
"""

import csv
import os
import threading
import time
from datetime import datetime, timezone

POLL_INTERVAL_S = 1.0
# query_start and query_end: UTC instants, from the local clock, before the request and after its response
HEADER = ("query_start", "query_end", "namespace", "vpa", "container",
          "target_cpu", "target_memory", "lower_cpu", "lower_memory", "upper_cpu", "upper_memory",
          "uncapped_cpu", "uncapped_memory")
RECOMMENDATION_BOUNDS = ("target", "lowerBound", "upperBound", "uncappedTarget")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def recommendations(vpa_list):
    """VerticalPodAutoscalerList -> [((namespace, object, container), recommendation)], the recommendation being the
    CPU and memory of each of RECOMMENDATION_BOUNDS, as the API writes them."""
    found = []
    for item in vpa_list.get("items", []):
        metadata = item["metadata"]
        for container in item.get("status", {}).get("recommendation", {}).get("containerRecommendations", []):
            recommendation = tuple(container.get(bound, {}).get(resource, "")
                                   for bound in RECOMMENDATION_BOUNDS for resource in ("cpu", "memory"))
            found.append(((metadata["namespace"], metadata["name"], container.get("containerName", "")),
                          recommendation))
    return found


def changes(found, last):
    """The recommendations in found that differ from those in last, which is updated with them."""
    changed = []
    for key, recommendation in found:
        if last.get(key) != recommendation:
            last[key] = recommendation
            changed.append((key, recommendation))
    return changed


def poll_forever(kubectl_json, path, log):
    # "x" mode never appends to an earlier run; line buffering makes a killed collector lose at most one line
    with open(path, "x", newline="", buffering=1) as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        last = {}
        while True:
            started = time.monotonic()
            query_start = now()
            try:
                vpa_list = kubectl_json("get", "verticalpodautoscalers", "-A", "-o", "json")
                query_end = now()
                for key, recommendation in changes(recommendations(vpa_list), last):
                    writer.writerow([query_start, query_end, *key, *recommendation])
            except Exception as error:  # a failed query is logged; polling goes on
                log(f"collector: {error}")
            time.sleep(max(0.0, POLL_INTERVAL_S - (time.monotonic() - started)))


def start_collector(out_dir, kubectl_json, log):
    """Creates out_dir and starts writing out_dir/vpa.csv, in a background thread that ends with the process."""
    os.makedirs(out_dir)
    threading.Thread(target=poll_forever, args=(kubectl_json, os.path.join(out_dir, "vpa.csv"), log),
                     daemon=True).start()
