# Contribute a synthetic reproduction

The most valuable contribution is a small, independently designed scenario where Trace works, fails, or holds an action unnecessarily.

1. Clone the repository and run `python3 -m unittest discover -s tests -v` and `python3 -m traceproof.durability_experiment --runs 3`.
2. Choose a toy workflow and write down the expected behavior before running Trace against it.
3. Use a fake provider, synthetic identifiers, and a de-identified reproduction only. Never exercise real refunds or sends.
4. Report the original result (including incorrect decisions) using the Independent synthetic pilot issue template.
5. If submitting a patch, add a deterministic regression test and distinguish observed effect counts from authorization decisions.

We particularly welcome tests covering unanticipated lifecycle transitions, different adapter semantics, legitimate retries, and false denials. Trace is a research prototype; no verified production or third-party adoption has been claimed.
