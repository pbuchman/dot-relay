"""Pack a committed Dot Relay tree and deliver it to an unprivileged user."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
SSH = ("ssh", "-T", "-S", "none", "-o", "BatchMode=yes", "-o", "ForwardAgent=no")


class DeploymentError(Exception):
    pass


def output(*args, env=None, data=None):
    completed = subprocess.run(
        args, cwd=ROOT, env=env, input=data,
        stdin=subprocess.DEVNULL if data is None else None,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if completed.returncode:
        raise DeploymentError(f"{args[0]} failed (exit {completed.returncode})")
    return completed.stdout


def github(repo, endpoint):
    owner = repo.split("/")[0]
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1")
    for key in ("GH_TOKEN", "GITHUB_TOKEN", "GH_DEBUG"):
        env.pop(key, None)
    account = ("--hostname", "github.com", "--user", owner)
    output("gh", "auth", "switch", *account, env=env)
    token = output("gh", "auth", "token", *account, env=env).decode().strip()
    if not token:
        raise DeploymentError("missing GitHub credential")
    pinned = dict(env, GH_TOKEN=token)
    login = output("gh", "api", "user", "--jq", ".login", env=pinned).decode().strip()
    if login != owner:
        raise DeploymentError("GitHub account mismatch")
    return json.loads(output("gh", "api", f"repos/{repo}/{endpoint}", env=pinned))


def authorize(repo, sha, rollback):
    head = github(repo, "git/ref/heads/main")["object"]["sha"]
    if rollback:
        comparison = github(repo, f"compare/{sha}...{head}")
        if comparison["merge_base_commit"]["sha"] != sha or head == sha:
            raise DeploymentError("rollback must select an ancestor of main")
    elif sha != head:
        raise DeploymentError("requested SHA is not the GitHub main tip")
    runs = github(repo, "actions/workflows/ci.yml/runs?"
                  f"branch=main&event=push&head_sha={sha}&per_page=1")["workflow_runs"]
    if not runs or runs[0]["head_sha"] != sha or runs[0]["conclusion"] != "success":
        raise DeploymentError("latest main push CI did not pass for this SHA")
    jobs = github(repo, f"actions/runs/{int(runs[0]['id'])}/jobs?per_page=100")
    if (not jobs["jobs"] or len(jobs["jobs"]) != jobs["total_count"]
            or any(job["conclusion"] != "success" for job in jobs["jobs"])):
        raise DeploymentError("CI jobs incomplete or unsuccessful")


def pack(repo, sha):
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo) or repo.split("/")[1] in (".", ".."):
        raise DeploymentError("expected OWNER/PROJECT")
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise DeploymentError("expected a full lowercase commit SHA")
    origin = output("git", "remote", "get-url", "origin").decode().strip().removesuffix(".git")
    host = "github.com"
    if origin not in (f"https://{host}/{repo}", f"git@{host}:{repo}",
                      f"ssh://git@{host}/{repo}"):
        raise DeploymentError("origin does not match the selected repository")
    git = ("git", "--no-replace-objects")
    paths = ["app", "deploy/systemd", "scripts/release.py", "requirements.lock"]
    if output(*git, "ls-tree", "--name-only", sha, "--", "prompts"):
        paths.append("prompts")
    data = output(*git, "-c", "tar.umask=0022", "archive", "--format=tar", sha, "--", *paths)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        if archive.pax_headers.get("comment") != sha:
            raise DeploymentError("archive does not identify the selected commit")
        for item in archive:
            if not (item.isfile() or item.isdir()) or item.name.startswith("/") or ".." in Path(item.name).parts:
                raise DeploymentError("unsafe archive entry")
    return data


# Only the transfer session accepts stdin. The installer uses a new connection.
TRANSFER = """set -eu
umask 077
stage=$(mktemp -d /tmp/dot-relay.XXXXXXXXXX)
cat > "$stage/package.tar"
printf '%s' "$stage"
"""

INSTALL = r"""set -eu
umask 077
cd "$1"
trap 'rm -rf -- "$1"' EXIT
printf '%s  package.tar\n' "$2" | sha256sum --check --status
tar -xf package.tar
mkdir guard
export BLOCK_LOG="$1/blocked"
for cmd in sudo su pkexec; do
    printf '%s\n' '#!/bin/sh' 'echo "$0" >> "$BLOCK_LOG"' 'exit 126' > "guard/$cmd"
    chmod 700 "guard/$cmd"
done
export PATH="$1/guard:$HOME/.local/bin:$PATH"
rc=0
python3.12 -I scripts/release.py "$3" "$4" </dev/null || rc=$?
if test -e "$BLOCK_LOG"; then
    echo 'Privilege command blocked' >&2
    exit 126
fi
exit "$rc"
"""


def deliver(host, sha, rollback, data):
    if not re.fullmatch(r"(?:[a-zA-Z0-9_][\w.-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        raise DeploymentError("invalid SSH host or alias")
    stage = output(*SSH, host, TRANSFER, data=data).decode()
    if not re.fullmatch(r"/tmp/dot-relay\.[a-zA-Z0-9]{10}", stage):
        raise DeploymentError("unexpected SSH staging directory")
    digest = hashlib.sha256(data).hexdigest()
    action = "--rollback" if rollback else "--sha"
    remote = shlex.join(("sh", "-c", INSTALL, "dot-relay", stage, digest, action, sha))
    result = subprocess.run((*SSH, "-n", host, remote), stdin=subprocess.DEVNULL)
    if result.returncode:
        raise DeploymentError("release unconfirmed, check active SHA and units before retrying")
    print(f"Archive SHA256={digest} privilege attempts=0 (PATH guard)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--host")
    mode.add_argument("--pack-only", type=Path)
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args(argv)
    if args.pack_only and (args.rollback or args.archive):
        parser.error("--archive and --rollback require --host")
    data = pack(args.repo, args.sha)
    if args.pack_only:
        with args.pack_only.open("xb") as file:
            file.write(data)
        print(f"Archive SHA256={hashlib.sha256(data).hexdigest()}")
        return
    if args.archive and args.archive.read_bytes() != data:
        raise DeploymentError("supplied archive differs from the selected commit")
    authorize(args.repo, args.sha, args.rollback)
    deliver(args.host, args.sha, args.rollback, data)


if __name__ == "__main__":
    try:
        main()
    except (DeploymentError, OSError, ValueError, KeyError, tarfile.TarError) as error:
        sys.exit(str(error) if isinstance(error, DeploymentError) else type(error).__name__)
