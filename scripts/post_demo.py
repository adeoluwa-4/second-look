"""Post-demo (M5-INT-03, #185): scale to zero, rotate the demo token, verify.

    python scripts/post_demo.py --url https://<app>.modal.run            # dry run: the plan
    python scripts/post_demo.py --url https://<app>.modal.run --apply    # the real run
    python scripts/post_demo.py --url https://<app>.modal.run --verify   # checks only

Without ``--apply`` or ``--verify`` nothing changes: the script checks the token files and
prints the plan. It does not import ``modal`` and makes no request.

``--apply`` runs, in order:

1. **scale**: ``min_containers=0`` at runtime on the backend (``second-look`` / ``api``,
   ``Function.autoscaler.update``) and the vision worker (``second-look-vision`` /
   ``VisionWorker``, ``Cls(...).update_autoscaler``, the Cls API in modal 1.7). No redeploy
   and no edit to ``infra/``. A later ``modal deploy`` resets these overrides to the values
   in the infra files, so redeploy only once they say 0 again (runbook P1).
2. **rotate**: a new token from ``secrets.token_urlsafe(24)`` is written to
   ``--new-token-file`` (default ``~/.env.demo.new``; created exclusively, mode 0600, the
   run stops if it exists), then merged into the Modal secret ``second-look-demo``
   (``Secret.update``, which keeps the secret's other keys and its ID). If the update raises,
   the outcome is unknown (the reply may be lost after Modal saved the token), so the new
   file is kept and the run fails; ``--verify`` then shows which token is live. The token is
   never printed, logged or put on a command line.
3. **drain**: waits (``--wait`` seconds) until the backend has no running container, so
   none is left that started with the old secret.
4. **tokens**: ``GET /api/v1/rooms`` (read-only) with the old token must give 401 and with
   the new token 200. Each request starts a backend container (CPU only).
5. **zero**: waits until the backend and the vision worker both report no running
   container (``get_current_stats().num_total_runners``).

``GET /api/v1/health`` has no warm/cold field, and calling it would start a backend
container, so step 5 asks Modal instead.

``--verify`` runs steps 3-5 only, with the old and new token files as they are. Use it
after a redeploy: if the old token still works in step 4, redeploy ``infra/modal_app.py``
(runbook P3) and run ``--verify`` again.

``--wait`` must be zero or more, ``--interval`` and ``--timeout`` more than zero (all
finite); bad values stop the run before anything changes.

Exit code: 0 when every step passed, 1 otherwise (2 for bad arguments). Tests use fake Modal
and HTTP adapters (``tests/test_post_demo.py``); never run ``--apply`` outside the
post-demo step.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import os
import secrets
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Protocol

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"

SECRET_NAME = "second-look-demo"
SECRET_KEY = "DEMO_TOKEN"
DEFAULT_NEW_TOKEN_FILE = Path.home() / ".env.demo.new"
PROBE_PATH = "/api/v1/rooms"  # protected, read-only
# Longest scaledown window is the vision worker's 300 s (infra/modal_vision.py SCALEDOWN_S).
DEFAULT_WAIT_S = 600.0
DEFAULT_INTERVAL_S = 15.0


class Target(NamedTuple):
    label: str
    app: str
    name: str  # function name, or class name when is_class
    is_class: bool = False
    stats_method: str | None = None  # a method of the class, for get_current_stats


BACKEND = Target("backend", "second-look", "api")
VISION = Target(
    "vision worker",
    "second-look-vision",
    "VisionWorker",
    is_class=True,
    stats_method="embed_images",
)
TARGETS = (BACKEND, VISION)


class ModalOps(Protocol):
    def scale_to_zero(self, target: Target) -> int | None:
        """Set min_containers=0; return the min_containers Modal reports afterwards."""

    def running(self, target: Target) -> int:
        """Number of running containers."""

    def update_secret(self, name: str, key: str, value: str) -> None:
        """Merge ``{key: value}`` into the named secret."""


class RealModal:
    """The only code here that touches ``modal``; imported on first use, never in tests."""

    def __init__(self) -> None:
        import modal

        self._modal = modal
        self._handles: dict[Target, object] = {}

    def _handle(self, target: Target):
        if target not in self._handles:
            if target.is_class:
                handle = self._modal.Cls.from_name(target.app, target.name)()
            else:
                handle = self._modal.Function.from_name(target.app, target.name)
            self._handles[target] = handle
        return self._handles[target]

    def scale_to_zero(self, target: Target) -> int | None:
        handle = self._handle(target)
        if target.is_class:
            settings = handle.update_autoscaler(min_containers=0)
        else:
            settings = handle.autoscaler.update(min_containers=0)
        return getattr(settings, "min_containers", None)

    def running(self, target: Target) -> int:
        handle = self._handle(target)
        fn = getattr(handle, target.stats_method) if target.is_class else handle
        return int(fn.get_current_stats().num_total_runners)

    def update_secret(self, name: str, key: str, value: str) -> None:
        self._modal.Secret.from_name(name, required_keys=[key]).update({key: value})


def _load_smoke():
    spec = importlib.util.spec_from_file_location(
        "smoke_deployed", SCRIPTS_DIR / "smoke_deployed.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_token_file(path: Path, token: str) -> None:
    """Create ``path`` holding ``DEMO_TOKEN=<token>``; fails if it exists. Mode 0600 on POSIX."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{SECRET_KEY}={token}\n")


