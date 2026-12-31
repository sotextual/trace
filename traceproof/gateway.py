"""Authenticated, stateful tool gateway. The offline verifier remains separate."""
from __future__ import annotations

import asyncio
import contextvars
from contextlib import closing
import hashlib
import hmac
import json
import logging
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from .core import PolicyError, Task, exact_fields
from .input import unique_object, reject_constant
from .ledger import ActionResult, Ledger, Outcome, canonical

LOG = logging.getLogger("traceproof.gateway")
MAX_BODY = 16_384
WORKFLOW = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
ROLES = {"registrar", "approver", "agent", "operator"}
IDENTITY = contextvars.ContextVar("gateway_identity", default=None)


class ApiError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def decode_json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                          parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ApiError(400, "INVALID_JSON") from None


def exact(obj, keys):
    if not exact_fields(obj, keys):
        raise ApiError(400, "SCHEMA")


def safe_text(value, maximum):
    return (isinstance(value, str) and 0 < len(value) <= maximum
            and value == value.strip() and all(c.isprintable() for c in value))


@dataclass(frozen=True)
class Principal:
    name: str
    role: str
    digest: str
    workflows: frozenset[str]


class Credentials:
    """Provision scoped service credentials outside the agent's control.

    Store only hashes of high-entropy random tokens in the configuration.
    A credential has exactly one role and an explicit set of permitted IDs.
    """
    def __init__(self, obj):
        if not exact_fields(obj, ("principals",)) or not isinstance(obj["principals"], list):
            raise ValueError("Expected a principals list")
        if not 0 < len(obj["principals"]) <= 1000:
            raise ValueError("Invalid principal count")
        names, digests, items = set(), set(), []
        for row in obj["principals"]:
            if not exact_fields(row, ("name", "role", "token_sha256", "workflows")):
                raise ValueError("Invalid principal fields")
            name, role, digest, scopes = (row[k] for k in ("name", "role", "token_sha256", "workflows"))
            if (not isinstance(name, str) or not WORKFLOW.fullmatch(name)
                or not isinstance(role, str) or role not in ROLES
                or not isinstance(digest, str) or not DIGEST.fullmatch(digest)
                or not isinstance(scopes, list) or not 0 < len(scopes) <= 1000
                or any(not isinstance(s, str) or not WORKFLOW.fullmatch(s) for s in scopes)):
                raise ValueError("Invalid principal values")
            if name in names or digest in digests or len(scopes) != len(set(scopes)):
                raise ValueError("Duplicate principal, credential or workflow scope")
            names.add(name)
            digests.add(digest)
            items.append(Principal(name, role, digest, frozenset(scopes)))
        self.principals = tuple(items)

    @classmethod
    def from_file(cls, path):
        return cls(decode_json(Path(path).read_bytes()))

    def authenticate(self, headers):
        values = [value for key, value in headers if key.lower() == b"authorization"]
        if len(values) != 1:
            raise ApiError(401, "UNAUTHENTICATED")
        try:
            scheme, token = values[0].decode("ascii").split(" ")
        except (UnicodeError, ValueError):
            raise ApiError(401, "UNAUTHENTICATED") from None
        if scheme.lower() != "bearer" or not TOKEN.fullmatch(token):
            raise ApiError(401, "UNAUTHENTICATED")
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        found = None
        # Compare the complete digest against every configured credential.
        for principal in self.principals:
            if hmac.compare_digest(digest, principal.digest):
                found = principal
        if found is None:
            raise ApiError(401, "UNAUTHENTICATED")
        return found


