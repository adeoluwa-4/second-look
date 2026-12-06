"""NFR-6 (pinned dependencies) and NFR-9 (licenses) from MASTER_SPEC §4, checked offline.

The pins are read from ``pyproject.toml`` with ``tomllib`` and from ``infra/*.py`` with ``ast``
(``modal`` is never imported). Licenses come from the installed package metadata; a package
that is not installed is skipped. The app's npm pins are not checked here: ``npm ci`` in CI
already fails when ``package-lock.json`` and ``package.json`` disagree.
"""

import ast
import importlib.metadata
import re
import tomllib
from pathlib import Path

import pytest
from secondlook_shared.config import Settings

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "infra"
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

# "name[extra,...]==version"; markers are not used in this repo.
_PIN = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(\[[A-Za-z0-9_,.-]+\])?==(?P<version>\S+)$"
)

# Models the code loads, with the license on their model card (NFR-9). Add a row, with the
# license, when a model is added; the test below fails until then.
MODEL_LICENSES = {
    "Qwen/Qwen3-VL-4B-Instruct": "Apache-2.0",
    "facebook/dinov2-small": "Apache-2.0",
}
PERMISSIVE_MODEL_LICENSES = {"Apache-2.0", "MIT"}


def _norm(name: str) -> str:
    """PEP 503 normalized project name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _pyproject_requirements() -> list[tuple[str, str]]:
    """(group, requirement) for the base dependencies and every optional extra."""
    project = PYPROJECT["project"]
    out = [("dependencies", r) for r in project["dependencies"]]
    for extra, reqs in project.get("optional-dependencies", {}).items():
        out.extend((extra, r) for r in reqs)
    return out


def _pinned_versions() -> dict[str, str]:
    versions = {}
    for _, req in _pyproject_requirements():
        m = _PIN.match(req)
        if m:
            versions[_norm(m["name"])] = m["version"]
    return versions


def _module_constants(tree: ast.Module) -> dict[str, str]:
    """Module-level ``NAME = "string"`` assignments."""
    consts = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    consts[target.id] = node.value.value
    return consts


IMAGES_CONSTANTS = _module_constants(ast.parse((INFRA / "images.py").read_text(encoding="utf-8")))


def _string(node: ast.expr, consts: dict[str, str]) -> str:
    """A string literal, or an f-string whose fields are module constants."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue) and isinstance(value.value, ast.Name):
                parts.append(consts[value.value.id])  # KeyError: not a module constant
            else:
                raise TypeError(f"unsupported f-string field: {ast.unparse(value)}")
        return "".join(parts)
    raise TypeError(f"install argument is not a string: {ast.unparse(node)}")


def _image_installs() -> list[tuple[str, str]]:
    """(file, requirement) for every pip_install / uv_pip_install argument in infra/*.py."""
    out = []
    for path in sorted(INFRA.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        consts = {**IMAGES_CONSTANTS, **_module_constants(tree)}
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("pip_install", "uv_pip_install")
            ):
                out.extend((path.name, _string(arg, consts)) for arg in node.args)
    return out


PYPROJECT_REQS = _pyproject_requirements()
IMAGE_INSTALLS = _image_installs()


def test_tables_are_not_empty() -> None:
    """Guards the parsers: an empty list would make every check below pass vacuously."""
    groups = {group for group, _ in PYPROJECT_REQS}
    assert {"dependencies", "api", "vision", "dev"} <= groups
    files = {file for file, _ in IMAGE_INSTALLS}
    assert {"images.py", "modal_vision.py"} <= files
    assert any(req.startswith("vllm==") for _, req in IMAGE_INSTALLS)


@pytest.mark.parametrize(("group", "req"), PYPROJECT_REQS, ids=[r for _, r in PYPROJECT_REQS])
def test_pyproject_requirement_is_an_exact_pin(group: str, req: str) -> None:
    assert _PIN.match(req), f"[{group}] {req!r} is not pinned with == (NFR-6)"


@pytest.mark.parametrize(("file", "req"), IMAGE_INSTALLS, ids=[r for _, r in IMAGE_INSTALLS])
def test_modal_image_install_is_an_exact_pin_matching_pyproject(file: str, req: str) -> None:
    m = _PIN.match(req)
    assert m, f"infra/{file}: {req!r} is not pinned with == (NFR-6)"
    local = _pinned_versions().get(_norm(m["name"]))
    if local is not None:  # the same package must run the same version locally and on Modal
        assert m["version"] == local, (
            f"infra/{file} installs {m['name']}=={m['version']}, pyproject.toml pins {local}"
        )


def _license_text(name: str) -> str:
    meta = importlib.metadata.metadata(name)
    fields = [meta.get("License-Expression") or "", meta.get("License") or ""]
    fields += [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return " | ".join(f for f in fields if f)


def _is_agpl(text: str) -> bool:
    return bool(re.search(r"\bAGPL|Affero", text, re.IGNORECASE))


def _is_strong_gpl(text: str) -> bool:
    """GPL that is neither LGPL nor AGPL (AGPL is checked on its own)."""
    without = re.sub(r"\b(LGPL|AGPL)\S*|(Lesser|Affero) General Public License", "", text)
    return bool(re.search(r"\bGPL|General Public License", without, re.IGNORECASE))


@pytest.mark.parametrize(("group", "req"), PYPROJECT_REQS, ids=[r for _, r in PYPROJECT_REQS])
def test_direct_dependency_license(group: str, req: str) -> None:
    """NFR-9: no AGPL anywhere; GPL only in the dev extra (test tools that never ship).
    LGPL (psycopg) is allowed: the backend uses it as an unmodified library."""
    name = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", req)[0]
    try:
        text = _license_text(name)
    except importlib.metadata.PackageNotFoundError:
        pytest.skip(f"{name} is not installed here")
    assert not _is_agpl(text), f"{name} is AGPL ({text}); NFR-9 forbids AGPL in v1"
    if group != "dev":
        assert not _is_strong_gpl(text), f"{name} is GPL ({text}) outside the dev extra"


@pytest.mark.parametrize(
    ("text", "agpl", "gpl"),
    [
        ("MIT", False, False),
        ("LGPL-3.0-only", False, False),
        ("License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)", False, False),
        ("GPL-3.0-or-later", False, True),
        ("License :: OSI Approved :: GNU General Public License v3 (GPLv3)", False, True),
        ("AGPL-3.0-only", True, False),
        ("License :: OSI Approved :: GNU Affero General Public License v3", True, False),
    ],
)
def test_license_classifier(text: str, agpl: bool, gpl: bool) -> None:
    assert (_is_agpl(text), _is_strong_gpl(text)) == (agpl, gpl)


def test_every_loaded_model_has_a_permissive_license() -> None:
    models = {v for k, v in IMAGES_CONSTANTS.items() if k.endswith("_MODEL")}
    models.add(Settings.model_fields["vision_model"].default)
    assert models, "no model ids found in infra/images.py"
    missing = models - MODEL_LICENSES.keys()
    assert not missing, f"add these models and their licenses to MODEL_LICENSES: {missing}"
    for model in models:
        assert MODEL_LICENSES[model] in PERMISSIVE_MODEL_LICENSES, model
