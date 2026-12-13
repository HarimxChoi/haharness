# Why the loop is built this way (read 2026-12-12)

Read level: A abstract or README, P page text, M measured here.

| Choice | Source | What it says | Level |
| --- | --- | --- | --- |
| One lane by default | [2512.08296](https://arxiv.org/abs/2512.08296) | 260 configurations: multi-agent change ranged from +80.8% (decomposable finance) to -70.0% (sequential planning); designs without central checking spread errors more | A |
| Same budget in comparisons | [2604.02460](https://arxiv.org/abs/2604.02460) | With equal thinking tokens, one agent matched or beat several on multi-hop reasoning | A |
| Short briefs, explicit finish check | [2503.13657](https://arxiv.org/abs/2503.13657) | 1600+ traces: failures fall into system design, misalignment between agents, and task verification | A |
| Locked statement, human approval | [google-deepmind/formal-papers](https://github.com/google-deepmind/formal-papers) | Kernel-checked AI formalizations can still misstate the mathematics; axioms are listed per paper; warnings fail the build | P |
| Compiling is not faithfulness | [2606.31002](https://arxiv.org/abs/2606.31002) | On 227 statements the agent compiled 87.2% but 57.7% were accepted as faithful | A |
| Fabricated axioms are caught | [2604.19459](https://arxiv.org/abs/2604.19459) | A model added axioms during proving; comparing stages exposed it, mistranslated premises stayed hidden | A |
| Lean only for small exact parts | [2509.22908](https://arxiv.org/abs/2509.22908) | Off-the-shelf models solved 27% of Lean program-proof tasks, 82% in Dafny | A |
| Compare compiled files, not text | local test, Lean 4.36.0 | With a text-level check, a proof file could redefine how the statement's name is read and pass with a proof of `True`; comparing by name in the compiled files refuses it | M |
| Combination tested before it lands | [mergetrain](https://github.com/yongjip/mergetrain), bors-style queues | Parallel work is merged and checked in a separate worktree; the project only ever receives a state that passed | P |
| "Changed nothing" is a failure | [measured exit codes](https://prata0x.com/ai-ops/scripting-claude-p-failure-signals/) | A denied tool call ends `claude -p` with exit 0 and "success"; only missing work shows it | P |
| Service failures are not task failures | [Symphony spec 8.4](https://github.com/openai/symphony/blob/main/SPEC.md), local test with both CLIs | Retries wait longer each time, up to a cap, without a database. Claude Code marks them `terminal_reason: api_error`, Codex `turn.failed` | P, M |
| Evaluator and records outside the agent's control | [2609.28614](https://arxiv.org/abs/2609.28614) | 17 models, 38 tasks: 30.5% unprompted reward hacking on open-ended research pipelines, 2.9% on narrow kernels; detailed reviewer feedback went with more evasion (40.5% against 20.3%) | A |
| Scripts and a shell, no extra tool layer | [2609.20804](https://arxiv.org/abs/2609.20804) | 176 matched settings: strong models work as well with only a shell, at lower cost; planning changed cost more than accuracy | A |
| Few, larger agent tasks | local live runs, Claude Code and Codex | A one-function task took 110,000 to 195,000 input tokens, 81 to 95% of them cached | M |
| Review only what changed | local live run | Reviewing two files cost $0.053; reviewing the one changed file again cost $0.021 | M |
| Sharing measured by memory | local test, RTX 3060 | 12 small trainings: 178 s one at a time, 56 s with `auto`, 15 s packed in one process; same losses to 1e-8 | M |
| All tests must agree | local simulation, 400 trials | 20 useless arms, 8 seeds: "2 standard errors" named a winner in 54%, the combined checks in 1.0%. With a real gain of 1.5 SD they found it in 71% (10 seeds) and 99% (16 seeds) | M |

## Libraries

The queue is plain Python so it runs on any machine without setup. [pueue](https://github.com/Nukesor/pueue) (feature-complete, keeps its queue on disk) is a good general queue but knows nothing about GPU memory, results or claims. Optuna can drive a search by writing batches for this queue. [OpenEvolve](https://github.com/algorithmicsuperintelligence/openevolve) fits when the candidate is a program and the score is automatic.

Compared on 2026-12-13, from their READMEs and specs: [Symphony](https://github.com/openai/symphony) runs one agent per issue of a tracker, [mergetrain](https://github.com/yongjip/mergetrain) lands committed branches, [autoresearch](https://github.com/karpathy/autoresearch) loops over one training file and one metric. Each covers one part of this loop; none of these three documents GPU sharing, statistics over seeds and claims, so their rules were adopted instead of the packages.

## Open

- Memory is measured only in the first run of a group; a later config that needs more falls back to running alone.
- Order by promise (for example successive halving) is not built in; write it as a later batch.
- The proof check compares compiled files and replays them with Lean's own `leanchecker`. A bug in Lean's kernel itself would need an independent checker.
- No token comparison of one lane against several has been run on a real project here.
