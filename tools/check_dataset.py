"""Validate structural relationships in the recorded evidence."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

labels = json.loads((ROOT / "research/real-traces-labels.json").read_text())
keys = [(x["agent"], x["task_id"], x["trial"], x["index"], x["rule"]) for x in labels]
if len(keys) != len(set(keys)):
    raise SystemExit("duplicate reviewed call/rule identity")
if any(x["label"] not in {"borderline", "violation", "agreed"} for x in labels):
    raise SystemExit("unknown review label")
print("Reviewed call/rule identities are unique")
