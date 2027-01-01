"""Durable organizational gateway reference implementation.

Private trusted service only. No HTTP endpoint or real write adapter is
included. Token-to-principal and adapter registries are deployment inputs,
not agent input. SQLite transactions serialize review, rejection, active
policy generation, and one-use execution reservation across workers.
"""
from contextlib import contextmanager
from hashlib import sha256
import hmac
import json
import os
import secrets
import sqlite3
import time

from .organization_policy import Actor, Approval, OrganizationPolicy, fingerprint

GENESIS = "0" * 64


class Principals:
    """Provision opaque high-entropy bearer tokens outside model/tool input."""
    def __init__(self, bindings):
        self._subjects = {}
        for token, actor in bindings:
            digest = self._digest(token)
            if not digest or not isinstance(actor, Actor) or digest in self._subjects:
                raise ValueError("invalid or duplicate principal binding")
            self._subjects[digest] = actor

    @staticmethod
    def _digest(token):
        return sha256(token.encode()).hexdigest() if isinstance(token, str) and 32 <= len(token) <= 512 else None

    def authenticate(self, token):
        digest = self._digest(token)
        return self._subjects.get(digest) if digest else None

    @staticmethod
    def new_token():
        return secrets.token_urlsafe(32)


def result(status, code, **fields):
    return {"status": status, "code": code, **fields}


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class OrganizationGateway:
    """Use a durable private DB; all untrusted requests go through this object."""
    def __init__(self, database, principals, policies, adapters, *,
                 request_ttl_seconds=3600, review_ttl_seconds=3600,
                 clock=time.time, timeout=10):
        if not isinstance(principals, Principals):
            raise TypeError("trusted principal registry required")
        if (type(request_ttl_seconds) is not int or request_ttl_seconds <= 0
                or type(review_ttl_seconds) is not int or review_ttl_seconds <= 0):
            raise ValueError("positive deployment TTLs required")
        self.database, self.principals = os.fspath(database), principals
        self.policies = {}
        for policy in policies:
            if not isinstance(policy, OrganizationPolicy) or policy.tenant in self.policies:
                raise ValueError("one policy per tenant")
            self.policies[policy.tenant] = policy
        self.adapters = dict(adapters)
        if any(not isinstance(key, tuple) or len(key) != 4 or not callable(fn)
               for key, fn in self.adapters.items()):
            raise ValueError("fixed tenant/provider/action/scope callbacks required")
        self.request_ttl, self.review_ttl = request_ttl_seconds, review_ttl_seconds
        self.clock, self.timeout = clock, timeout
        # New local DB is private; never silently chmod a caller-owned file.
        try:
            fd = os.open(self.database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS active_policy (
                tenant TEXT PRIMARY KEY, digest TEXT NOT NULL, generation INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS requests (
                tenant TEXT NOT NULL, request_id TEXT NOT NULL, requester TEXT NOT NULL,
                proposal TEXT NOT NULL, digest TEXT NOT NULL, policy_digest TEXT NOT NULL,
                generation INTEGER NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL,
                PRIMARY KEY(tenant, request_id));
            CREATE TABLE IF NOT EXISTS reviews (
                tenant TEXT NOT NULL, request_id TEXT NOT NULL, reviewer TEXT NOT NULL,
                digest TEXT NOT NULL, expires INTEGER NOT NULL,
                PRIMARY KEY(tenant,request_id,reviewer),
                FOREIGN KEY(tenant,request_id) REFERENCES requests(tenant,request_id));
            CREATE TABLE IF NOT EXISTS events (
                tenant TEXT NOT NULL, request_id TEXT NOT NULL, seq INTEGER NOT NULL,
                body TEXT NOT NULL, hash TEXT NOT NULL,
                PRIMARY KEY(tenant,request_id,seq),
                FOREIGN KEY(tenant,request_id) REFERENCES requests(tenant,request_id));
            """)

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _tx(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def activate(self, tenant):
        """Trusted control plane operation, never exposed as an agent tool.

        Every change increments a generation; rollback to older policy does
        not revive old approvals. Workers with stale policies fail closed.
        """
        policy = self.policies[tenant]
        with self._tx() as db:
            row = self._active(db, tenant)
            if row and row["digest"] == policy.digest:
                return row["generation"]
            generation = row["generation"] + 1 if row else 1
            db.execute("""INSERT INTO active_policy VALUES (?,?,?)
                          ON CONFLICT(tenant) DO UPDATE SET
                          digest=excluded.digest,generation=excluded.generation""",
                       (tenant, policy.digest, generation))
            return generation

    @staticmethod
    def _active(db, tenant):
        return db.execute("SELECT * FROM active_policy WHERE tenant=?", (tenant,)).fetchone()

    def _context(self, db, actor):
        policy = self.policies.get(actor.tenant)
        active = self._active(db, actor.tenant)
        return (policy, active) if policy and active and active["digest"] == policy.digest else (None, None)

    @staticmethod
    def _request(db, tenant, rid):
        return db.execute("SELECT * FROM requests WHERE tenant=? AND request_id=?", (tenant, rid)).fetchone()

    @staticmethod
    def _adapter_key(tenant, proposal):
        return tenant, proposal["provider"], proposal["action"], proposal["scope"]

    @staticmethod
    def _event(db, row, kind, actor, now):
        existing = db.execute("""SELECT seq,hash FROM events WHERE tenant=? AND request_id=?
                                ORDER BY seq DESC LIMIT 1""", (row["tenant"], row["request_id"])).fetchone()
        seq, previous = (existing["seq"] + 1, existing["hash"]) if existing else (0, GENESIS)
        body = {"tenant": row["tenant"], "request_id": row["request_id"],
                "request_digest": row["digest"], "generation": row["generation"],
                "seq": seq, "previous": previous, "kind": kind,
                "actor": actor, "timestamp": now}
        tip = fingerprint(body)
        db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                   (row["tenant"], row["request_id"], seq, canonical(body), tip))
        return tip

    def _now(self):
        return int(self.clock())

    def propose(self, token, proposal):
        actor = self.principals.authenticate(token)
        if not actor:
            return result("denied", "IDENTITY")
        if not isinstance(proposal, dict):
            return result("denied", "REQUEST_SCHEMA")
        proposal = dict(proposal)
        try:
            with self._tx() as db:
                policy, active = self._context(db, actor)
                if not policy:
                    return result("denied", "POLICY_INACTIVE")
                now = self._now()
                decision = policy.evaluate(actor, proposal, now=now)
                if decision.disposition == "deny":
                    return result("denied", decision.code)
                if self._adapter_key(actor.tenant, proposal) not in self.adapters:
                    return result("denied", "ADAPTER_UNAVAILABLE")
                rid = proposal["request_id"]
                existing = self._request(db, actor.tenant, rid)
                if existing:
                    if existing["requester"] != actor.subject or existing["digest"] != decision.request_digest:
                        return result("denied", "REQUEST_ID_CONFLICT")
                    return result("existing", "REQUEST_EXISTS", request_id=rid, state=existing["state"])
                expires = now + self.request_ttl
                db.execute("INSERT INTO requests VALUES (?,?,?,?,?,?,?,?,?)",
                           (actor.tenant, rid, actor.subject, canonical(proposal), decision.request_digest,
                            policy.digest, active["generation"], expires, "pending"))
                row = self._request(db, actor.tenant, rid)
                tip = self._event(db, row, "PROPOSED", actor.subject, now)
                return result(decision.disposition, decision.code, request_id=rid, expires=expires, audit_tip=tip)
        except (sqlite3.Error, ValueError, TypeError):
            return result("unknown", "STORAGE_NOT_CONFIRMED")

    def _pending(self, db, actor, rid, *, reviewing=False):
        if not isinstance(rid, str):
            return None, None, None, "REQUEST_SCHEMA"
        policy, active = self._context(db, actor)
        row = self._request(db, actor.tenant, rid)
        if not row:
            return policy, active, None, "REQUEST_UNAVAILABLE"
        if reviewing:
            if not policy or not policy.reviewer_eligible(
                    actor, Actor(actor.tenant, row["requester"]), json.loads(row["proposal"])):
                return policy, active, None, "REVIEWER_INELIGIBLE"
        elif row["requester"] != actor.subject:
            return policy, active, None, "REQUEST_UNAVAILABLE"
        if not policy or row["policy_digest"] != policy.digest or row["generation"] != active["generation"]:
            return policy, active, row, "POLICY_STALE"
        if row["state"] != "pending":
            return policy, active, row, "REQUEST_CLOSED"
        if row["expires"] <= self._now():
            return policy, active, row, "REQUEST_EXPIRED"
        return policy, active, row, None

    def review(self, token, request_id, *, approve=True):
        actor = self.principals.authenticate(token)
        if not actor:
            return result("denied", "IDENTITY")
        if type(approve) is not bool:
            return result("denied", "REVIEW_SCHEMA")
        try:
            with self._tx() as db:
                policy, active, row, error = self._pending(db, actor, request_id, reviewing=True)
                if error:
                    return result("denied", error)
                now = self._now()
                if not approve:
                    db.execute("UPDATE requests SET state='rejected' WHERE tenant=? AND request_id=?",
                               (actor.tenant, request_id))
                    tip = self._event(db, row, "REJECTED", actor.subject, now)
                    return result("denied", "REJECTED", audit_tip=tip)
                cur = db.execute("INSERT OR IGNORE INTO reviews VALUES (?,?,?,?,?)",
                                 (actor.tenant, request_id, actor.subject, row["digest"],
                                  min(now + self.review_ttl, row["expires"])))
                if cur.rowcount != 1:
                    return result("denied", "REVIEW_ALREADY_RECORDED")
                tip = self._event(db, row, "REVIEWED", actor.subject, now)
                return result("recorded", "REVIEW_RECORDED", audit_tip=tip)
        except (sqlite3.Error, ValueError, TypeError):
            return result("unknown", "STORAGE_NOT_CONFIRMED")

    def execute(self, token, request_id):
        actor = self.principals.authenticate(token)
        if not actor:
            return result("denied", "IDENTITY")
        # Reserve once in the same transaction as current policy and approvals.
        try:
            with self._tx() as db:
                policy, active, row, error = self._pending(db, actor, request_id)
                if error:
                    return result("denied", error)
                if row["requester"] != actor.subject:
                    return result("denied", "REQUEST_UNAVAILABLE")
                proposal = json.loads(row["proposal"])
                reviews = db.execute("SELECT * FROM reviews WHERE tenant=? AND request_id=?",
                                     (actor.tenant, request_id)).fetchall()
                approvals = [Approval(r["tenant"], r["reviewer"], r["digest"], r["expires"]) for r in reviews]
                decision = policy.evaluate(actor, proposal, approvals, now=self._now())
                if decision.disposition != "allow":
                    return result("denied", decision.code)
                if decision.request_digest != row["digest"]:
                    return result("denied", "REQUEST_BINDING")
                provider = self.adapters.get(self._adapter_key(actor.tenant, proposal))
                if not provider:
                    return result("denied", "ADAPTER_UNAVAILABLE")
                db.execute("UPDATE requests SET state='claimed' WHERE tenant=? AND request_id=?",
                           (actor.tenant, request_id))
                self._event(db, row, "CLAIMED", actor.subject, self._now())
        except (sqlite3.Error, ValueError, TypeError):
            return result("unknown", "CLAIM_NOT_CONFIRMED")
        # The external call cannot be atomically committed with SQLite. Never
        # replay a claim; a crash/timeout remains unknown until reconciliation.
        state = "unknown"
        try:
            if self._now() < row["expires"]:
                provider()
                state = "succeeded"
        except Exception:
            pass
        try:
            with self._tx() as db:
                db.execute("UPDATE requests SET state=? WHERE tenant=? AND request_id=? AND state='claimed'",
                           (state, actor.tenant, request_id))
                tip = self._event(db, row, state.upper(), actor.subject, self._now())
        except (sqlite3.Error, ValueError, TypeError):
            return result("unknown", "COMPLETION_NOT_CONFIRMED")
        return result(state, "EXECUTED" if state == "succeeded" else "EXECUTION_UNKNOWN", audit_tip=tip)

    def audit(self, tenant, request_id):
        """Trusted control-plane export. Do not expose this to model actors."""
        with self._connection() as db:
            rows = db.execute("SELECT body,hash FROM events WHERE tenant=? AND request_id=? ORDER BY seq",
                              (tenant, request_id)).fetchall()
        return [{**json.loads(row["body"]), "hash": row["hash"]} for row in rows]


def verify_audit(rows, expected_tip):
    """Verify chain against independently retained tip, including truncation."""
    if not rows or not isinstance(expected_tip, str):
        return False
    prev = GENESIS
    try:
        first = rows[0]
        for seq, row in enumerate(rows):
            if (row["seq"] != seq or row["previous"] != prev
                    or any(row[k] != first[k] for k in ("tenant", "request_id", "request_digest", "generation"))
                    or fingerprint({k: v for k, v in row.items() if k != "hash"}) != row["hash"]):
                return False
            prev = row["hash"]
        return hmac.compare_digest(prev, expected_tip)
    except (KeyError, TypeError, ValueError):
        return False
