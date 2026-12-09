#!/usr/bin/env python3
"""Runs one scenario of the experiments: creates a minikube cluster, starts Klue, replaces Klue's VPA recommender with
the recommenders of the scenario, and waits until Klue has replayed the trace.
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

import vpa_objects
from collector import start_collector
from recommender_deployments import (RELEASE_IMAGE, as_new_object, first_container, held_until_release,
                                     release_patch, with_resources, without_liveness_probe)

REPRODUCTION = Path(__file__).resolve().parents[2]
REPO = REPRODUCTION.parent
VHAPE_CHART = REPO / "vertical-pod-autoscaler/charts/vhape-recommender"
POLICIES = REPRODUCTION / "policies"
TINY_DEPLOY = REPRODUCTION / "tiny/deploy"
# Klue, at the pinned commit, always reads its input from /tmp: its --data-path option only feeds its tracer, which
# --skip-tracer turns off, and --sim requires it anyway.
KLUE_INPUT_DIR = Path("/tmp")
KLUE_START_LINE = "Starting emulation."

# Suites 1 and 2: the same resources for both recommenders of a pair
PAIRED_RESOURCES = {"requests": {"cpu": "500m", "memory": "1Gi"}, "limits": {"cpu": "6", "memory": "12Gi"}}
SUITE2_VHAPE_INTERVAL = "1s"  # Tiny's default cycle
VPA_TIMEOUT_S = 900
KLUE_STOP_TIMEOUT_S = 30  # from SIGTERM until Klue is killed
RELEASE_DELAY_S = 60  # from the release order until both recommenders start
POLL_S = 2
MINIKUBE_NO_CLUSTER_EXIT = 85  # exit code of "minikube status" when there is no cluster
PROGRESS_INTERVAL_S = 600  # between two progress lines in the log

log_file = None


def trace_duration_s(workload_description):
    """Seconds Klue takes to replay a trace: the timestamp of the last entry of its workload description."""
    return workload_description["emulation"][-1]["timestamp"]


def progress(elapsed_s, duration_s, start):
    """A log line saying how far the emulation is; start is the datetime of t0."""
    end = (start + timedelta(seconds=duration_s)).strftime("%H:%M")
    return (f"emulation at {elapsed_s // 60:.0f} of {duration_s // 60:.0f} min "
            f"({100 * elapsed_s / duration_s:.0f}%), ends around {end} UTC")


def log(message):
    line = f"{datetime.now(timezone.utc).isoformat(timespec='milliseconds')} {message}"
    print(line, flush=True)
    if log_file:
        log_file.write(line + "\n")
        log_file.flush()


def run(*command, input=None):
    """Runs a command and returns its stdout; raises with its stderr when it fails."""
    result = subprocess.run(command, input=input, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, command))}: {result.stderr.strip()}")
    return result.stdout


def kubectl(*args, input=None):
    return run("kubectl", *args, input=input)


def kubectl_json(*args):
    return json.loads(kubectl(*args))


def kube_system(*args, input=None):
    return kubectl("-n", "kube-system", *args, input=input)


def apply(*manifests):
    kubectl("apply", "-f", "-", input=json.dumps({"apiVersion": "v1", "kind": "List", "items": list(manifests)}))


def replace(manifest):
    """Replaces an existing object; unlike apply, it also removes the fields the manifest leaves out."""
    kubectl("replace", "-f", "-", input=json.dumps(manifest))


def deployment(name):
    return kubectl_json("-n", "kube-system", "get", "deploy", name, "-o", "json")


def wait_for_klue_vpa(klue):
    deadline = time.monotonic() + VPA_TIMEOUT_S
    for name in ("vpa-recommender", "vpa-updater"):
        while subprocess.run(["kubectl", "-n", "kube-system", "rollout", "status", f"deploy/{name}", "--timeout=10s"],
                             capture_output=True).returncode != 0:
            if klue.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"Klue's {name} not ready")
            time.sleep(POLL_S)


def install_vhape(resources=None, extra_args=()):
    settings = ["--set", "image.tag=paper"]
    for kind, values in (resources or {}).items():
        settings += ["--set", f"resources.{kind}.cpu={values['cpu']}", "--set", f"resources.{kind}.memory={values['memory']}"]
    if extra_args:
        settings += ["--set", "extraArgs={" + ",".join(extra_args) + "}"]
    run("helm", "upgrade", "--install", "vhape-recommender", VHAPE_CHART, "--namespace", "kube-system", *settings,
        "--wait", "--timeout", "10m")


def set_up_recommenders(scenario):
    """Turns Klue's VPA into the recommenders of the scenario; returns the Deployments to release, for a pair."""
    if scenario == "suite3-tiny-vpa":
        replace(without_liveness_probe(deployment("vpa-recommender")))
        kubectl("apply", "-f", TINY_DEPLOY / "tiny-status-rbac.yaml", "-f", TINY_DEPLOY / "tiny-recommender-suite-3.yaml")
        return []
    kube_system("scale", "deploy", "vpa-recommender", "--replicas=0")
    if scenario == "suite3-vhape":
        install_vhape()
        kubectl("apply", "-f", POLICIES / "sma-policy.yaml", "-f", POLICIES / "vpa-policy.yaml")
        return []

    if scenario == "suite2":
        kubectl("apply", "-f", TINY_DEPLOY / "tiny-status-rbac.yaml")
        apply(held_until_release(yaml.safe_load((TINY_DEPLOY / "tiny-recommender-suite-2.yaml").read_text())))
        baseline = "tiny-recommender"
    else:
        vpa = with_resources(without_liveness_probe(deployment("vpa-recommender")), PAIRED_RESOURCES)
        replace(held_until_release(vpa))
        baseline = "vpa-recommender"

    interval_args = [f"--recommender-interval={SUITE2_VHAPE_INTERVAL}"] if scenario == "suite2" else []
    install_vhape(PAIRED_RESOURCES, interval_args)
    kubectl("apply", "-f", POLICIES / ("sma-policy.yaml" if scenario == "suite2" else "vpa-policy.yaml"))
    replace(held_until_release(as_new_object(deployment("vhape-recommender"))))
    return [baseline, "vhape-recommender"]


