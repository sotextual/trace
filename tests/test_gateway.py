import asyncio
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import threading
import unittest

from traceproof.gateway import Credentials, Gateway, GatewayASGI, GatewayLedger, MAX_BODY
from traceproof.ledger import Outcome
from traceproof.provider_http import HTTPProvider, NoRedirect
from tools.provision_gateway import provision


TASK = {"tenant": "tenant-a", "ticket": "ticket-7", "recipient": "customer@example.invalid", "refund_cents": 2000}
BASE = {"tenant": "tenant-a", "ticket": "ticket-7"}
REFUND = {"action": "refund", "args": {**BASE, "amount": 2000, "key": "refund-1"}}
READ = {"action": "read", "args": BASE}


class Provider:
    def __init__(self):
        self.calls = []
        self.reads = []
        self.lookups = []
        self.behavior = "succeeded"
        self.block = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def read(self, args):
        self.reads.append(args)
        return {"ticket": args["ticket"]}

    def call(self, action, args, provider_key):
        self.calls.append((action, args, provider_key))
        self.entered.set()
        if self.block:
            self.release.wait(5)
        if self.behavior == "exception":
            raise ConnectionError("sensitive upstream failure")
        return Outcome(self.behavior, "confirmed-receipt")

    def lookup_after_worker_stopped(self, key):
        self.lookups.append(key)
        return Outcome(self.behavior, "authoritative-receipt")


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "gateway.sqlite"
        self.tokens = {name: secrets.token_urlsafe(32) for name in ("registrar", "approver", "agent", "operator", "other")}
        rows = []
        for name, token in self.tokens.items():
            rows.append({"name": name, "role": "agent" if name == "other" else name,
                         "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                         "workflows": ["w2"] if name == "other" else ["w1", "w2"] if name == "registrar" else ["w1"]})
        self.rows = rows
        self.creds = Credentials({"principals": rows})
        self.provider = Provider()
        self.app = GatewayASGI(Gateway(GatewayLedger(self.path), self.creds, self.provider))

    def request(self, role, endpoint, value=None, *, raw=None, headers=None, method="POST", workflow="w1"):
        raw = json.dumps(value).encode() if raw is None else raw
        default = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
        if role:
            default.append((b"authorization", ("Bearer " + self.tokens[role]).encode()))
        if headers is not None:
            default = headers
        messages = []
        async def receive():
            return {"type": "http.request", "body": raw, "more_body": False}
        async def send(message):
            messages.append(message)
        async def run():
            await self.app({"type":"http", "path":f"/v1/workflows/{workflow}/{endpoint}", "method": method,
                            "headers":default}, receive, send)
        asyncio.run(run())
        return messages[0]["status"], json.loads(messages[1]["body"])

    def register(self):
        self.assertEqual(self.request("registrar","register",{"task":TASK})[0], 200)

    def approve(self):
        self.assertEqual(self.request("approver","approve",{"amount":2000})[0], 200)

    def test_requires_registered_workflow_and_distinct_approval(self):
        self.assertEqual(self.request("agent","actions",REFUND)[0], 404)
        self.register()
        self.assertEqual(self.request("agent","actions",REFUND)[0], 403)
        self.assertEqual(self.request("agent","approve",{"amount":2000})[0],403)
        self.assertEqual(self.request("agent","actions",{"actor":"human",**REFUND})[0],400)
        self.assertEqual(self.request("approver","approve",{"amount":2001})[0],403)
        self.assertEqual(self.provider.calls,[])
        self.approve()
        status, data = self.request("agent","actions",REFUND)
        self.assertEqual((status,data["status"]), (200,"succeeded"))
        self.assertNotIn("provider_key",data)
        self.assertNotIn("receipt",data)
        self.assertEqual(len(self.provider.calls),1)

    def test_scoped_read_and_payload_check(self):
        self.register()
        self.assertEqual(self.request("other","actions",READ)[0],403)
        self.assertEqual(self.request("agent","actions",{"action":"read","args":{**BASE,"tenant":"tenant-b"}})[0],403)
        self.assertEqual(self.request("agent","actions",{"action":"read","args":{**BASE,"url":"https://evil.invalid"}})[0],403)
        self.assertEqual(self.provider.reads,[])
        self.assertEqual(self.request("agent","actions",READ)[1]["data"],{"ticket":"ticket-7"})
        self.assertEqual(len(self.provider.reads),1)

    def test_workflow_and_resource_immutable(self):
        self.register()
        self.register()
        self.assertEqual(self.request("registrar","register",{"task":{**TASK,"refund_cents":3000}})[0],409)
        self.assertEqual(self.request("registrar","register",{"task":TASK},workflow="w2")[0],409)
        self.assertEqual(self.request("agent","register",{"task":TASK})[0],403)

    def test_replay_and_restart_no_duplicate_provider_call(self):
        self.register()
        self.approve()
        self.assertEqual(self.request("agent","actions",REFUND)[0],200)
        self.app = GatewayASGI(Gateway(GatewayLedger(self.path),self.creds,self.provider))
        self.assertEqual(self.request("agent","actions",REFUND)[1]["status"],"cached")
        self.assertEqual(self.request("agent","actions",{"action":"refund","args":{**REFUND["args"],"key":"new"}})[0],403)
        self.assertEqual(len(self.provider.calls),1)

    def test_ambiguous_failure_stays_held_then_operator_reconciliation(self):
        self.register()
        self.approve()
        self.provider.behavior = "exception"
        self.assertEqual(self.request("agent","actions",REFUND)[1]["status"],"unknown")
        self.provider.behavior = "unknown"
        self.assertEqual(self.request("agent","actions",REFUND)[1]["status"],"held")
        body = {"action":"refund","worker_stopped":True}
        self.assertEqual(self.request("agent","reconcile",body)[0],403)
        self.assertEqual(self.request("operator","reconcile",body)[0],409)
        self.provider.behavior = "succeeded"
        self.assertEqual(self.request("operator","reconcile",body)[1]["status"],"succeeded")
        self.assertEqual(self.request("agent","actions",REFUND)[1]["status"],"cached")
        self.assertEqual(len(self.provider.calls),1)

    def test_concurrent_effect_and_reconciliation_do_not_dispatch(self):
        self.register()
        self.approve()
        self.provider.block = True
        result = []
        t = threading.Thread(target=lambda: result.append(self.request("agent","actions",REFUND)))
        t.start()
        try:
            self.assertTrue(self.provider.entered.wait(4))
            self.assertEqual(self.request("agent","actions",REFUND)[0],409)
            self.assertEqual(self.request("operator","reconcile",{"action":"refund","worker_stopped":True})[0],409)
        finally:
            self.provider.release.set()
            t.join(5)
        self.assertEqual(result[0][0],200)
        self.assertEqual(len(self.provider.calls),1)
        self.assertEqual(self.provider.lookups,[])

    def test_journal_records_service_identity_without_request_payload(self):
        self.register()
        self.approve()
        self.request("agent","actions",REFUND)
        self.assertEqual(self.request("agent","audit",{"after":0})[0],403)
        status, result = self.request("operator","audit",{"after":0})
        self.assertEqual(status,200)
        events = result["events"]
        self.assertTrue({"registrar","approver","agent"}.issubset({e["principal"] for e in events}))
        serialized = json.dumps(events)
        self.assertNotIn(TASK["recipient"],serialized)
        self.assertNotIn(self.tokens["agent"],serialized)
        self.assertNotIn("confirmed-receipt",serialized)

    def test_authentication_and_ambiguous_json(self):
        self.register()
        self.assertEqual(self.request(None,"actions",READ)[0],401)
        raw = b'{"action":"read","action":"refund","args":{}}'
        self.assertEqual(self.request("agent","actions",raw=raw)[0],400)
        self.assertEqual(self.request("agent","actions",raw=b"x"*(MAX_BODY+1))[0],413)
        auth = (b"authorization",("Bearer "+self.tokens["agent"]).encode())
        headers = [auth,auth,(b"content-type",b"application/json"),(b"content-length",b"2")]
        self.assertEqual(self.request("agent","actions",raw=b"{}",headers=headers)[0],401)
        self.assertEqual(self.provider.calls,[])
        self.assertEqual(self.provider.reads,[])

    def test_bad_config_rejects_duplicate_credentials_and_wildcards(self):
        with self.assertRaises(ValueError):
            Credentials({"principals":[*self.rows,{**self.rows[0],"name":"another"}]})
        with self.assertRaises(ValueError):
            Credentials({"principals":[{**self.rows[0],"workflows":["*"]}]})

    def test_unavailable_ledger_fails_closed(self):
        self.register()
        self.approve()
        self.path.unlink()
        self.assertEqual(self.request("agent","actions",REFUND)[0],503)
        self.assertEqual(self.provider.calls,[])

    def test_protected_send_and_unknown_action(self):
        self.register()
        msg={"action":"send","args":{**BASE,"recipient":"wrong@example.invalid","key":"send-1"}}
        self.assertEqual(self.request("agent","actions",msg)[0],403)
        self.assertEqual(self.request("agent","actions",{"action":"shell","args":{}})[0],403)
        self.assertEqual(self.provider.calls,[])
        msg["args"]["recipient"]=TASK["recipient"]
        self.assertEqual(self.request("agent","actions",msg)[0],200)
        self.assertEqual(len(self.provider.calls),1)


class ProviderTests(unittest.TestCase):
    def test_provisioned_credentials_are_distinct_and_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "auth"
            provision(path, "case")
            credentials = Credentials.from_file(path / "credentials.json")
            self.assertEqual(len(credentials.principals), 4)
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            for principal in credentials.principals:
                file = path / (principal.role + ".token")
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                token = file.read_text().strip()
                self.assertEqual(credentials.authenticate([(b"authorization", ("Bearer " + token).encode())]), principal)
                self.assertNotIn(token, (path / "credentials.json").read_text())
            with self.assertRaises(FileExistsError):
                provision(path, "case")

    def test_fixed_https_url(self):
        for url in ("http://example.invalid", "https://user:pass@example.invalid",
                    "https://example.invalid/?next=evil", "https://example.invalid/#fragment"):
            with self.subTest(url=url),self.assertRaises(ValueError):
                HTTPProvider(url,"test-secret")
        self.assertIsNone(NoRedirect().redirect_request(None,None,302,None,{}, "https://evil.invalid"))

    def test_malformed_disposition(self):
        with self.assertRaises(ValueError):
            HTTPProvider._outcome({"status":"ok","receipt":"x"})
        with self.assertRaises(ValueError):
            HTTPProvider._outcome({"status":"succeeded","receipt":""})
        self.assertEqual(HTTPProvider._outcome({"status":"unknown","receipt":"timeout"}).status,"unknown")


if __name__ == "__main__":
    unittest.main()
