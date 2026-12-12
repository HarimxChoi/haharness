---
name: auto-loop
description: Run research or production work autonomously with few tokens - experiment queues, sweeps, GPU or CPU parallelism, agent lanes, staged checks, statistical comparison and Lean 4 proofs. Use when work should continue unattended, when many experiments or variants must run, when several agents share a project, or when a claim needs machine-checked evidence.
---

# Autonomous loop

Scripts do the waiting, running, retrying and checking. An agent is called only to decide or to write code, and it reads short reports instead of logs.

Setup: `python ~/.haharness/tools/new_project.py --profile research|ml|tool [--lean] <dir>` adds `harness/`, `harness.json` and `claims.json` to a new or existing project and never overwrites. Fill in `harness.json`, then run `python harness/verify.py`.

## Loop

1. Decide: write the next batch as JSON lines. One batch is one decision, so plan it once.
2. `python harness/run_queue.py add batch.jsonl`, then `run` in the background. The runner needs no agent.
3. Sleep: start `python harness/run_queue.py wait` as a background command. It returns only when a job fails or the queue ends. Do not poll.
4. Read `status` and `results <metric>`. Open a log only for a failure you are about to fix.
5. `python harness/verify.py`; add `--review` when the scripts pass and the change is worth a reviewer.
6. Record the decision and go to 1. Failed and weak candidates stay in the record; only the user drops one.

Create `runs/STOP` to stop after the running jobs. After a reboot run `run` again: finished jobs stay finished and interrupted ones are retried.

## Choose how jobs share the machine

| Situation | Job fields | Effect |
| --- | --- | --- |
| Big model, or speed and memory are measured | `"gpus": 1` | Has the GPU alone |
| Small models, size unknown | `"gpus": 1, "gpu_gb": "auto"` | First run measures memory alone, the rest share |
| Small models, size known | `"gpus": 1, "gpu_gb": 6` | Shares a GPU up to its memory |
| Many tiny models of one shape | `"pack": 16` and `{configs}` in `run` | One process trains all of them, for example with `torch.func.vmap` |
| Model larger than one GPU | `"gpus": 2` | Has both alone; start it with your launcher |
| CPU work | `"cpus": 4` | Counts cores, caps math threads, hides GPUs |
| License, port, API quota | `"uses": {"license": 1}` | Limited by `resources.slots` |

A job that runs out of GPU memory while sharing is retried alone. Never compare timings from shared runs. Jobs write `result.json` (one object, or one per packed config) to `$JOB_DIR`.

```json
{"id": "lr", "run": "python train.py --lr {lr} --seed {seed}", "hours": 2, "gpus": 1, "gpu_gb": "auto", "sweep": {"lr": {"log": [1e-5, 1e-2]}, "seed": [0, 1, 2, 3, 4, 5]}, "samples": 16, "sampler": "sobol"}
{"id": "fix-loader", "task": "Make the loader handle empty files.", "lane": "builder", "hours": 1, "needs": ["lr"]}
```

`sampler` is `sobol` or `lhs` (even coverage, needs SciPy) or `random`. Lists are always crossed in full, so put seeds in a list to keep arms paired.

## Choose the agents

Every agent task runs in its own copy of the project, taken from the files as they are now. Finished work is checked in the copy, then merged one task at a time and checked again if the project moved meanwhile. Work that fails or touches files outside its lane never reaches the project; its diff stays in `runs/jobs/<id>/aN.patch`. Your branch and staged files are not touched, and nothing is committed.

| Situation | Setup | Effect |
| --- | --- | --- |
| Work that builds on itself | One lane | Tasks take turns; start here |
| Parts that share no files | One lane per part, and `why_split` | Lanes run side by side |
| Mostly easy tasks | Lane `"agent": ["small", "strong"]`, task `"retries": 1` | The next agent in the list takes over after a failure |
| One hard task with a measurable score | `"best_of": 4, "score": "python bench.py", "better": "high"` | Attempts race; the best one that passes is merged. A list in `agent` mixes models |
| Goal known, steps not | `"plans": true` on a task | The agent replies with the next jobs, its own follow-up plan included, until it says DONE |
| A costly mistake is possible | Two `ask` checks, same stage, different `by` | Independent reviewers |

