"""Deterministic, tenant-aware policy evaluation for an enterprise broker.

This module is a decision component, not a provider dispatcher. Callers must
supply authenticated identity and independently verified approval records from
a trusted store; never pass model-generated identities or approval evidence.
"""
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import json
import re


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True).encode()).hexdigest()


ID = re.compile(r"[A-Za-z0-9_.-]{1,100}")


def _identity(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


@dataclass(frozen=True)
class Actor:
    tenant: str
    subject: str


@dataclass(frozen=True)
class Approval:
    """Verified record from a trusted approval service, not submitted by agent."""
    tenant: str
    reviewer: str
    request_digest: str
    expires: int


@dataclass(frozen=True)
class Decision:
    disposition: str
    code: str
    request_digest: str | None = None
    required_reviewer_roles: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    provider: str
    action: str
    scope: str
    requester_roles: tuple[str, ...]
    reviewer_roles: tuple[str, ...] = ()


class OrganizationPolicy:
    """One immutable tenant policy version; no implicit wildcard permissions."""
    def __init__(self, tenant, version, members, rules):
        if not _identity(tenant) or not _identity(version):
            raise ValueError("invalid tenant or version")
        self.tenant, self.version = tenant, version
        roles = {}
        for subject, assigned in members.items():
            if not _identity(subject) or not isinstance(assigned, (tuple, list)) or not assigned or any(
                    not _identity(role) for role in assigned):
                raise ValueError("invalid identity assignment")
            roles[subject] = frozenset(assigned)
        self._roles = roles
        self._rules = {}
        for rule in rules:
            if not isinstance(rule, Rule) or not _identity(rule.provider) or not _identity(rule.action):
                raise ValueError("invalid rule")
            if (not isinstance(rule.scope, str) or not rule.scope or len(rule.scope) > 256
                    or "*" in rule.scope or "?" in rule.scope):
                raise ValueError("exact scopes only")
            if (not rule.requester_roles or any(not _identity(r) for r in
                    (*rule.requester_roles, *rule.reviewer_roles))):
                raise ValueError("invalid rule roles")
            key = rule.provider, rule.action, rule.scope
            if key in self._rules:
                raise ValueError("ambiguous rule")
            self._rules[key] = Rule(rule.provider, rule.action, rule.scope,
                                    tuple(rule.requester_roles), tuple(rule.reviewer_roles))
        self.digest = fingerprint({"tenant": tenant, "version": version,
            "members": {k: sorted(v) for k, v in roles.items()},
            "rules": [{"provider": r.provider, "action": r.action, "scope": r.scope,
                       "requester_roles": sorted(r.requester_roles),
                       "reviewer_roles": sorted(r.reviewer_roles)}
                      for _, r in sorted(self._rules.items())]})

    def _binding(self, actor, request):
        return fingerprint({"tenant": self.tenant, "subject": actor.subject,
                            "policy": self.digest, "request": request})

    def reviewer_eligible(self, reviewer, requester, request):
        """Only a distinct, configured reviewer for this exact operation."""
        if (not isinstance(reviewer, Actor) or not isinstance(requester, Actor)
                or reviewer.tenant != self.tenant or requester.tenant != self.tenant
                or not _identity(reviewer.subject) or reviewer.subject == requester.subject):
            return False
        try:
            rule = self._rules.get((request["provider"], request["action"], request["scope"]))
        except (KeyError, TypeError):
            return False
        return bool(rule and self._roles.get(reviewer.subject, frozenset()).intersection(rule.reviewer_roles))

    def evaluate(self, actor, request, approvals=(), *, now):
        if (not isinstance(actor, Actor) or actor.tenant != self.tenant
                or not _identity(actor.subject) or actor.subject not in self._roles):
            return Decision("deny", "IDENTITY_OR_TENANT")
        if (not isinstance(request, dict) or set(request) != {"request_id", "provider", "action", "scope"}
                or not _identity(request["request_id"]) or not _identity(request["provider"])
                or not _identity(request["action"]) or not isinstance(request["scope"], str)):
            return Decision("deny", "REQUEST_SCHEMA")
        snapshot = dict(request)
        rule = self._rules.get((snapshot["provider"], snapshot["action"], snapshot["scope"]))
        if not rule or not set(rule.requester_roles).intersection(self._roles[actor.subject]):
            return Decision("deny", "DEFAULT_DENY")
        binding = self._binding(actor, snapshot)
        if not rule.reviewer_roles:
            return Decision("allow", "POLICY_ALLOW", binding)
        if type(now) is not int:
            return Decision("deny", "CLOCK_SCHEMA", binding)
        # Distinct reviewers must satisfy distinct role slots, even when a single
        # reviewer has multiple roles. Bounded bipartite matching avoids an
        # exponential search across reviewers.
        # The configured member set, not a prototype-wide 8/64 limit,
        # bounds the quorum and trusted approval input.
        if (not isinstance(approvals, (list, tuple)) or len(approvals) > len(self._roles)
                or len(rule.reviewer_roles) >= len(self._roles)):
            return Decision("deny", "APPROVAL_LIMIT", binding)
        candidates = set()
        for approval in approvals:
            if (isinstance(approval, Approval) and approval.tenant == self.tenant
                    and _identity(approval.reviewer) and approval.reviewer != actor.subject
                    and approval.reviewer in self._roles
                    and approval.request_digest == binding and type(approval.expires) is int
                    and approval.expires > now):
                candidates.add(approval.reviewer)
        slots = tuple(rule.reviewer_roles)
        # Iterative augmenting-path matching: no recursion depth limit.
        reviewer_slot = {}
        slot_reviewer = {}
        role_candidates = {
            role: tuple(sorted(r for r in candidates if role in self._roles[r]))
            for role in set(slots)
        }
        for root in range(len(slots)):
            waiting = deque([root])
            seen_slots = {root}
            came_from = {}
            matched = False
            while waiting and not matched:
                slot = waiting.popleft()
                for reviewer in role_candidates[slots[slot]]:
                    if reviewer in came_from:
                        continue
                    came_from[reviewer] = slot
                    previous = reviewer_slot.get(reviewer)
                    if previous is not None:
                        if previous not in seen_slots:
                            seen_slots.add(previous)
                            waiting.append(previous)
                        continue
                    # Flip the path until reaching the unmatched root slot.
                    node = reviewer
                    while node is not None:
                        target = came_from[node]
                        old = slot_reviewer.get(target)
                        slot_reviewer[target] = node
                        reviewer_slot[node] = target
                        node = old
                    matched = True
                    break
            if not matched:
                return Decision("approval_required", "APPROVAL_QUORUM_REQUIRED", binding, slots)
        return Decision("allow", "APPROVAL_QUORUM_MET", binding, slots)
