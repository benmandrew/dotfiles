from __future__ import annotations

import hashlib

from installer.steps import STEPS, zathura

from .support import StepCase

# A brew whose answers come from files under $HOME: `formulae` lists what is
# installed, `tapped` and `trusted` exist once the tap is, and the tap's
# checkout is $HOME/tap. Installing synctex copies the formula's Version line
# into synctex.pc. Building zathura links SyncTeX, which `linked` records, only
# when synctex.pc says 2 or later, and applies the patch, which `patched`
# records, when the formula names one that exists with the sha256 it gives.
# `zathura-version` holds the installed version. A build with auto-update on
# fails, since a real one would stash the formula edits first.
BREW = """#!/bin/sh
pc="$HOME/opt/synctex/lib/pkgconfig/synctex.pc"
version() { cat "$HOME/zathura-version" 2>/dev/null || echo 2026.02.09; }
case "$*" in
    tap) [ -e "$HOME/tapped" ] && echo homebrew-zathura/zathura; exit 0 ;;
    "trust --json v1")
        if [ -e "$HOME/trusted" ]; then echo '{"taps": ["homebrew-zathura/zathura"]}'
        else echo '{"taps": []}'; fi
        exit 0 ;;
    "list --formula "*) grep -qx "$3" "$HOME/formulae" 2>/dev/null; exit ;;
    "list --versions zathura")
        grep -qx zathura "$HOME/formulae" 2>/dev/null || exit 1
        echo "zathura $(version)"; exit 0 ;;
    "--prefix "*) echo "$HOME/opt/$2"; exit 0 ;;
    "--repo homebrew-zathura/zathura") echo "$HOME/tap"; exit 0 ;;
esac
echo "brew $*" >>"$FAKE_CALLS"
[ "$*" != "$FAKE_BREW_FAILS" ] || exit 1
build() {
    [ -n "$HOMEBREW_NO_AUTO_UPDATE" ] || { echo "auto-update stashed the tap edit" >&2; exit 1; }
}
build_synctex() {
    build
    mkdir -p "${pc%/*}"
    grep '^Version:' "$HOME/tap/Formula/synctex.rb" >"$pc"
    grep -qx synctex "$HOME/formulae" 2>/dev/null || echo synctex >>"$HOME/formulae"
}
build_zathura() {
    build
    if grep -q '^Version: [2-9]' "$pc"; then touch "$HOME/linked"; else rm -f "$HOME/linked"; fi
    formula="$HOME/tap/Formula/zathura.rb"
    patch=$(sed -n 's|^ *url "file://\\(.*\\)"$|\\1|p' "$formula")
    sha=$(sed -n 's|^ *sha256 "\\(.*\\)"$|\\1|p' "$formula")
    rm -f "$HOME/patched"
    if [ -n "$patch" ]; then
        [ "$(shasum -a 256 "$patch" | cut -d' ' -f1)" = "$sha" ] || exit 1
        touch "$HOME/patched"
    fi
}
case "$1 $2" in
    "install zathura") [ -e "$pc" ] || build_synctex; build_zathura ;;
    "reinstall synctex") build_synctex ;;
    "reinstall zathura") build_zathura ;;
    "upgrade zathura")
        if [ -n "${FAKE_ZATHURA_UPGRADES_TO:-}" ]; then
            build_zathura
            echo "$FAKE_ZATHURA_UPGRADES_TO" >"$HOME/zathura-version"
        fi ;;
esac
case "$1" in install) echo "$2" >>"$HOME/formulae" ;; esac
"""
# Lists libsynctex once a build has linked it.
OTOOL = """#!/bin/sh
echo "$2:"
[ -e "$HOME/linked" ] && printf '\\t/opt/homebrew/opt/synctex/lib/libsynctex.dylib\\n'
exit 0
"""
# Lists the backend once its link is in place.
ZATHURA = """#!/bin/sh
echo "zathura 2026.02.09"
plugin="$HOME/opt/zathura/lib/zathura/libpdf-poppler.dylib"
[ -e "$plugin" ] && echo "(plugin) pdf-poppler (2026.2.3) ($plugin)"
exit 0
"""
SYNCTEX_FORMULA = """class Synctex < Formula
  def install
    open("synctex.pc.in", "w") do |file|
      file.puts "Name: synctex
Version: {version}
Libs: -L${{libdir}} -lsynctex"
    end
  end
end
"""
ZATHURA_FORMULA = """class Zathura < Formula
  depends_on "synctex" => :optional

  on_macos do
    option "with-no-titlebar", "Remove the title bar on macOS"
  end
end
"""
DIGEST = hashlib.sha256(zathura.PATCH.read_bytes()).hexdigest()
STAMP = f"zathura 2026.02.09\npatch {DIGEST}\n"
HINT = (
    "[install] zathura on macOS is a command-line tool. To also get a /Applications bundle\n"
    "[install]   that opens PDFs on double-click, run the tap's convert-into-app.sh:\n"
    "[install]   https://github.com/homebrew-zathura/homebrew-zathura\n"
)
REBUILD = "[install] Rebuilding zathura, which was not built with the current focus-click patch\n"


