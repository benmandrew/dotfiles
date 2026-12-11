"""What each platform installs, in order."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Union

from .runner import Step
from .steps import STEPS


@dataclass(frozen=True)
class Require:
    """Commands that must be on PATH by this point, or the run ends."""

    commands: tuple[str, ...]


@dataclass(frozen=True)
class OptionalStep:
    """A step for a tool only some machines want. See optional.py."""

    key: str
    # One line, shown above the prompt.
    description: str
    step: Step


Item = Union[Step, Require, OptionalStep]


@dataclass(frozen=True)
class Plan:
    # Checked before anything runs, sudo included.
    requires: tuple[str, ...]
    items: tuple[Item, ...]
    # Set for every step of the run.
    env: tuple[tuple[str, str], ...] = ()


class UnsupportedPlatform(Exception):
    pass


def _step(name: str, *args: str, interactive: bool = False, fatal: bool = False) -> Step:
    """The step of that name, with what this plan gives it."""
    step = STEPS[name]
    if not (args or interactive or fatal):
        return step
    return replace(step, args=args, interactive=interactive, fatal=fatal)


def _steps(*names: str) -> tuple[Step, ...]:
    return tuple(_step(name) for name in names)


LINUX = Plan(
    requires=("sudo", "ssh-keygen", "dpkg", "apt"),
    # A step's output is held in a file while it runs, so a debconf dialog
    # would be both invisible and unanswerable. noninteractive is the frontend
    # that never opens one, taking each package's default instead.
    env=(("DEBIAN_FRONTEND", "noninteractive"),),
    items=(
        # Prerequisites, deliberately fatal: the rest of the install is built
        # on these, so a failure here ends the run rather than being collected
        # and reported at the end.
        _step(
            "install_apt_packages_if_missing",
            "git",
            "curl",
            "gpg",
            "build-essential",
            "entr",
            "libevent-dev",
            "libncurses-dev",
            "pkg-config",
            "bubblewrap",
            "bison",
            "autoconf",
            "unzip",
            fatal=True,
        ),
        _step("install_perf", fatal=True),
        # Early, so every later step and the user's own work runs against the
        # newer git rather than jammy's 2.34.1. fish goes ahead of
        # install_login_shell, which makes it the login shell.
        *_steps(
            "install_git",
            "install_fish",
            "install_login_shell",
            "install_inotify_limits",
            "install_vscode_unattended_upgrades",
            "install_tmux_from_source",
            "install_cmake",
            "install_nix",
            "install_direnv",
            "install_nix_direnv",
            "install_rust",
            "install_rust_analyzer",
            "install_eza",
            "install_fd",
            "install_bat",
            "install_btop",
            "install_ripgrep",
            "install_git_delta",
            "install_jq",
            "install_zstd",
            "install_hyperfine",
            "install_zoxide",
            "install_fzf",
            "install_fifc",
            "install_nvm_fish",
            "install_atuin",
            "install_gh",
            "install_gh_stack",
            "install_gh_stack_skill",
            "install_tailscale",
            "install_claude_code",
            "install_node",
            "install_uv",
            "install_clangd",
            "install_pyright",
            "install_bash_ls",
            "install_lua_ls",
            "install_go",
            "install_moor",
            "install_glow",
            "install_treehouse",
            "install_git_absorb",
            "install_gitleaks",
            "install_sccache",
            "install_ripgrep_all",
            "install_difftastic",
            "install_cargo_nextest",
            "install_ansible_lint",
            "install_elan",
            "install_cargo_extras",
            "install_tdf",
            "install_ccusage",
            "install_pi",
            "install_tmux_plugins",
            "install_ghostty",
            "install_nerd_font",
            "install_terminal_font",
            "install_pop_shell_extension",
        ),
        OptionalStep(
            "obsidian",
            "Obsidian: notes app, plus obsync and the 15-minute vault sync cron entry it"
            " schedules. Ships the 'obsidian' CLI, but needs the GUI app running — a"
            " dev-machine tool, not a server one.",
            _step("install_obsidian_stack"),
        ),
        OptionalStep(
            "site-fonts",
            "Site fonts: Libertinus Serif and Iosevka Slab Extended, the typefaces of"
            " benmandrew.com, for Obsidian's CSS snippet. The Iosevka archive is a 123 MB"
            " download.",
            _step("install_site_fonts"),
        ),
        OptionalStep(
            "zathura",
            "zathura: keyboard-driven PDF viewer, with SyncTeX inverse search into VS Code."
            " A GUI app — noise on a server.",
            _step("install_zathura"),
        ),
        OptionalStep(
            "latex",
            "LaTeX: upstream TeX Live in ~/.local/texlive with latexmk and biber, for"
            " building papers. Several gigabytes, and pointless where no one writes"
            " documents.",
            _step("install_latex"),
        ),
        OptionalStep(
            "typst",
            "Typst: markup typesetting compiler, a single binary in ~/.local/bin. For"
            " writing documents, not for a server.",
            _step("install_typst"),
        ),
        OptionalStep(
            "docker",
            "Docker: container engine with the buildx and compose plugins. Adds you to the"
            " docker group, which is root-equivalent.",
            _step("install_docker"),
        ),
        OptionalStep(
            "opam",
            "opam: OCaml package manager, with a default switch holding ocaml-lsp-server"
            " and ocamlformat for Neovim. Compiles OCaml itself where the machine has"
            " none, seven to ten minutes in CI — only for a machine someone writes OCaml"
            " on.",
            _step("install_opam"),
        ),
        OptionalStep(
            "doom-emacs",
            "Doom Emacs: terminal Emacs from the nix profile, with Doom in evil mode, as an"
            " alternative to Neovim. The next chezmoi apply installs its packages.",
            _step("install_doom_emacs"),
        ),
        _step("install_neovim_if_missing"),
        # After every other step: it runs each tool to get its completion
        # script.
        _step("install_shell_completions"),
    ),
)

MACOS = Plan(
    # The sudo helpers start once these are found, which puts them ahead of
    # install_homebrew: its installer runs `sudo -k` on exit unless sudo is
    # already active. The Command Line Tools are in place before any of this,
    # scripts/install.sh needing them for python3.
    requires=("sudo", "curl", "ssh-keygen"),
    items=(
        # Ahead of install_homebrew deliberately. Nix needs only curl and sh,
        # and the first brew command of the run wipes the sudo timestamp, so
        # running it here lets `sudo -i nix upgrade-nix` use the credential
        # taken moments ago. This saves a prompt on its own, without the
        # askpass helper.
        _step("install_nix"),
        # Homebrew's installer prompts, so its output cannot be held.
        _step("install_homebrew", interactive=True, fatal=True),
        Require(("brew",)),
        _step("install_brew_formulae_if_missing", "git", "fish", "tmux", "node", "entr"),
        *_steps(
            "install_login_shell",
            "install_cmake",
            "install_direnv",
            "install_nix_direnv",
            "install_rust",
            "install_rust_analyzer",
            "install_eza",
            "install_fd",
            "install_bat",
            "install_btop",
            "install_ripgrep",
            "install_git_delta",
            "install_jq",
            "install_zstd",
            "install_hyperfine",
            "install_zoxide",
            "install_fzf",
            "install_fifc",
            "install_nvm_fish",
            "install_atuin",
            "install_gh",
            "install_gh_stack",
            "install_gh_stack_skill",
            "install_tailscale",
            "install_claude_code",
            "install_uv",
            "install_clangd",
            "install_pyright",
            "install_bash_ls",
            "install_lua_ls",
            "install_moor",
            "install_glow",
            "install_treehouse",
            "install_git_absorb",
            "install_gitleaks",
            "install_sccache",
            "install_ripgrep_all",
            "install_difftastic",
            "install_cargo_nextest",
            "install_ansible_lint",
            "install_elan",
            "install_cargo_extras",
            "install_tdf",
            "install_ccusage",
            "install_pi",
            "install_tmux_plugins",
            "install_ghostty",
            "install_nerd_font",
            "install_terminal_font",
        ),
        OptionalStep(
            "obsidian",
            "Obsidian: notes app, plus obsync and the 15-minute vault sync LaunchAgent it"
            " schedules. Ships the 'obsidian' CLI, but needs the GUI app running — a"
            " dev-machine tool, not a server one.",
            _step("install_obsidian_stack"),
        ),
        OptionalStep(
            "site-fonts",
            "Site fonts: Libertinus Serif and Iosevka Slab Extended, the typefaces of"
            " benmandrew.com, for Obsidian's CSS snippet. The Iosevka archive is a 123 MB"
            " download.",
            _step("install_site_fonts"),
        ),
        OptionalStep(
            "zathura",
            "zathura: keyboard-driven PDF viewer, with SyncTeX inverse search into VS Code."
            " A GUI app — noise on a server.",
            _step("install_zathura"),
        ),
        OptionalStep(
            "latex",
            "LaTeX: TeX Live with latexmk and biber, for building papers. Several"
            " gigabytes, and pointless where no one writes documents.",
            _step("install_latex"),
        ),
        OptionalStep(
            "typst",
            "Typst: markup typesetting compiler, a single binary in ~/.local/bin. For"
            " writing documents, not for a server.",
            _step("install_typst"),
        ),
        OptionalStep(
            "docker",
            "Docker: container engine with the buildx and compose plugins. Docker Desktop"
            " on macOS, a GUI app that runs a Linux VM.",
            _step("install_docker"),
        ),
        OptionalStep(
            "opam",
            "opam: OCaml package manager, with a default switch holding ocaml-lsp-server"
            " and ocamlformat for Neovim. Compiles OCaml itself where the machine has"
            " none, seven to ten minutes in CI — only for a machine someone writes OCaml"
            " on.",
            _step("install_opam"),
        ),
        OptionalStep(
            "doom-emacs",
            "Doom Emacs: terminal Emacs from Homebrew, with Doom in evil mode, as an"
            " alternative to Neovim. The next chezmoi apply installs its packages.",
            _step("install_doom_emacs"),
        ),
        _step("install_neovim_if_missing"),
        # After every other step: it runs each tool to get its completion
        # script.
        _step("install_shell_completions"),
    ),
)


# Commands that take their name from neither the step that installs them
# (install_<name>) nor a package a step is given, mapped to the name that does.
# The rest are found from the plan itself, so a new step needs no entry here.
_SOURCES = {
    "cargo": "rust",
    "rustc": "rust",
    "rustup": "rust",
    "npm": "node",
    "npx": "node",
    "rg": "ripgrep",
    "nvim": "neovim",
    "delta": "git_delta",
    "difft": "difftastic",
    "rga": "ripgrep_all",
    "make": "build-essential",
    "gcc": "build-essential",
    "cc": "build-essential",
}

# System commands that no step installs, by the Ubuntu package that holds
# them, for the prerequisites a fresh machine may lack.
_PACKAGES = {
    "ssh-keygen": "openssh-client",
    "sudo": "sudo",
    "glib-compile-schemas": "libglib2.0-bin",
    "crontab": "cron",
}


def _installer(plan: Plan, name: str) -> tuple[Step, bool] | None:
    """The step that installs `name`, and whether it does so as a package it was given."""
    stem = name.replace("-", "_")
    for item in plan.items:
        step = item.step if isinstance(item, OptionalStep) else item
        if not isinstance(step, Step):
            continue
        if step.name in (f"install_{stem}", f"install_{stem}_if_missing"):
            return step, False
        if name in step.args:
            return step, True
    return None


def missing_command(plan: Plan, command: str, failed: frozenset[str] = frozenset()) -> str:
    """Say a command is missing, and which step or package should have put it there.

    `failed` names the steps that have failed so far, so the message can point
    at the failure the missing command follows from.
    """
    name = _SOURCES.get(command, command)
    found = _installer(plan, name)
    if found is not None:
        step, as_package = found
        source = f"from the {name} package, " if as_package else ""
        outcome = "; see its failure above" if step.name in failed else ""
        return f"Missing required command: {command} ({source}installed by {step.name}{outcome})"
    package = _PACKAGES.get(command)
    if package is not None:
        return f"Missing required command: {command} (install the {package} package)"
    return f"Missing required command: {command}"


def plan_for(system: str, machine: str) -> Plan:
    """The plan for `uname -s` and `uname -m`."""
    if system == "Linux":
        return LINUX
    if system == "Darwin":
        if machine != "arm64":
            raise UnsupportedPlatform("macOS is only supported on arm64")
        return MACOS
    raise UnsupportedPlatform(f"unsupported OS '{system}'")
