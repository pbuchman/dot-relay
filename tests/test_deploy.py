"""Offline Mac launcher checks. All Git, GitHub and SSH operations are mocked."""

import hashlib
import io
import os
from pathlib import Path
import shlex
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts import deploy


SHA = "a" * 40
REPO = "example/dot-relay"
ARGS = ["--repo", REPO, "--sha", SHA]


def archive(link=False):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w", pax_headers={"comment": SHA}) as package:
        item = tarfile.TarInfo("scripts/release.py")
        if link:
            item.type = tarfile.SYMTYPE
            item.linkname = "/outside"
        package.addfile(item)
    return data.getvalue()


class DeployTests(unittest.TestCase):
    def setUp(self):
        guard = patch.object(deploy.subprocess, "run", side_effect=AssertionError("unexpected process"))
        self.run = guard.start()
        self.addCleanup(guard.stop)

    def test_pack_and_compare_before_network(self):
        data = archive()
        with tempfile.TemporaryDirectory() as tmp, patch.object(deploy, "output") as output:
            target = Path(tmp) / "pkg.tar"
            output.side_effect = [b"https://github.com/example/dot-relay.git\n", b"prompts\n", data] * 2
            deploy.main(ARGS + ["--pack-only", str(target)])
            self.assertEqual(target.read_bytes(), data)
            self.assertEqual(output.call_args.args[-5:],
                             ("app", "deploy/systemd", "scripts/release.py", "requirements.lock", "prompts"))
            target.write_bytes(data + b"x")
            with self.assertRaisesRegex(deploy.DeploymentError, "differs"):
                deploy.main(ARGS + ["--host", "example", "--archive", str(target)])

    def test_wrong_origin_unsafe_tree_and_invalid_arguments(self):
        with patch.object(deploy, "output", side_effect=[
            b"https://github.com/another/project", b"https://github.com/example/dot-relay", b"", archive(True),
        ]):
            for value in (SHA + "0", SHA, SHA):
                with self.assertRaises(deploy.DeploymentError):
                    deploy.pack(REPO, value)
        with self.assertRaises(deploy.DeploymentError):
            deploy.deliver("-oProxyCommand=bad", SHA, False, b"")

    def test_github_pins_each_request_and_stops_on_mismatch(self):
        with patch.dict(os.environ, GH_TOKEN="ignored", GITHUB_TOKEN="ignored"), \
                patch.object(deploy, "output") as output:
            output.side_effect = [b"", b"fixture", b"example", b"{}", b"", b"fixture", b"wrong"]
            deploy.github(REPO, "first")
            with self.assertRaisesRegex(deploy.DeploymentError, "mismatch"):
                deploy.github(REPO, "second")
            calls = output.call_args_list
            self.assertEqual(len(calls), 7)
            for i in (0, 4):
                self.assertEqual(calls[i].args[:3], ("gh", "auth", "switch"))
                self.assertNotIn("GH_TOKEN", calls[i].kwargs["env"])
                self.assertEqual(calls[i+2].args[:3], ("gh", "api", "user"))
            self.assertIs(calls[2].kwargs["env"], calls[3].kwargs["env"])
            self.assertEqual(calls[3].kwargs["env"]["GH_TOKEN"], "fixture")
            self.assertTrue(all("fixture" not in call.args for call in calls))

    def test_head_rollback_ancestry_and_ci_gates(self):
        head = {"object": {"sha": SHA}}
        later = {"object": {"sha": "b" * 40}}
        ancestor = {"merge_base_commit": {"sha": SHA}}
        runs = {"workflow_runs": [{"id": 5, "head_sha": SHA, "conclusion": "success"}]}
        jobs = {"total_count": 1, "jobs": [{"conclusion": "success"}]}
        for rollback, replies in [(False, [head, runs, jobs]), (True, [later, ancestor, runs, jobs])]:
            with patch.object(deploy, "github", side_effect=replies):
                deploy.authorize(REPO, SHA, rollback)
        for rollback, replies in [
            (False, [later]), (True, [head, ancestor]),
            (True, [later, {"merge_base_commit": {"sha": "c" * 40}}]),
            (False, [head, {"workflow_runs": []}]),
            (False, [head, runs, {"jobs": [], "total_count": 0}]),
            (False, [head, runs, {"jobs": [{"conclusion": "failure"}], "total_count": 1}]),
        ]:
            with patch.object(deploy, "github", side_effect=replies), self.assertRaises(deploy.DeploymentError):
                deploy.authorize(REPO, SHA, rollback)

    def test_two_fresh_ssh_sessions_and_checksum_before_installation(self):
        self.run.side_effect = [
            subprocess.CompletedProcess([], 0, stdout=b"/tmp/dot-relay.0123456789"),
            subprocess.CompletedProcess([], 0),
        ]
        deploy.deliver("target", SHA, True, b"content")
        send, install = self.run.call_args_list
        self.assertEqual(send.kwargs["input"], b"content")
        self.assertEqual(install.kwargs["stdin"], subprocess.DEVNULL)
        for call in (send, install):
            self.assertEqual(call.args[0][:4], ("ssh", "-T", "-S", "none"))
            self.assertIn("BatchMode=yes", call.args[0])
        remote = shlex.split(install.args[0][-1])
        self.assertEqual(remote[-3:], [hashlib.sha256(b"content").hexdigest(), "--rollback", SHA])
        self.assertLess(remote[2].index("sha256sum"), remote[2].index("tar -xf"))
        self.assertIn("sudo su pkexec", remote[2])
        self.assertIn("</dev/null", remote[2])
        self.assertIn('test -e "$BLOCK_LOG"', remote[2])
