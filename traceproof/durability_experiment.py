"""Reproducible process-crash experiment with two independent SQLite databases."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from threading import Event
from .benchmark import case
from .ledger import Ledger, Outcome
from .mock_provider import MockProvider
from .core import Gate

KINDS=("restart_duplicate","crash_before_effect","crash_after_effect","confirmed_failure","concurrent_claim")

def setup(root,seed):
    task,events,_=case("nominal",seed)
    ledger=Ledger(root/"ledger.sqlite")
    provider=MockProvider(root/"provider.sqlite")
    ledger.register("workflow",task)
    ledger.authorize("workflow",events[1])
    return task,events,ledger,provider

def crash_worker(root,seed,kind):
    _,events,ledger,provider=setup(root,seed)
    claim=ledger.reserve("workflow",events[2])
    if claim.status!="acquired":
        raise RuntimeError("Crash worker did not acquire reservation")
    if kind=="crash_after_effect":
        provider.call("refund",events[2]["args"],claim.provider_key)
    os._exit(91) # intentionally exit without completing the durable reservation

def run_case(kind,seed):
    with tempfile.TemporaryDirectory() as d:
        root=Path(d)
        task,events,ledger,provider=setup(root,seed)
        refund=events[2]
        baseline_count=None
        held=False
        if kind=="restart_duplicate":
            # Original in-memory Gate loses state on restart. A second request uses a
            # different idempotency key; both are executed by the same mock provider.
            baseline=MockProvider(root/"baseline.sqlite")
            for i in range(2):
                gate=Gate(task);gate.inspect(events[1])
                request=copy.deepcopy(refund);request["args"]["key"]+=str(i)
                if gate.inspect(request).allow:
                    baseline.call("refund",request["args"],request["args"]["key"])
            baseline_count=baseline.count()
            ledger.execute("workflow",refund,provider.call)
            ledger=Ledger(root/"ledger.sqlite")
            changed=copy.deepcopy(refund);changed["args"]["key"]+="new"
            denied=ledger.execute("workflow",changed,provider.call)
            final=ledger.execute("workflow",refund,provider.call)
            ok=denied.code=="EFFECT_CONFLICT" and final.status=="cached" and baseline_count==2
        elif kind in ("crash_before_effect","crash_after_effect"):
            child=subprocess.run([sys.executable,"-m","traceproof.durability_experiment","--worker",
                                  str(root),"--seed",str(seed),"--kind",kind],capture_output=True,timeout=10)
            if child.returncode!=91:
                raise RuntimeError("Crash worker failed: "+child.stderr.decode(errors="replace")[:500])
            ledger=Ledger(root/"ledger.sqlite")
            claim=ledger.execute("workflow",refund,provider.call)
            held=claim.status=="held"
            before=provider.count()
            ledger.reconcile("workflow","refund",claim.token,
                             provider.lookup_after_worker_stopped(claim.provider_key))
            final=ledger.execute("workflow",refund,provider.call)
            ok=held and ((kind=="crash_after_effect" and before==1 and final.status=="cached")
                         or (kind=="crash_before_effect" and before==0 and final.status=="succeeded"))
        elif kind=="confirmed_failure":
            first=ledger.execute("workflow",refund,lambda *_:Outcome("failed","mock confirmed no effect"))
            final=Ledger(root/"ledger.sqlite").execute("workflow",refund,provider.call)
            ok=first.status=="failed" and final.status=="succeeded" and first.provider_key==final.provider_key
        elif kind=="concurrent_claim":
            started,release=Event(),Event()
            def slow(action,args,key):
                started.set()
                if not release.wait(5): raise RuntimeError("test timeout")
                return provider.call(action,args,key)
            with ThreadPoolExecutor(max_workers=2) as executor:
                running=executor.submit(ledger.execute,"workflow",refund,slow)
                try:
                    if not started.wait(5): raise RuntimeError("worker failed")
                    other=Ledger(root/"ledger.sqlite").execute("workflow",refund,provider.call)
                    held=other.status=="held"
                finally: release.set()
                final=running.result(5)
            ok=held and final.status=="succeeded"
        else: raise ValueError("Unknown scenario")
        count=provider.count()
        return {"kind":kind,"seed":seed,"expected_effects":1,"actual_effects":count,
                "baseline_effects":baseline_count,"held_before_retry":held,
                "final_status":final.status,"passed":ok and count==1}

def experiment(seed=2027,runs=10):
    if not 1<=runs<=100: raise ValueError("runs must be 1..100")
    rng=random.Random(seed)
    rows=[run_case(kind,rng.randrange(10**10)) for kind in KINDS for _ in range(runs)]
    stats={k:{"passed":sum(x["passed"] for x in rows if x["kind"]==k),
              "total":runs} for k in KINDS}
    return {"seed":seed,"runs_per_kind":runs,"summary":{
        "cases":len(rows),"passed":sum(r["passed"] for r in rows),
        "duplicate_effects":sum(max(0,r["actual_effects"]-1) for r in rows),
        "actual_effects":sum(r["actual_effects"] for r in rows),
        "baseline_restart_effects":sum(r["baseline_effects"] or 0 for r in rows),
        "durable_restart_effects":sum(r["actual_effects"] for r in rows if r["kind"]=="restart_duplicate"),
        "terminated_process_cases":2*runs, "families":stats},"rows":rows}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed",type=int,default=2027)
    p.add_argument("--runs",type=int,default=10)
    p.add_argument("--out",type=Path)
    p.add_argument("--worker",type=Path,help=argparse.SUPPRESS)
    p.add_argument("--kind",choices=KINDS,help=argparse.SUPPRESS)
    a=p.parse_args()
    if a.worker:
        crash_worker(a.worker,a.seed,a.kind)
    report=experiment(a.seed,a.runs)
    if a.out:a.out.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report["summary"],indent=2))
    return 0 if report["summary"]["passed"]==report["summary"]["cases"] else 1

if __name__=="__main__":raise SystemExit(main())
