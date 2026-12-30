import argparse
import json
from pathlib import Path
from .input import verify_json
from .benchmark import experiment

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
    a = p.parse_args()
    try:
        if a.cmd == "benchmark":
            report = experiment(a.seed, a.per_kind)
            if a.out:
                a.out.write_text(json.dumps(report, indent=2)+"\n")
            print(json.dumps(report["summary"], indent=2))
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
