"""Shared by the tests: a console whose output can be read back."""

from __future__ import annotations

import atexit
import hashlib
import io
import os
import re
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

from installer.console import Console
from installer.runner import Host, Runner, Settings, Step, StepContext

_COLOUR = re.compile(r"\033\[[0-9;]*m")


class ConsoleCase(unittest.TestCase):
    """A test with a console writing to a file, and a scratch directory."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        # Resolved, since macOS reaches its temporary directory by a symlink.
        self.scratch = os.path.realpath(scratch.name)
        self._console_path = os.path.join(self.scratch, "console")
        fd = os.open(self._console_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.addCleanup(os.close, fd)
        self.console = Console(fd)

    def said(self) -> str:
        """Everything written to the console so far, without the colours."""
        with open(self._console_path, encoding="utf-8", errors="replace") as handle:
            return _COLOUR.sub("", handle.read())


_FAKE_CURL = """#!/bin/sh
# Serves files from $FAKE_WEB in place of the network.
url="" out="" headers=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        -D) headers="$2"; shift 2 ;;
        -H) echo "$2" >>"$FAKE_WEB/sent-headers"; shift 2 ;;
        --proto | --retry | --retry-max-time) shift 2 ;;
        https://*) url="$1"; shift ;;
        *) shift ;;
    esac
done
echo "$url" >>"$FAKE_WEB/requests"
file="$FAKE_WEB/${url#https://}"
if [ ! -f "$file" ]; then
    if [ -n "$headers" ] && [ -f "$file.headers" ]; then cp "$file.headers" "$headers"; fi
    # An error body, as --fail-with-body keeps it.
    if [ -n "$out" ] && [ -f "$file.body" ]; then cp "$file.body" "$out"; fi
    code=22
    if [ -f "$file.exit" ]; then code=$(cat "$file.exit"); fi
    echo "curl: ($code) The requested URL returned error" >&2
    exit "$code"
