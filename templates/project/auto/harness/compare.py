"""Compare arms from runs/manifest.jsonl with independent statistical tests, corrected for the number of arms tried."""
import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DRAWS = 20000


def table(runs: list[dict], spec: dict) -> tuple[list, "np.ndarray", list[str]]:
    """Paired gains over the baseline, positive when better: one row per arm, one column per pair (seed, task, ...)."""
    import numpy as np
    cells: dict = {}
    versions: set[str] = set()
    bad, pair = 0, spec["pair"] if isinstance(spec["pair"], list) else [spec["pair"]]
    for row, version in ((r, run.get("code")) for run in runs if run.get("ok") for r in run.get("results", [])):
        if any(row.get(k) != v for k, v in spec.get("where", {}).items()) or spec["arm"] not in row or any(p not in row for p in pair):
            continue
        value = row.get(spec["metric"])
        if not isinstance(value, (int, float)) or not np.isfinite(value):
            bad += 1
            continue
        versions.add(version or "")
        cells.setdefault(row[spec["arm"]], {}).setdefault(tuple(row[p] for p in pair), []).append(value)
    base, notes = cells.pop(spec["baseline"], None), []
    if base is None or not cells:
        raise ValueError(f"need finished runs for the baseline {spec['arm']}={spec['baseline']} and at least one other arm")
    if len(versions) > 1:
        notes.append(f"these runs used {len(versions)} versions of the code; rerun the older ones if the change matters")
    if bad:
        notes.append(f"{bad} run(s) had no finite {spec['metric']}")
    units = sorted((u for u in base if all(u in c for c in cells.values())), key=str)
    short = sorted(str(a) for a, c in cells.items() if len(c.keys() & base.keys()) < len(base))
    if short:
        notes.append(f"pairs missing for {', '.join(short[:5])}; only {len(units)} pairs shared by every arm are used")
    if len(units) < 2:
        raise ValueError("fewer than 2 pairs are shared by every arm; run every arm on the same seeds")
    sign = 1 if spec["better"] == "high" else -1
    arms = sorted(cells, key=str)
    mean = lambda c: np.array([np.mean(c[u]) for u in units])  # noqa: E731
    return arms, sign * np.array([mean(cells[a]) - mean(base) for a in arms]), notes


