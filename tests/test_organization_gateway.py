import copy
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from traceproof.organization_gateway import OrganizationGateway, Principals, verify_audit
from traceproof.organization_policy import Actor, Approval, OrganizationPolicy, Rule

MEMBERS = {"agent": ("automation",), "lead": ("engineering", "security"),
           "reviewer": ("security",), "other": ("automation", "security")}
RULES = (Rule("github", "repository_metadata", "org/repo", ("automation",)),
         Rule("github", "propose_commit", "org/repo", ("automation",), ("engineering", "security")))
READ = {"request_id": "r1", "provider": "github", "action": "repository_metadata", "scope": "org/repo"}
SENSITIVE = {**READ, "action": "propose_commit"}


class DurableOrganizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "trace.sqlite"
        self.now = 100
        self.calls = []
        self.tokens = {}
        bindings = []
        for tenant in ("a", "b"):
            for subject in MEMBERS:
                token = Principals.new_token()
                self.tokens[tenant, subject] = token
                bindings.append((token, Actor(tenant, subject)))
        self.principals = Principals(bindings)
        self.policies = [OrganizationPolicy(t, "v1", MEMBERS, RULES) for t in ("a", "b")]
        self.adapters = {(t, "github", a, "org/repo"): self.callback(t,a)
                         for t in ("a", "b") for a in ("repository_metadata", "propose_commit")}
        self.g = self.new_gateway()
        self.g.activate("a")
        self.g.activate("b")

    def callback(self, tenant, action):
        def f():
            self.calls.append((tenant, action))
        return f

    def new_gateway(self, policies=None, adapters=None):
        return OrganizationGateway(self.path, self.principals, policies or self.policies,
            self.adapters if adapters is None else adapters, request_ttl_seconds=100,
            review_ttl_seconds=10, clock=lambda: self.now)

    def token(self, subject="agent", tenant="a"):
        return self.tokens[tenant, subject]

    def propose_sensitive(self):
        self.assertEqual(self.g.propose(self.token(), SENSITIVE)["status"], "approval_required")

    def reviews(self):
        for subject in ("lead", "reviewer"):
            self.assertEqual(self.g.review(self.token(subject), "r1")["code"], "REVIEW_RECORDED")

    def test_quorum_and_one_use(self):
        self.propose_sensitive()
        self.assertEqual(self.g.execute(self.token(), "r1")["code"],"APPROVAL_QUORUM_REQUIRED")
        self.assertEqual(self.g.review(self.token("lead"), "r1")["code"],"REVIEW_RECORDED")
        self.assertEqual(self.g.review(self.token("lead"), "r1")["code"],"REVIEW_ALREADY_RECORDED")
        self.assertEqual(self.g.execute(self.token(), "r1")["code"],"APPROVAL_QUORUM_REQUIRED")
        self.g.review(self.token("reviewer"), "r1")
        execution = self.g.execute(self.token(), "r1")
        self.assertEqual(execution["code"],"EXECUTED")
        self.assertEqual(self.g.execute(self.token(), "r1")["code"],"REQUEST_CLOSED")
        self.assertEqual(self.calls,[("a","propose_commit")])
        events = self.g.audit("a","r1")
        self.assertTrue(verify_audit(events,execution["audit_tip"]))
        self.assertFalse(verify_audit(events[:-1],execution["audit_tip"]))
        changed = copy.deepcopy(events)
        changed[-1]["kind"] = "UNKNOWN"
        self.assertFalse(verify_audit(changed,execution["audit_tip"]))

    def test_auth_and_tenant_boundaries(self):
        self.propose_sensitive()
        self.assertEqual(self.g.propose("bad", READ)["code"],"IDENTITY")
        self.assertEqual(self.g.review(self.token("lead","b"),"r1")["code"],"REQUEST_UNAVAILABLE")
        self.assertEqual(self.g.review(self.token(),"r1")["code"],"REVIEWER_INELIGIBLE")
        self.assertEqual(self.g.execute(self.token("other"),"r1")["code"],"REQUEST_UNAVAILABLE")
        self.assertEqual(self.g.execute(self.token(tenant="b"),"r1")["code"],"REQUEST_UNAVAILABLE")
        self.assertEqual(self.g.propose(self.token(tenant="b"),READ)["status"],"allow")
        self.assertEqual(self.g.execute(self.token(tenant="b"),"r1")["code"],"EXECUTED")
        self.assertEqual(self.calls,[("b","repository_metadata")])

    def test_scope_and_id_conflict(self):
        self.assertEqual(self.g.propose(self.token(),{**READ,"scope":"else/repo"})["code"],"DEFAULT_DENY")
        self.assertEqual(self.g.propose(self.token(),{**READ,"tenant":"b"})["code"],"REQUEST_SCHEMA")
        self.g.propose(self.token(), READ)
        self.assertEqual(self.g.propose(self.token(), READ)["code"],"REQUEST_EXISTS")
        self.assertEqual(self.g.propose(self.token(), SENSITIVE)["code"],"REQUEST_ID_CONFLICT")
        self.assertEqual(self.g.propose(self.token("other"), READ)["code"],"REQUEST_ID_CONFLICT")

    def test_expired_review_and_request(self):
        self.propose_sensitive()
        self.reviews()
        self.now += 11
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"APPROVAL_QUORUM_REQUIRED")
        self.now += 90
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"REQUEST_EXPIRED")
        self.assertFalse(self.calls)

    def test_rejection_is_terminal(self):
        self.propose_sensitive()
        self.reviews()
        self.assertEqual(self.g.review(self.token("lead"),"r1",approve=False)["code"],"REJECTED")
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"REQUEST_CLOSED")
        self.assertFalse(self.calls)

    def test_restart_and_concurrent_workers(self):
        self.propose_sensitive()
        self.reviews()
        other = self.new_gateway()
        barrier = threading.Barrier(16)
        def run(i):
            barrier.wait()
            return (self.g if i%2 else other).execute(self.token(), "r1")["code"]
        with ThreadPoolExecutor(max_workers=16) as pool:
            codes = list(pool.map(run,range(16)))
        self.assertEqual(codes.count("EXECUTED"),1)
        self.assertEqual(codes.count("REQUEST_CLOSED"),15)
        self.assertEqual(self.calls,[("a","propose_commit")])

    def test_policy_update_and_rollback_never_revive_pending(self):
        self.propose_sensitive()
        self.reviews()
        updated = self.new_gateway([OrganizationPolicy("a","v2",MEMBERS,RULES),self.policies[1]])
        self.assertEqual(updated.activate("a"),2)
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"POLICY_STALE")
        self.assertEqual(updated.execute(self.token(),"r1")["code"],"POLICY_STALE")
        self.assertEqual(self.g.activate("a"),3)
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"POLICY_STALE")
        self.assertFalse(self.calls)

    def test_unknown_provider_never_retries(self):
        def fail():
            self.calls.append(("a","repository_metadata"))
            raise TimeoutError("secret provider detail")
        adapters = {**self.adapters,("a","github","repository_metadata","org/repo"):fail}
        g = self.new_gateway(adapters=adapters)
        g.propose(self.token(), READ)
        self.assertEqual(g.execute(self.token(),"r1")["code"],"EXECUTION_UNKNOWN")
        self.assertEqual(g.execute(self.token(),"r1")["code"],"REQUEST_CLOSED")
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("secret provider detail",str(g.audit("a","r1")))
        self.assertNotIn(self.token(),str(g.audit("a","r1")))

    def test_missing_adapter_denied(self):
        g = self.new_gateway(adapters={})
        self.assertEqual(g.propose(self.token(),READ)["code"],"ADAPTER_UNAVAILABLE")

    def test_claim_storage_failure_no_provider_call(self):
        self.g.propose(self.token(),READ)
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER block_claim BEFORE UPDATE ON requests
                        WHEN NEW.state='claimed' BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"CLAIM_NOT_CONFIRMED")
        self.assertFalse(self.calls)

    def test_completion_storage_failure_never_retries(self):
        self.g.propose(self.token(),READ)
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER block_result BEFORE UPDATE ON requests
                        WHEN NEW.state='succeeded' BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"COMPLETION_NOT_CONFIRMED")
        self.assertEqual(self.g.execute(self.token(),"r1")["code"],"REQUEST_CLOSED")
        self.assertEqual(len(self.calls),1)

    def test_quorum_above_old_limits(self):
        members = {"agent":["automation"], **{"reviewer%d"%i:["security"] for i in range(70)}}
        rule = Rule("github","repository_metadata","org/repo",("automation",),("security",)*65)
        policy = OrganizationPolicy("c","v1",members,[rule])
        actor = Actor("c","agent")
        pending = policy.evaluate(actor,READ,now=1)
        evidence = [Approval("c","reviewer%d"%i,pending.request_digest,100) for i in range(65)]
        self.assertEqual(policy.evaluate(actor,READ,evidence[:-1],now=1).disposition,"approval_required")
        self.assertEqual(policy.evaluate(actor,READ,evidence,now=1).code,"APPROVAL_QUORUM_MET")

    def test_matching_reassigns_multi_role_reviewer(self):
        members={"agent":["automation"],"a":["r1","r2"],"b":["r1"]}
        p=OrganizationPolicy("c","1",members,[Rule("github","repository_metadata","org/repo",("automation",),("r1","r2"))])
        actor=Actor("c","agent")
        d=p.evaluate(actor,READ,now=1)
        approvals=[Approval("c",r,d.request_digest,100) for r in ("a","b")]
        self.assertEqual(p.evaluate(actor,READ,approvals,now=1).code,"APPROVAL_QUORUM_MET")
