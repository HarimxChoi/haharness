# Evaluation

The evaluator owns all scoring. Agents do not edit this directory during a search campaign.

- `hashes.json`: SHA-256 of every scorer and data-prep file and of each split (`python tools/eval_gate.py --write-hashes` once, when the evaluator is frozen).
- `fixtures/`: red-team candidates the scorer must reject or score as expected (passthrough, hidden payload, cached outputs, wrong precision, miscounted budget).
- Splits: search (proxy), selection (scored once per campaign), test (locked; only through `tools/eval_gate.py`).
