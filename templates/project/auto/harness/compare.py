"""Compare arms from runs/manifest.jsonl with independent statistical tests, corrected for the number of arms tried."""
import argparse
import json
import sys
from typing import TYPE_CHECKING

from common import ROOT, rows

if TYPE_CHECKING:
    import numpy as np

DRAWS = 20000


def collect(runs: list[dict], spec: dict) -> dict:
    """Finished values per arm and pair, each with its start time, run order and run id."""
    import numpy as np
    cells: dict = {}
    versions: set[str] = set()
    bad_at: set = set()
    pair = spec["pair"] if isinstance(spec["pair"], list) else [spec["pair"]]
    for order, run in enumerate(runs):
        for row in (r for r in run.get("results", []) if run.get("ok")):
            if any(row.get(k) != v for k, v in spec.get("where", {}).items()) or spec["arm"] not in row or any(p not in row for p in pair):
                continue
            key, value = tuple(row[p] for p in pair), row.get(spec["metric"])
            if not isinstance(value, (int, float)) or not np.isfinite(value):
                bad_at.add((row[spec["arm"]], key))
                continue
            versions.add(run.get("code") or "")
            start = run.get("start") if isinstance(run.get("start"), (int, float)) else 0
            cells.setdefault(row[spec["arm"]], {}).setdefault(key, []).append((start, order, run.get("run_id"), value))
    return {"cells": cells, "versions": versions, "bad_at": bad_at, "pair": pair}


def cell_value(entries: list[tuple], mode: str | None) -> float:
    import numpy as np
    if mode in ("first", "last"):
        ordered = sorted(entries, key=lambda e: e[:2])
        return ordered[0 if mode == "first" else -1][3]
    return np.mean([e[3] for e in entries])


def analysis(data: dict, spec: dict, only: list | None = None) -> dict:
    """Paired gains over the baseline, positive when better. Without `only` every arm is compared on the pairs all arms share;
    with it each listed arm is compared on the pairs shared with the baseline alone."""
    import numpy as np
    mode = spec.get("repeats")
    if mode not in (None, "mean", "first", "last"):
        raise ValueError('repeats must be "mean", "first" or "last"')
    base, notes = data["cells"].get(spec["baseline"]), []
    cells = {a: c for a, c in data["cells"].items() if a != spec["baseline"]}
    if only is not None:
        notes += [f"primary arm {a} has no finished runs" for a in only if a not in cells]
        cells = {a: cells[a] for a in only if a in cells}
    if base is None or not cells:
        raise ValueError(f"need finished runs for the baseline {spec['arm']}={spec['baseline']} and at least one other arm")
    if len(data["versions"]) > 1:
        notes.append(f"these runs used {len(data['versions'])} versions of the code; rerun the older ones if the change matters")
    if data["bad_at"]:
        notes.append(f"{len(data['bad_at'])} cell(s) had no finite {spec['metric']}")
    every = {u for c in (base, *data["cells"].values()) for u in c} | {u for _, u in data["bad_at"]}
    show = lambda u: ", ".join(f"{p}={v}" for p, v in zip(data["pair"], u))  # noqa: E731
    why = lambda a, u: f"{a}: " + ("non-finite metric" if (a, u) in data["bad_at"] else "no finished run")  # noqa: E731
    arms = sorted(cells, key=str)
    needs = {a: [spec["baseline"], *(arms if only is None else [a])] for a in arms}
    used = {a: sorted((u for u in base if all(u in (base if n == spec["baseline"] else cells[n]) for n in needs[a])), key=str) for a in arms}
    for a in arms:
        if len(used[a]) < 2:
            raise ValueError("fewer than 2 pairs are shared by every arm; run every arm on the same seeds" if only is None
                             else f"fewer than 2 pairs are shared by the baseline and primary arm {a}")
    short = sorted(str(a) for a, c in cells.items() if len(c.keys() & base.keys()) < len(base))
    if short and only is None:
        notes.append(f"pairs missing for {', '.join(short[:5])}; only {len(used[arms[0]])} pairs shared by every arm are used")
    dups = [(a, u, c[u]) for a, c in (*cells.items(), (spec["baseline"], base)) for u in sorted(c, key=str) if len(c[u]) > 1]
    if dups and mode is None:
        listed = [f"{a}, {show(u)}: {len(e)} values (runs {', '.join(str(x[2]) for x in e) if all(x[2] for x in e) else 'unknown'})" for a, u, e in dups[:5]]
        notes.append(f"repeated runs for the same cell, averaged: {'; '.join(listed)}{f'; +{len(dups) - 5} more' if len(dups) > 5 else ''}; "
                     'set "repeats" to mean, first or last to choose')
    sign = 1 if spec["better"] == "high" else -1
    gains = {a: sign * np.array([cell_value(cells[a][u], mode) - cell_value(base[u], mode) for u in used[a]]) for a in arms}
    repeated = {a: mode is None and any(len(cells[a][u]) > 1 or len(base[u]) > 1 for u in used[a]) for a in arms}
    left = {a: [f"{show(u)} ({', '.join(why(n, u) for n in needs[a] if u not in (base if n == spec["baseline"] else cells[n]))})"
                for u in sorted(every - set(used[a]), key=str)] for a in arms}
    return {"arms": arms, "gains": gains, "notes": notes, "repeated": repeated, "left": left, "used": {a: [show(u) for u in used[a]] for a in arms}}


