"""Mock Text provider: rules-only ``parse_question`` and template ``compose_answer``.

Selected with ``TEXT_PROVIDER=mock`` (MASTER_SPEC §9). Runs on CPU with no model, so the
backend, the app and the tests work without a GPU. It must pass every row of the tables in
``secondlook_shared/fixtures/text/`` (M1-TXT-01).

The parser follows MASTER_SPEC §7.5 and §7.7:
- ``item`` and ``attributes`` are copied from the question, never invented.
- A described item ("the thing I open the door with") or an alias ("specs") leaves ``item``
  empty and proposes a known item as ``suggested_item``. :func:`apply_known_items` drops it
  unless it is one of ``known_items``.
- A short "yes" or "no" sets ``reply``; the backend decides what it answers.

The composer follows FR-11 and §11: one ownership-neutral sentence, missing detail and room
left out with their connecting words, "probably in the <room>" for a tentative room, and the
household-local time with the day when it is not today.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from secondlook_shared.contracts import Outcome, ParsedQuestion, SightingView, apply_known_items

# --- Parsing ------------------------------------------------------------------------------

# Words that name an item indirectly. Each maps to the known item it suggests (§7.5:
# "the rules parser may also fill suggested_item from its alias table").
ALIASES: dict[str, str] = {
    "specs": "glasses",
    "spectacles": "glasses",
    "eyeglasses": "glasses",
    "billfold": "wallet",
    "clicker": "remote",
    "controller": "remote",
    "cellphone": "phone",
    "iphone": "phone",
    "mobile": "phone",
    "cup": "mug",
}

# Descriptions of an item without its name (§7.7 clarification).
DESCRIPTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(open|unlock)\w* (the |my )?(front |back )?(door|car|house)"), "keys"),
    (re.compile(r"\b(read|see) with\b|\bon my (face|nose)\b"), "glasses"),
    (re.compile(r"\b(my )?(money|cash|cards|credit card|id)\b.*\b(in|with)\b"), "wallet"),
    (
        re.compile(r"\b(change|switch)\w* (the )?channels?\b|\b(turn|switch)\w* on the tv\b"),
        "remote",
    ),
    (re.compile(r"\bdrink\w* (my )?(coffee|tea)\b"), "mug"),
    (re.compile(r"\b(call|text)\w* (people|someone|my \w+)\b"), "phone"),
]

# Attribute words kept when they sit next to the item ("red glasses", "remote with the red
# button"). Copied from the question, so the copy-check still holds.
ATTRIBUTE_WORDS = frozenset(
    [
        "red",
        "blue",
        "black",
        "white",
        "green",
        "yellow",
        "brown",
        "grey",
        "gray",
        "silver",
        "gold",
        "pink",
        "purple",
        "orange",
        "cream",
        "navy",
        "dark",
        "light",
        "leather",
        "metal",
        "plastic",
        "wooden",
        "reading",
        "car",
        "house",
        "spare",
        "small",
        "big",
        "old",
        "new",
        "round",
        "square",
    ]
)

FIND_CUES = re.compile(
    r"\b(where|find|finding|looking for|look for|lost|misplaced|missing|seen|locate|left|put)\b"
)
HAVE_IT = re.compile(r"\b(found|have|got|grabbed)\b")
WHO = re.compile(r"\bwho (is|are)\b|\brecogni[sz]e (this|that|the) (person|man|woman)\b")
REJECT = re.compile(
    r"\b(those|these|that|this|they|it|them) (is|are) not (mine|it|them|the right \w+|right)\b"
    r"|\bnot mine\b|\bwrong (one|ones)\b|\bit is not (here|there)\b|\bthey are not (here|there)\b"
)
YES = frozenset({"yes", "yeah", "yep", "yup", "correct", "right", "sure", "exactly"})
NO = frozenset({"no", "nope", "nah"})
FILLER = frozenset({"um", "uh", "oh", "well", "okay", "ok", "please"})
NOT_AN_ITEM = frozenset(
    {
        "it",
        "them",
        "thing",
        "things",
        "stuff",
        "one",
        "something",
        "anything",
        "way",
        "mind",
        "head",
        "own",
        "door",
        "tv",
        "house",
        "car",
    }
)

CONTRACTIONS = [
    (r"where's", "where is"),
    (r"what's", "what is"),
    (r"who's", "who is"),
    (r"it's", "it is"),
    (r"that's", "that is"),
    (r"they're", "they are"),
    (r"can't", "cannot"),
    (r"won't", "will not"),
    (r"n't\b", " not"),
    (r"i'm", "i am"),
    (r"i've", "i have"),
    (r"i'd", "i would"),
]


def normalize(text: str) -> str:
    """Lowercase, straighten quotes, expand contractions, keep words and clause marks."""
    t = text.lower().replace("’", "'").replace("‘", "'")
    for pattern, repl in CONTRACTIONS:
        t = re.sub(pattern, repl, t)
    t = t.replace("cannot", "can not")
    t = re.sub(r"[^a-z0-9'.,!?; -]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _clauses(t: str) -> list[str]:
    parts = re.split(r"[.,!?;]+|\bbut\b", t)
    return [p.strip() for p in parts if p.strip()]


def _find_word(clause: str, words: list[str]) -> tuple[int, str] | None:
    best: tuple[int, str] | None = None
    for w in words:
        m = re.search(rf"\b{re.escape(w)}\b", clause)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), w)
    return best


def _attributes(clause: str, item: str) -> list[str]:
    tokens = clause.split()
    item_tokens = item.split()
    n = len(item_tokens)
    for i in range(len(tokens) - n + 1):
        if tokens[i : i + n] == item_tokens:
            before = []
            j = i - 1
            while j >= 0 and tokens[j] in ATTRIBUTE_WORDS:
                before.insert(0, tokens[j])
                j -= 1
            after = []
            rest = tokens[i + n :]
            if rest[:1] == ["with"]:
                after = [w for w in rest[1:5] if w in ATTRIBUTE_WORDS]
            out: list[str] = []
            for a in before + after:
                if a not in out:
                    out.append(a)
            return out[:3]
    return []


def _generic_item(clause: str) -> str | None:
    m = re.search(r"\b(my|the|our|his|her|their)\s+([a-z]+)", clause)
    while m:
        word = m.group(2)
        if word not in NOT_AN_ITEM and word not in ATTRIBUTE_WORDS:
            return word
        m = re.search(r"\b(my|the|our|his|her|their)\s+([a-z]+)", clause[m.end() :])
    return None


def _item_in(clause: str, known: list[str]) -> tuple[str | None, str | None, list[str]]:
    """Return (item, suggested_item, attributes) for one clause."""
    hit = _find_word(clause, sorted(known, key=len, reverse=True))
    if hit:
        return hit[1], None, _attributes(clause, hit[1])
    alias = _find_word(clause, list(ALIASES))
    if alias:
        return None, ALIASES[alias[1]], _attributes(clause, alias[1])
    for pattern, suggestion in DESCRIPTIONS:
        if pattern.search(clause):
            return None, suggestion, []
    generic = _generic_item(clause)
    if generic:
        return generic, None, _attributes(clause, generic)
    return None, None, []


def parse_question(text: str, known_items: list[str]) -> ParsedQuestion:
    """Rules parser with the same output shape as the LLM path (``parser="rules"``)."""
    known = [k.strip().lower() for k in known_items]
    t = normalize(text)

    if WHO.search(t):
        return ParsedQuestion(intent="identify_person", parser="rules")
    if REJECT.search(t):
        return ParsedQuestion(intent="reject_match", parser="rules")

    reply = None
    words = [w for w in re.split(r"[\s.,!?;]+", t) if w and w not in FILLER]
    if words and words[0] in YES | NO:
        reply = "yes" if words[0] in YES else "no"
        t = re.sub(rf"^(?:(?:{'|'.join(FILLER)})\W+)*{words[0]}\b\W*", "", t)

    clauses = _clauses(t)
    cued = [c for c in clauses if FIND_CUES.search(c)]
    candidates = list(reversed(cued)) or [c for c in reversed(clauses) if not HAVE_IT.search(c)]

    for clause in candidates:
        item, suggestion, attributes = _item_in(clause, known)
        if item or suggestion:
            parsed = ParsedQuestion(
                intent="find_item",
                item=item,
                attributes=attributes,
                reply=reply,
                suggested_item=suggestion,
                parser="rules",
            )
            return apply_known_items(parsed, known)

    if cued:  # "I can't find it." asks which item.
        return ParsedQuestion(intent="find_item", reply=reply, parser="rules")
    return ParsedQuestion(intent="unknown", reply=reply, parser="rules")


# --- Answer wording -----------------------------------------------------------------------

STILL_PROCESSING = "I'm still processing some recent views."
STORAGE_UNAVAILABLE = "I couldn't check the last sighting right now."
UNSUPPORTED = "Sorry, I can't recognize people yet."
ASK_WHICH_ITEM = "Which item are you looking for?"


def _clock(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    return f"{hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def _when(seen_at: datetime, tz: str, now: datetime) -> str:
    zone = ZoneInfo(tz)
    seen = seen_at.astimezone(zone)
    days = (now.astimezone(zone).date() - seen.date()).days
    clock = _clock(seen)
    if days <= 0:
        return f"at {clock}"
    if days == 1:
        return f"yesterday at {clock}"
    if days < 7:
        return f"on {seen.strftime('%A')} at {clock}"
    return f"on {seen.strftime('%B')} {seen.day} at {clock}"


def _thing(view: SightingView) -> str:
    # "brown leather" goes before the item; "with a red button" goes after it.
    if not view.detail:
        return view.item
    if view.detail.startswith("with "):
        return f"{view.item} {view.detail}"
    return f"{view.detail} {view.item}"


def compose_answer(
    view: SightingView | None,
    outcome: Outcome,
    tz: str,
    now: datetime,
    still_processing: bool,
    *,
    item: str | None = None,
) -> str:
    """One sentence for the phone to show and speak unchanged (FR-11, §11).

    ``item`` (keyword only, not yet in §7.4) names the item for ``no_match`` and the
    suggested item for ``needs_clarification``; without it the sentence stays generic.
    """
    suffix = f" {STILL_PROCESSING}" if still_processing else ""
    if outcome == "answered":
        if view is None:
            raise ValueError("an answered outcome needs a SightingView")
        where = view.location
        if view.room_name and view.room_tentative:
            where += f", probably in the {view.room_name},"
        elif view.room_name:
            where += f" in the {view.room_name}"
        return f"I last saw the {_thing(view)} {where} {_when(view.seen_at, tz, now)}.{suffix}"
    if outcome == "no_match":
        named = f"the {item}" if item else "that"
        return f"I haven't seen {named} yet.{suffix}"
    if outcome == "needs_clarification":
        return f"Do you mean the {item}?" if item else ASK_WHICH_ITEM
    if outcome == "storage_unavailable":
        return STORAGE_UNAVAILABLE
    return UNSUPPORTED
