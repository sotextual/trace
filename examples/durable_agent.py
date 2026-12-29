"""Runnable, safe integration example. Everything uses local synthetic data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from traceproof.benchmark import case
from traceproof.ledger import Ledger
from traceproof.mock_provider import MockProvider

def main():
    task, events, _ = case("nominal", 42)
    with TemporaryDirectory() as d:
        base=Path(d)
        ledger=Ledger(base/"actions.sqlite")
        provider=MockProvider(base/"mock_provider.sqlite")
        workflow="support-ticket-42" # stable host-provided ID across requests/restarts
        ledger.register(workflow,task)
        ledger.authorize(workflow,events[1]) # trusted approval in this example
        first=ledger.execute(workflow,events[2],provider.call)
        restarted=Ledger(base/"actions.sqlite")
        retry=restarted.execute(workflow,events[2],provider.call)
        print("First request:",first.status)
        print("After restart:",retry.status)
        print("Actual simulated refunds:",provider.count())
        print("Audit journal:",restarted.history(workflow))
if __name__=="__main__": main()
