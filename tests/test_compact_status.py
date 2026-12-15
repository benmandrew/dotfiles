"""The compact-status hooks: a summary written in a directory is read back there."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support import HOME_SRC

WRITE = HOME_SRC / "dot_claude/executable_compact-status-write.sh"
READ = HOME_SRC / "dot_claude/executable_compact-status-read.sh"


class CompactStatusTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name)
        self.env = dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def hook(self, script: Path, payload: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script)],
            input=json.dumps(payload),
            env=self.env,
            capture_output=True,
            text=True,
        )

    def round_trip(self, cwd: str) -> list[str]:
        written = self.hook(WRITE, {"compact_summary": "the summary", "cwd": cwd})
        self.assertEqual(written.returncode, 0, written.stderr)
        files = sorted(p.name for p in (self.config / "compact-status").iterdir())
        read = self.hook(READ, {"cwd": cwd})
        self.assertEqual(read.returncode, 0, read.stderr)
        context = json.loads(read.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("the summary", context)
        return files

    def test_short_directory_keeps_a_readable_name(self) -> None:
        self.assertEqual(self.round_trip("/home/u/a.b"), ["-home-u-a-b.md"])

    def test_directory_too_long_for_one_file_name(self) -> None:
        # Its slug alone is 250 bytes, and a file name holds 255. mktemp failed
        # with "File name too long", and the hook exited 1.
        for cwd in ("/" + "a" * 249, "/" + "é" * 125):
            with self.subTest(cwd=cwd[:12]):
                [name] = self.round_trip(cwd)
                self.assertTrue(name.startswith("long-"), name)
                shutil.rmtree(self.config / "compact-status")

    def test_two_long_directories_keep_their_own_summaries(self) -> None:
        for cwd in ("/" + "a" * 260, "/" + "a" * 259 + "b"):
            self.hook(WRITE, {"compact_summary": f"summary of {cwd[-1]}", "cwd": cwd})
        for cwd in ("/" + "a" * 260, "/" + "a" * 259 + "b"):
            read = self.hook(READ, {"cwd": cwd})
            context = json.loads(read.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn(f"summary of {cwd[-1]}", context)

    def test_without_jq_both_hooks_exit_cleanly(self) -> None:
        # set -e exited 127 at the first jq, which Claude Code reports as a
        # hook error. PATH holds every other tool the hooks call.
        tools = Path(self._tmp.name) / "bin"
        tools.mkdir()
        for tool in ("cat", "tr", "wc", "cksum", "mkdir", "mktemp", "date", "mv", "find", "rm"):
            found = shutil.which(tool)
            assert found, tool
            (tools / tool).symlink_to(found)
        self.env["PATH"] = str(tools)
        bash = shutil.which("bash") or "bash"
        for script in (WRITE, READ):
            with self.subTest(script=script.name):
                result = subprocess.run(
                    [bash, str(script)],
                    input=json.dumps({"compact_summary": "x", "cwd": "/a"}),
                    env=self.env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)


if __name__ == "__main__":
    unittest.main()
