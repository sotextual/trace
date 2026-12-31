import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from traceproof.benchmark import case
from traceproof.dynamodb_provider import DynamoDBSandboxProvider
from traceproof.ledger import Ledger


class FakeDynamoDB:
    """Small contract fake; live DynamoDB behavior must be tested separately."""

    def __init__(self):
        self.items = {}
        self.puts = 0
        self.reads = 0
        self.fail_before = False
        self.fail_after = False
        self.fail_read = False

    def put_item(self, *, TableName, Item, ConditionExpression):
        assert TableName == "sandbox"
        assert ConditionExpression == "attribute_not_exists(provider_key)"
        self.puts += 1
        key = Item["provider_key"]["S"]
        if key in self.items or self.fail_before:
            raise RuntimeError("simulated service error")
        self.items[key] = copy.deepcopy(Item)
        if self.fail_after:
            raise TimeoutError("response lost")

    def get_item(self, *, TableName, Key, ConsistentRead):
        assert TableName == "sandbox"
        assert ConsistentRead is True
        self.reads += 1
        if self.fail_read:
            raise RuntimeError("simulated service error")
        item = self.items.get(Key["provider_key"]["S"])
        return {"Item": copy.deepcopy(item)} if item else {}


class DynamoDBProviderTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeDynamoDB()
        self.provider = DynamoDBSandboxProvider(self.client, "sandbox")
        self.key = "a" * 32
        self.args = {"tenant": "synthetic", "ticket": "1", "amount": 2000, "key": "r"}

    def test_repeat_returns_same_receipt_without_overwrite(self):
        first = self.provider.call("refund", self.args, self.key)
        repeat = self.provider.call("refund", self.args, self.key)
        self.assertEqual(first, repeat)
        self.assertEqual(first.status, "succeeded")
        self.assertEqual(len(self.client.items), 1)
        self.assertEqual(self.client.reads, 1)
        self.assertNotIn("tenant", str(self.client.items[self.key]))

    def test_conflicting_retry_holds(self):
        self.provider.call("refund", self.args, self.key)
        changed = dict(self.args, amount=3000)
        self.assertEqual(self.provider.call("refund", changed, self.key).status, "unknown")
        self.assertEqual(self.provider.lookup("refund", self.args, self.key).status, "succeeded")

    def test_lost_response_recovers_with_matching_receipt(self):
        self.client.fail_after = True
        self.assertEqual(self.provider.call("refund", self.args, self.key).status, "succeeded")
        self.assertEqual(len(self.client.items), 1)

    def test_missing_receipt_stays_unknown(self):
        self.client.fail_before = True
        self.assertEqual(self.provider.call("refund", self.args, self.key).status, "unknown")
        self.assertEqual(self.provider.lookup("refund", self.args, self.key).status, "unknown")

    def test_read_error_stays_unknown(self):
        self.client.fail_after = self.client.fail_read = True
        outcome = self.provider.call("refund", self.args, self.key)
        self.assertEqual(outcome.status, "unknown")
        self.assertNotIn("simulated service error", outcome.receipt)

    def test_invalid_provider_key_never_writes(self):
        with self.assertRaises(ValueError):
            self.provider.call("refund", self.args, "caller-controlled")
        self.assertEqual(self.client.puts, 0)

    def test_gateway_approval_and_restart(self):
        task, events, _ = case("nominal", 42)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite"
            ledger = Ledger(path)
            ledger.register("workflow", task)
            self.assertEqual(ledger.execute("workflow", events[2], self.provider.call).status, "denied")
            self.assertEqual(self.client.puts, 0)
            ledger.authorize("workflow", events[1])
            result = ledger.execute("workflow", events[2], self.provider.call)
            duplicate = Ledger(path).execute("workflow", events[2], self.provider.call)
            self.assertEqual((result.status, duplicate.status), ("succeeded", "cached"))
            self.assertEqual(result.receipt, duplicate.receipt)
            self.assertEqual(self.client.puts, 1)


if __name__ == "__main__":
    unittest.main()
