# Reproducing the VHAPE experiments

This directory holds the material to reproduce the experiments of the VHAPE paper:

- [`scripts/`](scripts), the scripts that run the experiments and compare their results;
- [`tiny/`](tiny), the version of Tiny Autoscalers adapted to current Kubernetes;
- [`policies/`](policies), the two VhapePolicies of the experiments;
- [`versions.env`](versions.env), the pinned version of every component.

This README describes: the two heuristics added to VHAPE for the paper, the three experiment suites,
and the environment they ran in.

## The heuristics

VHAPE computes recommendations with *heuristics*, chosen per resource (CPU, memory) in a VhapePolicy. For the paper,
two heuristics were added to VHAPE, each reproducing one of the recommenders VHAPE is compared with: `sma` reproduces
Tiny Autoscalers, and `vpa` reproduces the recommender of the upstream VPA 1.6.0. Their code is in
`vertical-pod-autoscaler/pkg/recommender/logic/estimators/` of the `paper` branch of this repository.

### `sma`, from Tiny Autoscalers

Tiny Autoscalers recommends CPU with a simple moving average, `Predict_SMA(N, input)`, and the `sma` heuristic takes
the same two parameters. The paper uses Tiny's values:

```yaml
cpu:
  scalingHeuristic:
    sma:
      "N": 3
      input: 2
```

For memory, Tiny keeps the percentile estimator of the VPA, so [`sma-policy`](policies/sma-policy.yaml) uses the
`vpa` heuristic for memory.

### `vpa`, from the upstream VPA

The `vpa` heuristic computes recommendations the way the upstream VPA recommender does: it keeps a decaying histogram
of the usage of each container and recommends percentiles of it, plus a safety margin. Its parameters are the ones the
VPA recommender takes as command-line flags (the percentiles, the margin, the half-life of the histogram, among
others), and each one defaults to the value of its flag. An empty block therefore behaves as the stock VPA recommender,
and it is what [`vpa-policy`](policies/vpa-policy.yaml) uses for both resources:

```yaml
cpu:
  scalingHeuristic:
    vpa: {}
```

The [VhapePolicy CRD](../vertical-pod-autoscaler/charts/vhape-recommender/crds/vhapepolicy-crd.yaml) lists the
parameters. The heuristic reproduces the estimation of the VPA recommender with two differences: it ignores OOM
events, and it keeps the usage history in memory only, while the VPA also saves it in checkpoints that survive a
restart of the recommender.

## The experiment suites

The paper asks two questions. RQ1 asks whether VHAPE, running one of the new heuristics, publishes the same
recommendations as the recommender that heuristic reproduces. RQ2 asks how much CPU and memory a single VHAPE
recommender serving both heuristics uses, compared with the two original recommenders running side by side. Each
suite answers one question for one comparison, and all three replay the same trace of workloads.

Part of the trace is made of short-lived Deployments, like the serverless functions Tiny Autoscalers was designed for.
The paper calls them the *short-duration workloads*. Suites 2 and 3 need their list, a file with one
`<namespace>/<deployment>` per line, which is kept outside this repository like the trace.

**Suite 1: upstream VPA vs VHAPE `vpa` (RQ1).** The upstream VPA recommender 1.6.0 and VHAPE with `vpa-policy`
recommend for the same workloads, and their recommendations over time are compared, for every workload. Both run a
cycle every minute, their default.

**Suite 2: Tiny vs VHAPE `sma` (RQ1).** The same comparison for Tiny Autoscalers and VHAPE with `sma-policy`, for the
short-duration workloads. Both run a cycle every second, Tiny's default. The metrics-server measures usage once a
minute, so a new reading reaches the recommenders once a minute, and the SMA window (`N: 3, input: 2`, six readings)
covers about six minutes.

**Suite 3: Tiny and the upstream VPA together vs one VHAPE (RQ2).** VHAPE chooses the heuristic of each workload
through the policy named in its VerticalPodAutoscaler object, so a single VHAPE recommender can serve the
short-duration workloads with `sma-policy` and the others with `vpa-policy`. The same setup without VHAPE needs Tiny
for the short-duration workloads and the upstream VPA for the others, side by side. Suite 3 measures the CPU and memory
used by the recommender pods in each scenario. Every recommender runs a cycle every minute; Tiny is set to one minute in
its suite 3 manifest.

## The environment

In the paper, every suite ran on an emulated cluster: [Klue](https://github.com/ufcg-lsd/klue) replays the trace on a
minikube cluster inside a VM. Klue also installs the upstream VPA 1.6.0 (recommender, updater and admission
controller), the metrics-server and Prometheus, and the scripts turn that VPA into the recommenders of each suite.

Suites 1 and 2 compare recommendations, so both recommenders run in the same cluster and read the same metrics-server
samples. Each Deployment gets two VerticalPodAutoscaler objects: `<deployment>`, served by the baseline, and
`<deployment>--b`, served by VHAPE. The objects have `updateMode: Off`, so the recommendations are recorded and never
applied, and both recommenders see the same pods throughout the emulation. The two recommender pods are released at
the same instant, so each reading falls in the same cycle of both. A collector reads the recommendations from the
status of the objects every second.

Suite 3 measures the recommenders themselves, so each scenario runs in its own cluster, replaying the same trace: one
cluster with Tiny and the upstream VPA, and one with a single VHAPE recommender. The CPU and memory usage data of the
recommender pods come from the Prometheus that Klue installs.

When two recommenders share a cluster, each VerticalPodAutoscaler object has to be served by only one of them,
otherwise both would write their recommendations to the same object. Current VPA objects name the recommender that
serves them in `spec.recommenders`: the upstream VPA serves the objects that omit the field or list its own name, and
VHAPE serves the objects that list `vhape-recommender`, applying the VhapePolicy named in the `vhape/policy`
annotation.

Tiny is the exception. It is built on the VPA of 2021, which predates `spec.recommenders`, so it serves every object in
the cluster, including those meant for VHAPE or for the upstream VPA. We patched Tiny to skip the objects that carry
the `vhape/policy` annotation ([change 4](tiny/README.md#changes-for-current-kubernetes)), and marked the objects of
each suite accordingly:

- an object for VHAPE lists `vhape-recommender` and carries the annotation, so Tiny skips it;
- an object for Tiny has no `vhape/policy` annotation and lists `tiny` in its `spec.recommenders`; Tiny does not read the field, and the
upstream VPA leaves the object alone because it does not serve that name;
- in suite 3, an object for the upstream VPA has no `spec.recommenders` and carries the `vhape/policy` annotation only
to keep Tiny away; the upstream VPA ignores the annotation.

### Images

The experiments use published images, so nothing has to be built to run them:

| Recommender | Image | To rebuild it |
|---|---|---|
| VHAPE | `vtexlsd/vhape-recommender:paper` | [release guide](../vertical-pod-autoscaler/vhape-docs/release-guide.md), from the `paper` branch |
| Tiny Autoscalers | `vtexlsd/tiny-serverless-recommender:paper` | [`tiny/build.sh`](tiny/README.md#building-the-image) |
| upstream VPA 1.6.0 | `registry.k8s.io/autoscaling/vpa-*:1.6.0`, as installed by Klue | — |