def holm(raw: "np.ndarray") -> "np.ndarray":
    import numpy as np
    m, order = len(raw), np.argsort(raw)
    out = np.empty(m)
    out[order] = np.minimum(np.maximum.accumulate(raw[order] * (m - np.arange(m))), 1)
    return out


def t_value(mean: "np.ndarray", square: "np.ndarray", n: int) -> "np.ndarray":
    import numpy as np
    spread = np.sqrt(np.maximum(square / n - mean**2, 0) / (n - 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(mean == 0, 0.0, np.abs(mean) / spread)


def tests(gain: "np.ndarray", alpha: float, seed: int = 0, family: int | None = None) -> dict:
    """Three tests that fail in different ways, each corrected over all arms, plus dependence on a single pair.
    family: the number of arms the interval and bootstrap corrections count, when it is larger than the rows given."""
    import numpy as np
    from scipy import stats
    m, n = gain.shape
    k = family or m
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
    low = np.quantile(np.concatenate(boot), alpha / (2 * k), axis=0)
    half = stats.t.isf(alpha / (2 * k), n - 1) * np.sqrt(np.maximum(square / n - mean**2, 0) / (n - 1))
    raw = 2 * stats.t.sf(seen, n - 1)
    without = (gain.sum(1, keepdims=True) - gain) / (n - 1)
    return {"mean": mean, "flip": above / total if exact else (above + 1) / (total + 1), "t": holm(raw), "boot": low, "low": mean - half, "high": mean + half,
            "steady": (without > 0).all(1), "floor": 2 / 2**n}


def run_tests(gains: list["np.ndarray"], alpha: float) -> dict:
    """Arms that share their pairs are tested together; otherwise each is tested alone and corrected for the number of arms."""
    import numpy as np
    if len({len(g) for g in gains}) == 1:
        return tests(np.array(gains), alpha)
    k = len(gains)
    each = [tests(g[None], alpha, family=k) for g in gains]
    out = {key: np.array([r[key][0] for r in each]) for key in each[0] if key != "floor"}
    out["flip"], out["t"] = np.minimum(out["flip"] * k, 1), holm(out["t"])
    return out | {"floor": max(r["floor"] for r in each)}


def judge(runs: list[dict], spec: dict, scope: str | None = None) -> tuple[dict, list[str]]:
    """Per arm: how many of the four checks say it is better than the baseline, and which do not.
    scope "primary" compares the preregistered `primary` arms only; the default is that when the winner is one of them, else every arm."""
    alpha, primary = spec.get("alpha", 0.05), spec.get("primary")
    if primary is not None and (not isinstance(primary, list) or not primary or spec["baseline"] in primary):
        raise ValueError("primary is a list of arms other than the baseline")
    scope = scope or ("primary" if primary and spec.get("winner") in primary else "all")
    found = analysis(collect(runs, spec), spec, primary if scope == "primary" else None)
    arms, notes = found["arms"], found["notes"]
    r = run_tests([found["gains"][a] for a in arms], alpha)
    size = [len(found["gains"][a]) for a in arms]
    if r["floor"] > alpha:
        notes.append(f"{min(size)} pairs cannot show p < {alpha} in the sign-flip test (smallest possible {r['floor']:.3g}); add seeds")
    out = {}
    for i, arm in enumerate(arms):
        up = r["mean"][i] > 0
        checks = {"sign flip": up and r["flip"][i] <= alpha, "t-test": up and r["t"][i] <= alpha,
                  "bootstrap": r["boot"][i] > 0, "no single pair decides": bool(r["steady"][i]),
                  'one value per pair (set "repeats")': not found["repeated"][arm]}
        out[arm] = {"gain": float(r["mean"][i]), "low": float(r["low"][i]), "high": float(r["high"][i]),
                    "flip": float(r["flip"][i]), "t": float(r["t"][i]), "missing": [k for k, v in checks.items() if not v],
                    "pairs": found["used"][arm], "left": found["left"][arm]}
    return out, [f"{len(arms)} {'primary ' if scope == 'primary' else ''}arms, {min(size)}{f'-{max(size)}' * (min(size) != max(size))} pairs", *notes]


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


def show(title: str, arms: dict, notes: list[str], top: int) -> None:
    print(f"{title}: " * bool(title) + "; ".join(notes))
    ranked = sorted(arms.items(), key=lambda x: -x[1]["gain"])
    same = len({(tuple(r["pairs"]), tuple(r["left"])) for r in arms.values()}) == 1
    describe = lambda r: f"pairs used: {', '.join(r['pairs'][:12])}" + (f"; left out: {'; '.join(r['left'][:12])}" if r["left"] else "")  # noqa: E731
    if same:
        print("  " + describe(ranked[0][1]))
    for arm, r in ranked[:top]:
        print(f"{arm}  gain {r['gain']:+.4g} [{r['low']:+.3g}, {r['high']:+.3g}]  flip p={r['flip']:.3g}  t p={r['t']:.3g}  "
              + ("all 4 checks agree" if not r["missing"] else f"not shown by: {', '.join(r['missing'])}"))
        if not same:
            print("    " + describe(r))
    if len(arms) > top:
        print(f"+{len(arms) - top} more arms")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--claims", action="store_true", help="check supported claims that have a compare entry")
    for name in ("metric", "arm", "baseline"):
        ap.add_argument(f"--{name}")
    ap.add_argument("--pair", default="seed", help="comma-separated parameters that pair runs, for example seed,task")
    ap.add_argument("--high", action="store_true", help="higher is better")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--repeats", choices=["mean", "first", "last"], help="what to do with several runs of the same arm and pair")
    ap.add_argument("--primary", help="comma-separated preregistered arms, compared with the baseline on their own pairs")
    a = ap.parse_args()
    runs = rows(ROOT / "runs" / "manifest.jsonl")
    if a.claims:
        claims = [c for c in json.loads((ROOT / "claims.json").read_text(encoding="utf-8"))["claims"]
                  if c.get("compare") and c.get("status") == "supported"]
        remarks: list[str] = []
        found = claim_problems(claims, runs, remarks)
        print("\n".join([*(f"- {p}" for p in found), *(f"note: {r}" for r in remarks)] or [f"{len(claims)} comparison claim(s) confirmed"]))
        return 1 if found else 0
    if not (a.metric and a.arm and a.baseline is not None):
        ap.error("--metric, --arm and --baseline are required")
    def value(text: str) -> object:
        try:
            return json.loads(text)
        except ValueError:
            return text
    spec = {"metric": a.metric, "arm": a.arm, "baseline": value(a.baseline), "pair": a.pair.split(","), "better": "high" if a.high else "low",
            **({"repeats": a.repeats} if a.repeats else {}), **({"primary": [value(x) for x in a.primary.split(",")]} if a.primary else {})}
    try:
        for scope in (["primary"] if a.primary else []) + ["all"]:
            arms, notes = judge(runs, spec, scope)
            show(f"{scope} analysis" if a.primary else "", arms, [*notes, f"gain = improvement over {a.arm}={spec['baseline']}, p values corrected for "
                 + ("the primary arms" if scope == "primary" else "all arms")], a.top)
    except ValueError as e:
        print(f"- {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
