import argparse
import json
from pathlib import Path
from .input import verify_json
from .benchmark import experiment
from .recovery import inventory

def main():
    p = argparse.ArgumentParser(description="TraceProof synthetic agent action benchmark and trace verifier")
    subs = p.add_subparsers(dest="cmd", required=True)
    b = subs.add_parser("benchmark")
    b.add_argument("--seed", type=int, default=2027)
    b.add_argument("--per-kind", type=int, default=20)
    b.add_argument("--out", type=Path)
    v = subs.add_parser("verify")
    v.add_argument("trace", type=Path, help="JSON with trusted task and chronological events")
    v.add_argument("--require-complete", action="store_true",
                   help="Also require authorized refund and send events; not proof of execution")
    status = subs.add_parser("ledger-status", help="Read-only recovery inventory of an existing ledger")
    status.add_argument("database", type=Path)
    status.add_argument("--workflow", help="Restrict report to one registered workflow")
    status.add_argument("--include-succeeded", action="store_true", help="Include cached successes in the page")
    status.add_argument("--limit", type=int, default=100, help="Maximum records per page (1..500)")
    status.add_argument("--after-workflow", help="Workflow from the previous next_cursor")
    status.add_argument("--after-action", choices=("refund", "send"), help="Action from the previous next_cursor")
    a = p.parse_args()
    try:
        if a.cmd == "benchmark":
            report = experiment(a.seed, a.per_kind)
            if a.out:
                a.out.write_text(json.dumps(report, indent=2)+"\n")
            print(json.dumps(report["summary"], indent=2))
            return 0
        if a.cmd == "ledger-status":
            report = inventory(a.database, workflow=a.workflow, include_succeeded=a.include_succeeded,
                               limit=a.limit, after_workflow=a.after_workflow, after_action=a.after_action)
            print(json.dumps(report, indent=2))
            return 0
        result = verify_json(a.trace.read_text(encoding="utf-8"))
        print(json.dumps(result, indent=2))
        complete = result["authorized_refund"] and result["authorized_send"]
        return 0 if result["pass"] and (not a.require_complete or complete) else 1
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"Invalid input: {exc}")
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
