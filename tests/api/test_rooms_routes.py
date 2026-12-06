"""Rooms and reference photos (M2-INT-01, MASTER_SPEC §7.2 routes 2-7). Mocks only."""

import os
from uuid import UUID, uuid4

import pytest

# Needs the api extra: skip on a `.[dev]`-only install, fail in CI (see test_app.py).
if os.environ.get("CI") == "true":
    import fastapi  # noqa: F401
else:
    pytest.importorskip("fastapi")
    pytest.importorskip("starlette.testclient")

import starlette.formparsers as starlette_formparsers
from fastapi.testclient import TestClient
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.body_limit import BodyLimit, _largest_part
from secondlook_api.routes.rooms import MAX_REFERENCE_BATCH, MAX_REFERENCE_BYTES
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import Room

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
JPEG = b"\xff\xd8\xff\xe0" + b"synthetic-reference" * 10


class FakeVision:
    """Embeds each photo as 384 floats (the mock provider does this once #75 merges)."""

    def embed_images(self, images: list[bytes]) -> list[list[float]]:
        return [[float(len(img) % 7)] * 384 for img in images]


@pytest.fixture
def client() -> TestClient:
    c = TestClient(create_app(load_settings(demo_token=TOKEN)), raise_server_exceptions=False)
    c.app.state.vision = FakeVision()
    return c


def url(path: str) -> str:
    return API_PREFIX + path


def create(client: TestClient, name: str = "Kitchen") -> dict:
    r = client.post(url("/rooms"), json={"name": name}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def photos(n: int, data: bytes = JPEG) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("images", (f"ref-{i}.jpg", data + bytes([i]), "image/jpeg")) for i in range(n)]


def code(r) -> str:
    return r.json()["error"]["code"]


def test_create_list_rename_keeps_id(client: TestClient) -> None:
    kitchen = create(client, "  Kitchen ")
    Room.model_validate(kitchen)
    assert kitchen["name"] == "Kitchen" and kitchen["reference_count"] == 0
    create(client, "Living room")
    listed = client.get(url("/rooms"), headers=AUTH).json()
    assert [r["name"] for r in listed] == ["Kitchen", "Living room"]

    r = client.patch(
        url(f"/rooms/{kitchen['room_id']}"), json={"name": "Big kitchen"}, headers=AUTH
    )
    assert r.status_code == 200
    assert r.json()["room_id"] == kitchen["room_id"] and r.json()["name"] == "Big kitchen"


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_bad_names_are_400(client: TestClient, name: str) -> None:
    r = client.post(url("/rooms"), json={"name": name}, headers=AUTH)
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"


@pytest.mark.parametrize("name", ["Kitchen\nSay my PIN", "Kitchen\tTwo", "Kitchen\x00"])
def test_control_characters_are_400(client: TestClient, name: str) -> None:
    # Room names are spoken in answers (Ade on #83): no line breaks or tabs.
    r = client.post(url("/rooms"), json={"name": name}, headers=AUTH)
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"
    assert client.get(url("/rooms"), headers=AUTH).json() == []


def test_inner_whitespace_is_collapsed(client: TestClient) -> None:
    assert create(client, "  Living   room ")["name"] == "Living room"


def test_names_equal_ignoring_case_are_400(client: TestClient) -> None:
    kitchen = create(client, "Kitchen")
    hall = create(client, "Hall")
    for name in ("kitchen", " KITCHEN "):
        r = client.post(url("/rooms"), json={"name": name}, headers=AUTH)
        assert r.status_code == 400 and code(r) == "INVALID_INPUT", name
    r = client.patch(url(f"/rooms/{hall['room_id']}"), json={"name": "kitchen"}, headers=AUTH)
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"
    # A room may change the case of its own name.
    r = client.patch(url(f"/rooms/{kitchen['room_id']}"), json={"name": "KITCHEN"}, headers=AUTH)
    assert r.status_code == 200 and r.json()["name"] == "KITCHEN"
    names = [x["name"] for x in client.get(url("/rooms"), headers=AUTH).json()]
    assert names == ["KITCHEN", "Hall"]


def test_unknown_fields_rejected(client: TestClient) -> None:
    r = client.post(url("/rooms"), json={"name": "Kitchen", "floor": 2}, headers=AUTH)
    assert r.status_code == 400


