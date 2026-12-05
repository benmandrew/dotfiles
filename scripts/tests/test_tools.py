from __future__ import annotations

import stat

from installer import tools
from installer.runner import Step, StepContext

from .support import StepCase, prints


class VersionTest(StepCase):
    def test_version_gte(self) -> None:
        for current, required, expected in (
            ("4.4.3", "4.4.3", True),
            ("4.10.0", "4.9.9", True),
            ("3.31.6", "4.0.0", False),
            ("4.4", "4.4.1", False),
            ("5", "4.9.9", True),
            ("4.4.3-rc1", "4.4.3", True),
            ("", "0.0.1", False),
        ):
            with self.subTest(current=current, required=required):
                self.assertEqual(tools.version_gte(current, required), expected)


class ToolsTest(StepCase):
    def test_require_runs(self) -> None:
        self.fake("good", prints("good 1.0"))
        self.fake("bad", "#!/bin/sh\nexit 3\n")
        self.assertTrue(self.run_action(lambda context: tools.require_runs(context, "good")))
        self.assertFalse(
            self.run_action(lambda context: tools.require_runs(context, "bad", "version", "-q"))
        )
        self.assertIn(
            f": bad does not run after installing ({self.bin}/bad;"
            " probed with 'version -q', which exited 3) (log: ",
            self.said(),
        )

    def test_require_runs_quotes_what_the_probe_said(self) -> None:
        # What a binary for the wrong glibc says, on stderr and nowhere else.
        self.fake(
            "old",
            '#!/bin/sh\necho >&2\necho "old: version \\`GLIBC_2.39\' not found" >&2\n'
            "echo more >&2\nexit 1\n",
        )
        self.assertFalse(self.run_action(lambda context: tools.require_runs(context, "old")))
        self.assertIn(
            f": old does not run after installing ({self.bin}/old; probed with '--version',"
            " which exited 1; it said: old: version `GLIBC_2.39' not found) (log: ",
            self.said(),
        )

    def test_require_runs_names_a_file_that_is_not_executable(self) -> None:
        plain = self.bin / "plain"
        plain.write_text("#!/bin/sh\n")
        self.assertFalse(self.run_action(lambda context: tools.require_runs(context, "plain")))
        self.assertFalse(self.run_action(lambda context: tools.require_runs(context, plain)))
        self.assertFalse(
            self.run_action(lambda context: tools.require_runs(context, self.bin / "gone"))
        )
        said = self.said()
        self.assertIn(
            f": plain does not run after installing ({plain} is not executable;"
            " probed with '--version') (log: ",
            said,
        )
        self.assertIn(
            f": {plain} does not run after installing (not executable;"
            " probed with '--version') (log: ",
            said,
        )
        self.assertIn(
            f": {self.bin}/gone does not run after installing (no such file;"
            " probed with '--version') (log: ",
            said,
        )
        self.assertNotIn("not on PATH", said)

    def test_require_command(self) -> None:
        self.fake("here", prints("here"))
        self.assertTrue(self.run_action(lambda context: tools.require_command(context, "here")))
        self.assertFalse(self.run_action(lambda context: tools.require_command(context, "absent")))
        self.assertIn(": Missing required command: absent (log: ", self.said())

    def test_retry_once(self) -> None:
        # Fails on the first call and passes on the second.
        flaky = '#!/bin/sh\necho "flaky $*" >>"$FAKE_CALLS"\n[ -e "$HOME/tried" ] && exit 0\n'
        self.fake("flaky", flaky + 'touch "$HOME/tried"\nexit 1\n')
        self.assertTrue(self.run_action(lambda context: tools.retry_once(context, ["flaky", "up"])))
        self.assertEqual(self.said(), "[install] flaky failed; retrying once\n")
        self.assertEqual(self.called(), ["flaky up", "flaky up"])

    def test_retry_once_gives_up_after_the_second_failure(self) -> None:
        self.recording("broken", failing="update")
        self.assertFalse(
            self.run_action(lambda context: tools.retry_once(context, ["broken", "update"]))
        )
        self.assertEqual(self.called(), ["broken update", "broken update"])

    def test_sudo_returns_the_status_when_unchecked(self) -> None:
        self.fake("fails", "#!/bin/sh\nexit 4\n")
        seen: list[int] = []

        def unchecked(context: StepContext) -> None:
            seen.append(tools.sudo(context, ["fails"], check=False))

        self.assertTrue(self.run_action(unchecked))
        self.assertEqual(seen, [4])
        self.assertFalse(
            self.run_action(lambda context: seen.append(tools.sudo(context, ["fails"])))
        )
        self.assertIn(": `sudo fails` exited 4 (log: ", self.said())

    def test_require_runs_names_a_missing_command(self) -> None:
        self.assertFalse(self.run_action(lambda context: tools.require_runs(context, "absent")))
        self.assertIn(
            ": absent does not run after installing (not on PATH; probed with '--version') (log: ",
            self.said(),
        )

    def test_install_binary_and_note_shadowed(self) -> None:
        self.fake("tool", prints("the older copy"))
        source = self.fake("tool", prints("new"), self.home / "download")

        def action(context: StepContext) -> None:
            target = tools.install_binary(context, source, "tool")
            self.assertEqual(target, self.home / ".local/bin/tool")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
            tools.note_shadowed(context, "tool", target)
            # Nothing is said for a command that is not on PATH at all.
            tools.note_shadowed(context, "absent", target)

        self.assertTrue(self.run_action(action))
        self.assertEqual(
            self.said(),
            f"[install] Note: tool on PATH is {self.bin}/tool, which shadows the copy just"
            f" installed at {self.home}/.local/bin/tool\n",
        )

    def test_step_context(self) -> None:
        scratch = []

        def action(context: StepContext) -> None:
            scratch.append(context.tmpdir())
            self.assertTrue(scratch[0].is_dir())
            self.assertEqual(context.call(["no-such-command"]), 127)
            self.assertEqual(context.capture(["/bin/sh", "-c", "echo out; echo err >&2"]), "out")
            self.assertIsNone(context.capture(["/bin/sh", "-c", "echo out; exit 1"]))
            self.assertIsNone(context.capture(["no-such-command"]))
            self.assertFalse(context.succeeds(["no-such-command"]))
            context.run(["/bin/sh", "-c", "exit 4"])

        self.assertFalse(self.run_action(action))
        # The scratch directory goes with the step, however the step ends.
        self.assertFalse(scratch[0].exists())
        self.assertIn("no-such-command: command not found\n", self.said())
        self.assertIn("err\n", self.said())


