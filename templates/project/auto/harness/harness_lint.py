"""Check harness.json and claims.json: the project fills in lanes, limits and checks; this file enforces the fixed core."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ("eval", "harness", "runs", "claims.json", "harness.json", "formal/Spec.lean", "tools/eval_gate.py")
STATUS = ("open", "supported", "unsupported", "unknown")


def clean(path: object) -> str | None:
    """Project-relative path in one spelling, or None when it is not a plain relative path."""
    if not isinstance(path, str) or re.search(r"[*?\[\]<>:]", path):
        return None
    parts = [p for p in path.replace("\\", "/").casefold().split("/") if p not in ("", ".")]
    return None if not parts or ".." in parts or path[:1] in "/\\" else "/".join(parts)


def overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(f"{b}/") or b.startswith(f"{a}/")


def placeholders(value: object, where: str = "") -> list[str]:
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in placeholders(v, f"{where}.{k}".lstrip("."))]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in placeholders(v, f"{where}[{i}]")]
    return [where] if isinstance(value, str) and "<fill in" in value else []


def positive(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def lane_problems(config: dict) -> list[str]:
    out, owned, protected = [], [], []
    for raw in [*CORE, *config.get("protected", [])]:
        path = clean(raw)
        if path is None:
            out.append(f"protected '{raw}': use a plain path inside the project")
        else:
            protected.append(path)
    lanes = config.get("lanes") or []
    ids = [lane.get("id") for lane in lanes]
    if not lanes:
        out.append("lanes: name at least one")
    if len(set(ids)) != len(ids) or not all(ids):
        out.append("lanes: give every lane its own id")
    if len(lanes) > 1 and not str(config.get("why_split", "")).strip():
        out.append("why_split: say which parts are independent, or use one lane")
    for lane in lanes:
        name, asked = lane.get("id"), lane.get("agent") or []
        out += [f"lane {name}: agent '{a}' is not in agents" for a in ([asked] if isinstance(asked, str) else asked) if a not in config.get("agents", {})]
        for raw in lane.get("writes") or [None]:
            if placeholders(raw, "."):
                continue
            path = clean(raw)
            if path is None:
                out.append(f"lane {name}: writes '{raw}' must be a plain path inside the project")
                continue
            out += [f"lane {name}: '{raw}' is protected" for p in protected if overlap(path, p)][:1]
            out += [f"lanes {other} and {name}: both write '{raw}'; give it to one lane"
                    for other, p in owned if other != name and overlap(path, p)][:1]
            owned.append((name, path))
    return out


def check_problems(config: dict) -> list[str]:
    checks, out = config.get("checks") or [], []
    ids = [c.get("id") for c in checks]
    if len(set(ids)) != len(ids) or not all(re.fullmatch(r"[\w-]+", str(i)) for i in ids):
        out.append("checks: give every check its own id (letters, digits, - and _)")
    stages = [c.get("stage", 0) for c in checks]
    if stages != sorted(stages):
        out.append("checks: list them by stage, cheapest first; checks with the same stage run side by side")
    for check in checks:
        if bool(check.get("run")) == bool(check.get("ask")):
            out.append(f"check {check.get('id')}: give either run (a command) or ask (a question for a reviewer)")
        if check.get("ask") and not (check.get("by") and check.get("inputs")):
            out.append(f"check {check.get('id')}: a review needs by and inputs")
        out += [f"check {check.get('id')}: input '{i}' must be a plain path inside the project"
                for i in check.get("inputs", []) if clean(i) is None]
    asks = [c.get("stage", 0) for c in checks if c.get("ask")]
    if asks and max((c.get("stage", 0) for c in checks if c.get("run")), default=-1) >= min(asks):
        out.append("checks: give reviews a later stage than every command, so reviewers only read work that passes the scripts")
    return out


def resource_problems(config: dict) -> list[str]:
    have = config.get("resources", {})
    out = [f"resources.{k}: not known; use gpus, gpu_gb, gpu_other_gb, cpus or slots" for k in have
           if k not in ("gpus", "gpu_gb", "gpu_other_gb", "cpus", "slots")]
    if not all(isinstance(g, int) and g >= 0 for g in have.get("gpus", [])):
        out.append("resources.gpus: list the GPU numbers this project may use, for example [0]")
    numbers = {k: have[k] for k in ("gpu_gb", "gpu_other_gb", "cpus") if k in have}
    return out + [f"{k}: use a number above zero" for k, v in {**numbers, **have.get("slots", {}), **config.get("limits", {})}.items()
                  if not positive(v)]


def claim_problems(claims: list[dict], runs: list[dict], checks: list[dict]) -> list[str]:
    out, good = [], {r.get("run_id") for r in runs if r.get("ok")}
    ids, known = [c.get("id") for c in claims], {c.get("id") for c in checks}
    if len(set(ids)) != len(ids) or not all(ids):
        out.append("claims: give every claim its own id")
    for claim in claims:
        name = claim.get("id")
        if claim.get("status") not in STATUS:
            out.append(f"claim {name}: status must be one of {', '.join(STATUS)}")
        if claim.get("check") and claim["check"] not in known:
            out.append(f"claim {name}: check '{claim['check']}' is not in harness.json")
        spec = claim.get("compare")
        if spec and not (all(spec.get(k) is not None for k in ("metric", "arm", "baseline", "winner", "pair")) and spec.get("better") in ("low", "high")):
            out.append(f"claim {name}: compare needs metric, better (low or high), arm, baseline, winner and pair")
        if claim.get("status") == "supported":
            if not any(claim.get(k) for k in ("run_ids", "compare", "theorem", "check")):
                out.append(f"claim {name}: supported without run_ids, compare, theorem or check")
            out += [f"claim {name}: run '{r}' is not a finished run in runs/manifest.jsonl"
                    for r in claim.get("run_ids") or [] if r not in good]
    return out


def problems(config: dict, claims: list[dict] | None = None, runs: list[dict] | None = None) -> list[str]:
    out = [] if config.get("schema") == "harness.v1" else ["schema: expected harness.v1"]
    out += [f"{where}: fill in for this project" for where in placeholders(config)]
    for share in config.get("share", []):
        path, closed = clean(share), [p for raw in [*CORE, *config.get("protected", [])] if (p := clean(raw))]
        if path is None:
            out.append(f"share: '{share}' must be a plain path inside the project")
        elif any(overlap(path, p) for p in closed):
            out.append(f"share: '{share}' is protected, and agents can write to shared folders")
    out += [f"agents.{k}: give the command that reads a prompt on stdin" for k, v in config.get("agents", {}).items() if not v]
    reviewers = set(config.get("reviewers", {})) & {lane.get("id") for lane in config.get("lanes") or []}
    out += [f"reviewers.{name}: a lane cannot review its own work" for name in sorted(reviewers)]
    return out + resource_problems(config) + lane_problems(config) + check_problems(config) + \
        claim_problems(claims or [], runs or [], config.get("checks") or [])


def main() -> int:
    claims, runs = ROOT / "claims.json", ROOT / "runs" / "manifest.jsonl"
    found = problems(json.loads((ROOT / "harness.json").read_text(encoding="utf-8")),
                     json.loads(claims.read_text(encoding="utf-8"))["claims"] if claims.exists() else [],
                     [json.loads(r) for r in runs.read_text(encoding="utf-8").splitlines() if r.strip()] if runs.exists() else [])
    print("\n".join(f"- {p}" for p in found) or "harness ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
