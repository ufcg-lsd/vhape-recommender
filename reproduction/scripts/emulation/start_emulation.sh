#!/usr/bin/env bash
# Starts one emulation with two recommenders side by side in the same cluster (VPA objects in updateMode Off).
#   PAR=vpa-vhape:  A = vpa-recommender (installed by Klue), B = vhape-recommender (chart from REPO, VhapePolicy vpa-policy)
#   PAR=vpa-vpa:    A = vpa-recommender, B = vpa-recommender-b (copy of A with --recommender-name=vpa-recommender-b; control)
#   PAR=tiny-vhape: A = tiny-recommender (paper manifest, --v=3, --kube-api-qps/burst = TINY_QPS/TINY_BURST),
#                   B = vhape-recommender at 1 s with VhapePolicy sma-policy; Klue's vpa-recommender is scaled to 0.
# create_vpa_objects.sh creates two VPA objects per Deployment (<dep> for A, <dep>--b for B). Both recommenders stay at
# 0 replicas until the objects exist, then start together: each pod has an init container that waits for the same
# instant T (node clock). Continuous logs of both are kept; the cycle phase between them is written to phase.txt.
# Usage: PAR=vpa-vhape|vpa-vpa|tiny-vhape TRACE_DIR=<emulation input> start_emulation.sh <out_dir>
# Optional: MINIKUBE_CPUS, MINIKUBE_MEM, REC_REQ_*/REC_LIM_* (recommender resources), T_* (timeouts, s),
#   OFFSET_B (s B starts before T, default 0), WAIT_T (s until T, default 60), IMG_INIT (default busybox:1.36).
# Exit: 0 running; 10 setup failure; 20 failure after "Starting emulation"; 30 VM not ready.
set -uo pipefail
HERE=$(dirname "$(realpath "$0")")
source "$HERE/common.sh"
OUT=$(realpath -m "${1:?usage: start_emulation.sh <out_dir>}")
if [ -e "$OUT" ]; then echo "$OUT already exists; not overwriting" >&2; exit 30; fi
mkdir -p "$OUT/pids" "$OUT/logs"
not_ready() { log "VM NOT READY: $*"; echo "not_ready $*" >"$OUT/status.txt"; exit 30; }

: "${PAR:?set PAR=vpa-vhape, vpa-vpa or tiny-vhape}" "${MINIKUBE_CPUS:=6}" "${MINIKUBE_MEM:=14g}" "${REC_REQ_CPU:=500m}"
: "${REC_REQ_MEM:=1Gi}" "${REC_LIM_CPU:=6}" "${REC_LIM_MEM:=12Gi}" "${T_MINIKUBE:=900}" "${T_VPA:=900}"
: "${T_START:=3600}" "${DISK_MIN_GB:=15}" "${OFFSET_B:=0}" "${WAIT_T:=60}" "${IMG_INIT:=busybox:1.36}" "${TINY_QPS:=50}" "${TINY_BURST:=100}"
A=vpa-recommender A_REC="" POL=vpa-policy INTERVAL_B=""
case "$PAR" in vpa-vhape) B=vhape-recommender ;; vpa-vpa) B=vpa-recommender-b ;;
  tiny-vhape) A=tiny-recommender A_REC=tiny B=vhape-recommender POL=sma-policy INTERVAL_B=1s ;;
  *) echo "PAR must be vpa-vhape, vpa-vpa or tiny-vhape" >&2; exit 30 ;; esac
for var in PAR A A_REC B POL INTERVAL_B MINIKUBE_CPUS MINIKUBE_MEM REC_REQ_CPU REC_REQ_MEM REC_LIM_CPU REC_LIM_MEM \
  T_MINIKUBE T_VPA T_START DISK_MIN_GB OFFSET_B WAIT_T IMG_INIT TINY_QPS TINY_BURST KLUE REPO TRACE_DIR; do
  echo "$var=${!var}"
done >"$OUT/config.txt"
echo "setup" >"$OUT/status.txt"
log "start (same cluster, $A + $B); output $OUT"

