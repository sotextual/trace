"""IAM-only organizational pilot: immutable-by-protocol votes and atomic claims.

Each deployment is one tenant. The Lambda entry point fixes the subject;
the caller must have invocation permission only for its assigned function.
No provider credentials, real mutations, or public endpoint.
"""
import json
import os
import re
import time
from .organization_policy import Actor, Approval, OrganizationPolicy, Rule, fingerprint

RID = re.compile(r"[A-Za-z0-9_.-]{1,100}")
REVIEWERS = ("engineering", "security")


def response(status, code, **fields):
    return {"status": status, "code": code, **fields}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def signed(row):
    return {**row, "hash": fingerprint(row)}


def valid(row):
    return isinstance(row, dict) and row.get("hash") == fingerprint({k:v for k,v in row.items() if k!="hash"})


class CloudStore:
    """DynamoDB conditional creates and transactional approval snapshot checks."""
    def __init__(self, db, table, tenant):
        self.db, self.table, self.tenant = db, table, tenant

    def key(self, stage, rid):
        return {"event_id": {"S": stage+"#"+self.tenant+"#"+rid}}

    def item(self, row):
        return {**self.key(row["stage"],row["request_id"]), "body":{"S":canonical(row)},
                "expires":{"N":str(row["expires"])}}
    
    def read(self, stage, rid):
        item=self.db.get_item(TableName=self.table,Key=self.key(stage,rid),ConsistentRead=True).get("Item")
        if not item:
            return None
        row=json.loads(item["body"]["S"])
        if not valid(row) or row["stage"]!=stage or row["tenant"]!=self.tenant or row["request_id"]!=rid or str(row["expires"])!=item["expires"]["N"]:
            raise ValueError("inconsistent durable row")
        return row

    def put(self,row):
        self.db.put_item(TableName=self.table,Item=self.item(row),
                         ConditionExpression="attribute_not_exists(event_id)")

    def claim(self, claim, evidence, now):
        checks=[]
        for row in evidence:
            checks.append({"ConditionCheck":{"TableName":self.table,"Key":self.key(row["stage"],row["request_id"]),
                "ConditionExpression":"#b = :body AND #e > :now",
                "ExpressionAttributeNames":{"#b":"body","#e":"expires"},
                "ExpressionAttributeValues":{":body":{"S":canonical(row)},":now":{"N":str(now)}}}})
        checks.append({"Put":{"TableName":self.table,"Item":self.item(claim),
                              "ConditionExpression":"attribute_not_exists(event_id)"}})
        self.db.transact_write_items(TransactItems=checks)


