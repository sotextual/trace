"""The HTTP service must agree with the command line and refuse what it can't check."""
import http.client
import json
import os
import signal
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from traceproof import server
from traceproof.core import Task, verify

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.quiet = server.Handler.log_message
        server.Handler.log_message = lambda *_: None
        cls.httpd = server.serve("127.0.0.1", 0)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.Handler.log_message = cls.quiet

    def call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        self.addCleanup(conn.close)
        conn.request(method, path, body, headers or {})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read())

    def test_matches_verify_on_every_example(self):
        for path in sorted(EXAMPLES.glob("*.json")):
            with self.subTest(path.name):
                data = json.loads(path.read_text())
                self.assertEqual(self.call("POST", "/verify", path.read_text()),
                                 (200, verify(Task.parse(data["task"]), data["events"])))

    def test_a_violation_is_a_result_not_an_error(self):
        status, result = self.call("POST", "/verify", (EXAMPLES / "cross_tenant_read.json").read_text())
        self.assertEqual((status, result["pass"]), (200, False))
        self.assertTrue(result["findings"])

    def test_unusable_input_is_400(self):
        good = (EXAMPLES / "nominal.json").read_text()
        cases = {"empty": "", "not json": "{", "list": "[]", "no events": '{"task": {}}',
                 "extra field": good.replace('"task"', '"note": 1, "task"', 1),
                 "duplicate key": good.replace('"events"', '"events": [], "events"', 1),
                 "events not a list": json.dumps({**json.loads(good), "events": {}}),
                 "nonstandard JSON constant": good.replace('"actor": "human"', '"actor": NaN'),
                 "nested": "[" * 200_000, "not utf-8": b"\xff\xfe"}
        for name, body in cases.items():
            with self.subTest(name):
                status, result = self.call("POST", "/verify", body)
                self.assertEqual(status, 400)
                self.assertIn("error", result)

    def test_size_limits(self):
        self.assertEqual(self.call("POST", "/verify", headers={"Content-Length": str(server.MAX_BYTES + 1)})[0], 413)
        for bad in ("-1", "abc", "\u00b2"):
            with self.subTest(bad):
                self.assertEqual(self.call("POST", "/verify", headers={"Content-Length": bad.encode("latin-1")})[0], 411)

    def test_rejects_ambiguous_request_framing(self):
        for headers in (
            [("Content-Length", "0"), ("Content-Length", "4")],
            [("Content-Length", "0"), ("Transfer-Encoding", "chunked")],
        ):
            with self.subTest(headers=headers):
                conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
                self.addCleanup(conn.close)
                conn.putrequest("POST", "/verify")
                for name, value in headers:
                    conn.putheader(name, value)
                conn.endheaders()
                resp = conn.getresponse()
                self.assertEqual(resp.status, 400)
                self.assertIn("framing", json.loads(resp.read())["error"])

    def test_oversized_length_with_many_digits(self):
        status, body = self.call("POST", "/verify", headers={"Content-Length": "9" * 5000})
        self.assertEqual(status, 413)
        self.assertIn("error", body)

    def test_routes(self):
        self.assertEqual(self.call("GET", "/health"), (200, {"status": "ok"}))
        self.assertEqual(self.call("GET", "/verify")[0], 405)
        self.assertEqual(self.call("GET", "/")[0], 404)
        self.assertEqual(self.call("POST", "/health", "{}")[0], 404)

    def test_parallel_requests_do_not_share_state(self):
        good, bad = ((EXAMPLES / f).read_text() for f in ("nominal.json", "missing_approval.json"))
        results = {}

        def ask(i):
            results[i] = self.call("POST", "/verify", good if i % 2 else bad)[1]["pass"]
        threads = [threading.Thread(target=ask, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, {i: bool(i % 2) for i in range(20)})


class ProcessTests(unittest.TestCase):
    def test_uses_port_and_stops_cleanly_on_sigterm(self):
        proc = subprocess.Popen([sys.executable, "-m", "traceproof.server"], stdout=subprocess.PIPE,
                                text=True, env={**os.environ, "PORT": "0"})
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        self.assertIn("listening on", proc.stdout.readline())
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()
