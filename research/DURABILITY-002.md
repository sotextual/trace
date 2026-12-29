# Experiment 002 — durable tool-action lifecycle

## Question

Can a trusted host prevent duplicate simulated effects across restarts and concurrent requests without automatically repeating an ambiguous action?

## Design

The policy engine continues to validate scope and approval. A SQLite ledger stores immutable task authorization, a unique logical effect per workflow/action, stable provider idempotency key, reservation token, disposition and audit events. It claims reservations with BEGIN IMMEDIATE and closes the transaction before invoking the adapter. An independent SQLite mock records effects keyed by stable provider key. The host must authenticate the task and actor and maintain stable workflow IDs. Only an external provider can supply authoritative execution outcome evidence.

States: reserved → succeeded / failed / unknown. Confirmed failure permits retry of the exact same payload and provider key under a fresh reservation token. Uncertainty holds the action. A trusted reconciler verifies the previous worker stopped, queries the provider, and records confirmed success or confirmed absence.

## Results

Seed 2027, 20 parameterizations of each of five predefined scenarios: 100/100 pass, 100 mock refund records, 0 duplicate effects. Forty cases involve actual termination of a worker subprocess using os._exit (20 before and 20 after simulated refund). The restart-only comparison used 20 workflows: the old in-memory Gate allowed 40 mock effects after state reset and changed request key; the new ledger allowed 20. Alternate seed 8675309 with five parameterizations per family returned 25/25 passes.

Run:

    python3 -m traceproof.durability_experiment --seed 2027 --runs 20 --out durability.json
    python3 -m unittest discover -s tests -v

The results JSON records every synthetic case and observed count. No actual customer data, network requests, model calls, money transfers or messages occur.

## Limitations

The mock provider is synchronous, shares no transactions with the ledger, and supports a definitive lookup after the worker stops. Real providers may be asynchronous, eventually consistent, non-idempotent, or unable to attest that a request did not execute. The system cannot provide globally exactly-once side effects. Do not reconcile a live worker. SQLite durability depends on the underlying filesystem and database integrity; these tests terminate processes, not machines or storage devices. A stable workflow ID is essential. Distinct IDs for the same business operation can still duplicate it. This experiment is authored by the project and uses known scenarios; it does not establish external adoption or generalization.

## Pilot with independent reviewer

Ask a maintainer of a toy/sandbox tool-using agent to identify two relevant effect classes, define what qualifies as a confirmed failure or unknown outcome, and supply an independently authored, synthetic scenario set before seeing Trace's output. Record baseline effect counts, guarded effect counts, safe completion, held cases, false denials and latency; document cases that require manual reconciliation. Do not present the pilot as completed until the maintainer actually runs it and confirms the result.

Suggested issue title: "Pilot request: evaluate duplicate tool calls under simulated failure/restart." Include the standalone reproduction command and ask reviewers to report their OS, Python version, scenario, expected behavior and observed behavior. Do not ask for real customer traces, credentials or production access.
