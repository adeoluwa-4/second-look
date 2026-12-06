"""M3-ALL-01 typed recall E2E (checkpoint C3), in-process.

Runs the scripted conversations in ``fixtures/e2e/typed_recall.json`` through the real
``/assistant/query`` route (auth, orchestration, the rules parser and the composer of the
mock Text provider) over the seed data of ``scripts/seed.py``. Only storage is replaced:
an in-memory search store that uses search.py's own ``rank``, ``next_offer`` and
``item_forms``, so ordering and continuation are the real ones (the SQL is covered by
tests/api/test_search.py). No database, GPU or network: runs in CI.

The matching code is the one ``scripts/smoke_deployed.py --script`` uses against the
deployed stack, so both runs check the same expectations. Here the time phrase is checked
exactly, because the seed times are known.
"""

import contextlib
import importlib.util
import json
import re
import sys
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("fastapi")  # the api extra; CI installs it

from fastapi.testclient import TestClient
from secondlook_api.app import create_app
from secondlook_api.store.conversations import MemoryConversationStore
from secondlook_api.store.search import (
    Candidate,
    SearchResult,
    item_forms,
    next_offer,
    rank,
)
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import AssistantResponse, SightingView
from secondlook_text import compose

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))  # seed.py imports its sibling db_migrate
import seed

_spec = importlib.util.spec_from_file_location("smoke_deployed", SCRIPTS / "smoke_deployed.py")
smoke = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smoke)

TOKEN = "fake-demo-token-for-tests"
FIXTURES = files("secondlook_shared").joinpath("fixtures")
SCRIPT = json.loads(FIXTURES.joinpath("e2e", "typed_recall.json").read_text(encoding="utf-8"))
GOLDENS = {
    c["id"]: c
    for c in json.loads(FIXTURES.joinpath("text", "answers.json").read_text(encoding="utf-8"))[
        "cases"
    ]
}
CONVERSATIONS = SCRIPT["conversations"]


class SeededSearchStore:
    """The SearchStore contract (§7.7, store/search.py) over the seed sightings in memory."""

    def __init__(self, candidates: list[Candidate]) -> None:
        self.candidates = candidates
        self.active: dict[UUID, dict] = {}

    def find_item(self, conversation_id, item, attributes):
        forms = set(item_forms(item))
        ranked = rank([c for c in self.candidates if c.view.item in forms], attributes)
        views = {c.view.sighting_id: c.view for c in ranked}
        order = [c.view.sighting_id for c in ranked]
        offer = next_offer(order, [], views)
        self.active[conversation_id] = {
            "item": item,
            "order": order,
            "offered": [offer.sighting_id] if offer.sighting_id else [],
            "views": views,
        }
        if offer.sighting_id is None:
            return SearchResult("no_match", item=item)
        return SearchResult("answered", views[offer.sighting_id], offer.has_more, None, item)

    def reject_match(self, conversation_id):
        search = self.active.get(conversation_id)
        if search is None or not search["order"]:  # no search, or nothing was offered
            return SearchResult("needs_item")
        offer = next_offer(search["order"], search["offered"], search["views"])
        if offer.sighting_id is None:
            return SearchResult("exhausted", item=search["item"])
        search["offered"].append(offer.sighting_id)
        view = search["views"][offer.sighting_id]
        return SearchResult("answered", view, offer.has_more, None, search["item"])


def seed_candidates(plan: seed.SeedPlan) -> list[Candidate]:
    rooms = {r.room_id: r.name for r in plan.rooms}
    return [
        Candidate(
            SightingView(
                sighting_id=s.sighting_id,
                item=s.item,
                detail=s.detail,
                room_name=rooms.get(s.room_id),
                room_tentative=s.room_tentative,
                location=s.location,
                first_seen_at=s.first_seen_at,
                seen_at=s.last_seen_at,
            ),
            s.attributes,
        )
        for s in plan.sightings
    ]


def time_phrase(seen: datetime, now: datetime, tz: str) -> str:
    """The expected time phrase, written out here rather than taken from the composer.
    Seed sightings are at most an hour old, so only today and yesterday occur."""
    zone = ZoneInfo(tz)
    local = seen.astimezone(zone)
    clock = f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"
    days = (now.astimezone(zone).date() - local.date()).days
    assert days in (0, 1), "seed times are within the last hour"
    return f"at {clock}" if days == 0 else f"yesterday at {clock}"


class Stack:
    """The app with the seeded stores, plus a Transport for smoke_deployed's runner."""

    def __init__(self) -> None:
        self.settings = load_settings(demo_token=TOKEN)
        self.app = create_app(self.settings)
        self.now = datetime.now(UTC)
        self.plan = seed.build_plan(self.now)
        search, conversations = (
            SeededSearchStore(seed_candidates(self.plan)),
            MemoryConversationStore(),
        )
        self.app.state.query_stores = lambda: contextlib.nullcontext((search, conversations))
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.responses: list[dict] = []
        keys = {seed.seed_id(f"sighting/{d[0]}"): d[0] for d in seed.DEMO}
        self.when_for = {
            keys[s.sighting_id]: time_phrase(s.last_seen_at, self.now, self.settings.household_tz)
            for s in self.plan.sightings
        }

    def send(self, method, url, headers, body):
        path = url.removeprefix("http://testserver")
        r = self.client.request(method, path, headers=headers, content=body)
        if r.status_code == 200 and path == smoke.QUERY_PATH:
            self.responses.append(r.json())
        return r.status_code, r.content


