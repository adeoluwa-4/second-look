"""Modal vision wiring (#58, Integration half): offline, no GPU and no Modal call.

The backend client (``providers.ModalVisionClient``) is given a fake worker in place of the
Modal lookup. The worker scaffold (``infra/modal_vision.py``) imports ``modal``, so it is read
with ``ast`` and, for the stub bodies, loaded with stand-in ``modal`` and ``infra.images``
modules: nothing here deploys, spawns or contacts Modal.
"""

import ast
import importlib.util
import json
import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from secondlook_api import providers
from secondlook_shared.config import SettingsError, load_settings
from secondlook_shared.contracts import FrameAnalysis
from secondlook_vision import mock as vision_mock

ROOT = Path(__file__).resolve().parents[2]
SCAFFOLD = ROOT / "infra" / "modal_vision.py"
NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


class ModalTimeoutError(Exception):
    """Stands in for modal.exception.TimeoutError, which is not the builtin."""


ModalTimeoutError.__name__ = "TimeoutError"


class FakeCall:
    def __init__(self, result=None, error: BaseException | None = None) -> None:
        self.result, self.error = result, error
        self.timeouts: list[float] = []
        self.cancelled = False

    def get(self, timeout: float):
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return self.result

    def cancel(self) -> None:
        self.cancelled = True


class FakeMethod:
    def __init__(self, call: FakeCall) -> None:
        self.call = call
        self.args: tuple | None = None

    def spawn(self, *args):
        self.args = args
        return self.call


class FakeWorker:
    def __init__(self, **calls: FakeCall) -> None:
        for name, call in calls.items():
            setattr(self, name, FakeMethod(call))


def _analysis_json(frame_id, session_id, image: bytes = b"mock:doorway") -> dict:
    return vision_mock.analyze_frame(image, frame_id, session_id, NOW, 3).model_dump(mode="json")


# --- client --------------------------------------------------------------------------------


def test_analyze_frame_calls_worker_and_revalidates() -> None:
    frame_id, session_id = uuid4(), uuid4()
    call = FakeCall(_analysis_json(frame_id, session_id))
    worker = FakeWorker(analyze_frame=call)
    client = providers.ModalVisionClient(timeout_s=50, worker=worker)

    out = client.analyze_frame(b"img", frame_id, session_id, NOW, 3)

    assert isinstance(out, FrameAnalysis)
    assert (out.frame_id, out.session_id, out.refs_version) == (frame_id, session_id, 3)
    assert worker.analyze_frame.args == (b"img", frame_id, session_id, NOW, 3)  # §7.4 order
    assert call.timeouts == [50] and not call.cancelled


@pytest.mark.parametrize("error", [ModalTimeoutError("slow"), TimeoutError("slow")])
def test_slow_call_is_cancelled_and_raises(error) -> None:
    # A slow GPU call fails the frame (the worker records an exception as failed) and is
    # cancelled on Modal, so it stops using the GPU and frees the backend thread.
    call = FakeCall(error=error)
    client = providers.ModalVisionClient(timeout_s=50, worker=FakeWorker(analyze_frame=call))

    with pytest.raises(providers.VisionCallTimeout, match="50 s"):
        client.analyze_frame(b"img", uuid4(), uuid4(), NOW, 1)
    assert call.cancelled
    assert issubclass(providers.VisionCallTimeout, Exception)


def test_other_worker_errors_are_cancelled_and_reraised() -> None:
    call = FakeCall(error=RuntimeError("container crashed"))
    client = providers.ModalVisionClient(timeout_s=50, worker=FakeWorker(analyze_frame=call))
    with pytest.raises(RuntimeError, match="container crashed"):
        client.analyze_frame(b"img", uuid4(), uuid4(), NOW, 1)
    assert call.cancelled


def test_cancel_failure_does_not_hide_the_error() -> None:
    call = FakeCall(error=ModalTimeoutError("slow"))

    def broken_cancel() -> None:
        raise RuntimeError("cancel failed")

    call.cancel = broken_cancel
    client = providers.ModalVisionClient(timeout_s=5, worker=FakeWorker(analyze_frame=call))
    with pytest.raises(providers.VisionCallTimeout):
        client.analyze_frame(b"img", uuid4(), uuid4(), NOW, 1)


def test_malformed_worker_output_is_rejected() -> None:
    bad = _analysis_json(uuid4(), uuid4())
    bad["status"] = "maybe"
    client = providers.ModalVisionClient(
        timeout_s=50, worker=FakeWorker(analyze_frame=FakeCall(bad))
    )
    with pytest.raises(ValidationError):
        client.analyze_frame(b"img", uuid4(), uuid4(), NOW, 1)


