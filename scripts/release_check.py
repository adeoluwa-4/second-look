"""Full offline regression on a git ref, run twice (M5-INT-01, #131).

    python scripts/release_check.py --ref origin/main
    python scripts/release_check.py --ref v1.0-demo --runs 2 --keep-worktree

The ref is checked out into a temporary detached worktree, so the result belongs to that
commit, not to whatever is in your working tree. Python imports come from the worktree
(``PYTHONPATH`` over the editable install); the "imports" row fails if any package would
load from another checkout. The checks, each run ``--runs`` times (default 2):

- ruff:            ``ruff check .``
- tracker counts:  ``python scripts/tracker_counts.py --check``
- unit:            ``pytest`` without tests/contracts and tests/e2e
- contract:        ``pytest tests/contracts``
- openapi snapshot ``pytest tests/contracts -k openapi``; must pass, not skip
- e2e typed recall ``pytest tests/e2e``
- app tsc:         ``npx tsc --noEmit`` and ``-p tsconfig.test.json``
- app tests:       ``npm test``

``npm ci`` runs once before the runs (setup, not a check). Offline: the checks get a
minimal allowlisted environment (PATH, HOME, TMPDIR/TEMP/TMP, LANG, LC_*) plus the variables
they need (mock providers, CI=true, PYTHONPATH), so no DATABASE_URL, DEMO_TOKEN, SUPABASE_*,
MODAL_*, SECONDLOOK_* or Settings keys reach them and ``db``-marked tests skip, as in CI.
Nothing calls a deployed URL or a GPU. ``npx expo install --check`` is left to GitHub CI
(the ``app`` job), so this script stays offline after ``npm ci``.

Prints a pass/fail table; full logs go to a log directory (printed at the end).
Exit code: 0 all checks passed in every run, 1 any check failed, 2 setup error.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PACKAGE_DIRS = ("shared", "vision", "text", "backend")
PACKAGES = ("secondlook_shared", "secondlook_vision", "secondlook_text", "secondlook_api")
# The only caller variables the checks inherit; everything else (secrets, SUPABASE_*, MODAL_*,
# SECONDLOOK_*, Settings keys) stays out so a run matches CI's clean defaults.
ENV_ALLOWLIST = ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG")
ENV_ALLOWLIST_PREFIXES = ("LC_",)
TIMEOUT_S = 1200

# (argv, cwd, env, timeout) -> (return code, combined output)
Runner = Callable[[list[str], Path, dict[str, str], float], tuple[int, str]]


class SetupError(Exception):
    pass


@dataclass(frozen=True)
class Check:
    name: str
    commands: tuple[tuple[str, ...], ...]  # all must succeed
    cwd: str = "."  # relative to the worktree
    judge: str = "rc"  # "rc", "imports", "pytest" or "openapi"


IMPORTS_CODE = (
    "import importlib\n"
    f"for name in {PACKAGES!r}:\n"
    "    print(importlib.import_module(name).__file__)\n"
)


def checks(python: str, npx: str, npm: str) -> list[Check]:
    pytest = (python, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider")
    return [
        Check("imports", ((python, "-c", IMPORTS_CODE),), judge="imports"),
        Check("ruff", ((python, "-m", "ruff", "check", "."),)),
        Check("tracker counts", ((python, "scripts/tracker_counts.py", "--check"),)),
        Check(
            "unit",
            ((*pytest, "--ignore=tests/contracts", "--ignore=tests/e2e"),),
            judge="pytest",
        ),
        Check("contract", ((*pytest, "tests/contracts"),), judge="pytest"),
        Check(
            "openapi snapshot", ((*pytest, "tests/contracts", "-k", "openapi"),), judge="openapi"
        ),
        Check("e2e typed recall", ((*pytest, "tests/e2e"),), judge="pytest"),
        Check(
            "app tsc",
            ((npx, "tsc", "--noEmit"), (npx, "tsc", "--noEmit", "-p", "tsconfig.test.json")),
            cwd="app",
        ),
        Check("app tests", ((npm, "test"),), cwd="app", judge="rc"),
    ]


def pytest_summary(output: str) -> str:
    """The final pytest line, e.g. '120 passed, 2 skipped in 3.1s', without the '=' rule."""
    for line in reversed(output.strip().splitlines()):
        if re.search(r"\b(passed|failed|error|errors|no tests ran|skipped)\b", line):
            return line.strip("= ").strip()
    return ""


def judge(check: Check, rc: int, output: str, worktree: Path) -> tuple[bool, str]:
    """(passed, short note) for one check's combined output."""
    if check.judge == "imports":
        paths = [ln.strip() for ln in output.splitlines() if ln.strip().endswith(".py")]
        root = Path(str(worktree.resolve()).lower())
        outside = [
            p for p in paths if not Path(str(Path(p).resolve()).lower()).is_relative_to(root)
        ]
        if rc != 0 or len(paths) != len(PACKAGES):
            return False, "packages did not import"
        if outside:
            return False, f"imports from another checkout: {outside[0]}"
        return True, "from the ref's worktree"
    if check.judge in ("pytest", "openapi"):
        summary = pytest_summary(output)
        if rc != 0:
            return False, summary or f"exit {rc}"
        if check.judge == "openapi" and (
            not re.search(r"\b[1-9]\d* passed", summary) or "skipped" in summary
        ):
            return False, f"snapshot test did not run: {summary}"
        return True, summary
    tail = next((ln.strip() for ln in reversed(output.splitlines()) if ln.strip()), "")
    return rc == 0, ("ok" if rc == 0 else f"exit {rc}: {tail[:80]}")