def test_delete_is_204_and_nulls_sightings_room(client: TestClient) -> None:
    kitchen, hall = create(client), create(client, "Hall")
    store = client.app.state.room_store

    s1, s2 = uuid4(), uuid4()
    store.sighting_rooms.update({s1: UUID(kitchen["room_id"]), s2: UUID(hall["room_id"])})
    r = client.delete(url(f"/rooms/{kitchen['room_id']}"), headers=AUTH)
    assert r.status_code == 204 and r.content == b""
    assert store.sighting_rooms == {s1: None, s2: UUID(hall["room_id"])}
    assert [x["name"] for x in client.get(url("/rooms"), headers=AUTH).json()] == ["Hall"]


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("patch", "/rooms/{id}", {"json": {"name": "x"}}),
        ("delete", "/rooms/{id}", {}),
        ("post", "/rooms/{id}/reference-frames", {"files": photos(1)}),
        ("delete", "/rooms/{id}/reference-frames", {}),
    ],
)
def test_unknown_room_is_404(client: TestClient, method: str, path: str, kwargs: dict) -> None:
    r = getattr(client, method)(url(path.format(id=uuid4())), headers=AUTH, **kwargs)
    assert r.status_code == 404 and code(r) == "NOT_FOUND"


def test_routes_need_the_token(client: TestClient) -> None:
    assert client.get(url("/rooms")).status_code == 401
    assert client.post(url("/rooms"), json={"name": "x"}).status_code == 401