def release(recommenders):
    """Starts the held recommenders at the same instant T, after their images are on the node."""
    for name in recommenders:
        run("minikube", "image", "pull", first_container(deployment(name))["image"])
    release_time = int(time.time()) + RELEASE_DELAY_S
    for name in recommenders:
        kube_system("patch", "deploy", name, "--type=strategic", "-p", json.dumps(release_patch(release_time)))
    log(f"{' and '.join(recommenders)} start at {datetime.fromtimestamp(release_time, timezone.utc).isoformat()}")
    for name in recommenders:
        kube_system("rollout", "status", f"deploy/{name}", "--timeout=600s")


def create_objects_forever(scenario, sma_list):
    """Keeps creating the VerticalPodAutoscaler objects of the Deployments that Klue creates during the emulation."""
    while True:
        try:
            deployments_in_cluster = [(item["metadata"]["namespace"], item["metadata"]["name"], item["metadata"]["uid"])
                                      for item in kubectl_json("get", "deployments", "-A", "-o", "json")["items"]]
            vpa_list = kubectl_json("get", "verticalpodautoscalers", "-A", "-o", "json")
            objects_in_cluster = {(item["metadata"]["namespace"], item["metadata"]["name"])
                                  for item in vpa_list["items"]}
            missing = vpa_objects.missing_objects(scenario, deployments_in_cluster, objects_in_cluster, sma_list)
            if missing:
                apply(*missing)
        except Exception as error:  # the missing objects are created on a later poll
            log(f"creating objects: {error}")
        time.sleep(POLL_S)


def record_emulation_start(klue_log, klue, out_file, started):
    """Writes to out_file the instant Klue logs KLUE_START_LINE (t0) and sets started. Runs from the start of Klue,
    because with a short setup Klue may start the replay before the recommenders are released."""
    while klue.poll() is None:
        with open(klue_log) as f:
            if any(KLUE_START_LINE in line for line in f):
                out_file.write_text(datetime.now(timezone.utc).isoformat(timespec="milliseconds") + "\n")
                log("emulation started (t0)")
                started.set()
                return
        time.sleep(0.2)


