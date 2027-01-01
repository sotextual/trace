# Phase 3: durable organizational governance

## What is implemented

The organizational policy decision component is now connected to a private,
durable reference gateway and loopback HTTP API. Unlike the original
single-repository sandbox, the reference gateway accepts an explicit registry
of tenant/provider/action/resource adapters and an independent policy for each
tenant. The API does not accept a caller identity, tenant override, credential,
arbitrary URL, provider result, or approval record from the agent.

- Principal tokens are provisioned by trusted service configuration and mapped
  to tenant/subject. Generate high-entropy tokens independently of the model.
- Exact policies govern what the requesting principal may propose and what
  reviewer roles are required. No implicit wildcard or provider write access.
- Reviewer evidence is created only through an authenticated reviewer request.
  Quorums use distinct identities; self-review and duplicate review cannot
  satisfy additional slots. The previous fixed 8-slot/64-record prototype
  bounds have been replaced with the configured tenant membership bound and
  iterative polynomial bipartite matching. Request and approval lifetimes
  are configurable by the trusted service, not the agent.
- SQLite durable transactions serialize proposal, review, rejection, policy
  generation and one-use execution reservation across independent workers.
  Every policy change increments a generation; reverting to an old policy
  cannot revive its pending requests. Stale workers cannot claim.
- Provider invocation follows confirmed reservation using only the fixed
  registered callback. Failures or lost completion are unknown and never
  retried automatically. External effects and local records are not atomic.
- Each request has a hash-linked event history, verifiable against a separately
  retained tip. The gateway does not expose administrative audit or policy
  activation routes to the proposing agent.

## Try it locally

```sh
python3 -m traceproof.organization_demo
python3 -m unittest discover -s tests -v
```

The demo uses two tenants, engineering/security review, an explicitly
synthetic commit proposal adapter, and a disposable SQLite database.
It creates random local tokens but never prints them. No GitHub mutation
or transaction is performed. The expected output includes:

```
Propose: APPROVAL_QUORUM_REQUIRED
Cross-tenant review: REQUEST_UNAVAILABLE
Before approval: APPROVAL_QUORUM_REQUIRED
engineering REVIEW_RECORDED
security REVIEW_RECORDED
Synthetic adapter invoked
Execute: EXECUTED
Replay: REQUEST_CLOSED
Audit verified: True
```

For applications, instantiate `OrganizationGateway` with a private database
path, trusted `Principals`, policies and fixed callbacks, and explicitly
activate each policy from a trusted control plane. Pass that object to
`traceproof.organization_api.create_server(gateway)` to bind a loopback-only
HTTP service. It offers:

| Path | Body | Caller |
| --- | --- | --- |
| POST /v1/propose | request_id, provider, action, scope | requester |
| POST /v1/review | request_id, approve (boolean) | eligible independent reviewer |
| POST /v1/execute | request_id | original requester |
| GET /health | none | liveness only |

Requests use an Authorization: Bearer header and JSON. Use a separate
high-entropy token for every principal; do not put tokens in code, logs,
agent prompts, or version control. This local API is intentionally
loopback-only; it is not a TLS-secured remote service. It does not expose
policy activation or audit export. HTTP request length and identity
format safety bounds remain; user-configurable tenant size, scope registry
and review quorum replace fixed prototype restrictions.

## Verification

155 total local automated tests passed (16 new). New cases include:
16 racing executions across two gateway instances using one SQLite DB;
one invocation, 15 closed outcomes; cross-tenant IDs; duplicate and
self-review; rejection; expiration; request ID substitution; stale policy
and rollback generation; provider failure; forced claim/completion storage
failure; audit tampering/truncation; 65 different reviewers vs the former
8/64 limits; matching involving multiple roles; authenticated actual
loopback HTTP requests, schema injection, duplicate JSON keys, and
public-bind rejection.

These are local tests and contract-fake callbacks. No AWS infrastructure
was changed, and no broad provider permissions were granted. The already
deployed single-repository GitHub broker remains unchanged and verified.

## Security and production boundary

The reference service owns its SQLite database and callback registry. A
host with independent credentials or direct DB access can bypass it.
Policy activation, identity integration, adapter registration, and event
export require a separately trusted operator. SQLite is a single-host
reference, not a distributed cloud control plane. Bearer tokens are a
local authentication mechanism, not SAML/OIDC or proof of human presence.
The local HTTP server is not Internet-facing. No real provider write
adapter is provided. The synthetic callback is useful for validating
governance but is not evidence of actual commit execution.

The claim transaction is the authorization linearization point. A policy
change or rejection after a confirmed claim cannot recall an already
authorized external request; provider-specific reconciliation and
idempotency are required. An interrupted claimed request needs operator
investigation; it must not be replayed. An independently retained audit
tip is necessary to detect full history replacement or tail truncation.

Next: migrate this transactional lifecycle to a private managed storage
adapter with authenticated workload and reviewer identities, separate
caller permissions, credential isolation per tenant and an independently
retained audit destination. Add provider-specific write adapters only after
defining their schemas, least-privilege credentials, reconciliation rules,
and specific operator approval. Do not silently replace the live sandbox
with a multi-tenant system until the new trust boundaries are tested.
