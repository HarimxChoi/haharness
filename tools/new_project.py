"""Scaffold a project from a haharness profile without overwriting existing files."""
import argparse
import shutil
import sys
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "project"
PROFILES = sorted(p.name for p in TEMPLATES.iterdir() if p.is_dir() and p.name != "common")


def scaffold(profile: str, target: Path, name: str) -> tuple[list[str], list[str]]:
    created, skipped = [], []
    for src_root in (TEMPLATES / "common", TEMPLATES / profile):
        for src in sorted(src_root.rglob("*")):
            if not src.is_file() or "__pycache__" in src.parts:
                continue
            dst = target / src.relative_to(src_root)
            if dst.exists():
                skipped.append(dst.relative_to(target).as_posix())
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.suffix in {".md", ".json", ".jsonl"}:
                dst.write_text(src.read_text(encoding="utf-8").replace("<name>", name), encoding="utf-8")
            else:
                shutil.copy2(src, dst)
            created.append(dst.relative_to(target).as_posix())
    return created, skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=PROFILES, required=True)
    ap.add_argument("--name")
    ap.add_argument("target", type=Path)
    a = ap.parse_args()
    a.target.mkdir(parents=True, exist_ok=True)
    created, skipped = scaffold(a.profile, a.target, a.name or a.target.resolve().name)
    print(f"created {len(created)}: " + ", ".join(created))
    if skipped:
        print(f"kept existing {len(skipped)}: " + ", ".join(skipped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
