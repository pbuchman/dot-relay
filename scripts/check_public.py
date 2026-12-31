"""Check the index, reachable Git objects and local Markdown links before sharing."""
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

def git(*args):
    return subprocess.check_output(["git", *args])

banned = re.compile(rb"(?i)(?:[\w.+-]+@(?!(?:users\.noreply\.github\.com|example\.(?:org|com|net)|[\w.-]+\.(?:invalid|test))\b)[\w-]+(?:\.[\w-]+)+\b|(?-i:/Users/)[^ /\n]+/|\btail[a-f0-9]{5,}\.ts\.net|\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:ghp_|github_pat_|AIza|GOCSPX-|ya29\.|1//)[\w.-]{16,})")
unsafe = re.compile(r"(?i)(?:^|/)(?:\.env|\.venv|__pycache__|.*\.(?:env|pem|key|db|log|sqlite\d*|p12|pfx)|.*(?:token|secret|oauth).*\.json)(?:$|/)")

def check(label, data):
    if b"\0" not in data and banned.search(data):
        raise SystemExit(f"Review private data in {label}")

seen = set()
def inspect(oid, path):
    if unsafe.search(path):
        raise SystemExit(f"Unsafe file name in {oid[:12]}")
    if oid in seen:
        return
    seen.add(oid)
    check(oid[:12], git("cat-file", "blob", oid))

for row in git("ls-files", "-s").decode().splitlines():
    info, path = row.split("\t", 1)
    inspect(info.split()[1], path)

if git("rev-list", "--all"):
    # GitHub assigns its synthetic, unmerged PR test commit an account email.
    # This object is never published on a branch. Check both parents and all
    # branch commits. Keep checking the entire merged file tree below.
    synthetic = None
    if os.getenv("GITHUB_EVENT_NAME") == "pull_request":
        head = git("rev-parse", "HEAD").decode().strip()
        parents = git("show", "-s", "--format=%P", head).decode().split()
        if (head == os.getenv("GITHUB_SHA") and len(parents) == 2
                and git("show", "-s", "--format=%s", head).decode().strip()
                == f"Merge {parents[1]} into {parents[0]}"):
            synthetic = head.encode()
    fields = git("log", "--all", "-z", "--format=%H%x00%an <%ae> %cn <%ce> %B").split(b"\0")
    if fields.pop() != b"":
        raise SystemExit("Cannot read Git history")
    for oid, record in zip(fields[::2], fields[1::2], strict=True):
        if oid != synthetic:
            check("commit metadata", record.replace(b"GitHub <noreply" b"@github.com>", b"GitHub"))
    for row in git("rev-list", "--objects", "--all").decode().splitlines():
        oid, _, path = row.partition(" ")
        if path and oid not in seen and git("cat-file", "-t", oid).strip() == b"blob":
            inspect(oid, path)

tracked = set(git("ls-files").decode().splitlines())
for name in git("ls-files", "*.md").decode().splitlines():
    doc = Path(name)
    for link in re.findall(r"\]\(([^ )]+)", git("show", ":" + name).decode()):
        if "://" in link or link.startswith(("mailto:", "#")):
            continue
        target = (doc.parent / unquote(link.partition("#")[0])).resolve()
        if not target.is_relative_to(Path.cwd()) or (str(target.relative_to(Path.cwd())) not in tracked
                and not any(f.startswith(str(target.relative_to(Path.cwd())) + "/") for f in tracked)):
            raise SystemExit(f"Check relative link in {doc} to {link}")
print(f"Verified {len(seen)} Git blobs, authors and local documentation links.")
