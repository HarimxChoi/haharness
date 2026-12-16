---
name: auto-loop
description: Run research or production work autonomously with few tokens - experiment queues, sweeps, GPU or CPU parallelism, agent lanes, staged checks, statistical comparison and Lean 4 proofs. Use when work should continue unattended, when many experiments or variants must run, when several agents share a project, or when a claim needs machine-checked evidence.
---

# Autonomous loop

Scripts do the waiting, running, retrying and checking. An agent is called only to decide or to write code, and it reads short reports instead of logs.

Setup: `python ~/.haharness/tools/new_project.py --profile research|ml|tool [--lean] <dir>` adds `harness/`, `harness.json` and `claims.json` to a new or existing project, fills in the agent commands found on the machine, and never overwrites. Replace the `<fill in>` parts of `harness.json`, then run `python harness/verify.py`. A project keeps its own copy of the scripts, so results stay reproducible; `new_project.py --update <dir>` brings that copy up to date and touches nothing else.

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
| CPU work that must never see a GPU | `"cpu_only": true` | Always `CUDA_VISIBLE_DEVICES=-1`; refused together with `gpus`. Without `resources.gpus` in `harness.json`, other jobs inherit the parent's GPU view: an outside scheduler decides |
| License, port, API quota | `"uses": {"license": 1}` | Limited by `resources.slots` |

A job that runs out of GPU memory while sharing is retried alone. Never compare timings from shared runs. Jobs write `result.json` (one object, or one per packed config) to `$JOB_DIR`. `"expects": {"metric": "loss", "rows": 3, "denominator": "tokens"}` (`rows` and `denominator` optional, `metric` may be a list; a sweep passes it to its jobs) fails an attempt that exits 0 but leaves no result, no rows, a missing or non-finite metric, another row count, or a zero denominator, and the attempt's `why` names which.

```json
{"id": "lr", "run": "python train.py --lr {lr} --seed {seed}", "hours": 2, "gpus": 1, "gpu_gb": "auto", "sweep": {"lr": {"log": [1e-5, 1e-2]}, "seed": [0, 1, 2, 3, 4, 5]}, "samples": 16, "sampler": "sobol"}
{"id": "fix-loader", "task": "Make the loader handle empty files.", "lane": "builder", "hours": 1, "needs": ["lr"]}
```

`sampler` is `sobol` or `lhs` (even coverage, needs SciPy) or `random`. Lists are always crossed in full, so put seeds in a list to keep arms paired.

## Choose the agents

Every agent task runs in its own copy of the project, taken from the files as they are now. Finished work is checked in the copy and merged one task at a time; if the project moved meanwhile, the copy must first pass with both. Work that fails, changes nothing, or touches files outside its lane never reaches the project; its diff stays in `runs/jobs/<id>/aN.patch`. Your branch and staged files are not touched, and nothing is committed.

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

`needs` waits for success, `after` waits for the end either way, and `show` puts a command's output in the brief. A planner always sees the queue status, so it learns what failed. A sweep leaves out values that were already queued. Starting an agent costs over 100,000 input tokens even for one function, mostly cached, so prefer few, larger tasks. Splitting sequential work costs tokens and usually quality, and `best_of` costs its full multiple, so use both only where the table fits. `python harness/run_queue.py team` shows passes, time and tokens per agent and lane; use it to pick the cheapest agent that does the job.

Fields of `harness.json`: `agents` (name to a command that reads the prompt on stdin; `default` is used when a lane names none), `reviewers`, `share` (folders git ignores that copies need, such as data or an environment; agents can write to them), `plan_runs` (starts of the commands a plan may use, for example `["python train.py"]`; needed for `"plans": true`), and `limits`: `parallel` jobs, `agents` at once, `agent_runs` in total, `plan_jobs` per plan. Add `--model` to a command for a smaller agent. With `--ignore-user-config` Codex skips your MCP servers; on Windows it then also needs `-c windows.sandbox=elevated`. Try each command on one small task before an unattended run.

What happens when an agent gets no answer: a rate limit, an outage or a lost connection does not use up the task. The queue keeps running other jobs and tries that agent again after 1, 2, 4 up to 30 minutes. A missing login or unknown model stops only that agent, as do three attempts in a row that change nothing; repair it and `run` again.

Limits of this design: copies and lanes catch mistakes, they are not a sandbox. `.claude/settings.json` in the project makes Claude Code ask before it edits the evaluator or the harness and refuse to edit run records; a script or another agent can still change them, so `eval_gate.py` compares file hashes and logs each evaluation before its score is shown. Experiments run in the project folder itself, so give an agent task `"after"` a sweep whose code it changes; `compare.py` notes when runs used different code. A reviewer sees only files changed since its last pass, and a verdict counts only for the exact content it saw. Use `"by": "user"` without a reviewer command for decisions a person must make.

## Evidence for a claim

| Claim | Field in `claims.json` | Checked by |
| --- | --- | --- |
| It ran and gave this number | `run_ids` | Run exists and finished |
| A beats B | `compare` (metric, better, arm, baseline, winner, pair) | `harness/compare.py`: sign-flip test, t-test and bootstrap over paired seeds, each corrected for every arm tried, and no single seed decides. `"repeats": "mean"`, `"first"` or `"last"` says what to do with several runs of one arm and pair (unset: averaged, but noted and the claim is not confirmed); `"primary": [arms]` compares each preregistered arm on its own pairs with the correction among them only, next to the all-arm view |
| The software does X | `check` | The named check passes |
| It holds for all inputs | `theorem` | `harness/lean_check.py` |

Plan seeds first: fewer than 6 pairs cannot reach p < 0.05 in the sign-flip test, and more arms need more pairs.

## Lean 4

Needs `lake` on PATH, in the version named in `formal/lean-toolchain`. Use it for small exact statements: size and budget arithmetic, scheduler rules, a bound in a paper. Use tests and statistics for training results, floating point and speed. The statement goes in `formal/Spec.lean`, which lanes cannot edit; the proof of `Spec.x` is `Proof.x`. Write it as `theorem Proof.x : Spec.x`. The check compares the compiled files by name, so nothing in the proof file can change what the statement means; Lean's kernel then checks every step again. Warnings and unfinished proofs fail, and every assumption beyond Lean's standard ones must be listed in the claim's `axioms`. Keep all definitions a statement needs in `Spec.lean`.

A passing proof does not show that the statement means what the claim says. Add this check so a person decides that once per change: `{"id": "statements", "stage": 3, "by": "user", "inputs": ["formal/Spec.lean", "claims.json"], "ask": "Does each statement say the same as its claim?"}`.

Reasons and sources: [references/evidence.md](references/evidence.md).
