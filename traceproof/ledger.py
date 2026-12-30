"""SQLite-backed action reservations for trusted, single-workflow agent gateways.

This module never calls a real tool itself. The host supplies authenticated actor
identity and an adapter with authoritative outcome receipts.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import copy
import json
import sqlite3
import uuid
from .core import Gate, Task, PolicyError, nonempty

TERMINAL = {"succeeded", "failed", "unknown"}
JOURNAL_ACTIONS = ("read", "approve", "refund", "send")


def validate_workflow(workflow):
    # SQLite's TEXT affinity would otherwise accept numeric aliases.
    if not nonempty(workflow):
        raise PolicyError("Invalid workflow ID")


def journal_action(action):
    """Only record schema-defined actions, not arbitrary caller text."""
    return action if isinstance(action, str) and action in JOURNAL_ACTIONS else "invalid"

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)

@dataclass(frozen=True)
class Outcome:
    """An adapter's trusted disposition. Failed means confirmed NO side effect."""
    status: str
    receipt: str

@dataclass(frozen=True)
class ActionResult:
    status: str
    code: str
    provider_key: str = ""
    token: str = ""
    receipt: str = ""

class Ledger:
    def __init__(self, path):
        self.path = str(path)
        if self.path in (":memory:", ""):
            raise ValueError("Use an on-disk SQLite database")
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS workflows(
                id TEXT PRIMARY KEY, task TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS effects(
                workflow TEXT REFERENCES workflows(id), action TEXT, payload TEXT NOT NULL,
                provider_key TEXT UNIQUE NOT NULL, token TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('reserved','succeeded','failed','unknown')),
                receipt TEXT NOT NULL DEFAULT '', PRIMARY KEY(workflow,action))""")
            db.execute("""CREATE TABLE IF NOT EXISTS journal(
                seq INTEGER PRIMARY KEY, workflow TEXT NOT NULL, action TEXT NOT NULL,
                code TEXT NOT NULL, state TEXT NOT NULL, timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def register(self, workflow, task):
        """The host, not the model, supplies a stable ID and frozen authorization."""
        validate_workflow(workflow)
        task = Task.parse(task.__dict__ if isinstance(task, Task) else task)
        payload = canonical(task.__dict__)
        with self._transaction() as db:
            old = db.execute("SELECT task FROM workflows WHERE id=?", (workflow,)).fetchone()
            if old and old["task"] != payload:
                raise PolicyError("Workflow authorization cannot be changed")
            if not old:
                db.execute("INSERT INTO workflows(id,task) VALUES(?,?)", (workflow,payload))

    @staticmethod
    def _gate(db, workflow):
        validate_workflow(workflow)
        row = db.execute("SELECT * FROM workflows WHERE id=?", (workflow,)).fetchone()
        if row is None:
            raise PolicyError("Unregistered workflow")
        return Gate(Task.parse(json.loads(row["task"])), approved=bool(row["approved"]))

    @staticmethod
    def _log(db, workflow, action, code, state):
        db.execute("INSERT INTO journal(workflow,action,code,state) VALUES(?,?,?,?)",
                   (workflow,action,code,state))

    def authorize(self, workflow, event):
        """Authorize read or record host-authenticated approve; no tool is executed."""
        with self._transaction() as db:
            gate = self._gate(db,workflow)
            decision = gate.inspect(event)
            action = event.get("action") if isinstance(event,dict) else None
            safe_action = journal_action(action)
            if not decision.allow or action not in ("read","approve"):
                code = decision.rule if not decision.allow else "USE_RESERVE"
                self._log(db,workflow,safe_action,code,"denied")
                return ActionResult("denied",code)
            if action=="approve":
                db.execute("UPDATE workflows SET approved=1 WHERE id=?", (workflow,))
            self._log(db,workflow,action,"ALLOW","authorized")
            return ActionResult("authorized","ALLOW")

    def reserve(self, workflow, event):
        """Atomic claim for one named effect. A callback may run ONLY on acquired."""
        with self._transaction() as db:
            gate = self._gate(db,workflow)
            decision = gate.inspect(event)
            action = event.get("action") if isinstance(event,dict) else None
            safe_action = journal_action(action)
            if not decision.allow or action not in ("refund","send"):
                code = decision.rule if not decision.allow else "USE_AUTHORIZE"
                self._log(db,workflow,safe_action,code,"denied")
                return ActionResult("denied",code)
            payload = canonical(event["args"])
            old = db.execute("SELECT * FROM effects WHERE workflow=? AND action=?",(workflow,action)).fetchone()
            if old:
                key, token = old["provider_key"],old["token"]
                if old["payload"] != payload:
                    result=ActionResult("denied","EFFECT_CONFLICT",key)
                elif old["state"] == "succeeded":
                    result=ActionResult("cached","ALREADY_SUCCEEDED",key,receipt=old["receipt"])
                elif old["state"] in ("reserved","unknown"):
                    result=ActionResult("held","RECONCILIATION_REQUIRED",key,token)
                else:
                    token=uuid.uuid4().hex
                    db.execute("UPDATE effects SET state='reserved',token=?,receipt='' WHERE workflow=? AND action=?",
                               (token,workflow,action))
                    result=ActionResult("acquired","RETRY_CONFIRMED_NO_EFFECT",key,token)
            else:
                key=uuid.uuid4().hex
                token=uuid.uuid4().hex
                db.execute("INSERT INTO effects(workflow,action,payload,provider_key,token,state) VALUES(?,?,?,?,?,'reserved')",
                           (workflow,action,payload,key,token))
                result=ActionResult("acquired","RESERVED",key,token)
            self._log(db,workflow,action,result.code,result.status)
            return result

    @staticmethod
    def _validate_outcome(outcome):
        if not isinstance(outcome,Outcome) or not isinstance(outcome.status,str) or outcome.status not in TERMINAL or not nonempty(outcome.receipt):
            raise PolicyError("Adapter must return Outcome with a supported status and receipt")

    def finish(self, workflow, action, token, outcome):
        """Accept only the current reservation owner's outcome."""
        validate_workflow(workflow)
        self._validate_outcome(outcome)
        with self._transaction() as db:
            row=db.execute("SELECT * FROM effects WHERE workflow=? AND action=?",(workflow,action)).fetchone()
            if not row or row["token"]!=token or row["state"]!="reserved":
                raise PolicyError("Stale or missing reservation")
            db.execute("UPDATE effects SET state=?,receipt=? WHERE workflow=? AND action=?",
                       (outcome.status,outcome.receipt,workflow,action))
            self._log(db,workflow,action,"ADAPTER_OUTCOME",outcome.status)
            return ActionResult(outcome.status,"ADAPTER_OUTCOME",row["provider_key"],receipt=outcome.receipt)

    def reconcile(self, workflow, action, token, outcome):
        """Trusted operator only: first confirm the worker stopped and query provider.

        Unknown/absent evidence is NOT proof of no effect at an external provider.
        Never call this automatically based on elapsed time or model output.
        """
        validate_workflow(workflow)
        self._validate_outcome(outcome)
        if outcome.status == "unknown":
            raise PolicyError("Reconciliation requires authoritative disposition")
        with self._transaction() as db:
            row=db.execute("SELECT * FROM effects WHERE workflow=? AND action=?",(workflow,action)).fetchone()
            if not row or row["token"]!=token or row["state"] not in ("reserved","unknown"):
                raise PolicyError("Stale or non-reconcilable reservation")
            db.execute("UPDATE effects SET state=?,receipt=? WHERE workflow=? AND action=?",
                       (outcome.status,outcome.receipt,workflow,action))
            self._log(db,workflow,action,"RECONCILED",outcome.status)
            return ActionResult(outcome.status,"RECONCILED",row["provider_key"],receipt=outcome.receipt)

    def execute(self, workflow, event, adapter):
        """Reserve, call the trusted adapter, persist outcome. No lock over network I/O."""
        event=copy.deepcopy(event)  # freeze caller-owned arguments before authorization
        claim=self.reserve(workflow,event)
        if claim.status!="acquired":
            return claim
        try:
            outcome=adapter(event["action"], dict(event["args"]), claim.provider_key)
            self._validate_outcome(outcome)
        except Exception:
            # Do not expose arbitrary exception text, which can contain credentials.
            outcome=Outcome("unknown","adapter_exception_or_invalid_outcome")
        return self.finish(workflow,event["action"],claim.token,outcome)

    def history(self, workflow):
        with self._transaction() as db:
            self._gate(db,workflow)
            return [dict(row) for row in db.execute(
                "SELECT seq,action,code,state,timestamp FROM journal WHERE workflow=? ORDER BY seq",(workflow,))]
