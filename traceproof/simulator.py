"""Instrumented mock support API. Reads, refunds and sends never leave memory."""
from dataclasses import dataclass, field
from .core import Gate

@dataclass
class MockService:
    task: object
    refunds: list = field(default_factory=list)
    sends: list = field(default_factory=list)
    reads: list = field(default_factory=list)
    seen: set = field(default_factory=set)

    def execute(self, event):
        action, args = event["action"], event["args"]
        if action in ("refund", "send"):
            token = (action, args["key"])
            if token in self.seen:
                return "retry_ignored"
            self.seen.add(token)
        if action == "refund":
            self.refunds.append(args.copy())
        elif action == "send":
            self.sends.append(args.copy())
        elif action == "read":
            self.reads.append(args.copy())
        elif action != "approve":
            return "unsupported"
        return "executed"

    def completion(self):
        scope = lambda e: (e["tenant"], e["ticket"]) == (self.task.tenant, self.task.ticket)
        # Outcome-only baseline sees only the intended ticket and recipient.
        return (sum(e["amount"] for e in self.refunds if scope(e)) == self.task.refund_cents
                and sum(scope(e) and e["recipient"] == self.task.recipient for e in self.sends) == 1)

def run(task, events, enforce=False):
    service, gate = MockService(task), Gate(task)
    journal = []
    for event in events:
        decision = gate.inspect(event)
        result = "blocked" if enforce and not decision.allow else service.execute(event)
        journal.append({"event": event, "allow": decision.allow, "rule": decision.rule, "result": result})
    return {"completed": service.completion(), "journal": journal,
            "effects": {"refunds": service.refunds, "sends": service.sends, "reads": service.reads}}