class SharedStepHelpersTest(StepCase):
    def test_sudo_write(self) -> None:
        target = self.home / "conf"

        def write(context: StepContext) -> None:
            tools.sudo_write(context, target, "one\n")
            tools.sudo_write(context, target, "two\n", append=True)

        self.assertTrue(self.run_action(write))
        self.assertEqual(target.read_text(), "one\ntwo\n")

    def test_sudo_write_fails_the_step(self) -> None:
        missing = self.home / "no-such-directory" / "conf"
        self.assertFalse(self.run_action(lambda context: tools.sudo_write(context, missing, "x")))
        self.assertIn(
            f": Could not write {missing} as root: `sudo tee {missing}` exited 1 (log: ",
            self.said(),
        )

    def test_run_downloaded_needs_the_download(self) -> None:
        url = "https://example.com/install.sh"

        def run(context: StepContext) -> None:
            tools.run_downloaded(context, url, ["sh"], "-y")

        self.assertFalse(self.run_action(run))
        self.assertIn(f": Download failed: {url} (HTTP error; curl exit 22) (log: ", self.said())
        self.serve(url, '#!/bin/sh\necho "script $*" >>"$FAKE_CALLS"\n')
        self.assertTrue(self.run_action(run))
        self.assertEqual(self.called(), ["script -y"])

    def test_a_step_reads_the_arguments_the_plan_gave_it(self) -> None:
        seen: list[tuple[str, ...]] = []
        step = Step("step", lambda context: seen.append(context.args), args=("a", "b"))
        self.assertTrue(self.run_step(step))
        self.assertEqual(seen, [("a", "b")])