# --- VM ready?
reason=$(vm_clean) || not_ready "$reason"
free_gb=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)
[ "$free_gb" -ge "$DISK_MIN_GB" ] || not_ready "free disk ${free_gb} GB < ${DISK_MIN_GB} GB"
{ chronyc tracking; echo; free -m; echo; df -h "$HOME" /tmp; echo; nproc; } >"$OUT/vm-start.txt" 2>&1
[ -n "$TRACE_DIR" ] && [ -d "$TRACE_DIR" ] || not_ready "set TRACE_DIR to the emulation input folder"
[ -d "$REPO" ] || fail_setup "repository $REPO not found"
log "repo $(git -C "$REPO" log --oneline -1)"
log "klue $(git -C "$KLUE" log --oneline -1); local changes: $(git -C "$KLUE" status -s | wc -l)"
ls -d "$KLUE"/output_csv_* 2>/dev/null >"$OUT/klue-dirs-before.txt"

# --- cluster and input
log "minikube start (--cpus=$MINIKUBE_CPUS --memory=$MINIKUBE_MEM)"
timeout "$T_MINIKUBE" minikube start --cpus="$MINIKUBE_CPUS" --memory="$MINIKUBE_MEM" --driver=docker \
  --ports=32000:32000 >"$OUT/logs/minikube-start.log" 2>&1 || fail_setup "minikube start"
