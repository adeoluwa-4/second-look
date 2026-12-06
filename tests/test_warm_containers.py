"""Demo freeze (#154, runbook F2): each deployed app keeps one warm container.

Offline: the infra files are read with ``ast`` through ``scripts/demo_check.py``'s reader;
``modal`` is never imported. After the demo, runbook step P1 sets them back to 0 and this
test changes with it.
"""

import ast
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_check", ROOT / "scripts/demo_check.py")
dc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dc)

APPS = {
    "infra/modal_app.py": "backend (CPU)",
    "infra/modal_vision.py": "vision worker (L4 GPU)",
}


@pytest.mark.parametrize("path", sorted(APPS))
def test_one_warm_container(path) -> None:
    assert dc.min_containers(ROOT / path) == [1], APPS[path]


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


def test_demo_check_reports_both_warm() -> None:
    lines = dc.warm_lines()
    assert len(lines) == 2 and all(line.startswith("PASS warm ") for line in lines), lines
