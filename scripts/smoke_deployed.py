"""End-to-end smoke test against a deployed Second Look API.

    python scripts/smoke_deployed.py --url https://<app>.modal.run [--token-file PATH]

Checks:
1. ``GET /api/v1/health`` returns 200, ``status == "ok"`` and the repo's ``contract_version``.
2. ``POST /api/v1/assistant/query`` with "Where are my keys?" (``input_mode: typed``) returns
   ``outcome == "answered"`` and a non-empty ``answer`` (needs the seeded demo data). If the
   route is not deployed yet (404/405), this is reported and skipped; it does not fail.

The demo token is read from ``--token-file`` (a ``DEMO_TOKEN=...`` line, default
``~/.env.demo``). It is sent only in the Authorization header and never printed or logged.
Redirects are never followed (a 3xx fails the check), so the token cannot be forwarded to
another origin; plain http is accepted only for an exact loopback host.
Exit code: 0 when every check that ran passed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

# (method, url, headers, body) -> (status, body bytes)
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

QUESTION = "Where are my keys?"
DEFAULT_TOKEN_FILE = Path.home() / ".env.demo"


class SmokeError(Exception):
    pass


def expected_contract_version() -> str | None:
    try:
        from secondlook_shared.contracts import CONTRACT_VERSION
    except ImportError:
        return None
    return CONTRACT_VERSION


def read_token(path: Path) -> str:
    """Return the DEMO_TOKEN value from an env-style file. Never echoes the file's contents."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SmokeError(f"cannot read token file {path}: {exc.strerror}") from None
    for line in lines:
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key.strip() == "DEMO_TOKEN":
            token = value.strip().strip("'\"")
            if token:
                return token
    raise SmokeError(f"no DEMO_TOKEN= line in {path}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would forward the Authorization header to the new
    location, even another origin or plain http. A 3xx is returned as-is and fails the check."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_url(url: str) -> str | None:
    """Return an error message, or None if the base URL is acceptable.

    https to any host; plain http only to an exact loopback hostname. No credentials, query
    or fragment in the URL."""
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # noqa: B018 (raises ValueError on a malformed port)
    except ValueError:
        return "--url is not a valid URL"
    if not parts.hostname:
        return "--url needs a host"
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        return "--url must not contain credentials, a query or a fragment"
    if parts.scheme == "https":
        return None
    if parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS:
        return None
    return "--url must be https (plain http only for localhost, 127.0.0.1 or ::1)"


def urllib_transport(timeout: float) -> Transport:
    opener = urllib.request.build_opener(_NoRedirect)

    def send(method: str, url: str, headers: dict[str, str], body: bytes | None):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    return send


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def check_health(base: str, send: Transport, expected_version: str | None) -> str:
    status, body = send("GET", f"{base}/api/v1/health", {"Accept": "application/json"}, None)
    data = _json(body)
    if status != 200:
        raise SmokeError(f"health: HTTP {status}")
    if data.get("status") != "ok":
        raise SmokeError(f"health: status {data.get('status')!r}, expected 'ok'")
    version = data.get("contract_version")
    if not isinstance(version, str) or not version:
        raise SmokeError("health: contract_version missing")
    if expected_version is not None and version != expected_version:
        raise SmokeError(f"health: contract_version {version}, repo has {expected_version}")
    return f"health: status ok, contract_version {version}"


def check_query(base: str, send: Transport, token: str) -> str:
    """Return a PASS message, or a SKIP message when the route is absent."""
    body = json.dumps({"text": QUESTION, "input_mode": "typed"}).encode()
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    status, raw = send("POST", f"{base}/api/v1/assistant/query", headers, body)
    if status in (404, 405):
        return "SKIP query: query route not deployed yet"
    data = _json(raw)
    if status != 200:
        error = data.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        raise SmokeError(f"query: HTTP {status}" + (f" ({code})" if code else ""))
    outcome, answer = data.get("outcome"), data.get("answer")
    if outcome != "answered":
        raise SmokeError(f"query: outcome {outcome!r}, expected 'answered'")
    if not isinstance(answer, str) or not answer.strip():
        raise SmokeError("query: empty answer")
    return f"PASS query: {QUESTION!r} -> outcome answered ({len(answer)}-char answer)"


def run(base: str, token: str, send: Transport, expected_version: str | None) -> int:
    base = base.rstrip("/")
    failed = False
    checks = (
        ("health", lambda: "PASS " + check_health(base, send, expected_version)),
        ("query", lambda: check_query(base, send, token)),
    )
    for name, check in checks:
        try:
            print(check())
        except SmokeError as exc:
            print(f"FAIL {exc}")
            failed = True
        except OSError as exc:  # network error; the message never includes request headers
            print(f"FAIL {name}: {type(exc).__name__}")
            failed = True
    return 1 if failed else 0


def main(argv: list[str] | None = None, send: Transport | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test a deployed Second Look API.")
    parser.add_argument("--url", required=True, help="base URL, e.g. https://<app>.modal.run")
    parser.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_FILE)
    parser.add_argument("--timeout", type=float, default=120.0, help="seconds per request")
    args = parser.parse_args(argv)
    if (problem := validate_url(args.url)) is not None:
        parser.error(problem)
    try:
        token = read_token(args.token_file)
    except SmokeError as exc:
        print(f"FAIL {exc}")
        return 1
    return run(args.url, token, send or urllib_transport(args.timeout), expected_contract_version())


if __name__ == "__main__":
    sys.exit(main())
