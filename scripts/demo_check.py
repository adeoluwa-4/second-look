"""Pre-demo check (M5-INT-02 prep, #120). Read-only: no deploy, no GPU, no database writes of its own.

    python scripts/demo_check.py --url https://<app>.modal.run [--token-file PATH] [--no-script]

Steps, one line each (PASS / FAIL / WARN / SKIP / NOTE):

1. **health**: ``GET /api/v1/health`` returns 200, ``status == "ok"`` and the repo's
   ``contract_version`` (``smoke_deployed.check_health``). From the same response, the live
   state (#142): ``db_ping`` other than ``ok`` FAILs (the demo cannot answer without the
   database); a vision worker that is not ``warm`` WARNs (cold start 90-100 s); the parser
   worker's state is a NOTE (it may stay undeployed, #139); a backend that predates #142 (no
   live fields) WARNs.
2. **script**: ``smoke_deployed.py --script``, the C3 typed-recall conversations, on a
   database holding only the seed. These are ordinary questions: like any question from the
   phone, each one adds its conversation, search and ``messages`` rows (no sightings, frames
   or rooms). The script runs with ``--strict``: a 404/405 from ``/assistant/query`` (route
   not deployed) fails the check instead of skipping. ``--no-script`` is the only way to skip
   this step, for a strictly read-only run.
3. **warm containers**: reads ``min_containers`` from ``infra/modal_vision.py`` (vision GPU
   worker) and ``infra/modal_app.py`` (backend) **in the repo, with ``ast``**, without importing
   ``modal`` or asking Modal. ``0`` gives a WARN: the demo needs one warm container (cold start
   90-100 s, #44), so set ``min_containers=1`` and redeploy for the freeze (M5-INT-02). This
   reads the source; it cannot see a value changed in the Modal dashboard.
4. **spend limit**: prints the reminder to check the Modal workspace spend limit and to scale
   back to zero after the demo (M5-INT-03).

Exit code: 1 if health or the script fails, else 0. Warnings never fail the run. The demo
token is read and sent as in ``smoke_deployed.py`` and is never printed.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"

# (label, file, why a cold container hurts the demo)
WARM_TARGETS = (
    ("vision worker", ROOT / "infra" / "modal_vision.py", "first frames fail for 90-100 s"),
    ("backend", ROOT / "infra" / "modal_app.py", "first request waits for a cold start"),
)

SPEND_REMINDER = (
    "NOTE spend: check the Modal workspace spend limit before the demo (a warm L4 bills "
    "while idle); after the demo set min_containers back to 0, redeploy and rotate the demo "
    "token (M5-INT-03)."
)


def _load_smoke():
    spec = importlib.util.spec_from_file_location(
        "smoke_deployed", SCRIPTS_DIR / "smoke_deployed.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def min_containers(path: Path) -> list[int | None]:
    """``min_containers`` values passed to Modal decorators in ``path``, without importing it.

    A module-level constant name is resolved; anything else is ``None`` (unknown).
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                try:
                    constants[target.id] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    values: list[int | None] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg != "min_containers":
                continue
            if isinstance(kw.value, ast.Name):
                value = constants.get(kw.value.id)
            else:
                try:
                    value = ast.literal_eval(kw.value)
                except ValueError:
                    value = None
            values.append(value if isinstance(value, int) else None)
    return values


def warm_lines(targets=WARM_TARGETS) -> list[str]:
    lines = []
    for label, path, why in targets:
        rel = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
        if not path.exists():
            lines.append(f"WARN warm {label}: {rel} not found, cannot check min_containers")
            continue
        values = min_containers(path)
        if not values:
            lines.append(f"WARN warm {label}: no min_containers in {rel} (Modal default 0)")
        elif any(v == 0 for v in values):
            lines.append(
                f"WARN warm {label}: {rel} sets min_containers=0, so {why}; "
                "set 1 and redeploy for the demo (M5-INT-02)"
            )
        elif any(v is None for v in values):
            lines.append(f"WARN warm {label}: min_containers in {rel} is not a plain number")
        else:
            lines.append(f"PASS warm {label}: {rel} sets min_containers={min(values)}")
    return lines


