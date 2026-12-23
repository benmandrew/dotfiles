"""Runs steps: holds their output, restores the terminal, collects failures."""

from __future__ import annotations

import os
import platform
import shlex
import shutil
import signal
import subprocess
import tempfile
import termios
import time
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Callable

from .console import Console

# How much of a failed step's log is printed where it failed.
LOG_LINES = 50

# A step that runs for at least this many seconds says how long it took. Most
# skip, or fetch one file, and end inside a second; a line for each of those
# would bury the few worth reading.
SLOW_SECONDS = 2.0


# The longest command a failure message quotes in full.
COMMAND_CHARS = 200


class StepFailed(Exception):
    """A step did not do its job. A message, if there is one, is printed."""


def describe_command(argv: Sequence[object]) -> str:
    """A command as a shell would take it, cut short if it runs long."""
    text = shlex.join(map(str, argv))
    if len(text) <= COMMAND_CHARS:
        return text
    return f"{text[: COMMAND_CHARS - 3].rstrip()}..."


def describe_status(status: int) -> str:
    """An exit status in words, as a shell would explain it."""
    if status == 127:
        return "exited 127 (command not found)"
    if status == 126:
        return "exited 126 (not executable)"
    if status < 0:
        try:
            name = signal.Signals(-status).name
        except ValueError:
            name = f"signal {-status}"
        # The kernel's out-of-memory killer sends SIGKILL, and so does
        # earlyoom, which is what usually ends a large build.
        hint = " (out of memory?)" if -status == signal.SIGKILL else ""
        return f"killed by {name}{hint}"
    return f"exited {status}"


def command_failed(argv: Sequence[object], status: int) -> StepFailed:
    """The failure of a command, naming it and saying how it ended."""
    return StepFailed(f"`{describe_command(argv)}` {describe_status(status)}")


class Fatal(Exception):
    """The run cannot go on. A message, if there is one, is printed."""


@dataclass(frozen=True)
class Settings:
    upgrade: bool = False
    verbose: bool = False
    # "all", "none", or None to use the recorded answers.
    optional_mode: str | None = None
    reconfigure_optional: bool = False


@dataclass(frozen=True)
class Host:
    """The machine the run is on, as `uname -s` and `uname -m` name it."""

    system: str
    machine: str

    @classmethod
    def current(cls) -> Host:
        return cls(platform.system(), platform.machine())


@dataclass(frozen=True)
class Step:
    name: str
    action: Callable[[StepContext], None]
    args: tuple[str, ...] = ()
    # A step that must prompt. Its output is live and it keeps stdin, since a
    # prompt nobody can see or answer is a hang.
    interactive: bool = False
    # A step the rest of the install is built on. Its failure ends the run
    # rather than being collected and reported at the end.
    fatal: bool = False

    @property
    def title(self) -> str:
        return " ".join((self.name, *self.args))


