# Phase 4: identity, AWS client, and integration foundations

Phase 3's three deployed private Lambda entry points use deployment-fixed
actor mappings. The Phase 4 caller policy template creates **unattached**
managed IAM policies for agent, engineering reviewer and security reviewer.
Each allows only lambda:InvokeFunction on its exact corresponding function
ARN. It has no secret, provider, DynamoDB, IAM administration, wildcard
function or policy attachment permission. This does not create people or
proof of independent reviewer identity.

## Use the AWS console or SDK

The existing Phase 3 pilot is operational. Use the Lambda console in
us-east-2 and the example JSON in [the cloud pilot runbook](ORGANIZATION-CLOUD-001.md).
For local development with a correctly configured AWS profile, install
boto3 in a project virtual environment, then use the SDK:

```python
from traceproof.aws_client import TraceAWSClient

# Replace with the actual stack output ARN, never credentials.
agent = TraceAWSClient.connect(
    "arn:aws:lambda:us-east-2:<account>:function:trace-organization-pilot-agent",
    "agent",
    profile="trace-agent",
)
print(agent.propose("my-new-request"))
# Wait until two independent reviewers approve.
print(agent.execute("my-new-request"))
```
A reviewer uses their own profile and correct function ARN, and calls
`review("my-new-request", approve=True)`. The SDK does not automatically
retry, re-approve, or obtain a new authorization. The identity credential
chain stays in boto3. SDK role checks are convenience only; IAM is the
security boundary. Only synthetic actions are currently supported by this
client. The distinct existing credential broker continues to mediate
real read-only GitHub metadata access.

## Operator assignment

Use existing IAM Identity Center or federated AWS roles where available,
with separate human principals for each reviewer and a workload role for
the agent. Assign only the matching managed policy to each identity.
Review other identity policies, resource permissions, permission
boundaries and SCPs first; an attached Allow does not remove existing
broader rights, and AWS administrators can deliberately bypass pilot
separation. No automatic identity attachment is included. Do not use
long-lived AWS access keys for new humans. Test positive and negative
invocation permissions from each independently authenticated identity.
For production, use direct IAM or an enterprise OIDC JWT boundary with
server-derived tenant and principal mapping; do not trust client-supplied
role or tenant labels.

## Limits and roadmap

This is an initial Phase 4 integration surface, not SAML/OIDC federation or
a full corporate provider catalog. The next requirements are actual
independently authenticated IAM/SSO caller assignments, provider-specific
adapters and scoped credentials per tenant, active policy and revocation
generation in cloud storage, external audit anchoring, and monitored
production rollout. No real GitHub mutations or financial APIs are enabled.

Full local test suite: 166 passes including SDK ambiguous-response behavior,
role/ARN validation, and checks that all three policies are unattached and
grant only exact function invocation.

## AWS verification — 2027-01-01

The `trace-organization-callers` CloudFormation stack in us-east-2 reached CREATE_COMPLETE. ValidateTemplate succeeded and no validation errors were returned by DescribeEvents. The three deployed managed policy documents each allow only the exact corresponding private Lambda invocation ARN. GetPolicy returned attachment count zero for all three; no existing identity or provider permission was modified. Independent identity assignment and invocation tests remain pending. Local cfn-lint/cfn-guard were unavailable and skipped by approval for this sandbox; the full local application regression suite passed 166 tests.
