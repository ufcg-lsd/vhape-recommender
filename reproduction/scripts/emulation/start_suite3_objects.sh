#!/usr/bin/env bash
# Suite 3, VHAPE side: waits for Klue's VPA setup, turns off its vpa-recommender, sets --min-replicas=1 on the
# vpa-updater, installs the VHAPE recommender (helm) and the given policies, then runs the object script.
# Usage: start_suite3_objects.sh "<extra helm args>" "<policies>" <object script> <args...>
#   e.g. start_suite3_objects.sh "" "sma-policy vpa-policy" $REPO/reproduction/experiments/suite-3/create-vpa-objects.sh vhape '.*'
set -uo pipefail
EXTRA=$1 POLICIES=$2; shift 2
cd "${REPO:-$HOME/vhape-heuristics}" || exit 1
log() { echo "$(date -u +%FT%TZ) $*"; }
log "waiting for Klue's vpa-updater"
until kubectl -n kube-system rollout status deploy/vpa-updater --timeout=10s >/dev/null 2>&1; do sleep 5; done
log "vpa-updater ready"
kubectl -n kube-system scale deploy vpa-recommender --replicas=0 || { log "ERROR scaling vpa-recommender to 0"; exit 1; }
# --min-replicas=1: append to the args list if it exists, otherwise create it (Klue's updater has no args)
if [ -n "$(kubectl -n kube-system get deploy vpa-updater -o jsonpath='{.spec.template.spec.containers[0].args}')" ]; then
  op='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--min-replicas=1"}]'
else
  op='[{"op":"add","path":"/spec/template/spec/containers/0/args","value":["--min-replicas=1"]}]'
fi
kubectl -n kube-system patch deploy vpa-updater --type=json -p "$op" || { log "ERROR patching vpa-updater"; exit 1; }
kubectl -n kube-system rollout status deploy/vpa-updater --timeout=180s || { log "ERROR: vpa-updater not ready"; exit 1; }
args=$(kubectl -n kube-system get pod -l app=vpa-updater --field-selector=status.phase=Running -o jsonpath='{.items[*].spec.containers[0].args}')
case "$args" in *--min-replicas=1*) log "vpa-updater checked: $args" ;; *) log "ERROR: vpa-updater pod without --min-replicas=1 ($args)"; exit 1 ;; esac
eval helm upgrade --install vhape-recommender vertical-pod-autoscaler/charts/vhape-recommender --namespace kube-system \
  --set image.tag=paper --set image.pullPolicy=Always $EXTRA --wait --timeout 10m || { log "ERROR installing VHAPE"; exit 1; }
for policy in $POLICIES; do
  kubectl apply -f "reproduction/policies/$policy.yaml" || { log "ERROR applying policy $policy"; exit 1; }
done
kubectl -n kube-system get pod -l app=vhape-recommender -o jsonpath='{..imageID}{"\n"}'
date -u +%FT%TZ > ~/objs-start.txt
log "VHAPE ready, starting the object script: $*"
exec "$@"