class StepContext:
    """What a running step is given."""

    def __init__(
        self,
        console: Console,
        settings: Settings,
        env: dict[str, str],
        output: IO[bytes] | None,
        interactive: bool,
        host: Host | None = None,
        args: tuple[str, ...] = (),
        failed: frozenset[str] = frozenset(),
    ) -> None:
        self.console = console
        self.settings = settings
        # Shared with every other step, so a change one step makes to PATH is
        # there for the next.
        self.env = env
        self.host = host or Host.current()
        # What the plan gave the step: a package list, for the two steps that
        # take one.
        self.args = args
        # The names of the steps that have failed so far in the run, so a
        # step can say which earlier failure it follows from.
        self.failed = failed
        self._output = output
        self._interactive = interactive
        self._scratch: list[Path] = []

    @property
    def upgrade(self) -> bool:
        return self.settings.upgrade

    @property
    def home(self) -> Path:
        return Path(self.env["HOME"])

    def log(self, message: str) -> None:
        self.console.log(message)

    def which(self, command: str) -> str | None:
        """Where `command` is on the steps' PATH, as `command -v` would say."""
        return shutil.which(command, path=self.env.get("PATH", os.defpath))

    def tmpdir(self) -> Path:
        """A new scratch directory, removed when the step ends."""
        path = Path(tempfile.mkdtemp(prefix="dotfiles-step.", dir=self.env.get("TMPDIR") or None))
        self._scratch.append(path)
        return path

    def cleanup(self) -> None:
        while self._scratch:
            shutil.rmtree(self._scratch.pop(), ignore_errors=True)

    def call(
        self,
        argv: Sequence[str],
        *,
        env: dict[str, str] | None = None,
        cwd: Path | None = None,
        new_session: bool = False,
    ) -> int:
        """Run a command with the step's output handling and return its status.

        stdin is /dev/null unless the step is interactive, so a program testing
        whether it is interactive decides it is not, and prints rather than
        prompting or drawing a TUI that nobody can see. A program that opens
        /dev/tty instead needs `new_session`, which leaves it no terminal.
        """
        try:
            proc = subprocess.Popen(
                argv,
                stdin=None if self._interactive else subprocess.DEVNULL,
                stdout=self._output,
                stderr=self._output,
                env=self.env if env is None else env,
                cwd=cwd,
                start_new_session=new_session,
            )
        except OSError as error:
            return self._not_started(argv, error, cwd)
        try:
            return proc.wait()
        except BaseException:
            _stop(proc, group=new_session)
            raise

    def run(
        self,
        argv: Sequence[str],
        *,
        env: dict[str, str] | None = None,
        cwd: Path | None = None,
        new_session: bool = False,
    ) -> None:
        """`call`, failing the step on a non-zero exit.

        The message names the command and how it ended. What the command said
        for itself is in the step's output, which the runner prints.
        """
        # Checked first, since a missing directory would otherwise surface as
        # a command that could not be run.
        if cwd is not None and not cwd.is_dir():
            raise StepFailed(f"Cannot run `{describe_command(argv)}`: no directory {cwd}")
        status = self.call(argv, env=env, cwd=cwd, new_session=new_session)
        if status != 0:
            raise command_failed(argv, status)

    def _not_started(self, argv: Sequence[str], error: OSError, cwd: Path | None) -> int:
        """Note why a command could not start, and return the status a shell would.

        What a shell says and returns, so a missing tool reads the same in a
        step's log whichever language the step is in.
        """
        # subprocess gives the directory as it was passed, a Path or a str.
        if cwd is not None and str(error.filename) == str(cwd):
            self.note(f"{cwd}: {error.strerror or error}")
            return 126
        if isinstance(error, FileNotFoundError):
            self.note(f"{argv[0]}: command not found")
            return 127
        self.note(f"{argv[0]}: {error.strerror or error}")
        return 126

    def probe(self, argv: Sequence[str], *, env: dict[str, str] | None = None) -> tuple[int, str]:
        """Run a command and return its status and what it printed, both streams."""
        try:
            done = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self.env if env is None else env,
                check=False,
            )
        except FileNotFoundError:
            return 127, f"{argv[0]}: command not found"
        except OSError as error:
            return 126, f"{argv[0]}: {error.strerror or error}"
        return done.returncode, done.stdout.decode(errors="replace")

    def succeeds(self, argv: Sequence[str], *, env: dict[str, str] | None = None) -> bool:
        """Whether a command exits 0. Its output is thrown away."""
        try:
            done = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self.env if env is None else env,
                check=False,
            )
        except OSError:
            return False
        return done.returncode == 0

    def capture(
        self, argv: Sequence[str], *, quiet: bool = False, env: dict[str, str] | None = None
    ) -> str | None:
        """What a command prints, without the trailing newlines, or None if it fails.

        stderr goes with the step's output, or nowhere when `quiet`.
        """
        try:
            done = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if quiet else self._output,
                env=self.env if env is None else env,
                check=False,
            )
        except OSError:
            return None
        if done.returncode != 0:
            return None
        return done.stdout.decode(errors="replace").rstrip("\n")

    def feed(self, argv: Sequence[str], text: str) -> int:
        """Run a command with `text` on its stdin and return its status.

        Its stdout is thrown away, since the command this is for is `tee`,
        which repeats what it was given.
        """
        try:
            done = subprocess.run(
                argv,
                input=text.encode(),
                stdout=subprocess.DEVNULL,
                stderr=self._output,
                env=self.env,
                check=False,
            )
        except OSError as error:
            return self._not_started(argv, error, None)
        return done.returncode

    def note(self, text: str) -> None:
        """Add a line to the step's output, which is shown only if the step fails."""
        line = f"{text}\n".encode()
        if self._output is None:
            self.console.write(line)
        else:
            self._output.write(line)


