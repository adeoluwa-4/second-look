# Second Look

A Hack K-State prototype that helps people find belongings using camera sightings and a voice or text question. It answers with the most recent recorded sighting, for example "I last saw the keys on the kitchen table at 2:53 PM", and never invents a location.

Design, decisions and tasks: [`docs/design-v1/`](docs/design-v1/) (start with `MASTER_SPEC.md`). How to contribute: [`docs/design-v1/CONTRIBUTION_GUIDELINES.md`](docs/design-v1/CONTRIBUTION_GUIDELINES.md).

## Quick start

Python 3.12 or 3.13.

```
git clone https://github.com/adeoluwa-4/second-look.git
cd second-look
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"         # add ,api or ,vision when you work on those parts
pytest
ruff check .
```

**After pulling, re-run the same `pip install -e` you used at setup (for example `pip install -e ".[dev,api]"`) whenever `pyproject.toml` changed** (for example after #41, which made pydantic a required dependency). The editable install links your code but not new dependencies, so without it tests fail with `ModuleNotFoundError: No module named 'pydantic'`. To check: `git diff HEAD@{1} --stat -- pyproject.toml`.

Everything runs against mocks by default, so no GPU, database or secrets are needed. To change settings, copy `.env.example` to `.env`.

## Layout

| Folder | What | Owner |
| --- | --- | --- |
| `shared/` | Contracts (data shapes), fixtures, settings | Integration |
| `vision/` | Frame screening, room matching, item description | Vision |
| `text/` | Speech-to-text, question parsing, answer wording | Text |
| `backend/` | FastAPI backend | Integration |
| `infra/` | Modal deployment and GPU image | Integration |
| `db/migrations/` | Database migrations | Integration |
| `app/` | Expo phone app | Integration (voice and Ask screens: Text) |
| `tests/` | Tests, one folder per area | Each area's owner |
| `scripts/` | Seed, reset and helper scripts | Integration |

Never commit recordings, photos, face data, secrets or model weights.
