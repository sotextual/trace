# Trusted host capability boundary

The offline verifier accepts actor labels from trusted input. The live
gateway must not accept those strings from an untrusted model.

`traceproof.gateway` separates short-lived, workflow-scoped agent and
approver capabilities. The trusted host authenticates the caller before
issuing a capability. The gateway verifies its HMAC, audience, workflow,
role and expiration before it invokes the ledger. Proposal JSON can contain
only `action` and `args`; the gateway derives the actor.

| Capability | Permitted requests |
| --- | --- |
| Agent | Read authorization, refund and send proposals |
| Approver | Record approval of the frozen task amount |
| Invalid, expired, or out of scope | No ledger or provider call |

A refund still needs exact amount, tenant, ticket and persisted approval.
Identical retries return the cached outcome. Capability tokens are bearer
credentials: do not expose them in logs, use TLS for network transport,
and protect the signing key and provider credentials from the model.
The maximum supported token lifetime is 15 minutes (default five minutes).
No token revocation mechanism or external identity provider is included;
rotate the signing key to invalidate old capabilities. The trusted host
must choose globally unique workflow IDs and must never issue a human
capability just because an agent claims the user approved something.

The AWS sandbox example uses ephemeral keys and a synthetic approval.
It is not a real user login, distributed ledger, public API, or deployed
production authentication service. An approval is recorded by the existing
ledger and remains valid for that workflow; capability expiry limits new
requests, not the prior approval's lifetime. If approval revocation or
one-time human consent is needed, it requires a separate lifecycle design.

## Verification

The local regression suite exercises role confusion, actor-field injection,
forged signatures, cross-workflow use, malformed tokens, expired and
future-dated tokens, wrong refund amount, wrong tenant, and successful
approval plus cached retry. The provider fake confirms blocked requests had
no effect. A live AWS authentication/authorization deployment is not yet
part of this experiment.