def subprocess_runner(argv: list[str], cwd: Path, env: dict[str, str], timeout: float):
    try:
        done = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:.0f} s"
    except OSError as exc:
        return 127, f"could not run {argv[0]}: {exc.strerror}"
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def check_env(worktree: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for every check: allowlisted caller variables, mock providers, CI=true,
    imports from the ref."""
    env = {
        k: v
        for k, v in (base if base is not None else os.environ).items()
        if k in ENV_ALLOWLIST or k.startswith(ENV_ALLOWLIST_PREFIXES)
    }
    env.update(
        VISION_PROVIDER="mock",
        TEXT_PROVIDER="mock",
        STT_PROVIDER="mock",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        CI="true",
        PYTHONPATH=os.pathsep.join(str(worktree / d) for d in PACKAGE_DIRS),
    )
    return env


@dataclass
class Result:
    passed: bool
    note: str
    seconds: float


def run_checks(
    worktree: Path,
    check_list: list[Check],
    runs: int,
    runner: Runner,
    env: dict[str, str],
    log_dir: Path,
) -> dict[str, list[Result]]:
    results: dict[str, list[Result]] = {c.name: [] for c in check_list}
    for n in range(1, runs + 1):
        for check in check_list:
            start = time.monotonic()
            outputs, rc = [], 0
            for argv in check.commands:
                rc, out = runner(list(argv), worktree / check.cwd, env, TIMEOUT_S)
                outputs.append(f"$ {' '.join(argv)}\n{out}")
                if rc != 0:
                    break
            output = "\n".join(outputs)
            slug = re.sub(r"[^a-z0-9]+", "-", check.name)
            (log_dir / f"run{n}-{slug}.log").write_text(output, encoding="utf-8")
            passed, note = judge(check, rc, output, worktree)
            results[check.name].append(Result(passed, note, time.monotonic() - start))
    return results


def table(results: dict[str, list[Result]], runs: int) -> str:
    width = max(len(name) for name in results)
    head = f"{'check':<{width}}  " + "  ".join(f"run {n:<8}" for n in range(1, runs + 1))
    lines = [head + "  note", "-" * (len(head) + 40)]
    for name, rs in results.items():
        cells = "  ".join(
            f"{('PASS' if r.passed else 'FAIL') + f' {r.seconds:.0f}s':<12}" for r in rs
        )
        notes = [r.note for r in rs if not r.passed] or [rs[-1].note]
        lines.append(f"{name:<{width}}  {cells}  {notes[0]}")
    return "\n".join(lines)


def git(*args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise SetupError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def main(argv: list[str] | None = None, runner: Runner = subprocess_runner) -> int:
    parser = argparse.ArgumentParser(description="Full offline regression on a ref, twice.")
    parser.add_argument("--ref", required=True, help="commit, branch or tag (must exist locally)")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--log-dir", type=Path, default=None)
    parser.add_argument("--keep-worktree", action="store_true")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    npm, npx = shutil.which("npm"), shutil.which("npx")
    worktree: Path | None = None
    try:
        if not npm or not npx:
            raise SetupError("npm/npx not found on PATH (the app checks need Node)")
        sha = git("rev-parse", "--verify", f"{args.ref}^{{commit}}")
        worktree = Path(tempfile.mkdtemp(prefix="release-check-")) / "repo"
        git("worktree", "add", "--detach", str(worktree), sha)
        log_dir = args.log_dir or Path(tempfile.mkdtemp(prefix="release-check-logs-"))
        log_dir.mkdir(parents=True, exist_ok=True)
        env = check_env(worktree)
        print(f"release check: {args.ref} = {sha[:12]}, {args.runs} run(s), worktree {worktree}")

        rc, out = runner([npm, "ci", "--no-audit", "--no-fund"], worktree / "app", env, TIMEOUT_S)
        (log_dir / "setup-npm-ci.log").write_text(out, encoding="utf-8")
        if rc != 0:
            raise SetupError(f"npm ci failed (exit {rc}); see {log_dir / 'setup-npm-ci.log'}")

        results = run_checks(
            worktree, checks(sys.executable, npx, npm), args.runs, runner, env, log_dir
        )
        print(table(results, args.runs))
        ok = all(r.passed for rs in results.values() for r in rs)
        print(
            f"RESULT: {'PASS' if ok else 'FAIL'} ({sha[:12]}, {args.runs} runs); logs in {log_dir}"
        )
        return 0 if ok else 1
    except SetupError as exc:
        print(f"release check: setup error: {exc}", file=sys.stderr)
        return 2
    finally:
        if worktree is not None and not args.keep_worktree:
            subprocess.run(
                ["git", "-C", str(REPO), "worktree", "remove", "--force", str(worktree)],
                capture_output=True,
                check=False,
            )
            shutil.rmtree(worktree.parent, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
