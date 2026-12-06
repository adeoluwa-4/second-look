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
