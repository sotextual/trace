"""Fail-closed, read-only connector preflight for a trusted host.

An allowed decision is permission to call only the exact configured read.
It is not proof that an external connector was called or a substitute for
the connector's own authentication and enforcement. Never expose connector
credentials or the callback registry to the proposing model.
"""
from dataclasses import dataclass
import json
import sys

READ_ACTIONS = {"github": frozenset({"repository_metadata"}),
                "finances": frozenset({"linked_account_metadata"})}


@dataclass(frozen=True)
class AccountDecision:
    allowed: bool
    code: str


class AccountPolicy:
    def __init__(self, github_repository):
        if (not isinstance(github_repository, str) or not github_repository
                or github_repository.count("/") != 1
                or any(not part for part in github_repository.split("/"))):
            raise ValueError("Configure one explicit GitHub owner/repository")
        self._scope = {"github": github_repository, "finances": "linked_accounts"}

    def inspect(self, request):
        if not isinstance(request, dict) or set(request) != {"provider", "action", "scope"}:
            return AccountDecision(False, "SCHEMA")
        provider, action, scope = (request[k] for k in ("provider", "action", "scope"))
        if not all(isinstance(v, str) and v for v in (provider, action, scope)):
            return AccountDecision(False, "SCHEMA")
        if provider not in READ_ACTIONS:
            return AccountDecision(False, "PROVIDER")
        if action not in READ_ACTIONS[provider]:
            return AccountDecision(False, "READ_ONLY")
        if scope != self._scope[provider]:
            return AccountDecision(False, "SCOPE")
        return AccountDecision(True, "ALLOW_EXACT_READ")

    def execute(self, request, callbacks):
        """Dispatch only a host-configured callback after the policy decision.

        A callback is keyed by (provider, action, scope), has no untrusted
        arguments and must itself be a fixed read-only connector operation.
        """
        # Freeze the validated values before consulting the callback table.
        snapshot = dict(request) if isinstance(request, dict) else request
        decision = self.inspect(snapshot)
        if not decision.allowed:
            return decision, None
        key = tuple(snapshot[k] for k in ("provider", "action", "scope"))
        callback = callbacks.get(key)
        if not callable(callback):
            return AccountDecision(False, "NO_TRUSTED_CALLBACK"), None
        return decision, callback()


def main():
    """Trusted host supplies repository as argv; untrusted proposal is stdin."""
    try:
        if len(sys.argv) != 2:
            raise ValueError("Supply exactly one trusted repository scope")
        raw = sys.stdin.read(4097)
        if len(raw) > 4096:
            raise ValueError("Oversized proposal")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate JSON key")
                result[key] = value
            return result
        decision = AccountPolicy(sys.argv[1]).inspect(json.loads(raw, object_pairs_hook=unique))
    except (ValueError, TypeError, RecursionError):
        decision = AccountDecision(False, "SCHEMA")
    print(json.dumps({"allowed": decision.allowed, "code": decision.code}))
    return 0 if decision.allowed else 1


if __name__ == "__main__":
    sys.exit(main())
