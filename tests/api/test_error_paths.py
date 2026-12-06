"""Error paths, one section per row of MASTER_SPEC §11 (M3-INT-03, #108). Mocks only.

Each test goes through the real app (``create_app``) and its HTTP routes where the row
is about an HTTP answer, and through the worker handler where it is about a frame's
final status. ``docs/design-v1/ERROR_PATHS.md`` maps every §11 row to these tests, to
related unit tests elsewhere, or to a manual check (app-only and hosted rows).

Some rows need frame intake (#79) and the worker and write path (#102), both on main.
``needs()`` skips a test only if its module is absent, naming it; a module that is
present but fails to import fails the suite. Nothing here uses a GPU, Modal or a database.
"""

import asyncio
import contextlib
import importlib
import importlib.util
import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

# Needs the api extra: skip on a `.[dev]`-only install, fail in CI (see test_app.py).
if os.environ.get("CI") == "true":
    import fastapi  # noqa: F401
else:
    pytest.importorskip("fastapi")
    pytest.importorskip("starlette.testclient")

import psycopg
from fastapi.testclient import TestClient
from pydantic import ValidationError
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.queue import QueuedFrame
from secondlook_api.store.search import SearchResult, StorageUnavailable
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import AssistantResponse, FrameAnalysis, ScreeningDecision
from secondlook_text import compose as text_compose
from secondlook_text import parse as text_parse

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
JPEG = b"\xff\xd8\xff\xe0" + b"synthetic-not-a-photo" * 10
QUERY = f"{API_PREFIX}/assistant/query"
KNOWN = ["keys", "wallet", "glasses", "remote", "mug", "phone"]


def needs(module: str):
    """The module, or skip if it is absent: the route it provides is not on this branch yet.

    Only an absent module skips. A module that exists but fails to import (a missing
    dependency, a syntax error) raises, so a broken module fails the suite.
    """
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError as exc:
        # A parent package is absent; anything else missing is a real error.
        if not (exc.name and module.startswith(exc.name + ".")):
            raise
        spec = None
    if spec is None:
        pytest.skip(f"{module} is not on this branch yet")
    return importlib.import_module(module)


