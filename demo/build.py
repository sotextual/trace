"""Generate a fully offline interactive report from benchmark results."""
import json
from pathlib import Path
from traceproof.benchmark import experiment
def main():
    here=Path(__file__).resolve().parent
    data=experiment()
    (here/"report.json").write_text(json.dumps(data,indent=2)+"\n")
    html=(here/"template.html").read_text()
    payload=json.dumps(data,separators=(",",":")).replace("<","\\u003c")
    (here/"index.html").write_text(html.replace("__REPORT__",payload))
if __name__=="__main__":main()
