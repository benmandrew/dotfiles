# Install Scripts

`install.sh` bootstraps the Python runner in `installer/`; every step is a function in `installer/steps/`, and `verify-install.sh` checks the result. `lint-templates.sh` sits here so the `scripts/*.sh` lint glob covers it.

## Python

The installer must run on Python 3.9 (the Xcode Command Line Tools ship 3.9.6) with the standard library alone, so a fresh machine needs nothing installed first. Never export `PYTHONPATH`, which would reach every tool a step runs. mypy checks against 3.10 at the oldest, so test the floor with `make test-py PYTHON=/Library/Developer/CommandLineTools/usr/bin/python3`.

## Steps

Steps are *idempotent*: they skip a tool already present and upgrade only under `--upgrade`. Steps share one environment, `context.env`, so a step that changes `PATH` changes it for every later step. A failing step fails alone unless it has `fatal=True`. `install_homebrew` is the only interactive step; the Command Line Tools install lives in `install.sh` because `/usr/bin/python3` is a stub without them. `install_shell_completions` runs last, since it invokes each installed binary. Keep `[install]` log lines stable, since tests assert them. A comment that gives a fix its reason moves with the code.

**Prove the binary runs.** Every path that installs or upgrades an executable ends with `tools.require_runs`, since an installer's exit status says nothing about what it left behind: `claude update` once exited 0 and left an npm stub in place of the native binary. The probe makes no network calls, opens no GUI and writes nothing.

**Download through the helper.** Every fetch goes through `fetch.download`, or a verified variant where upstream or GitHub publishes a digest; a comment notes where none exists. `--retry-all-errors` stays off, since it retries a 404 through the whole backoff. Vendor installers run from a downloaded file, never `curl | sh`. Extract with `release.unpack`, which uses `tar -xf`, never `-xzf`.

**Pin versions.** Tags in `pins.sh` are spelled exactly as upstream publishes them, one `NAME_VERSION="value"` line each with no expansion and no trailing comment, since `installer/pins.py` parses the file. `BTOP_VERSION` holds at 1.4.4, since later releases need GNU Compiler Collection (GCC) 14 and jammy ships GCC 11. Obsidian on Linux uses `desktop_version`, since the newest release can be Android-only.

**Pin the system toolchain.** Source builds use `SYSTEM_PATH` and the `/usr/bin` compilers, since the direnv devShell's nix gcc wrapper cannot see `/usr/include`. `cargo install` also drops `SDKROOT`, `DEVELOPER_DIR` and every `NIX_` variable, which `/usr/bin/cc` follows into `/nix/store`, and vendors libgit2, so eza links nothing from Homebrew.

**Take cargo tools prebuilt.** Fall back to `cargo install --locked` only where upstream publishes no binary; `--locked` stops eza's `palette` pin breaking. Prefer *musl*, since gnu builds need a newer glibc than Ubuntu 22.04 ships. A copy in `~/.cargo/bin` counts as absent, as `verify-install.sh` searches there first.

**Write exact guards.** Match the version number, never a field, since `btop` and `atuin` pad theirs and tags carry a `v`; a mismatch reinstalls on every `--upgrade`. Guard every artefact a step installs, not only its binary.

**Keep apt non-interactive.** `DEBIAN_FRONTEND=noninteractive` stays set, since a debconf dialog inside a held step is invisible. Call `apt-get`, never `apt`, which lacks a stable command-line interface, and build the command with `apt.apt_get`, which waits for the dpkg lock that a fresh Ubuntu's unattended-upgrades holds.

**Sudo.** The askpass helper and keepalive start before `install_homebrew`, whose installer runs `sudo -k` on exit unless sudo is already active. Homebrew resets the sudo timestamp on every invocation, which is why the helper exists. Leave `-A` off a sudo call that must never prompt.

**Optional tools.** `OptionalTools.enabled` asks once and never infers. Test for a terminal by opening `/dev/tty`, since the device node is readable without one.

## Per-tool constraints

