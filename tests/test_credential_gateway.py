import copy
import importlib.util
import json
import threading
import urllib.error
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from traceproof.credential_gateway import AuditStore, CredentialGateway, GitHubMetadata, NoRedirect, ProviderFailure, valid_chain

PROPOSAL = {"provider": "github", "action": "repository_metadata", "scope": "owner/repo"}


class FakeDB:
    def __init__(self):
        self.rows = {}
        self.lock = threading.Lock()
        self.fail_stage = None

    def put_item(self, *, TableName, Item, ConditionExpression):
        assert ConditionExpression == "attribute_not_exists(event_id)"
        key = Item["event_id"]["S"]
        with self.lock:
            if key in self.rows:
                raise RuntimeError("conditional conflict")
            self.rows[key] = copy.deepcopy(Item)
            if self.fail_stage and key.startswith(self.fail_stage + "#"):
                raise TimeoutError("committed but response lost")

    def get_item(self, *, TableName, Key, ConsistentRead):
        assert ConsistentRead
        with self.lock:
            item = self.rows.get(Key["event_id"]["S"])
            return {"Item": copy.deepcopy(item)} if item else {}


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.store = AuditStore(self.db, "audit")
        self.now = 100
        self.calls = []
        self.logs = []
        self.gateway = CredentialGateway(self.store, "owner/repo", self.calls.append,
                                          clock=lambda: self.now, checkpoint=self.logs.append)

    def approve(self):
        result = self.gateway.approve({"op": "approve", "proposal": PROPOSAL, "ttl_seconds": 30})
        self.assertEqual(result["code"], "APPROVED")
        return result["approval"]

    def proposal(self, approval):
        return {"op": "execute", "approval": approval, "proposal": PROPOSAL}

    def rows(self, approval):
        return [self.store.read(approval, stage) for stage in ("approval", "claim", "result")]

    def test_approval_required(self):
        self.assertEqual(self.gateway.execute(self.proposal("a" * 32))["code"], "APPROVAL_UNAVAILABLE")
        self.assertEqual(self.calls, [])

    def test_forbidden_mutations_and_substitution(self):
        approval = self.approve()
        for changes in ({"scope": "other/repo"}, {"action": "delete_repository"},
                        {"action": "commit"}, {"provider": "finances"},
                        {"url": "https://attacker.invalid"}, {"token": "injected"}):
            event = self.proposal(approval)
            event["proposal"] = {**PROPOSAL, **changes}
            self.assertEqual(self.gateway.execute(event)["status"], "denied")
        self.assertFalse(self.calls)

    def test_agent_approval_forgery(self):
        self.assertEqual(self.gateway.execute({"op": "approve", "proposal": PROPOSAL,
                                               "ttl_seconds": 30})["status"], "denied")

    def test_expired_and_bool_ttl(self):
        approval = self.approve()
        self.now += 30
        self.assertEqual(self.gateway.execute(self.proposal(approval))["status"], "denied")
        for ttl in (True, 0, 301, "30"):
            self.assertEqual(self.gateway.approve({"op": "approve", "proposal": PROPOSAL,
                                                   "ttl_seconds": ttl})["status"], "denied")
        self.assertFalse(self.calls)

    def test_cross_scope_approval_rejected(self):
        approval = self.approve()
        gateway = CredentialGateway(self.store, "other/repo", self.calls.append, clock=lambda: self.now)
        event = self.proposal(approval)
        event["proposal"] = {**PROPOSAL, "scope": "other/repo"}
        self.assertEqual(gateway.execute(event)["status"], "denied")
        self.assertFalse(self.calls)

    def test_parallel_claim(self):
        approval = self.approve()
        barrier = threading.Barrier(16)
        def execute(_):
            barrier.wait()
            return self.gateway.execute(self.proposal(approval))
        with ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(execute, range(16)))
        self.assertEqual(sum(r["status"] == "succeeded" for r in results), 1)
        self.assertEqual(self.calls, ["owner/repo"])
        self.assertTrue(valid_chain(self.rows(approval), self.rows(approval)[-1]["hash"]))

    def test_lost_claim_never_invokes(self):
        approval = self.approve()
        self.db.fail_stage = "claim"
        self.assertEqual(self.gateway.execute(self.proposal(approval))["code"], "CLAIM_NOT_CONFIRMED")
        self.db.fail_stage = None
        self.assertEqual(self.gateway.execute(self.proposal(approval))["code"], "CLAIM_NOT_CONFIRMED")
        self.assertFalse(self.calls)

    def test_lost_completion_never_retries_provider(self):
        approval = self.approve()
        self.db.fail_stage = "result"
        self.assertEqual(self.gateway.execute(self.proposal(approval))["code"], "COMPLETION_NOT_CONFIRMED")
        self.gateway.execute(self.proposal(approval))
        self.assertEqual(self.calls, ["owner/repo"])

    def test_provider_failure_and_private_values(self):
        approval = self.approve()
        def fail(_):
            raise RuntimeError("sensitive-provider-response")
        self.gateway.provider = fail
        self.assertEqual(self.gateway.execute(self.proposal(approval))["status"], "unknown")
        self.assertEqual(self.rows(approval)[-1]["outcome"], "unknown")
        self.assertNotIn("sensitive-provider-response", json.dumps(self.logs + self.rows(approval)))

    def test_tampering_and_truncation(self):
        approval = self.approve()
        self.gateway.execute(self.proposal(approval))
        rows = self.rows(approval)
        tip = rows[-1]["hash"]
        self.assertTrue(valid_chain(rows, tip))
        tampered = copy.deepcopy(rows)
        tampered[-1]["outcome"] = "unknown"
        self.assertFalse(valid_chain(tampered, tip))
        self.assertFalse(valid_chain(rows[:2], tip))
        self.assertFalse(valid_chain([rows[0], rows[2]], tip))
        self.assertFalse(valid_chain([rows[1], rows[0], rows[2]], tip))

    def test_approval_tampering_blocks_dispatch(self):
        approval = self.approve()
        row = self.store.read(approval, "approval")
        row["expires"] += 10
        self.db.rows["approval#" + approval]["body"]["S"] = json.dumps(row)
        self.assertEqual(self.gateway.execute(self.proposal(approval))["status"], "denied")
        self.assertFalse(self.calls)


