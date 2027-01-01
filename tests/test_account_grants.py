import copy
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest

from traceproof.account_dispatch import AccountDispatcher
from traceproof.cloud_gateway import CloudGateway


class GrantDB:
    """Contract fake: enforce conditional transitions under a single lock."""
    def __init__(self):
        self.rows = {}
        self.lock = threading.Lock()
        self.lose_claim_response = False
        self.lose_completion_response = False

    def get_item(self, *, TableName, Key, ConsistentRead):
        assert ConsistentRead
        with self.lock:
            row = self.rows.get(Key["workflow_id"]["S"])
            return {"Item": copy.deepcopy(row)} if row else {}

    def put_item(self, *, TableName, Item, ConditionExpression):
        assert ConditionExpression == "attribute_not_exists(workflow_id)"
        with self.lock:
            key = Item["workflow_id"]["S"]
            if key in self.rows:
                raise RuntimeError("exists")
            self.rows[key] = copy.deepcopy(Item)

    def update_item(self, *, TableName, Key, UpdateExpression, ConditionExpression,
                    ExpressionAttributeNames, ExpressionAttributeValues):
        key = Key["workflow_id"]["S"]
        names, values = ExpressionAttributeNames, ExpressionAttributeValues
        with self.lock:
            row = self.rows.get(key)
            if UpdateExpression.startswith("SET #kind"):
                assert ConditionExpression == "attribute_not_exists(workflow_id)"
                if row is not None:
                    raise RuntimeError("grant collision")
                self.rows[key] = {**Key, **{names[k]: copy.deepcopy(values[v]) for k, v in
                    (("#kind", ":kind"), ("#parent", ":parent"), ("#request", ":request"),
                     ("#expires", ":expires"), ("#issued", ":issued"),
                     ("#provider", ":provider"), ("#action", ":action"))}}
                return
            if not row or any(row[names[k]] != values[v] for k, v in
                              (("#kind", ":kind"), ("#parent", ":parent"), ("#request", ":request"))):
                raise RuntimeError("condition")
            if UpdateExpression.startswith("SET #claim"):
                assert "attribute_not_exists(#claim)" in ConditionExpression
                if "claim_id" in row or int(row["expires"]["N"]) <= int(values[":now"]["N"]):
                    raise RuntimeError("expired or consumed")
                row["claim_id"] = copy.deepcopy(values[":claim"])
                row["claimed_at"] = copy.deepcopy(values[":now"])
                if self.lose_claim_response:
                    raise TimeoutError("lost response")
                return
            if UpdateExpression.startswith("SET #completed"):
                assert "attribute_not_exists(#completed)" in ConditionExpression
                if row.get("claim_id") != values[":claim"] or "completed_at" in row:
                    raise RuntimeError("wrong claim or completed")
                row["completed_at"] = copy.deepcopy(values[":now"])
                row["outcome"] = copy.deepcopy(values[":outcome"])
                if self.lose_completion_response:
                    raise TimeoutError("lost response")
                return
            raise AssertionError("Unexpected update")


