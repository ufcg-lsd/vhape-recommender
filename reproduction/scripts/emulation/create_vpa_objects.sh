#!/usr/bin/env bash
# Two recommenders in one cluster: creates TWO VerticalPodAutoscaler objects (updateMode Off) per Deployment.
#   A: name = <deployment>, spec.recommenders [<A_REC>] or none (default VPA recommender)
#   B: name = <deployment>--b, spec.recommenders [<B>]
#      B = vhape-recommender: also gets the VHAPE labels and the vhape/policy annotation (<POLICY>)
#      B = vpa-recommender-b: second upstream VPA (VPA x VPA control)
# A_REC = "tiny" for Tiny (it ignores the field and skips objects with vhape/policy). Both objects of a Deployment go
# in the same kubectl apply. Runs forever (every 2 s), creating whatever is missing. Skips kube-system and monitoring.
# Usage: create_vpa_objects.sh <vhape-recommender|vpa-recommender-b> [A_REC] [POLICY (default vpa-policy)]
set -uo pipefail
B=${1:?usage: create_vpa_objects.sh <vhape-recommender|vpa-recommender-b> [A_REC] [POLICY]}
A_REC=${2:-}
POL=${3:-vpa-policy}
case "$B" in vhape-recommender | vpa-recommender-b) ;; *) echo "invalid B: $B" >&2; exit 1 ;; esac
SKIP=" kube-system monitoring "
err=$(mktemp); trap 'rm -f "$err"' EXIT
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }
list() {
  kubectl get "$1" --all-namespaces --no-headers -o custom-columns="$2" 2>"$err" ||
    { log "error listing $1: $(tr '\n' ' ' <"$err")" >&2; return 1; }
}
vpa_object() {  # vpa_object <ns> <object name> <deployment> <uid> <recommender or empty>
  local meta="" spec=""
  if [ -n "$5" ]; then
    spec="  recommenders: [{name: $5}]"
    [ "$5" = vhape-recommender ] && meta="  labels: {app.kubernetes.io/managed-by: vhape-watcher, autoscaling.vhape.io/recommender: vhape-recommender}
  annotations: {vhape/policy: $POL}"
  fi
  cat <<YAML
---
apiVersion: autoscaling.k8s.io/v1
kind: VerticalPodAutoscaler
metadata:
  name: $2
  namespace: $1
$meta
  ownerReferences:
  - {apiVersion: apps/v1, kind: Deployment, name: $3, uid: $4, controller: true}
spec:
$spec
  targetRef: {apiVersion: apps/v1, kind: Deployment, name: $3}
  updatePolicy: {updateMode: "Off"}
  resourcePolicy:
    containerPolicies:
    - containerName: "*"
      controlledValues: RequestsOnly
YAML
}
log "creating object pairs (Off): A = ${A_REC:-default}, B = $B (policy $POL)"
while true; do
  if objects=$(list verticalpodautoscalers NS:.metadata.namespace,N:.metadata.name) &&
    deployments=$(list deployments NS:.metadata.namespace,N:.metadata.name,U:.metadata.uid); then
    existing=" $(awk '{printf "%s/%s ", $1, $2}' <<<"$objects")"
    batch="" sent=""
    while read -r namespace deployment uid; do
      [ -n "$namespace" ] || continue
      case "$SKIP" in *" $namespace "*) continue ;; esac
      has_a=0; has_b=0
      case "$existing" in *" $namespace/$deployment "*) has_a=1 ;; esac
      case "$existing" in *" $namespace/$deployment--b "*) has_b=1 ;; esac
      if [ $has_a = 0 ]; then
        batch+="$(vpa_object "$namespace" "$deployment" "$deployment" "$uid" "$A_REC")"$'\n'
        sent+="$namespace/$deployment "
      fi
      if [ $has_b = 0 ]; then
        batch+="$(vpa_object "$namespace" "$deployment--b" "$deployment" "$uid" "$B")"$'\n'
        sent+="$namespace/$deployment--b "
      fi
    done <<<"$deployments"
    if [ -n "$batch" ]; then
      kubectl apply -f - <<<"$batch" >/dev/null 2>"$err" || log "error creating objects: $(tr '\n' ' ' <"$err")"
      log "sent $(wc -w <<<"$sent") objects"
    fi
  fi
  sleep 2
done
