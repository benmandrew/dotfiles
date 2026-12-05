from __future__ import annotations

import json
from unittest import mock

from installer import github
from installer.runner import StepContext

from .support import StepCase, sha256

API = "https://api.github.com/repos"


def response(head: str, message: str = "", code: int = 22) -> github.Response:
    body = json.dumps({"message": message}) if message else ""
    return github.Response(code, head, body)


class FailureReasonTest(StepCase):
    LIMIT = "HTTP/2 403\r\nX-RateLimit-Remaining: 0\r\nx-ratelimit-reset: 1790000000\r\n"

    def reason(self, answer: github.Response, authenticated: bool = False) -> str:
        return github.failure_reason(answer, authenticated=authenticated)

    def test_anonymous_rate_limit(self) -> None:
        reason = self.reason(response(self.LIMIT, "API rate limit exceeded for 192.0.2.1."))
        spent = r"^the anonymous rate limit of 60 calls an hour is spent until \d\d:\d\d "
        self.assertRegex(reason, spent)
        self.assertIn("set GITHUB_TOKEN or run gh auth login", reason)

    def test_token_rate_limit_suggests_no_token(self) -> None:
        reason = self.reason(response(self.LIMIT), authenticated=True)
        self.assertRegex(reason, r"^the token's hourly rate limit is spent until \d\d:\d\d ")
        self.assertNotIn("GITHUB_TOKEN", reason)

    def test_secondary_rate_limit_from_retry_after(self) -> None:
        head = "HTTP/2 403\r\nretry-after: 30\r\nx-ratelimit-remaining: 4000\r\n"
        self.assertEqual(
            self.reason(response(head)),
            "secondary rate limit, for too many calls too fast; retry after 30 s",
        )

    def test_secondary_rate_limit_from_the_message(self) -> None:
        message = "You have exceeded a secondary rate limit. Please wait a few minutes."
        self.assertEqual(
            self.reason(response("HTTP/2 403\r\n", message)),
            "secondary rate limit, for too many calls too fast; retry after a minute",
        )

    def test_other_refusals_carry_githubs_message(self) -> None:
        answer = response("HTTP/2 403\r\n", "Resource not accessible by integration")
        self.assertEqual(
            self.reason(answer, authenticated=True),
            "HTTP 403: Resource not accessible by integration",
        )
        self.assertEqual(
            self.reason(response("HTTP/2 404\r\n", "Not Found")),
            "HTTP 404: Not Found; made without a token",
        )

    def test_long_messages_are_cut(self) -> None:
        reason = self.reason(response("HTTP/2 500\r\n", "x" * 400), authenticated=True)
        self.assertEqual(len(reason), len("HTTP 500: ") + 160)
        self.assertTrue(reason.endswith("..."))

    def test_rejected_token(self) -> None:
        self.assertEqual(
            self.reason(response("HTTP/2 401\r\n", "Bad credentials"), authenticated=True),
            "the token was rejected (HTTP 401: Bad credentials)",
        )

    def test_status_after_a_redirect(self) -> None:
        head = "HTTP/1.1 301\r\n\r\nHTTP/2 404\r\n"
        self.assertEqual(self.reason(response(head), authenticated=True), "HTTP 404")

    def test_network_failures(self) -> None:
        self.assertEqual(
            self.reason(response("", code=6)), "could not resolve api.github.com; curl exit 6"
        )
        self.assertEqual(self.reason(response("", code=28)), "timed out; curl exit 28")
        self.assertEqual(self.reason(response("", code=52)), "no response; curl exit 52")


