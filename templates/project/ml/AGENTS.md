# Project: <name>

Production ML system. Shared operator priors come from the user's global instructions; this file wins on conflict.

## Commands
- Tests: `<fill in>`
- Training: `<fill in>`
- Inference: `<fill in>`

## Rules
- Evaluate per segment, not only in aggregate; report intervals for every comparison.
- Name model versions explicitly and bump them on substantive change.
- Model artifacts and data stay out of Git; use the artifact store and record hashes.
- Keep separate requirements for training hardware and serving hardware when they differ.
- Do not change numeric library pins without checking upstream issues.
- Production data paths are read-only without explicit confirmation.
- Regressions on the business metric need a written justification before merge.

## Autonomous work
- `harness.json` names lanes, limits, GPUs and checks; fill it in first. Use the `auto-loop` skill.
- Queue experiments and agent tasks with `python harness/run_queue.py`; do not poll or wait in a conversation.
- `python harness/verify.py` passes before anything is called done.
- Agents do not edit `harness/`, `harness.json` or `runs/`.
