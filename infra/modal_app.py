"""Backend on Modal: CPU only, scales to zero (MASTER_SPEC §5.1, §5.6, ADR-0001).

Deploy from the repo root (Windows: set PYTHONUTF8=1 first):

    python -m modal deploy infra/modal_app.py

Needs two Modal secrets (create once; values never go in the repo or chat):

    python -m modal secret create second-look-supabase DATABASE_URL=<session pooler URL>
    python -m modal secret create second-look-demo DEMO_TOKEN=<random token>

Generate the token with ``python -c "import secrets; print(secrets.token_urlsafe(24))"``.
It is treated as public (§10): rotate it after the event.

Tests never import this module: it is the only place that imports ``modal``.
"""

from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
_IGNORE = ["**/__pycache__", "**/*.pyc"]

# Local packages copied to /root/<name> (on sys.path in Modal containers), with their package
# data (vision fixtures under secondlook_shared, parser prompts under secondlook_text).
# providers.py imports the text and vision packages, so all four must be here.
# tests/api/test_deploy_image.py reads this dict without importing modal and checks that
# every secondlook_* module the backend imports is listed.
LOCAL_PACKAGES = {
    "secondlook_shared": "shared/secondlook_shared",
    "secondlook_api": "backend/secondlook_api",
    "secondlook_text": "text/secondlook_text",
    "secondlook_vision": "vision/secondlook_vision",
}

image = (
    modal.Image.debian_slim(python_version="3.12")
    # Same pins as local: the base dependencies plus the [api] and [vision] extras. The
    # backend runs vision.screening in-process on CPU (MASTER_SPEC §5 sequence), and
    # providers.py imports secondlook_vision, so OpenCV and NumPy must be installed.
    .pip_install_from_pyproject(
        str(ROOT / "pyproject.toml"), optional_dependencies=["api", "vision"]
    )
    # MASTER_SPEC §5.6: deployed providers are modal.
    .env({"VISION_PROVIDER": "modal", "TEXT_PROVIDER": "modal", "STT_PROVIDER": "modal"})
)
for _name, _path in LOCAL_PACKAGES.items():
    image = image.add_local_dir(ROOT / _path, f"/root/{_name}", ignore=_IGNORE)

app = modal.App("second-look")


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("second-look-supabase"),  # DATABASE_URL
        modal.Secret.from_name("second-look-demo"),  # DEMO_TOKEN
    ],
    # Demo freeze (#154, runbook F2): one warm container. Back to 0 after the demo (P1).
    min_containers=1,  # CPU only, no gpu=
)
@modal.asgi_app()
def api():
    from secondlook_api.app import create_app

    # Settings are read here: a bad or missing secret stops the container at startup.
    return create_app()
