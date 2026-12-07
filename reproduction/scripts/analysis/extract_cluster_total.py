#!/usr/bin/env python3
# Sum of the recommendations of all active workloads over time (CPU in m, memory in MiB; target, lower and upper),
# reference and VHAPE, for plot_cluster.R. Each side uses its own publication times and every value it published
# (raw); sampled every 60 s from 0 to 48 h. A workload counts at an instant if any of its pods had a metrics sample
# in the previous 120 s. Differences in the one-to-one comparison are only counted in the message.
# Usage: extract_cluster_total.py <run_dir_suite1> <run_dir_suite2> <workload_list_suite2> <out.csv> [workload_list_suite1]
import sys, runpy, io, contextlib, csv, bisect
out = sys.argv[4]; rows = []
for su, D, wl in (("1", sys.argv[1], sys.argv[5] if len(sys.argv) > 5 else None), ("2", sys.argv[2], sys.argv[3])):
    sys.argv = ["build_sequences.py", D] + ([wl] if wl else [])
    with contextlib.redirect_stdout(io.StringIO()):
        g = runpy.run_path(__file__.replace("extract_cluster_total.py", "build_sequences.py"))
    ser, pairs = g["ser"], g["pairs"]
    grid = list(range(0, 172801, 60)); t, t0 = g["t"], g["t0"]
    active = {}  # (namespace, deployment) -> minutes with a metrics sample
    with open(f"{D}/collection/metrics.csv") as fm:
        for r in csv.DictReader(fm):
            active.setdefault((r["namespace"], r["pod"].rsplit("-", 2)[0]), set()).add(int((t(r["timestamp"]) - t0) // 60))
    FIELDS = (("target", 0, 1), ("lower", 2, 3), ("upper", 4, 5))
    tot = {(s, r, c): [0.0] * len(grid) for s in ("Reference", "VHAPE") for r in ("cpu", "memory") for c, _, _ in FIELDS}
    diffs = 0
    for ka, kb in pairs:
        ea, eb = ser[ka], ser[kb]
        diffs += sum(va != vb for (_, va), (_, vb) in zip(ea, eb))
        for side, ev in (("Reference", ea), ("VHAPE", eb)):
            ts = [x for x, _ in ev]
            minutes = active.get((ka[0], ka[1]), set())
            for i, gg in enumerate(grid):
                m = gg // 60
                if not (m in minutes or m - 1 in minutes or m - 2 in minutes): continue
                j = bisect.bisect_right(ts, gg)
                if j:
                    v = ev[j - 1][1]
                    for c, ic, im in FIELDS:
                        tot[(side, "cpu", c)][i] += float(v[ic]) * 1000; tot[(side, "memory", c)][i] += float(v[im]) / 2**20
    for (side, r, c), vals in tot.items():
        for gg, v in zip(grid, vals): rows.append((su, side, gg, r, round(v, 3), c))
    print(f"suite {su}: {len(pairs)} workloads, {diffs} different recommendations", file=sys.stderr)
with open(out, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["suite", "side", "elapsed", "resource", "value", "field"]); w.writerows(rows)