class ProviderTests(unittest.TestCase):
    def test_fixed_https_get(self):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *exc): pass
            def read(self, limit):
                self.limit = limit
                return b'{"full_name":"owner/repo","private_data":"not returned"}'
        calls = []
        class Opener:
            def open(self, request, timeout):
                calls.append((request, timeout))
                return Response()
        provider = GitHubMetadata(lambda: "token_for_test_only_123", Opener())
        self.assertIsNone(provider("owner/repo"))
        request, timeout = calls[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/owner/repo")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(timeout, 8)
        for repo in ("owner/../evil", "owner/..", "owner/repo?x=1", "https://evil.example"):
            with self.assertRaises(ValueError):
                provider(repo)
        self.assertEqual(len(calls), 1)

    def test_diagnostic_labels_do_not_include_credentials(self):
        class BrokenOpener:
            def open(self, request, timeout):
                raise urllib.error.HTTPError(request.full_url, 401, "private detail", {}, None)
        cases = [
            (GitHubMetadata(lambda: '{"token":"private detail"}'), "CREDENTIAL_FORMAT"),
            (GitHubMetadata(lambda: (_ for _ in ()).throw(RuntimeError("private detail"))), "SECRET_UNAVAILABLE"),
            (GitHubMetadata(lambda: "token_for_test_only_123", BrokenOpener()), "PROVIDER_AUTH"),
        ]
        for provider, code in cases:
            with self.assertRaises(ProviderFailure) as error:
                provider("owner/repo")
            self.assertEqual(str(error.exception), code)
            self.assertNotIn("private detail", str(error.exception))

    def test_redirect_is_not_followed(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example"))


class TemplateTests(unittest.TestCase):
    def test_role_isolation_and_loader(self):
        root = Path(__file__).resolve().parents[1]
        template = json.loads((root / "infra/trace-credential-gateway.json").read_text())
        resources = template["Resources"]
        self.assertNotIn("AWS::Lambda::Url", {res["Type"] for res in resources.values()})
        self.assertNotIn("AWS::Lambda::Permission", {res["Type"] for res in resources.values()})
        for mode in ("Approver", "Executor"):
            policy = resources[mode + "Role"]["Properties"]["Policies"][0]["PolicyDocument"]
            actions = {a for s in policy["Statement"] for a in s["Action"]}
            self.assertNotIn("dynamodb:DeleteItem", actions)
            self.assertNotIn("dynamodb:UpdateItem", actions)
            self.assertEqual("secretsmanager:GetSecretValue" in actions, mode == "Executor")
            put = next(s for s in policy["Statement"] if s["Action"] == ["dynamodb:PutItem"])
            self.assertEqual(put["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"],
                             ["approval#*"] if mode == "Approver" else ["claim#*", "result#*"])
            fn = resources[mode + "Function"]["Properties"]
            module = {"__name__": "broker_inline"}
            exec(fn["Code"]["ZipFile"], module)
            self.assertTrue(callable(module["handler"]))
            self.assertEqual("TRACE_GITHUB_SECRET_ARN" in fn["Environment"]["Variables"], mode == "Executor")


if __name__ == "__main__":
    unittest.main()