def probe(base: str, send, token: str) -> int:
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    status, _ = send("GET", f"{base}{PROBE_PATH}", headers, None)
    return status


class Runner:
    def __init__(
        self,
        ops: ModalOps,
        send,
        base: str,
        wait: float,
        interval: float,
        sleep: Callable[[float], None],
        clock: Callable[[], float],
    ) -> None:
        self.ops, self.send, self.base = ops, send, base
        self.wait, self.interval, self.sleep, self.clock = wait, interval, sleep, clock
        self.failed = False

    def line(self, ok: bool | None, text: str) -> None:
        prefix = "PASS" if ok else ("SKIP" if ok is None else "FAIL")
        if ok is False:
            self.failed = True
        print(f"{prefix} {text}")

    def scale(self) -> None:
        for t in TARGETS:
            try:
                value = self.ops.scale_to_zero(t)
            except Exception as exc:  # noqa: BLE001 (report and go on to the next step)
                self.line(False, f"scale {t.label}: {type(exc).__name__}: {exc}")
                continue
            if value == 0:
                self.line(True, f"scale {t.label}: {t.app}/{t.name} min_containers=0")
            elif value is None:
                self.line(
                    True,
                    f"scale {t.label}: {t.app}/{t.name} set to min_containers=0 "
                    "(Modal did not echo the value)",
                )
            else:
                self.line(False, f"scale {t.label}: Modal reports min_containers={value}")

    def rotate(self, new_file: Path, old_token: str) -> str | None:
        token = secrets.token_urlsafe(24)
        while token == old_token:  # pragma: no cover (astronomically unlikely)
            token = secrets.token_urlsafe(24)
        try:
            write_token_file(new_file, token)
        except OSError as exc:
            self.line(False, f"rotate: cannot create {new_file}: {exc.strerror}")
            return None
        try:
            self.ops.update_secret(SECRET_NAME, SECRET_KEY, token)
        except Exception as exc:  # noqa: BLE001
            # The update may have been saved before the error (a lost reply), so the candidate
            # is kept: deleting it could leave a live token nobody holds. Only the exception
            # type is printed, never its message.
            self.line(
                False,
                f"rotate: secret {SECRET_NAME} update raised {type(exc).__name__}; outcome "
                f"unknown. The candidate token is kept in {new_file}. Run --verify: if the new "
                f"token gets 200 the rotation took; if the old one does, remove {new_file} "
                "and rerun --apply",
            )
            return None
        self.line(True, f"rotate: {SECRET_KEY} in {SECRET_NAME} updated; new token in {new_file}")
        return token

    def counts(self, targets) -> dict[Target, int | None]:
        out: dict[Target, int | None] = {}
        for t in targets:
            try:
                out[t] = self.ops.running(t)
            except Exception:  # noqa: BLE001 (unknown counts as not drained)
                out[t] = None
        return out

    def wait_zero(self, targets) -> dict[Target, int | None]:
        deadline = self.clock() + self.wait
        while True:
            counts = self.counts(targets)
            if all(c == 0 for c in counts.values()) or self.clock() >= deadline:
                return counts
            self.sleep(self.interval)

    @staticmethod
    def describe(counts: dict[Target, int | None]) -> str:
        return ", ".join(f"{t.label} {'unknown' if c is None else c}" for t, c in counts.items())

    def tokens(self, old: str, new: str) -> None:
        counts = self.wait_zero((BACKEND,))
        if counts[BACKEND] != 0:
            self.line(
                False,
                f"drain: backend still running after {self.wait:.0f} s "
                f"({self.describe(counts)}); token check skipped",
            )
            return
        self.line(True, "drain: no backend container left from before the rotation")
        for label, token, want in (("old", old, 401), ("new", new, 200)):
            try:
                status = probe(self.base, self.send, token)
            except OSError as exc:  # never includes request headers
                self.line(False, f"token {label}: {type(exc).__name__}")
                continue
            if status == want:
                self.line(True, f"token {label}: GET {PROBE_PATH} -> {status}")
            elif label == "old" and status == 200:
                self.line(
                    False,
                    "token old: still accepted (200); redeploy infra/modal_app.py "
                    "(runbook P3), then rerun with --verify",
                )
            else:
                self.line(False, f"token {label}: GET {PROBE_PATH} -> {status}, expected {want}")

    def zero(self) -> None:
        counts = self.wait_zero(TARGETS)
        if all(c == 0 for c in counts.values()):
            self.line(True, f"zero: no running containers ({self.describe(counts)})")
        else:
            self.line(
                False,
                f"zero: after {self.wait:.0f} s: {self.describe(counts)}; check "
                "`python -m modal container list`",
            )


