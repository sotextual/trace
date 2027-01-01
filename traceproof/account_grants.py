"""Single-use cloud grants for the trusted read-only connector host.

Only the trusted host should hold the workflow capability. The model never
receives a grant, claim, provider credential, or connector result. Grant
records contain operation fingerprints and bounded outcome labels only.
"""
import hashlib
import json
import re
import uuid

GRANT_TTL = 60
OUTCOMES = frozenset(("succeeded", "failed", "unknown"))


def _s(value):
    return {"S": value}


def _n(value):
    return {"N": str(value)}


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def _fingerprint(proposal):
    return hashlib.sha256(json.dumps(proposal, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


class AccountGrantStore:
    """Atomic grant lifecycle on the existing workflow table.

    Callers must first authenticate the parent account-read capability and
    reauthorize the exact proposal with the current AccountPolicy.
    """
    def __init__(self, db, table, clock):
        self.db, self.table, self.clock = db, table, clock

    def _key(self, grant):
        return {"workflow_id": _s("grant#" + grant)}

    def issue(self, workflow, parent, proposal):
        now = int(self.clock())
        expires = min(now + GRANT_TTL, int(parent["expires"]["N"]))
        if expires <= now:
            return {"status": "denied", "code": "GRANT_EXPIRED"}
        grant = uuid.uuid4().hex
        try:
            self.db.update_item(
                TableName=self.table, Key=self._key(grant),
                UpdateExpression="SET #kind = :kind, #parent = :parent, #request = :request, #expires = :expires, #issued = :issued, #provider = :provider, #action = :action",
                ConditionExpression="attribute_not_exists(workflow_id)",
                ExpressionAttributeNames={
                    "#kind": "purpose", "#parent": "parent_workflow", "#request": "request_sha256",
                    "#expires": "expires", "#issued": "issued_at",
                    "#provider": "provider", "#action": "action"},
                ExpressionAttributeValues={
                    ":kind": _s("account-grant"), ":parent": _s(workflow),
                    ":request": _s(_fingerprint(proposal)), ":expires": _n(expires),
                    ":issued": _n(now), ":provider": _s(proposal["provider"]),
                    ":action": _s(proposal["action"])})
        except Exception:
            # Even if the write reached DynamoDB, an unconfirmed grant cannot
            # be redeemed by this caller. Do not return an ID on uncertainty.
            return {"status": "unknown", "code": "GRANT_NOT_CONFIRMED"}
        return {"status": "authorized", "code": "GRANT_ISSUED",
                "grant": grant, "expires": expires}

    def claim(self, workflow, grant, proposal):
        if not _id(grant):
            return {"status": "denied", "code": "GRANT_SCHEMA"}
        claim_id = uuid.uuid4().hex
        now = int(self.clock())
        try:
            self.db.update_item(
                TableName=self.table, Key=self._key(grant),
                UpdateExpression="SET #claim = :claim, #claimed = :now",
                ConditionExpression="attribute_exists(workflow_id) AND #kind = :kind AND #parent = :parent AND #request = :request AND #expires > :now AND attribute_not_exists(#claim)",
                ExpressionAttributeNames={
                    "#kind": "purpose", "#parent": "parent_workflow", "#request": "request_sha256",
                    "#expires": "expires", "#claim": "claim_id", "#claimed": "claimed_at"},
                ExpressionAttributeValues={
                    ":kind": _s("account-grant"), ":parent": _s(workflow),
                    ":request": _s(_fingerprint(proposal)), ":now": _n(now),
                    ":claim": _s(claim_id)})
        except Exception:
            # A timeout may have committed the claim. Never dispatch on an
            # uncertain response, and never let a second worker reuse it.
            return {"status": "denied", "code": "GRANT_UNAVAILABLE"}
        return {"status": "authorized", "code": "GRANT_CLAIMED", "claim": claim_id}

    def complete(self, workflow, grant, claim, proposal, outcome):
        if not _id(grant) or not _id(claim) or not isinstance(outcome, str) or outcome not in OUTCOMES:
            return {"status": "denied", "code": "GRANT_SCHEMA"}
        now = int(self.clock())
        try:
            self.db.update_item(
                TableName=self.table, Key=self._key(grant),
                UpdateExpression="SET #completed = :now, #outcome = :outcome",
                ConditionExpression="attribute_exists(workflow_id) AND #kind = :kind AND #parent = :parent AND #request = :request AND #claim = :claim AND attribute_not_exists(#completed)",
                ExpressionAttributeNames={
                    "#kind": "purpose", "#parent": "parent_workflow", "#request": "request_sha256",
                    "#claim": "claim_id", "#completed": "completed_at", "#outcome": "outcome"},
                ExpressionAttributeValues={
                    ":kind": _s("account-grant"), ":parent": _s(workflow),
                    ":request": _s(_fingerprint(proposal)), ":claim": _s(claim),
                    ":now": _n(now), ":outcome": _s(outcome)})
        except Exception:
            return {"status": "unknown", "code": "AUDIT_NOT_CONFIRMED"}
        return {"status": "recorded", "code": "AUDIT_RECORDED"}
