from __future__ import annotations

from installer import fetch, release
from installer.runner import StepContext

from .support import StepCase, sha256

A = "a" * 64
B = "b" * 64


class ManifestTest(StepCase):
    def test_one_line_per_asset(self) -> None:
        manifest = f"{A}  tool.tar.gz.sbom.json\n{B}  tool.tar.gz\n"
        self.assertEqual(fetch.manifest_sha256(manifest, "tool.tar.gz"), B)

    def test_bsd_binary_marker(self) -> None:
        self.assertEqual(fetch.manifest_sha256(f"{A} *tool.tar.gz\n", "tool.tar.gz"), A)

    def test_bare_hash(self) -> None:
        self.assertEqual(fetch.manifest_sha256(f"{A.upper()}\n", "tool.tar.gz"), A)

    def test_no_entry(self) -> None:
        self.assertIsNone(fetch.manifest_sha256(f"{A}  other.tar.gz\n", "tool.tar.gz"))
        self.assertIsNone(fetch.manifest_sha256("not-a-hash  tool.tar.gz\n", "tool.tar.gz"))
        self.assertIsNone(fetch.manifest_sha256("", "tool.tar.gz"))


class DownloadTest(StepCase):
    URL = "https://example.test/release/tool.tar.gz"
    MANIFEST = "https://example.test/release/checksums.txt"

    def fetched(self, context: StepContext) -> None:
        dest = context.tmpdir() / "tool.tar.gz"
        fetch.download_verified(context, self.URL, dest, self.MANIFEST)
        self.assertEqual(dest.read_bytes(), b"payload")

    def test_verified_download(self) -> None:
        self.serve(self.URL, b"payload")
        self.serve(self.MANIFEST, f"{sha256(b'payload')}  tool.tar.gz\n")
        self.assertTrue(self.run_action(self.fetched))
        self.assertEqual(self.said(), "")

    def test_missing_file(self) -> None:
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(
            f": Download failed: {self.URL} (HTTP error; curl exit 22) (log: ", self.said()
        )
        # curl's own message is in the step's output.
        self.assertIn("curl: (22)", self.said())

    def test_http_status_is_named(self) -> None:
        # curl 8 reports a refused HTTP/2 request as exit 56, so the status
        # the headers carry wins over the exit code.
        self.serve(f"{self.URL}.headers", "HTTP/2 302\r\n\r\nHTTP/2 404\r\n\r\n")
        self.serve(f"{self.URL}.exit", "56\n")
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(f": Download failed: {self.URL} (HTTP 404) (log: ", self.said())

    def test_curl_failures_are_named(self) -> None:
        for code, reason in (
            (6, "could not resolve example.test"),
            (7, "could not connect to example.test"),
            (28, "timed out"),
            (35, "TLS handshake failed"),
            (56, "connection reset"),
            (60, "TLS certificate not trusted"),
            (99, ""),
        ):
            with self.subTest(code=code):
                self.serve(f"{self.URL}.exit", f"{code}\n")
                self.assertFalse(self.run_action(self.fetched))
                detail = f"{reason}; curl exit {code}" if reason else f"curl exit {code}"
                self.assertIn(f": Download failed: {self.URL} ({detail}) (log: ", self.said())

    def test_missing_manifest(self) -> None:
        self.serve(self.URL, b"payload")
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(
            ": Could not fetch the checksum manifest for tool.tar.gz:"
            f" Download failed: {self.MANIFEST} (HTTP error; curl exit 22) (log: ",
            self.said(),
        )

    def test_wrong_checksum(self) -> None:
        self.serve(self.URL, b"payload")
        self.serve(self.MANIFEST, f"{A}  tool.tar.gz\n")
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(
            f": Checksum mismatch for tool.tar.gz from {self.URL}: expected {A},"
            f" got {sha256(b'payload')}. Re-run if the download was truncated; if it"
            " persists, upstream re-published the asset (log: ",
            self.said(),
        )

    def test_manifest_without_the_asset(self) -> None:
        self.serve(self.URL, b"payload")
        self.serve(self.MANIFEST, f"{A}  other.tar.gz\n")
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(f": No sha256 for tool.tar.gz in {self.MANIFEST} (log: ", self.said())


class ReleaseTest(StepCase):
    URL = "https://github.com/o/r/releases/download/v1.0/tool.tar.gz"

    def fetched(self, context: StepContext) -> None:
        release.download(context, "o/r", "v1.0", "tool.tar.gz")

    def test_a_missing_asset_points_at_the_pin(self) -> None:
        self.serve(f"{self.URL}.headers", "HTTP/2 404\r\n\r\n")
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(
            ": tool.tar.gz was not found in o/r v1.0 (HTTP 404); upstream may have deleted or"
            " renamed it. Check the pin in scripts/pins.sh, or run `make pins` (log: ",
            self.said(),
        )

    def test_other_failures_pass_through(self) -> None:
        self.serve(f"{self.URL}.headers", "HTTP/2 503\r\n\r\n")
        self.assertFalse(self.run_action(self.fetched))
        self.assertIn(f": Download failed: {self.URL} (HTTP 503) (log: ", self.said())

    def test_an_archive_that_will_not_unpack(self) -> None:
        def unpack(context: StepContext) -> None:
            archive = context.tmpdir() / "tool.tar.gz"
            archive.write_text("<html>Not Found</html>\n")
            release.unpack(context, archive)

        self.assertFalse(self.run_action(unpack))
        self.assertIn(
            ": Could not unpack tool.tar.gz (an error page or a truncated download?): `tar -C ",
            self.said(),
        )