def plan_lines(base: str, token_file: Path, new_file: Path) -> list[str]:
    return [
        "PLAN (dry run, nothing changes; add --apply to run it):",
        *(
            f"  1. scale {t.label}: {t.app}/{t.name} min_containers=0 (runtime override)"
            for t in TARGETS
        ),
        (
            f"  2. rotate: new {SECRET_KEY} into {new_file} (new file, never printed), "
            f"then into Modal secret {SECRET_NAME}"
        ),
        "  3. drain: wait until the backend has no running container",
        (
            f"  4. tokens: GET {base}{PROBE_PATH} with the old token ({token_file}) -> 401, "
            "the new one -> 200"
        ),
        "  5. zero: wait until backend and vision worker report 0 running containers",
    ]


def main(
    argv: list[str] | None = None,
    send=None,
    ops: ModalOps | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    smoke = _load_smoke()
    parser = argparse.ArgumentParser(description="Post-demo: scale to zero, rotate the token.")
    parser.add_argument("--url", required=True, help="base URL, e.g. https://<app>.modal.run")
    parser.add_argument(
        "--token-file",
        type=Path,
        default=smoke.DEFAULT_TOKEN_FILE,
        help="the current (old) token file",
    )
    parser.add_argument("--new-token-file", type=Path, default=DEFAULT_NEW_TOKEN_FILE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="really scale and rotate")
    mode.add_argument("--verify", action="store_true", help="only the drain/token/zero checks")
    parser.add_argument("--wait", type=float, default=DEFAULT_WAIT_S, help="seconds per wait")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S)
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds per request")
    args = parser.parse_args(argv)
    for name, value, minimum_ok in (
        ("--wait", args.wait, args.wait >= 0),
        ("--interval", args.interval, args.interval > 0),
        ("--timeout", args.timeout, args.timeout > 0),
    ):
        if not (math.isfinite(value) and minimum_ok):
            bound = "zero or more" if name == "--wait" else "more than zero"
            parser.error(f"{name} must be a finite number, {bound} (got {value})")
    if (problem := smoke.validate_url(args.url)) is not None:
        parser.error(problem)
    if args.new_token_file.expanduser().resolve() == args.token_file.expanduser().resolve():
        parser.error("--new-token-file must differ from --token-file")
    base = args.url.rstrip("/")

    try:
        old = smoke.read_token(args.token_file)
    except smoke.SmokeError as exc:
        print(f"FAIL {exc}")
        return 1
    if args.verify:
        try:
            new = smoke.read_token(args.new_token_file)
        except smoke.SmokeError as exc:
            print(f"FAIL {exc}")
            return 1
        if new == old:
            print("FAIL the old and new token files hold the same token")
            return 1
    elif args.new_token_file.exists():
        print(f"FAIL {args.new_token_file} exists; move it away or pass --new-token-file")
        return 1

    if not (args.apply or args.verify):
        print("\n".join(plan_lines(base, args.token_file, args.new_token_file)))
        return 0

    runner = Runner(
        ops or RealModal(),
        send or smoke.urllib_transport(args.timeout),
        base,
        args.wait,
        args.interval,
        sleep,
        clock,
    )
    if args.apply:
        runner.scale()
        new = runner.rotate(args.new_token_file, old)
    if new is None:
        runner.line(None, "tokens: skipped, the token was not rotated")
    else:
        runner.tokens(old, new)
    runner.zero()
    print("FAIL post-demo" if runner.failed else "PASS post-demo")
    return 1 if runner.failed else 0


if __name__ == "__main__":
    sys.exit(main())
