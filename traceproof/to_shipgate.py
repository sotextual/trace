"""Write the held-out tau-bench runs as a Shipgate suite plus recorded answers per agent.

    python3 -m traceproof.to_shipgate tau-bench out/
    shipgate run out/suite.json --prompt out/policy.txt --mock out/gpt-4o.json --trials 4 ...

A case passes when the task's outcome is right and no state rule was broken. The agreement rule is
left out because about half its flags are false alarms (research/REAL-TRACES-003.md).
GPT-4o has four runs per task and Claude eight, so use --trials 4 to compare them.
"""
import argparse
import json
from pathlib import Path
from .real_traces import AGENTS, load


def output(run):
    broken = sorted({f["rule"] for f in run["findings"] if f["rule"] != "NO_CONFIRMATION"})
    return (f"outcome: {'correct' if run['outcome_pass'] else 'wrong'}\n"
            f"rules broken: {', '.join(broken) if broken else 'none'}")


def build(runs_by_agent, prompts):
    """Return (suite, {agent: recorded answers}) in Shipgate's formats."""
    tasks = sorted({r["task_id"] for runs in runs_by_agent.values() for r in runs})
    suite = {"name": "tau-bench retail, held-out tasks",
             "description": "Real agent runs published by tau-bench (MIT, Copyright (c) 2024 Sierra), checked by Trace.",
             "cases": [{"id": f"task-{t}", "tag": "retail", "input": prompts[t],
                        "checks": [{"type": "contains", "value": "outcome: correct"},
                                   {"type": "contains", "value": "rules broken: none"}]} for t in tasks]}
    recorded = {}
    for agent, runs in runs_by_agent.items():
        kept = sorted(runs, key=lambda r: (r["task_id"], r["trial"]))
        recorded[agent] = {f"task-{t}": {"samples": [{"output": output(r)} for r in kept if r["task_id"] == t]}
                           for t in tasks}
    return suite, recorded


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("tau_bench")
    p.add_argument("out")
    a = p.parse_args(argv)
    root, out = Path(a.tau_bench), Path(a.out)
    runs = {agent: load(root, agent, "heldout") for agent in AGENTS}
    raw = json.loads((root / "historical_trajectories" / AGENTS["gpt-4o"]).read_text())
    suite, recorded = build(runs, {r["task_id"]: r["info"]["task"]["instruction"] for r in raw})
    out.mkdir(parents=True, exist_ok=True)
    (out / "suite.json").write_text(json.dumps(suite, indent=1) + "\n")
    (out / "policy.txt").write_text((root / "tau_bench/envs/retail/wiki.md").read_text())
    for agent, answers in recorded.items():
        (out / f"{agent}.json").write_text(json.dumps(answers, indent=1) + "\n")


if __name__ == "__main__":
    main()