fi
if [ -n "$headers" ]; then printf 'HTTP/2 200\\r\\n\\r\\n' >"$headers"; fi
if [ -n "$out" ]; then cp "$file" "$out"; else cat "$file"; fi
"""


# What the fakes and the steps themselves call, and nothing a step installs.
_SYSTEM_TOOLS = (
    *("awk", "basename", "bash", "cat", "chmod", "cp", "cut", "date", "dirname", "env"),
    *("find", "grep", "gzip", "head", "id", "install", "ln", "ls", "mkdir", "mktemp", "mv"),
    *("readlink", "rm", "sed", "sh", "shasum", "sha256sum", "sleep", "sort", "tail", "tar"),
    *("tee", "touch", "tr", "uname", "unzip", "wc", "xargs"),
)


_shared_fakes: Path | None = None


def _shared_fake(digest: str, script: str) -> Path:
    """The one copy of `script` that fakes link to, written again if it changed."""
    global _shared_fakes
    if _shared_fakes is None:
        _shared_fakes = Path(os.path.realpath(tempfile.mkdtemp(prefix="fakes-")))
        atexit.register(shutil.rmtree, _shared_fakes, ignore_errors=True)
    path = _shared_fakes / digest
    try:
        intact = path.stat().st_mode & 0o777 == 0o755 and path.read_text() == script
    except (OSError, UnicodeDecodeError):
        intact = False
    if not intact:
        staged = path.with_suffix(".new")
        staged.write_text(script)
        staged.chmod(0o755)
        staged.replace(path)
    return path


class StepCase(ConsoleCase):
    """A test that runs steps against stand-ins for the network and the tools.

    PATH is a directory of fakes ahead of a directory holding links to the
    system's basic tools, HOME is empty, and `curl` serves what `serve` was
    given. /usr/bin itself stays off PATH, since it holds a jq and a git on
    macOS and most of what the steps install on a CI runner.
    """

    def setUp(self) -> None:
        super().setUp()
        self._linked: set[str] = set()
        root = Path(self.scratch)
        self.home = root / "home"
        self.bin = root / "bin"
        self.web = root / "web"
        self.calls = root / "calls"
        self.system = root / "system"
        for directory in (self.home, self.bin, self.web, self.system, root / "tmp"):
            directory.mkdir()
        for tool in _SYSTEM_TOOLS:
            found = shutil.which(tool, path="/usr/bin:/bin")
            if found is not None:
                (self.system / tool).symlink_to(found)
        self.env = {
            "PATH": f"{self.bin}:{self.system}",
            "HOME": str(self.home),
            "TMPDIR": str(root / "tmp"),
            "FAKE_WEB": str(self.web),
            "FAKE_CALLS": str(self.calls),
        }
        self.fake("curl", _FAKE_CURL)
        # Not logged in, whatever the machine running the tests has.
        self.fake("gh", "#!/bin/sh\nexit 1\n")
        self.fake(
            "sudo",
            '#!/bin/sh\nwhile :; do case "$1" in -A | -E | -i) shift ;; *) break ;; esac; done\n'
            'exec "$@"\n',
        )

    def fake(self, name: str, script: str, directory: Path | None = None) -> Path:
        """An executable called `name`, in the fakes directory unless told otherwise.

        macOS checks each new executable on its first run, which took 134 ms
        against 4 ms for a later run, so a fake is a symlink to one copy per
        distinct script that every test shares, which took the suite from 154 s
        to 74 s.
        A step or fake that writes over a fake writes through to the shared
        copy, so a copy is checked before reuse and linked once per test.
        """
        path = (directory or self.bin) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        digest = hashlib.sha256(script.encode()).hexdigest()
        if digest in self._linked:
            path.write_text(script)
            path.chmod(0o755)
            return path
        self._linked.add(digest)
        path.symlink_to(_shared_fake(digest, script))
        return path

    def recording(self, name: str, failing: str = "") -> None:
        """A fake that writes its arguments to the calls file.

        It exits 1 when its first argument is `failing`, and 0 otherwise.
        """
        self.fake(
            name,
            f'#!/bin/sh\necho "{name} $*" >>"$FAKE_CALLS"\n[ "$1" != "{failing}" ]\n',
        )

    def installer(
        self, name: str, creates: str, output: str = "", into: Path | None = None
    ) -> None:
        """A recording fake that leaves an executable called `creates` behind.

        The executable prints `output`, and goes in the fakes directory unless
        `into` names another.
        """
        target = (into or self.bin) / creates
        self.fake(
            name,
            f'#!/bin/sh\necho "{name} $*" >>"$FAKE_CALLS"\nmkdir -p "{target.parent}"\n'
            f'printf \'#!/bin/sh\\necho "{output}"\\n\' >"{target}"\n'
            f'chmod +x "{target}"\n',
        )

    def called(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def serve(self, url: str, content: bytes | str) -> None:
        path = self.web / url.removeprefix("https://")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)

    def requests(self) -> list[str]:
        log = self.web / "requests"
        return log.read_text().splitlines() if log.exists() else []

    def tarball(self, files: dict[str, str]) -> bytes:
        """A .tar.gz of executable files, by path inside the archive."""
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name, text in files.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755
                archive.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    def run_step(
        self, step: Step, *, upgrade: bool = False, system: str = "Linux", machine: str = "x86_64"
    ) -> bool:
        # A stopped clock, so a step that is slow under test adds no
        # "took" line to the output the test asserts.
        runner = Runner(
            self.console,
            Settings(upgrade=upgrade),
            self.env,
            Host(system, machine),
            clock=lambda: 0.0,
        )
        try:
            return runner.run(step)
        finally:
            runner.close()

    def run_action(self, action: Callable[[StepContext], None], **kwargs: Any) -> bool:
        return self.run_step(Step("step", action), **kwargs)


def prints(text: str) -> str:
    """A shell script that prints `text`."""
    return f"#!/bin/sh\necho '{text}'\n"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
