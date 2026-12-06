from math import sqrt
from uuid import UUID

import pytest
from secondlook_vision.rooms import RoomMatch, RoomMatcher

KITCHEN = UUID(int=1)
BEDROOM = UUID(int=2)
REFERENCES = {
    KITCHEN: [[2.0, 0.0], [4.0, 0.1]],
    BEDROOM: [[0.0, 3.0]],
}


def test_return_visit_matches_with_agreement():
    matcher = RoomMatcher(REFERENCES)
    matcher.match([0.0, 1.0])
    assert matcher.match([0.1, 1.0]).room_id == BEDROOM

    first = matcher.match([1.0, 0.1])
    assert (first.room_id, first.tentative) == (KITCHEN, True)
    assert first.room_match_score is not None
    agreed = matcher.match([1.0, -0.1])
    assert (agreed.room_id, agreed.tentative) == (KITCHEN, False)


def test_first_clear_view_is_tentative_until_a_second_view_agrees():
    matcher = RoomMatcher({KITCHEN: [[1.0, 0.0]], BEDROOM: [[0.0, 1.0]]})

    assert matcher.match([1.0, 0.05]) == RoomMatch(KITCHEN, pytest.approx(0.99, abs=0.01), True)
    second = matcher.match([1.0, 0.0])
    assert (second.room_id, second.tentative) == (KITCHEN, False)
    ambiguous = matcher.match([1.0, 1.0])
    assert (ambiguous.room_id, ambiguous.tentative) == (None, False)


def test_ambiguous_view_is_unknown_even_after_room_agreement():
    matcher = RoomMatcher({KITCHEN: [[1.0, 0.0]], BEDROOM: [[0.0, 1.0]]})
    matcher.match([1.0, 0.0])
    assert matcher.match([1.0, 0.0]).room_id == KITCHEN

    ambiguous = matcher.match([1.0, 1.0])
    assert ambiguous.room_id is None
    assert ambiguous.tentative is False
    assert ambiguous.room_match_score == pytest.approx((1 / sqrt(2) + 1) / 2)


def test_other_reference_in_winning_room_does_not_count_as_competitor():
    matcher = RoomMatcher(REFERENCES, min_margin=0.5, min_agreement=1)
    assert matcher.match([1.0, 0.0]) == RoomMatch(KITCHEN, 1.0)


def test_weak_view_reports_score_and_missing_view_reports_null():
    matcher = RoomMatcher({KITCHEN: [[1.0, 0.0]]}, min_agreement=1)
    assert matcher.match([-1.0, 0.0]) == RoomMatch(None, 0.0, tentative=False)
    assert matcher.match([0.0, 0.0]) == RoomMatch(None, None)
    assert matcher.match(None) == RoomMatch(None, None)
    assert RoomMatcher({}).match([1.0, 0.0]) == RoomMatch(None, None)
