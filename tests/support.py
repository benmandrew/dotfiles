"""Shared helpers for the tests of what chezmoi deploys from home/."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOME_SRC = REPO / "home"

# Each awk the deployed scripts can meet: gawk on Linux with Nix, mawk on stock
# Ubuntu, busybox on a small image, and one-true-awk, which macOS ships in its
# byte-reading 2020 build and nixpkgs carries in its UTF-8 second edition.
AWKS = ("gawk", "mawk", "original-awk", "onetrue-awk", "busybox")


def awk_shims(tmp: Path) -> dict[str, Path]:
    """A directory per awk found, holding an `awk` that runs it, by name.

    TEST_AWKS adds awks by path, separated by colons, for one whose binary is
    named plain `awk`, as nixpkgs' onetrue-awk is.
    """
    shims = {}
    extra = [p for p in os.environ.get("TEST_AWKS", "").split(os.pathsep) if p]
    for name in [*AWKS, *extra]:
        found = shutil.which(name)
        if not found:
            continue
        if os.sep in name:
            name = name.strip(os.sep).replace(os.sep, "_")
        directory = tmp / f"awk-{name}"
        directory.mkdir()
        shim = directory / "awk"
        if name == "busybox":
            # busybox picks its applet from argv[0], so a link named awk would
            # also work, but only where busybox was built with that applet.
            if subprocess.run([found, "awk", "BEGIN{}"], capture_output=True).returncode:
                continue
            shim.write_text(f'#!/bin/sh\nexec {found} awk "$@"\n')
            shim.chmod(0o755)
        else:
            shim.symlink_to(found)
        shims[name] = directory
    return shims


def render(template: Path, os_name: str | None = None) -> str:
    """Render one template from this checkout, as chezmoi would for os_name."""
    command = ["chezmoi", "--source", str(REPO), "execute-template"]
    if os_name:
        command += ["--override-data", json.dumps({"chezmoi": {"os": os_name}})]
    with tempfile.TemporaryDirectory() as state:
        # A state file of its own, so a test never opens the real one, which a
        # running `chezmoi apply` holds locked.
        command[1:1] = ["--persistent-state", str(Path(state) / "state.boltdb")]
        return subprocess.run(
            command, input=template.read_text(), capture_output=True, text=True, check=True
        ).stdout


def env_with_path(*front: Path, **extra: str) -> dict[str, str]:
    """The test's environment with directories put first on PATH.

    Without git's own variables: a pre-commit hook runs with GIT_INDEX_FILE
    and others set, and a git command in a test would act on that repository.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PATH"] = os.pathsep.join([*map(str, front), env.get("PATH", "")])
    env.update(extra)
    return env
