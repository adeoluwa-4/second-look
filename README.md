# Second Look

A Hack K-State prototype that helps people with memory difficulties find their belongings. During a capture session, a phone camera (handheld or chest-mounted, standing in for smart glasses) sends one frame per second while the wearer moves through their home. The backend picks the useful frames, and a vision model writes down, as text, which items it sees, where they are and in which room. Later the wearer or a family member asks "Where are my keys?" by keyboard dictation or typing, and the app shows and speaks one sentence built from the most recent sighting, for example "I last saw the keys with a blue ring on the counter beside the fruit bowl in the kitchen at 2:10 PM." Items do not need tags or a catalogue: the caretaker only names the rooms and walks through each one once. Second Look keeps text only. It does not store photos, video or audio, and it never makes up a location.

Design, decisions and tasks: [`docs/design-v1/`](docs/design-v1/) (start with [`MASTER_SPEC.md`](docs/design-v1/MASTER_SPEC.md)). How to contribute: [`docs/design-v1/CONTRIBUTION_GUIDELINES.md`](docs/design-v1/CONTRIBUTION_GUIDELINES.md).

Demo and results:

- **Demo script:** [`docs/design-v1/DEMO_SCRIPT.md`](docs/design-v1/DEMO_SCRIPT.md), the 3-minute judged demo. The freeze and post-demo steps are in [`DEMO_RUNBOOK.md`](docs/design-v1/DEMO_RUNBOOK.md).
- **Privacy audit:** [`docs/design-v1/PRIVACY_AUDIT.md`](docs/design-v1/PRIVACY_AUDIT.md), which checks that no image or audio bytes reach the database, the logs or the server disk.
- **Vision proof test:** [results on #59](https://github.com/adeoluwa-4/second-look/issues/59#issuecomment-7457135393). On 20 labeled photos, run on a Modal L4 GPU, the worker found 17 of 17 labeled items and the right surface for 16, returned valid JSON for 20 of 20 at 2.01 s per frame when warm, and reported 5 items that were not labeled. The photos are not in the repo; the scorer is in [`tests/vision/proof/`](tests/vision/proof/).

## How it works

```mermaid
flowchart LR
    phone["Phone app: Expo Go<br/>rooms and walkthrough photos<br/>capture session, 1 frame/s<br/>Ask screen: dictation or typing, spoken answer"]

    subgraph modal["Modal"]
        api["Backend: FastAPI on CPU<br/>frame screening, queue and call cap<br/>search, answer sentence<br/>the only database writer"]
        vision["Vision worker: GPU<br/>DINOv2 room matching<br/>Qwen3-VL-4B items and places"]
        parser["Text parser worker: GPU, optional<br/>Qwen3-VL-4B question to JSON"]
    end

    db[("Supabase Postgres<br/>text and room vectors only<br/>no images or audio")]

    phone -- "HTTPS /api/v1, bearer demo token" --> api
    api -- "selected frames, walkthrough photos" --> vision
    vision -- "sightings as JSON, room vectors" --> api
    api -. "question text" .-> parser
    parser -. "parsed question" .-> api
    api -- "reads and writes" --> db
    vision -. "read-only: room vectors" .-> db
```

This is MASTER_SPEC §5.1 as it is on `main`:

- **Phone** ([`app/`](app/)). Expo, run in Expo Go. It talks only to the backend. Room setup takes about five walkthrough photos per room. A capture session uploads one candidate frame per second and deletes each cached frame after the upload, and also after the last retry if the upload fails. The Ask screen sends the question as text and speaks the answer with `expo-speech`.
- **Backend** ([`backend/`](backend/), [`infra/modal_app.py`](infra/modal_app.py)). FastAPI on a Modal CPU container. It screens every frame on the CPU (sharpness, scene change, near duplicates, a fixed anchor frame every 10 s) and queues only the selected ones, under a cap on vision calls (10 per minute). It checks every worker result against the shared contracts, writes the sightings and answers questions. It is the only component that writes to the database.
- **Vision worker** ([`vision/`](vision/), [`infra/modal_vision.py`](infra/modal_vision.py)). A Modal GPU class, called by the backend with `.spawn()` and never exposed as a public route. DINOv2 ViT-S/14 compares a frame with the room's walkthrough vectors to find the room. Qwen3-VL-4B-Instruct, served by vLLM with schema-forced JSON, lists each visible portable item with a visible detail and the most specific place it can see. The worker reads room vectors from Postgres with a role that can only read two tables (#58).
- **Text** ([`text/`](text/), [`infra/modal_text.py`](infra/modal_text.py)). The backend turns a question into `{intent, item, attributes}`. It tries an LLM parser on a GPU worker first and falls back to a rules parser with aliases when the worker is missing, slow (`PARSER_TIMEOUT_S`, 1.5 s) or returns something invalid. For the demo the parser worker is not deployed (#139), so questions are parsed by the rules parser, which also passed the C3 typed-recall run. The answer sentence is always built by a fixed template on the backend, never written freely by a model.
- **Database** ([`db/migrations/`](db/migrations/)). Supabase Postgres holds rooms, room vectors, capture sessions, frame status rows, sightings, searches, conversations and messages. All of it is text or numbers.

Question flow: parse the question, find the sighting with the best attribute match and then the latest capture time, build the sentence in the household time zone, and send it back. The phone shows and speaks that sentence unchanged. "Those aren't mine" returns the next matching sighting. Nothing is hidden or deleted.

## Privacy

From MASTER_SPEC §10, NFR-4 and ADR-0006:

- **Second Look never stores images.** Frames and walkthrough photos are held only in server memory and released after the frame is skipped, analyzed, expired or failed. Our code never writes them to the database, logs or disk. A retry after a worker crash uses the copy still in memory. Walkthrough photos become 384-number DINOv2 vectors, and the photos themselves are dropped.
- **Modal keeps its own copies for a short time.** Modal keeps the inputs of function calls, encrypted, for up to 7 days and then deletes them. Our frame and photo bytes are inputs to the vision worker's `.spawn()` calls, so Modal keeps them. #162 found that the backend is a Modal Web Function (`@modal.asgi_app`), whose request bodies Modal also keeps for up to 7 days. Modal's docs do not say this outright, so we read it the cautious way. These copies are outside our code, and we do not read them. Removing them would need the follow-up described in #162, which is not done. Because of this we run the demo only on staged rooms with consenting team members, with no health or patient data and no face or person recognition.
- **No audio.** The app records no audio. Questions come from iPhone keyboard dictation or typing, and iOS may send dictation to Apple's servers, depending on device settings.
- **What is stored.** Text sightings (item, detail, room, place, time) and the question text with its answer, for the demo.
- **On the phone.** Cached frames are deleted after each upload, and after the last retry if it fails. Both cache folders are also cleared when the app starts, when it goes to the background and when the capture screen closes.
- The demo token is treated as public. It is rotated after the event. The database key is kept only in Modal secrets or a local `.env`, never in the app or the repo.

## Answers never invent a location

NFR-5 and FR-11, enforced at each step:

- **Vision** uses a useful place clue to describe each item. The vision prompt tells the model to skip items held in a hand, but the parser does not enforce it, so a held item can occasionally be reported (1 of 20 proof photos, #59). If the room is not supported by the room match, `room_id` is null and the place keeps only the surface or landmark. A plausible but uncertain room is marked `room_tentative`. An empty result is valid, but a worker failure is recorded as `failed` and never treated as "nothing seen".
- **The parser** copies the item and attributes from the question: each must appear in the question text. If the LLM output fails that check, or any other validation, the rules parser answers instead.
- **The answer** always says "last seen" with a time, and never claims an item is somewhere now or that it belongs to someone ("the keys", not "your keys"). Missing details are left out together with their connecting words, and a tentative room becomes "probably in the kitchen". With no sighting the answer is "I haven't seen the keys yet." If the database is down it is "I couldn't check the last sighting right now." When frames are still queued, "I'm still processing some recent views." is added to the answer.

## Run it in mock mode

Python 3.12 or 3.13. Mock mode needs no GPU, Modal account or secrets. Only answering questions through the local backend needs a database (see below).

```
git clone https://github.com/adeoluwa-4/second-look.git
cd second-look
python -m venv .venv                   # macOS/Linux: python3 -m venv .venv
.venv\Scripts\activate                 # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev,api,vision]"
pytest
ruff check .
```

`pytest` runs the whole system in-process with mocks. This includes `tests/e2e/test_typed_recall.py`: the 13 scripted C3 conversations go through the real `/assistant/query` route, the rules parser and the answer composer, on the seed sightings.

The offline walkthrough (MASTER_SPEC §12.2 cases 1-10) and the typed-recall suite run on their own with `pytest -q tests/e2e`. `python scripts/release_check.py --ref HEAD` runs the full offline regression twice on one commit, in a temporary worktree: lint, tracker counts, unit, contract, OpenAPI snapshot, e2e, and the app's type check and tests (it needs Node for `app/`; see [`scripts/README.md`](scripts/README.md)).

Run the backend locally with the mock vision and text providers:

```
copy .env.example .env                 # macOS/Linux: cp .env.example .env
uvicorn --factory secondlook_api.app:create_app --reload
curl http://127.0.0.1:8000/api/v1/health
```

`.env.example` sets every provider to `mock` and the local demo token to `dev-only`. Every route except health needs `Authorization: Bearer dev-only`. Without `DATABASE_URL`, rooms, capture sessions, frames and mock sightings are kept in memory. `POST /api/v1/assistant/query` needs Postgres, though, and without it every question returns `storage_unavailable`. To get answers locally, point `DATABASE_URL` at a Postgres you control and run `scripts/db_migrate.py` and `scripts/seed.py` (see [`scripts/README.md`](scripts/README.md)).

The phone app has its own fake mode, which is the default and needs no backend:

```
cd app
npm ci
npx expo start                         # scan the QR code with the iPhone camera to open Expo Go
```

To use the local backend instead, set `EXPO_PUBLIC_API_MODE=real` and `EXPO_PUBLIC_API_URL` to the laptop's LAN IP, as described in [`app/README.md`](app/README.md).

**After pulling, re-run the same `pip install -e` you used at setup whenever `pyproject.toml` changed.** The editable install links your code but not new dependencies, so tests would fail with `ModuleNotFoundError`. To check: `git diff HEAD@{1} --stat -- pyproject.toml`.

Deploying to Modal is described in [`infra/README.md`](infra/README.md). It spends GPU credits.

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
