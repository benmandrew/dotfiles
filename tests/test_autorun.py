"""The autonomous skill's supervisor, against the ways an overnight run has failed."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tests.support import HOME_SRC, env_with_path

AUTORUN = HOME_SRC / "dot_claude/skills/autonomous/scripts/executable_autorun"
SESSION = "11111111-2222-3333-4444-555555555555"

# Stands in for caffeinate on every system: it lives as long as the pid after
# -w, and leaves its own pid behind so that a test can watch it.
CAFFEINATE = """\
#!/bin/sh
echo $$ >"$HOME/caffeinate.pid"
while kill -0 "$4" 2>/dev/null; do sleep 0.1; done
"""


def alive(pid: int) -> bool:
    # A process whose parent died is reaped by init, so a zombie is not expected.
    return subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode == 0


def until(condition: Callable[[], Any], seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


class AutorunTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.work = self.home / "work"
        self.work.mkdir()
        tools = self.home / "bin"
        tools.mkdir()
        (tools / "caffeinate").write_text(CAFFEINATE)
        (tools / "caffeinate").chmod(0o755)
        self.env = env_with_path(
            tools, HOME=str(self.home), AUTORUN_TICK="0.1", AUTORUN_ORPHAN_GRACE="0.5"
        )
        # An open session, as Claude Code records one.
        self.claude = subprocess.Popen(["sleep", "300"])
        sessions = self.home / ".claude/sessions"
        sessions.mkdir(parents=True)
        (sessions / f"{self.claude.pid}.json").write_text(json.dumps({"sessionId": SESSION}))
        self.run_dir = self.home / ".local/state/autonomous/r"

    def tearDown(self) -> None:
        self.claude.kill()
        self.claude.wait()
        for record in self.run_dir.glob("jobs/*/job.json"):
            self.autorun("kill", "r", record.parent.name)
        guard = self.run_dir / "guard.json"
        if guard.exists():
            until(lambda: not alive(json.loads(guard.read_text())["pid"]))
        self._tmp.cleanup()

    def autorun(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(AUTORUN), *args],
            input=stdin,
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def ok(self, *args: str) -> str:
        result = self.autorun(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def refused(self, *args: str) -> str:
        result = self.autorun(*args)
        self.assertEqual(result.returncode, 1, result.stdout)
        return result.stderr

    def start(self, *extra: str) -> str:
        self.ok("init", "r", "--session", SESSION)
        (self.run_dir / "GOAL.md").write_text("# Goal\n\nMake `done` exist.\n")
        return self.ok("start", "r", "--check", "test -e done", *extra)

    def report(self) -> None:
        (self.run_dir / "REPORT.md").write_text("What happened, and the evidence. " * 10)

    def hook(self, event: str, **data: Any) -> dict[str, Any]:
        payload = json.dumps({"session_id": SESSION, **data})
        result = self.autorun("hook", event, stdin=payload)
        self.assertEqual(result.returncode, 0, result.stderr)
        answer: dict[str, Any] = json.loads(result.stdout) if result.stdout else {}
        return answer

    def job(self, name: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.run_dir / "jobs" / name / "job.json").read_text())
        return data

    def caffeinate(self) -> int:
        path = self.home / "caffeinate.pid"
        self.assertTrue(until(lambda: path.exists() and path.read_text().strip()))
        return int(path.read_text())

    # Starting and finishing

    def test_start_needs_a_goal_and_a_check_that_can_fail(self) -> None:
        self.ok("init", "r", "--session", SESSION)
        self.assertIn("TODO", self.refused("start", "r", "--check", "false"))
        (self.run_dir / "GOAL.md").write_text("# Goal\n")
        self.assertIn("passes before any work", self.refused("start", "r", "--check", "true"))
        self.assertIn("does not run", self.refused("start", "r", "--check", "no-such-command-x"))

    def test_a_run_ends_only_when_its_check_passes(self) -> None:
        self.start()
        self.report()
        self.assertIn("check failed", self.refused("finish", "r"))
        (self.work / "done").touch()
        (self.run_dir / "GOAL.md").write_text("# An easier goal\n")
        self.assertIn("GOAL.md changed", self.refused("finish", "r"))
        (self.run_dir / "GOAL.md").write_text("# Goal\n\nMake `done` exist.\n")
        self.ok("job", "r", "slow", "--memory", "0.5", "--", "sleep", "60")
        self.assertIn("still running: slow", self.refused("finish", "r"))
        self.ok("kill", "r", "slow")
        self.ok("finish", "r")
        self.assertEqual(self.hook("stop"), {})

    def test_giving_up_needs_a_true_reason(self) -> None:
        self.start("--patience", "2")
        self.report()
        self.assertIn("time left", self.refused("stop", "r", "--reason", "deadline", "--why", "x"))
        self.ok("result", "r", "--status", "discard", "first idea")
        self.assertIn("Keep going", self.refused("stop", "r", "--reason", "plateau", "--why", "x"))
        self.assertIn("PLATEAU", self.ok("result", "r", "--status", "crash", "second idea"))
        self.ok("stop", "r", "--reason", "plateau", "--why", "two ideas failed")

    # Keeping the machine awake

    def test_caffeinate_runs_until_the_run_ends(self) -> None:
        self.assertIn("ok: sleep is blocked", self.start())
        pid = self.caffeinate()
        time.sleep(1)
        self.assertTrue(alive(pid))
        (self.work / "done").touch()
        self.report()
        self.assertIn("no longer blocked", self.ok("finish", "r"))
        self.assertTrue(until(lambda: not alive(pid)))

    def test_caffeinate_outlives_claude_only_while_a_job_runs(self) -> None:
        self.start()
        pid = self.caffeinate()
        self.ok("job", "r", "slow", "--memory", "0.5", "--", "sleep", "60")
        self.claude.kill()
        self.claude.wait()
        time.sleep(1.5)
        self.assertTrue(alive(pid))
        self.ok("kill", "r", "slow")
        self.assertTrue(until(lambda: not alive(pid)))

    def test_caffeinate_dies_with_its_guard(self) -> None:
        self.start()
        pid = self.caffeinate()
        os.kill(json.loads((self.run_dir / "guard.json").read_text())["pid"], signal.SIGKILL)
        self.assertTrue(until(lambda: not alive(pid)))
        # The next status starts another.
        self.assertIn("ok: sleep is blocked", self.ok("status", "r"))

    @unittest.skipUnless(Path("/usr/bin/caffeinate").exists(), "needs macOS")
    def test_the_real_caffeinate_holds_an_assertion(self) -> None:
        (self.home / "bin/caffeinate").unlink()
        self.start()
        [pid] = subprocess.run(
            ["pgrep", "-P", str(json.loads((self.run_dir / "guard.json").read_text())["pid"])],
            capture_output=True,
            text=True,
        ).stdout.split()

        def asserted() -> bool:
            listing = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True)
            return f"pid {pid}(caffeinate)" in listing.stdout

        self.assertTrue(until(asserted))
        self.ok("stop", "r", "--reason", "user", "--why", "test")
        self.assertTrue(until(lambda: not asserted()))

    # Jobs

    def test_a_job_reports_its_exit_status_and_output(self) -> None:
        self.start()
        self.ok("job", "r", "bad", "--memory", "0.5", "--", "echo out; (exit 3) | cat")
        out = self.ok("wait", "r", "bad")
        self.assertIn("failed: exit status 3", out)
        self.assertIn("\nout", out)
        # The name can be used again, and the first run stays readable.
        self.ok("job", "r", "bad", "--memory", "0.5", "--", "true")
        self.assertIn("done: exit status 0", self.ok("wait", "r", "bad"))
        self.assertEqual(self.job("bad.1")["status"], "failed")

    def test_a_command_that_cannot_start_says_so(self) -> None:
        self.start()
        self.ok("job", "r", "typo", "--memory", "0.5", "--", "no-such-command-x", "an argument")
        self.assertIn("failed: did not start", self.ok("wait", "r", "typo"))

    def test_a_job_outlives_the_process_group_that_started_it(self) -> None:
        self.start()
        launcher = subprocess.Popen(
            [sys.executable, str(AUTORUN), "job", "r", "j", "--memory", "0.5", "--", "sleep", "60"],
            cwd=self.work,
            env=self.env,
            stdout=subprocess.DEVNULL,
            start_new_session=True,
        )
        launcher.wait()
        with self.assertRaises(ProcessLookupError):
            os.killpg(launcher.pid, signal.SIGKILL)
        self.assertTrue(alive(self.job("j")["pid"]))

    def test_a_job_over_its_memory_limit_is_stopped_with_its_children(self) -> None:
        self.start()
        hog = "import time; x = b'x' * (400 << 20); time.sleep(60)"
        child = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {hog!r}])"
        self.ok("job", "r", "hog", "--memory", "0.2", "--", sys.executable, "-c", child)
        self.assertIn("over its 0.2 GB limit", self.ok("wait", "r", "hog"))
        self.assertTrue(until(lambda: self.job("hog")["status"] == "oom"))
        left = subprocess.run(["pgrep", "-g", str(self.job("hog")["pid"])], capture_output=True)
        self.assertEqual(left.stdout, b"")

    def test_jobs_cannot_claim_more_memory_than_the_machine_has(self) -> None:
        self.start()
        self.assertIn(
            "not enough memory", self.refused("job", "r", "j", "--memory", "9999", "--", "true")
        )

    def test_a_job_that_says_it_ran_out_of_memory_is_an_oom(self) -> None:
        self.start()
        command = "echo 'torch.OutOfMemoryError: CUDA out of memory.'; exit 1"
        self.ok("job", "r", "cuda", "--memory", "0.5", "--", command)
        self.assertIn("oom: exit status 1", self.ok("wait", "r", "cuda"))

    def test_a_stalled_job_wakes_the_waiter_and_keeps_running(self) -> None:
        self.start()
        self.ok("job", "r", "hung", "--memory", "0.5", "--stall", "0.02", "--", "sleep", "60")
        out = self.ok("wait", "r", "hung")
        self.assertIn("stalled: no output and no CPU use", out)
        self.assertIn("still running", out)
        self.assertEqual(self.job("hung")["status"], "running")

    def test_a_metric_that_stops_improving_wakes_the_waiter(self) -> None:
        self.start()
        loss = "for l in 3 2 1 1.5 1.2 1.1; do echo loss=$l; done; sleep 60"
        metric = ("--metric", r"loss=(\S+)", "--patience", "3")
        self.ok("job", "r", "flat", "--memory", "0.5", *metric, "--", loss)
        self.assertIn("plateau: 3 readings with nothing better than 1", self.ok("wait", "r"))
        self.ok("job", "r", "nan", "--memory", "0.5", *metric, "--", "echo loss=nan; sleep 60")
        self.assertIn("nan: reading 1", self.ok("wait", "r", "nan"))

    def test_a_timeout_stops_the_job(self) -> None:
        self.start()
        self.ok("job", "r", "t", "--memory", "0.5", "--timeout", "0.005", "--", "sleep", "60")
        self.assertIn("timeout: stopped", self.ok("wait", "r", "t"))

    def test_a_job_whose_supervisor_died_is_lost_and_can_still_be_killed(self) -> None:
        self.start()
        self.ok("job", "r", "j", "--memory", "0.5", "--", "sleep", "60")
        job = self.job("j")
        os.kill(job["supervisor"], signal.SIGKILL)
        self.assertTrue(until(lambda: "lost" in self.ok("status", "r")))
        self.assertIn("lost: its supervisor died", self.ok("wait", "r", "j"))
        self.ok("kill", "r", "j")
        self.assertTrue(until(lambda: not alive(job["pid"])))

    # Hooks

    def test_hooks_leave_other_sessions_alone(self) -> None:
        self.start()
        for event in ("stop", "ask", "permission"):
            with self.subTest(event=event):
                self.assertEqual(self.hook(event, session_id="another"), {})

    def test_stop_is_refused_until_something_will_wake_claude(self) -> None:
        self.start()
        wait = {"type": "shell", "status": "running", "command": "autorun wait r"}
        beat = {"id": "1", "prompt": "Heartbeat for autonomous run r."}
        self.assertIn("not finished", self.hook("stop")["reason"])
        self.ok("job", "r", "j", "--memory", "0.5", "--", "sleep", "60")
        self.assertIn("Nothing will wake you", self.hook("stop", session_crons=[beat])["reason"])
        self.assertIn("CronCreate", self.hook("stop", background_tasks=[wait])["reason"])
        self.assertEqual(self.hook("stop", background_tasks=[wait], session_crons=[beat]), {})

    def test_stop_notices_turns_that_record_nothing(self) -> None:
        self.start()
        reasons = [self.hook("stop")["reason"] for _ in range(4)]
        self.assertNotIn("nothing recorded", reasons[2])
        self.assertIn("nothing recorded", reasons[3])
        (self.run_dir / "PROGRESS.md").write_text("moved on")
        self.assertNotIn("nothing recorded", self.hook("stop")["reason"])

    def test_stop_asks_for_a_wrap_up_after_the_deadline(self) -> None:
        self.start("--hours", "0")
        self.assertIn("deadline has passed", self.hook("stop")["reason"])
        self.report()
        self.ok("stop", "r", "--reason", "deadline", "--why", "out of time")
        self.assertEqual(self.hook("stop"), {})

    def test_questions_and_permission_prompts_are_denied(self) -> None:
        self.start()
        ask = self.hook("ask", tool_name="AskUserQuestion")["hookSpecificOutput"]
        self.assertEqual(ask["permissionDecision"], "deny")
        tool = {"command": "git push"}
        prompt = self.hook("permission", tool_name="Bash", tool_input=tool)["hookSpecificOutput"]
        self.assertEqual(prompt["decision"]["behavior"], "deny")
        self.assertIn("git push", (self.run_dir / "denied.log").read_text())

    # Resuming

    def test_another_session_resumes_only_once_the_first_is_gone(self) -> None:
        self.start()
        self.assertIn("another open session", self.refused("resume", "r", "--session", "new"))
        self.claude.kill()
        self.claude.wait()
        self.ok("resume", "r", "--session", "new")
        self.assertEqual(self.hook("stop"), {})
        self.assertIn("not finished", self.hook("stop", session_id="new")["reason"])
        self.ok("stop", "r", "--reason", "user", "--why", "test")


@unittest.skipUnless(shutil.which("ps"), "needs ps")
class ParseTest(unittest.TestCase):
    def test_cpu_times_from_both_kinds_of_ps(self) -> None:
        code = (
            "import importlib.machinery as m, importlib.util as u\n"
            f"l = m.SourceFileLoader('a', {str(AUTORUN)!r})\n"
            "a = u.module_from_spec(u.spec_from_loader('a', l)); l.exec_module(a)\n"
            "print([a.cpu_seconds(t) for t in ('0:01.25', '96:58.09', '00:01:05', '2-01:00:00')])"
        )
        out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "[1.25, 5818.09, 65.0, 176400.0]", out.stderr)


if __name__ == "__main__":
    unittest.main()
