# Running the experiments

These scripts reproduce the emulations of the paper. This README follows a run from start to end: preparing the
machine, running each scenario and comparing the results of each suite. The [main README](../README.md)
describes what each suite compares.

## Preparing the machine

Each run takes a machine of its own, with room for a minikube cluster of 6 CPUs and 14 GB of memory. The machine
needs Docker, minikube, kubectl, Helm, Go, and Python 3 with PyYAML. It also needs Klue, from the repository and 
commit in [`versions.env`](../versions.env).

Klue installation:

```bash
git clone https://github.com/ufcg-lsd/klue.git ~/klue
cd ~/klue
git checkout 2771d52
git submodule update --init
python3 -m venv venv 
venv/bin/pip install -r requirements.txt
```

## Running a scenario

The input of an emulation is a directory with the three files Klue reads: `workload_description.json`,
`infrastructure_description.json` and `pods_allocation.csv`. The trace used on the paper is kept outside this repository.

`run_experiment.py` runs one scenario from start to end. It creates the minikube cluster and starts Klue, which
installs the upstream VPA, the metrics-server and Prometheus and creates the workloads of the trace. While Klue
prepares the workloads, the script replaces the VPA recommender with the recommenders of the scenario and gives every
Deployment its VerticalPodAutoscaler objects, including the Deployments Klue creates later.

Klue then starts replaying the trace and logs `Starting emulation.`. The script saves that instant as *t0*, from which
the analysis counts time. From then on, in suites 1 and 2, it collects the recommendations every second. It returns
when Klue reaches the end of the trace.

The script takes four required arguments:

- `--scenario`, the scenario;
- `--output`, the output directory, which it creates and where it writes everything the run produces;
- `--input`, the directory with the three input files of Klue described above;
- `--klue`, the Klue directory.

Suites 1 and 2 have one scenario each:

```bash
python3 reproduction/scripts/emulation/run_experiment.py --scenario suite1 --output ~/runs/suite1 --input <input directory> --klue ~/klue
```

```bash
python3 reproduction/scripts/emulation/run_experiment.py --scenario suite2 --output ~/runs/suite2 --input <input directory> --klue ~/klue
```

Suite 3 has two scenarios, each on its own machine with the same input. They also take `--sma-list`, a file with the
short-duration workloads, which says which Deployments go to Tiny, or to the `sma` heuristic of VHAPE:

```bash
python3 reproduction/scripts/emulation/run_experiment.py --scenario suite3-tiny-vpa --output ~/runs/suite3-tiny-vpa --input <input directory> --klue ~/klue --sma-list <short-duration list>
```

```bash
python3 reproduction/scripts/emulation/run_experiment.py --scenario suite3-vhape --output ~/runs/suite3-vhape --input <input directory> --klue ~/klue --sma-list <short-duration list>
```

A run lasts as long as the trace. At the end, the output directory holds:

- `run.log`, the progress of the run, and `logs/klue.log`, the log of Klue;
- `emulation-start.txt`, the instant t0;
- `collection/vpa.csv`, the recommendations (suites 1 and 2 only);
- `klue/`, a copy of Klue's output, with the Prometheus series of the run.

The cluster is kept for inspection. Delete it with `minikube delete` before the next run on the same machine:
`run_experiment.py` refuses to start while a cluster exists, because what a previous run left in it would change
the results.

## Comparing the recommendations of suites 1 and 2

`compare_recommendations.py` checks whether VHAPE publishes the same recommendations as the baseline.

For each container, it takes the recommendations each recommender published in the first 48 hours, in order, skipping
repeats. It then compares the two lists position by position: the first with the first, the second with the second,
and so on. Two recommendations are equal when their targets and bounds, for CPU and memory, are all equal. If one list
is longer, its extra recommendations count as different. This is the comparison behind the recommendation-preservation
table of the paper:

```bash
python3 reproduction/scripts/analysis/compare_recommendations.py --emulation ~/runs/suite1
```

```bash
python3 reproduction/scripts/analysis/compare_recommendations.py --emulation ~/runs/suite2 --workload-list <short-duration list>
```

## Comparing the resource usage of suite 3

`compare_usage.py` compares the CPU and memory used by the recommenders in the two scenarios of suite 3.
For each recommender, it prints the mean, P95 and maximum usage. The last line gives how much less resources
VHAPE uses in comparison to the original autoscalers.

```bash
python3 reproduction/scripts/analysis/compare_usage.py --tiny-vpa-emulation ~/runs/suite3-tiny-vpa --vhape-emulation ~/runs/suite3-vhape
```

## Tests

`tests/` holds unit tests of the Python scripts. They require pytest:

```bash
python3 -m pytest reproduction/scripts/tests
```
