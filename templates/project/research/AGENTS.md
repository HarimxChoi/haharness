# Project: <name>

Research project aiming at a published state of the art. Shared operator priors come from the user's global instructions; this file adds project rules and wins on conflict. Keep it under ~100 lines and point to docs instead of copying them.

## Map
- Target and baseline: `docs/target.md`
- Preregistrations: `docs/prereg/NN-<slug>.md` (commit before the run)
- Lab notes and decisions, failures included: `docs/decisions.md`
- Claims: `claims.json` (agents change only `status` and linked `run_ids`)
- Runs: `runs/manifest.jsonl` (one row per run, including failed runs)
- Evaluation: `eval/` (scorer, data prep, split hashes, red-team fixtures)
- Held-out access: `python tools/eval_gate.py --prereg <file> --arm <name> -- <eval command>`; queue it like any run, so the score gets a run ID. A file lock makes the budget check and the start record one step, so parallel calls cannot share a slot
- Paper: `paper/` (numbers from `paper/generated/`, citations from resolved IDs)

## Commands
- Tests: `<fill in>`
- Proxy run: `<fill in>`
- Evaluator hash check: `python tools/eval_gate.py --check-hashes`

## Rules
- Use the `sota-research` skill for stages S0 to S6. Stages record evidence; they never eliminate candidates.
- Agents do not edit `eval/` or read selection or test splits directly; the evaluator script does.
- Every reported number traces to a run ID in `runs/manifest.jsonl`; every citation to a DOI or arXiv ID.
- Keep negative, mixed and failed results.
- Large artifacts live outside Git; record their content hashes in the run manifest.
- Report compute for every run, including failed and exploratory ones.

## Autonomous work
- `harness.json` names lanes, limits, GPUs and checks; fill it in first. Use the `auto-loop` skill.
- Queue experiments and agent tasks with `python harness/run_queue.py`; do not poll or wait in a conversation.
- `python harness/verify.py` passes before anything is called done.
- Agents do not edit `harness/`, `harness.json` or `runs/`.
