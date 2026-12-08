"""zathura, a keyboard-driven PDF viewer.

The managed zathurarc wires up SyncTeX inverse search into VS Code, so the
build has to have SyncTeX support: the nixpkgs build does, but the macOS
formula makes it an :optional dependency, hence --with-synctex.

Linux takes zathura from the nix profile, since Ubuntu 22.04's apt holds 0.4.9.
That version recolours each page pixel by pixel on its one render thread, so
with `recolor` on, a quick run of scroll keys queued renders that kept the view
lagging after the keys stopped. nixpkgs' wrapper bundles the PDF backend with
zathura, and picks MuPDF unless told otherwise; the expression turns that off.
An entry added from an expression has no flake attribute for `nix profile
upgrade` to follow, so an upgrade removes it and adds it again.

The Linux build also stops zathura reading the monitor's PPI. zathura draws a
page at zoom x PPI / 72 and reads the PPI again on every reload, but not when
the window moves to another monitor; with a 143 PPI panel beside a 108 PPI
display, a reload made the page jump 32% in size and lose its place
(pwmt/zathura#1084). Without the PPI, zathura uses a fixed 100 on every
monitor. The build edits the source with sed at the function's first line
rather than applying a diff, and writes whether the edit applied to
PPI_PATCH_MARKER. When upstream changes that line, the build still succeeds
with zathura unpatched, and this step says so on every run until the
expression is updated or the edit dropped; check #1084 first, since a fix
there makes the edit unnecessary.

macOS has no zathura in homebrew-core, so this uses the community tap. That tap
builds from source and ships each document backend as its own formula, so a
bare `brew install zathura` renders nothing at all; the backend plugin is not a
nicety. The plugin also has to be linked into place by hand: its formula
installs the .dylib into its own keg, while zathura only scans
$(brew --prefix zathura)/lib/zathura. That directory sits inside zathura's own
keg, so every reinstall or upgrade of zathura removes the link, and zathura
then opens an empty window with "Found no plugins" in its debug log.

--with-synctex alone did not give the macOS build SyncTeX. zathura 2026.02.09
asks meson for synctex >= 2, and the tap's synctex formula builds the 1.22
parser but writes "Version: 1.21.0" into the synctex.pc it installs. meson
logged "Found 1.21.0 but need: '>=2'", dropped SyncTeX and finished without an
error, and the install receipt still listed --with-synctex. The parser
declares every function zathura's SyncTeX code calls, so the step writes 2.0.0
into the formula while it builds, and puts the tap's text back afterwards:
`brew update` stashes a dirty tap, so a kept edit would leave one stash per
run. Every brew call made while the formula is edited sets
HOMEBREW_NO_AUTO_UPDATE, since an auto-update would stash the edit before the
build read it. synctex.pc is written when synctex is installed, so synctex is
rebuilt before zathura, and the step checks the linked library rather than the
receipt.

The macOS build also carries a local patch, PATCH, added to the tap's zathura
formula the same way. On macOS the click that focuses the window never arrives
as a button press, but the motion events with the button held do, so the
selection grew from its reset point (-1, -1) and the click selected and copied
everything from the top-left of the page to the pointer. The patch starts the
selection at the first motion point instead. The binary shows no sign of the
patch, so BUILD_STAMP records the zathura version and the patch's sha256 after
each build, and a mismatch rebuilds. The patch lives in this repository rather
than under ~/.config, since the installer runs before `chezmoi apply`.

poppler is the backend on both platforms. The tap recommends mupdf and mupdf is
the faster renderer, but only in ratio: measured on a 6-page typst paper, a
single-page re-render, which is all watch mode does, is 24.3ms under mupdf
against 30.2ms under poppler, and typst's own compile of the same document is
92ms. A ~6ms edge is invisible next to that, and it costs 71MB of mupdf plus a
second renderer's quirks to learn. poppler is already present on most machines
and is what Debian ships, so one backend covers both platforms.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import ExitStack
from pathlib import Path

from .. import brew, tools
from ..runner import Step, StepContext, StepFailed

TAP = "homebrew-zathura/zathura"
BACKEND = "zathura-pdf-poppler"
PLUGIN = "libpdf-poppler.dylib"
SYNCTEX = "synctex"
# What the tap's synctex formula writes into synctex.pc, and what it should.
STALE_PC_VERSION = "1.21.0"
PC_VERSION = "2.0.0"
# zathura's meson build asks for synctex >= 2.
SYNCTEX_NEEDED = "2"
_PC_VERSION_LINE = re.compile(r"^Version: (\S+)$", re.MULTILINE)
PATCH = Path(__file__).resolve().parent.parent / "patches" / "macos-focus-click-selection.diff"
# The patch block goes before this line of the tap's zathura formula, where a
# hand-made edit built and ran.
_PATCH_ANCHOR = re.compile(r"^  on_macos do$", re.MULTILINE)
BUILD_STAMP = Path("dotfiles/zathura-build")
NIX_ENTRY = "zathura-with-plugins"
PPI_PATCH_MARKER = Path("share/zathura/chezmoi-ppi-patch")
NIX_EXPR = """\
let
  p = (builtins.getFlake "nixpkgs").legacyPackages.${builtins.currentSystem};
  z = p.zathuraPkgs.overrideScope (final: prev: {
    useMupdf = false;
    zathura_core = prev.zathura_core.overrideAttrs (old: {
      postPatch = (old.postPatch or "") + ''
        anchor='^void zathura_update_view_ppi(zathura_t\\* zathura) {$'
        if grep -q "$anchor" zathura/zathura.c; then
          sed -i "/$anchor/a return; /* pwmt/zathura#1084 */" zathura/zathura.c
          grep -q 'pwmt/zathura#1084' zathura/zathura.c
          ppiPatch=applied
        else
          ppiPatch=skipped
        fi
      '';
      postInstall = (old.postInstall or "") + ''
        mkdir -p $out/share/zathura
        echo "$ppiPatch" >$out/share/zathura/chezmoi-ppi-patch
      '';
    });
  });
