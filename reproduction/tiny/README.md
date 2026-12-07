# Tiny Autoscalers, the baseline of the `sma` heuristic

Tiny Autoscalers (Zhao and Uta, *Tiny Autoscalers for Tiny Workloads: Dynamic CPU Allocation for Serverless
Functions*, CCGrid 2022) replaces the recommender of a 2021 VPA release with moving-average predictors. Its
`serverless-recommender` is the baseline of the `sma` heuristic of VHAPE. This directory holds its code, the changes
that make it run on current Kubernetes, the script that builds its image, and the manifests that run it. The
experiments use the published image, `vtexlsd/tiny-serverless-recommender:paper`, and the emulation scripts deploy it,
so this README matters to whoever wants to inspect, rebuild or deploy Tiny on its own.

`serverless-recommender/` is the Tiny code of `ZhaoNeil/On-Demand-Resizing` at the commit in
[`versions.env`](../versions.env), with two of the changes below applied. The original repository has no license file.
The files derived from the VPA keep their Apache 2.0 headers, and the Tiny code is included, for reproducibility and
with credit to its authors, unmodified apart from the changes described here.

## Changes for current Kubernetes

Tiny was written on top of the VPA release `kubernetes/autoscaler@b03f204804c9`, from the Kubernetes 1.18 era. Running
it on a current cluster (the experiments used Kubernetes 1.37.0) took four small changes, and none of them touches the
recommendation heuristic.

Each change is marked in the code by a comment that starts with `compat patch (harness only)`: *compat patch* because
it makes Tiny compatible with current Kubernetes, and *harness only* because it only serves to run Tiny in the
experiments, leaving its recommendations as they were. `build.sh` looks for this marker in the four changed files and
stops if one is missing, so it never builds a recommender without the changes.

Where each change is applied depends on where its code lives. Tiny's own code, the recommender, is copied into this
repository in `serverless-recommender/`; the rest of the VPA release it runs on is downloaded by `build.sh` at build
time.

- Changes 1 and 4 are in Tiny's code, so they are applied directly in `serverless-recommender/`.
  `patches/tiny-code.patch` records them: reverse-applying it gives back Tiny's original code byte for byte.
- Changes 2 and 3 are in the downloaded VPA release, so they are kept in `patches/vpa-base.patch`, which `build.sh`
  applies after the download.

**1 and 2: no CronJob informer.** At startup the recommender waits for one informer per controller kind, and the
CronJob informer uses `batch/v1beta1`, which Kubernetes 1.25 removed, so the recommender would wait forever. The
informer is removed from `pkg/recommender/input/controller_fetcher/controller_fetcher.go` (change 1) and from
`pkg/target/fetcher.go` (change 2).

**3: recommendations written to the `status` subresource.** Current VPA CRDs accept changes to `status` only through
the `/status` endpoint of the object, and drop them silently elsewhere. Tiny wrote its recommendations to the object
itself, where they were lost; the change in `pkg/utils/vpa/api.go` sends them to `/status`, which needs the role in
[`deploy/tiny-status-rbac.yaml`](deploy/tiny-status-rbac.yaml).

**4: objects with the `vhape/policy` annotation are skipped.** The 2021 VPA API has no `spec.recommenders`, so Tiny
serves every VerticalPodAutoscaler object in the cluster. The change in `pkg/recommender/input/cluster_feeder.go`
makes it skip the objects annotated with `vhape/policy`, which lets Tiny share a cluster with VHAPE (suite 2) and with
the upstream VPA (suite 3); the [main README](../README.md#the-environment) explains how the objects are marked.

## Building the image

`build.sh` fetches the VPA release, replaces its recommender with `serverless-recommender/`, applies the VPA changes
and builds the image with Tiny's own Dockerfile. It needs git, Go (the experiments used the version in
[`versions.env`](../versions.env)) and Docker. The image is named `tiny-serverless-recommender:repro`, or the name
passed as the script's only argument (`build.sh <image>`):

```bash
reproduction/tiny/build.sh
```

`run_experiment.py` deploys Tiny with the manifests in `deploy/`. To run a rebuilt image, change `image` in them.