def _stop(proc: subprocess.Popen[bytes], *, group: bool = False) -> None:
    """End a child the run is abandoning, on Ctrl-C or SIGTERM.

    Ctrl-C reaches the child on its own, the terminal sending it to the whole
    foreground group, so the short wait is usually all this does. It does not
    reach a child in a session of its own, whose whole `group` is signalled
    here, since the child's own children would otherwise run on.
    """
    try:
        proc.wait(timeout=0.25)
        return
    except subprocess.TimeoutExpired:
        pass
    if group:
        os.killpg(proc.pid, signal.SIGTERM)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if group:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        proc.wait()


def _tty_settings() -> list[Any] | None:
    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return None
    try:
        return termios.tcgetattr(fd)
    except termios.error:
        return None
    finally:
        os.close(fd)


def _unexpected(error: Exception, *, logged: bool) -> str:
    """The console's account of an exception a step did not expect.

    The type and message, so the failure has a name without opening the log.
    """
    message = str(error)
    reason = f"{type(error).__name__}: {message}" if message else type(error).__name__
    if isinstance(error, PermissionError):
        # The usual cause: a run under sudo, or an earlier root-owned install,
        # left a directory such as ~/.local owned by root.
        where = error.filename or "the path"
        reason += (
            f"; check who owns {where}, since an earlier run under sudo can leave"
            " ~/.local owned by root"
        )
    if logged:
        reason += "; see the traceback in the log"
    return reason


def _tail(path: Path, lines: int) -> bytes:
    text = b"".join(path.read_bytes().splitlines(keepends=True)[-lines:])
    if text and not text.endswith(b"\n"):
        text += b"\n"
    return text


