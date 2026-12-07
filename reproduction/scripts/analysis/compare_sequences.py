#!/usr/bin/env python3
# One-to-one sequence comparison (the recommendation-preservation table): for each pair, the k-th distinct
# recommendation of A vs the k-th of B (all six fields). Different lengths count the extra values as different.
# Usage: compare_sequences.py <run_dir> [workload_list]   (HI env var in s, default 172800)
import sys, runpy, io, contextlib
with contextlib.redirect_stdout(io.StringIO()):
    g = runpy.run_path(sys.argv[0].replace("compare_sequences.py", "build_sequences.py"))
ser, pairs = g["ser"], g["pairs"]
len_diff = n = diff = same = 0
for ka, kb in pairs:
    va = [v for _, v in ser[ka]]; vb = [v for _, v in ser[kb]]
    if len(va) != len(vb): len_diff += 1
    d = sum(x != y for x, y in zip(va, vb)) + abs(len(va) - len(vb)); n += max(len(va), len(vb)); diff += d; same += (d == 0)
print(f"{sys.argv[1]}: pairs {len(pairs)}, different lengths {len_diff}, identical {same}; "
      f"values {n}, different {diff} ({100*(1-diff/n):.5f}% equal)")
