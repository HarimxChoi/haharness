"""Block publishing personal or secret material: emails, user paths, IPs, tokens, cloud IDs and private terms."""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ALLOW_MARK = "sanitize: allow"
ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "users.noreply.github.com")
PATTERNS = {
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b"),
    "windows user path": re.compile(r"\b[A-Za-z]:[\\/]+Users[\\/]+(?![<{%$]|Public\b|Default\b)[^\\/\s\"'`]+", re.I),
    "posix home path": re.compile(r"(?<![\w.])/(home|Users)/(?![<{$])[A-Za-z0-9_.-]+"),
    "git-bash user path": re.compile(r"(?<![\w.])/[a-z]/Users/(?![<{$])[^/\s]+", re.I),
    "data-drive path": re.compile(r"(?<![\w$])[D-Z]:[\\/][^\s\"'`]+"),
    "ip address": re.compile(r"\b(?!(?:127|0|255)\.)(?:\d{1,3}\.){3}\d{1,3}\b"),
    "bearer token": re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}"),
    "provider key": re.compile(r"\b(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9-]{20,}"
                               r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[abpr]-[A-Za-z0-9-]{10,})\b"),
    "private key": re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "assigned secret": re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']"),
    "cloud object id": re.compile(r"\b1(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{32}\b"),
}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".gz", ".ico", ".woff", ".woff2"}


def denylist() -> list[str]:
    path = Path(os.environ.get("HAHARNESS_DENYLIST", Path.home() / ".haharness" / "denylist.txt"))
    if not path.is_file():
        return []
    return [t.strip().lower() for t in path.read_text(encoding="utf-8").splitlines()
            if t.strip() and not t.lstrip().startswith("#")]


def files(root: Path) -> list[Path]:
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True)
    if r.returncode == 0:
        return [root / f for f in r.stdout.splitlines() if (root / f).is_file()]
    return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def scan_text(text: str, terms: list[str]) -> list[tuple[int, str]]:
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        if ALLOW_MARK in line:
            continue
        for name, rx in PATTERNS.items():
            for m in rx.finditer(line):
                if name == "email" and m.group(0).lower().endswith(ALLOWED_EMAIL_DOMAINS):
                    continue
                found.append((n, name))
        low = line.lower()
        found += [(n, "private term") for t in terms if t in low]
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", nargs="?", type=Path, default=Path.cwd())
    a = ap.parse_args()
    terms, bad = denylist(), 0
    for f in files(a.root):
        if f.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, name in scan_text(text, terms):
            print(f"{f.relative_to(a.root).as_posix()}:{n}: {name}")
            bad += 1
    print(f"sanitize: {bad} finding(s); private terms loaded: {len(terms)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
