"""Fixed, server-configured adapter protocol for trusted HTTPS providers."""
import json
import ssl
import uuid
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler

from .gateway import decode_json, safe_text
from .ledger import Outcome, TERMINAL

MAX_RESPONSE = 65_536


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HTTPProvider:
    def __init__(self, base_url, token, timeout=10):
        u = urlsplit(base_url)
        if (u.scheme != "https" or not u.hostname or u.username is not None or u.password is not None
            or u.query or u.fragment or any(not c.isprintable() or c.isspace() for c in base_url)):
            raise ValueError("Provider URL must be a fixed HTTPS base without credentials, query or fragment")
        if not safe_text(token, 512) or not token.isascii():
            raise ValueError("Provider token is required")
        self.base_url, self.token, self.timeout = base_url.rstrip("/"), token, timeout
        # Do not accept ambient proxies or follow redirects with the provider credential.
        self.opener = build_opener(ProxyHandler({}), NoRedirect(),
                                   HTTPSHandler(context=ssl.create_default_context()))

    def _post(self, route, body):
        req = Request(self.base_url + route, method="POST",
                      data=json.dumps(body, allow_nan=False, separators=(",", ":")).encode(),
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token})
        with self.opener.open(req, timeout=self.timeout) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                raise ValueError("Untrusted provider response")
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ValueError("Provider response too large")
        return decode_json(raw)

    @staticmethod
    def _outcome(body, *, read=False):
        keys = {"status", "receipt", "data"} if read else {"status", "receipt"}
        if (not isinstance(body, dict) or set(body) != keys
            or not isinstance(body["status"], str) or body["status"] not in TERMINAL
            or not safe_text(body["receipt"], 256)):
            raise ValueError("Invalid provider disposition")
        return Outcome(body["status"], body["receipt"])

    def call(self, action, args, provider_key):
        # Transport/protocol failures are exceptions, not proof of no side effect.
        return self._outcome(self._post("/execute", {"action": action, "args": args,
                                                    "idempotency_key": provider_key}))

    def read(self, args):
        body = self._post("/execute", {"action": "read", "args": args,
                                       "idempotency_key": uuid.uuid4().hex})
        if self._outcome(body, read=True).status != "succeeded":
            raise ValueError("Read unsuccessful")
        return body["data"]

    def lookup_after_worker_stopped(self, provider_key):
        return self._outcome(self._post("/lookup", {"idempotency_key": provider_key}))