- `install_git` runs after the two fatal steps; the git-core personal package archive (PPA) key must match `GIT_CORE_PPA_FINGERPRINT`. `install_fish` takes fish 4 from the `fish-shell/release-4` PPA, since jammy's apt holds 3.3.1, and its key must match `FISH_PPA_FINGERPRINT`. Both add their PPA through `apt.add_ppa`.
- tmux needs 3.4 for the `hyperlinks` terminal feature; Neovim needs 0.12 for built-in completion.
- `install_login_shell` makes fish the login shell, from `/usr/bin/fish` on Linux and `/opt/homebrew/bin/fish` on macOS, never one under `~/.nix-profile`. It reads the shell from `getent passwd` or `dscl`, never `$SHELL`, which stays stale until the next login. It skips an account missing from `/etc/passwd`, which chsh cannot change. The login-PATH probe in `verify-install.sh` takes the same paths.
- nix settings belong in `home/dot_config/nix/nix.conf`; `enable_nix_flakes` is only a fallback for a machine that has not run `chezmoi apply`. `configure_nix_trusted_user` is required, since the daemon silently ignores restricted settings from untrusted users.
- `install_nix_direnv` downloads `direnvrc` directly, since `nix profile install` took 18 seconds in CI to place that one file. Upstream attaches no file to a release, so `DIRENVRC_SHA256` moves with `NIX_DIRENV_VERSION`. The step sets `NIX_DIRENV_FALLBACK_NIX`, which the nixpkgs build had patched in.
- `install_opam` is optional, since compiling OCaml for the default switch took 396 to 595 seconds on a CI runner.
- `install_gh_stack` and `install_gh_stack_skill` pass without an authenticated gh, which nothing here provides. The skill takes `--scope user`, since the default writes into the current repository. `gh skill` is a preview command and the likeliest to break.
- On Linux ARM64, Obsidian's `chrome-sandbox` must be setuid root, which Electron requires.
- Obsidian config stays out of chezmoi, since Obsidian and obsync rewrite it. The vault clone stays manual, its address exposing an otherwise proxied origin. macOS schedules obsync by LaunchAgent, since its cron lacks Full Disk Access and Homebrew.
- Never install the `font-iosevka-slab` cask: it is a 495 MB collection, and WezTerm took 2 s to find its font in it on every zoom. Take the unhinted Iosevka packages. Libertinus downloads unverified, as no digest exists for it. Fonts come from upstream, never from the site's woff2 files.
- Iosevka Term comes from the release zip, since Homebrew has only its Nerd Font build, under another family name. `MEMBERS` in `steps/terminal_font.py` must include the faces Ghostty's `font-style` keys name.
- Ghostty on Linux is the classic snap, the one source that builds for jammy; Ubuntu packages it from 26.04, and the community debs start there too.
- The zathura tap needs `brew trust` under Homebrew 6, as does `Noah4ever/tap` in the `deps` Make target. `zathurarc` relies on SyncTeX, so `--with-synctex` goes on install and upgrade. The tap's synctex formula writes `Version: 1.21.0` into `synctex.pc`, and zathura's meson build silently drops SyncTeX below 2, so the step edits the formula only while its own builds run, with `HOMEBREW_NO_AUTO_UPDATE` set, and judges the build by `otool -L`, never the install receipt. The zathura formula gets the macOS focus-click patch from `installer/patches/` the same way, since the installer runs before `chezmoi apply`; the binary shows no sign of the patch, so a stamp in `~/.local/state/dotfiles/zathura-build` records the version and patch digest of the last build. Backend installs and upgrades run inside the edits, since they can rebuild zathura. `_link_pdf_plugin` runs every time, since zathura scans only `$(brew --prefix zathura)/lib/zathura`. Poppler keeps one renderer on both platforms. Linux takes zathura from the nix profile, since jammy's 0.4.9 lags when recolouring; the profile entry comes from an expression that sets `useMupdf = false`, so an upgrade removes and re-adds it. The expression also stops zathura reading the monitor's PPI (pwmt/zathura#1084) with a sed edit, never a diff, and records whether the edit applied in `share/zathura/chezmoi-ppi-patch`. An edit that no longer applies warns on every run but never fails the build. A profile entry without the marker is rebuilt.
- `install_latex` on Linux installs upstream TeX Live, since apt holds it at the distro's year. It fetches `install-tl` and its SHA-512 from one resolved mirror, since `mirror.ctan.org` otherwise serves the pair from different mirrors. The old year is deleted only after the new one runs.
- `install_doom_emacs` takes Linux's Emacs from the nix profile, since jammy's apt holds 27.1 and Doom needs 29.1. It runs `bin/doom` with `EMACS` set, since an older Emacs can come first on `PATH`. No probe calls `bin/doom`, which writes a log on every run.
- `install_pop_shell_extension` builds Pop Shell from `master_jammy`, the branch for GNOME Shell 40 to 44, at the commit `COMMIT` pins; `--upgrade` takes the branch tip. It runs `make compile`, never `local-install`, which rebinds the keys `desktop_keys` owns and logs the session out. Enabling it removes Forge from `enabled-extensions`, since two tiling extensions fight over every window.
- `install_pi` runs Pi's script in a session with no terminal, since it reads its answers from `/dev/tty` whatever its stdin. `--upgrade` moves an npm install to a managed one, and removes npm's copy first, since the script otherwise links `pi` outside `~/.local/bin`.
- No step registers Model Context Protocol (MCP) servers.

## `verify-install.sh`

Every `check_cmd` needs a probe that exits 0 with no side effects, GUI or network, since a stub on `PATH` passes `command -v`; `--no-probe` needs a comment saying why. Anything the installer may legitimately skip needs a warning check here, or a correctly provisioned machine fails.