class GrantTests(unittest.TestCase):
    def setUp(self):
        self.time = 1000
        self.db = GrantDB()
        self.gateway = CloudGateway(self.db, None, "state", "effects",
                                    clock=lambda: self.time, github_repository="owner/repository")
        account = self.gateway.admin({"op": "create_account"})
        self.workflow, self.capability = account["workflow"], account["capability"]
        self.github = {"provider": "github", "action": "repository_metadata", "scope": "owner/repository"}
        self.finance = {"provider": "finances", "action": "linked_account_metadata", "scope": "linked_accounts"}

    def call(self, op, proposal=None, **fields):
        return self.gateway.agent({"op": op, "workflow": self.workflow,
                                   "capability": self.capability,
                                   "proposal": self.github if proposal is None else proposal, **fields})

    def issue(self, proposal=None):
        result = self.call("account_issue", proposal)
        self.assertEqual(result["code"], "GRANT_ISSUED")
        return result["grant"]

    def test_single_use_concurrent_claim(self):
        grant = self.issue()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.call("account_claim", grant=grant), range(8)))
        self.assertEqual(sum(r["code"] == "GRANT_CLAIMED" for r in results), 1)
        self.assertEqual(sum(r["code"] == "GRANT_UNAVAILABLE" for r in results), 7)

    def test_tamper_and_cross_workflow(self):
        grant = self.issue()
        self.assertEqual(self.call("account_claim", self.finance, grant=grant)["code"], "GRANT_UNAVAILABLE")
        other = self.gateway.admin({"op": "create_account"})
        request = {"op": "account_claim", "workflow": other["workflow"],
                   "capability": other["capability"], "proposal": self.github, "grant": grant}
        self.assertEqual(self.gateway.agent(request)["code"], "GRANT_UNAVAILABLE")
        self.assertEqual(self.call("account_claim", grant=grant)["code"], "GRANT_CLAIMED")

    def test_expiry_and_policy(self):
        grant = self.issue()
        self.time += 60
        self.assertEqual(self.call("account_claim", grant=grant)["code"], "GRANT_UNAVAILABLE")
        self.assertEqual(self.call("account_issue", dict(self.github, action="commit"))["code"], "READ_ONLY")
        self.assertEqual(self.call("account_issue", dict(self.finance, account_id="secret"))["code"], "SCHEMA")

    def test_lost_claim_response_fails_closed(self):
        grant = self.issue()
        self.db.lose_claim_response = True
        self.assertEqual(self.call("account_claim", grant=grant)["code"], "GRANT_UNAVAILABLE")
        self.db.lose_claim_response = False
        self.assertEqual(self.call("account_claim", grant=grant)["code"], "GRANT_UNAVAILABLE")

    def test_completion_bound_and_privacy_preserving(self):
        grant = self.issue()
        claim = self.call("account_claim", grant=grant)["claim"]
        self.assertEqual(self.call("account_complete", grant=grant, claim="0"*32, outcome="succeeded")["code"],
                         "AUDIT_NOT_CONFIRMED")
        self.assertEqual(self.call("account_complete", grant=grant, claim=claim, outcome="private account data")["code"],
                         "GRANT_SCHEMA")
        self.assertEqual(self.call("account_complete", grant=grant, claim=claim, outcome="succeeded")["code"],
                         "AUDIT_RECORDED")
        self.assertEqual(self.call("account_complete", grant=grant, claim=claim, outcome="failed")["code"],
                         "AUDIT_NOT_CONFIRMED")
        row = self.db.rows["grant#" + grant]
        self.assertEqual(row["outcome"], {"S": "succeeded"})
        self.assertNotIn(self.capability, str(row))
        self.assertNotIn("owner/repository", str(row))
        self.assertNotIn("private account data", str(row))

    def test_dispatch_exact_callback_no_result_sent(self):
        events, calls = [], []
        def invoke(event):
            events.append(copy.deepcopy(event))
            return self.gateway.agent(event)
        def callback():
            calls.append("read")
            return {"private": "never-forward"}
        dispatch = AccountDispatcher(invoke, "owner/repository",
                                     {("github", "repository_metadata", "owner/repository"): callback})
        result = dispatch.dispatch(self.workflow, self.capability, self.github)
        self.assertEqual((result.status, result.audit, result.data),
                         ("succeeded", "recorded", {"private": "never-forward"}))
        self.assertEqual(calls, ["read"])
        self.assertEqual([e["op"] for e in events], ["account_issue", "account_claim", "account_complete"])
        self.assertNotIn("never-forward", str(events))
        self.assertNotIn("never-forward", repr(result))

    def test_dispatch_no_callback_on_uncertain_claim(self):
        calls = []
        self.db.lose_claim_response = True
        dispatch = AccountDispatcher(self.gateway.agent, "owner/repository",
            {("github", "repository_metadata", "owner/repository"): lambda: calls.append("read")})
        result = dispatch.dispatch(self.workflow, self.capability, self.github)
        self.assertEqual((result.status, result.code), ("denied", "GRANT_NOT_CLAIMED"))
        self.assertEqual(calls, [])

    def test_provider_exception_never_forwarded(self):
        def callback():
            raise RuntimeError("private account contents")
        events = []
        def invoke(event):
            events.append(copy.deepcopy(event))
            return self.gateway.agent(event)
        dispatch = AccountDispatcher(invoke, "owner/repository",
                                     {("github", "repository_metadata", "owner/repository"): callback})
        result = dispatch.dispatch(self.workflow, self.capability, self.github)
        self.assertEqual((result.status, result.audit), ("unknown", "recorded"))
        self.assertNotIn("private account contents", str(events))

    def test_lost_audit_ack_does_not_repeat_provider(self):
        calls = []
        self.db.lose_completion_response = True
        dispatch = AccountDispatcher(self.gateway.agent, "owner/repository",
            {("github", "repository_metadata", "owner/repository"): lambda: calls.append("read")})
        result = dispatch.dispatch(self.workflow, self.capability, self.github)
        self.assertEqual((result.status, result.audit, calls), ("succeeded", "unknown", ["read"]))

    def test_denied_or_missing_callback_never_invokes_cloud(self):
        calls = []
        dispatcher = AccountDispatcher(lambda e: calls.append(e), "owner/repository", {})
        self.assertEqual(dispatcher.dispatch(self.workflow, self.capability, self.github).code,
                         "NO_TRUSTED_CALLBACK")
        self.assertEqual(dispatcher.dispatch(self.workflow, self.capability,
                                            dict(self.github, action="commit")).code, "READ_ONLY")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
