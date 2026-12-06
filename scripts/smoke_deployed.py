"""End-to-end smoke test against a deployed Second Look API.

    python scripts/smoke_deployed.py --url https://<app>.modal.run [--token-file PATH]
    python scripts/smoke_deployed.py --url https://<app>.modal.run --script [PATH]

Checks:
1. ``GET /api/v1/health`` returns 200, ``status == "ok"`` and the repo's ``contract_version``.
2. ``POST /api/v1/assistant/query`` with "Where are my keys?" (``input_mode: typed``) returns
   ``outcome == "answered"`` and a non-empty ``answer`` (needs the seeded demo data). If the
   route is not deployed yet (404/405), this is reported and skipped; it does not fail.

``--script`` (M3-ALL-01, checkpoint C3) replaces check 2 with the scripted typed-recall
conversations in ``shared/secondlook_shared/fixtures/e2e/typed_recall.json`` (or PATH). Each
conversation gets its own ``conversation_id``. Each step must match the expected outcome,
``has_more_matches``, source sighting (the fixed seed ID from ``scripts/seed.py``) and
sentence, where ``{when}`` matches the composer's household-local time phrase. Run it on a
database holding only the seed (``reset.py --session-data`` then ``seed.py``), with no
capture running. One PASS/FAIL line per conversation.

The demo token is read from ``--token-file`` (a ``DEMO_TOKEN=...`` line, default
``~/.env.demo``). It is sent only in the Authorization header and never printed or logged.
Redirects are never followed (a 3xx fails the check), so the token cannot be forwarded to
another origin; plain http is accepted only for an exact loopback host.
Exit code: 0 when every check that ran passed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from uuid import UUID

# (method, url, headers, body) -> (status, body bytes)
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

QUESTION = "Where are my keys?"
DEFAULT_TOKEN_FILE = Path.home() / ".env.demo"
SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_SCRIPT = (
    SCRIPTS_DIR.parent / "shared" / "secondlook_shared" / "fixtures" / "e2e" / "typed_recall.json"
)
QUERY_PATH = "/api/v1/assistant/query"
# The composer's time phrase (text/secondlook_text/compose.py ``_when``).
WHEN_RE = r"(?:at|yesterday at|on [A-Z][a-z]+ at|on [A-Z][a-z]+ \d{1,2} at) \d{1,2}:\d{2} [AP]M"
STILL_PROCESSING = " I'm still processing some recent views."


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


def seed_sighting_id(key: str) -> UUID:
    """The fixed ID ``scripts/seed.py`` gives the sighting with this DEMO key."""
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))  # seed.py imports its sibling db_migrate
    from seed import seed_id

    return seed_id(f"sighting/{key}")


def load_script(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        conversations = data["conversations"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SmokeError(f"script: cannot load {path}: {type(exc).__name__}") from None
    return conversations


def answer_pattern(template: str, when: str | None = None) -> re.Pattern[str]:
    """The expected sentence as a regex; ``{when}`` is ``when`` exactly, or any time phrase."""
    head, sep, tail = template.partition("{when}")
    middle = (re.escape(when) if when is not None else WHEN_RE) if sep else ""
    return re.compile(re.escape(head) + middle + re.escape(tail))


def step_problems(step: dict, data: dict, when_for: Mapping[str, str] | None = None) -> list[str]:
    """What differs between one response and its expected step (empty list: it matches).

    ``when_for`` maps seed keys to their exact time phrase (in-process runs know the seed
    times); without it any composer time phrase is accepted.
    """
    problems = []
    if data.get("outcome") != step["outcome"]:
        problems.append(f"outcome {data.get('outcome')!r}, expected {step['outcome']!r}")
    if "has_more_matches" in step and data.get("has_more_matches") != step["has_more_matches"]:
        problems.append(f"has_more_matches {data.get('has_more_matches')!r}")
    sources = data.get("sources") or []
    source_ids = [s.get("id") for s in sources if isinstance(s, dict)]
    key = step.get("sighting")
    if key is None and source_ids:
        problems.append("unexpected source")
    if key is not None and source_ids != [str(seed_sighting_id(key))]:
        problems.append(f"source is not the seed sighting {key!r}")
    answer = data.get("answer")
    if data.get("still_processing") is True and isinstance(answer, str):
        answer = answer.removesuffix(STILL_PROCESSING)  # a capture is running: tolerated
    when = when_for.get(key) if when_for is not None and key is not None else None
    if not isinstance(answer, str) or not answer_pattern(step["answer"], when).fullmatch(answer):
        problems.append(f"answer {answer!r}, expected {step['answer']!r}")
    return problems


def run_script(
    base: str,
    send: Transport,
    token: str,
    conversations: list[dict],
    when_for: Mapping[str, str] | None = None,
    strict: bool = False,
) -> tuple[bool, list[str]]:
    """Run every scripted conversation. Returns (all passed, one line per conversation).

    A 404/405 on the first request means the route is not deployed: one SKIP line, passed,
    unless ``strict`` (``--strict``, used by ``demo_check.py``), where it is one FAIL line.
    """
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    lines: list[str] = []
    ok = True
    for index, conv in enumerate(conversations):
        conversation_id = None
        failure = None
        for n, step in enumerate(conv["steps"], 1):
            body: dict = {"text": step["say"], "input_mode": "typed"}
            if conversation_id:
                body["conversation_id"] = conversation_id
            status, raw = send("POST", f"{base}{QUERY_PATH}", headers, json.dumps(body).encode())
            if index == 0 and n == 1 and status in (404, 405):
                if strict:
                    return False, [f"FAIL script: query route not deployed (HTTP {status})"]
                return True, ["SKIP script: query route not deployed yet"]
            data = _json(raw)
            if status != 200:
                error = data.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                failure = f"step {n} {step['say']!r}: HTTP {status}" + (
                    f" ({code})" if code else ""
                )
                break
            conversation_id = data.get("conversation_id")
            problems = step_problems(step, data, when_for)
            if problems:
                failure = f"step {n} {step['say']!r}: " + "; ".join(problems)
                break
        if failure is None:
            lines.append(f"PASS script {conv['id']}: {len(conv['steps'])} step(s)")
        else:
            lines.append(f"FAIL script {conv['id']}: {failure}")
            ok = False
    return ok, lines


def run(
    base: str,
    token: str,
    send: Transport,
    expected_version: str | None,
    script: Path | None = None,
    strict: bool = False,
) -> int:
    base = base.rstrip("/")
    failed = False

    def scripted() -> str:
        ok, lines = run_script(base, send, token, load_script(script), strict=strict)
        if not ok:
            nonlocal failed
            failed = True
        return "\n".join(lines)

    checks = (
        ("health", lambda: "PASS " + check_health(base, send, expected_version)),
        ("script", scripted)
        if script is not None
        else ("query", lambda: check_query(base, send, token)),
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
    parser.add_argument(
        "--script",
        nargs="?",
        type=Path,
        const=DEFAULT_SCRIPT,
        default=None,
        help="run the scripted typed-recall conversations (default: the C3 fixture)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="with --script, fail (not skip) when the query route returns 404/405",
    )
    args = parser.parse_args(argv)
    if (problem := validate_url(args.url)) is not None:
        parser.error(problem)
    try:
        token = read_token(args.token_file)
    except SmokeError as exc:
        print(f"FAIL {exc}")
        return 1
    return run(
        args.url,
        token,
        send or urllib_transport(args.timeout),
        expected_contract_version(),
        args.script,
        strict=args.strict,
    )


if __name__ == "__main__":
    sys.exit(main())
