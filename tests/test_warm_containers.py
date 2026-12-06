"""Demo freeze (#154, runbook F2): the backend and the vision worker are warm together.

Offline: the infra files are read with ``ast`` through ``scripts/demo_check.py``'s reader;
``modal`` is never imported. The tests accept 0 or 1, so runbook step P1 (back to 0 after
the demo) is one line in each infra file and no test edit (Ade on #156).
"""

import ast
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_check", ROOT / "scripts/demo_check.py")
dc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dc)

FREEZE = {
    "infra/modal_app.py": "backend (CPU)",
    "infra/modal_vision.py": "vision worker (L4 GPU)",
}


@pytest.mark.parametrize("path", sorted(FREEZE))
def test_one_plain_min_containers_of_0_or_1(path) -> None:
    assert dc.min_containers(ROOT / path) in ([0], [1]), FREEZE[path]


def test_backend_and_vision_worker_are_warm_together() -> None:
    """F2 sets both to 1 and P1 sets both back to 0; one without the other is a mistake."""
    values = {path: dc.min_containers(ROOT / path) for path in FREEZE}
    assert len({tuple(v) for v in values.values()}) == 1, values


def test_text_worker_stays_cold() -> None:
    """The parser app stays at 0 for the demo: rules answer (§11), and a warm Text L4
    would double the burn against the $5 spend limit (Ade on #156)."""
    assert dc.min_containers(ROOT / "infra/modal_text.py") == [0]


def test_vision_worker_keeps_one_gpu_at_most() -> None:
    tree = ast.parse((ROOT / "infra/modal_vision.py").read_text(encoding="utf-8"))
    values = [
        ast.literal_eval(kw.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "max_containers"
    ]
    assert values == [1]


def test_demo_check_reports_the_freeze_state() -> None:
    """PASS for both while warm (1), WARN for both once P1 sets 0."""
    lines = dc.warm_lines()
    assert len(lines) == 2, lines
    warm = dc.min_containers(ROOT / "infra/modal_app.py") == [1]
    prefix = "PASS warm " if warm else "WARN warm "
    assert all(line.startswith(prefix) for line in lines), lines
