import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from traceproof.organization_api import create_server
from traceproof.organization_gateway import OrganizationGateway, Principals
from traceproof.organization_policy import Actor, OrganizationPolicy, Rule


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.token = Principals.new_token()
        members = {"agent": ["automation"]}
        policy = OrganizationPolicy("tenant","v1",members,[Rule(
            "github","repository_metadata","org/repo",("automation",))])
        self.calls = []
        self.gateway = OrganizationGateway(Path(tmp.name)/"db",Principals([(self.token,Actor("tenant","agent"))]),
            [policy],{("tenant","github","repository_metadata","org/repo"):lambda:self.calls.append(1)})
        self.gateway.activate("tenant")
        self.server = create_server(self.gateway)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d"%self.server.server_port

    def post(self, path, data, token=None):
        req = urllib.request.Request(self.base+path,
            data=(json.dumps(data) if not isinstance(data,str) else data).encode(),
            headers={"Content-Type":"application/json","Authorization":"Bearer "+(token or self.token)})
        try:
            response = urllib.request.urlopen(req,timeout=5)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status,json.loads(response.read())

    def test_authenticated_operation_and_replay(self):
        proposal={"request_id":"r","provider":"github","action":"repository_metadata","scope":"org/repo"}
        self.assertEqual(self.post("/v1/propose",proposal,token="bad")[0],401)
        self.assertEqual(self.post("/v1/propose",proposal)[1]["code"],"POLICY_ALLOW")
        self.assertEqual(self.post("/v1/execute",{"request_id":"r","actor":"admin"})[0],400)
        self.assertEqual(self.post("/v1/execute",{"request_id":"r"})[1]["code"],"EXECUTED")
        self.assertEqual(self.post("/v1/execute",{"request_id":"r"})[1]["code"],"REQUEST_CLOSED")
        self.assertEqual(self.calls,[1])

    def test_no_admin_route_or_duplicate_json_keys(self):
        self.assertEqual(self.post("/v1/activate",{"tenant":"tenant"})[0],404)
        self.assertEqual(self.post("/v1/execute",'{"request_id":"a","request_id":"b"}')[0],400)
        self.assertFalse(self.calls)

    def test_public_bind_rejected(self):
        with self.assertRaises(ValueError):
            create_server(self.gateway,"0.0.0.0")
