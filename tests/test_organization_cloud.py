import copy
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from traceproof.organization_cloud import CloudOrganization, CloudStore, verify_evidence, REVIEWERS

class DB:
    def __init__(self):
        self.rows={}
        self.lock=threading.Lock()
        self.lose_claim=False
        self.fail_result=False

    def get_item(self,**kw):
        assert kw["ConsistentRead"]
        with self.lock:
            r=self.rows.get(kw["Key"]["event_id"]["S"])
            return {"Item":copy.deepcopy(r)} if r else {}

    def put_item(self,**kw):
        assert kw["ConditionExpression"]=="attribute_not_exists(event_id)"
        item=kw["Item"]
        key=item["event_id"]["S"]
        with self.lock:
            if key in self.rows or (key.startswith("result#") and self.fail_result):
                raise RuntimeError("condition")
            self.rows[key]=copy.deepcopy(item)

    def transact_write_items(self,**kw):
        with self.lock:
            checks=kw["TransactItems"][:-1]
            assert len(checks)==3
            for c in checks:
                condition=c["ConditionCheck"]
                row=self.rows.get(condition["Key"]["event_id"]["S"])
                v=condition["ExpressionAttributeValues"]
                if not row or row["body"]!=v[":body"] or int(row["expires"]["N"])<=int(v[":now"]["N"]):
                    raise RuntimeError("condition")
            item=kw["TransactItems"][-1]["Put"]["Item"]
            key=item["event_id"]["S"]
            if key in self.rows: raise RuntimeError("claimed")
            self.rows[key]=copy.deepcopy(item)
            if self.lose_claim: raise TimeoutError("lost response")

class OrganizationCloudTests(unittest.TestCase):
    def setUp(self):
        self.db=DB()
        self.now=100
        self.logs=[]
        self.store=CloudStore(self.db,"table","pilot")
        self.a=self.service("agent")
        self.e=self.service("engineering")
        self.s=self.service("security")
        self.p={"op":"propose","request_id":"r1","provider":"synthetic","action":"propose_change","scope":"sandbox/repository"}
        self.vote={"op":"review","request_id":"r1","approve":True}
        self.execute={"op":"execute","request_id":"r1"}

    def service(self,role,tenant="pilot"):
        return CloudOrganization(CloudStore(self.db,"table",tenant),tenant,role,"sandbox/repository",
                                  clock=lambda:self.now,ttl=10,checkpoint=self.logs.append)

    def approved(self):
        self.assertEqual(self.a.handle(self.p)["code"],"PROPOSED")
        self.assertEqual(self.e.handle(self.vote)["code"],"REVIEW_RECORDED")
        self.assertEqual(self.s.handle(self.vote)["code"],"REVIEW_RECORDED")

    def test_signed_quorum_and_replay(self):
        self.approved()
        r=self.a.handle(self.execute)
        self.assertEqual(r["code"],"SYNTHETIC_EXECUTED")
        self.assertEqual(self.a.handle(self.execute)["code"],"CLAIM_NOT_CONFIRMED")
        rows=[self.store.read(stage,"r1") for stage in ("proposal",*REVIEWERS,"claim","result")]
        self.assertTrue(verify_evidence(rows,r["audit_tip"]))
        self.assertEqual(self.logs[-1]["tip"],r["audit_tip"])
        rows[-1]["outcome"]="changed"
        self.assertFalse(verify_evidence(rows,r["audit_tip"]))

    def test_roles_and_quorum(self):
        self.a.handle(self.p)
        self.assertEqual(self.a.handle(self.vote)["code"],"ROLE_OR_SCHEMA")
        self.assertEqual(self.e.handle(self.execute)["code"],"ROLE_OR_SCHEMA")
        self.e.handle(self.vote)
        self.assertEqual(self.e.handle(self.vote)["code"],"REVIEW_NOT_CONFIRMED")
        self.assertEqual(self.a.handle(self.execute)["code"],"APPROVAL_QUORUM_REQUIRED")
        self.assertIsNone(self.store.read("claim","r1"))

    def test_rejection_and_expiry(self):
        self.a.handle(self.p)
        self.e.handle({**self.vote,"approve":False})
        self.s.handle(self.vote)
        self.assertEqual(self.a.handle(self.execute)["code"],"APPROVAL_QUORUM_REQUIRED")
        self.now+=10
        self.assertEqual(self.a.handle(self.execute)["code"],"REQUEST_UNAVAILABLE")

    def test_other_tenant_and_scope(self):
        self.a.handle(self.p)
        other=self.service("engineering","other")
        self.assertEqual(other.handle(self.vote)["code"],"REVIEW_UNAVAILABLE")
        self.assertEqual(self.a.handle({**self.p,"scope":"other/repository"})["code"],"DEFAULT_DENY")
        self.assertEqual(self.a.handle({**self.p,"tenant":"other"})["code"],"ROLE_OR_SCHEMA")
        self.assertEqual(self.a.handle({**self.p,"provider":"github"})["code"],"DEFAULT_DENY")

    def test_parallel_claims(self):
        self.approved()
        barrier=threading.Barrier(16)
        def execute(_):
            barrier.wait()
            return self.a.handle(self.execute)["code"]
        with ThreadPoolExecutor(max_workers=16) as p:
            codes=list(p.map(execute,range(16)))
        self.assertEqual(codes.count("SYNTHETIC_EXECUTED"),1)
        self.assertEqual(codes.count("CLAIM_NOT_CONFIRMED"),15)

    def test_ambiguous_claim_and_completion(self):
        self.approved()
        self.db.lose_claim=True
        self.assertEqual(self.a.handle(self.execute)["code"],"CLAIM_NOT_CONFIRMED")
        self.assertIsNone(self.store.read("result","r1"))
        self.db.lose_claim=False
        self.assertEqual(self.a.handle(self.execute)["code"],"CLAIM_NOT_CONFIRMED")

    def test_completion_failure_no_replay(self):
        self.approved()
        self.db.fail_result=True
        self.assertEqual(self.a.handle(self.execute)["code"],"COMPLETION_NOT_CONFIRMED")
        self.db.fail_result=False
        self.assertEqual(self.a.handle(self.execute)["code"],"CLAIM_NOT_CONFIRMED")

    def test_template_roles_and_inline(self):
        t=json.loads((Path(__file__).parents[1]/"infra/trace-organization-cloud.json").read_text())
        self.assertLess(len(json.dumps(t)),51200)
        for role in ("Agent","Engineering","Security"):
            policy=t["Resources"][role+"Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
            write=next(x for x in policy if x["Action"]==["dynamodb:PutItem"])
            prefixes=write["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"]
            self.assertEqual(prefixes,[{"Fn::Sub":s+"#${Tenant}#*"} for s in (["proposal","claim","result"] if role=="Agent" else [role.lower()])])
            env={}
            exec(t["Resources"][role+"Function"]["Properties"]["Code"]["ZipFile"],env)
            self.assertTrue(callable(env["handler"]))
        self.assertFalse(any(v["Type"] in ("AWS::Lambda::Url","AWS::Lambda::Permission") for v in t["Resources"].values()))
