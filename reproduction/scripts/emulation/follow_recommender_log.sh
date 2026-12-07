#!/usr/bin/env bash
# Continuous log of a recommender pod (with --v=3 the kubelet log file rotates every ~5 MB and a log saved at the end
# loses cycles). Follows the pod with --timestamps; if the stream drops (rotation, apiserver failure), reconnects from
# shortly before the drop (lines of the same second may repeat: deduplicate in the analysis) and records it.
# Usage: follow_recommender_log.sh <log_file> <reconnections_file> <pod>
set -u
LOG=$1 REC=$2 POD=$3
since=""
while true; do
  if [ -z "$since" ]; then
    kubectl -n kube-system logs -f --timestamps "$POD" >>"$LOG" 2>>"$REC.err"
  else
    kubectl -n kube-system logs -f --timestamps --since-time="$since" "$POD" >>"$LOG" 2>>"$REC.err"
  fi
  rc=$?
  since=$(date -u -d '-3 seconds' +%FT%TZ)   # 3 s before the drop: better to repeat lines than to lose them
  echo "$(date -u +%FT%T.%3NZ) stream ended (code $rc); reconnecting since $since" >>"$REC"
  sleep 2
done
