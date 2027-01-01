# Trace: an authorization control plane for AI agents

## Product direction

Trace should be the boundary between an AI agent's proposed tool call and
the credential required to carry it out. Individuals can use it as a
personal approval gateway; organizations can use independently managed
policies, segregation of duties, audit evidence and incident monitoring.

A customer might route a deployment, repository change, account operation,
or financial proposal through Trace. These are **target workflows**, not
currently supported provider mutations. Today the deployed broker supports
only fixed GitHub repository metadata reads and the older simulated refund
sandbox. Other provider writes and money movement remain disabled.

## Organization decision component — local milestone

`traceproof.organization_policy` defines one tenant policy version and
authenticated principal-to-role assignments. It accepts exact
provider/action/scope rules (no wildcards) and fails closed for unknown
principals, cross-tenant requests, unknown operations, or conflicting
rules. Its canonical policy digest binds a request to tenant, requester,
policy contents/version, unique request identifier, operation, and scope.

Sensitive rules can require distinct reviewers for multiple roles.
For example, a commit proposal may require engineering and security
approval from different people; the requester cannot satisfy their own
approval. A reviewer with both roles counts only once. Expired,
cross-tenant, stale-policy or wrong-request evidence cannot satisfy the
quorum. A bounded bipartite matching algorithm assigns qualified reviewers
to distinct required role slots.

This component accepts **trusted, previously verified** Actor and Approval
objects. These dataclasses are not authentication tokens and are not safe
to construct from model input. Production integration must derive identity
from an authenticated request, validate reviewer identity at issuance and
retain approvals in an authoritative store. An allow decision is not a
single-use grant, provider execution, or new deployment.

## Deployment roadmap

| Milestone | Acceptance evidence |
| --- | --- |
| Personal gateway | Real authenticated fixed provider read, single-claim race, notification and audit verification |
| Organizational policy | Tenant-aware evaluator, versioned policy, exact operation scope, distinct reviewer quorum (local milestone) |
| Enterprise identity | OIDC/SAML identity mapping, authenticated workload identity, server-derived tenant boundaries, separate approval and executor roles, reauthorization on every claim |
| Durable approvals | Immutable issuance and review records, transactional reservation, expiration/revocation and policy-version checks; fault injection and concurrent integration tests |
| Provider adapters | Independently scoped installation credentials, explicit operation schemas, provider-specific idempotency and reconciliation, staged read-only then explicit write onboarding |
| Evidence and operations | Independently retained audit checkpoints, revocation and incident response, notification subscriptions, operational runbooks and monitored recovery |
| Adoption | Documented installation, SDK and example applications, evaluation harness, measured latency/availability and independent security review |

No corporate compliance, SOC 2, certification, or account-wide interception
claim is implied. A compromised workload that retains independent
credentials can bypass the gateway. Production deployment requires
restricting those credentials and independently testing enforcement.

## Verification

The local tests exercise role assignment, default denial, tenant isolation,
unknown operation, request payload injection, two-role quorum, duplicate
reviewer, self-approval, expiration, binding to the request and policy
version, exact scope compilation and reproducible digest. No real provider
write or tenant deployment is attempted by these tests.
