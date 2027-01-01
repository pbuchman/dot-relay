"""Exercise the publication check against isolated, fictional Git histories."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


CHECK = Path(__file__).resolve().parents[1] / "scripts" / "check_public.py"
CONTACT = "writer@" + "fictional.invalid.org"
TOKEN = "ghp_" + "x" * 24


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Example Writer")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", CONTACT)
    git("init", "-q")


def git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def scan():
    return subprocess.run([sys.executable, CHECK], text=True, capture_output=True)


def test_commit_emails_allowed_in_full_history(repo):
    git("commit", "--allow-empty", "-m", "First")
    git("commit", "--allow-empty", "-m", "Second")
    assert scan().returncode == 0


@pytest.mark.parametrize("location", ["message", "name", "author", "committer", "file"])
def test_private_data_still_blocked_in_history(repo, monkeypatch, location):
    if location == "file":
        Path("note").write_text(CONTACT)
        git("add", "note")
    with monkeypatch.context() as env:
        if location == "name":
            env.setenv("GIT_AUTHOR_NAME", CONTACT)
        if location in ("author", "committer"):
            env.setenv(f"GIT_{location.upper()}_EMAIL", TOKEN + "@example.org")
        git("commit", "--allow-empty", "-m", CONTACT if location == "message" else "First")
    if location == "file":
        git("rm", "note")
    git("commit", "--allow-empty", "-m", "Second")
    result = scan()
    assert result.returncode == 1
    assert "Review private data" in result.stderr
    assert CONTACT not in result.stderr and TOKEN not in result.stderr