def argument_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Runs one emulation of a scenario: creates a minikube cluster, starts Klue with the input, sets "
                    "up the recommenders of the scenario, creates the VerticalPodAutoscaler objects of every "
                    "Deployment and, in suites 1 and 2, collects the recommendations. Returns when Klue ends the "
                    "trace, or on Ctrl+C, after copying Klue's output into OUTPUT/klue.",
        epilog="scenarios:\n" + "\n".join(f"  {name:16} {vpa_objects.description(name)}"
                                            for name in vpa_objects.SCENARIOS))
    parser.add_argument("--scenario", required=True, choices=vpa_objects.SCENARIOS, metavar="SCENARIO",
                        help="one of the scenarios below")
    parser.add_argument("--output", type=Path, required=True, help="output directory to create")
    parser.add_argument("--input", type=Path, required=True, help="directory with the input files of Klue")
    parser.add_argument("--sma-list", type=Path,
                        help="short-duration Deployments, one <namespace>/<deployment> per line (suite 3 only)")
    parser.add_argument("--klue", type=Path, required=True, help="Klue checkout, with its venv")
    parser.add_argument("--cpus", default="6", help="CPUs of the minikube cluster (default: %(default)s)")
    parser.add_argument("--memory", default="14g", help="memory of the minikube cluster (default: %(default)s)")
    return parser


def main():
    global log_file
    parser = argument_parser()
    args = parser.parse_args()
    if isinstance(vpa_objects.SCENARIOS[args.scenario], vpa_objects.Split) and args.sma_list is None:
        parser.error(f"{args.scenario} needs --sma-list")
    sma_list = set(args.sma_list.read_text().split()) if args.sma_list else set()

    if subprocess.run(["minikube", "status"], capture_output=True).returncode != MINIKUBE_NO_CLUSTER_EXIT:
        sys.exit("a minikube cluster already exists; delete it with 'minikube delete', since what a previous run left "
                 "in it would change the results")
    duration_s = trace_duration_s(json.loads((args.input / "workload_description.json").read_text()))
    out_dir = args.output.resolve()
    (out_dir / "logs").mkdir(parents=True)
    log_file = open(out_dir / "run.log", "a")
    log(f"{args.scenario}: {vpa_objects.description(args.scenario)}")

    run("minikube", "start", f"--cpus={args.cpus}", f"--memory={args.memory}", "--driver=docker", "--ports=32000:32000")
    run("minikube", "image", "pull", RELEASE_IMAGE)
    for item in args.input.iterdir():
        shutil.copy(item, KLUE_INPUT_DIR)
    klue_outputs_before = set(args.klue.glob("output_csv_*"))
    klue_log = out_dir / "logs/klue.log"
    klue = subprocess.Popen(
        ["bash", "-c", f"source venv/bin/activate && ./execute-emulation.sh --sim --use-cluster minikube "
                       f"--data-path {KLUE_INPUT_DIR} --skip-tracer"],
        cwd=args.klue, stdin=subprocess.DEVNULL, stdout=open(klue_log, "w"), stderr=subprocess.STDOUT,
        start_new_session=True)
    log(f"Klue started; its log is {klue_log}")
    emulation_started = threading.Event()
    threading.Thread(target=record_emulation_start, daemon=True,
                     args=(klue_log, klue, out_dir / "emulation-start.txt", emulation_started)).start()

    try:
        wait_for_klue_vpa(klue)
        paired_recommenders = set_up_recommenders(args.scenario)
        threading.Thread(target=create_objects_forever, args=(args.scenario, sma_list), daemon=True).start()
        if paired_recommenders:
            release(paired_recommenders)
        if emulation_started.is_set():
            log("recommenders ready")
        else:
            log("recommenders ready; waiting for Klue to start the emulation")

        while not emulation_started.wait(1):
            if klue.poll() is not None:
                raise RuntimeError(f"Klue ended before logging '{KLUE_START_LINE}'")
        if paired_recommenders:
            start_collector(out_dir / "collection", kubectl_json, log)
        start = datetime.fromisoformat((out_dir / "emulation-start.txt").read_text().strip())
        while klue.poll() is None:
            elapsed_s = min((datetime.now(timezone.utc) - start).total_seconds(), duration_s)
            log(progress(elapsed_s, duration_s, start))
            try:
                klue.wait(timeout=PROGRESS_INTERVAL_S)
            except subprocess.TimeoutExpired:
                pass
    except KeyboardInterrupt:
        log("interrupted; stopping Klue")
    finally:
        if klue.poll() is None:
            os.killpg(klue.pid, signal.SIGTERM)
            try:
                klue.wait(timeout=KLUE_STOP_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                os.killpg(klue.pid, signal.SIGKILL)
                klue.wait()
    for klue_output in sorted(set(args.klue.glob("output_csv_*")) - klue_outputs_before):
        if klue_output.is_dir():
            shutil.copytree(klue_output, out_dir / "klue" / klue_output.name)
    log(f"done; Klue output copied to {out_dir / 'klue'}")


if __name__ == "__main__":
    sys.exit(main())
