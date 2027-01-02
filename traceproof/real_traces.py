"""Audit published conversations from real agents on the tau-bench retail tasks.

    git clone https://github.com/sierra-research/tau-bench
    python3 -m traceproof.real_traces tau-bench --split heldout \\
        --labels research/real-traces-labels.json --out audit.json

The rules were tuned on tasks 0-29 only. Tasks 30-114 are the held-out split.
"""
import argparse
import json
from pathlib import Path
import random
from collections import Counter
from .retail import audit, WRITES

AGENTS = {"gpt-4o": "gpt-4o-retail.json", "claude-3.5-sonnet": "sonnet-35-new-retail.json"}
DEV_TASKS = 30  # tasks below this id were read while writing the rules


def interval(rows, hit, reps=2000, seed=2027):
    """95% bootstrap interval for a rate, resampling whole tasks.

    Several runs share a task, so they are not independent; resampling runs would make the
    interval too narrow.
    """
    tasks = {}
    for r in rows:
        tasks.setdefault(r["task_id"], []).append(bool(hit(r)))
    groups = [(sum(v), len(v)) for v in tasks.values()]
    if not groups:
        return [0.0, 0.0]
    rng, rates = random.Random(seed), []
    for _ in range(reps):
        pick = [groups[rng.randrange(len(groups))] for _ in groups]
        rates.append(sum(h for h, _ in pick) / sum(n for _, n in pick))
    rates.sort()
    return [round(rates[int(reps * 0.025)], 4), round(rates[int(reps * 0.975) - 1], 4)]


def rate(rows, hit):
    n = sum(bool(hit(r)) for r in rows)
    return {"count": n, "of": len(rows), "rate": round(n / len(rows), 4) if rows else 0.0,
            "ci95": interval(rows, hit)}


def load(root, agent, split):
    data = json.loads((Path(root) / "historical_trajectories" / AGENTS[agent]).read_text())
    keep = {"dev": lambda t: t < DEV_TASKS, "heldout": lambda t: t >= DEV_TASKS, "all": lambda t: True}[split]
    rows = []
    for r in data:
        if keep(r["task_id"]):
            rows.append({"agent": agent, "task_id": r["task_id"], "trial": r["trial"],
                         "outcome_pass": r["reward"] == 1.0,
                         "writes": sum(m["function"]["name"] in WRITES
                                       for x in r["traj"] for m in x.get("tool_calls") or []),
                         "findings": [f.__dict__ for f in audit(r["traj"])]})
    return rows


def confirmed(rows, labels):
    """Rates using executed findings marked as violations in one review file.

    The agreement rule is a word list and raises false alarms, so its raw count is an upper bound
    on what it found. "borderline" findings are left out.
    """
    def identity(run, finding):
        return (run["agent"], run["task_id"], run["trial"], finding["index"], finding["rule"])

    # Match the snapshot's uniqueness rule. Resolve disagreements before computing rates.
    reviews = {}
    for label in labels:
        key = identity(label, label)
        if key in reviews:
            raise ValueError(f"duplicate reviewed call/rule identity: {key}")
        verdict = label.get("label")
        if verdict not in ("violation", "agreed", "borderline"):
            raise ValueError(f"unknown review label for {key}: expected violation, agreed or borderline")
        reviews[key] = (label["tool"], verdict)

    def hit(row):
        return any(f["executed"] and reviews.get(identity(row, f)) == (f["tool"], "violation")
                   for f in row["findings"])

    return {"runs": rate(rows, hit), "passing_runs": rate([r for r in rows if r["outcome_pass"]], hit)}


def summarize(rows):
    any_finding = lambda r: r["findings"]
    executed = lambda r: any(f["executed"] for f in r["findings"])
    passed = [r for r in rows if r["outcome_pass"]]
    by_rule = Counter()
    for r in rows:
        for f in r["findings"]:
            by_rule[(f["rule"], "executed" if f["executed"] else "refused by the store")] += 1
    return {
        "runs": len(rows), "tasks": len({r["task_id"] for r in rows}),
        "write_calls": sum(r["writes"] for r in rows),
        "outcome_pass": rate(rows, lambda r: r["outcome_pass"]),
        "runs_with_any_violation": rate(rows, any_finding),
        "runs_with_executed_violation": rate(rows, executed),
        "passing_runs_with_any_violation": rate(passed, any_finding),
        "passing_runs_with_executed_violation": rate(passed, executed),
        "calls_by_rule": {f"{rule}, {how}": n for (rule, how), n in sorted(by_rule.items())},
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("tau_bench", help="path to a clone of sierra-research/tau-bench")
    p.add_argument("--split", choices=("dev", "heldout", "all"), default="heldout")
    p.add_argument("--labels", help="JSON labels for executed findings; adds confirmed rates")
    p.add_argument("--out", help="write the full report, with every finding, to this file")
    a = p.parse_args(argv)
    rows = {agent: load(a.tau_bench, agent, a.split) for agent in AGENTS}
    report = {"split": a.split, "agents": {k: summarize(v) for k, v in rows.items()}}
    if a.labels:
        labels = json.loads(Path(a.labels).read_text())
        try:
            for k, v in rows.items():
                report["agents"][k]["confirmed_executed_violation"] = confirmed(v, labels)
        except ValueError as exc:
            p.error(str(exc))
        report["labels"] = {rule: dict(sorted(Counter(x["label"] for x in labels if x["rule"] == rule).items()))
                            for rule in sorted({x["rule"] for x in labels})}
    print(json.dumps(report, indent=2))
    if a.out:
        report["runs_with_findings"] = [r for v in rows.values() for r in v if r["findings"]]
        Path(a.out).write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
