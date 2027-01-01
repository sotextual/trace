"""DynamoDB-backed sandbox effects; no payments or messages are sent.

Only a trusted gateway may invoke this adapter. The conditional item creation
is the entire simulated effect, not a receipt for a separate external effect.
"""
from hashlib import sha256
import re

from .ledger import Outcome, canonical


class DynamoDBSandboxProvider:
    """An injected boto3-compatible low-level DynamoDB client; no SDK import."""

    def __init__(self, client, table_name):
        if not isinstance(table_name, str) or not table_name.strip():
            raise ValueError("A dedicated sandbox table is required")
        self.client = client
        self.table_name = table_name

    @staticmethod
    def expected_item(action, args, provider_key):
        if not isinstance(provider_key, str) or not re.fullmatch(r"[0-9a-f]{32}", provider_key):
            raise ValueError("Expected a ledger-generated provider key")
        if action not in ("refund", "send") or not isinstance(args, dict):
            raise ValueError("Unsupported sandbox effect")
        # Store no raw customer data. The digest binds the receipt to the
        # entire canonical request, including the action.
        digest = sha256(canonical({"action": action, "args": args}).encode("utf-8")).hexdigest()
        return {
            "provider_key": {"S": provider_key},
            "action": {"S": action},
            "request_sha256": {"S": digest},
            "kind": {"S": "trace-synthetic-v1"},
        }

    @staticmethod
    def _success(key):
        return Outcome("succeeded", "dynamodb_sandbox_receipt:" + key)

    def lookup(self, action, args, provider_key):
        """Match a durable item with a strong read; absence stays unknown.

        A request could still be in flight. Do not treat an absent item,
        mismatch or service error as confirmed no effect.
        """
        expected = self.expected_item(action, args, provider_key)
        try:
            response = self.client.get_item(
                TableName=self.table_name,
                Key={"provider_key": expected["provider_key"]},
                ConsistentRead=True,
            )
            item = response.get("Item")
        except Exception:
            return Outcome("unknown", "sandbox_lookup_unavailable")
        if item == expected:
            return self._success(provider_key)
        return Outcome("unknown", "sandbox_receipt_conflict" if item else "sandbox_receipt_not_observed")

    def call(self, action, args, provider_key):
        """Create at most one immutable simulated effect for the provider key."""
        item = self.expected_item(action, args, provider_key)
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=item,
                ConditionExpression="attribute_not_exists(provider_key)",
            )
        except Exception:
            # Includes conditional duplicates and ambiguous network failures.
            # Only matching authoritative evidence proves success.
            return self.lookup(action, args, provider_key)
        return self._success(provider_key)
