"""Install a reviewed Dot Relay archive under the invoking Linux user's home."""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parents[1]
ROOT = Path.home() / ".local/lib/dot-relay"
STATE = Path.home() / ".local/state/dot-relay"
CONFIG = Path.home() / ".config/dot-relay/runtime.env"
UNITS = Path.home() / ".config/systemd/user"
WEB = "dot-relay-web.service"
TIMERS = ("dot-relay-scheduler.timer", "dot-relay-monitor.timer")
FILES = (WEB, *TIMERS, "dot-relay-scheduler.service", "dot-relay-monitor.service")


class ReleaseError(Exception):
    pass


def private(path, directory=False):
    info = path.lstat()
    expected = (stat.S_IFDIR | 0o700) if directory else (stat.S_IFREG | 0o600)
    if (info.st_uid != os.getuid() or info.st_mode != expected
            or (not directory and info.st_nlink != 1) or path.resolve() != path):
        raise ReleaseError(f"unsafe ownership, type or mode for {path.name}")


def run(stage, *args):
    try:
        subprocess.run(
            args, check=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, OSError):
        raise ReleaseError(f"{stage} failed") from None


def control(action, *names):
    run(f"systemctl {action}", "systemctl", "--user", "--no-ask-password", action, *names)


def build(directory):
    python = directory / ".venv/bin/python"
    lock = directory / "requirements.lock"
    if shutil.which("uv"):
        run("uv venv", "uv", "venv", "--no-python-downloads", "--python",
            sys.executable, directory / ".venv")
        run("uv install", "uv", "pip", "install", "--python", python, "--require-hashes", "-r", lock)
    else:
        run("venv (install Python venv support or uv)", sys.executable,
            "-m", "venv", directory / ".venv")
        run("pip install", python, "-m", "pip", "--disable-pip-version-check",
            "--no-input", "install", "--require-hashes", "-r", lock)
    run("dependency check", python, "-c", "import uvicorn")


def release(sha):
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ReleaseError("expected a full lowercase commit SHA")
    return ROOT / "releases" / sha


def manifest(root, *, installed=False):
    """Hash the deployed payload, including directory names and unexpected files."""
    result = {}

    def visit(path):
        relative = path.relative_to(root)
        if path.is_symlink():
            raise ReleaseError("symlink in release payload")
        if path.is_dir():
            if path.name != "__pycache__":
                result[relative] = None
            for child in path.iterdir():
                visit(child)
        elif path.is_file():
            if path.parent.name == "__pycache__" and path.suffix == ".pyc":
                return
            result[relative] = hashlib.sha256(path.read_bytes()).digest()
        else:
            raise ReleaseError("invalid release payload entry")

    if installed:
        for path in root.iterdir():
            if path.name in (".venv", "release.env", "payload.sha256") and not path.is_symlink():
                continue
            visit(path)
    else:
        for folder in ("scripts", "deploy"):
            if (root / folder).is_symlink():
                raise ReleaseError("symlink in archive")
            result[Path(folder)] = None
        for member in ("app", "deploy/systemd", "scripts/release.py", "requirements.lock"):
            visit(root / member)
        prompts = root / "prompts"
        if prompts.exists() or prompts.is_symlink():
            visit(prompts)
    return result


def fingerprint(payload):
    rows = [(str(path), digest.hex() if digest else None) for path, digest in sorted(payload.items())]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def check_installed(target):
    marker = target / "release.env"
    if (target.is_symlink() or marker.is_symlink() or not marker.is_file()
            or marker.read_text() != f"DOT_RELAY_SHA={target.name}\n"
            or not all((target / "deploy/systemd" / name).is_file() for name in FILES)):
        raise ReleaseError("incomplete release")
    payload = manifest(target, installed=True)
    tag = target / "payload.sha256"
    if tag.is_symlink() or not tag.is_file() or tag.read_text() != fingerprint(payload):
        raise ReleaseError("installed release has changed")
    return payload


