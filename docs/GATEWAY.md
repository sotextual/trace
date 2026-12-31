# Trace live enforcement gateway — pilot runbook

**Status:** deployable, single-node pilot for the existing retail read/approve/refund/send policy. This is an enforcement service with a concrete adapter protocol, not a general-purpose firewall or a claim of production certification. The research replay verifier, benchmarks, datasets, and prior results retain their original meaning.

## Trust boundary

```text
Registrar service (scoped secret)  ── frozen task ───────────┐
Approval backend (separate secret) ── exact amount approval ┤
Agent (workflow-only secret)       ── tool request ──────────┼─> Trace gateway
Operator (separate secret)         ── reconcile/audit ───────┘   │
                                                               │ SQLite claim
                                                               ▼
                                                  fixed HTTPS provider adapter
                                                  (gateway-only credential)
```

- The agent never receives the provider credential, registrar token or approval token. It must not have an alternate payment, messaging or read path. Network/IAM rules must enforce that boundary; Trace cannot police tools it does not mediate.
- Credentials are randomly generated service tokens, mapped to a single role and explicit opaque workflow IDs. Send tokens only over TLS or a private local channel. Hashes are stored in a private configuration file; rotate secrets by replacing the configuration and restarting. Human identity and consent must be verified by the external approval backend; its token alone is not evidence of human approval.
- A registered task freezes the tenant, ticket, recipient and authorized amount. One canonical (tenant, ticket) pair maps to one workflow in the ledger; the host and adapter must use stable canonical resource IDs. This conservative policy is not suitable for multiple legitimate refund tasks on the same ticket without a redesigned policy.
- Authorization comes from the authenticated role, not a caller-supplied actor. Every route checks both role and workflow scope. The agent cannot register, approve, reconcile or read the operator audit.
- The tool URL and provider secret are operator-configured, never accepted from an agent. The gateway verifies HTTPS certificates, refuses redirects and does not use proxy environment variables. The adapter and its network/DNS are trusted infrastructure; restrict outbound access to that service.
- Only the four named policy operations are supported. Refund and send use durable, atomically claimed provider idempotency keys. Unknown or interrupted attempts are held rather than retried automatically. No authorization-only endpoint issues a reusable permit for effects.

## Local/private installation

Requires Linux/macOS, Python 3.10+ (Linux container recommended), a private local filesystem, and a provider adapter you own. Use a non-production provider account first.

```sh
python -m venv .venv
source .venv/bin/activate
pip install '.[gateway]'
python tools/provision_gateway.py "$HOME/trace-pilot-auth" workflow-001
mkdir -m 700 "$HOME/trace-pilot-data"

export TRACE_CREDENTIALS_FILE="$HOME/trace-pilot-auth/credentials.json"
export TRACE_GATEWAY_DB="$HOME/trace-pilot-data/ledger.sqlite"
export TRACE_PROVIDER_URL="https://your-private-adapter.example"
# Create this file via your secret manager; it is NOT one of the caller tokens.
export TRACE_PROVIDER_TOKEN_FILE="$HOME/trace-pilot-auth/provider.token"
python -m traceproof.gateway_server
```

Without valid configuration the gateway refuses to start. It binds to loopback by default. Install a real owned TLS adapter at the configured URL; the placeholder above is not a working endpoint.

The deployment image is separate from the research verifier:

```sh
docker build -f Dockerfile.gateway -t trace-gateway .
```

Run as the image's unprivileged UID 10001 with a mount writable only by that identity for `/data`; mount only `credentials.json` and the provider token file read-only into the container (not the caller token files). Use a read-only root filesystem, restart supervision, private ingress, and a TLS reverse proxy with request/header size, connection, rate and time limits. Never expose the plaintext listener publicly. The startup entry point takes an exclusive advisory lock on the ledger; run one process/replica with a local filesystem. The research Cloud Run script is not a gateway deployment: ephemeral container storage and multi-instance scaling are not supported for the gateway ledger.

## API

All routes require exactly one `Authorization: Bearer <role-token>` and a JSON request with explicit Content-Length, except generic GET /healthz and /readyz. Every response includes a generated request ID. Use the correct service token for each request. Example workflow: `workflow-001`.

