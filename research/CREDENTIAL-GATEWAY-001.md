# Independent credential gateway — development release

## Purpose

This opt-in stack advances Trace from a trusted-host authorization decision
to a provider credential broker. Unlike account grants, the executor itself
calls GitHub and determines the outcome. The only supported operation is a
fixed GET of one configured repository's metadata. No real mutation, GitHub
commit, deletion, money movement, or arbitrary financial API is implemented.
The existing private sandbox stays unchanged.

## Trust boundaries

1. The human operator reviews an exact provider/action/scope and invokes the
   private approver with a bounded TTL (1–300 seconds). An IAM-approved request
   creates an immutable-by-protocol approval event. Assign approver invocation
   to a separate human-controlled identity; no model or agent role should
   receive that permission. IAM authorization is not itself proof of human
   presence; use an MFA-backed operator session and CloudTrail Lambda data
   events to attribute invocations.
2. The agent can invoke only the executor, submitting that exact proposal
   and approval ID. The ID is an unguessable one-use reference; treat it as
   sensitive. No actor field is trusted. A consistent read checks approval
   identity, hash, proposal fingerprint, and expiry.
3. A conditionally created claim event is the single-use reservation. A
   conditional conflict or ambiguous write never dispatches. Only the
   executor's execution role can read the configured GitHub secret.
4. The broker sends an HTTPS GET to the configured GitHub repository. It
   rejects redirects, arbitrary hosts, extra request fields, and mismatched
   provider identity. The response is bounded, validated, and discarded.
   The model gets only an outcome code.
5. The executor appends an outcome event, never accepting an outcome from
   the caller. The approval, claim and result are hash-linked. Each
   confirmed append emits a checkpoint to a separate CloudWatch log group.

The broker can prevent operations **through the broker**, not actions made
with unrelated credentials. Real protection depends on revoking or
restricting all independent agent credentials, and assigning explicit IAM
invocation permissions. This repository does not modify those identities or
claim that other account access has been disabled.

## Deployment prerequisites (not yet deployed)

- Create a fine-grained GitHub PAT limited to the selected repository with
  read-only Metadata permissions, no additional repository/account write
  permissions and a short expiry. Prefer an organization-controlled GitHub
  App installation token in a future version. The broker cannot verify the
  credential's actual provider-side scope merely by reading metadata.
- Store the token as a plain SecretString (not JSON) in one existing AWS
  Secrets Manager secret; do not paste it into a conversation, git, or
  CloudFormation. Use the AWS-managed Secrets Manager key; if a customer-
  managed key is necessary, add a separately reviewed scoped KMS grant.
- Supply the full secret ARN and repository name to the separate
  CloudFormation stack. The secret ARN is not the secret value.
- Configure an existing authorized SNS topic for alerts (optional). With no
  topic, alarms record state but do not deliver notifications.
- Grant the human principal only the approver Lambda's invocation ARN;
  grant the agent only the executor Lambda ARN. Neither principal should
  have access to the secret, audit writes, IAM changes or Lambda updates.
  Execution roles are created by the template, not caller policies.
- Enable CloudTrail Lambda data events and retain or export checkpoint logs
  into a separately administered append-only destination before production.
  CloudWatch logs in this template retain 90 days; DynamoDB events are
  retained with PITR and deletion protection. Review cost and retention.

Generate: `python3 infra/build-credential-gateway.py`.
Review: `infra/trace-credential-gateway.json`. Deploy to a **new** stack,
not the existing refund/read-grant stack, with CAPABILITY_IAM after
validation and operator approval. The stack has no public function URL.
It provisions two Lambda functions, two roles, an on-demand audit table,
two log groups and CloudWatch filters/alarms. AWS charges may apply.

Example approval (invoke approver):
```json
{"op":"approve","proposal":{"provider":"github","action":"repository_metadata","scope":"owner/repo"},"ttl_seconds":120}
```
Example execution (invoke executor with approval returned by the human):
```json
{"op":"execute","approval":"<approval-id>","proposal":{"provider":"github","action":"repository_metadata","scope":"owner/repo"}}
```

## Audit and response semantics

Each record is keyed by stage and approval ID. The approver role can put
only approval keys. The executor role can read approval keys and put only
claim/result keys; neither has UpdateItem or DeleteItem. Conditional puts
protect against duplicate records under honest runtime code. IAM does not
require the conditional expression, so a compromised role with PutItem
could replace records within its own stage. Hash chains alone do not
protect against full history recomputation or tail deletion: compare
`valid_chain(rows, expected_tip)` against a separately preserved checkpoint.
The protocol is not WORM storage, cryptographic signatures, or a provider-
signed receipt; stronger independent anchoring is a production prerequisite.

