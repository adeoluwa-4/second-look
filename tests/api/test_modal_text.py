"""Backend-to-Text worker boundary without Modal or GPU calls."""

import ast
import json
import types
from pathlib import Path

import pytest
from secondlook_api.providers import TEXT_APP, TEXT_CLASS, ModalTextClient


class Call:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.cancelled = False
        self.timeout = None

    def get(self, timeout):
        self.timeout = timeout
        if self.error:
            raise self.error
        return self.result

    def cancel(self):
        self.cancelled = True


def provider(call):
    def spawn(prompt, schema):
        assert "keys" in prompt
        assert schema["additionalProperties"] is False
        return call

    worker = types.SimpleNamespace(complete_json=types.SimpleNamespace(spawn=spawn))
    return ModalTextClient(0.5, worker=worker)


def raw(**changes):
    fields = {
        "intent": "find_item",
        "item": "keys",
        "attributes": [],
        "reply": None,
        "suggested_item": None,
    }
    return json.dumps(fields | changes)


def test_worker_output_runs_through_llm_validation():
    call = Call(raw())
    out = provider(call).parse_question("Where are my keys?", ["keys"])
    assert (out.item, out.parser) == ("keys", "llm")
    assert 0 < call.timeout <= 0.5
    assert not call.cancelled


@pytest.mark.parametrize("error", [TimeoutError("cold"), RuntimeError("worker down")])
def test_worker_failure_is_cancelled_and_uses_rules(error):
    call = Call(error=error)
    out = provider(call).parse_question("Where are my keys?", ["keys"])
    assert (out.item, out.parser) == ("keys", "rules")
    assert call.cancelled


@pytest.mark.parametrize("result", ["invalid JSON", raw(item="wallet"), raw(attributes=["red"])])
def test_invalid_worker_output_uses_existing_copy_checks(result):
    out = provider(Call(result)).parse_question("Where are my keys?", ["keys", "wallet"])
    assert (out.item, out.parser) == ("keys", "rules")


def test_worker_lookup_failure_uses_rules(monkeypatch):
    import sys

    def missing(*args):
        raise LookupError("not deployed")

    monkeypatch.setitem(
        sys.modules, "modal", types.SimpleNamespace(Cls=types.SimpleNamespace(from_name=missing))
    )
    out = ModalTextClient(0.5).parse_question("Where are my keys?", ["keys"])
    assert (out.item, out.parser) == ("keys", "rules")


def test_worker_scaffold_matches_backend_lookup_and_bounds():
    source = Path(__file__).resolve().parents[2] / "infra/modal_text.py"
    tree = ast.parse(source.read_text())
    constants = {
        n.targets[0].id: ast.literal_eval(n.value)
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id in {"APP_NAME", "CLASS_NAME"}
    }
    assert constants == {"APP_NAME": TEXT_APP, "CLASS_NAME": TEXT_CLASS}
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    assert cls.name == TEXT_CLASS
    limits = {
        k.arg: ast.literal_eval(k.value)
        for k in cls.decorator_list[0].keywords
        if k.arg in {"min_containers", "max_containers", "timeout", "startup_timeout"}
    }
    assert limits == {
        "min_containers": 0,
        "max_containers": 1,
        "timeout": 15,
        "startup_timeout": 600,
    }
    assert {n.name for n in cls.body if isinstance(n, ast.FunctionDef)} == {"load", "complete_json"}


def test_image_ships_the_infra_package():
    # The module imports infra.images at load time, so the container needs the package
    # (the vision worker's first deploy crashed on this, #163).
    source = Path(__file__).resolve().parents[2] / "infra/modal_text.py"
    tree = ast.parse(source.read_text())
    steps = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr.startswith("add_local_")
    ]
    infra = [
        n
        for n in steps
        if n.func.attr == "add_local_python_source"
        and [ast.literal_eval(a) for a in n.args] == ["infra"]
    ]
    assert infra, "infra/modal_text.py must add_local_python_source('infra')"
    assert max(n.lineno for n in steps) == infra[0].lineno


def test_late_submission_is_cancelled_after_backend_fallback():
    import threading

    release = threading.Event()
    cancelled = threading.Event()
    call = Call(raw())
    call.cancel = cancelled.set

    def spawn(prompt, schema):
        release.wait(2)
        return call

    worker = types.SimpleNamespace(complete_json=types.SimpleNamespace(spawn=spawn))
    try:
        out = ModalTextClient(0.02, worker=worker).parse_question("Where are my keys?", ["keys"])
        assert (out.item, out.parser) == ("keys", "rules")
    finally:
        release.set()
    assert cancelled.wait(1)
    assert call.timeout is None


def test_missing_worker_is_remembered_briefly(monkeypatch):
    from secondlook_api import providers

    now = [100.0]
    monkeypatch.setattr(providers, "monotonic", lambda: now[0])
    spawns = []

    def spawn(prompt, schema):
        spawns.append(1)
        raise RuntimeError("app not deployed")

    worker = types.SimpleNamespace(complete_json=types.SimpleNamespace(spawn=spawn))
    client = ModalTextClient(0.5, worker=worker)
    for _ in range(3):
        out = client.parse_question("Where are my keys?", ["keys"])
        assert (out.item, out.parser) == ("keys", "rules")
    assert len(spawns) == 1
    now[0] += providers.TEXT_UNAVAILABLE_COOLDOWN_S + 1
    client.parse_question("Where are my keys?", ["keys"])
    assert len(spawns) == 2
