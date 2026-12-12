"""Scaffold a project from a haharness profile without overwriting existing files."""
import argparse
import shutil
import sys
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "project"
LAYERS = {"common", "auto", "lean"}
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=PROFILES, required=True)
    ap.add_argument("--name")
    ap.add_argument("--lean", action="store_true", help="add a Lean 4 package for claims that can be proved")
    ap.add_argument("target", type=Path)
    a = ap.parse_args()
    a.target.mkdir(parents=True, exist_ok=True)
    created, skipped = scaffold(a.profile, a.target, a.name or a.target.resolve().name, a.lean)
    print(f"created {len(created)}: " + ", ".join(created))
    if skipped:
        print(f"kept existing {len(skipped)}: " + ", ".join(skipped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