class CloudOrganization:
    def __init__(self, store, tenant, role, scope, *, clock=time.time, ttl=3600, checkpoint=None):
        if role not in ("agent", *REVIEWERS) or not 0 < ttl <= 86400:
            raise ValueError("invalid deployment configuration")
        self.store,self.tenant,self.role,self.scope=store,tenant,role,scope
        self.clock,self.ttl=clock,ttl
        self.checkpoint=checkpoint or (lambda _:None)
        self.policy=OrganizationPolicy(tenant,"phase3-v1",
            {"agent":("automation",),"engineering":("engineering",),"security":("security",)},
            [Rule("synthetic","propose_change",scope,("automation",),REVIEWERS)])
        self.actor=Actor(tenant,"agent")

    def _now(self):
        return int(self.clock())

    def _row(self, stage,rid,binding,**extra):
        return signed({"stage":stage,"tenant":self.tenant,"request_id":rid,
                       "policy":self.policy.digest,"request_digest":binding["request_digest"],
                       "expires":binding["expires"],"timestamp":self._now(),**extra})

    def _log(self,row,code):
        try:
            self.checkpoint({"trace_code":code,"stage":row["stage"],"request_id":row["request_id"],"tip":row["hash"]})
        except Exception:
            pass  # Durable state is authoritative; checkpoint delivery separately monitored.

    def _proposal(self,rid):
        p=self.store.read("proposal",rid)
        if not p or p["policy"]!=self.policy.digest or p["expires"]<=self._now():
            return None
        d=self.policy.evaluate(self.actor,p["proposal"],now=self._now())
        if d.disposition!="approval_required" or d.request_digest!=p["request_digest"]:
            return None
        return p

    def handle(self,event):
        if not isinstance(event,dict) or not isinstance(event.get("request_id"),str) or not RID.fullmatch(event["request_id"]):
            return response("denied","REQUEST_SCHEMA")
        rid=event["request_id"]
        op=event.get("op")
        try:
            if self.role=="agent" and op=="propose" and set(event)=={"op","request_id","provider","action","scope"}:
                proposal={k:event[k] for k in ("request_id","provider","action","scope")}
                decision=self.policy.evaluate(self.actor,proposal,now=self._now())
                if decision.disposition!="approval_required":
                    return response("denied",decision.code)
                p=self._row("proposal",rid,{"request_digest":decision.request_digest,"expires":self._now()+self.ttl},proposal=proposal)
                try: self.store.put(p)
                except Exception: return response("unknown","PROPOSAL_NOT_CONFIRMED")
                self._log(p,"PROPOSED")
                return response("approval_required","PROPOSED",request_id=rid)
            if self.role in REVIEWERS and op=="review" and set(event)=={"op","request_id","approve"} and type(event["approve"]) is bool:
                p=self._proposal(rid)
                if not p or not self.policy.reviewer_eligible(Actor(self.tenant,self.role),self.actor,p["proposal"]):
                    return response("denied","REVIEW_UNAVAILABLE")
                vote=self._row(self.role,rid,p,proposal_tip=p["hash"],approved=event["approve"])
                try: self.store.put(vote)
                except Exception: return response("unknown","REVIEW_NOT_CONFIRMED")
                self._log(vote,"REVIEW_RECORDED")
                return response("recorded","REVIEW_RECORDED",request_id=rid)
            if self.role=="agent" and op=="execute" and set(event)=={"op","request_id"}:
                return self.execute(rid)
            return response("denied","ROLE_OR_SCHEMA")
        except Exception:
            return response("unknown","STATE_NOT_CONFIRMED")

    def execute(self,rid):
        p=self._proposal(rid)
        if not p: return response("denied","REQUEST_UNAVAILABLE")
        rows=[self.store.read(role,rid) for role in REVIEWERS]
        approvals=[]
        for role,row in zip(REVIEWERS,rows):
            if row and row.get("approved") is True and row.get("proposal_tip")==p["hash"] and row.get("policy")==p["policy"]:
                approvals.append(Approval(self.tenant,role,row["request_digest"],row["expires"]))
        d=self.policy.evaluate(self.actor,p["proposal"],approvals,now=self._now())
        if d.disposition!="allow" or d.request_digest!=p["request_digest"]:
            return response("denied","APPROVAL_QUORUM_REQUIRED")
        c=self._row("claim",rid,p,proposal_tip=p["hash"],review_tips=[r["hash"] for r in rows])
        now=self._now()
        try: self.store.claim(c,[p,*rows],now)
        except Exception: return response("denied","CLAIM_NOT_CONFIRMED")
        self._log(c,"CLAIMED")
        # Only a synthetic effect receipt; no remote network or provider call.
        r=self._row("result",rid,p,claim_tip=c["hash"],outcome="synthetic_succeeded")
        try: self.store.put(r)
        except Exception: return response("unknown","COMPLETION_NOT_CONFIRMED")
        self._log(r,"SYNTHETIC_EXECUTED")
        return response("succeeded","SYNTHETIC_EXECUTED",audit_tip=r["hash"])


def verify_evidence(rows,expected_tip):
    """Verify five linked records against a separately observed checkpoint."""
    try:
        p,e,s,c,r=rows
        if not all(valid(x) for x in rows): return False
        if [x["stage"] for x in rows]!=["proposal",*REVIEWERS,"claim","result"]: return False
        if not all(x[k]==p[k] for x in rows for k in ("tenant","request_id","policy","request_digest","expires")): return False
        return (e["approved"] is True and s["approved"] is True
            and e["proposal_tip"]==s["proposal_tip"]==c["proposal_tip"]==p["hash"]
            and c["review_tips"]==[e["hash"],s["hash"]] and r["claim_tip"]==c["hash"]
            and r["outcome"]=="synthetic_succeeded" and r["hash"]==expected_tip)
    except (ValueError,TypeError,KeyError):
        return False


def handler(event,context):
    import boto3
    tenant=os.environ["TRACE_TENANT"]
    store=CloudStore(boto3.client("dynamodb"),os.environ["TRACE_TABLE"],tenant)
    gateway=CloudOrganization(store,tenant,os.environ["TRACE_SUBJECT"],os.environ["TRACE_SCOPE"],
                              ttl=int(os.environ["TRACE_REQUEST_TTL"]),checkpoint=lambda x:print(canonical(x),flush=True))
    return gateway.handle(event)