class ZathuraMacosTest(StepCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake("brew", BREW)
        self.fake("otool", OTOOL)
        self.fake("zathura", ZATHURA)
        self.plugin = self.home / "opt/zathura-pdf-poppler/libpdf-poppler.dylib"
        self.plugin.parent.mkdir(parents=True)
        self.plugin.touch()
        self.synctex = self.home / "tap/Formula/synctex.rb"
        self.synctex.parent.mkdir(parents=True)
        self.tap_writes("1.21.0")
        self.formula = self.home / "tap/Formula/zathura.rb"
        self.formula.write_text(ZATHURA_FORMULA)
        self.pc = self.home / "opt/synctex/lib/pkgconfig/synctex.pc"
        self.stamp = self.home / ".local/state/dotfiles/zathura-build"

    def tap_writes(self, version: str) -> None:
        self.synctex.write_text(SYNCTEX_FORMULA.format(version=version))

    def installed(self, pc: str = "2.0.0", linked: bool = True, stamp: str | None = STAMP) -> None:
        """A machine with all three formulae, synctex.pc saying `pc`."""
        for name in ("tapped", "trusted"):
            (self.home / name).touch()
        (self.home / "formulae").write_text("synctex\nzathura\nzathura-pdf-poppler\n")
        self.pc.parent.mkdir(parents=True)
        self.pc.write_text(f"Version: {pc}\n")
        if linked:
            (self.home / "linked").touch()
        if stamp is not None:
            self.stamp.parent.mkdir(parents=True)
            self.stamp.write_text(stamp)

    def assert_tap_restored(self) -> None:
        self.assertEqual(self.synctex.read_text(), SYNCTEX_FORMULA.format(version="1.21.0"))
        self.assertEqual(self.formula.read_text(), ZATHURA_FORMULA)

    def mac(self, upgrade: bool = False) -> bool:
        return self.run_step(
            STEPS["install_zathura"], system="Darwin", machine="arm64", upgrade=upgrade
        )

    def test_install(self) -> None:
        self.assertTrue(self.mac())
        self.assertEqual(
            self.said(),
            "[install] Tapping homebrew-zathura/zathura\n"
            "[install] Trusting tap homebrew-zathura/zathura\n"
            "[install] Installing zathura\n"
            "[install] Installing zathura-pdf-poppler\n" + HINT,
        )
        self.assertEqual(
            self.called(),
            [
                "brew tap homebrew-zathura/zathura",
                "brew trust --tap homebrew-zathura/zathura",
                "brew install zathura --with-synctex",
                "brew install zathura-pdf-poppler",
            ],
        )
        link = self.home / "opt/zathura/lib/zathura/libpdf-poppler.dylib"
        self.assertEqual(link.resolve(), self.plugin.resolve())
        # synctex and zathura were built from the edited formulae, which are
        # then put back.
        self.assertEqual(self.pc.read_text(), "Version: 2.0.0\n")
        self.assertTrue((self.home / "patched").exists())
        self.assertEqual(self.stamp.read_text(), STAMP)
        self.assert_tap_restored()

    def test_present_and_upgrade(self) -> None:
        self.installed()
        self.assertTrue(self.mac())
        self.assertEqual(self.said(), "[install] zathura already installed; skipping\n" + HINT)
        self.assertEqual(self.called(), [])
        self.assertTrue(self.mac(upgrade=True))
        self.assertEqual(
            self.called(),
            ["brew upgrade zathura --with-synctex", "brew upgrade zathura-pdf-poppler"],
        )

    def test_an_upgrade_that_builds_records_the_new_version(self) -> None:
        self.installed()
        self.env["FAKE_ZATHURA_UPGRADES_TO"] = "2026.12.01"
        self.assertTrue(self.mac(upgrade=True))
        self.assertNotIn("Rebuilding", self.said())
        self.assertEqual(
            self.called(),
            ["brew upgrade zathura --with-synctex", "brew upgrade zathura-pdf-poppler"],
        )
        self.assertTrue((self.home / "patched").exists())
        self.assertEqual(self.stamp.read_text(), f"zathura 2026.12.01\npatch {DIGEST}\n")

    def test_a_build_without_a_stamp_is_rebuilt(self) -> None:
        self.installed(stamp=None)
        self.assertTrue(self.mac())
        self.assertEqual(
            self.said(), "[install] zathura already installed; skipping\n" + REBUILD + HINT
        )
        self.assertEqual(self.called(), ["brew reinstall zathura --with-synctex"])
        self.assertTrue((self.home / "patched").exists())
        self.assertEqual(self.stamp.read_text(), STAMP)
        self.assert_tap_restored()
        # Once rebuilt, the next run leaves it.
        self.assertTrue(self.mac())
        self.assertEqual(self.called(), ["brew reinstall zathura --with-synctex"])

    def test_a_build_of_another_version_or_patch_is_rebuilt(self) -> None:
        self.installed(stamp=None)
        self.stamp.parent.mkdir(parents=True)
        for stamp in (f"zathura 2026.01.01\npatch {DIGEST}\n", "zathura 2026.02.09\npatch 00\n"):
            with self.subTest(stamp=stamp):
                self.stamp.write_text(stamp)
                self.calls.unlink(missing_ok=True)
                self.assertTrue(self.mac())
                self.assertEqual(self.called(), ["brew reinstall zathura --with-synctex"])
                self.assertEqual(self.stamp.read_text(), STAMP)

    def test_a_stale_synctex_is_rebuilt_before_zathura(self) -> None:
        self.installed(pc="1.21.0", linked=False)
        self.assertTrue(self.mac())
        self.assertEqual(
            self.said(),
            "[install] Reinstalling synctex, whose synctex.pc is older than zathura accepts\n"
            "[install] zathura already installed; skipping\n"
            "[install] Rebuilding zathura, which was built without SyncTeX\n" + HINT,
        )
        self.assertEqual(
            self.called(),
            ["brew reinstall synctex", "brew reinstall zathura --with-synctex"],
        )
        self.assert_tap_restored()

    def test_a_zathura_without_synctex_is_rebuilt(self) -> None:
        self.installed(linked=False)
        self.assertTrue(self.mac())
        self.assertEqual(self.called(), ["brew reinstall zathura --with-synctex"])

    def test_a_failed_build_names_the_patch_and_puts_the_tap_back(self) -> None:
        self.env["FAKE_BREW_FAILS"] = "install zathura --with-synctex"
        self.assertFalse(self.mac())
        self.assertIn("if macos-focus-click-selection.diff no longer applies", self.said())
        self.assertFalse(self.stamp.exists())
        self.assert_tap_restored()

    def test_a_formula_patched_by_hand_is_left_alone(self) -> None:
        by_hand = ZATHURA_FORMULA.replace(
            "  on_macos do",
            f'  patch do\n    url "file://{zathura.PATCH}"\n    sha256 "{DIGEST}"\n  end\n\n'
            "  on_macos do",
        )
        self.formula.write_text(by_hand)
        self.assertTrue(self.mac())
        self.assertTrue((self.home / "patched").exists())
        self.assertEqual(self.formula.read_text(), by_hand)
        self.assertEqual(self.stamp.read_text(), STAMP)

    def test_a_formula_without_the_anchor_builds_unpatched(self) -> None:
        self.formula.write_text("class Zathura < Formula\nend\n")
        self.assertTrue(self.mac())
        self.assertIn(
            "has no on_macos block to place macos-focus-click-selection.diff", self.said()
        )
        self.assertFalse((self.home / "patched").exists())
        self.assertEqual(self.stamp.read_text(), "zathura 2026.02.09\npatch none\n")

    def test_a_fixed_tap_is_left_alone(self) -> None:
        self.tap_writes("2.1.0")
        self.assertTrue(self.mac())
        self.assertNotIn("leaving it unedited", self.said())
        self.assertEqual(self.synctex.read_text(), SYNCTEX_FORMULA.format(version="2.1.0"))

    def test_an_unknown_tap_change_warns_and_fails_without_synctex(self) -> None:
        self.tap_writes("1.22.0")
        self.assertFalse(self.mac())
        self.assertIn("no longer writes Version: 1.21.0 into synctex.pc", self.said())
        self.assertIn("does not link libsynctex", self.said())
        self.assertEqual(self.synctex.read_text(), SYNCTEX_FORMULA.format(version="1.22.0"))

    def test_a_zathura_that_loads_no_plugin(self) -> None:
        self.installed()
        self.fake("zathura", '#!/bin/sh\necho "zathura 2026.02.09"\n')
        self.assertFalse(self.mac())
        self.assertIn("lists no pdf-poppler plugin", self.said())

    def test_a_viewer_without_its_backend_gets_one(self) -> None:
        self.installed()
        (self.home / "formulae").write_text("synctex\nzathura\n")
        self.assertTrue(self.mac())
        self.assertEqual(self.called(), ["brew install zathura-pdf-poppler"])

    def test_an_untrusted_tap_that_stays_untrusted(self) -> None:
        self.env["FAKE_BREW_FAILS"] = "trust --tap homebrew-zathura/zathura"
        self.assertFalse(self.mac())
        self.assertEqual(len(self.called()), 2)

    def test_a_backend_without_the_plugin(self) -> None:
        self.plugin.unlink()
        self.assertFalse(self.mac())
        self.assertIn("upstream layout changed", self.said())
        self.assertNotIn("convert-into-app", self.said())


# The expression spans lines, so the call log is compared as text.
INSTALL = f"nix profile install --impure --expr {zathura.NIX_EXPR}\n"
REMOVE = "nix profile remove zathura-with-plugins\n"


class ZathuraLinuxTest(StepCase):
    def setUp(self) -> None:
        super().setUp()
        self.env["WAYLAND_DISPLAY"] = "wayland-0"
        self.zathura = self.home / ".nix-profile" / "bin" / "zathura"
        self.marker = self.home / ".nix-profile" / zathura.PPI_PATCH_MARKER
        self.listing = self.home / "profile.json"
        self.listing.write_text('{"elements": {}}')
        # `nix profile install` leaves a zathura in the profile and lists it,
        # with the PPI marker saying $FAKE_PPI_PATCH.
        self.env["FAKE_PPI_PATCH"] = "applied"
        self.fake(
            "nix",
            f'#!/bin/sh\nif [ "$2" = list ]; then cat "{self.listing}"; exit 0; fi\n'
            'echo "nix $*" >>"$FAKE_CALLS"\n'
            '[ "$2" = install ] || exit 0\n'
            f'mkdir -p "{self.zathura.parent}" "{self.marker.parent}"\n'
            f"printf '#!/bin/sh\\n' >\"{self.zathura}\"\n"
            f'chmod +x "{self.zathura}"\n'
            f'echo "$FAKE_PPI_PATCH" >"{self.marker}"\n',
        )

    def installed(self, patch: str) -> None:
        """A profile that already holds zathura, built with the marker saying `patch`."""
        self.listing.write_text('{"elements": {"zathura-with-plugins": {"active": true}}}')
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text(patch + "\n")

    def linux(self, upgrade: bool = False) -> bool:
        return self.run_step(STEPS["install_zathura"], upgrade=upgrade)

    def test_headless(self) -> None:
        del self.env["WAYLAND_DISPLAY"]
        self.assertTrue(self.linux())
        self.assertEqual(
            self.said(),
            "[install] zathura: no display session detected; skipping on headless Linux\n",
        )
        self.assertEqual(self.called(), [])

    def test_install(self) -> None:
        self.assertTrue(self.linux())
        self.assertEqual(self.said(), "[install] Installing zathura\n")
        self.assertEqual(self.calls.read_text(), INSTALL)

    def test_present_and_upgrade(self) -> None:
        self.installed("applied")
        self.assertTrue(self.linux())
        self.assertEqual(self.said(), "[install] zathura already installed; skipping\n")
        self.assertEqual(self.called(), [])
        self.assertTrue(self.linux(upgrade=True))
        self.assertEqual(self.calls.read_text(), REMOVE + INSTALL)

    def test_an_unreadable_listing_installs(self) -> None:
        self.listing.write_text("not json")
        self.assertTrue(self.linux())
        self.assertEqual(self.said(), "[install] Installing zathura\n")

    def test_a_build_without_the_marker_is_rebuilt(self) -> None:
        self.listing.write_text('{"elements": {"zathura-with-plugins": {"active": true}}}')
        self.assertTrue(self.linux())
        self.assertEqual(
            self.said(),
            "[install] zathura: the installed build predates the PPI patch; rebuilding\n"
            "[install] Installing zathura\n",
        )
        self.assertEqual(self.calls.read_text(), REMOVE + INSTALL)

    def test_a_patch_that_no_longer_applies_warns_without_failing(self) -> None:
        self.env["FAKE_PPI_PATCH"] = "skipped"
        self.assertTrue(self.linux())
        self.assertIn("zathura: the PPI patch did not apply (skipped)", self.said())
        self.assertIn("https://github.com/pwmt/zathura/issues/1084", self.said())
        self.assertEqual(self.calls.read_text(), INSTALL)
        # The warning repeats on a run that skips the install.
        self.listing.write_text('{"elements": {"zathura-with-plugins": {"active": true}}}')
        self.assertTrue(self.linux())
        self.assertEqual(self.calls.read_text(), INSTALL)
        self.assertEqual(self.said().count("did not apply"), 2)
