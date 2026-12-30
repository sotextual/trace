# Dataset and recorded evidence

## Provenance

Recorded benchmark artifacts described in research/REAL-TRACES-003.md and research/DURABILITY-002.md. The real trace study uses published tau-bench conversations; the durability experiment uses synthetic runs.

Source commit: `70322828993fbfa1809617e4280a56c93d144700`. The [manifest](data-manifest.json) records exact bytes, SHA-256 digests, and record counts. The source commit identifies where the files came from; it is not a claim that the original data collection is reproducible.

| File | Role | Records |
| --- | --- | ---: |
| `research/real-traces-labels.json` | Manual review labels for flagged calls | 90 |
| `research/real-traces-results.json` | Recorded replay findings | 119 |
| `research/durability-results.json` | Recorded durability experiment | 100 |

## Verify locally

No network, API key, or model calls are required (Python 3.12).

```sh
python tools/verify_snapshot.py
python tools/check_dataset.py
python -m unittest discover -s tools -p 'test_verify_snapshot.py' -v
```

The integrity workflow executes these commands on pushes and pull requests. The 90 reviewed call/rule identities are distinct; label values must belong to the recorded annotation vocabulary.

## Interpretation

Replay findings are not live enforcement results. The label file covers reviewed flagged calls, not every call. Durability runs are a separate experiment. Do not combine those denominators.

## Changes to evidence

Treat this snapshot as a versioned baseline. Do not overwrite recorded results to improve a metric. For a new collection or evaluation, record the upstream version, collection rules, split policy, configuration, seed where applicable, and metric definition. Use a new versioned location, add a separate manifest, and document the comparison and its limitations. Review any data or manifest changes together; a digest verifies identity, not accuracy or licensing.
