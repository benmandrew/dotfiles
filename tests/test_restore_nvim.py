"""The plugin restore repairs a checkout that lazy.nvim left half finished."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support import HOME_SRC, env_with_path, render

SCRIPT = HOME_SRC / "run_onchange_after_restore-nvim-plugins.sh.tmpl"


def git(*args: str, cwd: Path) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        ["git", *identity, *args],
        cwd=cwd,
        env=env_with_path(),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class RestoreNvimTest(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name).resolve()

        # Two upstream commits: one file changes between them, one does not.
        self.upstream = self.tmp / "upstream"
        self.upstream.mkdir()
        git("init", "-q", "-b", "main", cwd=self.upstream)
        (self.upstream / "same.lua").write_text("same\n")
        (self.upstream / "changed.lua").write_text("old\n")
        git("add", ".", cwd=self.upstream)
        git("commit", "-q", "-m", "old", cwd=self.upstream)
        self.old = git("rev-parse", "HEAD", cwd=self.upstream)
        self.plugin = self.tmp / "data/nvim/lazy/demo.nvim"
        self.plugin.parent.mkdir(parents=True)
        git("clone", "-q", str(self.upstream), str(self.plugin), cwd=self.tmp)

        # Committed after the clone, so the plugin has to fetch it.
        (self.upstream / "changed.lua").write_text("new\n")
        git("commit", "-q", "-a", "-m", "new", cwd=self.upstream)
        self.new = git("rev-parse", "HEAD", cwd=self.upstream)

        # A stand-in nvim that exits 0 and restores nothing, as lazy.nvim does
        # when it refuses a checkout, and rewrites the lock as lazy.nvim does.
        self.lock = self.tmp / "config/nvim/lazy-lock.json"
        self.lock.parent.mkdir(parents=True)
        self.calls = self.tmp / "calls"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        nvim = self.bin / "nvim"
        nvim.write_text(f'#!/bin/sh\necho "$*" >>"{self.calls}"\necho "{{}}" >"{self.lock}"\n')
        nvim.chmod(0o755)

    def restore(self, commit: str) -> str:
        """Run the script against a lock that pins commit; return its warnings."""
        pin = json.dumps({"branch": "main", "commit": commit})
        text = f'{{\n  "demo.nvim": {pin}\n}}\n'
        self.lock.write_text(text)
        done = subprocess.run(
            ["/bin/bash", "-c", render(SCRIPT)],
            env=env_with_path(
                self.bin,
                HOME=str(self.tmp),
                XDG_CONFIG_HOME=str(self.tmp / "config"),
                XDG_DATA_HOME=str(self.tmp / "data"),
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.lock.read_text(), text)
        return done.stderr

    def head(self) -> str:
        return git("rev-parse", "HEAD", cwd=self.plugin)

    def test_half_finished_checkout(self) -> None:
        # nvim-treesitter's move to main was cut off during the download: the
        # old HEAD stayed with its files deleted, and nvim failed at every start
        # while the apply reported nothing.
        (self.plugin / "same.lua").unlink()
        (self.plugin / "changed.lua").unlink()
        self.assertEqual(self.restore(self.new), "")
        self.assertEqual(self.head(), self.new)
        self.assertEqual(git("status", "--short", cwd=self.plugin), "")
        self.assertEqual((self.plugin / "changed.lua").read_text(), "new\n")
        self.assertIn("+Lazy! build demo.nvim", self.calls.read_text())

    def test_plugin_at_its_pin_is_left_alone(self) -> None:
        self.assertEqual(self.restore(self.old), "")
        self.assertNotIn("build", self.calls.read_text())

    def test_local_edit_survives_with_a_warning(self) -> None:
        (self.plugin / "changed.lua").write_text("mine\n")
        self.assertIn("demo.nvim does not match", self.restore(self.new))
        self.assertEqual(self.head(), self.old)
        self.assertEqual((self.plugin / "changed.lua").read_text(), "mine\n")

    def test_unreachable_remote_warns(self) -> None:
        self.upstream.rename(self.tmp / "gone")
        self.assertIn("demo.nvim does not match", self.restore(self.new))

    def test_missing_plugin_warns(self) -> None:
        self.plugin.rename(self.tmp / "elsewhere")
        self.assertIn("demo.nvim is not installed", self.restore(self.new))


if __name__ == "__main__":
    unittest.main()
