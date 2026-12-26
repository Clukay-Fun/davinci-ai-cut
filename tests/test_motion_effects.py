from fractions import Fraction

import pytest

from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.motion_effects.plan import build, curve

TM = build_timeline_map(
    Fraction(9), Fraction(30), [(Fraction(2), Fraction(3)), (Fraction(6), Fraction(7))]
)
DIP = dict(kind="dip", target=0, frames=6, strength=0.25, color="#132544", reason="段间停顿")


def plan(*ops):
    return dict(
        intent=dict(motion=list(ops)),
        moves=[],
        cards=[dict(start=3, end=51, segment=0, index=0, id="first")],
        operations=[dict(start=160, end=205, segment=2, cue=3, id="last")],
    )


def test_pairs_use_only_kept_frames_and_finish_on_original_copy():
    ops, skips = build(
        plan(DIP, DIP | dict(kind="underline"), DIP | dict(kind="outro", target=3)), TM
    )
    assert not skips
    assert [(o["segment"], o["start"], o["end"]) for o in ops] == [
        (0, 54, 60),
        (1, 60, 66),
        (0, 3, 51),
        (2, 160, 205),
    ]
    assert ops[0]["keys"][-1] == [59, 0.25] and ops[1]["keys"][0] == [60, 0.25]
    assert ops[0]["keys"][0] == [54, 0] and ops[1]["keys"][-1] == [65, 0]
    assert ops[-1]["keys"][-1] == [204, 0]
    assert ops[-1]["width"][0][1] < ops[-1]["width"][-1][1]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (dict(frames=40), "cut_handles"),
        (dict(frames=14), "card_at_cut"),
        (dict(kind="underline", target=1), "no_visible_card"),
    ],
)
def test_both_sides_omitted(change, reason):
    ops, skipped = build(plan(DIP | change), TM)
    assert not ops and skipped[0]["reason"] == reason


def test_conflict_and_out_of_bounds():
    for op in (
        DIP | dict(target=2),
        DIP | dict(strength=0.95),
        DIP | dict(kind="outro", target=1),
        DIP | dict(expression="tool"),
    ):
        with pytest.raises(ValueError):
            build(plan(op), TM)
    with pytest.raises(ValueError):
        build(plan(DIP, DIP), TM)
    ops, skipped = build(plan(DIP) | dict(moves=[dict(start=57, end=60)]), TM)
    assert not ops and skipped[0]["reason"] == "duration_or_conflict"
    assert curve(5, 7, 0, 0.5) == [[5, 0], [6, 0.25], [7, 0.5]]
