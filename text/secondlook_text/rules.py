"""Rules parser and aliases (M2-TXT-01, MASTER_SPEC §7.5, §7.7).

The fallback when the LLM parser is unavailable or its output is invalid, and the mock
parser (``TEXT_PROVIDER=mock``). Output has the same shape as the LLM path, with
``parser="rules"``.

- ``item`` and ``attributes`` are copied from the question, never invented.
- A described item ("the thing I open the door with") or an alias ("specs") leaves ``item``
  empty and proposes a known item as ``suggested_item``. :func:`apply_known_items` drops it
  unless it is one of ``known_items``.
- A short "yes" or "no" sets ``reply``; the backend decides what it answers.
"""

import re

from secondlook_shared.contracts import ParsedQuestion, apply_known_items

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
    r"|\bnot mine\b|\bnot that one\b|\bwrong (one|ones)\b"
    r"|\bit is not (here|there)\b|\bthey are not (here|there)\b"
)
# Asking for the next match ("show me the next one", "another one", "what about another"):
# the same step as "those aren't mine". With no active search the route asks which item.
# Only when no item is named and nothing is negated: "Where are my keys? I have the other
# ones." asks about the keys, and "I don't need another one." confirms the match.
NEXT_MATCH = re.compile(
    r"\b(?:the )?(?:next|another|other) (?:one|ones|match|matches|result|results)\b"
    r"|^(?:(?:show|give|get|try|what about) (?:me )?)?(?:the )?(?:next|another)[.!?]*$"
)
NEGATION = re.compile(r"\b(?:no|not|never|nothing|without)\b")
# "my keys? no wait, my wallet": what follows the correction wins.
CORRECTION = re.compile(r"\b(?:no[ ,]+wait|wait[ ,]+no|i mean)\b")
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


def _names_item(t: str, known: list[str]) -> bool:
    """True when the text names a known item or an alias of one."""
    return _find_word(t, known + list(ALIASES)) is not None


def parse_question(text: str, known_items: list[str]) -> ParsedQuestion:
    """Rules parser with the same output shape as the LLM path (``parser="rules"``)."""
    known = [k.strip().lower() for k in known_items]
    t = normalize(text)

    if WHO.search(t):
        return ParsedQuestion(intent="identify_person", parser="rules")
    if REJECT.search(t):
        return ParsedQuestion(intent="reject_match", parser="rules")
    if NEXT_MATCH.search(t) and not NEGATION.search(t) and not _names_item(t, known):
        return ParsedQuestion(intent="reject_match", parser="rules")

    reply = None
    words = [w for w in re.split(r"[\s.,!?;]+", t) if w and w not in FILLER]
    if words and words[0] in YES | NO:
        reply = "yes" if words[0] in YES else "no"
        t = re.sub(rf"^(?:(?:{'|'.join(FILLER)})\W+)*{words[0]}\b\W*", "", t)

    clauses = _clauses(t)
    cued = [c for c in clauses if FIND_CUES.search(c)]
    candidates = list(reversed(cued)) or [c for c in reversed(clauses) if not HAVE_IT.search(c)]

    corrections = list(CORRECTION.finditer(t))
    if corrections:  # an item named after the last correction is tried first
        candidates = _clauses(t[corrections[-1].end() :]) + candidates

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
