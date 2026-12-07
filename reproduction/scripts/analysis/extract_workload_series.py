#!/usr/bin/env python3
# Recommendation series of one workload per suite (the one whose reference changed its target most), for
# plot_workloads.R. Each side has every recommendation it published (raw values, CPU in m, memory in MiB; target,
# lower and upper). Differences in the one-to-one comparison are only counted in the message.
# Usage: extract_workload_series.py <run_dir_suite1> <run_dir_suite2> <workload_list_suite2> <out.csv>
import sys, runpy, io, contextlib, csv
out = sys.argv[4]; rows = []
for su, D, wl in (("1", sys.argv[1], None), ("2", sys.argv[2], sys.argv[3])):
    sys.argv = ["build_sequences.py", D] + ([wl] if wl else [])
    with contextlib.redirect_stdout(io.StringIO()):
        g = runpy.run_path(__file__.replace("extract_workload_series.py", "build_sequences.py"))
    ser, pairs = g["ser"], g["pairs"]
    def changes(k):
        v = [x[1][:2] for x in ser[k]]; return sum(a != b for a, b in zip(v, v[1:]))
    ka, kb = max(pairs, key=lambda p: changes(p[0]))
    diffs = sum(a != b for (_, a), (_, b) in zip(ser[ka], ser[kb]))
    for side, k in (("Reference", ka), ("VHAPE", kb)):
        for t, v in ser[k]:
            for field, ic, im in (("target", 0, 1), ("lower", 2, 3), ("upper", 4, 5)):
                rows.append((su, side, round(t, 1), "cpu", float(v[ic]) * 1000, field))
                rows.append((su, side, round(t, 1), "memory", float(v[im]) / 2**20, field))
    print(f"suite {su}: {len(ser[ka])} recommendations, {changes(ka)} target changes, {diffs} different", file=sys.stderr)
with open(out, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["suite", "side", "elapsed", "resource", "value", "field"]); w.writerows(rows)
