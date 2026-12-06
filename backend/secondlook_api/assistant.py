"""``POST /assistant/query`` orchestration, typed path (M2-INT-06).

MASTER_SPEC §5.3 C, §7.2 route 15, §7.7 (search, continuation, clarification), §11.

question text → ``text.parse_question`` (the provider always passes ``PARSER_TIMEOUT_S``)
→ :func:`decide` against the search store and the conversation's pending item →
``text.compose_answer`` → ``AssistantResponse``.

Decision order for one parsed question (first rule that applies):

1. ``identify_person`` → ``unsupported``. Clears the pending item.
2. ``reject_match`` ("Those aren't mine") → next distinct match of the active search:
   ``answered``; none left → ``no_match`` with "I don't have another match."
   (``exhausted``, agreed on #50); no active search → ask which item.
3. A named item → new search for it (replaces the active search, clears the pending
   item). **A named item beats ``reply = "no"``**: "No, the wallet" searches the wallet.
4. ``reply = "yes"`` with a pending item → clear it and search it. ``reply`` "yes" with
   nothing pending, or ``"no"`` → clear and ask which item (a previous suggestion is
   never searched). A reply that also names an item ("No, the wallet") is rule 3.
5. A ``suggested_item`` (described, not named) → store it as the pending item and ask
   "Do you mean the <item>?" (``needs_clarification``). It is never searched here.
6. Anything else → ask which item (``needs_clarification`` without an item).

A storage failure at any point → ``storage_unavailable`` (the phone keeps the question).
Each answered exchange is recorded as one ``messages`` row (§5.5), best-effort: the
search and pending item commit together in one transaction, and the row is written in
its own savepoint inside it, so a failed row is logged and the answer stands (Ade on
#114). A ``storage_unavailable`` answer has no row (the database is down).
``still_processing`` is true while the frame queue has queued or running frames.
"""

import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from fastapi import Request
from secondlook_shared.contracts import (
    AssistantResponse,
    Outcome,
    ParsedQuestion,
    QueryText,
    SightingView,
    Source,
)

from .auth import protected_router
from .errors import ApiError
from .logs import get_logger
from .providers import TextProvider
from .queue import FrameQueue
from .store.conversations import ConversationStore, MessageRecord
from .store.search import SearchResult, StorageUnavailable

router = protected_router(tags=["assistant"], rate_limit_group="query")
logger = get_logger()

# MASTER_SPEC §13 demo items. The parser only suggests from this list (§7.7).
KNOWN_ITEMS = ["keys", "wallet", "glasses", "remote", "mug", "phone"]


class SearchPort(Protocol):
    def find_item(
        self, conversation_id: UUID, item: str, attributes: list[str]
    ) -> SearchResult: ...
    def reject_match(self, conversation_id: UUID) -> SearchResult: ...


# A context manager yielding (search store, conversation store) for one request.
Stores = Callable[[], AbstractContextManager[tuple[SearchPort, ConversationStore]]]


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    view: SightingView | None = None
    item: str | None = None  # the item searched, or the item named in the sentence
    has_more: bool = False
    exhausted: bool = False
    search_id: UUID | None = None


ASK = Decision("needs_clarification")


def _from_search(result: SearchResult) -> Decision:
    if result.kind == "answered":
        return Decision(
            "answered", result.view, result.item, result.has_more, search_id=result.search_id
        )
    if result.kind == "no_match":
        return Decision("no_match", item=result.item, search_id=result.search_id)
    if result.kind == "exhausted":
        return Decision("no_match", item=result.item, exhausted=True, search_id=result.search_id)
    return ASK  # needs_item: no active search


