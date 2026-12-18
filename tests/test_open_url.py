"""open-url: a link opens on the display of the tmux client used last."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import HOME_SRC

SCRIPT = HOME_SRC / "dot_local/bin/executable_open-url"
URL = "https://example.com/a?b=c&d=e"
PATH = "/usr/bin:/bin"
LOCAL = {"DISPLAY": ":7", "WAYLAND_DISPLAY": "wayland-7"}
SSH = {"SSH_CONNECTION": "192.0.2.1 5 192.0.2.2 22"}


@unittest.skipUnless(sys.platform == "linux", "reads /proc")
class OpenUrlTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        self.stub("xdg-open", 'echo "$1|${DISPLAY-}|${WAYLAND_DISPLAY-}|${BROWSER-}"')

    def stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def client(self, env: dict[str, str]) -> int:
        """A process standing for a tmux client that has this environment."""
        # The echo shows that the exec is over, so /proc holds the new environment.
        process = subprocess.Popen(
            ["/bin/sh", "-c", "echo; read -r _"],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.addCleanup(process.communicate)
        assert process.stdout
        process.stdout.readline()
        return process.pid

    def open(self, clients: list[tuple[int, int, dict[str, str]]] | None, **env: str) -> str | None:
        """What xdg-open received, or None when open-url exits 1."""
        if clients is not None:
            lines = [f"{control} {used} {self.client(e)}" for control, used, e in clients]
            self.stub("tmux", "cat <<'X'\n" + "\n".join(lines) + "\nX")
            env["TMUX"] = "x"
        run = subprocess.run(
            ["sh", str(SCRIPT), URL],
            env={"PATH": f"{self.bin}:{PATH}", "BROWSER": str(SCRIPT), **env},
            capture_output=True,
            text=True,
        )
        if run.returncode:
            self.assertEqual((run.returncode, run.stdout), (1, ""), run.stderr)
            return None
        return run.stdout.strip()

    def test_pane_opened_over_ssh_uses_the_local_client(self) -> None:
        # Claude Code had no DISPLAY here, and printed the address instead.
        self.assertEqual(self.open([(0, 5, LOCAL)]), f"{URL}|:7|wayland-7|")

    def test_last_used_client_wins(self) -> None:
        self.assertEqual(self.open([(0, 5, SSH), (0, 9, LOCAL)]), f"{URL}|:7|wayland-7|")
        self.assertIsNone(self.open([(0, 9, SSH), (0, 5, LOCAL)]))

    def test_pane_opened_locally_fails_from_an_ssh_client(self) -> None:
        self.assertIsNone(self.open([(0, 5, SSH)], DISPLAY=":7"))

    def test_control_client_is_skipped(self) -> None:
        self.assertIsNone(self.open([(1, 9, LOCAL), (0, 5, SSH)]))

    def test_outside_tmux_uses_its_own_environment(self) -> None:
        self.assertEqual(self.open(None, DISPLAY=":3"), f"{URL}|:3||")
        self.assertIsNone(self.open(None))


if __name__ == "__main__":
    unittest.main()
