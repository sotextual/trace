# Phase 3: managed organizational pilot

The cloud pilot uses one tenant per AWS stack, three IAM-only synchronous
Lambda functions, and one retained, encrypted, on-demand DynamoDB evidence
table. It is separate from the existing read-only credential broker and
does not retrieve any GitHub token or call any payment/provider API.

A deployment fixes the tenant's identifier, one exact synthetic resource
scope, request expiry and actor identities. The agent function proposes and
executes, while two independent reviewer functions issue one immutable-by-
protocol vote each. The row-level IAM permissions restrict each reviewer to
its own tenant and stage prefix; the agent role can write proposal, claim
and result records, but cannot write either reviewer record. The agent's
claim uses DynamoDB TransactWriteItems to check all three unchanged,
unexpired evidence records and conditionally create a unique claim in one
transaction. A conflict, uncertain acknowledgment or missing vote cannot
produce an execution receipt. No provider is contacted: execution writes a
synthetic result record referencing the claim's hash. A lost completion
is unknown and must not be automatically replayed.

This uses the same tenant-aware policy evaluator as the local Phase 3
service, but a narrower, deployment-fixed identity and review workflow.
The local dynamic policy generation lifecycle is not yet migrated. A
separate stack per tenant ensures that this pilot does not pretend to be an
enterprise multi-tenant identity service. Policy changes should use a new
version/new pilot, not mutate live deployment configuration mid-workflow.

## Run in AWS (Ohio)

Build with `python3 infra/build-organization-cloud.py`. Deploy using
`infra/trace-organization-cloud.json` and CAPABILITY_IAM in us-east-2,
only after approving resources and reviewing validation. Default tenant
`pilot`, scope `sandbox/repository`, request expiry 3600 seconds.

For an operator with AWS console access, open the Lambda functions belonging
to stack `trace-organization-pilot`. In the **Test** tab, invoke the agent
function with a fresh unique request ID:

```json
{"op":"propose","request_id":"my-demo-001","provider":"synthetic","action":"propose_change","scope":"sandbox/repository"}
```
Run the same review payload once on the engineering function and once on
the security function; real deployment requires different IAM principals.
```json
{"op":"review","request_id":"my-demo-001","approve":true}
```
Then invoke agent again:
```json
{"op":"execute","request_id":"my-demo-001"}
```
Expected: SYNTHETIC_EXECUTED once, CLAIM_NOT_CONFIRMED on replay. With only
one approval or a negative vote it returns APPROVAL_QUORUM_REQUIRED.
Vote rows cannot be overwritten through the approved protocol. Create a
new request ID for each new synthetic workflow.

## Security boundaries

No Function URL, API Gateway, external credentials or provider write access.
The execution roles are separate, but a privileged account principal able
to invoke all three functions can impersonate reviewers by choosing their
entry points. Assign separate IAM invocation permissions to independent
people/workloads before any organizational use. No such personal identity
assignments or CloudTrail data-event delivery settings are provisioned here.
Direct DynamoDB writers or administrators who can modify Lambda code/IAM
can bypass this prototype. Hash-linked evidence and checkpoint logs detect
tampering when compared with an independently retained checkpoint; these
logs do not constitute immutable third-party proof. The table uses PITR and
deletion protection, and evidence is retained. Logs retain 30 days.

Scope is explicitly synthetic; the stack never uses a GitHub credential,
real transaction, or account mutation. This is not an enterprise
production deployment. Next: independently authenticated caller identities,
active policy generation transactions, external immutable audit anchoring,
notification delivery and scoped provider-specific adapters.

Local verification: 163 tests pass, including eight new cloud contract
tests. They cover two distinct votes, replay, cross-tenant and schema
denials, expiration, negative votes, 16-way conditional claim races,
ambiguous claims, failed completion, audit-link verification, and inline
template role prefixes. Contract fakes are not evidence of cloud enforcement.

## Live verification — 2027-01-01

The `trace-organization-pilot` stack in us-east-2 reached CREATE_COMPLETE;
CloudFormation ValidateTemplate succeeded, and DescribeEvents returned no
validation errors. Full cfn-lint and cfn-guard were explicitly skipped for
this sandbox. No CloudTrail trail was returned, so independent invocation
attribution remains a production prerequisite.

| Probe | Result |
| --- | --- |
| Different resource scope | DEFAULT_DENY |
| Agent attempted reviewer operation | ROLE_OR_SCHEMA |
| Execute before reviews | APPROVAL_QUORUM_REQUIRED |
| Engineering vote | REVIEW_RECORDED |
| Execute after only engineering vote | APPROVAL_QUORUM_REQUIRED |
| Duplicate engineering vote | REVIEW_NOT_CONFIRMED |
| Security vote | REVIEW_RECORDED |
| Five concurrent execution claims | One SYNTHETIC_EXECUTED; four CLAIM_NOT_CONFIRMED |

Five strongly consistent DynamoDB reads confirmed the proposal,
engineering vote, security vote, claim and synthetic result hashes and
links were valid. The final tip matched its CloudWatch checkpoint. One
synthetic result was recorded. No real provider or account operation
was performed; the read-only credential broker was untouched.
