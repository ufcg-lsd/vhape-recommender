# Enabling VHAPE metrics collection

This guide explains how to export VHAPE recommendations as Prometheus metrics, so they can be collected by Prometheus, VictoriaMetrics or any other Prometheus-compatible monitoring stack.

The VHAPE Recommender serves its recommendations on its own `/metrics` endpoint, next to the metrics inherited from the upstream VPA recommender. No extra component is needed.

## Prerequisites

You need:

- the VHAPE Recommender installed, as described in [VHAPE Recommender installation](recommender-installation.md);
- a Prometheus-compatible collector running in the cluster (for example Prometheus or `vmagent`).

## Exported metrics

| Metric | Source field |
|---|---|
| `vhape_recommender_recommendation_target` | `status.recommendation.containerRecommendations[].target` |
| `vhape_recommender_recommendation_lowerbound` | `status.recommendation.containerRecommendations[].lowerBound` |
| `vhape_recommender_recommendation_upperbound` | `status.recommendation.containerRecommendations[].upperBound` |

The values are recorded after post-processing, so they match what is written to the VPA status.

Each metric is exported twice per container, once per resource, with the following labels:

| Label | Value |
|---|---|
| `resource` | `cpu` or `memory` |
| `unit` | `core` for CPU, `byte` for memory |
| `namespace` | namespace of the VPA object |
| `verticalpodautoscaler` | name of the VPA object |
| `target_api_version`, `target_kind`, `target_name` | the workload referenced by `spec.targetRef` |
| `container` | container name |

Values are in base units: cores for CPU and bytes for memory, the same units used by kube-state-metrics for requests and usage.

### Workload policy

`vhape_recommender_workload_policy_info` tells which VhapePolicy each workload uses, as read from the `vhape/policy` annotation of its VPA. It always has the value `1` and has these labels:

| Label | Value |
|---|---|
| `namespace` | namespace of the VPA object |
| `verticalpodautoscaler` | name of the VPA object |
| `target_api_version`, `target_kind`, `target_name` | the workload referenced by `spec.targetRef` |
| `policy` | value of the `vhape/policy` annotation |

It is exported for every VPA with the annotation, even before it has a recommendation. VPAs without the annotation have no series.

### Policy spec

The spec of every `VhapePolicy` in the cluster is exported too, including policies that no VPA references. The values are read from the recommender's cache on each scrape, so they follow edits immediately, and the series of a deleted policy disappear.

| Metric | Labels | Value |
|---|---|---|
| `vhape_recommender_policy_generation` | `policy` | `metadata.generation` of the policy |
| `vhape_recommender_policy_manage_hpa` | `policy` | `1` when `spec.manageHpa` is true, `0` otherwise |
| `vhape_recommender_policy_heuristic_parameter_info` | `policy`, `resource`, `heuristic`, `parameter`, `value` | always `1`; one series per parameter of the resource's `scalingHeuristic` |
| `vhape_recommender_policy_scaling_rule_parameter_info` | `policy`, `resource`, `rule`, `index`, `parameter`, `value` | always `1`; one series per parameter of a scaling rule, where `index` is its position in `scalingRules` |

`heuristic`, `rule`, `parameter` and `value` are exported exactly as written in the spec, with no conversion. For example, this policy:

```yaml
spec:
  resources:
    memory:
      scalingHeuristic:
        percentile-hysteresis:
          percentile: 0.93
          slidingWindow: 24h
      scalingRules:
        - request-floor:
            value: "80%"
```

is exported as:

```
vhape_recommender_policy_heuristic_parameter_info{policy="default", resource="memory", heuristic="percentile-hysteresis", parameter="percentile", value="0.93"} 1
vhape_recommender_policy_heuristic_parameter_info{policy="default", resource="memory", heuristic="percentile-hysteresis", parameter="slidingWindow", value="24h"} 1
vhape_recommender_policy_scaling_rule_parameter_info{policy="default", resource="memory", rule="request-floor", index="0", parameter="value", value="80%"} 1
```

Since the values are labels, editing a parameter replaces its series with a new one.

## Configure scraping

The recommender chart controls the endpoint through two values:

| Value | Default | Description |
|---|---|---|
| `metrics.port` | `8942` | Port of the `/metrics` endpoint. |
| `metrics.scrape` | `true` | Adds the `prometheus.io/*` annotations to the Pod. |

With `metrics.scrape` enabled, collectors that discover Pods through annotations, such as the usual `kubernetes-pods` job in Prometheus and `vmagent`, pick the recommender up with no extra setup.

With the Prometheus Operator, create a `PodMonitor` instead. The VictoriaMetrics Operator converts it into a `VMPodScrape` automatically.

```yaml
apiVersion: monitoring.coreos.com/v1
kind: PodMonitor
metadata:
  name: vhape-recommender
  namespace: kube-system
spec:
  selector:
    matchLabels:
      app: vhape-recommender
  podMetricsEndpoints:
    - port: metrics
      interval: 60s
```

## Verify

Check that the metrics are exposed:

```bash
kubectl port-forward -n kube-system deploy/vhape-recommender 8942:8942 >/dev/null 2>&1 & PF=$!
sleep 3
curl -s localhost:8942/metrics | grep vhape_recommender_recommendation
kill $PF
```

Then check that your collector is scraping it. With the `kubernetes-pods` job, the Pod labels become series labels:

```promql
up{app="vhape-recommender"}
```

A value of `1` means the last scrape succeeded.

Two behaviors are expected and do not indicate a problem:

- **No series at all** while no VPA has a recommendation yet.
- **`target`, `lowerbound` and `upperbound` with identical values** right after a VPA is created. Until the policy's `minimumCoverageWindow` is reached, the recommender falls back to the container's current request for all three fields. They diverge once enough samples are collected. See [Recommendations stay equal to current requests](recommender-guide.md#recommendations-stay-equal-to-current-requests).

## Troubleshooting

### The collector does not show the target

Confirm the discovery annotations are present on the Pod:

```bash
kubectl get pods -n kube-system -l app=vhape-recommender -o jsonpath='{.items[0].metadata.annotations}'
```

If they are missing, check that `metrics.scrape` is enabled in the chart values. If they are present, check whether your collector discovers Pods through annotations at all. If it uses the Prometheus Operator, create the `PodMonitor` shown in [Configure scraping](#configure-scraping).
