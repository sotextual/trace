"""Read-only operational inventory of durable tool-call reservations.

This module is for the trusted gateway operator, never the proposing model.
It classifies persisted state without calling a provider, acquiring a
reservation, issuing a reconciliation, or authorizing a retry.
"""
from contextlib import closing
from pathlib import Path
import sqlite3

from .core import PolicyError
from .ledger import validate_workflow

EFFECT_ACTIONS = ("refund", "send")
NEXT_STEPS = {
    "reserved": "await_worker_or_reconcile",
    "unknown": "reconcile_before_retry",
    "failed": "retry_with_original_request",
    "succeeded": "reuse_cached_result",
}


def inventory(path, *, workflow=None, include_succeeded=False, limit=100,
              after_workflow=None, after_action=None):
    """Return a consistent, bounded page of persisted effect state.

    Counts describe the complete selected workflow scope. Records are ordered
    by (workflow, action); pass the returned next_cursor on the next call.
    Each call is a fresh SQLite snapshot: state can change between pages.
    The result omits task descriptions, event arguments, reservation tokens,
    provider keys and receipts. Workflow IDs themselves are visible.
    """
    if type(limit) is not int or not 1 <= limit <= 500:
        raise PolicyError("Inventory limit must be 1..500")
    if type(include_succeeded) is not bool:
        raise PolicyError("include_succeeded must be boolean")
    if workflow is not None:
        validate_workflow(workflow)
    if (after_workflow is None) != (after_action is None):
        raise PolicyError("Both cursor fields are required")
    if after_workflow is not None:
        validate_workflow(after_workflow)
        if after_action not in EFFECT_ACTIONS:
            raise PolicyError("Invalid cursor action")
        if workflow is not None and after_workflow != workflow:
            raise PolicyError("Cursor is outside the requested workflow")

    scope = [] if workflow is None else ["workflow=?"]
    params = [] if workflow is None else [workflow]
    scope_sql = " WHERE " + " AND ".join(scope) if scope else ""
    # URI mode=ro is essential here: SQLite must not create a missing DB,
    # initialize its ledger tables, or mutate live reservation state.
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if workflow is None:
                workflow_count = db.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
            else:
                workflow_count = db.execute(
                    "SELECT COUNT(*) FROM workflows WHERE id=?", (workflow,)
                ).fetchone()[0]
                if not workflow_count:
                    raise PolicyError("Unregistered workflow")
            counts = dict.fromkeys(NEXT_STEPS, 0)
            for row in db.execute(
                    "SELECT state, COUNT(*) FROM effects" + scope_sql + " GROUP BY state", params):
                if row["state"] not in counts:
                    raise PolicyError("Ledger contains an unsupported effect state")
                counts[row["state"]] = row[1]

            conditions, query_params = list(scope), list(params)
            if not include_succeeded:
                conditions.append("state!='succeeded'")
            if after_workflow is not None:
                conditions.append("(workflow > ? OR (workflow = ? AND action > ?))")
                query_params.extend((after_workflow, after_workflow, after_action))
            where = " WHERE " + " AND ".join(conditions) if conditions else ""
            # Fetch only one extra row to detect another page.
            rows = db.execute(
                "SELECT workflow, action, state FROM effects" + where
                + " ORDER BY workflow, action LIMIT ?", [*query_params, limit + 1]
            ).fetchall()
            page = []
            for row in rows[:limit]:
                if row["action"] not in EFFECT_ACTIONS:
                    raise PolicyError("Ledger contains an unsupported effect action")
                validate_workflow(row["workflow"])
                page.append({"workflow": row["workflow"], "action": row["action"],
                             "state": row["state"], "next_step": NEXT_STEPS[row["state"]]})
    except sqlite3.Error as exc:
        raise PolicyError("Cannot inspect ledger database (missing, inaccessible, or incompatible)") from exc

    cursor = None
    if len(rows) > limit:
        cursor = {"workflow": page[-1]["workflow"], "action": page[-1]["action"]}
    return {
        "schema_version": 1,
        "scope": {"workflow": workflow, "include_succeeded": include_succeeded},
        "summary": {
            "workflows": workflow_count,
            "effects": sum(counts.values()),
            "by_state": counts,
            "requires_attention": counts["reserved"] + counts["unknown"],
            "confirmed_no_effect": counts["failed"],
        },
        "records": page,
        "next_cursor": cursor,
    }
