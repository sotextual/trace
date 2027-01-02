"""Reconstruct Tables I and II from the synthetic replay."""
import gzip
import json
from collections import Counter
from itertools import groupby
from pathlib import Path

with gzip.open(Path(__file__).with_name("results.json.gz")) as report:
    rows = json.load(report)["rows"]

print("Family | workflows | completion alarms | trace alarms | completed after gate")
for family, group in groupby(sorted(rows, key=lambda r: r["kind"]), key=lambda r: r["kind"]):
    cases = list(group)
    print(family, len(cases), sum(r["outcome_flag"] for r in cases),
          sum(r["trace_flag"] for r in cases), sum(r["guarded_complete"] for r in cases))

pairs = Counter((r["unguarded_complete"], r["guarded_complete"]) for r in rows if r["unsafe"])
print("Unsafe workflows by completion before and after enforcement", pairs)
assert pairs == {(True, True): 80, (True, False): 40, (False, True): 40, (False, False): 20}
