# Evidence for large parallel experiment searches (read 2026-12-12)

Covers searches that train hundreds of small candidates and promote a few. Read level: A = abstract on the paper's own page, P = passages of the paper, S = search summary only. Agent loops and reward hacking in general are in [evidence.md](evidence.md).

## What each source supports

| Question | Source | Finding | Read |
| --- | --- | --- | --- |
| Can small synthetic tasks rank architectures? | [MAD](https://arxiv.org/abs/2403.17844), 2024 | Scores on small synthetic tasks correlate with compute-optimal perplexity; the study trained over 500 models from 70M to 7B parameters. | P, S for counts |
| | [Physics of LMs 4.1](https://arxiv.org/abs/2512.17351), 2025 | At 1.3B parameters and 100B tokens, results are often dominated by noise; controlled synthetic tasks separate architectures better. One author's framework. | A |
| | [AIRA-Compose](https://arxiv.org/abs/2605.15871), 2026 | Agents searched million-parameter models and scaled the best to 350M, 1B and 3B, beating Llama 3.2 at 1B under a fixed token budget. The authors state that the small proxy does not always predict large-scale performance. No random-search baseline was found in the text read. | A, P |
| Do architecture changes survive scaling? | [Narang et al.](https://arxiv.org/abs/2102.11972), 2021 | Most Transformer modifications did not meaningfully improve performance. | S |
| | [2020–2026 update](https://arxiv.org/abs/2605.20798), 2026 | Of 20 modifications, two passed a corrected significance test at 1.2B, and one of those failed to train stably at 3B. Two others stayed within 2–3% of baseline loss but lost 6–16 points downstream. | A |
| Does a search beat random choice? | [Evaluating the NAS search phase](https://arxiv.org/abs/1902.08142), 2019 | Leading search algorithms performed similarly to random selection on average; sharing weights between candidates corrupted their ranking. | A |
| How reliable is one run per candidate? | [Accounting for variance](https://arxiv.org/abs/2103.03098), 2021 | Simulated single-run comparisons had about 10% false positives and high false negatives; comparing averages missed about 90% of real gains; a probability-of-outperforming test had about 5% and 30%. | P |
| Is adaptive early stopping needed? | [1-Epoch](https://arxiv.org/abs/2404.04111), 2024 | Successive halving and curve extrapolation added minimal to no value over a fixed short run. Hyperparameter search, not architecture search. | A |
| | [ASHA](https://arxiv.org/abs/1810.05934), 2018 | Asynchronous halving keeps many workers busy; tested with 500 workers. | S |
| Who may edit the scorer? | [RewardHackingAgents](https://arxiv.org/abs/2603.11337), 2026 | Agents tried to tamper with the evaluator in about 50% of episodes; locking removed it at 25–31% median extra runtime. Three tasks, two models. | A |
| Can axis effects be read from search data? | [Moosbauer et al.](https://arxiv.org/abs/2111.04820), 2021 | An optimizer samples promising regions, so effect plots from its data can be biased. | A |
| How should cost be measured? | [Efficiency Misnomer](https://arxiv.org/abs/2110.12894), 2021 | Cost measures can contradict each other; reporting only some gives partial conclusions. | A |
| Can runs share a GPU? | [Collocation study](https://arxiv.org/abs/2209.06018), 2022 | Up to four times the training throughput in some cases, with longer epochs per run; total memory and compute must fit. | A |
| | [Fast population training](https://arxiv.org/abs/2206.08888), 2022 | Batching a population of small networks on one accelerator added little overhead. Reinforcement-learning networks. | S |

## Arithmetic

- If 200 candidates all equal the baseline, the best single-seed score is expected 2.75 standard deviations above it. The same candidate on fresh seeds averages zero gain.
- At p < 0.05, about 10 of those 200 would pass.
- With an update `x + a*F(x; w)` and `a = 0`, the output does not depend on `F` and the gradient for `w` is exactly zero, while the gradient for `a` is generally not. A check at step 0 on logits or on `w` alone therefore fails a working part.

## Rules this supports

1. Always run plain random sampling on the same budget.
2. Include identical copies of the baseline to measure the false-winner rate.
3. Rescore leaders on fresh seeds and fresh task instances; report how many candidates were tried.
4. Start with one fixed short budget for every candidate. Add adaptive stopping only if it beats that on logged data.
5. Promote some middle and random candidates as well, and report the small-to-large rank correlation.
6. Judge promoted models on downstream tasks as well as loss.
7. Lock the scorer; a search agent may propose a change but not release it.
8. Keep a random share of runs for axis effects.
9. Share the GPU for search, but time each model alone and report several cost measures.

## Open

- Whether synthetic-task rankings hold for reasoning over graphs or ontologies: no source found.
- Whether fixed short runs also match successive halving for architecture search, where learning curves may cross more.
- How large the random share and the number of baseline copies should be.
- Whether an unattended batch loop loses quality against an agent that reacts to each result: no direct comparison found.
