"""The deployed backend image (infra/modal_app.py) contains every local package it imports.

Offline: ``LOCAL_PACKAGES`` is read with ``ast`` (``modal`` is never imported), the packages are
copied into a temporary folder laid out like ``/root`` in the container, and a fresh interpreter
imports the app and both mocks from there only.
"""

import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Third-party top-level modules the image installs: base dependencies plus the [api] and
# [vision] extras (infra/modal_app.py).
IMAGE_THIRD_PARTY = {
    "cv2",
    "numpy",
    "pydantic",
    "pydantic_core",
    "pydantic_settings",
    "fastapi",
    "starlette",
    "uvicorn",
    "psycopg",
    "python_multipart",  # [api] extra; body_limit measures parts with it
}


def _local_packages() -> dict[str, str]:
    tree = ast.parse((ROOT / "infra" / "modal_app.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "LOCAL_PACKAGES" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("LOCAL_PACKAGES not found in infra/modal_app.py")


def _import_time_nodes(node: ast.AST):
    """Nodes that run when the module is imported: function bodies are skipped, so a lazy
    import inside a function (GPU-only code such as ``secondlook_vision.rooms``) does not count.
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield child
        yield from _import_time_nodes(child)


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in _import_time_nodes(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_every_imported_local_package_is_in_the_image() -> None:
    packages = _local_packages()
    for name, rel in packages.items():
        assert (ROOT / rel / "__init__.py").is_file(), f"{name}: {rel} is not a package"
    # Walk from the backend through every local package it reaches.
    todo, seen, third_party = ["secondlook_api"], set(), set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        assert name in packages, f"{name} is imported but not copied into the image"
        for py in (ROOT / packages[name]).rglob("*.py"):
            for mod in _imports(py):
                if mod.startswith("secondlook_"):
                    todo.append(mod)
                elif mod not in sys.stdlib_module_names:
                    third_party.add(mod)
    assert {"secondlook_text", "secondlook_vision"} <= set(packages)
    assert third_party <= IMAGE_THIRD_PARTY, (
        f"not installed in the image: {third_party - IMAGE_THIRD_PARTY}"
    )


def test_image_layout_imports_app_and_both_mocks(tmp_path: Path) -> None:
    if os.environ.get("CI") != "true":  # CI installs the api extra; there a missing one must fail
        pytest.importorskip("fastapi")
    for name, rel in _local_packages().items():
        shutil.copytree(
            ROOT / rel, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
    code = (
        "import uuid, datetime\n"
        "import secondlook_api.app, secondlook_text.mock as t, secondlook_vision.mock as v\n"
        "for m in (secondlook_api.app, t, v):\n"
        f"    assert m.__file__.startswith({str(tmp_path)!r}), m.__file__\n"
        "now = datetime.datetime.now(datetime.UTC)\n"
        "v.analyze_frame(b'mock:multiple_items', uuid.uuid4(), uuid.uuid4(), now, 1)\n"  # reads a JSON fixture
        "t.parse_question('where are my keys', ['keys'])\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(tmp_path)
    out = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        pytest.fail(out.stderr)
