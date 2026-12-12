"""Check claims proved in Lean 4: Spec.<name> is the locked statement, Proof.<name> its proof, and the kernel compares them."""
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
                     r"elab_rules|initialize|builtin_initialize|run_cmd|run_elab|run_meta|skipKernelTC)\b|#eval")
TEXT = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])\'|/-.*?-/|--[^\n]*', re.S)


def escapes(source: str, spec: bool) -> list[str]:
    """Words that can bypass the kernel or redefine the check itself; a locked Spec file may state named axioms."""
    found = {m.group(0) for m in ESCAPES.finditer(TEXT.sub(" ", source))}
    return sorted(found - {"axiom"} if spec else found)


def lake(*args: str, text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([shutil.which("lake") or "lake", *args], cwd=FORMAL, input=text, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def axioms(report: str, name: str) -> set[str] | None:
    if re.search(rf"'Proof\.{re.escape(name)}' does not depend on any axioms", report):
        return set()
    m = re.search(rf"'Proof\.{re.escape(name)}' depends on axioms:\s*\[([^\]]*)\]", report)
    return {a.strip() for a in m.group(1).split(",")} if m else None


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
        return ["lake build failed", *(build.stdout + build.stderr).splitlines()]
    test = "import Spec\nimport Proof\n" + "".join(
        f"example : Prop := Spec.{n}\nexample : Spec.{n} := Proof.{n}\n#print axioms Proof.{n}\n" for n in names)
    r = lake("env", "lean", "--stdin", text=test)
    if r.returncode:
        return ["a proof does not match its locked statement", *(r.stdout + r.stderr).splitlines()]
    for claim in claims:
        used = axioms(r.stdout, claim["theorem"])
        if used is None:
            out.append(f"{claim['theorem']}: no axiom report")
            continue
        out += [f"{claim['theorem']}: rests on '{a}', which the claim does not list under axioms"
                for a in sorted(used - STANDARD - set(claim.get("axioms", [])))]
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