def test_needs_skips_only_an_absent_module(tmp_path, monkeypatch):
    """Absent skips; present imports; present but broken raises (Yosief, #121)."""
    pkg = tmp_path / "sl_needs_probe"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "ok.py").write_text("VALUE = 1\n")
    (pkg / "broken.py").write_text("import sl_needs_missing_dependency  # noqa\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("sl_needs_probe", "sl_needs_probe.ok", "sl_needs_probe.broken"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    with pytest.raises(pytest.skip.Exception, match="not on this branch"):
        needs("sl_needs_probe.absent")
    with pytest.raises(pytest.skip.Exception, match="not on this branch"):
        needs("sl_needs_absent_package.child")
    assert needs("sl_needs_probe.ok").VALUE == 1
    with pytest.raises(ModuleNotFoundError) as exc:
        needs("sl_needs_probe.broken")
    assert exc.value.name == "sl_needs_missing_dependency"


def error_of(r) -> dict:
    """The §7.1 envelope, checked: code, message, and the request ID echoed in the header."""
    body = r.json()
    assert set(body) == {"error"}, body
    err = body["error"]
    assert err["message"] and err["request_id"] == r.headers["X-Request-ID"]
    UUID(err["request_id"])
    return err


# ---------------------------------------------------------------- capture helpers


def capture_client(**settings) -> TestClient:
    intake = needs("secondlook_api.intake")
    app = create_app(load_settings(demo_token=TOKEN, **settings))
    # Stand-in screening so synthetic bytes are not decoded (Vision's screen is #73).
    app.state.screening = intake.SessionScreening(intake.stub_screen, intake.StubScreeningState)
    return TestClient(app, raise_server_exceptions=False)


def start_session(client: TestClient) -> str:
    r = client.post(f"{API_PREFIX}/vision/sessions", json={}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def upload(client, session_id, *, frame_id=None, when=None, image=JPEG, headers=AUTH):
    when = when or datetime.now(UTC)
    return client.post(
        f"{API_PREFIX}/vision/frames",
        data={
            "session_id": session_id,
            "frame_id": frame_id or str(uuid4()),
            "captured_at": when.isoformat(),
        },
        files={"image": ("frame.jpg", image, "image/jpeg")},
        headers=headers,
    )


# ------------------------------------- §11 "Frame duplicate / blurry / queue full"
# 202 with a status; the phone deletes its cache; not an error.


def test_duplicate_frame_is_202_already_received_with_no_new_work() -> None:
    client = capture_client()
    sid = start_session(client)
    fid = str(uuid4())
    first = upload(client, sid, frame_id=fid)
    again = upload(client, sid, frame_id=fid)
    assert first.status_code == 202 and first.json()["status"] == "queued"
    assert again.status_code == 202 and again.json()["status"] == "already_received"
    status = client.get(f"{API_PREFIX}/vision/status", headers=AUTH).json()
    assert status["queue_depth"] == 1


def test_blurry_frame_is_202_skipped_blurry_never_an_anchor() -> None:
    client = capture_client()
    intake = needs("secondlook_api.intake")

    def blurry(image, captured_at, state):
        return ScreeningDecision(selected=False, reason="blurry", is_anchor=True)

    client.app.state.screening = intake.SessionScreening(blurry, intake.StubScreeningState)
    sid = start_session(client)
    r = upload(client, sid)
    assert r.status_code == 202
    assert r.json()["status"] == "skipped_blurry" and r.json()["is_anchor"] is False


def test_queue_full_is_202_dropped_queue_full() -> None:
    client = capture_client(queue_max_depth=1, queue_full_policy="drop_new")
    sid = start_session(client)
    t0 = datetime.now(UTC) - timedelta(seconds=30)
    # Stand-in screening: the first frame is an anchor, the next ones are changed views.
    # A changed view outranks the anchor (O6), then an equal one is dropped (drop_new).
    out = [upload(client, sid, when=t0 + timedelta(seconds=i)) for i in range(3)]
    assert [r.status_code for r in out] == [202, 202, 202]
    assert [r.json()["status"] for r in out] == ["queued", "queued", "dropped_queue_full"]
    assert out[2].json()["is_anchor"] is False


# ------------------------------- §11 "Bad image / closed session / too large"
# 4xx envelope; the phone deletes its cache and does not retry.


def test_bad_image_is_415_invalid_media() -> None:
    client = capture_client()
    sid = start_session(client)
    r = upload(client, sid, image=b"\x89PNG\r\n\x1a\n" + b"x" * 64)
    assert r.status_code == 415 and error_of(r)["code"] == "INVALID_MEDIA"


def test_undecodable_jpeg_is_415_and_the_frame_is_failed() -> None:
    client = capture_client()
    intake = needs("secondlook_api.intake")

    def undecodable(image, captured_at, state):
        raise ValueError("image must contain decodable bytes")

    client.app.state.screening = intake.SessionScreening(undecodable, intake.StubScreeningState)
    sid = start_session(client)
    fid = str(uuid4())
    r = upload(client, sid, frame_id=fid)
    assert r.status_code == 415 and error_of(r)["code"] == "INVALID_MEDIA"
    assert client.app.state.session_store.get_frame(UUID(fid)).status == "failed"


def test_closed_session_is_409_session_closed() -> None:
    client = capture_client()
    sid = start_session(client)
    stop = client.post(f"{API_PREFIX}/vision/sessions/{sid}/stop", headers=AUTH)
    assert stop.status_code == 200
    r = upload(client, sid)
    assert r.status_code == 409 and error_of(r)["code"] == "SESSION_CLOSED"


def test_too_large_frame_is_413_payload_too_large() -> None:
    client = capture_client()
    sid = start_session(client)
    r = upload(client, sid, image=JPEG[:4] + b"x" * (300 * 1024))
    assert r.status_code == 413 and error_of(r)["code"] == "PAYLOAD_TOO_LARGE"


def test_too_large_reference_photo_is_413() -> None:
    # On main today (rooms, #83): the same envelope for the other upload route.
    client = TestClient(create_app(load_settings(demo_token=TOKEN)))
    room = client.post(f"{API_PREFIX}/rooms", json={"name": "Kitchen"}, headers=AUTH).json()
    r = client.post(
        f"{API_PREFIX}/rooms/{room['room_id']}/reference-frames",
        files=[("images", ("ref.jpg", JPEG[:4] + b"x" * (300 * 1024), "image/jpeg"))],
        headers=AUTH,
    )
    assert r.status_code == 413 and error_of(r)["code"] == "PAYLOAD_TOO_LARGE"


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong-token"}, {"Authorization": "Basic x"}]
)
def test_bad_token_is_401_envelope_on_every_protected_route(headers: dict) -> None:
    client = TestClient(create_app(load_settings(demo_token=TOKEN)))
    for method, path, kwargs in [
        ("post", QUERY, {"json": {"text": "Where are my keys?", "input_mode": "typed"}}),
        ("get", f"{API_PREFIX}/rooms", {}),
        ("post", f"{API_PREFIX}/rooms", {"json": {"name": "Kitchen"}}),
    ]:
        r = getattr(client, method)(path, headers=headers, **kwargs)
        assert r.status_code == 401, (method, path)
        assert error_of(r)["code"] == "UNAUTHORIZED"
        assert r.headers["WWW-Authenticate"] == "Bearer"


def test_bad_token_is_401_on_capture_routes() -> None:
    client = capture_client()
    r = client.post(f"{API_PREFIX}/vision/sessions", json={})
    assert r.status_code == 401 and error_of(r)["code"] == "UNAUTHORIZED"
    r = upload(client, str(uuid4()), headers={"Authorization": "Bearer wrong-token"})
    assert r.status_code == 401 and error_of(r)["code"] == "UNAUTHORIZED"


# ---------------------------------------------------- §11 "Network error or 5xx on upload"
# The phone retries the same frame_id at most twice, then deletes its cache (app:
# uploadPolicy.test.ts). The backend side: a retry is always safe.


def test_retry_after_a_5xx_is_processed_and_a_retry_after_202_does_no_new_work() -> None:
    client = capture_client()
    intake = needs("secondlook_api.intake")
    calls = {"n": 0}

    def flaky(image, captured_at, state):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("screening bug")
        return ScreeningDecision(selected=True, reason="anchor", is_anchor=True)

    client.app.state.screening = intake.SessionScreening(flaky, intake.StubScreeningState)
    sid = start_session(client)
    fid = str(uuid4())
    when = datetime.now(UTC)
    first = upload(client, sid, frame_id=fid, when=when)
    assert first.status_code == 500 and error_of(first)["code"] == "INTERNAL"
    retry = upload(client, sid, frame_id=fid, when=when)
    assert retry.status_code == 202 and retry.json()["status"] == "queued"
    again = upload(client, sid, frame_id=fid, when=when)
    assert again.status_code == 202 and again.json()["status"] == "already_received"
    assert client.get(f"{API_PREFIX}/vision/status", headers=AUTH).json()["queue_depth"] == 1


# ----------------------------------------------------------------- §11 "Worker crash"
# Retry once if the bytes are still in memory, else ``failed``; never "empty".


class ScriptedVision:
    """Vision provider stand-in: each call takes the next step (an exception or "ok")."""

    def __init__(self, *steps) -> None:
        self.steps = list(steps)
        self.calls = 0

    def analyze_frame(self, image, frame_id, session_id, captured_at, refs_version):
        self.calls += 1
        step = self.steps.pop(0) if self.steps else "ok"
        if isinstance(step, BaseException):
            raise step
        return FrameAnalysis(
            frame_id=frame_id,
            session_id=session_id,
            captured_at=captured_at,
            status="failed" if step == "failed" else "completed",
            room_match_score=None,
            refs_version=refs_version,
            model="scripted",
            sightings=[],
            error="invalid JSON from the model" if step == "failed" else None,
        )

    def embed_images(self, images):
        return [[0.0] * 384 for _ in images]


def run_worker(vision: ScriptedVision, *, image: bytes | None = JPEG):
    """One claimed frame through the worker handler; returns its final status and the
    error recorded for it."""
    worker = needs("secondlook_api.worker")
    writes_mod = needs("secondlook_api.store.writes")
    sessions = needs("secondlook_api.sessions")
    store = sessions.MemorySessionStore()
    writes = writes_mod.MemoryWriteStore(store)
    session = store.create_session(datetime.now(UTC))
    fid = uuid4()
    when = datetime.now(UTC) - timedelta(seconds=5)
    store.claim_frame(
        sessions.FrameRecord(
            frame_id=fid, session_id=session.session_id, captured_at=when, status="queued"
        )
    )
    frame = QueuedFrame(
        frame_id=fid,
        session_id=session.session_id,
        captured_at=when,
        is_anchor=True,
        reason="anchor",
        image=image,
    )
    handler = worker.make_handler(vision, writes, lambda: 1)
    asyncio.run(handler(frame))
    return store.get_frame(fid).status, writes.errors.get(fid)


def test_worker_crash_is_retried_once_while_bytes_are_in_memory() -> None:
    vision = ScriptedVision(RuntimeError("worker crashed"), "ok")
    status, error = run_worker(vision)
    assert status == "completed" and vision.calls == 2 and error is None


def test_worker_crashing_twice_is_failed_never_empty() -> None:
    vision = ScriptedVision(RuntimeError("a"), RuntimeError("b"))
    status, error = run_worker(vision)
    assert status == "failed" and vision.calls == 2 and error == "RuntimeError"


def test_worker_with_no_bytes_left_is_failed_without_a_call() -> None:
    vision = ScriptedVision()
    status, error = run_worker(vision, image=None)
    assert status == "failed" and vision.calls == 0 and error


def test_expired_frame_is_marked_expired() -> None:
    worker = needs("secondlook_api.worker")
    writes_mod = needs("secondlook_api.store.writes")
    sessions = needs("secondlook_api.sessions")
    store = sessions.MemorySessionStore()
    session = store.create_session(datetime.now(UTC))
    fid = uuid4()
    store.claim_frame(
        sessions.FrameRecord(
            frame_id=fid,
            session_id=session.session_id,
            captured_at=datetime.now(UTC),
            status="queued",
        )
    )
    frame = QueuedFrame(
        frame_id=fid,
        session_id=session.session_id,
        captured_at=datetime.now(UTC),
        is_anchor=False,
        reason="changed",
        image=None,
    )
    asyncio.run(worker.make_on_expired(writes_mod.MemoryWriteStore(store))(frame))
    assert store.get_frame(fid).status == "expired"


# --------------------------------------------------------------- §11 "Invalid VLM JSON"
# ``failed`` with a logged reason, and never the image bytes.


def _invalid_json_error() -> ValidationError:
    try:
        FrameAnalysis.model_validate_json('{"frame_id": "not json')
    except ValidationError as exc:
        return exc
    raise AssertionError("expected a ValidationError")


def test_invalid_vlm_json_is_failed_with_a_reason_and_no_bytes_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = b"\xff\xd8\xff\xe0PIXELS-THAT-MUST-NOT-BE-LOGGED"
    vision = ScriptedVision(_invalid_json_error(), _invalid_json_error())
    with caplog.at_level(logging.DEBUG):
        status, error = run_worker(vision, image=secret)
    assert status == "failed" and error == "ValidationError"
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "PIXELS-THAT-MUST-NOT-BE-LOGGED" not in logged


def test_worker_reported_invalid_output_is_failed_with_its_reason() -> None:
    vision = ScriptedVision("failed")
    status, error = run_worker(vision)
    assert status == "failed" and error == "invalid JSON from the model"
    assert vision.calls == 1  # a reported failure is not retried


# ------------------------------------------------------ §11 "Parser LLM down or invalid"
# Rules parser answers; ``parser: "rules"``.


class DownLlm:
    def complete_json(self, prompt, schema, timeout_s):
        raise ConnectionError("parser worker down")


class SlowLlm:
    def complete_json(self, prompt, schema, timeout_s):
        import time

        time.sleep(1.0)
        return '{"intent": "find_item", "item": "keys"}'


class GarbageLlm:
    def complete_json(self, prompt, schema, timeout_s):
        return "this is not JSON"


@pytest.mark.parametrize("llm", [DownLlm(), SlowLlm(), GarbageLlm()], ids=["down", "slow", "bad"])
def test_parser_llm_down_slow_or_invalid_falls_back_to_rules(llm) -> None:
    out = text_parse.parse_question("Where are my keys?", KNOWN, llm=llm, timeout_s=0.2)
    assert (out.intent, out.item, out.parser) == ("find_item", "keys", "rules")


class FailingParserWorker:
    """Stands in for the deployed TextWorker: every parser submission fails."""

    def __init__(self, calls: list) -> None:
        self.calls = calls

        class _Method:
            def spawn(_self, prompt, schema):
                self.calls.append(("spawn", prompt, schema))
                raise ConnectionError("parser worker unreachable")

        self.complete_json = _Method()


def test_query_route_falls_back_to_rules_when_the_parser_worker_fails(
    monkeypatch: pytest.MonkeyPatch, modal_secrets
) -> None:
    """TEXT_PROVIDER=modal: the route submits a parser job, it fails, and the rules
    parser answers. A second question inside the cooldown (#139) answers by rules
    without submitting another job. A fake ``modal`` SDK is injected, so nothing
    touches the network."""
    from secondlook_api import providers

    calls: list = []

    class FakeCls:
        @staticmethod
        def from_name(app_name, class_name):
            calls.append(("lookup", app_name, class_name))
            return lambda: FailingParserWorker(calls)

    fake_modal = type(sys)("modal")
    fake_modal.Cls = FakeCls
    monkeypatch.setitem(sys.modules, "modal", fake_modal)
    monkeypatch.setenv("TEXT_PROVIDER", "modal")
    app = create_app(load_settings(demo_token=TOKEN))
    assert isinstance(app.state.text, providers.ModalTextClient)
    seen: list[str] = []
    real = text_parse.parse_question

    def spy(*args, **kwargs):
        out = real(*args, **kwargs)
        seen.append(out.parser)
        return out

    monkeypatch.setattr(text_parse, "parse_question", spy)
    app.state.query_stores = memory_stores(SearchResult("no_match", item="keys"))
    client = TestClient(app)
    r = client.post(QUERY, json={"text": "Where are my keys?", "input_mode": "typed"}, headers=AUTH)
    assert r.status_code == 200 and r.json()["item"] == "keys"
    assert calls[0] == ("lookup", providers.TEXT_APP, providers.TEXT_CLASS)
    spawns = [c for c in calls if c[0] == "spawn"]
    assert len(spawns) == 1 and "Where are my keys?" in spawns[0][1]  # the job was submitted
    assert seen == ["rules"]  # and its failure fell back to the rules parser

    # Well inside the 10 s cooldown: rules answer again, with no new lookup or job.
    assert providers.TEXT_UNAVAILABLE_COOLDOWN_S >= 5
    r = client.post(QUERY, json={"text": "Where are my keys?", "input_mode": "typed"}, headers=AUTH)
    assert r.status_code == 200 and r.json()["item"] == "keys"
    assert len(calls) == 2  # still one lookup and one spawn
    assert seen == ["rules", "rules"]


# ------------------------------------------------------------ question helpers


class OneAnswerSearch:
    """A search store that gives one fixed result."""

    def __init__(self, result: SearchResult) -> None:
        self.result = result

    def find_item(self, conversation_id, item, attributes):
        return self.result

    def reject_match(self, conversation_id):
        return self.result


def memory_stores(result: SearchResult):
    conversations = needs("secondlook_api.store.conversations").MemoryConversationStore()
    return lambda: contextlib.nullcontext((OneAnswerSearch(result), conversations))


def ask(app, text: str) -> dict:
    r = TestClient(app).post(QUERY, json={"text": text, "input_mode": "typed"}, headers=AUTH)
    assert r.status_code == 200, r.text
    AssistantResponse.model_validate(r.json())
    return r.json()


# --------------------------------------------------------- §11 "DB unreachable on question"
# ``outcome: storage_unavailable`` with the fixed sentence; the phone keeps the question.

STORAGE_SENTENCE = text_compose.STORAGE_UNAVAILABLE


def test_database_refusing_connections_is_storage_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*args, **kwargs):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(psycopg, "connect", refuse)
    app = create_app(
        load_settings(demo_token=TOKEN, database_url="postgresql://fake:fake@localhost:1/fake")
    )
    out = ask(app, "Where are my keys?")
    assert out["outcome"] == "storage_unavailable" and out["answer"] == STORAGE_SENTENCE
    assert out["sources"] == [] and out["item"] == "keys"