in z.zathuraWrapper
"""


def _tap_is_trusted(context: StepContext) -> bool:
    try:
        taps = json.loads(context.capture(["brew", "trust", "--json", "v1"]) or "")["taps"]
    except (ValueError, LookupError, TypeError):
        return False
    return isinstance(taps, list) and TAP in taps


def _install_macos(context: StepContext) -> None:
    if TAP not in (context.capture(["brew", "tap"]) or "").splitlines():
        context.log(f"Tapping {TAP}")
        context.call(["brew", "tap", TAP])
    # Homebrew 6 refuses to load formulae from an unofficial tap until it is
    # trusted. The refusal is a per-formula error rather than a failed tap, so
    # without this the step walks straight past it and "succeeds" having built
    # nothing. Answering yes to the optional-tool prompt is the opt-in;
    # re-asking per tap would make the install interactive again.
    if not _tap_is_trusted(context):
        context.log(f"Trusting tap {TAP}")
        context.run(["brew", "trust", "--tap", TAP])
    formulae = Path(context.capture(["brew", "--repo", TAP]) or "") / "Formula"
    with ExitStack() as edits:
        _fix_synctex_pc_version(context, edits, formulae / "synctex.rb")
        patch = _add_focus_click_patch(context, edits, formulae / "zathura.rb")
        _build_macos(context, patch)
    _link_pdf_plugin(context)
    tools.require_runs(context, "zathura", "--version")
    _check_build(context)
    context.log("zathura on macOS is a command-line tool. To also get a /Applications bundle")
    context.log("  that opens PDFs on double-click, run the tap's convert-into-app.sh:")
    context.log("  https://github.com/homebrew-zathura/homebrew-zathura")


def _build_macos(context: StepContext, patch: str) -> None:
    """Install or rebuild synctex, zathura and the backend from the edited tap.

    `patch` is the sha256 of the patch the zathura formula applies, or "".
    """
    env = {**context.env, "HOMEBREW_NO_AUTO_UPDATE": "1"}
    # A fresh zathura install builds synctex as its dependency, after the
    # formula edit, so only a synctex already installed needs a rebuild.
    if brew.formula_installed(context, SYNCTEX) and not tools.version_gte(
        _synctex_pc_version(context) or "0", SYNCTEX_NEEDED
    ):
        context.log("Reinstalling synctex, whose synctex.pc is older than zathura accepts")
        context.run(["brew", "reinstall", SYNCTEX], env=env)
    if not brew.formula_installed(context, "zathura"):
        context.log("Installing zathura")
        _build_zathura(context, ["brew", "install", "zathura", "--with-synctex"], env, patch)
    elif context.upgrade:
        context.log("Upgrading zathura")
        before = _zathura_version(context)
        # `brew upgrade` reuses the options a formula was installed with and
        # appends any given here, so --with-synctex also repairs a build that
        # predates it. It builds nothing when zathura is current, and then the
        # stamp still describes the installed build.
        context.run(["brew", "upgrade", "zathura", "--with-synctex"], env=env)
        if _zathura_version(context) != before:
            _write_stamp(context, patch)
    else:
        context.log("zathura already installed; skipping")
    # Guarded separately from zathura itself: the two are distinct formulae,
    # and an interrupted first run can leave the viewer without a backend.
    # Inside the formula edits, since the backend depends on zathura and an
    # upgrade of it can upgrade zathura too.
    if not brew.formula_installed(context, BACKEND):
        context.log(f"Installing {BACKEND}")
        context.run(["brew", "install", BACKEND], env=env)
    elif context.upgrade:
        context.log(f"Upgrading {BACKEND}")
        context.run(["brew", "upgrade", BACKEND], env=env)
    if not _links_synctex(context):
        context.log("Rebuilding zathura, which was built without SyncTeX")
    elif _read_stamp(context) != _stamp(context, patch):
        context.log("Rebuilding zathura, which was not built with the current focus-click patch")
    else:
        return
    _build_zathura(context, ["brew", "reinstall", "zathura", "--with-synctex"], env, patch)


def _build_zathura(context: StepContext, argv: list[str], env: dict[str, str], patch: str) -> None:
    """Build zathura with `argv` and record the build in the stamp."""
    try:
        context.run(argv, env=env)
    except StepFailed as failure:
        if not patch:
            raise
        # brew leaves the zathura that was there before a failed build.
        raise StepFailed(
            f"{failure}; if {PATCH.name} no longer applies to this zathura, update or drop"
            " it in scripts/installer/patches (build log: ~/Library/Logs/Homebrew/zathura)"
        ) from failure
    _write_stamp(context, patch)


def _edit_for_build(edits: ExitStack, path: Path, original: str, edited: str) -> None:
    """Write `edited` to `path` until `edits` closes, then put `original` back.

    `brew update` stashes a dirty tap, so an edit left in place would leave
    one stash per run.
    """
    path.write_text(edited)
    edits.callback(path.write_text, original)


def _fix_synctex_pc_version(context: StepContext, edits: ExitStack, formula: Path) -> None:
    """Have the tap's synctex formula write PC_VERSION while `edits` is open."""
    try:
        original = formula.read_text()
    except OSError:
        original = ""
    versions = _PC_VERSION_LINE.findall(original)
    if versions == [STALE_PC_VERSION]:
        edited = _PC_VERSION_LINE.sub(f"Version: {PC_VERSION}", original)
        _edit_for_build(edits, formula, original, edited)
    elif not (len(versions) == 1 and tools.version_gte(versions[0], SYNCTEX_NEEDED)):
        # The tap changed in a way this edit does not know; guessing could
        # break the formula, and the check after the build fails loudly if
        # SyncTeX is still missing.
        context.log(
            f"zathura: {formula} no longer writes Version: {STALE_PC_VERSION} into"
            " synctex.pc; leaving it unedited"
        )


