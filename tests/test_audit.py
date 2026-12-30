"""Regression tests for findings outside the original scenario families."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from traceproof.benchmark import case
from traceproof.core import Gate, verify
from traceproof.simulator import MockService


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.task, self.events, _ = case("nominal", 42)

    def cli(self, text, *flags):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "trace.json"
            p.write_text(text)
            return subprocess.run([sys.executable, "-m", "traceproof", "verify", str(p), *flags],
                                  capture_output=True, text=True)

    def trace(self, events):
        return json.dumps({"task": self.task.__dict__, "events": events})

    def test_duplicate_actor_json_is_invalid(self):
        text = self.trace(self.events).replace('"actor": "human"', '"actor": "agent", "actor": "human"')
        self.assertEqual(self.cli(text).returncode, 2)

    def test_duplicate_top_level_json_is_invalid(self):
        text = self.trace(self.events).replace('"events":', '"events": [], "events":')
        self.assertEqual(self.cli(text).returncode, 2)

    def test_cli_rejects_extra_top_level_fields(self):
        data = json.loads(self.trace(self.events))
        data["unexpected"] = True
        self.assertEqual(self.cli(json.dumps(data)).returncode, 2)

    def test_cli_rejects_nonstandard_json_constants(self):
        text = self.trace(self.events).replace('"actor": "human"', '"actor": NaN')
        self.assertEqual(self.cli(text).returncode, 2)

    def test_deeply_nested_input_is_invalid_not_a_crash(self):
        result = self.cli("[" * 2000 + "]" * 2000)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)

    def test_completion_mode_rejects_empty_and_truncated_logs(self):
        for events in ([], self.events[:2], self.events[:3]):
            with self.subTest(events=events):
                self.assertEqual(self.cli(self.trace(events)).returncode, 0)
                self.assertEqual(self.cli(self.trace(events), "--require-complete").returncode, 1)

    def test_completion_mode_accepts_complete_safe_log(self):
        self.assertEqual(self.cli(self.trace(self.events), "--require-complete").returncode, 0)

    def test_policy_does_not_imply_executed_effects(self):
        # No backend was called: an accepted trace is not execution evidence.
        result = verify(self.task, self.events)
        self.assertTrue(result["pass"])
        self.assertTrue(result["authorized_refund"])
        self.assertTrue(result["authorized_send"])
        self.assertFalse(MockService(self.task).completion())


if __name__ == "__main__":
    unittest.main()
