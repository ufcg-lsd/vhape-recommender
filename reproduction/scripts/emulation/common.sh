# Shared settings and helpers for start_emulation.sh, stop_emulation.sh and package_run.sh. Use with "source".
# Exit codes: 0 ok; 10 setup failure (before "Starting emulation", safe to retry);
# 20 failure after "Starting emulation" or while stopping (do not retry automatically); 30 VM not ready.

KLUE=${KLUE:-$HOME/klue}                      # Klue checkout (with its venv)
REPO=${REPO:-$HOME/vhape-heuristics}          # VHAPE repository (charts, policies, Tiny manifests)
TRACE_DIR=${TRACE_DIR:-}                      # folder with the Klue emulation input (required by start_emulation.sh)

log() { echo "$(date -u +%FT%T.%3NZ) $*" | tee -a "$OUT/run.log"; }
fail_setup() { log "SETUP ERROR: $*"; echo "setup_failed $*" >"$OUT/status.txt"; exit 10; }
fail() { log "ERROR: $*"; echo "failed $*" >"$OUT/status.txt"; exit 20; }
ks() { kubectl -n kube-system "$@"; }

# PIDs whose working directory is inside Klue (main.py, port-forward, ...), excluding this shell.
klue_processes() {
  local p c
  for p in /proc/[0-9]*; do
    c=$(readlink "$p/cwd" 2>/dev/null) || continue
    case "$c" in "$KLUE"|"$KLUE"/*) [ "${p#/proc/}" != "$$" ] && echo "${p#/proc/}" ;; esac
  done
}

# Live PIDs of a session (setsid / screen window).
session_processes() { ps -eo pid=,sid= | awk -v s="$1" '$2 == s {print $1}'; }

# Stops a whole session: TERM, up to 30 s, then KILL. Returns 1 if anything is left.
stop_session() {
  local sid=$1 i
  [ -n "$sid" ] || return 0
  [ -n "$(session_processes "$sid")" ] || return 0
  pkill -TERM -s "$sid" 2>/dev/null
  for i in $(seq 30); do [ -z "$(session_processes "$sid")" ] && return 0; sleep 1; done
  pkill -KILL -s "$sid" 2>/dev/null; sleep 2
  [ -z "$(session_processes "$sid")" ]
}

# Starts a command in its own session, in the background; writes the SID to $OUT/pids/<name>.sid.
start_bg() {
  local name=$1; shift
  setsid "$@" </dev/null >>"$OUT/logs/$name.out" 2>&1 &
  # without job control the child is not a group leader, so setsid does not fork: the PID is the new SID
  echo $! >"$OUT/pids/$name.sid"
  sleep 0.5
  [ -s "$OUT/pids/$name.sid" ]
}

# Is the VM clean (no cluster, no previous run)? Prints the reason and returns 1 if not.
vm_clean() {
  local s
  s=$(screen -ls 2>/dev/null | grep -E '[0-9]+\.(emu|objs|collection)' || true)
  [ -z "$s" ] || { echo "old screen sessions: $s"; return 1; }
  s=$(klue_processes | tr '\n' ' ')
  [ -z "$s" ] || { echo "Klue processes alive: $s"; return 1; }
  s=$(pgrep -af 'collect_metrics.py|follow_recommender_log.sh|kubectl .*logs -f|kubectl .*get events' | grep -v "^$$ " || true)
  [ -z "$s" ] || { echo "old collectors alive: $s"; return 1; }
  s=$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -x minikube || true)
  [ -z "$s" ] || { echo "minikube container exists"; return 1; }
  [ -z "$(minikube profile list -o json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("valid") or "")' 2>/dev/null)" ] ||
    { echo "minikube profile exists"; return 1; }
}