def _add_focus_click_patch(context: StepContext, edits: ExitStack, formula: Path) -> str:
    """Have the tap's zathura formula apply PATCH while `edits` is open.

    Returns the patch's sha256, or "" when the formula will not apply it.
    """
    digest = hashlib.sha256(PATCH.read_bytes()).hexdigest()
    try:
        original = formula.read_text()
    except OSError:
        original = ""
    if PATCH.name in original:
        # Edited by hand already, as it was before this step carried the patch.
        return digest
    anchor = _PATCH_ANCHOR.search(original)
    if anchor is None:
        context.log(
            f"zathura: {formula} has no on_macos block to place {PATCH.name} before;"
            " building without it"
        )
        return ""
    block = (
        "  # Added by the dotfiles installer while it builds.\n"
        "  patch do\n"
        f'    url "{PATCH.as_uri()}"\n'
        f'    sha256 "{digest}"\n'
        "  end\n\n"
    )
    edited = original[: anchor.start()] + block + original[anchor.start() :]
    _edit_for_build(edits, formula, original, edited)
    return digest


def _zathura_version(context: StepContext) -> str:
    return context.capture(["brew", "list", "--versions", "zathura"], quiet=True) or ""


def _stamp_path(context: StepContext) -> Path:
    state = context.env.get("XDG_STATE_HOME") or str(context.home / ".local/state")
    return Path(state) / BUILD_STAMP


def _stamp(context: StepContext, patch: str) -> str:
    """What the stamp says of a zathura built now with `patch`."""
    return f"{_zathura_version(context)}\npatch {patch or 'none'}\n"


def _read_stamp(context: StepContext) -> str | None:
    try:
        return _stamp_path(context).read_text()
    except OSError:
        return None


