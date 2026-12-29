# Building technical ownership

The starter implementation was generated with AI assistance. Your goal is to review it, reproduce the experiment, make original choices, and obtain evidence that other people find it useful before presenting it as your own engineering contribution.

## Week 1 — Own the core (6 hours)

Read core.py, then draw a state diagram for the refund path. Explain why actor identity and task scope must come from a trusted host. Before reading the answer in the file, implement one policy rule from scratch in a scratch file and add a regression test. Run the suite and reproduce the report. Record your observations in a dated research log.

## Week 2 — Find the weaknesses (8 hours)

Try constructing a counterexample that the policy passes but should not. Examples: truncated trace, valid-looking forged host identity, side effects that occur outside the gate, concurrent requests, and failed execution after a reservation. Do not perform real attacks or use real data. Write a test with the intended behavior, document why it currently fails, and propose a design that would address it. Add one independent scenario family and keep its original result.

## Week 3 — Develop a reusable adapter (8 hours)

Pick a local mock agent you can instrument. Build a gateway around its tool interface; capture trusted actor identity, task authorization, chronological attempted tool calls, policy decisions and execution outcomes. Measure timing and implement fail-closed behavior on malformed inputs. Keep an explicit boundary between policy checking and actual side effects. Add tests for retries and failure recovery.

## Week 4 — Run an independent pilot (8–12 hours)

Recruit one maintainer or classmate with a toy agent. Ask for a permitted pilot with synthetic or de-identified traces and agree on definitions first. Have them label examples without seeing the verifier predictions. Keep the original evaluation results, including misses. If the tool doesn't help, document that finding. Show the demo only after explaining the experiment design. Your strongest evidence is a reproducible result from someone who didn't build the prototype.

## Résumé progression

After you have reviewed the project, reproduced the benchmark and can defend its limits, use a contribution-specific bullet such as:

> Developed and validated an AI-assisted prototype for agent tool-call verification; reproduced a 260-workflow synthetic benchmark in which action-level checking caught 180/180 injected unsafe traces versus 60/180 for an outcome-only baseline.

Only describe work you actually performed. If your contribution is reproduction and validation, say that explicitly. Once the independent pilot yields verified results, replace the synthetic metrics with those results or clearly separate them. Do not imply production adoption, general safety, or independent validation before obtaining evidence.

## Technical interview questions

- Why is final-state evaluation an insufficient check for certain classes of actions?
- How does the gate handle a duplicate idempotency key versus a different key for a second refund?
- What is the trust boundary, and why can't the agent announce that it is human?
- Why are the 260 parameterized cases not 260 independent real-world observations?
- What happens when execution fails after approval? How would you use a transaction or outbox pattern?
- How would you test a policy family you didn't write yourself?
- What additional metric would you collect to evaluate the usability of a real gateway?

## Prepare a GitHub repository

After reviewing the files, use an empty repository on your account. These commands initialize only this extracted folder. Do not add tokens, real customer data, or confidential trace material.

```sh
git init
git add .
git commit -m "Initialize TraceProof controlled experiment"
git branch -M main
# Set your own empty repository URL:
git remote add origin YOUR_REPOSITORY_URL
git push -u origin main
```

CI is provided but has not run on GitHub yet. Check its status after publishing. Decide whether and under which license to release the code publicly; the project does not choose a license on your behalf.
