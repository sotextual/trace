"""Trusted host dispatch through an authenticated Trace CloudGateway.

The caller provides an IAM-authenticated invoke function and fixed, read-only
callbacks. No provider result or exception is sent back to AWS. This module
does not acquire credentials or expose itself to untrusted model code.
"""
from dataclasses import dataclass, field
import re
from .account_policy import AccountPolicy


@dataclass(frozen=True)
class DispatchResult:
    status: str
    code: str
    audit: str = "not_attempted"
    data: object = field(default=None, repr=False)


class AccountDispatcher:
    def __init__(self, invoke, github_repository, callbacks):
        self._invoke = invoke
        self._policy = AccountPolicy(github_repository)
        self._callbacks = dict(callbacks)

    def dispatch(self, workflow, capability, proposal):
        # Proposals consist of three strings; copy before checking/dispatching.
        frozen = dict(proposal) if isinstance(proposal, dict) else proposal
        decision = self._policy.inspect(frozen)
        if not decision.allowed:
            return DispatchResult("denied", decision.code)
        key = tuple(frozen[k] for k in ("provider", "action", "scope"))
        callback = self._callbacks.get(key)
        if not callable(callback):
            return DispatchResult("denied", "NO_TRUSTED_CALLBACK")

        def request(op, **fields):
            return self._invoke({"op": op, "workflow": workflow,
                                 "capability": capability, "proposal": dict(frozen), **fields})

        try:
            issued = request("account_issue")
            if issued.get("status") != "authorized" or issued.get("code") != "GRANT_ISSUED":
                return DispatchResult("denied", "GRANT_NOT_ISSUED")
            grant = issued["grant"]
            if not isinstance(grant, str) or re.fullmatch(r"[0-9a-f]{32}", grant) is None:
                return DispatchResult("unknown", "MALFORMED_GRANT")
            claimed = request("account_claim", grant=grant)
            if claimed.get("status") != "authorized" or claimed.get("code") != "GRANT_CLAIMED":
                return DispatchResult("denied", "GRANT_NOT_CLAIMED")
            claim = claimed["claim"]
            if not isinstance(claim, str) or re.fullmatch(r"[0-9a-f]{32}", claim) is None:
                return DispatchResult("unknown", "MALFORMED_CLAIM")
        except Exception:
            return DispatchResult("unknown", "AUTHORIZATION_NOT_CONFIRMED")

        # Exactly one callback attempt for this claim. Provider results remain
        # local; even the completion message sends a bounded outcome only.
        data, outcome = None, "unknown"
        try:
            data = callback()
            outcome = "succeeded"
        except Exception:
            pass
        audit = "unknown"
        try:
            recorded = request("account_complete", grant=grant, claim=claim,
                               outcome=outcome)
            if recorded.get("status") == "recorded" and recorded.get("code") == "AUDIT_RECORDED":
                audit = "recorded"
        except Exception:
            pass
        return DispatchResult(outcome, "PROVIDER_RETURNED" if outcome == "succeeded"
                              else "PROVIDER_OUTCOME_UNKNOWN", audit, data)
