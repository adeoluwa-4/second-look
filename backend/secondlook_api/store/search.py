"""Search, active search and continuation (M2-INT-05, MASTER_SPEC §7.7, §13.1).

- A ``find_item`` question builds an ordered candidate list for the conversation:
  attribute match desc, ``seen_at`` desc, ``sighting_id`` asc. The list is frozen
  in ``searches.candidate_ids`` and replaces any earlier active search.
- ``reject_match`` offers the next entry not yet offered, skipping entries whose
  spoken answer would be identical (same item, detail, room, location). When none
  is left the result is ``exhausted`` ("I don't have another match.").
- ``reject_match`` with no active search returns ``needs_item`` (ask which item). So does
  an active search with no candidates (the last ``find_item`` was ``no_match``): nothing
  was offered, so "I don't have another match" would be wrong (Ade on #82). The empty
  search stays active so that it still replaces the earlier one.
- Retrieval matches singular and plural item forms ("key" finds "keys").

Nothing here hides or deletes sightings: rejection is scoped to the active search.
The clarification (pending item) flow and the answer wording belong to the
``/assistant/query`` orchestration (M2-INT-06) and ``text.compose_answer``.

All SQL is schema-neutral (the connection's ``search_path`` selects ``public`` or
``test``) and parameterized. Every call runs in one transaction.

Concurrency: search transitions for one conversation are serialized by locking its
``conversations`` row (``SELECT ... FOR UPDATE``) before the active search is read or
replaced, in both ``find_item`` and ``reject_match``. If two requests still collide on
the ``searches_one_active`` index, ``find_item`` retries instead of reporting a storage
error.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

import psycopg
from secondlook_shared.contracts import SightingView

# Plural-only nouns (and "glass", which must never match eyewear): no other form.
_SINGLE_FORM = frozenset(
    {"glasses", "glass", "scissors", "pliers", "pants", "jeans", "shorts", "trousers", "tongs"}
)
_VOWELS = "aeiou"


# Singular -> plural pairs the suffix rules get wrong; looked up in both directions.
_IRREGULAR = {
    "lens": "lenses",
    "knife": "knives",
    "scarf": "scarves",
    "leaf": "leaves",
    "mouse": "mice",
    "child": "children",
}
_IRREGULAR_BACK = {plural: single for single, plural in _IRREGULAR.items()}


def _word_forms(word: str) -> tuple[str, ...]:
    """One lowercased word plus its singular or plural form."""
    if word in _SINGLE_FORM:
        return (word,)
    if word in _IRREGULAR:
        return (word, _IRREGULAR[word])
    if word in _IRREGULAR_BACK:
        return (word, _IRREGULAR_BACK[word])
    if word.endswith("s") and not word.endswith("ss"):
        if word.endswith("ies") and len(word) > 3:
            other = word[:-3] + "y"
        elif word.endswith(("xes", "zes", "ches", "shes", "sses")):
            other = word[:-2]
        else:
            other = word[:-1]
        return (word, other)
    if word.endswith("y") and len(word) > 1 and word[-2] not in _VOWELS:
        other = word[:-1] + "ies"
    elif word.endswith(("s", "x", "z", "ch", "sh")):
        other = word + "es"
    else:
        other = word + "s"
    return (word, other)


def item_forms(item: str) -> tuple[str, ...]:
    """The item as asked plus its singular or plural form, lowercased and trimmed.

    For a label of several words only the last word changes ("water bottle" <->
    "water bottles", "reading glasses" stays as is), MASTER_SPEC §13.1.
    """
    label = item.strip().lower()  # same normalization as normalize_item (stored items)
    if not label:
        raise ValueError("item is empty")
    head, sep, last = label.rpartition(" ")
    return tuple(head + sep + w for w in _word_forms(last))


@dataclass(frozen=True)
class Candidate:
    """A sighting as search sees it: the contract view plus stored attributes."""

    view: SightingView
    attributes: tuple[str, ...] = ()


def _words(text: str | None) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def attribute_score(candidate: Candidate, wanted: Iterable[str]) -> int:
    """How many requested attributes the sighting shows (stored attributes or detail words)."""
    have = {a.strip().lower() for a in candidate.attributes} | _words(candidate.view.detail)
    return sum(1 for a in wanted if a.strip().lower() in have)


def rank(candidates: Iterable[Candidate], wanted: Sequence[str]) -> list[Candidate]:
    """§7.7 order: attribute match desc, seen_at desc, sighting_id asc."""
    return sorted(
        candidates,
        key=lambda c: (
            -attribute_score(c, wanted),
            -c.view.seen_at.timestamp(),
            str(c.view.sighting_id),
        ),
    )


def _norm(text: str | None) -> str | None:
    return " ".join(text.lower().split()) if text is not None else None


def spoken_key(view: SightingView) -> tuple[str | None, ...]:
    """Entries with the same key would produce the same spoken answer (§7.7)."""
    return (_norm(view.item), _norm(view.detail), _norm(view.room_name), _norm(view.location))


@dataclass(frozen=True)
class Offer:
    sighting_id: UUID | None
    has_more: bool


def next_offer(
    candidate_ids: Sequence[UUID],
    offered_ids: Sequence[UUID],
    views: Mapping[UUID, SightingView],
) -> Offer:
    """Next candidate not offered yet whose answer differs from every offered one.

    Candidates whose sighting no longer loads are skipped.
    """
    offered = set(offered_ids)
    said = {spoken_key(views[i]) for i in offered_ids if i in views}
    pick: UUID | None = None
    for cid in candidate_ids:
        if cid in offered or cid not in views:
            continue
        key = spoken_key(views[cid])
        if key in said:
            continue
        if pick is None:
            pick = cid
            said.add(key)
            continue
        return Offer(pick, has_more=True)
    return Offer(pick, has_more=False)


SearchKind = Literal["answered", "no_match", "exhausted", "needs_item"]


@dataclass(frozen=True)
class SearchResult:
    """``answered``: ``view`` is the sighting to describe. ``no_match``: nothing seen
    for this item. ``exhausted``: no further distinct match. ``needs_item``: no active
    search, so ask which item."""

    kind: SearchKind
    view: SightingView | None = None
    has_more: bool = False
    search_id: UUID | None = None
    item: str | None = None


# Attempts for find_item when a concurrent request wins the searches_one_active index.
FIND_ATTEMPTS = 3


class StorageUnavailable(Exception):
    """The database could not be reached or failed; maps to ``storage_unavailable``."""


class Connection(Protocol):
    def execute(self, query: Any, params: Any = ...) -> Any: ...
    def transaction(self) -> Any: ...
    def pipeline(self) -> Any: ...


# ---------------------------------------------------------------- SQL

_VIEW_COLUMNS = """
    s.sighting_id, s.item, s.detail, r.name AS room_name, s.room_tentative,
    s.location, s.first_seen_at, s.last_seen_at, s.attributes
