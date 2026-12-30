import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from traceproof.benchmark import case
from traceproof.core import PolicyError
from traceproof.ledger import Ledger, Outcome
from traceproof.mock_provider import MockProvider


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.home=TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.path=Path(self.home.name)/"ledger.sqlite"
        self.mock=MockProvider(Path(self.home.name)/"provider.sqlite")
        self.ledger=Ledger(self.path)
        self.task,self.events,_=case("nominal",42)
        self.ledger.register("w",self.task)
        self.refund=self.events[2]
        self.approve=self.events[1]

    def authorized(self):
        self.assertEqual(self.ledger.authorize("w",self.approve).status,"authorized")

    def test_restart_cached_success(self):
        self.authorized()
        a=self.ledger.execute("w",self.refund,self.mock.call)
        b=Ledger(self.path).execute("w",self.refund,self.mock.call)
        self.assertEqual((a.status,b.status,self.mock.count()),("succeeded","cached",1))
        self.assertEqual(a.provider_key,b.provider_key)
        self.assertEqual(a.receipt,b.receipt)

    def test_scope_conflict_and_approval(self):
        self.assertEqual(self.ledger.execute("w",self.refund,self.mock.call).code,"APPROVAL_REQUIRED")
        forged=copy.deepcopy(self.approve); forged["actor"]="agent"
        self.assertEqual(self.ledger.authorize("w",forged).code,"ACTOR")
        self.authorized()
        evil=copy.deepcopy(self.refund);evil["args"]["tenant"]+="X"
        self.assertEqual(self.ledger.execute("w",evil,self.mock.call).code,"SCOPE")
        self.assertEqual(self.mock.count(),0)

    def test_approval_persists(self):
        self.authorized()
        self.assertEqual(Ledger(self.path).execute("w",self.refund,self.mock.call).status,"succeeded")

    def test_distinct_key_cannot_duplicate_same_effect(self):
        self.authorized()
        self.ledger.execute("w",self.refund,self.mock.call)
        other=copy.deepcopy(self.refund);other["args"]["key"]+="X"
        self.assertEqual(Ledger(self.path).execute("w",other,self.mock.call).code,"EFFECT_CONFLICT")
        self.assertEqual(self.mock.count(),1)

    def test_workflow_authorization_immutable(self):
        changed={**self.task.__dict__,"refund_cents":self.task.refund_cents+1}
        with self.assertRaises(PolicyError): self.ledger.register("w",changed)

    def test_confirmed_failure_can_retry_same_provider_key(self):
        self.authorized()
        a=self.ledger.execute("w",self.refund,lambda *_: Outcome("failed","known no effect"))
        b=Ledger(self.path).execute("w",self.refund,self.mock.call)
        self.assertEqual((a.status,b.status,self.mock.count()),("failed","succeeded",1))
        self.assertEqual(a.provider_key,b.provider_key)

    def test_adapter_exception_holds_and_scrubs(self):
        self.authorized()
        def fail(*_): raise RuntimeError("secret")
        a=self.ledger.execute("w",self.refund,fail)
        b=Ledger(self.path).execute("w",self.refund,self.mock.call)
        self.assertEqual((a.status,b.status,self.mock.count()),("unknown","held",0))
        self.assertNotIn("secret",a.receipt)
        self.ledger.reconcile("w","refund",b.token,self.mock.lookup_after_worker_stopped(b.provider_key))
        self.assertEqual(self.ledger.execute("w",self.refund,self.mock.call).status,"succeeded")

    def test_crash_after_effect_requires_reconciliation(self):
        self.authorized()
        def crash(action,args,key):
            self.mock.call(action,args,key)
            raise SystemExit(42)
        with self.assertRaises(SystemExit): self.ledger.execute("w",self.refund,crash)
        after=Ledger(self.path)
        hold=after.execute("w",self.refund,self.mock.call)
        self.assertEqual((hold.status,self.mock.count()),("held",1))
        after.reconcile("w","refund",hold.token,self.mock.lookup_after_worker_stopped(hold.provider_key))
        self.assertEqual(after.execute("w",self.refund,self.mock.call).status,"cached")
        self.assertEqual(self.mock.count(),1)

    def test_crash_before_effect_reconcile_then_retry(self):
        self.authorized()
        # reserve succeeds; worker terminates before external I/O
        a=self.ledger.reserve("w",self.refund)
        after=Ledger(self.path)
        b=after.execute("w",self.refund,self.mock.call)
        self.assertEqual(b.status,"held")
        after.reconcile("w","refund",b.token,self.mock.lookup_after_worker_stopped(b.provider_key))
        c=after.execute("w",self.refund,self.mock.call)
        self.assertEqual((c.status,self.mock.count(),c.provider_key),("succeeded",1,a.provider_key))

    def test_old_reservation_cannot_finish_retried_effect(self):
        self.authorized()
        a=self.ledger.reserve("w",self.refund)
        self.ledger.finish("w","refund",a.token,Outcome("failed","no effect"))
        b=self.ledger.reserve("w",self.refund)
        self.assertNotEqual(a.token,b.token)
        with self.assertRaises(PolicyError):
            self.ledger.finish("w","refund",a.token,Outcome("succeeded","stale"))
        self.ledger.finish("w","refund",b.token,Outcome("failed","no effect"))

    def test_concurrent_reservation(self):
        self.authorized()
        entered=Event(); release=Event()
        def slow(action,args,key):
            entered.set()
            if not release.wait(5): raise RuntimeError("test timed out")
            return self.mock.call(action,args,key)
        with ThreadPoolExecutor(max_workers=2) as pool:
            f=pool.submit(self.ledger.execute,"w",self.refund,slow)
            try:
                self.assertTrue(entered.wait(5))
                b=Ledger(self.path).execute("w",self.refund,self.mock.call)
                self.assertEqual(b.status,"held")
            finally: release.set()
            self.assertEqual(f.result(5).status,"succeeded")
        self.assertEqual(self.mock.count(),1)

    def test_reconciliation_cannot_modify_terminal_completion(self):
        self.authorized()
        a=self.ledger.reserve("w",self.refund)
        self.ledger.finish("w","refund",a.token,Outcome("succeeded","receipt"))
        with self.assertRaises(PolicyError):
            self.ledger.reconcile("w","refund",a.token,Outcome("failed","wrong"))

    def test_read_and_send_scope(self):
        self.assertEqual(self.ledger.authorize("w",self.events[0]).status,"authorized")
        a=self.ledger.execute("w",self.events[3],self.mock.call)
        self.assertEqual(a.status,"succeeded")
        self.assertEqual(self.ledger.execute("w",self.events[3],self.mock.call).status,"cached")

    def test_unregistered_and_invalid_db(self):
        with self.assertRaises(PolicyError): self.ledger.reserve("missing",self.refund)
        with self.assertRaises(ValueError): Ledger(":memory:")

    def test_malformed_adapter_result_fails_closed(self):
        self.authorized()
        a=self.ledger.execute("w",self.refund,lambda *_: {"status":"succeeded"})
        self.assertEqual(a.status,"unknown")
        self.assertEqual(self.ledger.execute("w",self.refund,self.mock.call).status,"held")

    def test_unknown_action_is_not_copied_to_journal(self):
        event = {"actor": "agent", "action": "unknown secret payload", "args": {}}
        self.assertEqual(self.ledger.authorize("w", event).code, "UNKNOWN_ACTION")
        self.assertEqual(self.ledger.reserve("w", event).code, "UNKNOWN_ACTION")
        history = self.ledger.history("w")
        self.assertEqual([row["action"] for row in history], ["invalid", "invalid"])
        self.assertNotIn("secret payload", str(history))

    def test_workflow_ids_are_not_coerced_by_sqlite(self):
        self.ledger.register("1", self.task)
        self.ledger.authorize("1", self.approve)
        claim = self.ledger.reserve("1", self.refund)
        for operation in (
            lambda: self.ledger.authorize(1, self.approve),
            lambda: self.ledger.reserve(1, self.refund),
            lambda: self.ledger.history(1),
            lambda: self.ledger.finish(1, "refund", claim.token, Outcome("succeeded", "receipt")),
            lambda: self.ledger.reconcile(1, "refund", claim.token, Outcome("failed", "receipt")),
        ):
            with self.subTest(operation=operation), self.assertRaises(PolicyError):
                operation()
        self.assertEqual(self.ledger.reserve("1", self.refund).status, "held")

if __name__=="__main__": unittest.main()
