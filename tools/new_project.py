"""Scaffold a project from a haharness profile without overwriting existing files, or bring its scripts up to date."""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "project"
LAYERS = {"common", "auto", "lean"}
CLAUDE, CODEX = "claude -p --output-format json --strict-mcp-config", "codex exec -c approval_policy=never --json"
COMMANDS = {  # program: command as a worker, command as a reviewer
    "claude": (f"{CLAUDE} --permission-mode acceptEdits --disable-slash-commands --max-budget-usd 2", f"{CLAUDE} --agent research-verifier --max-budget-usd 1"),
    "codex": (f"{CODEX} --sandbox workspace-write -", f"{CODEX} --sandbox read-only -")}
PROFILES = sorted(p.name for p in TEMPLATES.iterdir() if p.is_dir() and p.name not in LAYERS)


def scaffold(profile: str, target: Path, name: str, lean: bool = False) -> tuple[list[str], list[str]]:
    created, skipped, files = [], [], {}
    for layer in ["common", *([] if profile == "readonly" else ["auto"]), profile, *(["lean"] if lean else [])]:
        root = TEMPLATES / layer
        files |= {p.relative_to(root): p for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}
    for rel, src in files.items():
        dst = target / rel
        if dst.exists():
            skipped.append(rel.as_posix())
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in {".md", ".json", ".jsonl"}:
            dst.write_text(src.read_text(encoding="utf-8").replace("<name>", name), encoding="utf-8")
        else:
            shutil.copy2(src, dst)
        created.append(rel.as_posix())
    return created, skipped


def add_agents(config: Path) -> list[str]:
    """Fill in the commands of the coding agents installed on this machine; the first one is the default."""
    found, text = [name for name in COMMANDS if shutil.which(name)], config.read_text(encoding="utf-8")
    roles = {"agents": {name if i else "default": COMMANDS[name][0] for i, name in enumerate(found)}, "reviewers": {"reviewer": COMMANDS[name][1] for name in found[:1]}}
    for role, commands in roles.items():
        text = text.replace(f'"{role}": {{}}', f'"{role}": ' + json.dumps(commands, indent=4).replace("\n}", "\n  }"))
    config.write_text(text, encoding="utf-8")
    return found


def update(target: Path) -> str:
    """Replace only the scripts a project got from haharness; the old ones go to runs/, and everything the project wrote stays."""
    running = subprocess.run([sys.executable, "-B", "harness/run_queue.py", "status"], cwd=target, capture_output=True, text=True)
    if "runner on" in running.stdout:
        return "the queue is running; update after it ends"
    changed, old = [], target / "runs" / "old-harness" / time.strftime("%Y%m%d-%H%M%S")
    for src in [*sorted((TEMPLATES / "auto" / "harness").glob("*.*")), TEMPLATES / "research" / "tools" / "eval_gate.py"]:
        rel = Path(*src.parts[-2:])
        dst = target / rel
        if rel.parts[0] == "tools" and not dst.exists() or dst.exists() and dst.read_bytes() == src.read_bytes():
            continue
        if dst.exists():
            (old / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, old / rel)
        shutil.copy2(src, dst)
        changed.append(rel.as_posix())
    return f"updated {len(changed)}: {', '.join(changed)}; replaced files are in {old.relative_to(target).as_posix()}" if changed else "already up to date"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=PROFILES)
    ap.add_argument("--update", action="store_true", help="only replace the harness scripts of an existing project")
    ap.add_argument("--name")
    ap.add_argument("--lean", action="store_true", help="add a Lean 4 package for claims that can be proved")
    ap.add_argument("target", type=Path)
    a = ap.parse_args()
    if a.update:
        if not (a.target / "harness" / "run_queue.py").exists():
            ap.error(f"{a.target} has no harness/ yet; add it with --profile")
        print(update(a.target.resolve()))
        return 0
    if not a.profile:
        ap.error("--profile is required for a new project")
    a.target.mkdir(parents=True, exist_ok=True)
    created, skipped = scaffold(a.profile, a.target, a.name or a.target.resolve().name, a.lean)
    print(f"created {len(created)}: " + ", ".join(created))
    if "harness.json" in created:
        print(f"agents found here: {', '.join(add_agents(a.target / 'harness.json')) or 'none'}; next, replace each <fill in ...> in harness.json")
    if skipped:
        print(f"kept existing {len(skipped)}: " + ", ".join(skipped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