def _write_stamp(context: StepContext, patch: str) -> None:
    path = _stamp_path(context)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_stamp(context, patch))


def _synctex_pc_version(context: StepContext) -> str | None:
    """The version the installed synctex.pc declares, or None without one."""
    prefix = context.capture(["brew", "--prefix", SYNCTEX]) or ""
    try:
        text = (Path(prefix) / "lib/pkgconfig/synctex.pc").read_text()
    except OSError:
        return None
    found = _PC_VERSION_LINE.search(text)
    return found.group(1) if found else None


def _links_synctex(context: StepContext) -> bool:
    prefix = context.capture(["brew", "--prefix", "zathura"]) or ""
    libraries = context.capture(["otool", "-L", str(Path(prefix) / "bin/zathura")], quiet=True)
    return "libsynctex" in (libraries or "")


def _check_build(context: StepContext) -> None:
    """Fail unless zathura has SyncTeX and loads the PDF backend."""
    if not _links_synctex(context):
        raise StepFailed(
            "zathura: the build does not link libsynctex, so Ctrl+click cannot reach the"
            " editor; see the build's meson log under ~/Library/Logs/Homebrew/zathura"
        )
    _, said = context.probe(["zathura", "--version"])
    if "(plugin) pdf-poppler" not in said:
        raise StepFailed(
            "zathura: `zathura --version` lists no pdf-poppler plugin, so PDFs open blank"
        )


def _link_pdf_plugin(context: StepContext) -> None:
    # `brew --prefix <formula>` answers with the opt path whether or not the
    # formula is installed, so check installation separately or a failed
    # install gets misreported as an upstream layout change.
    if not brew.formula_installed(context, BACKEND):
        raise StepFailed(f"zathura: {BACKEND} is not installed; cannot link the PDF backend")
    zathura_prefix = context.capture(["brew", "--prefix", "zathura"]) or ""
    plugin_prefix = context.capture(["brew", "--prefix", BACKEND]) or ""
    plugin = Path(plugin_prefix) / PLUGIN
    if not plugin.is_file():
        raise StepFailed(f"zathura: no {PLUGIN} under {plugin_prefix}; upstream layout changed")
    plugins = Path(zathura_prefix) / "lib/zathura"
    plugins.mkdir(parents=True, exist_ok=True)
    link = plugins / PLUGIN
    link.unlink(missing_ok=True)
    link.symlink_to(plugin)


def _in_nix_profile(context: StepContext) -> bool:
    listing = context.capture(["nix", "profile", "list", "--json"], quiet=True) or ""
    try:
        return NIX_ENTRY in json.loads(listing)["elements"]
    except (ValueError, LookupError, TypeError):
        return False


def _ppi_patch(context: StepContext) -> str | None:
    """What the build wrote to the marker, or None for a build that predates it."""
    try:
        return (context.home / ".nix-profile" / PPI_PATCH_MARKER).read_text().strip()
    except OSError:
        return None


def _install_linux(context: StepContext) -> None:
    tools.require_command(context, "nix")
    present = _in_nix_profile(context)
    patch = _ppi_patch(context) if present else None
    if present and patch is None:
        # An entry built before the PPI edit counts as absent, so the edit
        # reaches it without --upgrade.
        context.log("zathura: the installed build predates the PPI patch; rebuilding")
    if tools.announce(context, "zathura", present and patch is not None):
        if present:
            context.run(["nix", "profile", "remove", NIX_ENTRY])
        context.run(["nix", "profile", "install", "--impure", "--expr", NIX_EXPR])
        zathura = context.home / ".nix-profile" / "bin" / "zathura"
        tools.note_shadowed(context, "zathura", zathura)
        tools.require_runs(context, zathura, "--version")
        patch = _ppi_patch(context)
    if patch != "applied":
        context.log(
            f"zathura: the PPI patch did not apply ({patch or 'no marker'}), so a reload can"
            " change the page size again"
        )
        context.log(
            "  upstream changed zathura_update_view_ppi; check"
            " https://github.com/pwmt/zathura/issues/1084, then update or drop the"
            " edit in NIX_EXPR in scripts/installer/steps/zathura.py"
        )


def install_zathura(context: StepContext) -> None:
    if context.host.system == "Darwin":
        _install_macos(context)
        return

    # A GUI document viewer buys nothing on a machine with no display.
    if not (context.env.get("DISPLAY") or context.env.get("WAYLAND_DISPLAY")):
        context.log("zathura: no display session detected; skipping on headless Linux")
        return
    _install_linux(context)


STEPS = (Step("install_zathura", install_zathura),)