class ApiTest(StepCase):
    def ask(self, repo: str) -> list[str]:
        """The tag latest_tag gives for `repo`, as a list so a failed step leaves it empty."""
        tags: list[str] = []
        self.ok = self.run_action(lambda context: tags.append(github.latest_tag(context, repo)))
        return tags

    def test_latest_tag_compact_and_pretty(self) -> None:
        self.serve(f"{API}/a/compact/releases/latest", '{"id":1,"tag_name":"v1.2.3"}')
        self.serve(f"{API}/a/pretty/releases/latest", '{\n  "tag_name": "v4.5.6"\n}\n')
        self.assertEqual(self.ask("a/compact"), ["v1.2.3"])
        self.assertEqual(self.ask("a/pretty"), ["v4.5.6"])

    def test_latest_tag_with_a_prefix(self) -> None:
        releases = [
            {"tag_name": "cvss/v3.0.0"},
            {"tag_name": "tool/v0.2.0"},
            {"tag_name": "tool/v0.1.0"},
        ]
        self.serve(f"{API}/a/mono/releases?per_page=50", json.dumps(releases))
        self.assertEqual(self.ask("a/mono:tool/"), ["tool/v0.2.0"])

    def test_no_tag_in_the_response(self) -> None:
        self.serve(f"{API}/a/empty/releases/latest", "{}")
        self.assertEqual(self.ask("a/empty"), [])
        self.assertIn(": No release tag for a/empty in the GitHub API response (log: ", self.said())

    def test_failure_gives_the_reason(self) -> None:
        self.serve(f"{API}/a/gone/releases/latest.headers", "HTTP/2 404\r\n\r\n")
        self.assertEqual(self.ask("a/gone"), [])
        self.assertIn(
            ": GitHub API request failed for a/gone (HTTP 404; made without a token) (log: ",
            self.said(),
        )

    def test_failure_carries_the_body(self) -> None:
        latest = f"{API}/a/hidden/releases/latest"
        self.serve(f"{latest}.headers", "HTTP/2 403\r\n\r\n")
        self.serve(f"{latest}.body", '{"message": "Repository access blocked"}')
        self.assertEqual(self.ask("a/hidden"), [])
        self.assertIn(
            "(HTTP 403: Repository access blocked; made without a token) (log: ", self.said()
        )

    def test_network_failure_names_curls_reason(self) -> None:
        self.serve(f"{API}/a/offline/releases/latest.exit", "6\n")
        self.assertEqual(self.ask("a/offline"), [])
        self.assertIn("(could not resolve api.github.com; curl exit 6) (log: ", self.said())

    def scripted(self, *answers: github.Response) -> list[str]:
        """Answer API calls in turn, and return the token each call carried."""
        tokens: list[str] = []
        queue = list(answers)

        def answer(context: StepContext, path: str, token: str) -> github.Response:
            tokens.append(token)
            return queue.pop(0)

        patcher = mock.patch.object(github, "_request", answer)
        patcher.start()
        self.addCleanup(patcher.stop)
        return tokens

    def test_a_rejected_token_is_dropped(self) -> None:
        self.env["GITHUB_TOKEN"] = "stale"
        ok = github.Response(0, "HTTP/2 200\r\n", '{"tag_name":"v1"}')
        tokens = self.scripted(response("HTTP/2 401\r\n", "Bad credentials"), ok)
        self.assertEqual(self.ask("a/b"), ["v1"])
        self.assertEqual(tokens, ["stale", ""])
        self.assertIn("[install] GitHub rejected the API token; retrying without it\n", self.said())

    def test_a_short_secondary_limit_is_waited_out(self) -> None:
        ok = github.Response(0, "HTTP/2 200\r\n", '{"tag_name":"v1"}')
        self.scripted(response("HTTP/2 403\r\nretry-after: 2\r\n"), ok)
        with mock.patch.object(github, "_sleep") as sleep:
            self.assertEqual(self.ask("a/b"), ["v1"])
        sleep.assert_called_once_with(2)
        self.assertIn(
            "[install] GitHub asked for a 2 s pause (secondary rate limit); retrying once\n",
            self.said(),
        )

    def test_a_long_secondary_limit_fails_at_once(self) -> None:
        tokens = self.scripted(response("HTTP/2 429\r\nretry-after: 600\r\n"))
        with mock.patch.object(github, "_sleep") as sleep:
            self.assertEqual(self.ask("a/b"), [])
        sleep.assert_not_called()
        self.assertEqual(len(tokens), 1)
        self.assertIn("retry after 600 s) (log: ", self.said())

    def test_token_from_the_environment(self) -> None:
        self.serve(f"{API}/a/b/releases/latest", '{"tag_name":"v1"}')
        self.ask("a/b")
        self.assertFalse((self.web / "sent-headers").exists())
        self.env["GITHUB_TOKEN"] = "from-env"
        self.ask("a/b")
        self.assertEqual(
            (self.web / "sent-headers").read_text(), "Authorization: Bearer from-env\n"
        )

    def test_token_from_gh(self) -> None:
        self.fake("gh", "#!/bin/sh\necho from-gh\n")
        self.serve(f"{API}/a/b/releases/latest", '{"tag_name":"v1"}')
        self.ask("a/b")
        self.assertEqual((self.web / "sent-headers").read_text(), "Authorization: Bearer from-gh\n")

    def test_download_verified_against_the_recorded_digest(self) -> None:
        asset = "https://github.com/a/b/releases/download/v1/tool.tar.gz"
        self.serve(asset, b"payload")

        def fetch_it(context: StepContext) -> None:
            github.download_verified(context, "a/b", "v1", "tool.tar.gz", context.tmpdir() / "t")

        def release(digest: str) -> str:
            assets = [
                {
                    "name": "other.tar.gz",
                    "uploader": {"login": "x"},
                    "digest": f"sha256:{'c' * 64}",
                },
                {"name": "tool.tar.gz", "uploader": {"login": "x"}, "digest": digest},
            ]
            return json.dumps({"tag_name": "v1", "assets": assets})

        self.serve(f"{API}/a/b/releases/tags/v1", release(f"sha256:{sha256(b'payload')}"))
        self.assertTrue(self.run_action(fetch_it))

        self.serve(f"{API}/a/b/releases/tags/v1", release(f"sha256:{'d' * 64}"))
        self.assertFalse(self.run_action(fetch_it))
        self.assertIn(": Checksum mismatch for tool.tar.gz: expected ddd", self.said())

        self.serve(f"{API}/a/b/releases/tags/v1", release(""))
        self.assertFalse(self.run_action(fetch_it))
        self.assertIn(
            ": No sha256 digest for tool.tar.gz in the a/b v1 release (log: ", self.said()
        )