"""

ENSURE_CONVERSATION_SQL = """
INSERT INTO conversations (conversation_id) VALUES (%(conversation_id)s)
ON CONFLICT (conversation_id) DO NOTHING
"""

LOCK_CONVERSATION_SQL = """
SELECT conversation_id FROM conversations
WHERE conversation_id = %(conversation_id)s
FOR UPDATE
"""

CANDIDATES_SQL = f"""
SELECT {_VIEW_COLUMNS}
FROM sightings s LEFT JOIN rooms r ON r.room_id = s.room_id
WHERE s.item = ANY(%(forms)s)
"""

VIEWS_SQL = f"""
SELECT {_VIEW_COLUMNS}
FROM sightings s LEFT JOIN rooms r ON r.room_id = s.room_id
WHERE s.sighting_id = ANY(%(ids)s)
"""

DEACTIVATE_SQL = """
UPDATE searches SET active = false, updated_at = now()
WHERE conversation_id = %(conversation_id)s AND active
"""

INSERT_SEARCH_SQL = """
INSERT INTO searches (conversation_id, item, attributes, candidate_ids, offered_ids)
VALUES (%(conversation_id)s, %(item)s, %(attributes)s, %(candidate_ids)s, %(offered_ids)s)
RETURNING search_id
"""

ACTIVE_SEARCH_SQL = """
SELECT search_id, item, attributes, candidate_ids, offered_ids
FROM searches
WHERE conversation_id = %(conversation_id)s AND active
FOR UPDATE
"""

RECORD_OFFER_SQL = """
UPDATE searches SET offered_ids = array_append(offered_ids, %(sighting_id)s), updated_at = now()
WHERE search_id = %(search_id)s
"""

SQL_NAMES: dict[str, str] = {
    ENSURE_CONVERSATION_SQL: "ensure_conversation",
    LOCK_CONVERSATION_SQL: "lock_conversation",
    CANDIDATES_SQL: "candidates",
    VIEWS_SQL: "views",
    DEACTIVATE_SQL: "deactivate",
    INSERT_SEARCH_SQL: "insert_search",
    ACTIVE_SEARCH_SQL: "active_search",
    RECORD_OFFER_SQL: "record_offer",
}


def _candidate(row: Sequence[Any]) -> Candidate:
    sighting_id, item, detail, room_name, tentative, location, first, last, attributes = row
    return Candidate(
        view=SightingView(
            sighting_id=sighting_id,
            item=item,
            detail=detail,
            room_name=room_name,
            room_tentative=tentative,
            location=location,
            first_seen_at=first,
            seen_at=last,
        ),
        attributes=tuple(attributes or ()),
    )


class SearchStore:
    """Search state in the ``searches`` table. ``conn`` is a psycopg connection in
    autocommit mode; each method runs in its own transaction."""

    def __init__(self, conn: Connection) -> None:
        self.conn = conn

    def find_item(
        self, conversation_id: UUID, item: str, attributes: Sequence[str]
    ) -> SearchResult:
        """Start a new active search for ``item`` (replacing any other) and offer the first match."""
        asked = item.strip().lower()
        for attempt in range(1, FIND_ATTEMPTS + 1):
            try:
                return self._find_item_once(conversation_id, asked, attributes)
            except psycopg.errors.UniqueViolation as exc:
                # The only unique index an insert into searches can hit is
                # searches_one_active: a concurrent request committed its search first.
                # The lock makes this rare; retry rather than report a storage error.
                if attempt == FIND_ATTEMPTS:
                    raise StorageUnavailable(type(exc).__name__) from exc
            except (OSError, psycopg.Error) as exc:
                raise StorageUnavailable(type(exc).__name__) from exc
        raise AssertionError("unreachable")

    def _find_item_once(
        self, conversation_id: UUID, asked: str, attributes: Sequence[str]
    ) -> SearchResult:
        with self.conn.transaction():
            c = self.conn
            # Pipelined: one network round trip for the three statements (#186). An
            # error in any of them is raised when the block exits.
            with c.pipeline():
                c.execute(ENSURE_CONVERSATION_SQL, {"conversation_id": conversation_id})
                c.execute(LOCK_CONVERSATION_SQL, {"conversation_id": conversation_id})
                found = c.execute(CANDIDATES_SQL, {"forms": list(item_forms(asked))})
            rows = found.fetchall()
            ranked = rank((_candidate(r) for r in rows), attributes)
            order = [x.view.sighting_id for x in ranked]
            views = {x.view.sighting_id: x.view for x in ranked}
            offer = next_offer(order, [], views)
            with c.pipeline():  # one round trip; a UniqueViolation is raised at exit
                c.execute(DEACTIVATE_SQL, {"conversation_id": conversation_id})
                inserted = c.execute(
                    INSERT_SEARCH_SQL,
                    {
                        "conversation_id": conversation_id,
                        "item": asked,
                        "attributes": list(attributes),
                        "candidate_ids": order,
                        "offered_ids": [offer.sighting_id] if offer.sighting_id else [],
                    },
                )
            search_id = inserted.fetchone()[0]
        if offer.sighting_id is None:
            return SearchResult("no_match", search_id=search_id, item=asked)
        return SearchResult("answered", views[offer.sighting_id], offer.has_more, search_id, asked)

    def reject_match(self, conversation_id: UUID) -> SearchResult:
        """ "Those aren't mine": offer the next distinct entry of the active search."""
        try:
            with self.conn.transaction():
                c = self.conn
                # Same lock as find_item, so a reject never interleaves with a replacement.
                with c.pipeline():  # one round trip for both (#186)
                    c.execute(LOCK_CONVERSATION_SQL, {"conversation_id": conversation_id})
                    active = c.execute(ACTIVE_SEARCH_SQL, {"conversation_id": conversation_id})
                row = active.fetchone()
                if row is None:
                    return SearchResult("needs_item")
                search_id, item, _attributes, candidate_ids, offered_ids = row
                candidate_ids = list(candidate_ids or [])
                if not candidate_ids:  # last find_item was no_match: nothing was offered
                    return SearchResult("needs_item")
                offered_ids = list(offered_ids or [])
                rows = (
                    c.execute(VIEWS_SQL, {"ids": candidate_ids}).fetchall() if candidate_ids else []
                )
                views = {v.view.sighting_id: v.view for v in map(_candidate, rows)}
                offer = next_offer(candidate_ids, offered_ids, views)
                if offer.sighting_id is None:
                    return SearchResult("exhausted", search_id=search_id, item=item)
                c.execute(
                    RECORD_OFFER_SQL, {"search_id": search_id, "sighting_id": offer.sighting_id}
                )
        except (OSError, psycopg.Error) as exc:
            raise StorageUnavailable(type(exc).__name__) from exc
        return SearchResult("answered", views[offer.sighting_id], offer.has_more, search_id, item)
