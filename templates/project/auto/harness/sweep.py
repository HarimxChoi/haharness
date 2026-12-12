"""Turn one sweep row into many jobs: full grid over lists, sampled ranges, or several configs packed into one process."""
import itertools
import math
import random
import re
import warnings


def sampled(space: dict[str, dict], n: int, sampler: str, seed: int) -> list[dict]:
    """Points for {"range": [a, b]}, {"log": [a, b]} and {"int": [a, b]}; sobol and lhs cover the space more evenly."""
    if sampler == "random":
        rng = random.Random(seed)
        unit = [[rng.random() for _ in space] for _ in range(n)]
    else:
        from scipy.stats import qmc
        engine = {"sobol": qmc.Sobol, "lhs": qmc.LatinHypercube}[sampler](d=len(space), seed=seed)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # sobol warns when n is not a power of two; the points are still usable
            unit = engine.random(n).tolist()
    out = []
    for row in unit:
        point = {}
        for (name, spec), u in zip(space.items(), row):
            (kind, (low, high)), = spec.items()
            if kind == "log":
                point[name] = float(f"{math.exp(math.log(low) + u * (math.log(high) - math.log(low))):.6g}")
            elif kind == "int":
                point[name] = min(int(low + u * (high - low + 1)), high)
            else:
                point[name] = float(f"{low + u * (high - low):.6g}")
        out.append(point)
    return out


def fill(text: str, params: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), text)


def problems(row: dict) -> list[str]:
    space, out = row.get("sweep"), []
    if row.get("best_of") is not None:
        ok = row.get("task") and not row.get("plans") and isinstance(row["best_of"], int) and 2 <= row["best_of"] <= 16
        return [] if ok and row.get("score") and row.get("better") in ("low", "high") else \
            ["best_of (2 to 16) needs a task, score (a command that prints a number) and better (low or high)"]
    if space is None:
        return [] if not row.get("pack") else ["pack needs a sweep"]
    if not isinstance(space, dict) or not space or row.get("task"):
        return ["sweep must name parameters of a run command"]
    ranges = {k: v for k, v in space.items() if isinstance(v, dict)}
    for name, spec in space.items():
        if isinstance(spec, list) and spec:
            continue
        ok = isinstance(spec, dict) and len(spec) == 1 and set(spec) <= {"range", "log", "int"} \
            and len(next(iter(spec.values()))) == 2 and next(iter(spec.values()))[0] < next(iter(spec.values()))[1]
        if not ok or (spec.get("log") and spec["log"][0] <= 0):
            out.append(f"sweep.{name}: use a list, or one of range, log, int with [low, high]")
    if ranges and not (isinstance(row.get("samples"), int) and row["samples"] > 0):
        out.append("sweep with a range needs samples")
    if row.get("sampler", "sobol") not in ("sobol", "lhs", "random"):
        out.append("sampler must be sobol, lhs or random")
    if row.get("pack"):
        if not (isinstance(row["pack"], int) and row["pack"] > 1) or "{configs}" not in str(row.get("run")):
            out.append("pack must be above 1 and run must read {configs}, a JSON list of parameter sets")
    else:
        out += [f"run does not use {{{k}}}, so every value would repeat the same work" for k in space
                if f"{{{k}}}" not in str(row.get("run"))]
    return out


def expand(row: dict) -> list[dict]:
    """Jobs for one queue row; a row without a sweep stays one job."""
    if row.get("best_of"):
        base = {k: v for k, v in row.items() if k not in ("best_of", "agent")} | {"group": row["id"], "params": []}
        team = row["agent"] if isinstance(row.get("agent"), list) else [row["agent"]] if row.get("agent") else [None]
        racers = [{**base, "id": f"{row['id']}-{i + 1}", "candidate": True, **({"agent": a} if (a := team[i % len(team)]) else {})}
                  for i in range(row["best_of"])]
        final = {k: v for k, v in base.items() if k not in ("task", "score", "needs", "show")}
        return [*racers, {**final, "pick": [r["id"] for r in racers], "after": [r["id"] for r in racers], "retries": 0}]
    base = {k: v for k, v in row.items() if k not in ("sweep", "samples", "sampler", "sampler_seed", "pack")}
    if not row.get("sweep"):
        params = row.get("params", {})
        return [{**base, "group": row.get("group", row["id"]), "params": [params] if params else [],
                 **({"run": fill(row["run"], params)} if row.get("run") else {})}]
    lists = {k: v for k, v in row["sweep"].items() if isinstance(v, list)}
    ranges = {k: v for k, v in row["sweep"].items() if isinstance(v, dict)}
    points = sampled(ranges, row["samples"], row.get("sampler", "sobol"), row.get("sampler_seed", 0)) if ranges else [{}]
    grid = [dict(zip(lists, values)) for values in itertools.product(*lists.values())]
    configs = [{**row.get("params", {}), **p, **g} for p in points for g in grid]
    size = row.get("pack", 1)
    chunks = [configs[i:i + size] for i in range(0, len(configs), size)]
    out = []
    for i, chunk in enumerate(chunks, 1):
        name = f"{row['id']}-{i:0{len(str(len(chunks)))}d}"
        values = {"configs": f"runs/jobs/{name}/params.json"} if row.get("pack") else chunk[0]
        out.append({**base, "id": name, "group": row["id"], "params": chunk, "run": fill(row["run"], values)})
    return out
