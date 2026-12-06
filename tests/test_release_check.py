"""Offline tests for scripts/release_check.py: a fake runner, no subprocesses, no network."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("release_check", ROOT / "scripts/release_check.py")
rc = importlib.util.module_from_spec(_spec)
sys.modules["release_check"] = rc
_spec.loader.exec_module(rc)

CHECKS = rc.checks("python", "npx", "npm")


def by_name(name: str):
    return next(c for c in CHECKS if c.name == name)


def test_check_list_covers_the_m5_int_01_regression() -> None:
    names = [c.name for c in CHECKS]
    assert names == [
        "imports",
        "ruff",
        "tracker counts",
        "unit",
        "contract",
        "openapi snapshot",
        "e2e typed recall",
        "app tsc",
        "app tests",
    ]
    unit = " ".join(by_name("unit").commands[0])
    assert "--ignore=tests/contracts" in unit and "--ignore=tests/e2e" in unit
    assert by_name("e2e typed recall").commands[0][-1] == "tests/e2e"
    assert by_name("openapi snapshot").commands[0][-2:] == ("-k", "openapi")
    assert [c[-1] for c in by_name("app tsc").commands] == ["--noEmit", "tsconfig.test.json"]
    assert by_name("app tsc").cwd == by_name("app tests").cwd == "app"
    assert by_name("tracker counts").commands[0][1:] == ("scripts/tracker_counts.py", "--check")


def test_env_drops_secrets_and_pins_mocks_and_the_worktree(tmp_path: Path) -> None:
    base = {"DATABASE_URL": "postgresql://x", "DEMO_TOKEN": "t", "TEXT_PROVIDER": "modal", "A": "1"}
    env = rc.check_env(tmp_path, base)
    assert "DATABASE_URL" not in env and "DEMO_TOKEN" not in env
    assert env["TEXT_PROVIDER"] == env["VISION_PROVIDER"] == env["STT_PROVIDER"] == "mock"
    assert "A" not in env
    assert env["PYTHONPATH"].split(rc.os.pathsep) == [
        str(tmp_path / d) for d in ("shared", "vision", "text", "backend")
    ]
    assert base["DATABASE_URL"] == "postgresql://x"  # the caller's mapping is untouched


def test_env_sets_ci_true_like_github_actions(tmp_path: Path) -> None:
    # tests/contracts/test_contract_suite.py checks CI == "true"; "1" left that guard off.
    assert rc.check_env(tmp_path, {"CI": "1"})["CI"] == "true"


def test_env_is_an_allowlist_so_caller_config_does_not_leak(tmp_path: Path) -> None:
    base = {
        "PATH": "/usr/bin",
        "HOME": "/home/me",
        "TMPDIR": "/tmp/x",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "SUPABASE_URL": "https://example.supabase.co",
        "SUPABASE_SECRET_KEY": "k",
        "MODAL_TOKEN_ID": "ak-x",
        "MODAL_TOKEN_SECRET": "as-x",
        "SECONDLOOK_API_URL": "https://example.test",
        "QWEN_CAP_PER_MIN": "1",
        "HOUSEHOLD_TZ": "Asia/Tokyo",
    }
    env = rc.check_env(tmp_path, base)
    for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL"):
        assert env[key] == base[key]
    for key in (
        "SUPABASE_URL",
        "SUPABASE_SECRET_KEY",
        "MODAL_TOKEN_ID",
        "MODAL_TOKEN_SECRET",
        "SECONDLOOK_API_URL",
        "QWEN_CAP_PER_MIN",
        "HOUSEHOLD_TZ",
    ):
        assert key not in env
    assert set(env) == set(base) - {
        "SUPABASE_URL",
        "SUPABASE_SECRET_KEY",
        "MODAL_TOKEN_ID",
        "MODAL_TOKEN_SECRET",
        "SECONDLOOK_API_URL",
        "QWEN_CAP_PER_MIN",
        "HOUSEHOLD_TZ",
    } | {
        "VISION_PROVIDER",
        "TEXT_PROVIDER",
        "STT_PROVIDER",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUTF8",
        "CI",
        "PYTHONPATH",
    }


@pytest.mark.parametrize(
    ("output", "summary"),
    [
        ("....\n===== 120 passed, 2 skipped in 3.10s =====\n", "120 passed, 2 skipped in 3.10s"),
        (
            "F.\nFAILED tests/x.py::t - boom\n1 failed, 1 passed in 0.2s\n",
            "1 failed, 1 passed in 0.2s",
        ),
        ("no output\n", ""),
    ],
)
def test_pytest_summary(output: str, summary: str) -> None:
    assert rc.pytest_summary(output) == summary


def test_openapi_check_must_actually_run(tmp_path: Path) -> None:
    check = by_name("openapi snapshot")
    assert rc.judge(check, 0, "1 passed, 30 deselected in 1s", tmp_path) == (
        True,
        "1 passed, 30 deselected in 1s",
    )
    for output in ("1 skipped, 30 deselected in 1s", "30 deselected in 1s"):
        passed, note = rc.judge(check, 0, output, tmp_path)
        assert not passed and note.startswith("snapshot test did not run")
    assert rc.judge(check, 1, "1 failed in 1s", tmp_path) == (False, "1 failed in 1s")


def test_openapi_check_rejects_zero_passed(tmp_path: Path) -> None:
    passed, note = rc.judge(
        by_name("openapi snapshot"), 0, "0 passed, 30 deselected in 1s", tmp_path
    )
    assert not passed and note.startswith("snapshot test did not run")


def test_pytest_and_rc_judges(tmp_path: Path) -> None:
    assert rc.judge(by_name("unit"), 0, "5 passed in 1s", tmp_path) == (True, "5 passed in 1s")
    assert rc.judge(by_name("unit"), 2, "", tmp_path) == (False, "exit 2")
    assert rc.judge(by_name("ruff"), 0, "All checks passed!", tmp_path) == (True, "ok")
    assert rc.judge(by_name("ruff"), 1, "x.py:1:1: F401\nFound 1 error.\n", tmp_path) == (
        False,
        "exit 1: Found 1 error.",
    )


def test_imports_judge_rejects_another_checkout(tmp_path: Path) -> None:
    check = by_name("imports")
    inside = "\n".join(
        str(tmp_path / d / f"{p}/__init__.py")
        for d, p in zip(rc.PACKAGE_DIRS, rc.PACKAGES, strict=True)
    )
    assert rc.judge(check, 0, inside, tmp_path) == (True, "from the ref's worktree")
    elsewhere = inside.replace(str(tmp_path / "backend"), str(tmp_path.parent / "other"))
    passed, note = rc.judge(check, 0, elsewhere, tmp_path)
    assert not passed and note.startswith("imports from another checkout")
    assert rc.judge(check, 1, "ModuleNotFoundError", tmp_path) == (False, "packages did not import")


def test_imports_judge_treats_a_sibling_with_the_same_prefix_as_outside(tmp_path: Path) -> None:
    # ".../repo2" starts with ".../repo" as a string but is not inside it.
    worktree, sibling = tmp_path / "repo", tmp_path / "repo2"
    paths = "\n".join(
        str(sibling / d / f"{p}/__init__.py")
        for d, p in zip(rc.PACKAGE_DIRS, rc.PACKAGES, strict=True)
    )
    passed, note = rc.judge(by_name("imports"), 0, paths, worktree)
    assert not passed and note.startswith("imports from another checkout")


class FakeRunner:
    """Answers each argv with a canned result; `fail` maps (run number, marker) -> output."""

    def __init__(self, worktree: Path, fail: dict[tuple[int, str], str] | None = None) -> None:
        self.worktree = worktree
        self.fail = fail or {}
        self.calls: list[tuple[list[str], Path]] = []
        self.run = 0

    def __call__(self, argv, cwd, env, timeout):
        self.calls.append((argv, cwd))
        joined = " ".join(argv)
        if argv[:2] == ["python", "-c"]:
            self.run += 1
            paths = [
                self.worktree / d / p / "__init__.py"
                for d, p in zip(rc.PACKAGE_DIRS, rc.PACKAGES, strict=True)
            ]
            return 0, "\n".join(map(str, paths))
        for (run, marker), out in self.fail.items():
            if run == self.run and marker in joined:
                return 1, out
        if "pytest" in joined:
            return 0, ("1 passed, 9 deselected in 1s" if "openapi" in joined else "9 passed in 1s")
        return 0, ""


def test_all_checks_run_each_time_and_a_second_run_failure_counts(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, {(2, "cacheprovider tests/e2e"): "1 failed in 1s"})
    results = rc.run_checks(tmp_path, CHECKS, 2, runner, {}, tmp_path)
    assert all(len(rs) == 2 for rs in results.values())
    assert [r.passed for r in results["e2e typed recall"]] == [True, False]
    assert all(r.passed for name, rs in results.items() if name != "e2e typed recall" for r in rs)
    table = rc.table(results, 2)
    e2e_line = next(ln for ln in table.splitlines() if ln.startswith("e2e typed recall"))
    assert "PASS" in e2e_line and "FAIL" in e2e_line and e2e_line.endswith("1 failed in 1s")
    assert (
        (tmp_path / "run2-e2e-typed-recall.log")
        .read_text(encoding="utf-8")
        .endswith("1 failed in 1s")
    )
    app_cwds = {cwd for argv, cwd in runner.calls if argv[0] in ("npx", "npm")}
    assert app_cwds == {tmp_path / "app"}


def test_a_failing_first_tsc_skips_the_second(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, {(1, "tsc --noEmit"): "error TS2322"})
    results = rc.run_checks(
        tmp_path, [by_name("imports"), by_name("app tsc")], 1, runner, {}, tmp_path
    )
    assert not results["app tsc"][0].passed
    assert not any("tsconfig.test.json" in " ".join(argv) for argv, _ in runner.calls)


def _fake_git(tmp_path: Path, calls: list[tuple[str, ...]]):
    def git(*args: str) -> str:
        calls.append(args)
        if args[0] == "rev-parse":
            return "a" * 40
        if args[0] == "worktree":
            Path(args[3]).mkdir(parents=True, exist_ok=True)
        return ""

    return git


def test_main_exit_codes_and_cleanup(tmp_path: Path, monkeypatch, capsys) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(rc, "git", _fake_git(tmp_path, calls))
    monkeypatch.setattr(rc.shutil, "which", lambda name: name)
    monkeypatch.setattr(rc.tempfile, "mkdtemp", lambda prefix: str(tmp_path / prefix))
    removed: list[list[str]] = []
    monkeypatch.setattr(rc.subprocess, "run", lambda argv, **kw: removed.append(argv))

    def make_runner(fail):
        def runner(argv, cwd, env, timeout):
            assert "DATABASE_URL" not in env
            fake.worktree = cwd if cwd.name != "app" else cwd.parent
            return fake(argv, cwd, env, timeout)

        fake = FakeRunner(tmp_path, fail)
        return runner

    monkeypatch.setattr(rc.sys, "executable", "python")
    monkeypatch.setenv("DATABASE_URL", "postgresql://never")
    assert rc.main(["--ref", "main"], runner=make_runner({})) == 0
    out = capsys.readouterr().out
    assert "RESULT: PASS (aaaaaaaaaaaa, 2 runs)" in out
    assert ("worktree", "add", "--detach") == calls[1][:3]
    assert removed and removed[-1][3:5] == ["worktree", "remove"]

    assert rc.main(["--ref", "main", "--runs", "1"], runner=make_runner({(1, "ruff"): "E1"})) == 1
    assert "RESULT: FAIL" in capsys.readouterr().out

    assert rc.main(["--ref", "main"], runner=make_runner({(0, "npm ci"): "ERR"})) == 2
    assert "npm ci failed" in capsys.readouterr().err


def test_main_setup_errors(monkeypatch, capsys) -> None:
    monkeypatch.setattr(rc.shutil, "which", lambda name: None)
    assert rc.main(["--ref", "main"]) == 2
    assert "npm/npx not found" in capsys.readouterr().err

    monkeypatch.setattr(rc.shutil, "which", lambda name: name)

    def bad_git(*args: str) -> str:
        raise rc.SetupError("git rev-parse: unknown revision")

    monkeypatch.setattr(rc, "git", bad_git)
    assert rc.main(["--ref", "nope"]) == 2
    assert "unknown revision" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        rc.main(["--ref", "main", "--runs", "0"])
