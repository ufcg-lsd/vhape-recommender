# Reproducibility scripts

Scripts used to run the emulations and to produce the tables and figures of the paper.
The emulation input (the workload description used by Klue) is not included.

```
emulation/   start, monitor and stop one emulation (run on the VM)
analysis/    turn the collected data into comparison numbers and plot inputs
plots/       figures and tables (R)
```

## Scripts

| Script | What it does |
|---|---|
| `emulation/start_emulation.sh` | Starts one emulation: creates the cluster, starts Klue and both recommenders at the same instant, VPA objects, collector and logs. |
| `emulation/common.sh` | Shared settings and helpers of the emulation scripts. |
| `emulation/create_vpa_objects.sh` | Creates two VPA objects (Off) per Deployment, one for each recommender. |
| `emulation/collect_metrics.py` | Collects metrics-server samples, HPA status and VPA recommendations every second. |
| `emulation/follow_recommender_log.sh` | Keeps a continuous log of a recommender pod, reconnecting if the stream drops. |
| `emulation/stop_emulation.sh` | Saves logs and cluster state, stops Klue after a complete write cycle and stops all collectors. |
| `emulation/check_validity.py` | Checks a stopped run: no restarts, no collection gaps, complete logs, clock in sync. |
| `emulation/package_run.sh` | Packs a stopped run and its Klue output into a `.tar.gz` with its sha256. |
| `emulation/start_suite3_objects.sh` | Suite 3, VHAPE side: turns off Klue's VPA, installs VHAPE and its policies, runs the object script. |
| `analysis/build_sequences.py` | Builds each side's sequence of distinct recommendations (six fields) in the first 48 h. |
| `analysis/compare_sequences.py` | Compares the k-th recommendation of the reference with the k-th of VHAPE (preservation table). |
| `analysis/extract_workload_series.py` | Extracts the series of the workload with most target changes, per suite. |
| `analysis/extract_cluster_total.py` | Sums the recommendations of all active workloads every 60 s. |
| `analysis/recommender_usage_per_pod.R` | Suite 3: CPU and memory used by each recommender pod. |
| `plots/plot_workloads.R` | Figure: target over time of one workload per suite (4 panels, normalized). |
| `plots/plot_cluster.R` | Figure: sum of active targets in the cluster (3 panels, normalized). |
| `plots/plot_resource_usage.R` | Figure: Suite 3 resource usage, VPA + Tiny vs VHAPE (5-min means by default). |
| `plots/table_resource_usage.R` | Table: Suite 3 mean, P95 and maximum usage, and the reduction with VHAPE. |

## Requirements

- VM with docker, minikube, kubectl, helm, screen, chrony, Python 3 (with PyYAML) and R (data.table, ggplot2).
- Klue checked out in `~/klue` (with its `venv`), or set `KLUE`.
- This repository in `~/vhape-heuristics`, or set `REPO`.
- A folder with the emulation input, passed as `TRACE_DIR`.

## Suites 1 and 2: two recommenders in the same cluster

Both recommenders run side by side in one cluster, reading the same metrics, with VPA objects in `updateMode: Off`.
Each Deployment gets two objects: `<deployment>` for the reference (A) and `<deployment>--b` for VHAPE (B).
Both recommender pods are released by an init container at the same instant, so their cycles start together.

1. Start (the VM must be clean: no minikube cluster, no previous run):

   ```bash
   # Suite 1: VPA vs VHAPE (vpa-policy)
   PAR=vpa-vhape TRACE_DIR=<input> emulation/start_emulation.sh ~/runs/suite1
   # Suite 2: Tiny vs VHAPE (sma-policy, 1 s interval)
   PAR=tiny-vhape TRACE_DIR=<input> emulation/start_emulation.sh ~/runs/suite2
   ```

   The script creates the cluster, starts Klue, configures and starts both recommenders, creates the VPA objects
   (`create_vpa_objects.sh`) and starts the collector (`collect_metrics.py`) and the continuous recommender logs
   (`follow_recommender_log.sh`). It returns with the emulation running. Exit codes: 0 running, 10 setup failure
   (safe to retry), 20 failure after the emulation started, 30 VM not ready. Progress is in `run.log` and `status.txt`.

2. After 48 h, stop, check and pack:

   ```bash
   emulation/stop_emulation.sh ~/runs/suite1
   python3 emulation/check_validity.py ~/runs/suite1
   emulation/package_run.sh ~/runs/suite1
   ```

   Then copy `~/runs/suite1.tar.gz` out of the VM and delete the cluster (`minikube delete`).

## Suite 3: resource usage (VPA + Tiny vs a single VHAPE)

Two separate clusters, one per scenario, with the same input:

- **VPA + Tiny:** start the Klue emulation, remove the liveness probe of Klue's `vpa-recommender`, deploy Tiny
  (`reproduction/tiny/deploy/tiny-recommender-suite-3.yaml` and `tiny-status-rbac.yaml`), set `--min-replicas=1` on
  the `vpa-updater`, then run `reproduction/experiments/suite-3/create-vpa-objects.sh tiny-vpa '.*'`.
- **VHAPE:** start the Klue emulation and run
  `emulation/start_suite3_objects.sh "" "sma-policy vpa-policy" $REPO/reproduction/experiments/suite-3/create-vpa-objects.sh vhape '.*'`.

After 48 h, copy the Klue output folder (`~/klue/output_csv_*`) of each run.

## Analysis

```bash
# Recommendation preservation (one-to-one sequence comparison, all six fields)
python3 analysis/compare_sequences.py <run_dir> [workload_list]

# Plot inputs
python3 analysis/extract_workload_series.py <suite1_run> <suite2_run> <suite2_list> workload_series.csv
python3 analysis/extract_cluster_total.py <suite1_run> <suite2_run> <suite2_list> cluster_total.csv [suite1_list]

# Suite 3 usage per recommender pod (needs the external core_paper.R)
Rscript analysis/recommender_usage_per_pod.R <core_paper_dir> <vpa_tiny_klue_dir> <vhape_klue_dir> recommender_usage.csv
```

`<run_dir>` is the extracted run folder. A workload list has one `<namespace>/<deployment>` per line and restricts
the comparison to those workloads (Suite 2 uses only the short-lived workloads; Suite 1 can exclude them).
`build_sequences.py` is used by the other analysis scripts.

## Figures and tables

```bash
Rscript plots/plot_workloads.R workload_series.csv <out_dir>
Rscript plots/plot_cluster.R cluster_total.csv <out_dir>
Rscript plots/plot_resource_usage.R recommender_usage.csv <out_dir> [window_minutes]
Rscript plots/table_resource_usage.R recommender_usage.csv <out_dir>/resource_usage.tex
```

The workload and cluster figures are normalized (each panel divided by the reference's peak).