def test_embed_images_returns_one_vector_per_image() -> None:
    images = [b"a", b"b"]
    call = FakeCall(vision_mock.embed_images(images))
    client = providers.ModalVisionClient(timeout_s=50, worker=FakeWorker(embed_images=call))
    out = client.embed_images(images)
    assert len(out) == 2 and all(len(v) == 384 for v in out)
    assert call.timeouts == [50]


@pytest.mark.parametrize(
    "payload", [[[0.0] * 384], [[0.0] * 383, [0.0] * 384], "nope"], ids=["count", "size", "type"]
)
def test_embed_images_checks_shape(payload) -> None:
    client = providers.ModalVisionClient(
        timeout_s=50, worker=FakeWorker(embed_images=FakeCall(payload))
    )
    with pytest.raises(ValueError, match="embed_images"):
        client.embed_images([b"a", b"b"])


# --- settings ------------------------------------------------------------------------------


def test_call_timeout_defaults_below_worker_deadline() -> None:
    s = load_settings()
    assert s.vision_call_timeout_s == 50 < s.worker_timeout_s == 60


@pytest.mark.parametrize("value", ["60", "75"])
def test_call_timeout_must_be_below_worker_deadline(monkeypatch, modal_secrets, value) -> None:
    monkeypatch.setenv("VISION_CALL_TIMEOUT_S", value)
    load_settings()  # mocks: not checked
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    with pytest.raises(SettingsError, match="VISION_CALL_TIMEOUT_S"):
        load_settings()


# --- scaffold ------------------------------------------------------------------------------


def _scaffold_tree() -> ast.Module:
    return ast.parse(SCAFFOLD.read_text(encoding="utf-8"))


def _constant(tree: ast.Module, name: str):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in infra/modal_vision.py")


def _worker_class(tree: ast.Module) -> ast.ClassDef:
    name = _constant(tree, "CLASS_NAME")
    return next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)


def test_client_and_scaffold_agree_on_names() -> None:
    tree = _scaffold_tree()
    assert _constant(tree, "APP_NAME") == providers.VISION_APP
    assert _constant(tree, "CLASS_NAME") == providers.VISION_CLASS
    _worker_class(tree)


def test_worker_class_scales_to_zero_on_a_gpu() -> None:
    tree = _scaffold_tree()
    (decorator,) = [
        d
        for d in _worker_class(tree).decorator_list
        if isinstance(d, ast.Call) and ast.unparse(d.func) == "app.cls"
    ]
    kwargs = {k.arg: k.value for k in decorator.keywords}
    # 1 during the demo freeze (#154); 0 again after the demo (runbook P1).
    assert ast.literal_eval(kwargs["min_containers"]) in (0, 1)
    assert ast.literal_eval(kwargs["max_containers"]) == 1
    # Startup is bounded on its own, long enough for a 90-100 s cold start (Ade on #111).
    assert ast.unparse(kwargs["startup_timeout"]) == "STARTUP_TIMEOUT_S"
    assert _constant(tree, "STARTUP_TIMEOUT_S") >= 300
    assert ast.literal_eval(kwargs["gpu"])
    # Modal's own limit backs up the client's; it must be at least the client's default.
    assert _constant(tree, "CALL_TIMEOUT_S") >= load_settings().vision_call_timeout_s


def test_image_ships_the_infra_package() -> None:
    # The module imports infra.images at load time, so the container needs the package.
    # Without it the first deploy crash-looped with "No module named 'infra'" (#58).
    tree = _scaffold_tree()
    image_steps = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr.startswith("add_local_")
    ]
    infra = [
        node
        for node in image_steps
        if node.func.attr == "add_local_python_source"
        and [ast.literal_eval(arg) for arg in node.args] == ["infra"]
    ]
    assert infra, "infra/modal_vision.py must add_local_python_source('infra')"
    # Local files are the last image steps; the infra package comes after the local dirs.
    assert max(n.lineno for n in image_steps) == infra[0].lineno


def test_worker_methods_use_the_contract_signatures() -> None:
    methods = {
        n.name: [a.arg for a in n.args.args]
        for n in _worker_class(_scaffold_tree()).body
        if isinstance(n, ast.FunctionDef)
    }
    assert methods["analyze_frame"] == [
        "self",
        "image",
        "frame_id",
        "session_id",
        "captured_at",
        "refs_version",
    ]
    assert methods["embed_images"] == ["self", "images"]