def test_database_failing_mid_search_is_storage_unavailable() -> None:
    app = create_app(load_settings(demo_token=TOKEN))

    class Broken(OneAnswerSearch):
        def find_item(self, conversation_id, item, attributes):
            raise StorageUnavailable("OperationalError")

    conversations = needs("secondlook_api.store.conversations").MemoryConversationStore()
    app.state.query_stores = lambda: contextlib.nullcontext((Broken(None), conversations))
    out = ask(app, "Where is my wallet?")
    assert out["outcome"] == "storage_unavailable" and out["answer"] == STORAGE_SENTENCE


# ---------------------------------------------------------------------- §11 "No match"


@pytest.mark.parametrize("item", ["keys", "wallet", "phone"])
def test_no_match_says_not_seen_yet(item: str) -> None:
    app = create_app(load_settings(demo_token=TOKEN))
    app.state.query_stores = memory_stores(SearchResult("no_match", item=item))
    out = ask(app, f"Where is my {item}?")
    assert out["outcome"] == "no_match" and out["sources"] == []
    assert out["answer"] == text_compose.compose_answer(
        None, "no_match", "America/Chicago", datetime.now(UTC), False, item=item
    )
    assert out["answer"].startswith("I haven't seen") and item in out["answer"]


# ------------------------------------------------------------ §11 "Recent frames pending"
# Answer from completed sightings and append "I'm still processing some recent views."


def test_pending_frames_append_still_processing() -> None:
    app = create_app(load_settings(demo_token=TOKEN))
    app.state.query_stores = memory_stores(SearchResult("no_match", item="keys"))
    app.state.frame_queue.admit(
        QueuedFrame(
            frame_id=uuid4(),
            session_id=uuid4(),
            captured_at=datetime.now(UTC),
            is_anchor=True,
            reason="anchor",
            image=JPEG,
        )
    )
    out = ask(app, "Where are my keys?")
    assert out["still_processing"] is True
    assert out["answer"].endswith("I'm still processing some recent views.")
    assert out["outcome"] == "no_match"  # the answer itself is unchanged


def test_no_pending_frames_no_suffix() -> None:
    app = create_app(load_settings(demo_token=TOKEN))
    app.state.query_stores = memory_stores(SearchResult("no_match", item="keys"))
    out = ask(app, "Where are my keys?")
    assert out["still_processing"] is False
    assert "still processing" not in out["answer"]
