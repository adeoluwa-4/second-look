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
}


def _local_packages() -> dict[str, str]:
    tree = ast.parse((ROOT / "infra" / "modal_app.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "LOCAL_PACKAGES" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("LOCAL_PACKAGES not found in infra/modal_app.py")


def _module_file(packages: dict[str, str], module: str) -> Path | None:
    """The source file of a local ``secondlook_*`` module, or None if it is not one."""
    top, *rest = module.split(".")
    if top not in packages:
        return None
    base = ROOT / packages[top]
    path = base.joinpath(*rest)
    for candidate in (path.with_suffix(".py"), path / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(path: Path, module: str) -> set[str]:
    """Absolute names of every module ``path`` imports (top level or inside functions)."""
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1])
                mod = f"{base}.{node.module}" if node.module else base
            else:
                mod = node.module or ""
            names.add(mod)
            # ``from pkg import name`` may import a submodule.
            names.update(f"{mod}.{a.name}" for a in node.names)
    return names


def test_every_imported_local_module_is_in_the_image() -> None:
    """Walk module by module from the backend: every local module it reaches is copied
    into the image and every third-party import those modules make is installed there.
    Modules the backend never reaches (for example Vision's GPU-side room embedding)
    are not required."""
    packages = _local_packages()
    for name, rel in packages.items():
        assert (ROOT / rel / "__init__.py").is_file(), f"{name}: {rel} is not a package"
    api = ROOT / packages["secondlook_api"]
    todo = [
        "secondlook_api" + ("" if p.stem == "__init__" else "." + p.stem) for p in api.glob("*.py")
    ]
    seen: set[str] = set()
    third_party: set[str] = set()
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        path = _module_file(packages, module)
        if path is None:
            continue
        parts = module.split(".")
        todo.extend(".".join(parts[:i]) for i in range(1, len(parts)))  # parent __init__s
        for imported in _imports(path, module):
            top = imported.split(".")[0]
            if top.startswith("secondlook_"):
                assert top in packages, f"{top} is imported but not copied into the image"
                todo.append(imported)
            elif top and top not in sys.stdlib_module_names:
                third_party.add(top)
    assert {"secondlook_text", "secondlook_vision"} <= set(packages)
    assert third_party <= IMAGE_THIRD_PARTY, (
        f"not installed in the image: {third_party - IMAGE_THIRD_PARTY}"
    )


def test_image_layout_imports_app_and_both_mocks(tmp_path: Path) -> None:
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
