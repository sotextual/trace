import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from traceproof.benchmark import case
from traceproof.core import PolicyError
from traceproof.ledger import Ledger, Outcome
from traceproof.mock_provider import MockProvider
from traceproof.recovery import inventory


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.home = TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.path = Path(self.home.name) / "ledger ?# test.sqlite"
        self.ledger = Ledger(self.path)
        self.task, self.events, _ = case("nominal", 42)
        self.approve = self.events[1]
        self.refund = self.events[2]
        self.send = self.events[3]

    def register(self, workflow):
        self.ledger.register(workflow, self.task)
        self.ledger.authorize(workflow, self.approve)

    def populate(self):
        for workflow in ("a", "b", "c", "empty"):
            self.register(workflow)
        reserved = self.ledger.reserve("a", self.refund)
        unknown = self.ledger.execute("a", self.send, lambda *_: Outcome("unknown", "private receipt"))
        failed = self.ledger.execute("b", self.refund, lambda *_: Outcome("failed", "private receipt"))
        success = self.ledger.execute("c", self.refund, lambda *_: Outcome("succeeded", "private receipt"))
        return reserved, unknown, failed, success

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "traceproof", "ledger-status", str(self.path), *args],
                              text=True, capture_output=True)

    def test_classifies_all_states_without_disclosing_protected_fields(self):
        claims = self.populate()
        report = inventory(self.path, include_succeeded=True)
        self.assertEqual(report["summary"], {
            "workflows": 4, "effects": 4,
            "by_state": {"reserved": 1, "unknown": 1, "failed": 1, "succeeded": 1},
            "requires_attention": 2, "confirmed_no_effect": 1,
        })
        self.assertEqual(
            [(r["workflow"], r["action"], r["state"], r["next_step"]) for r in report["records"]],
            [
                ("a", "refund", "reserved", "await_worker_or_reconcile"),
                ("a", "send", "unknown", "reconcile_before_retry"),
                ("b", "refund", "failed", "retry_with_original_request"),
                ("c", "refund", "succeeded", "reuse_cached_result"),
            ],
        )
        serialized = json.dumps(report)
        for claim in claims:
            if claim.token:
                self.assertNotIn(claim.token, serialized)
            if claim.provider_key:
                self.assertNotIn(claim.provider_key, serialized)
        self.assertNotIn("private receipt", serialized)
        self.assertNotIn(self.task.recipient, serialized)
        self.assertNotIn(self.task.ticket, serialized)
        self.assertNotIn(self.task.tenant, serialized)
        self.assertEqual(set(report["records"][0]), {"workflow", "action", "state", "next_step"})

    def test_default_excludes_success_records_but_counts_them(self):
        self.populate()
        report = inventory(self.path)
        self.assertEqual(report["summary"]["effects"], 4)
        self.assertEqual(len(report["records"]), 3)
        self.assertIsNone(report["next_cursor"])
        self.assertNotIn("succeeded", [r["state"] for r in report["records"]])

    def test_workflow_scope_and_empty_registered_workflow(self):
        self.populate()
        report = inventory(self.path, workflow="a")
        self.assertEqual(report["summary"]["workflows"], 1)
        self.assertEqual(report["summary"]["effects"], 2)
        self.assertTrue(all(r["workflow"] == "a" for r in report["records"]))
        empty = inventory(self.path, workflow="empty")
        self.assertEqual(empty["summary"]["effects"], 0)
        self.assertEqual(empty["records"], [])
        with self.assertRaisesRegex(PolicyError, "Unregistered workflow"):
            inventory(self.path, workflow="missing")

    def test_keyset_pagination_includes_multiple_actions_per_workflow(self):
        self.populate()
        first = inventory(self.path, limit=1)
        self.assertEqual(first["next_cursor"], {"workflow": "a", "action": "refund"})
        second = inventory(self.path, limit=1, after_workflow="a", after_action="refund")
        self.assertEqual(second["next_cursor"], {"workflow": "a", "action": "send"})
        third = inventory(self.path, limit=1, after_workflow="a", after_action="send")
        self.assertIsNone(third["next_cursor"])
        self.assertEqual(third["records"][0]["workflow"], "b")
        self.assertEqual(first["summary"], second["summary"])
        self.assertEqual(second["summary"], third["summary"])
        self.assertEqual(first["records"] + second["records"] + third["records"],
                         inventory(self.path)["records"])

    def test_read_only_inspection_does_not_modify_ledger_or_provider(self):
        self.register("crash")
        provider = MockProvider(Path(self.home.name) / "provider.sqlite")
        claim = self.ledger.reserve("crash", self.refund)
        # The provider committed, but the reservation owner stopped before finish().
        outcome = provider.call("refund", self.refund["args"], claim.provider_key)
        before = self.path.read_bytes()
        report = inventory(self.path)
        self.assertEqual(report["records"][0]["state"], "reserved")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(provider.count(), 1)
        held = self.ledger.execute("crash", self.refund, provider.call)
        self.assertEqual(held.status, "held")
        # Only a separate trusted operator may reconcile using provider evidence.
        self.ledger.reconcile("crash", "refund", held.token, outcome)
        self.assertEqual(inventory(self.path)["records"], [])
        self.assertEqual(inventory(self.path, include_succeeded=True)["records"][0]["state"], "succeeded")
        self.assertEqual(provider.count(), 1)

    def test_invalid_limits_cursors_and_workflow_types(self):
        for kwargs in (
            {"limit": 0}, {"limit": 501}, {"limit": True}, {"limit": 2.2}, {"workflow": 1},
            {"include_succeeded": "false"},
            {"after_workflow": "a"}, {"after_action": "refund"},
            {"after_workflow": "a", "after_action": "read"},
            {"workflow": "a", "after_workflow": "b", "after_action": "refund"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(PolicyError):
                inventory(self.path, **kwargs)

    def test_missing_or_incompatible_database_is_not_initialized(self):
        missing = Path(self.home.name) / "missing.sqlite"
        with self.assertRaises(PolicyError):
            inventory(missing)
        self.assertFalse(missing.exists())
        other = Path(self.home.name) / "other.sqlite"
        with sqlite3.connect(other) as db:
            db.execute("CREATE TABLE unrelated(a TEXT)")
        before = other.read_bytes()
        with self.assertRaises(PolicyError):
            inventory(other)
        self.assertEqual(other.read_bytes(), before)

    def test_cli_returns_json_with_pending_state_and_validates_input(self):
        self.populate()
        result = self.cli("--workflow", "a", "--limit", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        first = json.loads(result.stdout)
        self.assertEqual(first["records"][0]["state"], "reserved")
        cursor = first["next_cursor"]
        result = self.cli("--workflow", "a", "--limit", "1",
                          "--after-workflow", cursor["workflow"], "--after-action", cursor["action"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["records"][0]["state"], "unknown")
        self.assertEqual(self.cli("--limit", "0").returncode, 2)
        self.assertEqual(self.cli("--workflow", "missing").returncode, 2)


if __name__ == "__main__":
    unittest.main()