@pytest.fixture
def stack() -> Stack:
    return Stack()


@pytest.mark.parametrize("conversation", CONVERSATIONS, ids=[c["id"] for c in CONVERSATIONS])
def test_scripted_conversation(stack: Stack, conversation: dict) -> None:
    ok, lines = smoke.run_script(
        "http://testserver", stack.send, TOKEN, [conversation], stack.when_for
    )
    assert ok, lines
    assert lines == [f"PASS script {conversation['id']}: {len(conversation['steps'])} step(s)"]
    for response in stack.responses:
        AssistantResponse.model_validate(response)  # every answer is a valid contract body
        assert response["input_mode"] == "typed"
        assert response["still_processing"] is False


def test_whole_script_in_one_run(stack: Stack) -> None:
    ok, lines = smoke.run_script("http://testserver", stack.send, TOKEN, CONVERSATIONS)
    assert ok, lines
    assert len(lines) == len(CONVERSATIONS)


def test_script_covers_the_c3_cases() -> None:
    outcomes = {s["outcome"] for c in CONVERSATIONS for s in c["steps"]}
    assert outcomes == {"answered", "no_match", "needs_clarification", "unsupported"}
    said = [s["say"] for c in CONVERSATIONS for s in c["steps"]]
    assert "Where are my keys?" in said
    remote = next(c for c in CONVERSATIONS if c["id"] == "remote-reject-twice")
    assert [s["say"] for s in remote["steps"]][1:] == ["Those aren't mine"] * 2
    assert remote["steps"][-1]["answer"] == compose.NO_MORE_MATCHES


def test_every_seed_key_and_golden_exists() -> None:
    demo_keys = {d[0] for d in seed.DEMO}
    for conv in CONVERSATIONS:
        for step in conv["steps"]:
            assert step.get("sighting", "keys") in demo_keys, step
            golden = GOLDENS[step["golden"]]  # KeyError: unknown golden id
            assert golden["outcome"] == step["outcome"], step["golden"]
            if "{when}" in step["answer"]:
                continue  # answered wording: same shape as the golden, different sighting
            # Fixed sentences: the golden's wording with only the item name swapped.
            expected = re.escape(golden["expected"])
            if golden.get("item"):
                expected = expected.replace(re.escape(golden["item"]), r"[a-z]+")
            assert re.fullmatch(expected, step["answer"]), (step["golden"], step["answer"])


def test_runner_rejects_a_wrong_expectation(stack: Stack) -> None:
    """The runner fails on a wrong sentence, time, source and outcome (no silent pass)."""
    base = next(c for c in CONVERSATIONS if c["id"] == "remote-reject-twice")
    first = base["steps"][0]
    variants = {
        "sentence": {**first, "answer": first["answer"].replace("couch", "chair")},
        "source": {**first, "sighting": "remote-silver"},
        "outcome": {**first, "outcome": "no_match"},
        "has_more": {**first, "has_more_matches": False},
    }
    for name, step in variants.items():
        ok, lines = smoke.run_script(
            "http://testserver",
            stack.send,
            TOKEN,
            [{"id": name, "steps": [step]}],
            stack.when_for,
        )
        assert not ok, name
        assert lines[0].startswith(f"FAIL script {name}: step 1"), lines

    wrong_time = {
        k: "at 1:23 AM" if v != "at 1:23 AM" else "at 1:24 AM" for k, v in stack.when_for.items()
    }
    ok, lines = smoke.run_script("http://testserver", stack.send, TOKEN, [base], wrong_time)
    assert not ok and "answer" in lines[0]


def test_bad_token_fails_every_conversation(stack: Stack) -> None:
    ok, lines = smoke.run_script("http://testserver", stack.send, "wrong", CONVERSATIONS[:2])
    assert not ok
    assert all("HTTP 401 (UNAUTHORIZED)" in line for line in lines)


def _ask(stack: Stack, text: str, conversation_id: str | None = None) -> dict:
    body = {"text": text, "input_mode": "typed"}
    if conversation_id:
        body["conversation_id"] = conversation_id
    r = stack.client.post(smoke.QUERY_PATH, json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_new_item_with_other_ones_does_not_advance_the_old_search(stack: Stack) -> None:
    """#177 follow-up: naming another item is a new question, not a rejection."""
    first = _ask(stack, "Where is the remote?")
    assert first["outcome"] == "answered" and first["has_more_matches"] is True
    second = _ask(
        stack, "Where are my glasses? Not the other ones, the red ones.", first["conversation_id"]
    )
    assert "glasses" in second["answer"], second["answer"]


def test_confirming_a_match_does_not_move_on(stack: Stack) -> None:
    """#177 follow-up: "I don't need another one" must not replace the user's match."""
    first = _ask(stack, "Where is the remote?")
    second = _ask(stack, "Yes, that's mine, I don't need another one.", first["conversation_id"])
    assert second["outcome"] != "answered" or second["answer"] == first["answer"], second["answer"]


def test_first_turn_naming_keys_with_other_ones_is_answered(stack: Stack) -> None:
    r = _ask(stack, "Where are my keys? I have the other ones.")
    assert r["outcome"] == "answered", (r["outcome"], r["answer"])
