---
name: sota-research
description: Run a research project that aims to reach or beat a published state of the art and publish it. Use when starting such a project, designing its evaluation, running a search loop, claiming an improvement, or writing the paper. Covers target cards, baseline reproduction, evaluator hardening, proxy/selection/test splits, search loops, verification, and number and citation provenance.
---

# State-of-the-art research workflow

The harness owns the scorer, the held-out data and the record; agents own ideas and implementation. Every stage records evidence and protects evaluation integrity. No stage eliminates a candidate: the user owns elimination, scope and stopping.

## Start a project

Scaffold the layout with `python ~/.haharness/tools/new_project.py --profile research <dir>` (adds `AGENTS.md`, `CLAUDE.md`, `docs/target.md`, `docs/prereg/`, `docs/decisions.md`, `claims.json`, `runs/manifest.jsonl`, `eval/`, `tools/eval_gate.py`, and the runner and checks in `harness/`; see the `auto-loop` skill). Never overwrite existing files.

## Stages

| Stage | Record | Integrity check |
| --- | --- | --- |
| S0 Target card | `docs/target.md`: the SOTA number as each paper reports it (table, URL, settings), leaderboard snapshot used only for discovery, benchmark age and saturation, headroom versus noise, contamination risk | Every field filled; URLs resolve |
| S1 Baseline | The published baseline re-measured in this harness, with tolerance stated before the run and a verdict per claim (verified / inconclusive / not reproduced) | An improvement claim cites a reproduced baseline run ID; method work may proceed in parallel |
| S2 Evaluator | Scorer and data prep hashed; degenerate candidates tried (passthrough, payload hidden in metadata, cached outputs, wrong precision, miscounted budget) | Hash checked before every scored run; red-team fixtures kept as tests |
| S3 Search | Candidates scored on the search split only, cheap to expensive; archive of diverse candidates; a plain-sampling or hill-climbing arm on the same budget | Agents edit only the method module; fixed wall-clock per run; scheduler state on disk |
| S4 Selection | Chosen candidates scored once on a separate selection split | Only the evaluator script reads the selection split |
| S5 Locked test | One evaluation per preregistered finalist; paired per-seed differences with bootstrap or clustered intervals; compute for every run, failures included | `tools/eval_gate.py` refuses test scoring without a preregistration and logs every access |
| S6 Paper | Fresh-process rescoring on several seeds; independent verifier verdicts from traces and code; human inspection; novelty check | Numbers are macros generated from run records; citations only from resolved DOI or arXiv IDs |

Preregister each hypothesis in `docs/prereg/NN-<slug>.md` before its run: metric, splits, seeds, paired test, smallest effect of interest, and a falsifier for that explanation. A falsifier rejects one explanation or configuration, never the method family.

## Search loop

- Three splits: search proxy, selection, locked test. Report the proxy-to-selection rank correlation as a diagnostic.
- Cascade: static and budget checks, then a cheap proxy, then the full metric.
- Keep an archive (islands or a quality-diversity grid); skip near-duplicate edits before they spend GPU time.
- Improve the agent's operators (debug, improve, combine) before tuning the search policy.
- Run the search with `harness/run_queue.py`: crash-safe, fixed time per run, GPUs shared when runs are small and timing is not measured. Pair arms on the same seeds and judge them with `harness/compare.py`.
- After three parameter-only tweaks in a row, try a structural change.
- Score ideas before spending compute; the user vets idea batches and adds literature priors.
- Report a seeds by iterations grid; rankings can flip with seed count and budget.

## Roles

- Root: owns stages, preregistrations, dispatch and records.
- Builder: implements one task; writes limited to the method module; three retries per step, then a stop record `{best_artifact, completed, unresolved, stop_reason}`.
- Evaluator: a script, not a model; the only code that reads held-out data.
- Verifier: `research-verifier` agent (read-only, different model from root, fresh context).
- Literature: retrieves papers by ID within API limits; summaries cite only retrieved IDs.
- Writer: drafts from `claims.json` and run records; never types numbers or edits the bibliography by hand.

## Before claiming state of the art

1. The baseline was reproduced in this harness (S1) and the comparison uses the same settings and budget accounting.
2. Finalists were rescored in a fresh process on several seeds, and the locked test was used once per finalist.
3. The verifier checked traces and code for leakage, post-hoc selection and accounting errors.
4. Negative, mixed and failed results are retained in the record.
5. Venue reporting items are covered: variability and how intervals were computed, total compute including failed runs, AI-use disclosure.

Details, evidence and sources: [references/evidence.md](references/evidence.md); large parallel searches: [references/parallel-search-evidence.md](references/parallel-search-evidence.md).