A lost claim acknowledgement sacrifices availability rather than risking
double dispatch. A lost completion acknowledgement returns unknown; never
retry the provider automatically. A new explicit approval is a new
operation, not cross-approval exactly-once. Expiry is checked at reservation
and immediately before beginning the provider call, not a guarantee that
the network finishes before expiry. Provider failures are conservatively
unknown. A claim without a result is an investigation signal.

## Monitoring and validation

CloudWatch alarms are configured for five policy/claim denials in five
minutes, any audit/provider/unknown error in five minutes and Lambda runtime
errors. A noisy denial alarm is intentionally distinct from provider
uncertainty. A production deployment must exercise alarm delivery, review
missing result records, monitor throttling and configure a separate audit
checkpoint destination. The template is not deployed and alarms are not
live. No scoped GitHub credential is created, read or used by these tests.

Local verification: 131 tests passed (117 existing plus 14 broker tests),
including 16 concurrent workers competing for one approval, scope
substitution, attempted mutations, expiry, forged approval operation,
lost claim/completion responses, provider failure, audit corruption and
truncation, HTTP endpoint constraints, role policy and inline code loading.
These use contract fakes, not a deployed DynamoDB or GitHub API. No
production guarantee or live credential enforcement is asserted.

## Sandbox deployment and live verification — 2027-01-01

The opt-in credential broker and dedicated alert stack were provisioned in
Ohio (us-east-2) separately from the existing Trace sandbox. Both reached
CREATE_COMPLETE; DescribeEvents returned no validation errors. The alert
stack template is `infra/trace-broker-alerts.json`. AWS ValidateTemplate
passed; full cfn-lint/cfn-guard checks were unavailable and explicitly
skipped for this sandbox. No account-level CloudTrail trail was returned,
so independent invocation attribution remains incomplete.

- Local regression suite: 131/131 passed. The broker PR's two GitHub
  workflows and Vercel check passed at the pre-alert-template revision.
- A dedicated empty Secrets Manager secret was created. At the time of this
  verification it had no AWSCURRENT version; a real provider read has not
  succeeded and provider-side credential scope has not been verified.
- Live invalid actions (including deletion, commit, cross-repository scope,
  financial-provider substitution, and a forged approver operation) were
  denied. An unknown approval returned APPROVAL_UNAVAILABLE.
- A valid approval was issued. Of five simultaneous executor invocations,
  four returned CLAIM_NOT_CONFIRMED. One consumed the approval and returned
  EXECUTION_UNKNOWN with the empty secret. No provider mutation was attempted.
- DynamoDB contained three events (approval, claim, result); their links
  matched and the result tip matched the separate CloudWatch checkpoint.
  This checks links and checkpoint agreement, not independent immutable
  anchoring or a provider-signed outcome.
- Six CloudWatch alarms are configured with the dedicated encrypted SNS
  topic; the encrypted SQS test receiver has a confirmed subscription.
  CloudWatch action history confirmed successful execution for the
  executor uncertainty alarm and the queue returned a matching ALARM
  notification from that topic. Duplicate SQS deliveries are possible.
  No personal email or other external notification recipient was added.

The operator must enter a fine-grained GitHub token directly in Secrets
Manager, then a fresh approval and live read can verify provider access.
The independent caller IAM identities, external audit anchoring and
CloudTrail data events are still production prerequisites. The legacy
sandbox is unchanged. Costs may include Lambda, CloudWatch, on-demand
DynamoDB/PITR, Secrets Manager, KMS, SNS and SQS.

## Credential-enabled live verification — 2027-01-01

After the operator populated the secret, a first five-way claim race
returned one EXECUTION_UNKNOWN and four CLAIM_NOT_CONFIRMED. A fresh
approval also returned unknown. The broker gained a bounded provider
failure label (no secret, HTTP body, or exception detail); 132 local tests
passed, AWS ValidateTemplate succeeded and the existing stack reached
UPDATE_COMPLETE without adding resources or changing permissions. The
bounded diagnostic identified CREDENTIAL_FORMAT. The operator corrected
the stored value through Secrets Manager; the secret was never retrieved
by the development host.

A new explicit approval resulted in EXECUTED, and a second invocation
with that same approval returned CLAIM_NOT_CONFIRMED. Three strongly
consistent DynamoDB GetItem reads established that the approval, claim
and result hashes and links were valid, the recorded outcome was
succeeded, and the tip matched the CloudWatch completion checkpoint.
The broker performed the configured GitHub metadata read and discarded
its response. No write or financial operation was attempted. This does
not independently certify the provider token's permission set or prove
account-wide interception; the production prerequisites remain.

The local organizational policy evaluator is documented separately in
`research/ORGANIZATION-POLICY-001.md` (139 full-suite tests pass). It is
not wired into the deployed broker yet.
