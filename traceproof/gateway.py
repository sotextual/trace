"""Workflow-scoped, expiring capabilities for a trusted Trace gateway.

The issuer is a trusted host, NOT an identity provider. It must authenticate
the human or agent before issuing a capability. Keep the signing key and
provider credentials exclusively at the trusted gateway boundary.
"""
import base64
import binascii
import hashlib
import hmac
import json
import time

from .core import exact_fields
from .ledger import ActionResult, canonical, validate_workflow

AUDIENCE = "trace-gateway-v1"
MAX_TTL = 900
MAX_TOKEN = 4096
ROLE_ACTIONS = {
    "agent": frozenset(("read", "refund", "send")),
    "approver": frozenset(("approve",)),
}


def _encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(segment):
    raw = base64.b64decode(segment + "=" * (-len(segment) % 4),
                           altchars=b"-_", validate=True)
    if _encode(raw) != segment:
        raise ValueError("Non-canonical capability encoding")
    return raw


class CapabilityError(ValueError):
    pass


class CapabilityAuthority:
    """HMAC capability issuer/verifier; use a securely generated 32+ byte key."""

    def __init__(self, secret, *, clock=time.time):
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Signing key must contain at least 32 bytes")
        self._secret = secret
        self._clock = clock

    def issue(self, workflow, role, *, ttl=300):
        validate_workflow(workflow)
        if role not in ROLE_ACTIONS or type(ttl) is not int or not 1 <= ttl <= MAX_TTL:
            raise CapabilityError("Invalid role or lifetime")
        issued = int(self._clock())
        payload = _encode(canonical({"aud": AUDIENCE, "workflow": workflow,
                                     "role": role, "iat": issued, "exp": issued + ttl}).encode())
        signature = _encode(hmac.digest(self._secret, payload.encode("ascii"), hashlib.sha256))
        token = payload + "." + signature
        if len(token) > MAX_TOKEN:
            raise CapabilityError("Capability exceeds allowed size")
        return token

    def verify(self, token, workflow):
        """Authenticate and scope the capability; refuse malformed input uniformly."""
        try:
            if not isinstance(token, str) or len(token) > MAX_TOKEN:
                raise ValueError("Invalid capability")
            payload, signature = token.split(".")
            expected = hmac.digest(self._secret, payload.encode("ascii"), hashlib.sha256)
            if not hmac.compare_digest(expected, _decode(signature)):
                raise ValueError("Invalid signature")
            claims = json.loads(_decode(payload))
            if not exact_fields(claims, ("aud", "workflow", "role", "iat", "exp")):
                raise ValueError("Invalid claims")
            if claims["aud"] != AUDIENCE or claims["workflow"] != workflow:
                raise ValueError("Wrong capability scope")
            validate_workflow(workflow)
            role, iat, exp = claims["role"], claims["iat"], claims["exp"]
            now = int(self._clock())
            if role not in ROLE_ACTIONS or type(iat) is not int or type(exp) is not int:
                raise ValueError("Invalid claims")
            if not (iat <= now < exp and 1 <= exp - iat <= MAX_TTL):
                raise ValueError("Expired or invalid capability")
            return role
        except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
            raise CapabilityError("Invalid, expired or out-of-scope capability") from None


class Gateway:
    """Accept untrusted proposals, deriving the actor from a scoped capability."""

    def __init__(self, ledger, authority, adapter):
        self._ledger = ledger
        self._authority = authority
        self._adapter = adapter

    def submit(self, workflow, token, proposal):
        try:
            role = self._authority.verify(token, workflow)
        except CapabilityError:
            return ActionResult("denied", "CAPABILITY")
        # Reject actor fields even if their claimed value happens to match.
        if not exact_fields(proposal, ("action", "args")):
            return ActionResult("denied", "PROPOSAL_SCHEMA")
        action = proposal["action"]
        if not isinstance(action, str) or action not in ROLE_ACTIONS[role]:
            return ActionResult("denied", "ROLE")
        event = {"actor": "human" if role == "approver" else "agent",
                 "action": action, "args": proposal["args"]}
        if action in ("read", "approve"):
            return self._ledger.authorize(workflow, event)
        return self._ledger.execute(workflow, event, self._adapter)
