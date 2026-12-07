#!/usr/bin/env python3
# Builds, for each pair (A = <deployment>, B = <deployment>--b, container), the sequence of distinct consecutive
# recommendations (target/lower/upper of CPU and memory, numeric) published by A and by B in [0, HI] s since t0.
# Run directly, it aligns the two sequences (difflib) and reports matched values and the B - A publication delay.
# Imported by the other scripts for `ser` (sequences) and `pairs`.
# Usage: build_sequences.py <run_dir> [workload_list]   (HI env var in s, default 172800 = 48 h)
#   workload_list: optional file with one <namespace>/<deployment> per line to restrict the pairs
import csv, re, sys, os, difflib, statistics as st
from datetime import datetime
from collections import defaultdict
from decimal import Decimal
t = lambda s: datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s.strip()).replace("Z", "+00:00")).timestamp()
D = sys.argv[1]; WL = {l.strip() for l in open(sys.argv[2])} if len(sys.argv) > 2 else None
HI = float(os.environ.get("HI", 172800))
# Kubernetes quantity suffixes, parsed exactly (Decimal)
_S = {"m": Decimal("0.001"), "k": Decimal(10)**3, "M": Decimal(10)**6, "G": Decimal(10)**9, "T": Decimal(10)**12,
      "P": Decimal(10)**15, "E": Decimal(10)**18, "Ki": Decimal(2)**10, "Mi": Decimal(2)**20, "Gi": Decimal(2)**30,
      "Ti": Decimal(2)**40, "Pi": Decimal(2)**50, "Ei": Decimal(2)**60}
def q(x):
    if not x: return None
    for k in sorted(_S, key=len, reverse=True):
        if x.endswith(k): return Decimal(x[:-len(k)]) * _S[k]
    return Decimal(x)
F = ["target_cpu", "target_memory", "lower_cpu", "lower_memory", "upper_cpu", "upper_memory"]
t0 = t(open(f"{D}/emulation-start.txt").read())
ser = defaultdict(list)  # (namespace, vpa, container) -> [(seconds since t0, values)]
for r in csv.DictReader(open(f"{D}/collection/vpa.csv")):
    x = t(r["query_start"]) - t0
    if x > HI: continue
    v = tuple(q(r[f]) for f in F)
    s = ser[(r["namespace"], r["vpa"], r["container"])]
    if not s or s[-1][1] != v: s.append((x, v))
pairs = [(k, (k[0], k[1] + "--b", k[2])) for k in ser if not k[1].endswith("--b") and (k[0], k[1] + "--b", k[2]) in ser
         and (WL is None or f"{k[0]}/{k[1]}" in WL)]
nA = nB = matched = same = 0; delay = []; diff_field = defaultdict(int)
for ka, kb in pairs:
    a, b = ser[ka], ser[kb]; va = [v for _, v in a]; vb = [v for _, v in b]
    nA += len(va); nB += len(vb)
    if va == vb: same += 1
    sm = difflib.SequenceMatcher(None, va, vb, autojunk=False)
    for blk in sm.get_matching_blocks():
        for i in range(blk.size):
            matched += 1; delay.append(b[blk.b + i][0] - a[blk.a + i][0])
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "replace":
            for x, y in zip(va[i1:i2], vb[j1:j2]):
                for i in range(6):
                    if x[i] != y[i]: diff_field[F[i]] += 1
delay.sort()
pct = lambda p: delay[min(len(delay) - 1, int(p * len(delay)))]
print(f"{D} (up to {HI/3600:.1f} h, {len(pairs)} pairs)")
print(f"  pairs with identical sequence: {same}/{len(pairs)} ({100*same/len(pairs):.2f}%)")
print(f"  published values: A {nA}, B {nB}; matched {matched} ({100*matched/max(nA, nB):.4f}% of the larger)")
print(f"  B-A delay of matched values (s): median {st.median(delay):.2f} | p99 {pct(.99):.2f} | max {delay[-1]:.2f} | min {delay[0]:.2f}")
if diff_field: print("  fields in replaced values:", dict(diff_field))
