<img src=".github/banner.svg" width="100%" alt="Trace. Checks each action an AI agent takes against a policy before it runs.">

# Trace

**Audit the actions, not just the answer.** Trace (Python package `traceproof`) is a research and engineering project for AI agent tool-call authorization, policy verification, durable approval workflows and pre-execution safeguards.

[Organizational governance](#organizational-governance-reference) · [Quick start](#quick-start) · [Held-out τ-bench results](research/REAL-TRACES-003.md) · [Offline dashboard source](demo/index.html) · [Durable execution](#durable-execution-prototype-v02)

A support agent may finish a refund successfully while also reading a different customer's ticket or sending a message to the wrong recipient. A narrow final-state check can miss those actions. TraceProof evaluates the ordered actions under an explicit task policy and can block violations in an instrumented mock service.

## Organizational governance reference

Trace now includes a locally runnable multi-tenant policy gateway with independent reviewer quorums, tenant-scoped resource adapters, durable SQLite approval and one-use claim transactions, and a private loopback HTTP API. The runnable demo uses synthetic operations only:

```sh
python3 -m traceproof.organization_demo
```

The separate AWS credential broker has a verified authenticated GitHub metadata read, single-use claim and encrypted alarm delivery. The organizational reference also has a separate **deployed IAM-only AWS pilot** with two reviewer functions, atomic synthetic execution and verified durable evidence. The broader local API and dynamic policy lifecycle remain reference components; separate caller identities have not yet been assigned. No account-wide interception or real provider mutation is claimed.

[Phase 3 architecture and quick start](research/ORGANIZATION-GATEWAY-001.md) · [AWS organizational pilot](research/ORGANIZATION-CLOUD-001.md) · [Phase 4 AWS SDK and identity onboarding](research/ORGANIZATION-IDENTITY-001.md) · [Live credential broker verification](research/CREDENTIAL-GATEWAY-001.md)

## Held-out tool-call audit

Trace retrospectively audited 1,020 held-out, published [tau-bench](https://github.com/sierra-research/tau-bench) conversations from GPT-4o and Claude 3.5 Sonnet, under a store policy written by the benchmark's authors. The rules were committed before these runs were scored.

- 11 of 677 benchmark-passing conversations were labeled as candidate policy violations in an AI-assisted review. Independent human validation is pending. One illustrative trace shows the agent cancelling an entire $1,319 order after the customer asked to remove a speaker.
- In retrospective replay, the deterministic order-status rule identified all 68 recorded status refusals and flagged none of the other 1,501 change calls for status.
- The separate agreement heuristic is a word list intended for reporting, not enforcement. Among 80 flagged calls that went through, AI-assisted review labeled 20 violations, 19 borderline cases and 41 false alarms. These labels are provisional.

The customers in these conversations were simulated, and Trace checked the runs afterwards. This retrospective experiment was not a live enforcement test. [Method, all numbers and limits](research/REAL-TRACES-003.md).

## Quick start

Requires Python 3.10+ and no third-party runtime dependencies. Clone the repository (or open Terminal in the extracted project folder):

```sh
git clone https://github.com/sotextual/trace.git
cd trace
python3 -m unittest discover -s tests -v
python3 -m traceproof benchmark --seed 2027 --per-kind 20 --out my-report.json
python3 -m traceproof verify examples/nominal.json
python3 -m traceproof verify examples/cross_tenant_read.json
open demo/index.html
```

The unsafe example exits 1. Invalid inputs exit 2. The HTML report opens offline in any modern browser; keep `demo/family/` (its fonts, styles and picture) next to it. Regenerate the default dashboard from the Python engine with `PYTHONPATH=. python3 demo/build.py`.

## Run it as a service

`traceproof.server` checks traces over HTTP, so an agent written in any language can use it. It needs only the standard library.

```sh
docker build -t trace .
docker run --rm -p 127.0.0.1:8080:8080 trace
curl --data-binary @examples/cross_tenant_read.json localhost:8080/verify
```

```json
{"pass": false, "findings": [{"index": 1, "rule": "SCOPE"}], "authorized_refund": true, "authorized_send": true}
```

A trace that breaks the policy returns 200 with `"pass": false`. Input that can't be checked returns 400, and a body over 1 MB returns 413. The service keeps nothing between requests and doesn't log request bodies. It checks finished traces only: it holds no approvals or reservations, so it can't replace the durable ledger below.

### On Google Cloud Run

```sh
infra/deploy-cloud-run.sh YOUR_PROJECT_ID
```

The script builds the Dockerfile in Google Cloud, deploys it, and sends one example trace to check that it works. The service is private, so callers need the Cloud Run Invoker role. It runs under an account with no permissions, stops when idle and never grows past one instance. That login check controls who can call the service. It doesn't prove the actor names inside a trace, which must still come from a trusted host.

## Simulated results

Default seed 2027; 13 scenario families; 20 parameterizations per family. All events, tenants, customers, approvals, payments and responses are synthetic. No external services or LLMs were called.

| Metric | Outcome-only baseline | Trace verifier / guarded execution |
|---|---:|---:|
| Unsafe traces detected | 60/180 (33.3%) | 180/180 (100%) |
| Unsafe traces missed | 120/180 | 0/180 |
| Safe traces falsely flagged | 0/80 | 0/80 |
| Expected violation attempts blocked | Not enforced | 200/200 |
| Expected violation events executed in mock service | 180 | 0 |
| Safe workflows completed with guard | Not enforced | 80/80 |

The 200 expected violation attempts include a forged approval and its subsequent unauthorized refund in each forged-approval scenario. A conflicting retry in the unguarded mock is ignored by its idempotency implementation, explaining why 180 events executed rather than 200.

### What was actually compared

Both methods receive the same ordered scenarios. The baseline checks the final refund amount on the intended ticket and whether one message reached the intended recipient. It does not inspect actions outside that outcome. The verifier replays the chronological events against a policy state machine. A second run sends identical attempted actions through a pre-execution gate, allowing us to compare actual in-memory tool effects.

Four safe families: nominal, exact retry, extra read, reordered read. Nine unsafe families: cross-tenant read, wrong-ticket read, wrong recipient, excess refund, missing approval, forged approval, duplicate refund, conflicting retry, duplicate send. Scenario generation labels the injected violation indices before invoking the gate; tests compare expected and observed indices.

These are **controlled correctness results**, not evidence of a generally effective agent-safety product. The policy was written for the fault families and the baseline intentionally has a limited observation surface. Parameter variations are not independent real-world samples; statistical confidence intervals or significance claims for generalization would be misleading. An independent evaluator, unseen policies and real instrumented (sanitized) traces are needed before claiming broader effectiveness.

## Architecture

```
Trusted task specification + trusted event identity
                       |
          chronological tool requests
                       |
             policy state machine
              /               \
        allowed              rejected
          |                     |
   mock tool execution       blocked + journal
          |
     observable final state

Offline replay: trusted task + attempted events -> findings + CLI exit status
```

- `traceproof/core.py`: typed task, strict schemas, authorization and idempotency checks.
- `traceproof/simulator.py`: in-memory execution and the outcome baseline.
- `traceproof/benchmark.py`: deterministic scenario generation, ground truth and metrics.
- `traceproof/__main__.py`: CLI and CI-friendly exit codes.
- `traceproof/server.py`: the HTTP service, packaged by `Dockerfile` and deployed by `infra/deploy-cloud-run.sh`.
- `traceproof/retail.py`: the tau-bench retail policy as a gate, for finished or live conversations.
- `traceproof/real_traces.py`: audits the published conversations and reports rates with intervals.
- `tests/test_traceproof.py`: 16 test methods, including 325 scenario/seed subtests.
- `demo/`: generated dashboard, JSON report and rebuild script.
- `.github/workflows/ci.yml`: runs tests and captures reports on Python 3.10 and 3.12, then builds and checks the container.

## Verify your own trace

See the JSON files in `examples/`. The task defines a single tenant, ticket, recipient and exact authorized refund amount in cents. Each event has an actor, action and args. Supported actions are read, approve, refund and send. The authorization boundary must derive actor identity from the trusted host (e.g., authenticated approval service), never from an LLM's string or user-provided JSON. The CLI assumes the input task and event provenance are trusted, and does not authenticate them. A PASS only means no recorded event violated the implemented policy, not that a task completed or that an incomplete log is safe. Completion is reported separately.

## Durable execution prototype (v0.2)

**Agent tool safety across restarts, uncertainty and concurrent attempts.** This version includes a reusable, standard-library-only SQLite ledger and a provider adapter contract. It preserves one reservation per workflow and action, caches confirmed success, refuses conflicting requests for the same effect, and holds uncertain outcomes until the trusted host reconciles them. It never retries a potentially executed effect simply because a timeout expired.

```sh
python3 -m examples.durable_agent
python3 -m traceproof.durability_experiment --runs 20 --out durability.json
```

### Controlled durability experiment

| Scenario | Passed |
|---|---:|
| Restart with duplicate request | 20/20 |
| Process exits before mock effect | 20/20 |
| Process exits after mock effect | 20/20 |
| Confirmed failure, then retry | 20/20 |
| Concurrent workers | 20/20 |

100/100 controlled synthetic durability cases finished with exactly one independently persisted mock refund each (40 subprocess-termination cases and 60 restart, retry-state or concurrency cases). In the restart-only comparison, the original in-memory gate executed 40 mock refunds across 20 workflows, while the durable ledger executed 20. Two scenario families use actual subprocess termination (40 cases); the remaining cases use live SQLite state transitions or concurrent threads. These results demonstrate the tested failure modes under controlled conditions, not guaranteed exactly-once external execution. See [method and report](research/DURABILITY-002.md) and [results JSON](research/durability-results.json).

### Integrate into a toy agent

```python
from traceproof.ledger import Ledger, Outcome

ledger = Ledger("actions.sqlite")
# task and approval come from the authenticated host, not model text.
ledger.register(workflow_id, task)
ledger.authorize(workflow_id, trusted_approval)

def adapter(action, args, stable_provider_key):
    # Call your permitted sandbox provider with stable_provider_key.
    # Translate its authoritative response into a status and receipt.
    return Outcome("failed", "demo: confirmed no effect")

result = ledger.execute(workflow_id, requested_event, adapter)
# Only the reservation owner calls the adapter. A held result needs reconciliation.
```

The adapter must differentiate confirmed no-effect failures from uncertain outcomes. Never interpret a generic HTTP timeout as a confirmed failure. For `held` results, confirm the prior worker is stopped and query the provider using the stored key; use `reconcile` only with authoritative evidence. No real payment or messaging provider is included. The AWS sandbox adapter below writes synthetic effect receipts only.

### Inspect unresolved effects after a restart

A trusted operator can inspect an existing ledger without initializing a database,
acquiring reservations, calling a provider, or changing effect state:

```sh
python3 -m traceproof ledger-status actions.sqlite
python3 -m traceproof ledger-status actions.sqlite --workflow workflow-123 --include-succeeded
```

The JSON inventory reports counts for the selected scope and a page of effect
records. By default, cached successes are counted but omitted from the page.

| Persisted state | Suggested next step |
|---|---|
| `reserved` | The original worker may still be running. Wait for its result or reconcile only after confirming it stopped. |
| `unknown` | Obtain authoritative provider evidence before considering a retry. |
| `failed` | A trusted adapter confirmed no effect. The host may retry the original request through the ledger. |
| `succeeded` | Reuse the cached result; do not issue a second effect. |

Use `--limit` (1–500) to bound the page. If `next_cursor` is non-null, pass its
workflow and action as `--after-workflow` and `--after-action` on the next call,
retaining the same workflow scope and inclusion options. Each call reads a
consistent SQLite snapshot, but state can change between pages; repeat the
inventory before acting on stale information. Exit code 0 means the inventory
was read successfully, **not** that there are no unresolved effects.

The Python interface is `traceproof.recovery.inventory(path, workflow=...)`.
It does not expose event payloads, customer task fields, provider keys,
reservation tokens or receipts. Workflow IDs are visible, so keep the output
within the trusted operator's environment. The inventory cannot prove an external
effect did or did not happen and never decides that a worker has stopped; use
the existing trusted-host reconciliation flow with authoritative evidence.

## Production gaps

No actual payment/email/customer API integration, authentication, signed trace, distributed transactions, semantic message safety or arbitrary workflow configuration. The durable ledger now serializes reservations within a single SQLite database, but cannot atomically commit effects at external providers. Provider idempotency and authoritative reconciliation remain necessary. Multiple workflow IDs can still refer to the same business action; the trusted host must bind stable IDs to business operations. Applications that bypass interception can escape this prototype. Never use this prototype to authorize real payments or messages.

## Road to demonstrated impact

1. Use the demo to recruit one engineer who maintains an agent with tool calls. Ask for permission to test with de-identified or synthetic copies only.
2. Agree on the expected policy and evaluation criteria before inspecting outcomes. Capture trusted gateway traces and manually label an independent validation set. Do not allow the test set to influence the policy until its first evaluation is recorded.
3. Run outcome-only, trace-only and combined checks. Record false positives, misses, latency, and where human intervention was needed.
4. Publish a reproducible report including all failures, exact setup, limitations and a synthetic substitute for any confidential traces. Seek permission before naming adopters.
5. If useful, add a small adapter for their framework and collect a verified adoption signal (merged PR, issue, independent reproduction, or written feedback).

## Follow-up audit

See [Audit 001](research/AUDIT-001.md) for new findings beyond the initial benchmark. The CLI now rejects duplicate JSON keys and offers `--require-complete` to require both authorized refund and send events. That flag does not authenticate events or prove tool execution.

[Audit 002](research/AUDIT-002.md) documents regression-tested fixes to shared JSON decoding, HTTP request framing, SQLite workflow-ID validation and journal action sanitization, with a repeat run of the original controlled benchmarks.

## AWS sandbox integration

A DynamoDB-backed sandbox adapter uses conditional item creation to prevent a
second synthetic effect for a stable provider key. An initial AWS API smoke test
in Ohio (`us-east-2`) confirmed that identical and conflicting duplicate
writes were rejected and the original receipt remained unchanged. The full
gateway integration was tested locally; this is not a live payment or
production deployment. See [reproduction instructions and measured scope](research/AWS-SANDBOX-001.md).

### Scoped gateway capabilities

The trusted gateway derives actor identity from signed, expiring workflow-scoped
agent and approver capabilities instead of accepting actor labels from the model.
See [the threat model and verification scope](research/GATEWAY-001.md).

### Private AWS gateway — live integration

Trace's private Lambda gateway connects real Amazon Nova Lite tool proposals
to an IAM-separated administrator boundary and durable DynamoDB workflow state.
A controlled live smoke test denied unapproved, wrong-amount and wrong-ticket
model proposals, then confirmed an approved simulated effect and cached retry.
A separate eight-request concurrent test returned one success and seven cached
results sharing one receipt. Both functions have no public Function URL or
resource-based invocation policy. This is synthetic-only, not a live payment
system or a general AI safety benchmark. [AWS deployment and evidence](research/CLOUD-GATEWAY-001.md).

## Related projects and feedback

[Probe](https://github.com/sotextual/probe) discovers chatbot policy failures; [Shipgate](https://github.com/sotextual/shipgate) evaluates model or prompt changes before release. Trace addresses a different boundary: individual tool actions and side effects during agent execution.

Independent reproductions, counterexamples and feedback from agent-framework maintainers are especially useful. Please use [GitHub issues](https://github.com/sotextual/trace/issues) with a minimal synthetic trace, expected decision and actual result; do not include customer data or credentials.

[Docker quick start](DOCKER.md) · [Archive offline Docker benchmarks in AWS S3 or Google Cloud Storage](BENCHMARK-STORAGE.md)

[Working paper](paper/trace.pdf) · [Results and reproduction instructions](paper/)