```json
{"id": "faster-sort", "task": "Make sort_rows faster without changing its output.", "lane": "builder", "hours": 1, "best_of": 4, "score": "python bench.py", "better": "low"}
{"id": "plan-1", "task": "Reach validation loss below 0.3. Plan the next batch.", "plans": true, "hours": 0.3, "after": ["lr"], "show": "python harness/run_queue.py results loss"}
```

`needs` waits for success, `after` waits for the end either way, and `show` puts a command's output in the brief. Starting an agent costs over 100,000 input tokens even for one function, mostly cached, so prefer few, larger tasks. Splitting sequential work costs tokens and usually quality, and `best_of` costs its full multiple, so use both only where the table fits. `python harness/run_queue.py team` shows passes, time and tokens per agent and lane; use it to pick the cheapest agent that does the job.

Fill in `harness.json`: `agents` (name to command, `default` is used when a lane names none), `reviewers`, `share` (folders git ignores that copies need, such as data or an environment; agents can write to them), and `limits`: `parallel` jobs, `agents` at once, `agent_runs` in total, `plan_jobs` per plan. Commands read the prompt on stdin:

- Claude Code: `claude -p --output-format json --permission-mode acceptEdits --strict-mcp-config --disable-slash-commands --max-budget-usd 2`, with `--model` for a smaller one
- Claude Code reviewer: `claude -p --output-format json --agent research-verifier --strict-mcp-config --max-budget-usd 1`
- Codex: `codex exec -c approval_policy=never --sandbox workspace-write --json -`; as a planner or reviewer with `--sandbox read-only`. Without `approval_policy=never` it waits for approvals nobody gives. `--ignore-user-config` drops your MCP servers; on Windows then add `-c windows.sandbox=elevated`

Try each command on one small task before an unattended run. An agent that ends three times in a row without changing anything, as with an expired login, is paused and its tasks wait; `run` again after the repair.

Limits of this design: copies and lanes catch mistakes, they are not a sandbox. Commands in a plan run with your rights, outside the planning agent's sandbox. Experiments run in the project folder itself, so give an agent task `"after"` a sweep whose code it changes; `compare.py` notes when runs used different code. A reviewer sees only files changed since its last pass, and a verdict counts only for the exact content it saw. Use `"by": "user"` without a reviewer command for decisions a person must make.

## Evidence for a claim

| Claim | Field in `claims.json` | Checked by |
| --- | --- | --- |
| It ran and gave this number | `run_ids` | Run exists and finished |
| A beats B | `compare` (metric, better, arm, baseline, winner, pair) | `harness/compare.py`: sign-flip test, t-test and bootstrap over paired seeds, each corrected for every arm tried, and no single seed decides |
| The software does X | `check` | The named check passes |
| It holds for all inputs | `theorem` | `harness/lean_check.py` |

Plan seeds first: fewer than 6 pairs cannot reach p < 0.05 in the sign-flip test, and more arms need more pairs.

## Lean 4

Needs `lake` on PATH, in the version named in `formal/lean-toolchain`. Use it for small exact statements: size and budget arithmetic, scheduler rules, a bound in a paper. Use tests and statistics for training results, floating point and speed. The statement goes in `formal/Spec.lean`, which lanes cannot edit; the proof of `Spec.x` is `Proof.x`. Write it as `theorem Proof.x : Spec.x`. The check compares the compiled files by name, so nothing in the proof file can change what the statement means; Lean's kernel then checks every step again. Warnings and unfinished proofs fail, and every assumption beyond Lean's standard ones must be listed in the claim's `axioms`. Keep all definitions a statement needs in `Spec.lean`.

A passing proof does not show that the statement means what the claim says. Add this check so a person decides that once per change: `{"id": "statements", "stage": 3, "by": "user", "inputs": ["formal/Spec.lean", "claims.json"], "ask": "Does each statement say the same as its claim?"}`.

Reasons and sources: [references/evidence.md](references/evidence.md).