def decide(
    parsed: ParsedQuestion,
    conversation_id: UUID,
    search: SearchPort,
    conversations: ConversationStore,
) -> Decision:
    """Apply the §7.7 rules (module docstring) and update the conversation state.

    Ordering makes every retry safe after a storage failure part-way through:

    - "yes" and a named item search first and clear the pending item **after**: the
      search replaces the active search, so a retry repeats it harmlessly, and a failed
      search keeps the suggestion for the retry (yosief2007 on #95).
    - "Those aren't mine" clears the pending item **first**: ``reject_match`` advances
      the active search, so nothing may fail after it, or a retry would skip a match
      the user never heard (yosief2007 and Ade on #95). The rejection does not use the
      pending item, so clearing it first loses nothing.
    """
    pending = conversations.get_pending(conversation_id)

    def clear() -> None:
        if pending is not None:
            conversations.set_pending(conversation_id, None)

    def then_clear(result: SearchResult) -> Decision:
        clear()
        return _from_search(result)

    if parsed.intent == "identify_person":
        clear()
        return Decision("unsupported")
    if parsed.intent == "reject_match":
        clear()  # before the search advances: see the docstring
        return _from_search(search.reject_match(conversation_id))
    if parsed.item:
        return then_clear(search.find_item(conversation_id, parsed.item, parsed.attributes))
    if parsed.reply == "yes" and pending is not None:
        return then_clear(search.find_item(conversation_id, pending, []))
    if parsed.reply is not None:
        clear()
        return ASK
    if parsed.suggested_item:
        conversations.set_pending(conversation_id, parsed.suggested_item)
        return Decision("needs_clarification", item=parsed.suggested_item)
    clear()
    return ASK


def _record(conversations: ConversationStore, message: MessageRecord) -> None:
    """Best-effort ``messages`` row: a failure is logged and never fails the answer."""
    try:
        conversations.record_message(message)
    except StorageUnavailable as exc:
        logger.warning("message_not_recorded", extra={"stage": "log", "error_type": str(exc)})


def _still_processing(queue: FrameQueue | None) -> bool:
    if queue is None:
        return False
    status = queue.status()
    return status.queue_depth + status.running > 0


@router.post("/assistant/query", response_model=AssistantResponse)
def assistant_query(body: QueryText, request: Request) -> AssistantResponse:
    """Typed and native-dictation questions (JSON ``QueryText``). Server audio is
    deferred (ADR-0004)."""
    started = time.perf_counter()
    state = request.app.state
    settings = state.settings
    text: TextProvider = state.text
    conversation_id = body.conversation_id or uuid4()
    request_id = UUID(request.state.request_id)

    try:
        parsed = text.parse_question(body.text, KNOWN_ITEMS)
    except Exception as exc:  # noqa: BLE001 - parser down and no fallback: tell the phone to retry
        logger.warning("parse_failed", extra={"stage": "parse", "error_type": type(exc).__name__})
        raise ApiError("MODEL_UNAVAILABLE", "could not read the question") from None

    still = _still_processing(getattr(state, "frame_queue", None))

    def compose(decision: Decision) -> str:
        return text.compose_answer(
            decision.view,
            decision.outcome,
            settings.household_tz,
            datetime.now(UTC),
            still,
            item=decision.item,
            exhausted=decision.exhausted,
        )

    def item_of(decision: Decision) -> str | None:
        return decision.item if decision.item is not None else parsed.item

    stores: Stores = state.query_stores
    try:
        with stores() as (search, conversations):
            decision = decide(parsed, conversation_id, search, conversations)
            answer = compose(decision)
            view = decision.view
            _record(
                conversations,
                MessageRecord(
                    request_id=request_id,
                    conversation_id=conversation_id,
                    input_mode=body.input_mode,
                    transcript=body.text,
                    answer=answer,
                    outcome=decision.outcome,
                    intent=parsed.intent,
                    search_id=decision.search_id,
                    item=item_of(decision),
                    attributes=list(parsed.attributes),
                    reply=parsed.reply,
                    suggested_item=parsed.suggested_item,
                    parser=parsed.parser,
                    source_sighting_ids=[view.sighting_id] if view is not None else [],
                    has_more_matches=decision.has_more,
                    still_processing=still,
                    total_ms=round((time.perf_counter() - started) * 1000),
                ),
            )
    except StorageUnavailable as exc:
        logger.warning("storage_unavailable", extra={"stage": "search", "error_type": str(exc)})
        decision = Decision("storage_unavailable")
        answer = compose(decision)

    view = decision.view
    logger.info("query", extra={"stage": "answer", "outcome": decision.outcome})
    return AssistantResponse(
        request_id=request_id,
        conversation_id=conversation_id,
        transcript=body.text,
        input_mode=body.input_mode,
        outcome=decision.outcome,
        answer=answer,
        intent=parsed.intent,
        item=item_of(decision),
        attributes=parsed.attributes,
        sources=[Source(type="sighting", id=view.sighting_id, seen_at=view.seen_at)]
        if view is not None
        else [],
        has_more_matches=decision.has_more,
        still_processing=still,
    )