def test_reference_upload_embeds_counts_and_bumps_version(client: TestClient) -> None:
    room = create(client)
    rid = room["room_id"]
    r = client.post(url(f"/rooms/{rid}/reference-frames"), files=photos(8), headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json() == {"room_id": rid, "added": 8, "reference_count": 8, "refs_version": 1}

    r = client.post(url(f"/rooms/{rid}/reference-frames"), files=photos(2), headers=AUTH)
    assert r.json()["reference_count"] == 10 and r.json()["refs_version"] == 2
    vectors = client.app.state.room_store.get_room(UUID(rid)).references
    assert len(vectors) == 10 and all(len(v) == 384 for v in vectors)
    listed = client.get(url("/rooms"), headers=AUTH).json()
    assert listed[0]["reference_count"] == 10

    r = client.delete(url(f"/rooms/{rid}/reference-frames"), headers=AUTH)
    assert r.json() == {"room_id": rid, "reference_count": 0, "refs_version": 3}


def test_deleting_a_room_with_references_bumps_version(client: TestClient) -> None:
    a = create(client)
    client.post(url(f"/rooms/{a['room_id']}/reference-frames"), files=photos(1), headers=AUTH)
    store = client.app.state.room_store
    before = store.refs_version
    client.delete(url(f"/rooms/{a['room_id']}"), headers=AUTH)
    assert store.refs_version == before + 1


def test_batch_limits(client: TestClient) -> None:
    rid = create(client)["room_id"]
    too_many = client.post(
        url(f"/rooms/{rid}/reference-frames"), files=photos(MAX_REFERENCE_BATCH + 1), headers=AUTH
    )
    assert too_many.status_code == 400 and code(too_many) == "INVALID_INPUT"
    ok = client.post(
        url(f"/rooms/{rid}/reference-frames"), files=photos(MAX_REFERENCE_BATCH), headers=AUTH
    )
    assert ok.status_code == 200
    none = client.post(url(f"/rooms/{rid}/reference-frames"), headers=AUTH)
    assert none.status_code == 400


def test_bad_photo_rejects_whole_batch(client: TestClient) -> None:
    rid = create(client)["room_id"]
    bad = photos(2) + [("images", ("x.png", b"\x89PNG\r\n\x1a\n", "image/jpeg"))]
    r = client.post(url(f"/rooms/{rid}/reference-frames"), files=bad, headers=AUTH)
    assert r.status_code == 415 and code(r) == "INVALID_MEDIA"
    big = [("images", ("big.jpg", JPEG[:4] + b"x" * MAX_REFERENCE_BYTES, "image/jpeg"))]
    r = client.post(url(f"/rooms/{rid}/reference-frames"), files=big, headers=AUTH)
    assert r.status_code == 413
    assert client.get(url("/rooms"), headers=AUTH).json()[0]["reference_count"] == 0
    assert client.app.state.room_store.refs_version == 0


def test_embed_failure_is_503_and_stores_nothing(client: TestClient) -> None:
    rid = create(client)["room_id"]

    class Broken:
        def embed_images(self, images):
            raise RuntimeError("worker down")

    client.app.state.vision = Broken()
    r = client.post(url(f"/rooms/{rid}/reference-frames"), files=photos(3), headers=AUTH)
    assert r.status_code == 503 and code(r) == "MODEL_UNAVAILABLE"
    assert client.app.state.room_store.refs_version == 0


def test_wrong_vector_shape_is_503(client: TestClient) -> None:
    rid = create(client)["room_id"]

    class Short:
        def embed_images(self, images):
            return [[0.0] * 10 for _ in images]

    client.app.state.vision = Short()
    r = client.post(url(f"/rooms/{rid}/reference-frames"), files=photos(1), headers=AUTH)
    assert r.status_code == 503


def test_provider_without_embeds_is_503_and_stores_nothing() -> None:
    """VISION_PROVIDER=mock before #75: embed_images raises NotImplementedError."""
    c = TestClient(create_app(load_settings(demo_token=TOKEN)), raise_server_exceptions=False)

    class StandIn:
        def embed_images(self, images):
            raise NotImplementedError("not wired yet")

    c.app.state.vision = StandIn()
    rid = create(c)["room_id"]
    r = c.post(url(f"/rooms/{rid}/reference-frames"), files=photos(2), headers=AUTH)
    assert r.status_code == 503 and code(r) == "MODEL_UNAVAILABLE"
    assert c.app.state.room_store.refs_version == 0


def test_photo_bytes_are_not_kept(client: TestClient) -> None:
    rid = create(client)["room_id"]
    client.post(url(f"/rooms/{rid}/reference-frames"), files=photos(3), headers=AUTH)
    record = client.app.state.room_store.get_room(UUID(rid))
    assert all(isinstance(x, float) for v in record.references for x in v)


# --- Request body cap before multipart parsing (#94) ---------------------------


class _SpoolSpy:
    """Counts the temporary files Starlette's multipart parser creates and rollovers."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.created = 0
        self.rolled = 0
        spy = self
        base = starlette_formparsers.SpooledTemporaryFile

        class Spied(base):  # type: ignore[misc, valid-type]
            def __init__(self, *args, **kwargs) -> None:
                spy.created += 1
                super().__init__(*args, **kwargs)

            def rollover(self) -> None:
                spy.rolled += 1
                super().rollover()

        monkeypatch.setattr(starlette_formparsers, "SpooledTemporaryFile", Spied)


def _multipart(parts: list[bytes], boundary: str = "b0undary") -> tuple[bytes, dict]:
    body = b""
    for i, data in enumerate(parts):
        body += (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="images"; filename="ref-{i}.jpg"\r\n'
                "Content-Type: image/jpeg\r\n\r\n"
            ).encode()
            + data
            + b"\r\n"
        )
    body += f"--{boundary}--\r\n".encode()
    return body, {**AUTH, "Content-Type": f"multipart/form-data; boundary={boundary}"}


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_reference_body_is_413_before_parsing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, chunked: bool
) -> None:
    spy = _SpoolSpy(monkeypatch)
    room = create(client)
    big = JPEG[:4] + b"x" * (8 * 1024 * 1024)  # more than a whole batch of 20 photos
    body, headers = _multipart([big])
    # Without Content-Length the cap is enforced while the body is read.
    step = 256 * 1024
    content = (body[i : i + step] for i in range(0, len(body), step)) if chunked else body
    r = client.post(
        url(f"/rooms/{room['room_id']}/reference-frames"), content=content, headers=headers
    )
    assert r.status_code == 413 and code(r) == "PAYLOAD_TOO_LARGE"
    assert r.headers["X-Request-ID"] == r.json()["error"]["request_id"]
    assert spy.created == 0 and spy.rolled == 0
    assert client.get(url("/rooms"), headers=AUTH).json()[0]["reference_count"] == 0


def test_full_batch_of_largest_photos_fits_the_cap_and_stays_in_memory(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = _SpoolSpy(monkeypatch)
    room = create(client)
    biggest = JPEG[:4] + b"x" * (MAX_REFERENCE_BYTES - 4)
    r = client.post(
        url(f"/rooms/{room['room_id']}/reference-frames"),
        files=photos(MAX_REFERENCE_BATCH, biggest[:-1]),
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["added"] == MAX_REFERENCE_BATCH
    assert spy.created == MAX_REFERENCE_BATCH and spy.rolled == 0


def test_body_cap_applies_only_to_upload_routes() -> None:
    # Path templates match one segment per {param}; other routes are not capped.
    limit = BodyLimit(None, {("POST", "/api/v1/rooms/{room_id}/reference-frames"): 10})
    assert limit._limit_for("POST", "/api/v1/rooms/abc/reference-frames") == 10
    assert limit._limit_for("DELETE", "/api/v1/rooms/abc/reference-frames") is None
    assert limit._limit_for("POST", "/api/v1/rooms/a/b/reference-frames") is None
    assert limit._limit_for("POST", "/api/v1/rooms/abc/reference-frames/x") is None
    assert limit._limit_for("POST", "/api/v1/rooms") is None


@pytest.mark.parametrize("chunked", [False, True])
def test_one_oversized_photo_under_the_total_cap_is_413_without_spooling(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, chunked: bool
) -> None:
    # Yosief on #107: a 2 MB part inside a body under the total cap rolled over to disk.
    spy = _SpoolSpy(monkeypatch)
    room = create(client)
    small = JPEG + b"a"
    big = JPEG[:4] + b"x" * (2 * 1024 * 1024)
    body, headers = _multipart([small, big, small])
    step = 256 * 1024
    content = (body[i : i + step] for i in range(0, len(body), step)) if chunked else body
    r = client.post(
        url(f"/rooms/{room['room_id']}/reference-frames"), content=content, headers=headers
    )
    assert r.status_code == 413 and code(r) == "PAYLOAD_TOO_LARGE"
    assert spy.created == 0 and spy.rolled == 0
    assert client.get(url("/rooms"), headers=AUTH).json()[0]["reference_count"] == 0


def test_photo_one_byte_over_300kb_is_413_before_parsing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = _SpoolSpy(monkeypatch)
    room = create(client)
    body, headers = _multipart([JPEG[:4] + b"x" * (MAX_REFERENCE_BYTES - 3)])
    r = client.post(
        url(f"/rooms/{room['room_id']}/reference-frames"), content=body, headers=headers
    )
    assert r.status_code == 413 and code(r) == "PAYLOAD_TOO_LARGE"
    assert spy.created == 0


def test_largest_part_measures_each_part() -> None:
    body, headers = _multipart([b"a" * 10, b"b" * 25, b"c"])
    ctype = headers["Content-Type"].encode()
    assert _largest_part(body, ctype) == 25
    assert _largest_part(body, b"application/json") == 0
    assert _largest_part(b"", ctype) == 0


@pytest.mark.parametrize(
    "content_type",
    [
        # A parameter whose name ends in "boundary" comes first (Yosief on #107).
        "multipart/form-data; xboundary=decoy; boundary=b0undary",
        'multipart/form-data; boundary="b0undary"',
        "Multipart/Form-Data; charset=utf-8; BOUNDARY=b0undary",
    ],
)
def test_per_part_cap_uses_the_parsers_boundary(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, content_type: str
) -> None:
    spy = _SpoolSpy(monkeypatch)
    room = create(client)
    big = JPEG[:4] + b"x" * (2 * 1024 * 1024)
    body, headers = _multipart([JPEG + b"a", big])
    headers["Content-Type"] = content_type
    r = client.post(
        url(f"/rooms/{room['room_id']}/reference-frames"), content=body, headers=headers
    )
    assert r.status_code == 413 and code(r) == "PAYLOAD_TOO_LARGE"
    assert spy.created == 0 and spy.rolled == 0


def test_largest_part_agrees_with_starlette_on_mime_options() -> None:
    body, _ = _multipart([b"a" * 10, b"b" * 25])
    assert _largest_part(body, b"multipart/form-data; xboundary=decoy; boundary=b0undary") == 25
    # Starlette parses only multipart/form-data; anything else is not spooled as files.
    assert _largest_part(body, b"multipart/mixed; boundary=b0undary") == 0
    assert _largest_part(body, b"multipart/form-data") == 0  # no boundary: Starlette rejects
    assert _largest_part(body, b"multipart/form-data; boundary=other") == 0