| POST /v1/workflows/workflow-001/… | Role | Body |
|---|---|---|
| register | registrar | `{"task":{"tenant":"acme","ticket":"t1","recipient":"customer@example.invalid","refund_cents":2000}}` |
| approve | approver | `{"amount":2000}` |
| actions | agent | `{"action":"read","args":{"tenant":"acme","ticket":"t1"}}` |
| actions | agent | `{"action":"refund","args":{"tenant":"acme","ticket":"t1","amount":2000,"key":"refund-1"}}` |
| actions | agent | `{"action":"send","args":{"tenant":"acme","ticket":"t1","recipient":"customer@example.invalid","key":"send-1"}}` |
| audit | operator | `{"after":0}` (page via next_after) |
| reconcile | operator | `{"action":"refund","worker_stopped":true}` |

An agent cannot assert its own approval, identity, host authorization or reconciliation. Successful state-changing calls return status succeeded or cached. A policy denial is 403; malformed requests are 400/413/415; an ambiguous or active effect is 409; provider-confirmed no effect returns 502; infrastructure failures return 503. Do not automatically retry an ambiguous request. A cached success confirms the prior recorded success; no new provider dispatch occurs.

The operator must independently establish the worker/provider cannot still create the effect before requesting reconciliation. The service consults the adapter's authoritative lookup using its own stored key; the operator cannot supply a fake receipt. The process locks the workflow against concurrent dispatch and reconciliation. A provider response of unknown (or an unavailable lookup) remains held.

## Provider adapter contract

The adapter is a separate, trusted backend that actually performs the operation against the real external system. Implement and test it with provider-specific authorization, canonical object mapping, and persistent idempotency. The gateway sends its configured bearer credential to two fixed POST routes:

- `/execute`: JSON object with action, args, idempotency_key. On effects return HTTP 200 JSON with exactly status and receipt. On read also return data (scoped to the requested resource). Bind each idempotency key durably to the exact effect. Do not use a client-supplied key as the provider key. A response of failed must mean the effect is authoritatively known not to have happened; a network error or timeout is unknown, not failed.
- `/lookup`: JSON object with idempotency_key. Return exactly status and receipt. Confirm successful effects or authoritative absence; return unknown if the record is missing but a delayed request could still execute.

Both responses use status succeeded, failed or unknown and a short printable opaque receipt. The gateway caps response size; malformed responses, TLS errors and non-200 responses do not authorize retries. Never put sensitive data in receipts. The read result is returned to the scoped caller and is not recorded in the audit log; the adapter must independently enforce resource-level correctness. The gateway does not certify an adapter's truthfulness.

## Operations and security checklist

- [ ] Review provider-specific policy and independently verify actual effects using sandbox accounts before enabling real side effects.
- [ ] Run secret rotation/revocation, least-privilege network/IAM isolation and TLS ingress. Apply per-principal rate limits and resource quotas at ingress; Uvicorn's concurrency cap is not a rate limiter.
- [ ] Restrict and encrypt the persistent volume and backups. The ledger contains task metadata, action arguments and internal receipts; audit rows contain workflow/principal/request identities, not raw tool payloads or credentials. Configure retention and deletion consistent with applicable privacy needs.
- [ ] Export audit events to a separate append-only log destination, monitor denied actions and held outcomes, alert on DB/provider failures, and test restore/reconciliation. Local SQLite logs are not tamper-proof.
- [ ] Test kill/restart, network partition, duplicate requests and provider uncertainty on the actual adapter. Define an incident runbook and a manual kill switch that cuts gateway-to-provider access.
- [ ] Conduct independent security review, load/latency tests, dependency scanning and an availability review. Pin and scan the deployable image and dependency versions as part of the release process.
- [ ] Do not enable horizontal replicas; single-node storage is a deliberate bound. For HA, design a transactional shared ledger, distributed fencing and provider reconciliation before deployment.

## Verification

```sh
pip install '.[gateway]'
python -m unittest discover -s tests -v
```

The suite covers scoped roles, forged actors, wrong-tenant calls, changed amounts, duplicate resource binding, persistent retries, concurrent dispatch, stuck/unknown provider outcomes, strict request decoding, absent ledger, and restricted audit access. The wire fixture starts the actual gateway server and a local certificate-verified HTTPS test provider with a generated ephemeral certificate; no real money, customer records, or messages are involved.

Threat model and references: [OWASP API Security Top 10](https://api-security.owasp.org/editions/2023/en/0x11-t10/), [Python http.server warning](https://docs.python.org/3/library/http.server.html). The existing replay server uses http.server for its research demo; the live gateway uses Uvicorn.
