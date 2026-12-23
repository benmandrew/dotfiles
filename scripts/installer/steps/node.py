"""Node.js on Linux, the tools that come as npm packages, and Pi.

macOS takes node from the Homebrew formulae in the plan.
"""

from __future__ import annotations

import os

from .. import apt, fetch, tools
from ..runner import Step, StepContext, StepFailed

MIN_MAJOR = 20
SETUP_URL = "https://deb.nodesource.com/setup_lts.x"
PI_URL = "https://pi.dev/install.sh"
PI_PACKAGE = "@earendil-works/pi-coding-agent"
# What the script writes, under the home directory, beside the releases.
PI_MARKER = ".pi/agent/install/managed-install.json"


def _major(context: StepContext) -> str:
    """The major version of the node on PATH: `v22.11.0` gives `22`."""
    version = context.capture(["node", "--version"], quiet=True) or ""
    return version.partition(".")[0].replace("v", "")


def _new_enough(major: str) -> bool:
    return major.isdigit() and int(major) >= MIN_MAJOR


def install_node(context: StepContext) -> None:
    if context.which("node") is not None:
        major = _major(context)
        if _new_enough(major):
            if not context.upgrade:
                context.log(f"Node.js {major} already installed; skipping")
                return
            # Through NodeSource's setup script again, since its apt source
            # names one major version and an apt upgrade stays on it past end
            # of life.
            context.log("Upgrading Node.js to the current LTS")
        else:
            context.log(f"Node.js {major} < {MIN_MAJOR}; upgrading to LTS")
    else:
        context.log("Installing Node.js LTS")

    # The distro-provided libnode-dev ships headers (e.g. common.gypi) that the
    # NodeSource nodejs package also ships, so dpkg refuses to unpack nodejs
    # while libnode-dev is still installed.
    if apt.installed(context, "libnode-dev"):
        context.log("Removing distro libnode-dev (conflicts with NodeSource nodejs package)")
        tools.sudo(context, apt.apt_get("remove", "-y", "libnode-dev"), check=False)

    setup = context.tmpdir() / "setup_lts.x"
    fetch.download(context, SETUP_URL, setup)
    if tools.sudo(context, ["-E", "bash", setup], check=False) != 0:
        raise StepFailed("NodeSource setup script failed")
    apt.install(context, "nodejs")
    # Without the NodeSource repository in place, apt installs the distro's
    # nodejs, which on jammy is 12.
    major = _major(context) if context.which("node") is not None else ""
    if not _new_enough(major):
        raise StepFailed(
            f"Node.js is {major or 'absent'} after installing; need at least {MIN_MAJOR}"
        )


def _npm_global(context: StepContext, package: str) -> None:
    """Install `package` and prove its launcher, of the same name, runs."""
    tools.npm_install_g(context, package)
    target = tools.local_bin(context) / package
    tools.note_shadowed(context, package, target)
    tools.require_runs(context, target)


def install_pyright(context: StepContext) -> None:
    if not tools.announce(context, "pyright", context.which("pyright") is not None):
        return
    tools.require_command(context, "npm")
    _npm_global(context, "pyright")


def install_bash_ls(context: StepContext) -> None:
    # For the bashls server the Neovim config enables. npm's package is the
    # only distribution upstream publishes.
    name = "bash-language-server"
    if not tools.announce(context, name, context.which(name) is not None):
        return
    tools.require_command(context, "npm")
    _npm_global(context, name)


def install_ccusage(context: StepContext) -> None:
    tools.require_command(context, "npm")
    if not tools.announce(context, "ccusage", context.which("ccusage") is not None):
        return
    _npm_global(context, "ccusage")


def install_pi(context: StepContext) -> None:
    # The Pi coding agent, from pi.dev's script: a managed install under
    # ~/.pi/agent/install, which `pi update` upgrades.
    tools.require_command(context, "npm")
    found = context.which("pi")
    if not tools.announce(context, "pi", found is not None):
        return
    bin_dir = tools.local_bin(context)
    npm_copy = context.home / ".local" / "lib" / "node_modules" / PI_PACKAGE
    if npm_copy.is_dir():
        # Removed here, though the script migrates an npm install itself: it
        # chooses where to link pi while npm's copy still holds ~/.local/bin,
        # so the link lands in a directory that may not be on PATH.
        context.log("Replacing the npm install of pi with a managed one")
        context.run(
            ["npm", "uninstall", "-g", "--prefix", str(context.home / ".local"), PI_PACKAGE]
        )
    elif found is not None and (context.home / PI_MARKER).is_file():
        tools.retry_once(context, ["pi", "update"])
        tools.require_runs(context, "pi")
        return
    # The script links pi into the first directory it knows on PATH. It reads
    # its answers from /dev/tty, so it gets a session without one, where it
    # takes the defaults.
    env = {**context.env, "PATH": f"{bin_dir}{os.pathsep}{context.env.get('PATH', '')}"}
    tools.run_downloaded(context, PI_URL, ["sh"], env=env, new_session=True)
    target = bin_dir / "pi"
    tools.note_shadowed(context, "pi", target)
    tools.require_runs(context, target)


STEPS = (
    Step("install_node", install_node),
    Step("install_pyright", install_pyright),
    Step("install_bash_ls", install_bash_ls),
    Step("install_ccusage", install_ccusage),
    Step("install_pi", install_pi),
)
