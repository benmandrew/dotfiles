"""GitHub's API: the newest release of a repository, and an asset's digest."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import fetch
from .runner import StepContext, StepFailed

API = "https://api.github.com/repos"


def api_token(context: StepContext) -> str:
    """The token for API calls: GITHUB_TOKEN, else the one gh holds, else none.

    Anonymous calls share a limit of 60 an hour per address, which `make pins`
    alone spends in two runs; gh's token lifts that to 5000 on any machine
    where `gh auth login` has been run. `gh auth token` fails when gh is not
    logged in, which leaves the call anonymous.
    """
    token = context.env.get("GITHUB_TOKEN", "")
    if token:
        return token
    if context.which("gh") is None:
        return ""
    return (context.capture(["gh", "auth", "token"], quiet=True) or "").strip()


# The longest pause a secondary rate limit may ask for before one retry. A
# longer one fails the step at once, with the wait in its reason.
MAX_RETRY_AFTER = 60

# curl's exit status for the failures that leave no HTTP status behind.
_CURL_FAILURES = {
    6: "could not resolve api.github.com",
    7: "could not connect to api.github.com",
    28: "timed out",
    35: "TLS handshake failed",
    60: "TLS certificate not trusted",
}


@dataclass(frozen=True)
class Response:
    """One API call: curl's exit status, the headers it dumped, and the body."""

    exit_code: int
    headers: str
    body: str

    @property
    def status(self) -> str:
        """The last status line's code, since -L dumps one block per redirect."""
        status = ""
        for line in self.headers.splitlines():
            if line.upper().startswith("HTTP/"):
                words = line.split()
                status = words[1] if len(words) > 1 else ""
        return status

    @property
    def fields(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for line in self.headers.splitlines():
            name, separator, value = line.partition(":")
            if separator and not line.upper().startswith("HTTP/"):
                found[name.strip().lower()] = value.strip()
        return found

    @property
    def message(self) -> str:
        """The `message` GitHub puts in an error body, or empty."""
        try:
            found = json.loads(self.body)
        except ValueError:
            return ""
        message = found.get("message") if isinstance(found, dict) else None
        return message.strip() if isinstance(message, str) else ""

    def retry_after(self) -> int | None:
        """The seconds a secondary rate limit asks for, or None."""
        value = self.fields.get("retry-after", "")
        if self.status in ("403", "429") and value.isdigit():
            return int(value)
        return None


def failure_reason(response: Response, *, authenticated: bool) -> str:
    """Why an API call failed, in words that say what to do about it.

    curl's -f reduced every refusal to "returned error: 403", which reads like
    a permissions fault. GitHub answers three different problems with a 403:
    the hourly limit spent (x-ratelimit-remaining: 0), a secondary limit for
    too many calls too fast (retry-after, or "secondary rate limit" in the
    body), and a token that lacks access. The body's `message` tells them
    apart where the headers do not.
    """
    status = response.status
    fields = response.fields
    message = response.message
    reset = fields.get("x-ratelimit-reset", "")
    if status in ("403", "429") and fields.get("x-ratelimit-remaining") == "0":
        when = (
            time.strftime("%H:%M %Z", time.localtime(int(reset))) if reset.isdigit() else "unknown"
        )
        if authenticated:
            return f"the token's hourly rate limit is spent until {when}"
        return (
            f"the anonymous rate limit of 60 calls an hour is spent until {when};"
            " set GITHUB_TOKEN or run gh auth login"
        )
    wait = response.retry_after()
    if wait is not None or (status in ("403", "429") and "secondary rate limit" in message):
        after = f"{wait} s" if wait is not None else "a minute"
        return f"secondary rate limit, for too many calls too fast; retry after {after}"
    if status == "401":
        return f"the token was rejected (HTTP 401: {message or 'no message'})"
    if status:
        detail = f": {_shorten(message)}" if message else ""
        hint = "" if authenticated or status not in ("403", "404") else "; made without a token"
        return f"HTTP {status}{detail}{hint}"
    if response.exit_code in _CURL_FAILURES:
        return f"{_CURL_FAILURES[response.exit_code]}; curl exit {response.exit_code}"
    return f"no response; curl exit {response.exit_code}"


def _shorten(message: str, limit: int = 160) -> str:
    return message if len(message) <= limit else message[: limit - 3].rstrip() + "..."


def _request(context: StepContext, path: str, token: str) -> Response:
    scratch = context.tmpdir()
    headers = scratch / "headers"
    body = scratch / "body"
    # --fail-with-body in place of -f, so an error's body, which holds
    # GitHub's message, reaches the reason.
    argv = list(fetch.CURL_KEEP_BODY)
    if token:
        argv += ["-H", f"Authorization: Bearer {token}"]
    argv += [f"{API}/{path}", "-D", str(headers), "-o", str(body)]
    code = context.call(argv)
    return Response(code, _read(headers), _read(body))


def _get(context: StepContext, path: str, what: str) -> Any:
    token = api_token(context)
    response = _request(context, path, token)
    # A stale GITHUB_TOKEN or gh login would otherwise fail a call that needs
    # no token at all.
    if response.exit_code != 0 and response.status == "401" and token:
        context.log("GitHub rejected the API token; retrying without it")
        token = ""
        response = _request(context, path, token)
    wait = response.retry_after() if response.exit_code != 0 else None
    if wait is not None and wait <= MAX_RETRY_AFTER:
        context.log(f"GitHub asked for a {wait} s pause (secondary rate limit); retrying once")
        _sleep(wait)
        response = _request(context, path, token)
    if response.exit_code != 0:
        reason = failure_reason(response, authenticated=bool(token))
        raise StepFailed(f"GitHub API request failed for {what} ({reason})")
    try:
        return json.loads(response.body)
    except ValueError:
        return None


# Indirect, so a test can stop the wait.
_sleep = time.sleep


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def latest_tag(context: StepContext, repo: str) -> str:
    """The tag of a repository's newest release.

    `owner/repo:prefix` takes the newest release whose tag starts with the
    prefix, for a monorepo whose releases/latest may be another crate's.

    A missing tag fails here rather than at each call site: a rate-limited or
    unreachable API used to return an empty tag, which the callers pasted into
    an asset URL and downloaded a 404 page with.
    """
    name, _, prefix = repo.partition(":")
    endpoint = "releases?per_page=50" if prefix else "releases/latest"
    found = _get(context, f"{name}/{endpoint}", name)
    # The list endpoint is newest first, so the first match is the latest.
    releases = found if isinstance(found, list) else [found]
    for release in releases:
        tag = release.get("tag_name") if isinstance(release, dict) else None
        if isinstance(tag, str) and tag and tag.startswith(prefix):
            return tag
    raise StepFailed(f"No release tag for {name} in the GitHub API response")


def asset_sha256(context: StepContext, repo: str, tag: str, asset: str) -> str:
    """The SHA-256 GitHub records for a release asset.

    For releases that publish no checksum manifest of their own. GitHub has
    computed one for every asset uploaded since June 2025 and serves it as the
    asset's `digest` in the release's API response. It is weaker than a
    manifest the project signs off on in one way only, being GitHub's record
    rather than upstream's, and it costs an API call against the rate limit.
    """
    release = _get(context, f"{repo}/releases/tags/{tag}", f"{repo} {tag}")
    assets = release.get("assets") if isinstance(release, dict) else None
    for entry in assets if isinstance(assets, list) else []:
        if not isinstance(entry, dict) or entry.get("name") != asset:
            continue
        algorithm, _, digest = str(entry.get("digest") or "").partition(":")
        if algorithm == "sha256" and fetch.is_sha256(digest):
            return digest
    raise StepFailed(f"No sha256 digest for {asset} in the {repo} {tag} release")


def download_verified(context: StepContext, repo: str, tag: str, asset: str, dest: Path) -> None:
    """Download a release asset and check it against the digest GitHub records."""
    fetch.download(context, f"https://github.com/{repo}/releases/download/{tag}/{asset}", dest)
    fetch.check_sha256(dest, asset_sha256(context, repo, tag, asset), asset)
