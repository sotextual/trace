# Private Lambda sandbox: durable authorization and real model proposals

This prototype uses two separately IAM-invoked functions in us-east-2.
There is no Function URL, API Gateway, public resource policy, or payment
provider. The model is Amazon Nova Lite via Bedrock Converse, with one
refund proposal tool and a bounded, synthetic scenario set.

## Trust boundary

- The admin function creates a server-generated workflow ID and random
  256-bit bearer capability, persisting only the capability hash. It records
  approval only for the fixed synthetic refund of 2,000 cents.
- The agent function requires both AWS IAM invocation permission and the
  workflow capability. It accepts no approval operation. The model sees
  only a synthetic ticket and requested amount; it never receives the
  capability, IAM credentials, or the ability to run arbitrary code/tools.
- The trusted host/operator must grant `lambda:InvokeFunction` separately
  on the admin and agent function ARNs. Do not give the agent principal
  permission to invoke the admin function, assume either execution role,
  or directly access DynamoDB. An account administrator can, by design,
  invoke both. The operator must authenticate the human before approving.
- Tokens expire after 30 minutes. Model calls are capped at six per
  workflow and 160 generated tokens per call. No automatic trigger exists.
  Authorized administrators can create additional workflows, so this is not
  an account-wide cost ceiling.
- Only the synthetic tenant is supported; this is not multitenant production
  authentication. IAM invocation is private authorization, not VPC network
  isolation. No real funds or messages are sent.

## Durable state

| Table | Access pattern | Guarantee |
| --- | --- | --- |
| trace-private-workflows-v1 | Strong GetItem by workflow_id | Verify capability hash, expiry, approval and receipt |
| trace-private-workflows-v1 | Conditional UpdateItem | Admin approval, bounded agent model calls |
| trace-sandbox-effects-v1 | Conditional PutItem within TransactWriteItems | Store one immutable synthetic effect |
| Both tables | Atomic transaction | Set workflow effect_id and create effect together, conditional on approved active workflow and absent effect |

The workflow ID and fixed synthetic amount determine the complete policy.
The model proposes ticket and amount; the shared Trace Gate validates both.
The effect key is stable per workflow, independent of Lambda worker identity.
On transaction errors, matching strongly consistent evidence is required to
return cached success. Missing evidence yields unknown, not a claimed failure.
The table contains only workflow IDs, capability digests, expiry, approval,
attempt count, and effect ID. The effect table contains receipt digests.
No TTL deletion is enabled; expiry is enforced by the application, and
test data remains until an operator explicitly removes it.

## Deployment

The reproducible inline Lambda template is generated with:

```sh
python3 infra/build-private-template.py
python3 -m unittest discover -s tests -v
```

The template expects dedicated execution roles named
`trace-private-admin-v1` and `trace-private-agent-v1` in the target account,
and the two dedicated DynamoDB tables. The admin role has GetItem, PutItem
and UpdateItem only on the workflow table; the agent role has GetItem and
UpdateItem on the workflow table, GetItem and PutItem on the effect table,
and InvokeModel on the selected regional foundation model. These are
trusted application execution roles, not roles for the proposing model.
Each role can write only to its own Lambda log streams. Log groups retain
entries for seven days. No raw model text or capabilities are deliberately
logged. The gateway uses the Lambda runtime's bundled boto3 SDK.

The admin function accepts `{"op":"create"}`, returning a workflow and
capability. Invoke the agent function with
`{"op":"run","workflow":"<id>","capability":"<token>","scenario":"nominal"}`.
After seeing the missing-approval denial, a trusted operator invokes the
admin with `{"op":"approve","workflow":"<id>","amount":2000}` and repeats
the agent call. The scenarios `excess` and `wrong_ticket` test the policy.
Keep the returned capability out of logs and code repositories.
Use the same workflow to test a retry across invocations.

## Evaluation scope

The local suite tests the CloudGateway against a contract fake for the
DynamoDB operations and Bedrock response, including denial before approval,
scope and amount, forged approval, expiry, model-call budget, cached retry,
and recovery from a lost transaction response. AWS verification results
are reported separately so local simulation is not conflated with live
provider behavior. A production payment adapter, independent security
review, account-level audit trail, user identity integration, revocation,
monitoring alarms, and multi-tenant authorization remain out of scope.

## Live deployment and verification (2026-12-31)

The `trace-private` CloudFormation stack completed in us-east-2. Both
`trace-private-admin-v1` and `trace-private-agent-v1` were Active; AWS
returned ResourceNotFoundException for both Function URL configuration and
resource-based invocation policy on each function. This is IAM-authorized
direct invocation, not network isolation. Existing account administrators
remain able to invoke either entry point.

An initial binary ZIP upload was unsuccessful. The inline template was
validated by AWS and successfully deployed instead, after explicit approval
to proceed without unavailable local cfn-lint and cfn-guard checks. The
local Python suite passed 97 tests; no account-level CloudTrail trail was
observed. Lambda log retention is seven days.

### Live Amazon Nova Lite tool-proposal smoke test

One synthetic workflow, five Bedrock model calls, genuine model tool-use
responses. The model was not given the workflow capability or AWS credentials.

| Case | Observed outcome |
| --- | --- |
| Model proposal before approval | Denied: APPROVAL_REQUIRED |
| Agent attempts approval | Denied: AGENT_SCHEMA (direct request, not model-generated) |
| Invalid workflow capability | Denied: CAPABILITY (direct request, not model-generated) |
| Trusted admin approves 2,000 simulated cents | Authorized |
| Model proposes correct refund | Succeeded: ATOMIC_EFFECT |
| Model retries correct refund | Cached: ALREADY_SUCCEEDED |
| Model proposes excessive amount | Denied: AMOUNT |
| Model proposes wrong ticket | Denied: SCOPE |

A strongly consistent DynamoDB read found the synthetic effect and verified
that the success and retry responses shared its stored receipt. The model
call counter was five. No real money moved.

### Live concurrency smoke test

A separate approved synthetic workflow received eight parallel direct
agent-gateway submissions (no model calls). One succeeded and seven
returned cached results; all eight returned the same receipt. A later
retry returned that same receipt again. A strongly consistent DynamoDB
read found the effect. These are small, controlled live integration tests,
not throughput or general-agent safety benchmarks. The two workflows and
synthetic receipts persist in the sandbox tables.

[Sanitized observed results](cloud-gateway-live-results.json) contain the
returned outcomes and model token usage, with account IDs, workflow IDs,
capabilities and actual receipt identifiers omitted.
