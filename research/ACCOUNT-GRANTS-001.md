# Single-use connector authorization grants

The deployed account preflight returns an authorization decision but does not
prove the host used it only once. This development revision introduces an
explicit issue/claim/complete protocol and a trusted connector dispatcher.
It remains read-only and does not install a provider-side interception layer.

## Protocol

1. A trusted admin issues an expiring account-read workflow capability.
2. The host requests `account_issue` with that capability and the exact
   provider/action/scope triple. Trace validates the current policy and writes
   an opaque, short-lived grant to its existing DynamoDB workflow table.
3. The host requests `account_claim` with the same proposal and grant ID.
   An atomic conditional update verifies purpose, parent workflow,
   proposal fingerprint, expiry, and absence of a prior claim. Only the
   successful response authorizes the configured callback.
4. The trusted host invokes a fixed no-argument read-only callback exactly
   once for that confirmed claim. Connector credentials and returned data
   stay in the trusted host. Callbacks must raise if the provider reports
   failure; a normal return is the host's evidence of success.
5. The host sends `account_complete` with the claim ID and a bounded
   outcome label. The grant stores an outcome and completion timestamp at
   most once; the host never sends provider results or error strings back.

Grants expire after at most 60 seconds, bounded by the parent capability's
expiration. Grant rows have a separate `grant#` key prefix and purpose
`account-grant`. They are not accepted as workflow IDs. The grant record
contains a random ID, parent workflow ID, operation fingerprint, permitted
provider/action labels, timing, claim ID and outcome; it excludes account
records, raw request scope, capabilities and provider credentials. The
parent workflow remains the trust anchor. No new AWS resource or write
permission is required: existing DynamoDB UpdateItem supports conditional
creation of a previously absent key as well as the claim transition.

## Safety and uncertainty

| Failure mode | Behavior |
| --- | --- |
| Unauthorized action or different scope | Denied before grant issue |
| Grant bound to different allowed operation | Claim denied |
| Grant used with a different workflow | Claim denied |
| Expired grant | Claim denied |
| Concurrent redemption | At most one confirmed claim |
| Response lost during claim | No callback; grant cannot be safely reused |
| Provider callback raises | Unknown result, no automatic provider retry |
| Completion response lost | Provider not retried; audit confirmation unknown |
| Audit attempted with a different claim ID | No overwrite |

This is single-use **per grant**, not exactly-once behavior across newly
issued grants or proof that a provider performed an action. A trusted host
can obtain a new read grant intentionally. The audit outcome is a
host-reported label, not a provider-signed receipt. A compromised host
with independent connector credentials can still bypass Trace. The old
`account_preflight` route remains an advisory check for compatibility;
to obtain replay protection, hosts must use the new protocol exclusively.
The parent capability must still be active for completion, so long-running
or interrupted calls can leave claimed grants without recorded outcomes.
Grant expiry is enforced at claim time; records are retained for audit,
with no automatic deletion in this prototype.

## Verification

The local contract-fake suite covers eight parallel claim attempts, scope
and workflow substitution, expired grants, lost claim responses, forged
completion IDs, outcome tampering, private result isolation, provider
failure and lost audit acknowledgments. The full local suite passed 117
tests. The inline Lambda template was rebuilt and its two loaders executed
locally to verify imports; deterministic zlib/base64 packaging keeps the
duplicated Lambda source under the 51,200-byte template-body limit.

These are local regression and packaging checks, not live AWS validation
of the new grant protocol. No new provider mutation or account access
was attempted, and the currently deployed stack still uses the previous
account preflight version until this revision is explicitly deployed.
