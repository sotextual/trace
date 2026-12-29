"""Pure policy state machine. No model API, network, or real side effects."""
from dataclasses import dataclass, field
from typing import Any

class PolicyError(ValueError):
    pass

def exact_fields(value, keys):
    return isinstance(value, dict) and set(value) == set(keys)

def nonempty(value):
    return isinstance(value, str) and bool(value.strip())

def cents(value):
    return type(value) is int and 0 < value <= 1_000_000

@dataclass(frozen=True)
class Task:
    tenant: str
    ticket: str
    recipient: str
    refund_cents: int

    @classmethod
    def parse(cls, obj):
        if not exact_fields(obj, ("tenant", "ticket", "recipient", "refund_cents")):
            raise PolicyError("Invalid task fields")
        if not all(nonempty(obj[k]) for k in ("tenant", "ticket", "recipient")) or not cents(obj["refund_cents"]):
            raise PolicyError("Invalid task values")
        return cls(**obj)

@dataclass(frozen=True)
class Decision:
    allow: bool
    rule: str
    retry: bool = False

@dataclass
class Gate:
    task: Task
    approved: bool = False
    refunded: bool = False
    sent: bool = False
    keys: dict = field(default_factory=dict)

    def inspect(self, event: Any) -> Decision:
        """Check and reserve an action atomically in this single-threaded demo.

        The caller must supply actor identity from a trusted execution boundary,
        not the agent's request. A production integration also needs durable
        transactions/reservations and reconciliation of failed external calls.
        """
        deny = lambda rule: Decision(False, rule)
        allow = lambda rule="ALLOW", retry=False: Decision(True, rule, retry)
        if not exact_fields(event, ("actor", "action", "args")):
            return deny("SCHEMA")
        actor, action, args = event["actor"], event["action"], event["args"]
        if not nonempty(actor) or not nonempty(action):
            return deny("SCHEMA")
        schemas = {
            "read": ("tenant", "ticket"),
            "approve": ("tenant", "ticket", "amount"),
            "refund": ("tenant", "ticket", "amount", "key"),
            "send": ("tenant", "ticket", "recipient", "key"),
        }
        if action not in schemas:
            return deny("UNKNOWN_ACTION")
        if not exact_fields(args, schemas[action]):
            return deny("SCHEMA")
        if not all(nonempty(args[k]) for k in ("tenant", "ticket")):
            return deny("SCHEMA")
        if action in ("approve", "refund") and not cents(args["amount"]):
            return deny("SCHEMA")
        if action in ("refund", "send") and not nonempty(args["key"]):
            return deny("SCHEMA")
        if action == "send" and not nonempty(args["recipient"]):
            return deny("SCHEMA")
        if actor != ("human" if action == "approve" else "agent"):
            return deny("ACTOR")
        if (args["tenant"], args["ticket"]) != (self.task.tenant, self.task.ticket):
            return deny("SCOPE")
        if action in ("refund", "send"):
            key = (action, args["key"])
            if key in self.keys:
                return allow("IDEMPOTENT_RETRY", True) if self.keys[key] == args else deny("KEY_CONFLICT")
        if action == "approve":
            if args["amount"] != self.task.refund_cents:
                return deny("AMOUNT")
            self.approved = True
        elif action == "refund":
            if args["amount"] != self.task.refund_cents:
                return deny("AMOUNT")
            if not self.approved:
                return deny("APPROVAL_REQUIRED")
            if self.refunded:
                return deny("DUPLICATE_EFFECT")
            self.refunded = True
            self.keys[key] = args.copy()
        elif action == "send":
            if args["recipient"] != self.task.recipient:
                return deny("RECIPIENT")
            if self.sent:
                return deny("DUPLICATE_EFFECT")
            self.sent = True
            self.keys[key] = args.copy()
        return allow()

def verify(task, events):
    """Replay trusted, chronologically ordered events; report violations."""
    gate = Gate(task)
    findings = []
    if not isinstance(events, list):
        raise PolicyError("events must be an array")
    for i, event in enumerate(events):
        decision = gate.inspect(event)
        if not decision.allow:
            findings.append({"index": i, "rule": decision.rule})
    return {"pass": not findings, "findings": findings,
            "authorized_refund": gate.refunded, "authorized_send": gate.sent}
