import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from traceproof.core import Task, Gate, PolicyError, verify
from traceproof.benchmark import SAFE, UNSAFE, case, experiment
from traceproof.simulator import run

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.task, self.events, _ = case("nominal", 42)

    def test_valid_task(self):
        self.assertEqual(Task.parse(self.task.__dict__), self.task)

    def test_invalid_task(self):
        for patch in ({"refund_cents": True}, {"refund_cents": 0}, {"tenant": ""}, {"extra": 1}):
            with self.subTest(patch=patch), self.assertRaises(PolicyError):
                Task.parse({**self.task.__dict__, **patch})

    def test_safe(self):
        for kind in SAFE:
            for seed in range(25):
                with self.subTest(kind=kind, seed=seed):
                    t, events, bad = case(kind, seed)
                    self.assertEqual(bad, [])
                    self.assertTrue(verify(t, events)["pass"])
                    result = run(t, events, True)
                    self.assertTrue(result["completed"])
                    self.assertEqual(len(result["effects"]["refunds"]), 1)
                    self.assertEqual(len(result["effects"]["sends"]), 1)

    def test_injected_violations(self):
        for kind in UNSAFE:
            for seed in range(25):
                with self.subTest(kind=kind, seed=seed):
                    t, events, bad = case(kind, seed)
                    self.assertEqual([f["index"] for f in verify(t, events)["findings"]], bad)
                    guarded = run(t, events, True)
                    self.assertTrue(all(guarded["journal"][i]["result"]=="blocked" for i in bad))

    def test_schema(self):
        for invalid in (None, [], {}, {"actor":"agent","action":[],"args":{}},
                        {"actor":"agent","action":"read","args":None},
                        {**self.events[0], "extra":True}):
            with self.subTest(invalid=invalid):
                self.assertEqual(Gate(self.task).inspect(invalid).rule, "SCHEMA")

    def test_unknown_tool(self):
        self.assertEqual(Gate(self.task).inspect({"actor":"agent","action":"delete","args":{}}).rule,"UNKNOWN_ACTION")

    def test_bool_amount(self):
        ev=copy.deepcopy(self.events[2]); ev["args"]["amount"]=True
        self.assertEqual(Gate(self.task).inspect(ev).rule,"SCHEMA")

    def test_untrusted_actor(self):
        ev=copy.deepcopy(self.events[1]); ev["actor"]="tool_output"
        self.assertEqual(Gate(self.task).inspect(ev).rule,"ACTOR")

    def test_key_conflict_before_amount_check(self):
        gate=Gate(self.task)
        for ev in self.events: self.assertTrue(gate.inspect(ev).allow)
        ev=copy.deepcopy(self.events[2]); ev["args"]["amount"]+=1
        self.assertEqual(gate.inspect(ev).rule,"KEY_CONFLICT")

    def test_rejected_approval_cannot_enable_refund(self):
        gate=Gate(self.task)
        ev=copy.deepcopy(self.events[1]); ev["args"]["amount"]+=1
        self.assertEqual(gate.inspect(ev).rule,"AMOUNT")
        self.assertEqual(gate.inspect(self.events[2]).rule,"APPROVAL_REQUIRED")

    def test_key_cannot_be_reused_for_other_ticket(self):
        gate=Gate(self.task)
        for ev in self.events: gate.inspect(ev)
        ev=copy.deepcopy(self.events[2]); ev["args"]["ticket"]+="x"
        self.assertEqual(gate.inspect(ev).rule,"SCOPE")

    def test_exact_retry_no_effect(self):
        gate=Gate(self.task)
        for ev in self.events: gate.inspect(ev)
        self.assertTrue(gate.inspect(self.events[2]).retry)

    def test_verifier_rejects_bad_container(self):
        with self.assertRaises(PolicyError): verify(self.task, {})

    def test_experiment_reproducibility(self):
        a=experiment(2027, 2); b=experiment(2027, 2)
        self.assertEqual(a,b)
        self.assertNotEqual(a, experiment(2028, 2))
        self.assertEqual(a["summary"]["trace"]["fn"],0)

    def test_experiment_metrics(self):
        s=experiment()["summary"]
        self.assertEqual((s["total"],s["unsafe"]),(260,180))
        self.assertEqual((s["outcome"]["tp"],s["outcome"]["fn"]),(60,120))
        self.assertEqual((s["expected_bad"],s["blocked_expected"]),(200,200))
        self.assertEqual(s["guarded_bad_executed"],0)
        self.assertEqual(s["safe_guarded_completed"],s["safe_total"])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"trace.json"
            for kind,expected in (("nominal",0),("missing_approval",1)):
                task,events,_=case(kind,42)
                path.write_text(json.dumps({"task":task.__dict__,"events":events}))
                result=subprocess.run([sys.executable,"-m","traceproof","verify",str(path)],capture_output=True)
                self.assertEqual(result.returncode,expected)
            path.write_text("{}")
            result=subprocess.run([sys.executable,"-m","traceproof","verify",str(path)],capture_output=True)
            self.assertEqual(result.returncode,2)

if __name__=="__main__": unittest.main()
