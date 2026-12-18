"""git-wt under every awk: names and paths outside ASCII stay whole and aligned."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support import HOME_SRC, awk_shims, env_with_path

GIT_WT = HOME_SRC / "dot_local/bin/executable_git-wt"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, env=env_with_path(), check=True, capture_output=True)


def hash_column(row: str) -> int:
    """Where the commit hash starts, after the label and its padding."""
    found = re.search(r" [0-9a-f]{8} ", row)
    if not found:
        raise AssertionError(f"no commit hash in {row!r}")
    return found.start()


class GitWtTest(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    shims: dict[str, Path]
    repo: Path
    other: Path
    home: Path
    long_name: str

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        # Resolved, as git and Claude Code both record a directory: macOS keeps its
        # temporary files under /var, a link to /private/var, and the unresolved
        # path put no session in any worktree.
        tmp = Path(cls._tmp.name).resolve()
        cls.shims = awk_shims(tmp)

        # A main worktree and one whose directory and branch are not ASCII, so
        # the label and branch columns are padded past a multibyte name.
        cls.repo = tmp / "repo"
        cls.repo.mkdir()
        git("init", "-q", "-b", "main", cwd=cls.repo)
        git(
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
            cwd=cls.repo,
        )
        cls.other = tmp / "dépôt"
        git("worktree", "add", "-q", "-b", "brañché", str(cls.other), cwd=cls.repo)

        # A session in each worktree. git-wt keeps a session only while its pid
        # is alive, and this process is.
        cls.home = tmp / "home"
        sessions = cls.home / ".claude/sessions"
        sessions.mkdir(parents=True)
        cls.long_name = "é" * 29
        for pid, cwd, name in (
            (os.getpid(), cls.repo, cls.long_name),
            (os.getppid(), cls.other, "court"),
        ):
            (sessions / f"{pid}.json").write_text(
                json.dumps(
                    {
                        "pid": pid,
                        "cwd": str(cwd),
                        "name": name,
                        "status": "idle",
                        "procStart": "1",
                        "kind": "interactive",
                        "entrypoint": "cli",
                    }
                )
            )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_git_wt(self, shim: Path, locale: str) -> list[str]:
        env = env_with_path(shim, HOME=str(self.home), LC_ALL=locale)
        out = subprocess.run(
            ["sh", str(GIT_WT)], cwd=self.repo, env=env, capture_output=True, check=True
        ).stdout
        return out.decode("utf-8").splitlines()  # fails on a byte cut mid-character

    def test_every_awk(self) -> None:
        if not self.shims:
            self.skipTest("no awk found by name")
        for name, shim in self.shims.items():
            for locale in ("C", "C.UTF-8"):
                with self.subTest(awk=name, locale=locale):
                    rows = self.run_git_wt(shim, locale)
                    self.assertEqual(len(rows), 2, rows)
                    joined = "\n".join(rows)
                    self.assertIn("● " + "é" * 23 + "… (idle)", joined)
                    # The hash and agent columns start at the same character in
                    # every row, past a label and a branch name that are not ASCII.
                    hashes = {hash_column(row) for row in rows}
                    agents = {row.index("●") for row in rows}
                    self.assertEqual((len(hashes), len(agents)), (1, 1), rows)


if __name__ == "__main__":
    unittest.main()
