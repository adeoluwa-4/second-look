"""Answer composer (M2-TXT-03, FR-11, MASTER_SPEC §11).

One ownership-neutral sentence that the phone shows and speaks unchanged. Missing detail and
room are left out with their connecting words, a tentative room is "probably in the <room>",
and the time is household-local with the day when it is not today.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from secondlook_shared.contracts import Outcome, SightingView

STILL_PROCESSING = "I'm still processing some recent views."
STORAGE_UNAVAILABLE = "I couldn't check the last sighting right now."
UNSUPPORTED = "Sorry, I can't recognize people yet."
ASK_WHICH_ITEM = "Which item are you looking for?"
NO_MORE_MATCHES = "I don't have another match."


def _the(name: str) -> str:
    """Put "the" before a name, unless it already starts with it ("the kitchen" stays as is)."""
    name = name.strip()
    return name if name.lower().startswith("the ") else f"the {name}"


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
    """The item with its visible detail, worded so the sentence reads naturally.

    ``detail`` is free text from Vision ("brown", "Red with a curved handle"), so the first
    letter is lowercased and the placement depends on its shape:
    - one or two words ("brown leather"): before the item, "brown leather wallet";
    - starting with "with" ("with a red button"): after it, "remote with a red button";
    - three or more words without "with" ("pale navigation ring"): "remote with pale
      navigation ring";
    - containing "with" ("red with a curved handle"): set off by commas, "mug, red with a
      curved handle," (the caller continues with the location).
    """
    if not view.detail:
        return view.item
    detail = view.detail.strip()
    if not detail[:2].isupper():  # keep an acronym such as "USB" as written
        detail = detail[:1].lower() + detail[1:]
    words = detail.split()
    if words[0] == "with":
        return f"{view.item} {detail}"
    if " with " in f" {detail} ":
        return f"{view.item}, {detail},"
    if len(words) <= 2:
        return f"{detail} {view.item}"
    return f"{view.item} with {detail}"


def compose_answer(
    view: SightingView | None,
    outcome: Outcome,
    tz: str,
    now: datetime,
    still_processing: bool,
    *,
    item: str | None = None,
    exhausted: bool = False,
) -> str:
    """One sentence for the phone to show and speak unchanged (FR-11, §11).

    ``item`` (keyword only, not yet in §7.4) names the item for ``no_match`` and the
    suggested item for ``needs_clarification``; without it the sentence stays generic.

    ``exhausted`` (keyword only) is for ``no_match`` after "Those aren't mine" when the active
    search has no further distinct match (§7.7): the answer is ``NO_MORE_MATCHES``. It is an
    error with any other outcome.
    """
    if exhausted and outcome != "no_match":
        raise ValueError("exhausted applies to a no_match outcome only")
    suffix = f" {STILL_PROCESSING}" if still_processing else ""
    if outcome == "answered":
        if view is None:
            raise ValueError("an answered outcome needs a SightingView")
        where = view.location
        if view.room_name and view.room_tentative:
            where += f", probably in {_the(view.room_name)},"
        elif view.room_name:
            where += f" in {_the(view.room_name)}"
        return f"I last saw the {_thing(view)} {where} {_when(view.seen_at, tz, now)}.{suffix}"
    if outcome == "no_match":
        if exhausted:
            return f"{NO_MORE_MATCHES}{suffix}"
        named = _the(item) if item else "that"
        return f"I haven't seen {named} yet.{suffix}"
    if outcome == "needs_clarification":
        return f"Do you mean {_the(item)}?" if item else ASK_WHICH_ITEM
    if outcome == "storage_unavailable":
        return STORAGE_UNAVAILABLE
    return UNSUPPORTED