cp "$TRACE_DIR"/* /tmp/ || fail_setup "copying the input"
(cd "$TRACE_DIR" && sha256sum -- *) >"$OUT/input.sha256" || fail_setup "input sha256"  # to check runs used the same input
rm -f /tmp/emulation.log
# init container image already on the node (pulling it must not delay either recommender at T)
minikube image pull "$IMG_INIT" >"$OUT/logs/pull.log" 2>&1 || fail_setup "pull of $IMG_INIT"

# --- emulation
log "emulation (screen emu)"
screen -dmS emu bash -c "echo \$\$ >'$OUT/pids/emu.pid'; cd '$KLUE' && source venv/bin/activate &&
  ./execute-emulation.sh --sim --use-cluster minikube --data-path /tmp --skip-tracer"
sleep 2
EMU=$(cat "$OUT/pids/emu.pid" 2>/dev/null) || fail_setup "screen emu did not start"
ps -o sid= -p "$EMU" | tr -d ' ' >"$OUT/pids/emu.sid"
emu_alive() { kill -0 "$EMU" 2>/dev/null; }

log "waiting for Klue's vpa-recommender and vpa-updater (limit $T_VPA s)"
limit=$((SECONDS + T_VPA))
until ks rollout status deploy/vpa-recommender --timeout=10s >/dev/null 2>&1 &&
  ks rollout status deploy/vpa-updater --timeout=10s >/dev/null 2>&1; do
  emu_alive || fail_setup "emulation ended before the VPA was ready"
  [ "$SECONDS" -lt "$limit" ] || fail_setup "VPA not ready in $T_VPA s"
  sleep 5
done
log "VPA ready"

# --- A: no liveness probe, fixed resources, --v=3; kept at 0 replicas until T
args_add() {  # args_add <deploy> <arg>: JSON patch that appends an arg (creates the list if missing)
  if [ -n "$(ks get deploy "$1" -o jsonpath='{.spec.template.spec.containers[0].args}')" ]; then
    echo '{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"'"$2"'"}'
  else
    echo '{"op":"add","path":"/spec/template/spec/containers/0/args","value":["'"$2"'"]}'
  fi
}
RES='{"op":"replace","path":"/spec/template/spec/containers/0/resources","value":{"requests":{"cpu":"'$REC_REQ_CPU'","memory":"'$REC_REQ_MEM'"},"limits":{"cpu":"'$REC_LIM_CPU'","memory":"'$REC_LIM_MEM'"}}}'
if [ "$A" = tiny-recommender ]; then
  # Tiny: Klue's VPA stays at 0; Tiny status RBAC; Deployment from the paper manifest with 0 replicas
  ks scale deploy vpa-recommender --replicas=0 || fail_setup "scaling vpa-recommender to 0"
  kubectl apply -f "$REPO/reproduction/tiny/deploy/tiny-status-rbac.yaml" >"$OUT/logs/tiny.log" 2>&1 || fail_setup "Tiny RBAC"
  python3 - "$REPO/reproduction/tiny/deploy/tiny-recommender-paper.yaml" "$REC_REQ_CPU" "$REC_REQ_MEM" "$REC_LIM_CPU" "$REC_LIM_MEM" "$TINY_QPS" "$TINY_BURST" <<'PY' |
import json, sys, yaml
manifest_file, req_cpu, req_mem, lim_cpu, lim_mem, qps, burst = sys.argv[1:8]
deployment = yaml.safe_load(open(manifest_file))
container = deployment["spec"]["template"]["spec"]["containers"][0]
# --v=4 dumps every object to the log each second; --v=3 does not change the heuristic
container["args"] = ["--v=3" if arg == "--v=4" else arg for arg in container["args"]]
container["args"] += ["--kube-api-qps=" + qps, "--kube-api-burst=" + burst]
container["resources"] = {"requests": {"cpu": req_cpu, "memory": req_mem}, "limits": {"cpu": lim_cpu, "memory": lim_mem}}
deployment["spec"]["replicas"] = 0
print(json.dumps(deployment))
PY
    kubectl apply -f - >>"$OUT/logs/tiny.log" 2>&1 || fail_setup "Tiny Deployment"
else
  ks scale deploy "$A" --replicas=0 || fail_setup "scaling $A to 0"
  ks patch deploy "$A" --type=json \
    -p='[{"op":"remove","path":"/spec/template/spec/containers/0/livenessProbe"},'"$RES,$(args_add "$A" --v=3)"']' ||
    fail_setup "patching $A"
fi

# --- B
if [ "$B" = vhape-recommender ]; then
  timeout 600 helm upgrade --install vhape-recommender "$REPO/vertical-pod-autoscaler/charts/vhape-recommender" \
    --namespace kube-system --set image.tag=paper \
    --set resources.requests.cpu="$REC_REQ_CPU" --set resources.requests.memory="$REC_REQ_MEM" \
    --set resources.limits.cpu="$REC_LIM_CPU" --set resources.limits.memory="$REC_LIM_MEM" \
    --set "extraArgs={--v=3${INTERVAL_B:+,--recommender-interval=$INTERVAL_B}}" --wait >"$OUT/logs/helm-vhape.log" 2>&1 ||
    fail_setup "helm install of vhape-recommender"
  kubectl apply -f "$REPO/reproduction/policies/$POL.yaml" >>"$OUT/logs/helm-vhape.log" 2>&1 || fail_setup "$POL"
  ks scale deploy "$B" --replicas=0 || fail_setup "scaling $B to 0"
else
  # copy of A's (already patched) Deployment with another name, label and --recommender-name
  ks get deploy "$A" -o json | python3 -c '
import json, sys
deployment = json.load(sys.stdin)
for key in ("uid", "resourceVersion", "creationTimestamp", "generation", "managedFields", "annotations"):
    deployment["metadata"].pop(key, None)
deployment.pop("status", None)
deployment["metadata"]["name"] = "vpa-recommender-b"
deployment["metadata"].setdefault("labels", {})["app"] = "vpa-recommender-b"
deployment["spec"]["selector"] = {"matchLabels": {"app": "vpa-recommender-b"}}
deployment["spec"]["template"]["metadata"]["labels"] = {"app": "vpa-recommender-b"}
container = deployment["spec"]["template"]["spec"]["containers"][0]
container["args"] = container.get("args", []) + ["--recommender-name=vpa-recommender-b"]
deployment["spec"]["replicas"] = 0
print(json.dumps(deployment))' | kubectl apply -f - >"$OUT/logs/vpa-b.log" 2>&1 || fail_setup "creating vpa-recommender-b"
fi

# --- wait-for-T init container on both (T and each one's advance come from env vars)
init_patch() {  # init_patch <deploy>
  ks patch deploy "$1" --type=strategic -p '{"spec":{"template":{"spec":{"initContainers":[{"name":"wait-t",
    "image":"'"$IMG_INIT"'","imagePullPolicy":"IfNotPresent","env":[{"name":"T","value":"0"},{"name":"ADVANCE","value":"0"}],
    "command":["sh","-c","target=$((T - ADVANCE)); while [ \"$(date +%s)\" -lt \"$target\" ]; do sleep 0.05; done; echo released $(date +%s)"]}]}}}}'
}
init_patch "$A" || fail_setup "init container on $A"
init_patch "$B" || fail_setup "init container on $B"

# vpa-updater: --min-replicas=1 (no effect in Off mode)
ks patch deploy vpa-updater --type=json -p "[$(args_add vpa-updater --min-replicas=1)]" || fail_setup "patching vpa-updater"
ks rollout status deploy/vpa-updater --timeout=300s || fail_setup "vpa-updater not ready"

# --- VPA objects (both objects of each Deployment together), already during setup
start_bg objs bash -c "'$HERE/create_vpa_objects.sh' '$B' '$A_REC' '$POL' >'$OUT/logs/objs.log' 2>&1" || fail_setup "objs did not start"
log "object creation (A and B) started"

# --- images of both on the node (kubelet pulls the main image only after the init container: pulling after T would delay one)
for rec in "$A" "$B"; do
  image=$(ks get deploy "$rec" -o jsonpath='{.spec.template.spec.containers[0].image}')
  minikube image pull "$image" >>"$OUT/logs/pull.log" 2>&1 || fail_setup "pull of $rec image ($image)"
done

# --- start both at the same T; B advances OFFSET_B s
T=$(( $(date +%s) + WAIT_T ))
ks set env deploy/"$A" -c wait-t T="$T" ADVANCE=0 >/dev/null || fail_setup "env of $A"
ks set env deploy/"$B" -c wait-t T="$T" ADVANCE="$OFFSET_B" >/dev/null || fail_setup "env of $B"
ks scale deploy "$A" "$B" --replicas=1 || fail_setup "scaling both to 1"
echo "$T" >"$OUT/T.txt"
log "both start at T = $(date -u -d @"$T" +%FT%TZ) (B advanced $OFFSET_B s)"
ks rollout status deploy/"$A" --timeout=600s || fail_setup "$A not ready"
ks rollout status deploy/"$B" --timeout=600s || fail_setup "$B not ready"

# Checks the final setup of both recommenders; sets $reason and returns 1 on the first problem.
check_setup() {
  local rec pod_json requests
  for rec in "$A" "$B"; do
    [ "$(ks get pod -l "app=$rec" --field-selector=status.phase=Running -o name | wc -l)" -eq 1 ] ||
      { reason="not exactly one $rec pod"; return 1; }
    pod_json=$(ks get pod -l "app=$rec" --field-selector=status.phase=Running -o json)
    case "$pod_json" in *'"--v=3"'*) ;; *) reason="$rec without --v=3"; return 1 ;; esac
    case "$pod_json" in *livenessProbe*) reason="$rec with liveness probe"; return 1 ;; esac
    case "$pod_json" in *wait-t*) ;; *) reason="$rec without the wait init container"; return 1 ;; esac
    requests=$(ks get pod -l "app=$rec" --field-selector=status.phase=Running \
      -o jsonpath='{.items[0].spec.containers[0].resources.requests.cpu}/{.items[0].spec.containers[0].resources.requests.memory}')
    [ "$requests" = "$REC_REQ_CPU/$REC_REQ_MEM" ] || { reason="$rec with request $requests"; return 1; }
  done
  [ "$B" = vpa-recommender-b ] && { case "$(ks get deploy "$B" -o json)" in *--recommender-name=vpa-recommender-b*) ;;
    *) reason="$B without --recommender-name"; return 1 ;; esac; }
  [ "$B" = vhape-recommender ] && { kubectl get vhapepolicy "$POL" >/dev/null 2>&1 || { reason="$POL missing"; return 1; }; }
  [ -n "$INTERVAL_B" ] && { case "$(ks get deploy "$B" -o json)" in *--recommender-interval=$INTERVAL_B*) ;;
    *) reason="$B without --recommender-interval=$INTERVAL_B"; return 1 ;; esac; }
  [ "$A" = tiny-recommender ] && { [ "$(ks get pod -l app=vpa-recommender --field-selector=status.phase=Running -o name | wc -l)" -eq 0 ] ||
    { reason="Klue's vpa-recommender running together with Tiny"; return 1; }; }
  case "$(ks get pod -l app=vpa-updater --field-selector=status.phase=Running -o jsonpath='{.items[*].spec.containers[0].args}')" in
    *--min-replicas=1*) ;; *) reason="vpa-updater without --min-replicas=1"; return 1 ;; esac
}
for attempt in $(seq 24); do check_setup && break; sleep 5; done   # up to 2 min
check_setup || fail_setup "$reason"
for rec in "$A" "$B"; do
  pod=$(ks get pod -l "app=$rec" --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}')
  echo "$rec $pod $(ks logs "$pod" -c wait-t 2>/dev/null)" >>"$OUT/recommender-pods.txt"
  start_bg "reclog-$rec" "$HERE/follow_recommender_log.sh" \
    "$OUT/logs/$rec-continuous.log" "$OUT/logs/reconnections-$rec.txt" "$pod" ||
    fail_setup "log of $rec did not start"
done
log "setup checked; init: $(tr '\n' ';' <"$OUT/recommender-pods.txt")"

# --- t0
log "waiting for 'Starting emulation.' (limit $T_START s)"
limit=$((SECONDS + T_START))
until line=$(grep -n -m1 'Starting emulation\.' /tmp/emulation.log 2>/dev/null); do
  emu_alive || fail_setup "emulation ended before 'Starting emulation'"
  [ "$SECONDS" -lt "$limit" ] || fail_setup "'Starting emulation' not seen in $T_START s"
  sleep 0.2
done
date -u +%FT%T.%3NZ >"$OUT/emulation-start.txt"
echo "$line" >"$OUT/emulation-start-line.txt"
echo "running" >"$OUT/status.txt"
log "Starting emulation seen; failures from now on are not retried"

start_bg collection bash -c "exec python3 '$HERE/collect_metrics.py' '$OUT/collection' >'$OUT/logs/collection.log' 2>&1" || fail "collector did not start"
start_bg events bash -c "exec kubectl get events -A --watch -o json >'$OUT/logs/events-watch.json' 2>'$OUT/logs/events-watch.err'" || fail "event watch did not start"
log "collector and event watch started"

limit=$((SECONDS + 300))
until new_dir=$(comm -13 "$OUT/klue-dirs-before.txt" <(ls -d "$KLUE"/output_csv_* 2>/dev/null) | head -1) && [ -n "$new_dir" ]; do
  [ "$SECONDS" -lt "$limit" ] || fail "Klue output_csv_* folder of this run did not appear in 300 s"
  sleep 5
done
echo "$new_dir" >"$OUT/klue-dir.txt"
log "Klue folder: $new_dir"

# --- phase between the two recommenders ("Recommender Run" lines of A and B, last cycles)
sleep 120
python3 - "$OUT/logs/$A-continuous.log" "$OUT/logs/$B-continuous.log" >"$OUT/phase.txt" <<'PY'
import sys, re
from datetime import datetime
def cycle_times(log_file):
    times = []
    for line in open(log_file):
        if "Recommender Run" in line and line[:4].isdigit():
            timestamp = re.sub(r"(\.\d{6})\d+", r"\1", line.split()[0].replace("Z", "+00:00"))
            times.append(datetime.fromisoformat(timestamp).timestamp())
    return sorted(set(times))
cycles_a, cycles_b = cycle_times(sys.argv[1]), cycle_times(sys.argv[2])
# for each of the last 5 cycles of A, the offset of the closest cycle of B
offsets = [min(cycles_b, key=lambda b: abs(b - a)) - a for a in cycles_a[-5:]] if cycles_a and cycles_b else []
print(f"cycles A {len(cycles_a)} B {len(cycles_b)}; B - A in the last cycles (s): {[round(x, 2) for x in offsets]}")
PY
log "phase: $(cat "$OUT/phase.txt")"
for name in objs collection events "reclog-$A" "reclog-$B"; do
  [ -n "$(session_processes "$(cat "$OUT/pids/$name.sid")")" ] || fail "$name stopped right after starting"
done
log "emulation running until stop_emulation.sh"