def prepare(target, rollback):
    if target.is_symlink() or target.resolve() == SOURCE:
        raise ReleaseError("expected separate archive and release directories")
    if rollback and not target.exists():
        raise ReleaseError("selected release is not installed")
    expected = manifest(SOURCE)
    if not target.exists():
        # A virtual environment embeds its absolute path. Build in place
        # under the deployment lock and write the completion marker last.
        target.mkdir()
        try:
            for relative, digest in expected.items():
                if digest is None:
                    (target / relative).mkdir()
                else:
                    shutil.copyfile(SOURCE / relative, target / relative)
            build(target)
            (target / "payload.sha256").write_text(fingerprint(expected))
            (target / "release.env").write_text(f"DOT_RELAY_SHA={target.name}\n")
        except BaseException:
            shutil.rmtree(target)
            raise
    if check_installed(target) != expected:
        raise ReleaseError("release payload differs from verified archive")


def schema(target):
    run("database initialization", "systemd-run", "--user", "--wait", "--collect",
        "--quiet", "--property=UMask=0077", "--property=StandardOutput=null",
        "--property=StandardError=null", f"--property=WorkingDirectory={target}",
        f"--property=EnvironmentFile={CONFIG}",
        f"--property=EnvironmentFile={target / 'release.env'}",
        target / ".venv/bin/python", "-m", "app.database", "init")


def healthy(sha):
    address = Path(os.environ["XDG_RUNTIME_DIR"]) / "dot-relay/web.sock"
    connection = http.client.HTTPConnection("localhost", timeout=1)
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(1)
            sock.connect(str(address))
            connection.sock = sock
            connection.request("GET", "/healthz")
            response = connection.getresponse()
            result = json.loads(response.read(8192))
            return (response.status == 200 and isinstance(result, dict)
                    and result.get("ok") is True and result.get("sha") == sha)
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def activate(target):
    UNITS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        link = Path(temp) / "current"
        link.symlink_to(target)
        link.replace(ROOT / "current")
    with tempfile.TemporaryDirectory(dir=UNITS) as temp:
        for name in FILES:
            source = target / "deploy/systemd" / name
            shutil.copyfile(source, Path(temp) / name)
            (Path(temp) / name).replace(UNITS / name)
    control("daemon-reload")
    control("restart", WEB)
    deadline = time.monotonic() + 25
    while not healthy(target.name):
        if time.monotonic() >= deadline:
            raise ReleaseError("local health or SHA check failed")
        time.sleep(0.5)
    control("enable", WEB, *TIMERS)
    control("restart", *TIMERS)
    for name in (WEB, *TIMERS):
        control("is-active", name)


def deploy(target, rollback):
    current = ROOT / "current"
    previous = current.resolve(strict=True) if current.is_symlink() else None
    if previous:
        if previous != release(previous.name):
            raise ReleaseError("unexpected current release path")
        if previous != target:
            check_installed(previous)
    elif current.exists():
        raise ReleaseError("current must be a release symlink")
    prepare(target, rollback)
    with lock_file("worker.lock") as worker:
        fcntl.flock(worker, fcntl.LOCK_EX)
        schema(target)
        try:
            activate(target)
        except BaseException:
            if previous:
                check_installed(previous)
                activate(previous)
                print(f"Restored {previous.name}", file=sys.stderr)
            else:
                control("disable", "--now", WEB, *TIMERS)
                current.unlink(missing_ok=True)
            raise
    print(f"Verified {target.name} previous={previous.name if previous else 'none'}")


def lock_file(name):
    fd = os.open(STATE / name, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    return os.fdopen(fd, "w")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--sha")
    action.add_argument("--rollback")
    args = parser.parse_args()
    target = release(args.sha if args.sha is not None else args.rollback)
    if (sys.platform != "linux" or os.getuid() == 0 or sys.version_info < (3, 12)
            or not os.environ.get("XDG_RUNTIME_DIR")):
        raise ReleaseError("requires Linux, a non-root user session and Python 3.12+")
    os.umask(0o077)
    private(CONFIG.parent, True)
    private(CONFIG)
    for directory in (STATE, ROOT, ROOT / "releases"):
        directory.mkdir(parents=True, exist_ok=True)
        private(directory, True)
    with lock_file("deploy.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy(target, args.rollback is not None)


if __name__ == "__main__":
    try:
        main()
    except ReleaseError as exc:
        sys.exit(str(exc))
    except OSError as exc:
        sys.exit(f"Deployment filesystem error ({exc.errno})")