def t_value(mean: "np.ndarray", square: "np.ndarray", n: int) -> "np.ndarray":
    import numpy as np
    spread = np.sqrt(np.maximum(square / n - mean**2, 0) / (n - 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(mean == 0, 0.0, np.abs(mean) / spread)


def tests(gain: "np.ndarray", alpha: float, seed: int = 0) -> dict:
    """Three tests that fail in different ways, each corrected over all arms, plus dependence on a single pair."""
    import numpy as np
    from scipy import stats
    m, n = gain.shape
    rng, mean, square = np.random.default_rng(seed), gain.mean(1), (gain**2).sum(1)
    seen = t_value(mean, square, n)
    exact = n <= 14
    total = 2**n if exact else DRAWS
    above, boot = np.zeros(m), []
    for start in range(0, total, 4096):  # sign flips: the best arm of every flip sets the bar for all arms
        size = min(4096, total - start)
        bits = (np.arange(start, start + size)[:, None] >> np.arange(n)) & 1 if exact else rng.integers(0, 2, (size, n))
        flipped = t_value((bits * 2 - 1) @ gain.T / n, square, n).max(1)
        above += (flipped[:, None] >= seen - 1e-9).sum(0)
    for start in range(0, DRAWS, 4096):
        boot.append(rng.multinomial(n, np.full(n, 1 / n), min(4096, DRAWS - start)) @ gain.T / n)
    low = np.quantile(np.concatenate(boot), alpha / (2 * m), axis=0)
    half = stats.t.isf(alpha / (2 * m), n - 1) * np.sqrt(np.maximum(square / n - mean**2, 0) / (n - 1))
    raw = 2 * stats.t.sf(seen, n - 1)
    order = np.argsort(raw)
    holm = np.empty(m)
    holm[order] = np.minimum(np.maximum.accumulate(raw[order] * (m - np.arange(m))), 1)
    without = (gain.sum(1, keepdims=True) - gain) / (n - 1)
    return {"mean": mean, "flip": above / total if exact else (above + 1) / (total + 1), "t": holm, "boot": low, "low": mean - half, "high": mean + half,
            "steady": (without > 0).all(1), "floor": 2 / 2**n}


def judge(runs: list[dict], spec: dict) -> tuple[dict, list[str]]:
    """Per arm: how many of the four checks say it is better than the baseline, and which do not."""
    alpha = spec.get("alpha", 0.05)
    arms, gain, notes = table(runs, spec)
    r = tests(gain, alpha)
    if r["floor"] > alpha:
        notes.append(f"{gain.shape[1]} pairs cannot show p < {alpha} in the sign-flip test (smallest possible {r['floor']:.3g}); add seeds")
    out = {}
    for i, arm in enumerate(arms):
        up = r["mean"][i] > 0
        checks = {"sign flip": up and r["flip"][i] <= alpha, "t-test": up and r["t"][i] <= alpha,
                  "bootstrap": r["boot"][i] > 0, "no single pair decides": bool(r["steady"][i])}
        out[arm] = {"gain": float(r["mean"][i]), "low": float(r["low"][i]), "high": float(r["high"][i]),
                    "flip": float(r["flip"][i]), "t": float(r["t"][i]), "missing": [k for k, v in checks.items() if not v]}
    return out, [f"{len(arms)} arms, {gain.shape[1]} pairs", *notes]


def claim_problems(claims: list[dict], runs: list[dict], remarks: list[str] | None = None) -> list[str]:
    """Reasons to reject a claim; what a reader should know about a confirmed one goes to remarks."""
    out = []
    for claim in claims:
        try:
            arms, notes = judge(runs, claim["compare"])
            winner = arms.get(claim["compare"].get("winner"))
        except (KeyError, ValueError) as e:
            out.append(f"claim {claim['id']}: {e}")
            continue
        if winner is None:
            out.append(f"claim {claim['id']}: winner '{claim['compare'].get('winner')}' has no finished runs")
        elif winner["missing"]:
            out.append(f"claim {claim['id']}: not confirmed by {', '.join(winner['missing'])} ({'; '.join(notes)}). "
                       "Set status to open or unknown, or add runs; the candidate stays")
        elif remarks is not None:
            remarks += [f"claim {claim['id']}: {n}" for n in notes[1:]]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--claims", action="store_true", help="check supported claims that have a compare entry")
    for name in ("metric", "arm", "baseline"):
        ap.add_argument(f"--{name}")
    ap.add_argument("--pair", default="seed", help="comma-separated parameters that pair runs, for example seed,task")
    ap.add_argument("--high", action="store_true", help="higher is better")
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    path = ROOT / "runs" / "manifest.jsonl"
    runs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []
    if a.claims:
        claims = [c for c in json.loads((ROOT / "claims.json").read_text(encoding="utf-8"))["claims"]
                  if c.get("compare") and c.get("status") == "supported"]
        remarks: list[str] = []
        found = claim_problems(claims, runs, remarks)
        print("\n".join([*(f"- {p}" for p in found), *(f"note: {r}" for r in remarks)] or [f"{len(claims)} comparison claim(s) confirmed"]))
        return 1 if found else 0
    if not (a.metric and a.arm and a.baseline is not None):
        ap.error("--metric, --arm and --baseline are required")
    try:
        base: object = json.loads(a.baseline)
    except ValueError:
        base = a.baseline
    try:
        arms, notes = judge(runs, {"metric": a.metric, "arm": a.arm, "baseline": base, "pair": a.pair.split(","),
                                   "better": "high" if a.high else "low"})
    except ValueError as e:
        print(f"- {e}")
        return 1
    print("; ".join(notes) + f"; gain = improvement over {a.arm}={base}, p values corrected for all arms")
    for arm, r in sorted(arms.items(), key=lambda x: -x[1]["gain"])[:a.top]:
        print(f"{arm}  gain {r['gain']:+.4g} [{r['low']:+.3g}, {r['high']:+.3g}]  flip p={r['flip']:.3g}  t p={r['t']:.3g}  "
              + ("all 4 checks agree" if not r["missing"] else f"not shown by: {', '.join(r['missing'])}"))
    if len(arms) > a.top:
        print(f"+{len(arms) - a.top} more arms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
