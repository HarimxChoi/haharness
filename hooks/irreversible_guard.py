"""PreToolUse (shell): block irreversible deletion, sync-with-delete and history rewrites unless an approval names the exact path."""
import json
import re
import sys
from collections.abc import Iterator
from datetime import datetime, timezone

from _common import APPROVALS, block, command_of, read_input

GIT = r"\bgit(\.exe)?(\s+(-c\s+\S+|-\S+))*\s+"
PATTERNS = [
    r"\brclone\s+(delete|deletefile|purge|rmdirs?|move|moveto|sync|dedupe|cleanup)\b",
    r"\baws\s+s3\s+(rm|rb)\b|\baws\s+s3\s+sync\b.*--delete",
    r"\bgsutil\s+(-m\s+)?(rm|rb)\b|\bgcloud\s+storage\s+(rm|buckets\s+delete)\b",
    r"\bazcopy\s+(remove|sync\b.*--delete-destination)",
    r"(?<![-\w])rm\b(?=.*\s-(\w*r|-recursive))(?=.*\s-(\w*f|-force))",
    r"\bshutil\.rmtree\b|\bRemove-Item\b.*-Recurse|\b(rd|rmdir)\s+/s\b|\bdel\s+/s\b",
    GIT + r"(push\b.*\s(-f\b|--force|--delete|[:+]\S)|reset\b.*--hard|clean\s+-[a-z]*[dfx]|branch\b.*\s(?-i:-D)\b|filter-(branch|repo)\b|stash\s+clear\b)",
    r"\b(mkfs(\.\w+)?|diskpart|format\s+[a-z]:)|\bdd\s+if=.*\bof=/dev/",
    r"\bdocker\s+(system|volume|image)\s+prune\b",
]
DELETES = re.compile(r"[$({`]*(.*/)?(rm|rmdir|rd|del|remove-item)(\.exe)?", re.I)
TALKS = re.compile(rf"(echo|printf|grep|rg|findstr|select-string|write-\w+|gh)\b|{GIT}(commit|log|grep|show|diff|tag)\b", re.I)
RUNS_TEXT = re.compile(r"\|\s*(\w+/)*(ba|z|da)?sh\b|\bxargs\b")
TOKENS = re.compile(r"""(\#[^\n]*)|([;|&\n]+)|((?:"[^"]*"|'[^']*'|[^\s;|&"'])+)|[^\S\n]+|.""", re.S)
WRITTEN = re.compile(r"""^([^\n]*\b(?:cat|tee)\b[^\n]*<<-?\s*(["']?)(\w+)\2[^\n]*\n).*?^\s*\3\s*$""", re.S | re.M)


def commands(text: str) -> Iterator[list[str]]:
    """Words of each single command, without comments; quoted text with spaces is also read as a command, as ssh and bash -c do."""
    found: list[list[str]] = [[]]
    for _, stop, word in TOKENS.findall(text):
        if stop:
            found.append([])
        elif word:
            found[-1].append(re.sub(r""""([^"]*)"|'([^']*)'""", r"\1\2", word))
    for inner in re.findall(r"\$\(([^()]*)\)", text):
        yield from commands(inner)
    for words in found:
        yield words
        if not TALKS.match(plain(words)) or RUNS_TEXT.search(text):
            for word in words:
                if re.search(r"\s", word) and word != text:
                    yield from commands(word)


def plain(words: list[str]) -> str:
    return " ".join("_" if re.search(r"\s", w) else w for w in words)


def same(path: str) -> str:
    return path.replace("\\", "/").rstrip("/)`}")


def approvals() -> set[str]:
    """Approved paths that have not expired; a record that cannot be read approves nothing."""
    out: set[str] = set()
    for f in APPROVALS.glob("*.json") if APPROVALS.is_dir() else []:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            until = datetime.fromisoformat((rec.get("expires_utc") or "9999-01-01").replace("Z", "+00:00"))
            if rec.get("status") == "approved" and until.replace(tzinfo=until.tzinfo or timezone.utc) > datetime.now(timezone.utc):
                out |= {same(p) for p in rec.get("exact_paths", []) if p}
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return out


def approved(words: list[str], paths: set[str]) -> bool:
    """A delete command may name only approved paths; any other command must name one as a whole."""
    verb = next((i for i, w in enumerate(words) if DELETES.fullmatch(w)), None)
    if verb is not None:
        targets = [w for w in words[verb + 1:] if not re.match(r"-|/\w$", w)]
        return bool(targets) and all(same(t) in paths for t in targets)
    return any(re.search(rf"(?<![\w./:-]){re.escape(p)}(?![\w./-])", same(" ".join(words))) for p in paths)


def main() -> int:
    for words in commands(WRITTEN.sub(r"\1", command_of(read_input()))):
        text = plain(words)
        if not TALKS.match(text) and any(re.search(p, text, re.I) for p in PATTERNS) and not approved(words, approvals()):
            return block("Blocked an irreversible command. Ask the user for explicit, path-specific approval, then "
                         f"record it as {APPROVALS}/<id>.json with status 'approved' and the exact paths "
                         "(optional expires_utc), and retry. A delete command may name only approved paths.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