def live_lines(health: dict) -> list[str]:
    """PASS / WARN / FAIL lines for the live state in a ``GET /health`` body (#142)."""
    workers = health.get("workers") if isinstance(health.get("workers"), dict) else {}
    ping, vision = health.get("db_ping"), workers.get("vision_state")
    if ping is None and vision is None:
        return ["WARN live: health has no db_ping or vision_state (backend older than #142)"]
    lines = []
    if ping == "ok":
        lines.append(f"PASS live db: ping ok ({health.get('db_ping_ms')} ms)")
    else:
        lines.append(f"FAIL live db: ping {ping!r}, expected 'ok'")
    if vision == "warm":
        lines.append("PASS live vision: warm")
    else:
        lines.append(
            f"WARN live vision: {vision!r}, not 'warm'; deploy with min_containers=1 and wait "
            "for the container before the demo (cold start 90-100 s)"
        )
    text = workers.get("text_state")
    if text is not None:
        why = " (questions use the rules parser)" if text == "not_deployed" else ""
        lines.append(f"NOTE live text: parser worker {text}{why}")
    return lines


def main(argv: list[str] | None = None, send=None) -> int:
    smoke = _load_smoke()
    parser = argparse.ArgumentParser(description="Pre-demo check of the deployed Second Look.")
    parser.add_argument("--url", required=True, help="base URL, e.g. https://<app>.modal.run")
    parser.add_argument("--token-file", type=Path, default=smoke.DEFAULT_TOKEN_FILE)
    parser.add_argument("--timeout", type=float, default=120.0, help="seconds per request")
    parser.add_argument(
        "--script", type=Path, default=smoke.DEFAULT_SCRIPT, help="typed-recall fixture"
    )
    parser.add_argument(
        "--no-script", action="store_true", help="skip the scripted questions (strictly read-only)"
    )
    args = parser.parse_args(argv)
    if (problem := smoke.validate_url(args.url)) is not None:
        parser.error(problem)
    base = args.url.rstrip("/")
    send = send or smoke.urllib_transport(args.timeout)
    failed = False

    # 1. health, and the live state from the same response
    health: dict = {}

    def keep_health(method, url, headers, body):
        status, raw = send(method, url, headers, body)
        if method == "GET" and url.endswith("/api/v1/health") and status == 200:
            with contextlib.suppress(ValueError):
                data = json.loads(raw)
                health.update(data if isinstance(data, dict) else {})
        return status, raw

    live: list[str] = []
    try:
        print("PASS " + smoke.check_health(base, keep_health, smoke.expected_contract_version()))
        live = live_lines(health)
    except smoke.SmokeError as exc:
        print(f"FAIL {exc}")
        failed = True
    except OSError as exc:  # network error; never includes request headers
        print(f"FAIL health: {type(exc).__name__}")
        failed = True
    for line in live:
        print(line)
    failed = failed or any(line.startswith("FAIL") for line in live)

    # 2. scripted typed recall (smoke_deployed --script)
    if args.no_script:
        print("SKIP script: --no-script")
    else:
        smoke_argv = ["--url", base, "--token-file", str(args.token_file)]
        smoke_argv += ["--timeout", str(args.timeout), "--script", str(args.script), "--strict"]
        print("---- smoke_deployed.py --script")
        if smoke.main(smoke_argv, send=send) != 0:
            failed = True
        print("----")

    # 3. warm containers, 4. spend reminder
    warm = warm_lines()
    for line in warm:
        print(line)
    print(SPEND_REMINDER)
    warnings = sum(line.startswith("WARN") for line in warm + live)
    if failed:
        print("FAIL demo check")
    else:
        print("PASS demo check" + (f" with {warnings} warning(s)" if warnings else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
