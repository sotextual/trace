"""Non-production reproducer for documented trust and lifecycle limitations."""
import copy
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from traceproof.benchmark import case
from traceproof.core import Gate, verify
from traceproof.simulator import MockService

task, events, _ = case("nominal", 42)
service = MockService(task)
for session in range(2):
    gate = Gate(task)
    for event in copy.deepcopy(events):
        if event["action"] in ("refund", "send"):
            event["args"]["key"] += str(session)
        if gate.inspect(event).allow:
            service.execute(event)
print("Independent gates sharing one mock service:", len(service.refunds), "refunds,", len(service.sends), "sends")
assert len(service.refunds) == len(service.sends) == 2

gate = Gate(task)
gate.inspect(events[1])
assert gate.inspect(events[2]).allow  # reserve, do not invoke a backend
retry = copy.deepcopy(events[2])
retry["args"]["key"] += "-new"
print("Retry after reservation with no execution:", gate.inspect(retry).rule)
assert gate.inspect(retry).rule == "DUPLICATE_EFFECT"

result = verify(task, events)  # a claimed human actor string is accepted as host-supplied
print("Unattested but structurally valid trace:", result)
assert result["pass"]
assert not MockService(task).completion()
