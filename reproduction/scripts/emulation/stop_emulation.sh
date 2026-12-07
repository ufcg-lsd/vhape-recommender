#!/usr/bin/env bash
# Stops a run started by start_emulation.sh: saves logs and cluster state, stops Klue right after a complete CSV
# write cycle, stops the collector, event watch and recommender logs (by session), checks nothing is left running
# and that every Klue CSV ends with a complete line. Does not delete the cluster or the Klue output folder.
# Usage: stop_emulation.sh <out_dir>      Exit: 0 ok; 20 failure
set -uo pipefail
HERE=$(dirname "$(realpath "$0")")
source "$HERE/common.sh"
OUT=$(realpath -m "${1:?usage: stop_emulation.sh <out_dir>}")
[ -s "$OUT/emulation-start.txt" ] && [ -s "$OUT/klue-dir.txt" ] || { echo "$OUT is not a started run" >&2; exit 20; }
KDIR=$(cat "$OUT/klue-dir.txt")
log "stopping"
echo "stopping" >"$OUT/status.txt"

# --- state and logs, with the cluster still running
{ chronyc tracking; echo; free -m; echo; df -h "$HOME" /tmp; } >"$OUT/vm-end.txt" 2>&1
kubectl get pods -A -o wide >"$OUT/logs/pods-end.txt" 2>&1
kubectl get pods -A -o json >"$OUT/logs/pods-end.json" 2>&1
kubectl get events -A -o json >"$OUT/logs/events-end.json" 2>&1
for deployment in vpa-recommender vhape-recommender vpa-recommender-b tiny-recommender vpa-updater metrics-server; do
  ks get "deploy/$deployment" >/dev/null 2>&1 || continue
  ks logs "deploy/$deployment" >"$OUT/logs/$deployment.log" 2>&1
  ks logs "deploy/$deployment" --previous >"$OUT/logs/$deployment-previous.log" 2>/dev/null ||
    rm -f "$OUT/logs/$deployment-previous.log"
done
ks logs kube-controller-manager-minikube >"$OUT/logs/kube-controller-manager.log" 2>&1

# --- Klue: stop right after a complete write cycle. Klue sleeps 60 s, logs "Collecting: <start> → <end>" and appends
# the new window to each CSV, one file at a time. Wait for a new "Collecting:", then for every CSV to be written after
# it and stay unchanged for 3 s.
n0=$(grep -c 'Collecting: ' /tmp/emulation.log)
limit=$((SECONDS + 180)); stop_reason="complete cycle"
until [ "$(grep -c 'Collecting: ' /tmp/emulation.log)" -gt "$n0" ]; do
  [ "$SECONDS" -lt "$limit" ] || { stop_reason="no new cycle in 180 s"; break; }
  sleep 0.5
done
mark=$(date +%s.%N)
while [ "$stop_reason" = "complete cycle" ]; do
  old=$(find "$KDIR" -maxdepth 1 -name '*.csv' ! -newermt "@$mark" | wc -l)
  newest=$(find "$KDIR" -maxdepth 1 -name '*.csv' -printf '%T@\n' | sort -n | tail -1)
  age=$(python3 -c "import time; print(time.time() - float('${newest:-0}'))")
  [ "$old" -eq 0 ] && python3 -c "import sys; sys.exit(0 if $age >= 3 else 1)" && break
  [ "$SECONDS" -lt "$limit" ] || { stop_reason="cycle did not finish in 180 s ($old CSVs without the new window)"; break; }
  sleep 0.5
done
[ "$stop_reason" = "complete cycle" ] || log "WARNING: $stop_reason; stopping anyway"
echo "$stop_reason" >"$OUT/klue-stop.txt"
log "stopping Klue ($stop_reason)"
left=""
stop_session "$(cat "$OUT/pids/emu.sid")" || left+=" emu"
screen -S emu -X quit 2>/dev/null
for sid_file in "$OUT"/pids/*.sid; do  # objs, collection, events and the recommender logs (reclog-<name>)
  name=$(basename "$sid_file" .sid)
  [ "$name" = emu ] && continue
  stop_session "$(cat "$sid_file" 2>/dev/null)" || left+=" $name"
done
sleep 3
klue_left=$(klue_processes | tr '\n' ' ')
[ -z "$klue_left" ] || left+=" klue($klue_left)"
[ -z "$left" ] || fail "processes still alive:$left"
log "Klue, objects, collector, events and recommender logs stopped"

cp /tmp/emulation.log "$OUT/logs/emulation.log" || fail "copying emulation.log"

# --- Klue CSVs complete: each file ends with a newline
ls -la --time-style=full-iso "$KDIR" >"$OUT/klue-files.txt"
bad=""
for csv_file in "$KDIR"/*.csv; do
  [ -s "$csv_file" ] && [ "$(tail -c1 "$csv_file" | od -An -c | tr -d ' ')" = '\n' ] || bad+=" $(basename "$csv_file")"
done
[ -z "$bad" ] || fail "Klue CSVs without a complete last line:$bad"
ls "$KDIR"/*target*.csv >/dev/null 2>&1 || fail "Klue folder without the target CSV"

echo "stopped" >"$OUT/status.txt"
log "done; Klue folder $KDIR"