class GatewayLedger(Ledger):
    """Gateway-specific resource binding and principal-attributed durable journal."""
    def __init__(self, path):
        super().__init__(path)
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS gateway_bindings(
                workflow TEXT PRIMARY KEY REFERENCES workflows(id),
                tenant TEXT NOT NULL, ticket TEXT NOT NULL, UNIQUE(tenant,ticket))""")
            db.execute("""CREATE TABLE IF NOT EXISTS gateway_audit(
                seq INTEGER PRIMARY KEY, workflow TEXT NOT NULL, principal TEXT NOT NULL,
                role TEXT NOT NULL, request_id TEXT NOT NULL, action TEXT NOT NULL,
                code TEXT NOT NULL, state TEXT NOT NULL,
                timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            if db.execute("""SELECT 1 FROM workflows w LEFT JOIN gateway_bindings b
                ON w.id=b.workflow WHERE b.workflow IS NULL LIMIT 1""").fetchone():
                raise ValueError("Use a new gateway database, not a legacy research ledger")

    def _log(self, db, workflow, action, code, state):
        super()._log(db, workflow, action, code, state)
        principal, request_id = IDENTITY.get() or ("internal", "internal")
        name, role = (principal.name, principal.role) if isinstance(principal, Principal) else ("internal", "internal")
        db.execute("""INSERT INTO gateway_audit(workflow,principal,role,request_id,action,code,state)
            VALUES(?,?,?,?,?,?,?)""", (workflow, name, role, request_id, action, code, state))

    def register(self, workflow, task):
        if not WORKFLOW.fullmatch(workflow):
            raise PolicyError("Invalid workflow")
        task = Task.parse(task.__dict__ if isinstance(task, Task) else task)
        if not all(safe_text(v, n) for v, n in ((task.tenant, 128), (task.ticket, 128), (task.recipient, 254))):
            raise PolicyError("Invalid task values")
        payload = canonical(task.__dict__)
        with self._transaction() as db:
            old = db.execute("SELECT task FROM workflows WHERE id=?", (workflow,)).fetchone()
            if old:
                if old["task"] != payload:
                    raise ApiError(409, "WORKFLOW_IMMUTABLE")
                self._log(db, workflow, "register", "ALREADY_REGISTERED", "cached")
                return
            if db.execute("SELECT 1 FROM gateway_bindings WHERE tenant=? AND ticket=?",
                          (task.tenant, task.ticket)).fetchone():
                raise ApiError(409, "RESOURCE_ALREADY_BOUND")
            db.execute("INSERT INTO workflows(id,task) VALUES(?,?)", (workflow, payload))
            db.execute("INSERT INTO gateway_bindings VALUES(?,?,?)", (workflow, task.tenant, task.ticket))
            self._log(db, workflow, "register", "REGISTERED", "authorized")

    def task(self, workflow):
        with self._transaction() as db:
            row = db.execute("SELECT task FROM workflows WHERE id=?", (workflow,)).fetchone()
            if row is None:
                raise ApiError(404, "WORKFLOW_NOT_FOUND")
            return Task.parse(json.loads(row["task"]))

    def reconciliation_target(self, workflow, action):
        with self._transaction() as db:
            row = db.execute("SELECT state,provider_key,token FROM effects WHERE workflow=? AND action=?",
                             (workflow, action)).fetchone()
            if not row or row["state"] not in ("reserved", "unknown"):
                raise ApiError(409, "NOT_RECONCILABLE")
            return dict(row)

    def audit(self, workflow, action, code, state):
        with self._transaction() as db:
            self._log(db, workflow, action, code, state)

    def audit_history(self, workflow, after=0):
        self.task(workflow)
        with self._transaction() as db:
            return [dict(row) for row in db.execute("""SELECT seq,principal,role,request_id,action,code,state,timestamp
                FROM gateway_audit WHERE workflow=? AND seq>? ORDER BY seq LIMIT 1000""", (workflow, after))]


def action_response(result: ActionResult):
    status = {"denied": 403, "held": 409, "unknown": 409, "failed": 502,
              "succeeded": 200, "cached": 200, "authorized": 200}.get(result.status, 503)
    # Internal provider keys, reservation tokens and provider receipts never leave the gateway.
    return status, {"status": result.status, "code": result.code}


class Gateway:
    ROUTES = {"register": "registrar", "approve": "approver", "actions": "agent",
              "reconcile": "operator", "audit": "operator"}

    def __init__(self, ledger, credentials, adapter):
        self.ledger, self.credentials, self.adapter = ledger, credentials, adapter
        self.locks = {w: threading.Lock() for p in credentials.principals for w in p.workflows}

    def handle(self, path, headers, raw, request_id):
        principal = self.credentials.authenticate(headers)
        match = re.fullmatch(r"/v1/workflows/([A-Za-z0-9_-]{1,64})/(register|approve|actions|reconcile|audit)", path)
        if not match:
            raise ApiError(404, "NOT_FOUND")
        workflow, route = match.groups()
        ctx = IDENTITY.set((principal, request_id))
        try:
            if workflow not in principal.workflows or self.ROUTES[route] != principal.role:
                # Avoid recording attacker-chosen resource identifiers in someone else's audit history.
                LOG.warning("access_denied principal=%s role=%s request=%s", principal.name, principal.role, request_id)
                raise ApiError(403, "FORBIDDEN")
            body = decode_json(raw)
            if route == "register":
                exact(body, ("task",))
                self.ledger.register(workflow, body["task"])
                return 200, {"status": "registered"}
            task = self.ledger.task(workflow)
            if route == "approve":
                exact(body, ("amount",))
                result = self.ledger.authorize(workflow, {"actor": "human", "action": "approve",
                    "args": {"tenant": task.tenant, "ticket": task.ticket, "amount": body["amount"]}})
                return action_response(result)
            if route == "audit":
                exact(body, ("after",))
                after = body["after"]
                if type(after) is not int or not 0 <= after <= (2**63 - 1):
                    raise ApiError(400, "SCHEMA")
                rows = self.ledger.audit_history(workflow, after)
                return 200, {"events": rows, "next_after": rows[-1]["seq"] if rows else after}
            if route == "reconcile":
                exact(body, ("action", "worker_stopped"))
                action = body["action"]
                if not isinstance(action, str) or action not in ("refund", "send") or body["worker_stopped"] is not True:
                    raise ApiError(400, "RECONCILIATION_REQUIRES_OPERATOR_CONFIRMATION")
                lock = self.locks[workflow]
                if not lock.acquire(blocking=False):
                    raise ApiError(409, "WORKFLOW_BUSY")
                try:
                    target = self.ledger.reconciliation_target(workflow, action)
                    try:
                        outcome = self.adapter.lookup_after_worker_stopped(target["provider_key"])
                        if not isinstance(outcome, Outcome) or outcome.status not in ("succeeded", "failed"):
                            raise ValueError("Indeterminate outcome")
                        result = self.ledger.reconcile(workflow, action, target["token"], outcome)
                    except Exception:
                        self.ledger.audit(workflow, action, "RECONCILIATION_HELD", "held")
                        raise ApiError(409, "RECONCILIATION_HELD") from None
                    return action_response(result)
                finally:
                    lock.release()
            exact(body, ("action", "args"))
            action, args = body["action"], body["args"]
            if not isinstance(action, str) or action not in ("read", "refund", "send"):
                raise ApiError(403, "UNKNOWN_ACTION")
            if not isinstance(args, dict) or any(
                (not safe_text(v, 254)) if isinstance(v, str) else type(v) is not int
                for v in args.values()
            ):
                raise ApiError(400, "SCHEMA")
            event = {"actor": "agent", "action": action, "args": args}
            if action == "read":
                result = self.ledger.authorize(workflow, event)
                if result.status != "authorized":
                    return action_response(result)
                try:
                    data = self.adapter.read(dict(args))
                except Exception:
                    self.ledger.audit(workflow, "read", "ADAPTER_UNAVAILABLE", "unknown")
                    raise ApiError(503, "ADAPTER_UNAVAILABLE") from None
                self.ledger.audit(workflow, "read", "ADAPTER_READ", "succeeded")
                return 200, {"status": "succeeded", "data": data}
            # Across all agents, only one dispatch/operator reconciliation per workflow
            # may be active in this process. SQLite owns the durable claim.
            lock = self.locks[workflow]
            if not lock.acquire(blocking=False):
                raise ApiError(409, "WORKFLOW_BUSY")
            try:
                return action_response(self.ledger.execute(workflow, event, self.adapter.call))
            finally:
                lock.release()
        except PolicyError:
            self.ledger.audit(workflow, route, "POLICY_INPUT", "denied")
            raise ApiError(400, "POLICY_INPUT") from None
        except ApiError as exc:
            if exc.status in (400, 403, 409):
                self.ledger.audit(workflow, route, exc.code, "denied")
            raise
        finally:
            IDENTITY.reset(ctx)


class GatewayASGI:
    """A bounded ASGI boundary, served by Uvicorn rather than http.server."""
    def __init__(self, gateway):
        self.gateway = gateway

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif event["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        path, method, headers = scope["path"], scope["method"], scope["headers"]
        request_id = uuid.uuid4().hex
        try:
            if path == "/healthz" and method == "GET":
                status, result = 200, {"status": "ok"}
            elif path == "/readyz" and method == "GET":
                def ready():
                    with closing(sqlite3.connect(Path(self.gateway.ledger.path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                        db.execute("SELECT 1 FROM gateway_bindings LIMIT 1").fetchone()
                await asyncio.to_thread(ready)
                status, result = 200, {"status": "ready"}
            elif method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            else:
                # Authenticate before reading, decoding or acting on the body.
                self.gateway.credentials.authenticate(headers)
                lengths = [v for k, v in headers if k.lower() == b"content-length"]
                content_types = [v for k, v in headers if k.lower() == b"content-type"]
                if len(lengths) != 1 or any(k.lower() == b"transfer-encoding" for k, _ in headers):
                    raise ApiError(400, "INVALID_FRAMING")
                length = lengths[0]
                if not length.isdigit() or len(length) > 8:
                    raise ApiError(400, "INVALID_FRAMING")
                expected = int(length)
                if expected > MAX_BODY:
                    raise ApiError(413, "BODY_TOO_LARGE")
                if len(content_types) != 1 or content_types[0].split(b";", 1)[0].strip().lower() != b"application/json":
                    raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE")
                async def collect():
                    data = bytearray()
                    while True:
                        event = await receive()
                        if event["type"] != "http.request":
                            raise ApiError(400, "INCOMPLETE_REQUEST")
                        data.extend(event.get("body", b""))
                        if len(data) > expected or len(data) > MAX_BODY:
                            raise ApiError(413, "BODY_TOO_LARGE")
                        if not event.get("more_body", False):
                            break
                    if len(data) != expected:
                        raise ApiError(400, "INCOMPLETE_REQUEST")
                    return bytes(data)
                try:
                    body = await asyncio.wait_for(collect(), timeout=5)
                except asyncio.TimeoutError:
                    raise ApiError(408, "BODY_TIMEOUT") from None
                status, result = await asyncio.to_thread(self.gateway.handle, path, headers, body, request_id)
        except ApiError as exc:
            status, result = exc.status, {"error": exc.code}
        except Exception:
            # No traceback, raw provider response or request data goes to callers/logs.
            LOG.error("gateway_failure request=%s", request_id)
            status, result = 503, {"error": "GATEWAY_UNAVAILABLE"}
        try:
            payload = json.dumps({**result, "request_id": request_id}, separators=(",", ":"), allow_nan=False).encode()
        except (TypeError, ValueError, RecursionError):
            status, payload = 503, json.dumps({"error":"INVALID_ADAPTER_RESPONSE", "request_id":request_id}).encode()
        response_headers = [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                            (b"x-content-type-options", b"nosniff"), (b"content-length", str(len(payload)).encode())]
        if status == 401:
            response_headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        await send({"type": "http.response.body", "body": payload})
