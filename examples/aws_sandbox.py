"""Explicit, synthetic-only live DynamoDB gateway smoke test."""
import argparse
from pathlib import Path
from secrets import token_bytes
from uuid import uuid4

from traceproof.dynamodb_provider import DynamoDBSandboxProvider
from traceproof.ledger import Ledger
from traceproof.gateway import CapabilityAuthority, Gateway


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--ledger", required=True, help="new path for a retained local ledger")
    parser.add_argument("--apply-synthetic", action="store_true",
                        help="write one synthetic effect to the dedicated AWS table")
    args = parser.parse_args()
    if not args.apply_synthetic:
        parser.error("Explicit --apply-synthetic is required")
    import boto3  # Optional dependency for the live example only.

    client = boto3.client("dynamodb", region_name=args.region)
    provider = DynamoDBSandboxProvider(client, args.table)
    workflow = uuid4().hex
    task = {"tenant": "synthetic", "ticket": "smoke", "recipient": "synthetic", "refund_cents": 2000}
    action_args = {"tenant": "synthetic", "ticket": "smoke", "amount": 2000}
    approval = {"action": "approve", "args": action_args}
    refund = {"action": "refund", "args": dict(action_args, key="smoke")}
    path = Path(args.ledger)
    # Reserve the filename without overwriting another workflow's evidence.
    with path.open("xb"):
        pass
    print(f"Local ledger retained at {path}; workflow={workflow}", flush=True)
    ledger = Ledger(path)
    ledger.register(workflow, task)
    authority = CapabilityAuthority(token_bytes(32))
    gateway = Gateway(ledger, authority, provider.call)
    agent_cap = authority.issue(workflow, "agent")
    approver_cap = authority.issue(workflow, "approver")  # trusted synthetic host only
    before = gateway.submit(workflow, agent_cap, refund)
    if before.status != "denied":
        raise RuntimeError("Unapproved request was not denied")
    if gateway.submit(workflow, approver_cap, approval).status != "authorized":
        raise RuntimeError("Synthetic approval failed")
    first = gateway.submit(workflow, agent_cap, refund)
    retry = Gateway(Ledger(path), authority, provider.call).submit(workflow, agent_cap, refund)
    if first.status != "succeeded" or retry.status != "cached" or first.receipt != retry.receipt:
        raise RuntimeError("Effect not confirmed; do not blindly retry")
    evidence = provider.lookup("refund", refund["args"], first.provider_key)
    if evidence.status != "succeeded" or evidence.receipt != first.receipt:
        raise RuntimeError("Provider receipt could not be verified")
    print("PASS: unapproved denied; approved effect recorded; retry cached; receipt verified")


if __name__ == "__main__":
    main()
