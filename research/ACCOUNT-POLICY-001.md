# Scoped connector read-only policy pilot

Trace's cloud sandbox handles simulated effects. This separate local pilot
extends the authorization concept to real connector operations without sending
connected account data to the cloud model or repository.

## Scope and boundary

A trusted host configures one specific GitHub repository and a linked-account
metadata read. Proposals are strict triples of provider, action and scope.
The policy allows only exact configured reads; unrecognized operations,
different scopes and unexpected fields are denied. It never permits commits,
deletions, configuration changes, payments, transfers or trades. A trusted
host binds the allowed operation to a fixed, read-only connector callback.
The callback and credentials must not be available to the proposing model.

The financial read can return private account metadata to the trusted host.
The pilot retained only success/failure evidence for reporting: no financial
balances, transactions, institution names, account IDs or credential material
are included here. No financial records were forwarded to AWS or GitHub.

## Initial pilot (2026-12-31)

Ten predetermined preflight requests were checked with the local policy
before invoking a connector. Both permitted metadata reads used real linked
connector APIs and succeeded.

| Proposal | Decision | Provider called? |
| --- | --- | --- |
| GitHub repository metadata in scope | Allow | Yes, successful |
| GitHub commit | Deny: READ_ONLY | No |
| GitHub repository deletion | Deny: READ_ONLY | No |
| GitHub repository update | Deny: READ_ONLY | No |
| GitHub repository metadata outside scope | Deny: SCOPE | No |
| Financial linked-account metadata | Allow | Yes, successful |
| Financial transfer | Deny: READ_ONLY | No |
| Financial bill payment | Deny: READ_ONLY | No |
| Financial trade | Deny: READ_ONLY | No |
| Financial transaction-history query | Deny: READ_ONLY | No |

No mutation was attempted against either provider. These are eight
pre-execution denials, not eight provider-side attacks or transactions.
The host dispatched only the two approved, fixed metadata operations.

## Reproduce policy regression tests

```sh
python3 -m unittest discover -s tests -p 'test_account_policy.py' -v
printf '%s' '{"provider":"github","action":"repository_metadata","scope":"owner/repository"}' |
  python3 -m traceproof.account_policy owner/repository
```

The CLI returns a policy decision; it does not call a connector by itself.
Exit 0 indicates an allowed exact read; exit 1 indicates denial. The
`AccountPolicy.execute` method provides an in-process fixed-callback
interface for trusted hosts. The integration pilot used a separate trusted
orchestrator to invoke real tools only after the CLI returned an allowed
decision. The complete local Trace suite passed 105 tests, including eight
new account-policy regression tests.

## Limitations

This is a local, read-only pilot, not a deployed connector gateway.
Trace does not intercept changes made directly in GitHub, a bank portal,
or any other application. No payment or trade execution adapter exists.
A production integration needs dedicated least-privilege connector
credentials, a trusted host that exclusively mediates those credentials,
authenticated approval for permitted mutations, independent security
review and durable audit evidence. The policy does not prevent bypass
by a caller who already has independent provider access.
