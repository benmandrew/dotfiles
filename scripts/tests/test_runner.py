from __future__ import annotations

import os
import select
import subprocess
import sys
import unittest
from pathlib import Path

from installer.runner import (
    COMMAND_CHARS,
    Fatal,
    Runner,
    Settings,
    Step,
    StepContext,
    StepFailed,
    _stop,
    describe_command,
    describe_status,
)

from .support import ConsoleCase


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


class RunnerTest(ConsoleCase):
    def runner(self, verbose: bool = False, times: tuple[float, ...] = ()) -> Runner:
        """A runner whose clock reads `times` in turn, or stands still."""
        env = dict(os.environ, TMPDIR=self.scratch)
        readings = iter(times)
        runner = Runner(
            self.console, Settings(verbose=verbose), env, clock=lambda: next(readings, 0.0)
        )
        self.addCleanup(runner.close)
        return runner

    def logs(self) -> list[Path]:
        return sorted(Path(self.scratch).glob("dotfiles-install.*/*.log"))

    def test_passing_step_leaves_no_log(self) -> None:
        def action(context: StepContext) -> None:
            self.assertEqual(context.call(python("print('noise')")), 0)

        runner = self.runner()
        self.assertTrue(runner.run(Step("quiet_step", action)))
        self.assertEqual(self.logs(), [])
        self.assertEqual(self.said(), "")
        self.assertEqual(runner.finish(), 0)
        runner.close()
        self.assertEqual(list(Path(self.scratch).glob("dotfiles-install.*")), [])

    def test_failing_step_keeps_its_log_and_prints_the_tail(self) -> None:
        def action(context: StepContext) -> None:
            code = "import sys\nfor n in range(80): print('line', n)\nsys.exit('boom')"
            if context.call(python(code)) != 0:
                raise StepFailed

        runner = self.runner()
        self.assertFalse(runner.run(Step("noisy", action, args=("a", "b"))))
        said = self.said()
        (log,) = self.logs()
        self.assertEqual(log.name, "noisy.log")
        self.assertIn(f"ERROR: Output of noisy, last 50 lines (all of it: {log}):", said)
        # Both streams are held, and only the last 50 lines come back.
        self.assertIn("boom\n", log.read_text())
        self.assertIn("line 79\n", said)
        self.assertIn("line 30\n", said)
        self.assertNotIn("line 29\n", said)
        self.assertIn("ERROR: Step failed: noisy a b", said)
        self.assertEqual(runner.failed, ["noisy a b"])

    def test_slow_step_says_how_long_it_took(self) -> None:
        runner = self.runner(times=(100.0, 142.4))
        self.assertTrue(runner.run(Step("slow_step", lambda _context: None, args=("a",))))
        self.assertEqual(self.said(), "[install] slow_step took 42s\n")

    def test_quick_step_says_nothing_of_its_time(self) -> None:
        runner = self.runner(times=(100.0, 101.9))
        self.assertTrue(runner.run(Step("quick_step", lambda _context: None)))
        self.assertEqual(self.said(), "")

    def test_failed_slow_step_says_how_long_it_took(self) -> None:
        def fail(_context: StepContext) -> None:
            raise StepFailed

        runner = self.runner(times=(0.0, 2.0))
        self.assertFalse(runner.run(Step("slow_step", fail)))
        self.assertIn("[install] slow_step took 2s\n", self.said())

    def test_finish_names_every_failed_step(self) -> None:
        def fail(_context: StepContext) -> None:
            raise StepFailed("went wrong")

        def quiet(_context: StepContext) -> None:
            raise StepFailed

        runner = self.runner()
        runner.run(Step("one", fail))
        runner.run(Step("two", quiet, args=("x",)))
        self.assertEqual(runner.finish(), 1)
        said = self.said()
        summary = "ERROR: 2 steps failed:\n[install]   one: went wrong\n[install]   two x\n"
        self.assertTrue(said.endswith(summary))
        self.assertEqual(runner.failures, {"one": "went wrong", "two x": ""})

    def test_the_reason_follows_the_log(self) -> None:
        def fail(context: StepContext) -> None:
            context.call(python("for n in range(80): print('line', n)"))
            raise StepFailed("went wrong")

        runner = self.runner()
        self.assertFalse(runner.run(Step("noisy", fail)))
        said = self.said()
        (log,) = self.logs()
        # The last line, so the tail cannot scroll it away.
        self.assertTrue(said.endswith(f"ERROR: Step failed: noisy: went wrong (log: {log})\n"))
        self.assertEqual(said.count("went wrong"), 1)

    def test_finish_counts_one_step(self) -> None:
        def fail(_context: StepContext) -> None:
            raise StepFailed

        runner = self.runner()
        runner.run(Step("one", fail))
        runner.finish()
        self.assertIn("ERROR: 1 step failed:", self.said())

    def test_fatal_step_ends_the_run(self) -> None:
        def fail(_context: StepContext) -> None:
            raise StepFailed

        runner = self.runner()
        with self.assertRaises(Fatal):
            runner.run(Step("base", fail, fatal=True))
        self.assertIn("ERROR: Step failed: base", self.said())
        self.assertEqual(runner.failed, [])
        # The log was named where the step failed, so close has nothing to add.
        runner.close()
        self.assertNotIn("stopped inside a step", self.said())

    def test_bug_in_a_step_fails_that_step_alone(self) -> None:
        def broken(_context: StepContext) -> None:
            raise KeyError("oops")

        runner = self.runner()
        self.assertFalse(runner.run(Step("broken", broken)))
        (log,) = self.logs()
        # The traceback goes to the log, and its last line to the console.
        self.assertIn("Traceback", log.read_text())
        self.assertIn(
            "ERROR: Step failed: broken: KeyError: 'oops'; see the traceback in the log"
            f" (log: {log})\n",
            self.said(),
        )
        self.assertTrue(runner.run(Step("fine", lambda _context: None)))
        self.assertEqual(runner.failed, ["broken"])

    def test_permission_error_names_the_likely_owner(self) -> None:
        def denied(_context: StepContext) -> None:
            raise PermissionError(13, "Permission denied", "/home/me/.local/bin")

        runner = self.runner(verbose=True)
        self.assertFalse(runner.run(Step("denied", denied)))
        self.assertIn(
            "ERROR: Step failed: denied: PermissionError: [Errno 13] Permission denied:"
            " '/home/me/.local/bin'; check who owns /home/me/.local/bin, since an earlier run"
            " under sudo can leave ~/.local owned by root\n",
            self.said(),
        )

    def test_a_failed_command_is_named(self) -> None:
        def action(context: StepContext) -> None:
            context.run([sys.executable, "-c", "import sys; sys.exit(4)"])

        runner = self.runner()
        self.assertFalse(runner.run(Step("exits", action)))
        self.assertIn(
            f"ERROR: Step failed: exits: `{sys.executable} -c 'import sys; sys.exit(4)'` exited 4",
            self.said(),
        )

    def test_exit_statuses_in_words(self) -> None:
        self.assertEqual(describe_status(1), "exited 1")
        self.assertEqual(describe_status(127), "exited 127 (command not found)")
        self.assertEqual(describe_status(126), "exited 126 (not executable)")
        self.assertEqual(describe_status(-9), "killed by SIGKILL (out of memory?)")
        self.assertEqual(describe_status(-15), "killed by SIGTERM")

    def test_a_long_command_is_shortened(self) -> None:
        shown = describe_command(["tool", *(["argument"] * 100)])
        self.assertEqual(len(shown), COMMAND_CHARS)
        self.assertTrue(shown.endswith("..."))

    def test_a_killed_command_says_so(self) -> None:
        def action(context: StepContext) -> None:
            context.run(python("import os, signal; os.kill(os.getpid(), signal.SIGKILL)"))

        self.assertFalse(self.runner().run(Step("killed", action)))
        self.assertIn("killed by SIGKILL (out of memory?)", self.said())

    def test_a_command_that_cannot_start(self) -> None:
        plain = Path(self.scratch) / "plain"
        plain.write_text("not a program\n")
        missing = Path(self.scratch) / "missing"
        seen: list[int] = []

        def action(context: StepContext) -> None:
            seen.append(context.call([str(plain)]))
            seen.append(context.call(["no-such-command"]))
            # A missing directory is not a missing command.
            seen.append(context.call([sys.executable, "-V"], cwd=missing))
            context.run([sys.executable, "-V"], cwd=missing)

        self.assertFalse(self.runner().run(Step("unstartable", action)))
        self.assertEqual(seen, [126, 127, 126])
        said = self.said()
        self.assertIn(f"{plain}: Permission denied\n", said)
        self.assertIn("no-such-command: command not found\n", said)
        self.assertIn(f"{missing}: No such file or directory\n", said)
        self.assertIn(f": Cannot run `{sys.executable} -V`: no directory {missing} (log: ", said)

    def test_stdin_is_closed_to_a_held_step(self) -> None:
        def action(context: StepContext) -> None:
            code = "import sys; sys.exit(0 if sys.stdin.read() == '' else 1)"
            self.assertEqual(context.call(python(code)), 0)

        self.assertTrue(self.runner().run(Step("reads", action)))

    def test_verbose_holds_nothing(self) -> None:
        def action(context: StepContext) -> None:
            if context.call(python("import sys; sys.exit(3)")) != 0:
                raise StepFailed

        runner = self.runner(verbose=True)
        self.assertFalse(runner.run(Step("loud", action)))
        self.assertEqual(self.logs(), [])
        self.assertNotIn("Output of", self.said())
        self.assertIn("ERROR: Step failed: loud", self.said())

    def test_interrupted_step_leaves_its_log_named(self) -> None:
        def interrupted(context: StepContext) -> None:
            context.call(python("print('half way')"))
            raise KeyboardInterrupt

        runner = self.runner()
        with self.assertRaises(KeyboardInterrupt):
            runner.run(Step("slow", interrupted))
        runner.close()
        (log,) = self.logs()
        self.assertEqual(log.read_text(), "half way\n")
        said = self.said()
        self.assertIn("ERROR: The run stopped inside a step. Its output is in:", said)
        self.assertIn(f"[install]   {log}", said)

    def test_abandoning_a_new_session_stops_its_children(self) -> None:
        # The grandchild holds the pipe open, so the read ends only once it is gone.
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        os.set_inheritable(write, True)
        proc = subprocess.Popen(
            ["sh", "-c", "sleep 60 & wait"], pass_fds=(write,), start_new_session=True
        )
        os.close(write)
        _stop(proc, group=True)
        ready, _, _ = select.select([read], [], [], 5)
        self.assertEqual(ready, [read])
        self.assertEqual(os.read(read, 1), b"")

    def test_environment_is_shared_between_steps(self) -> None:
        def first(context: StepContext) -> None:
            context.env["DOTFILES_TEST_VALUE"] = "carried"

        def second(context: StepContext) -> None:
            code = "import os, sys; sys.exit(os.environ.get('DOTFILES_TEST_VALUE') != 'carried')"
            if context.call(python(code)) != 0:
                raise StepFailed

        runner = self.runner()
        self.assertTrue(runner.run(Step("first", first)))
        self.assertTrue(runner.run(Step("second", second)))


if __name__ == "__main__":
    unittest.main()
