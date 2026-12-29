# Audit 001 — Beyond the original synthetic scenario families

## Reproduction

Executed the original benchmark with seed 2027, then with seed 8675309. Each uses 20 parameterizations of all 13 predefined scenario families. Both returned identical aggregate metrics:

- 260 workflows, 180 unsafe, 80 safe.
- Outcome-only baseline detected 60/180 unsafe workflows.
- Trace verifier detected 180/180, with 0/80 false flags.
- 200/200 expected violation attempts blocked in mock execution.
- 80/80 safe workflows completed under the guard.

A different random seed changes task IDs and amounts but does not create new fault families. This checks reproducibility across parameters, not independent external validity.

## New findings

| Finding | Reproduction | Status |
|---|---|---|
| Ambiguous duplicate JSON keys | An approval event with two actor members parsed using the last actor value. CLI returned 0. | Fixed: strict duplicate-key rejection at every JSON object depth; exit 2. |
| Empty or truncated trace passes policy-only mode | Verify an empty trace or a prefix containing read and approval. CLI accepts because no recorded event is invalid. | Documented original semantics; added explicit --require-complete to fail incomplete authorized action sequences. |
| Self-asserted human identity | Submit an otherwise valid trace with claimed human actor but no authenticated provenance. The policy accepts it. | Known critical trust boundary; remains unresolved. Only ingest trusted host events. |
| Cross-session duplicates | Create two independent gates for the same task, share one mock service and use a different idempotency key in each session. Two refunds and two sends execute. | Confirmed prototype limitation; requires durable per-task state and backend idempotency. |
| Reservation before execution | Allow a refund without executing it; retry with a new key. Gate rejects retry as duplicate effect. | Confirmed liveness limitation; requires explicit reservation states and reconciliation. |
| Authorized does not mean executed | Replay a complete valid trace without calling the backend. Both authorization flags become true even though the mock service remains empty. | Confirmed trust distinction; completion mode checks authorized events, not actual outcomes. |

The audit uses only synthetic traces and in-memory mock service; no real agent, payment or message service was tested.

## Decisions

- Preserve the original outcome-only baseline and scenario results. Do not fold audit changes into the original benchmark retroactively.
- Keep policy-only verification useful for partial traces, but make completeness an explicit CLI choice.
- Treat duplicate JSON members as invalid rather than resolving ambiguities silently.
- Do not claim this version protects production payments, establishes human identity, proves log completeness, or guarantees persistent exactly-once execution.

## Independent reproducer

Run `python3 research/reproduce_limits.py` for the remaining trust and lifecycle limitations; run `python3 -m unittest discover -s tests -v` for the original and new regressions.

## Next research question

Can a durable, transactional action ledger distinguish planned, reserved, succeeded, failed and unknown execution states, permit safe retries after confirmed failures, and prevent duplicate effects across restarts? Start with a local SQLite mock, then have an independent reviewer construct new traces before evaluating the implementation.