@pytest.fixture
def scaffold(monkeypatch: pytest.MonkeyPatch):
    """infra/modal_vision.py loaded with stand-ins for ``modal`` and ``infra.images``."""

    class FakeImage:
        def __getattr__(self, _name):
            return lambda *a, **k: self

    passthrough = lambda *a, **k: lambda obj: obj
    fake_modal = types.ModuleType("modal")
    fake_modal.App = lambda *a, **k: types.SimpleNamespace(cls=passthrough)
    fake_modal.method = passthrough
    fake_modal.enter = passthrough
    fake_modal.Secret = types.SimpleNamespace(from_name=lambda *a, **k: object())
    fake_images = types.ModuleType("infra.images")
    fake_images.MODELS_DIR, fake_images.gpu_image, fake_images.model_volume = (
        "/models",
        FakeImage(),
        object(),
    )
    monkeypatch.setitem(sys.modules, "modal", fake_modal)
    monkeypatch.setitem(sys.modules, "infra", types.ModuleType("infra"))
    monkeypatch.setitem(sys.modules, "infra.images", fake_images)

    # load() builds the real pipeline; its models (torch, vLLM) are replaced with the mock
    # embedder and a fixed Qwen reply, and the Postgres reference read with a settable version.
    class FakeEmbedder:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def embed_images(self, images):
            return vision_mock.embed_images(list(images))

    class FakeQwen:
        def complete_json(self, image, prompt, schema) -> str:
            sighting = {"item": "keys", "detail": None, "location": "on the counter"}
            return json.dumps({"sightings": [sighting]})

    monkeypatch.setattr("secondlook_vision.rooms.DinoV2Embedder", FakeEmbedder)
    monkeypatch.setattr("secondlook_vision.qwen_client.QwenClient", FakeQwen)
    # load() sets up container logging (#172); record the call instead of changing the
    # test session's logging.
    logging_setups: list[tuple] = []
    monkeypatch.setattr(
        "secondlook_vision.logs.configure_logging", lambda *a: logging_setups.append(a)
    )
    refs = types.SimpleNamespace(version=4)
    monkeypatch.setattr(
        "secondlook_vision.references.PostgresReferenceSource",
        lambda dsn: lambda: (refs.version, {}),
    )

    spec = importlib.util.spec_from_file_location("modal_vision_under_test", SCAFFOLD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    worker = getattr(module, module.CLASS_NAME)()
    worker.load()
    worker.fake_refs = refs
    worker.logging_setups = logging_setups
    return worker


@pytest.mark.parametrize("image", [b"mock:doorway", b"mock:failed", b"real jpeg bytes"])
def test_stub_returns_a_contract_valid_analysis(scaffold, image) -> None:
    frame_id, session_id = uuid4(), uuid4()
    out = FrameAnalysis.model_validate(scaffold.analyze_frame(image, frame_id, session_id, NOW, 4))
    assert (out.frame_id, out.session_id, out.captured_at, out.refs_version) == (
        frame_id,
        session_id,
        NOW,
        4,
    )


def test_load_sets_up_container_logging_once(scaffold) -> None:
    assert scaffold.logging_setups == [()]


def test_stub_never_rolls_back_refs_version(scaffold) -> None:
    scaffold.fake_refs.version = 5
    scaffold.analyze_frame(b"x", uuid4(), uuid4(), NOW, 5)
    scaffold.fake_refs.version = 2
    out = scaffold.analyze_frame(b"x", uuid4(), uuid4(), NOW, 2)
    assert out["refs_version"] == 5
    assert scaffold.pipeline.refs_version == 5


def test_stub_embeds_384_floats_per_image(scaffold) -> None:
    out = scaffold.embed_images([b"a", b"b", b"c"])
    assert len(out) == 3 and all(len(v) == 384 for v in out)


def test_client_round_trip_through_the_stub(scaffold) -> None:
    # Client -> stub worker -> client, as on Modal but in-process: the JSON-shaped
    # result the worker returns comes back as a validated FrameAnalysis.
    class InProcess:
        def __init__(self, fn) -> None:
            self.fn = fn

        def spawn(self, *args):
            return FakeCall(self.fn(*args))

    worker = types.SimpleNamespace(
        analyze_frame=InProcess(scaffold.analyze_frame),
        embed_images=InProcess(scaffold.embed_images),
    )
    client = providers.ModalVisionClient(timeout_s=50, worker=worker)
    frame_id, session_id = uuid4(), uuid4()
    out = client.analyze_frame(b"mock:multiple_items", frame_id, session_id, NOW, 1)
    assert out.frame_id == frame_id and out.sightings
    assert len(client.embed_images([b"a"])[0]) == 384


# --- retry budget (Ade on #111, Important 1) -----------------------------------------------


def test_timeout_is_not_retriable_other_errors_are() -> None:
    assert not providers.is_retriable(providers.VisionCallTimeout("slow"))
    assert not providers.is_retriable(TimeoutError("slow"))
    assert providers.is_retriable(RuntimeError("container crashed"))
    assert providers.is_retriable(ValidationError.from_exception_data("FrameAnalysis", []))


def test_a_retry_loop_that_checks_is_retriable_stays_inside_the_deadline() -> None:
    # Scaled by 1/100 like Ade's reproduction: call timeout 0.5 s, worker deadline 0.6 s,
    # two attempts as in #102's worker. The never-answering worker is spawned once, and
    # the client returns (and cancels) before the deadline, so no call outlives its slot.
    # Fake clock (Ali on #159): ``get`` advances it by the timeout instead of sleeping,
    # while the real client still translates the Modal timeout and cancels once.
    clock = [0.0]
    spawned: list[float] = []
    cancelled: list[float] = []
    errors: list[BaseException] = []

    class Hanging:
        def spawn(self, *args):
            spawned.append(clock[0])
            return self

        def get(self, timeout):
            clock[0] += timeout
            raise ModalTimeoutError("slow")

        def cancel(self):
            cancelled.append(clock[0])

    client = providers.ModalVisionClient(
        timeout_s=0.5, worker=types.SimpleNamespace(analyze_frame=Hanging())
    )
    for _attempt in range(2):
        try:
            client.analyze_frame(b"img", uuid4(), uuid4(), NOW, 1)
        except Exception as exc:  # noqa: BLE001 - the retry loop sees any worker error
            errors.append(exc)
            if not providers.is_retriable(exc):
                break
    assert [type(e) for e in errors] == [providers.VisionCallTimeout]
    assert spawned == [0.0] and cancelled == [0.5]
    assert cancelled[0] < 0.6


# --- retry deadline budget (Yosief on #111) -------------------------------------------------


def test_retry_fits_only_with_a_full_call_and_cancel_left() -> None:
    # Defaults: 60 s deadline, 50 s call, 5 s cancel margin -> retry only within 5 s.
    assert providers.retry_fits(0.0, 60.0, 50.0)
    assert providers.retry_fits(5.0, 60.0, 50.0)
    assert not providers.retry_fits(5.1, 60.0, 50.0)
    assert not providers.retry_fits(19.0, 60.0, 50.0)
    assert not providers.may_retry(RuntimeError("late"), 19.0, 60.0, 50.0)
    assert providers.may_retry(RuntimeError("early"), 1.0, 60.0, 50.0)
    assert not providers.may_retry(providers.VisionCallTimeout("slow"), 0.0, 60.0, 50.0)


def _retry_loop(fail_after_s: float, call_timeout_s: float, deadline_s: float, margin_s: float):
    """Two attempts as in #102's handler, gated by may_retry. Each call fails with a
    non-timeout RuntimeError after ``fail_after_s`` on a **fake clock**: ``get`` advances
    the clock instead of sleeping, so the result never depends on machine load (the
    wall-clock version flaked on a loaded runner). Returns spawn and cancel times."""
    clock = [0.0]
    spawned: list[float] = []
    cancelled: list[float] = []

    class Failing:
        def spawn(self, *args):
            spawned.append(clock[0])
            return self

        def get(self, timeout):
            clock[0] += min(fail_after_s, timeout)
            raise RuntimeError("container crashed")

        def cancel(self):
            cancelled.append(clock[0])

    client = providers.ModalVisionClient(
        timeout_s=call_timeout_s, worker=types.SimpleNamespace(analyze_frame=Failing())
    )
    for _attempt in range(2):
        try:
            client.analyze_frame(b"img", uuid4(), uuid4(), NOW, 1)
        except Exception as exc:  # noqa: BLE001 - the retry loop sees any worker error
            if not providers.may_retry(exc, clock[0], deadline_s, call_timeout_s, margin_s):
                break
    return spawned, cancelled


def test_late_non_timeout_failure_does_not_start_a_retry() -> None:
    # Yosief's scenario, scaled: attempt 1 raises RuntimeError at 0.19 s, deadline 0.24 s.
    # No second call starts, so nothing outlives the queue slot.
    spawned, cancelled = _retry_loop(0.19, call_timeout_s=0.2, deadline_s=0.24, margin_s=0.02)
    assert spawned == [0.0] and cancelled == [0.19]


def test_early_failure_still_gets_its_retry_inside_the_deadline() -> None:
    # Attempt 1 fails at 0.01 s: 0.49 s left covers 0.1 s + 0.05 s, so one retry starts,
    # and it is cancelled at 0.02 s, well inside the 0.5 s deadline.
    spawned, cancelled = _retry_loop(0.01, call_timeout_s=0.1, deadline_s=0.5, margin_s=0.05)
    assert spawned == [0.0, 0.01] and cancelled == [0.01, 0.02]
    assert cancelled[-1] < 0.5


def test_retry_boundary_on_the_fake_clock() -> None:
    # Binary-exact values: exactly call + margin left (0.75 s) retries; any less does not.
    spawned, _ = _retry_loop(0.25, call_timeout_s=0.5, deadline_s=1.0, margin_s=0.25)
    assert len(spawned) == 2
    spawned, _ = _retry_loop(0.375, call_timeout_s=0.5, deadline_s=1.0, margin_s=0.25)
    assert len(spawned) == 1
