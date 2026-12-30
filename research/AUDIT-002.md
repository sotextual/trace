# Audit 002: trace input and ledger boundary hardening

## Scope

This follow-up targets malformed inputs and durable state boundaries, not the accuracy of the historical retail audit. The baseline was commit `80d19f3fb91923bdc88d29a3792ca484981ead9f`. No historical datasets, labels, or reported results were edited.

## Reproduced findings and fixes

| Finding | Baseline behavior | Regression protection |
| --- | --- | --- |
| Trace envelope mismatch | The CLI accepted an extra top-level field that HTTP rejected. | Both entry points now use the same exact-envelope decoder. |
| Nonstandard JSON | A NaN actor could be treated as a policy violation instead of invalid JSON. | Both entry points reject nonstandard JSON constants; deep nesting is also handled as invalid input. |
| HTTP request framing | Multiple length headers and transfer encoding were not explicitly rejected; a 5,000-digit length caused a conversion error instead of a structured response. | Reject ambiguous framing, bound length conversion, and return structured errors for oversized or timed-out requests. |
| Audit journal contamination | Unknown action text was persisted verbatim. | Journal entries use only known action names or the `invalid` sentinel. |
| SQLite text affinity | A numeric workflow ID could alias an existing string ID. | Validate workflow IDs at authorization, reservation, history, completion and reconciliation boundaries. |

## Local verification

On Python 3.12, the five retrieved test modules ran 59 tests at baseline and 66 after the changes. New regression cases reproduced the identified failures before fixes. The retrieved tests also cover the existing synthetic policy and ledger behavior, retail audit and HTTP interface. This verification used a working copy assembled from the connected repository files; it is not a claim that every possible repository test or CI platform was exercised.

```sh
python3 -m unittest discover -s tests -v
python3 -m traceproof benchmark --seed 2027 --per-kind 20
python3 -m traceproof.durability_experiment --runs 20 --out durability.json
```

| Controlled check | Observed result |
| --- | --- |
| Synthetic verifier scenarios | 260; 180/180 unsafe detected, 0/80 safe flagged |
| Expected violation attempts blocked | 200/200 |
| Safe workflows completed | 80/80 |
| Durable ledger cases | 100/100, zero duplicate mock effects |
| Actual subprocess-termination cases | 40/40 |

These are controlled correctness and regression checks, not validation on live customer traffic or an independent human review of the retail labels. The HTTP server is still intended for a trusted backend; it does not authenticate callers or enforce a production gateway's rate limits. Journal sanitization does not remove existing historical entries or guarantee the absence of sensitive data in trusted receipts.
