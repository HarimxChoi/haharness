"""Check claims proved in Lean 4: Spec.<name> is the locked statement and Proof.<name> must prove exactly that."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORMAL = ROOT / "formal"
STANDARD = {"propext", "Classical.choice", "Quot.sound"}
ESCAPES = re.compile(r"\b(sorry|admit|axiom|native_decide|unsafe|implemented_by|extern|csimp|macro|macro_rules|syntax|elab|"
                     r"elab_rules|by_elab|simproc|dsimproc|initialize|builtin_initialize|run_cmd|run_elab|run_meta|run_tac|skipKernelTC)\b|#eval")
TEXT = re.compile(r'(?<![\w\'])r(#*)".*?"\1|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])\'|/-.*?-/|--[^\n]*', re.S)


def escapes(source: str, spec: bool) -> list[str]:
    """Words that run code while compiling or skip the kernel; a locked Spec file may state named axioms."""
    found = {m.group(0) for m in ESCAPES.finditer(TEXT.sub(" ", source))}
    return sorted(found - {"axiom"} if spec else found)


def lake(*args: str, text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([shutil.which("lake") or "lake", *args], cwd=FORMAL, input=text, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def problems(claims: list[dict]) -> list[str]:
    names = [c["theorem"] for c in claims]
    out = [f"theorem '{n}': use a plain Lean name" for n in names if not re.fullmatch(r"[A-Za-z_][\w']*", n)]
    files = [f for f in FORMAL.rglob("*.lean") if ".lake" not in f.parts] if FORMAL.is_dir() else []
    if not files:
        return [f"{len(names)} claim(s) name a theorem but formal/ has no Lean files (add them with new_project.py --lean)"]
    out += [f"{f.relative_to(ROOT).as_posix()}: '{word}' is not allowed" for f in sorted(files)
            for word in escapes(f.read_text(encoding="utf-8"), f == FORMAL / "Spec.lean")]
    if out:
        return out
    if not shutil.which("lake"):
        return ["Lean is not installed here (lake not found), so nothing was proved; install elan or run this check where it is"]
    build = lake("build", "--no-ansi", "-q")
    if build.returncode:
        noise = ("trace:", "Some required targets", "- ", "error: build failed")
        return ["lake build failed", *(x for x in (build.stdout + build.stderr).splitlines() if x.strip() and not x.startswith(noise))]
    own = [".".join(f.relative_to(FORMAL).with_suffix("").parts) for f in sorted(files) if f.name != "lakefile.lean"]
    r = lake("env", "lean", "--run", str(Path(__file__).with_suffix(".lean")), ",".join(own), *names)
    rows = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]
    if r.returncode or {row["name"] for row in rows} - {"Spec.lean"} != set(names):
        return ["the compiled files could not be compared", *(r.stdout + r.stderr).splitlines()]
    listed = {c["theorem"]: STANDARD | set(c.get("axioms", [])) for c in claims}
    for row in rows:
        out += [f"{row['name']}: {row['problem']}"] if row["problem"] else \
            [f"{row['name']}: rests on '{a}', which the claim does not list under axioms" for a in row["axioms"] if a not in listed[row["name"]]]
    if not out:  # last and slowest: the kernel checks every step again, in case code in a file slipped something past it
        built = [m for m in own if (FORMAL / ".lake" / "build" / "lib" / "lean" / f"{m.replace('.', '/')}.olean").exists()]
        again = lake("env", "leanchecker", *built)
        if again.returncode:
            out = ["the kernel rejects the compiled files", *(again.stdout + again.stderr).splitlines()]
    return out


def main() -> int:
    path = ROOT / "claims.json"
    claims = [c for c in json.loads(path.read_text(encoding="utf-8"))["claims"] if c.get("theorem")] if path.exists() else []
    if not claims:
        print("no claim names a theorem")
        return 0
    found = problems(claims)
    print("\n".join(f"- {p}" for p in found) or f"{len(claims)} theorem(s) proved as stated")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
