"""HTTP front for `verify`, so an agent written in any language can have its actions checked.

    python3 -m traceproof.server            # listens on $PORT, or 8080

    GET  /health   {"status": "ok"}
    POST /verify   {"task": {...}, "events": [...]} -> the same result as the command line

A trace that breaks the policy is a successful check, so it returns 200 with "pass": false. Only
input that can't be checked returns 4xx. The server keeps nothing between requests and never logs a
request body. Like the command line, it trusts the task and the actor names it is sent, so only
your own backend should be able to call it.
"""
import json
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .input import verify_json

MAX_BYTES = 1_000_000


class BadRequest(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def check(body):
    """bytes -> result. Raises BadRequest for anything that can't be checked."""
    try:
        return verify_json(body.decode("utf-8"))
    # Deeply nested JSON exhausts the parser's stack; that is the sender's fault, not a crash.
    except (ValueError, RecursionError) as exc:
        raise BadRequest(400, str(exc) or "Invalid input") from None


class Handler(BaseHTTPRequestHandler):
    server_version = f"traceproof/{__version__}"
    sys_version = ""
    timeout = 15  # seconds a client may stall before its thread is freed

    def _send(self, status, payload, **headers):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get_all("Transfer-Encoding") or len(lengths) > 1:
            self.close_connection = True
            raise BadRequest(400, "Unsupported or ambiguous request framing")
        length = lengths[0] if lengths else ""
        if not (length.isascii() and length.isdigit()):
            raise BadRequest(411, "Content-Length is required")
        # Bound the digit count before int() to avoid conversion limits and
        # needless work on huge numbers; leading zeros do not change the size.
        length = length.lstrip("0") or "0"
        if len(length) > len(str(MAX_BYTES)) or int(length) > MAX_BYTES:
            raise BadRequest(413, f"Body is over {MAX_BYTES} bytes")
        size = int(length)
        try:
            body = self.rfile.read(size)
        except TimeoutError:
            self.close_connection = True
            raise BadRequest(408, "Request body timed out") from None
        if len(body) != size:
            raise BadRequest(400, "Body ended early")
        return body

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path == "/verify":
            self._send(405, {"error": "Use POST"}, Allow="POST")
        else:
            self._send(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/verify":
            return self._send(404, {"error": "Not found"})
        try:
            self._send(200, check(self._body()))
        except BadRequest as exc:
            self._send(exc.status, {"error": str(exc)})


def serve(host="0.0.0.0", port=8080):
    return ThreadingHTTPServer((host, port), Handler)


def main():
    server = serve(port=int(os.environ.get("PORT", "8080")))
    # Cloud Run sends SIGTERM before it stops a container. shutdown() waits for the serve loop,
    # which runs in this thread, so it has to be called from another one.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    print(f"traceproof {__version__} listening on {server.server_port}", flush=True)
    with server:
        server.serve_forever()


if __name__ == "__main__":
    main()
