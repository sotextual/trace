# When a Completed Task Conceals a Policy Violation

[Working paper](trace.pdf) · [LaTeX](trace.tex) · [Analysis](analyze.py)

Run `python3 paper/analyze.py` from the repository root with Python 3.12. The script reads the compressed synthetic results and reports completion alarms, verifier alarms and the paired outcomes before and after enforcement.

To reproduce the synthetic experiment at revision `c893da9` and compare the raw files, run the following from the repository root.

```sh
out=$(mktemp -d)
python3 -m traceproof benchmark --seed 2027 --per-kind 20 --out "$out/trace.json"
gzip -dc paper/results.json.gz | cmp - "$out/trace.json"
```

Among 180 unsafe workflows, 40 regained completion and 40 lost it. Aggregate completion stayed at 120. The paired counts in Table II expose the change hidden by the aggregate.

Table III quotes the separate [retail audit](../research/REAL-TRACES-003.md). Its candidate labels still need independent human review. The replay does not regenerate those judgments.

## Build the draft

From the paper directory, run `pdflatex trace.tex` twice with TeX Live. The tables are manually typeset. Check them against the analysis before publication. This working paper awaits author review and has not been peer reviewed.
