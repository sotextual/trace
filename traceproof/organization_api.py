"""Loopback-only HTTP interface for the organizational broker reference.

Use a private TLS reverse proxy/workload identity integration before remote
use. Tokens are bearer credentials; do not expose this service publicly.
Administrative policy activation and audit export are not HTTP routes.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 16384


def create_server(gateway, host="127.0.0.1", port=0):
    if host != "127.0.0.1":
        raise ValueError("reference API is loopback-only")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            # No raw request paths, headers, or body in access logs.
            pass

        def _reply(self, status, response):
            body = json.dumps(response, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self._reply(200, {"status": "ok"})
            else:
                self._reply(404, {"status": "denied", "code": "ROUTE"})

        def do_POST(self):
            if self.path not in ("/v1/propose", "/v1/review", "/v1/execute"):
                return self._reply(404, {"status": "denied", "code": "ROUTE"})
            headers = self.headers.get_all("Authorization", [])
            if len(headers) != 1 or not headers[0].startswith("Bearer "):
                return self._reply(401, {"status": "denied", "code": "IDENTITY"})
            token = headers[0][7:]
            if not gateway.principals.authenticate(token):
                return self._reply(401, {"status": "denied", "code": "IDENTITY"})
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if (len(lengths) != 1 or not lengths[0].isdigit()
                        or self.headers.get("Transfer-Encoding")
                        or not 0 < int(lengths[0]) <= MAX_BODY):
                    return self._reply(400, {"status": "denied", "code": "BODY_SIZE"})
                if self.headers.get_content_type() != "application/json":
                    return self._reply(415, {"status": "denied", "code": "CONTENT_TYPE"})
                def unique(pairs):
                    value = {}
                    for k, v in pairs:
                        if k in value:
                            raise ValueError("duplicate JSON key")
                        value[k] = v
                    return value
                data = json.loads(self.rfile.read(int(lengths[0])), object_pairs_hook=unique)
                if not isinstance(data, dict):
                    raise ValueError("object required")
                if self.path == "/v1/propose":
                    response = gateway.propose(token, data)
                elif self.path == "/v1/review" and set(data) == {"request_id", "approve"}:
                    response = gateway.review(token, data["request_id"], approve=data["approve"])
                elif self.path == "/v1/execute" and set(data) == {"request_id"}:
                    response = gateway.execute(token, data["request_id"])
                else:
                    return self._reply(400, {"status": "denied", "code": "REQUEST_SCHEMA"})
            except (ValueError, TypeError, RecursionError, UnicodeError):
                return self._reply(400, {"status": "denied", "code": "REQUEST_SCHEMA"})
            status = {"denied": 403, "unknown": 503}.get(response["status"], 200)
            self._reply(status, response)

    return ThreadingHTTPServer((host, port), Handler)