class Runner:
    """Runs steps one at a time and remembers which failed.

    A step's output is held in a file rather than printed as it goes. Live
    stderr is not the same as quiet stderr: curl writes its progress meter
    there, nix and the direnv installer narrate there, and apt's progress bar
    leaves the cursor mid-line, so the next [install] line starts wherever the
    bar ended. Package managers and build systems narrate their whole run on
    stdout, so an apt install, a brew upgrade and a make between them bury the
    one line that matters. The log of a step that succeeds is deleted, and the
    tail of one that fails is printed where it failed, with the path to the
    whole thing. --verbose puts the output back for a step that has to be
    watched.

    The terminal's line settings are saved before each step and restored after,
    so a step that puts the tty in raw mode and dies before restoring it cannot
    leave the shell behind it unusable. An --upgrade run on 19 August 2026 did
    that: the shell it ran from was left at `-isig -opost`, so ^C and ^Z did
    nothing and every line of output started where the last one ended. Which
    step it was went unidentified, which is the argument for guarding all of
    them rather than the suspects. `close` restores them as well, since Ctrl-C
    during a step would otherwise skip the restore and leave exactly that shell
    behind.
    """

    def __init__(
        self,
        console: Console,
        settings: Settings,
        env: dict[str, str],
        host: Host | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.console = console
        self.settings = settings
        self.env = env
        self.host = host or Host.current()
        self._clock = clock
        # Each failed step's title, with why it failed, or "" where it said
        # nothing.
        self.failures: dict[str, str] = {}
        self._log_dir: Path | None = None
        self._tty: list[Any] | None = None
        # Whether any failure has been reported. A log left behind by a run
        # that reported none belongs to a step the run stopped inside.
        self._reported = False

    @property
    def failed(self) -> list[str]:
        """The titles of the steps that failed, in the order they ran."""
        return list(self.failures)

    @property
    def failed_names(self) -> frozenset[str]:
        """The names of the steps that failed, without the arguments in their titles."""
        return frozenset(title.split(" ", 1)[0] for title in self.failures)

    def run(self, step: Step) -> bool:
        """Run a step. A failure is recorded, or raised if the step is fatal."""
        self._tty = _tty_settings()
        log_path: Path | None = None
        started = self._clock()
        try:
            if self.settings.verbose or step.interactive:
                reason = self._attempt(step, None)
            else:
                log_path = self._log_path(step.name)
                # Unbuffered, so a traceback written here lands after the
                # output of the commands that ran before it.
                with log_path.open("wb", buffering=0) as output:
                    reason = self._attempt(step, output)
        finally:
            self.restore_tty()

        # Whole seconds, passed or failed: the time is for finding the slow
        # step in a log, and a failure that took ten minutes is one.
        elapsed = self._clock() - started
        if elapsed >= SLOW_SECONDS:
            self.console.log(f"{step.name} took {round(elapsed)}s")

        if reason is None:
            if log_path is not None:
                log_path.unlink()
            return True

        if log_path is not None:
            self.console.err(
                f"Output of {step.name}, last {LOG_LINES} lines (all of it: {log_path}):"
            )
            self.console.write(_tail(log_path, LOG_LINES))
        self._reported = True
        # After the log's tail, which would otherwise scroll the reason away.
        line = f"Step failed: {step.title}"
        if reason:
            line += f": {reason}"
        if log_path is not None:
            line += f" (log: {log_path})"
        self.console.err(line)
        if step.fatal:
            raise Fatal
        self.failures[step.title] = reason
        return False

    def _attempt(self, step: Step, output: IO[bytes] | None) -> str | None:
        """Run a step's action. None if it passed, or why it failed, which may be ""."""
        context = StepContext(
            self.console,
            self.settings,
            self.env,
            output,
            step.interactive,
            self.host,
            step.args,
            self.failed_names,
        )
        try:
            step.action(context)
        except StepFailed as failure:
            return str(failure)
        except Exception as error:
            # A bug in a step rather than a failed install. It still fails the
            # step alone, and the traceback goes where the step's output went.
            trace = traceback.format_exc().encode()
            if output is None:
                self.console.write(trace)
            else:
                output.write(trace)
            return _unexpected(error, logged=output is not None)
        finally:
            context.cleanup()
        return None

    def _log_path(self, name: str) -> Path:
        if self._log_dir is None:
            self._log_dir = Path(
                tempfile.mkdtemp(prefix="dotfiles-install.", dir=self.env.get("TMPDIR") or None)
            )
        return self._log_dir / f"{name}.log"

    def restore_tty(self) -> None:
        state, self._tty = self._tty, None
        if state is None:
            return
        try:
            fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        except OSError:
            return
        try:
            termios.tcsetattr(fd, termios.TCSANOW, state)
        except termios.error:
            pass
        finally:
            os.close(fd)

    def finish(self) -> int:
        """Name the failed steps again, with their reasons, and return the exit status.

        A full install runs 60 steps on Linux and 55 on macOS, printing a
        screen or two past the one that broke, so the report at the point of
        failure has scrolled away by the time the run ends.
        """
        if not self.failures:
            return 0
        count = len(self.failures)
        noun = "step" if count == 1 else "steps"
        self.console.err(f"{count} {noun} failed:")
        for title, reason in self.failures.items():
            self.console.detail(f"{title}: {reason}" if reason else title)
        return 1

    def close(self) -> None:
        """Undo what a run leaves behind. Safe to call on any way out."""
        self.restore_tty()
        if self._log_dir is None:
            return
        log_dir, self._log_dir = self._log_dir, None
        # rmdir, not rmtree: the directory is empty once every step that passed
        # has had its log deleted, and a run with a failure keeps its logs.
        try:
            log_dir.rmdir()
            return
        except OSError:
            pass
        # A run interrupted inside a step never reaches the reporting at the
        # end of `run`. The step's output is in its log, so say where.
        if not self._reported:
            self.console.err("The run stopped inside a step. Its output is in:")
            for leftover in sorted(log_dir.glob("*.log")):
                self.console.detail(str(leftover))
