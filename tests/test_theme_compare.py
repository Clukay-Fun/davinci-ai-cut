"""An optional, source-bound comparison must fit without moving Theme or captions."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from davinci_ai_cut.subtitle_style.captions import advance_width
from davinci_ai_cut.visual_insert.cards import bundle_cards, cards


@pytest.fixture
def plan():
    pair = dict(
        first=2,
        last=2,
        kind="compare",
        lines=[dict(cue=1, text="9万元"), dict(cue=2, text="30万元")],
        reason="并列此前预算与当前汇款金额",
        ink="#233444",
        paper="#ECEBE6",
        accent="#FEEDAA",
        asset="",
    )
    title = [dict(fragments=[dict(text="家长提醒")], size=0.135, y=0.88)]
    return dict(
        intent=dict(art=dict(title=title, card_finish="type"), cards=[pair]),
        operations=[
            dict(
                cue=i,
                start=(i - 1) * 60,
                end=i * 60 - 5,
                segment=0,
                review=False,
                layers=[dict(text=text, size=0.10, y=0.32, zoom=1)],
            )
            for i, text in enumerate(("预计需要9万元", "怎么要汇30万元呢", "银行随后调查"), 1)
        ],
        screen={str(f): [0.38, 0.5, 0.63, 0.635] for f in range(0, 180, 6)},
    )


def test_same_segment_comparison_has_separate_editable_quotes_and_no_panel(plan):
    before = deepcopy(plan)
    (op,), skipped = cards(plan, SimpleNamespace(fps=30))
    assert plan == before and not skipped
    assert (op["start"], op["end"]) == (60, 115)
    assert op["depends_on"] == ["cue-1", "cue-2"]
    request = dict(step="apply")
    bundle_cards(request, dict(cards=[op]), None)
    (row,) = request["cards"]
    assert row["finish"] == "type" and row["kind"] == "compare"
    left, right = row["lines"]
    assert [left["text"], right["text"]] == ["9万元", "30万元"]
    assert left["y"] == right["y"]
    for line in row["lines"]:
        assert line["y"] - 0.38 * line["size"] > 0.635 + 0.67 * 0.135
        assert line["y"] + 0.38 * line["size"] < 0.88 - 0.38 * 0.135
    widths = [advance_width(line["text"], line["size"]) for line in row["lines"]]
    assert left["x"] + widths[0] / 2 < right["x"] - widths[1] / 2
    plan["intent"]["cards"] = []
    assert cards(plan, SimpleNamespace(fps=30)) == ([], [])


@pytest.mark.parametrize(
    ("key", "reason"),
    [
        ("unsupported", "unsupported_quote"),
        ("disputed", "unsupported_quote"),
        ("whole_caption", "redundant_copy"),
        ("prior_title", "redundant_copy"),
        ("reversed", "comparison_sources"),
        ("across_cut", "cut_boundary"),
        ("earlier_segment", "comparison_sources"),
        ("panel", "theme_conflict"),
        ("underline", "theme_conflict"),
        ("title", "theme_space"),
        ("face", "theme_space"),
        ("unknown", "headroom"),
        ("subtitle", "theme_space"),
        ("contrast", "readability"),
    ],
)
def test_invalid_pair_is_omitted_without_moving_original_objects(plan, key, reason):
    request = plan["intent"]["cards"][0]
    art = plan["intent"]["art"]
    prior, current, following = plan["operations"]
    if key == "unsupported":
        request["lines"][1]["text"] = "30万"
    elif key == "disputed":
        prior["review"] = True
    elif key == "whole_caption":
        request["lines"][1]["text"] = current["layers"][0]["text"]
    elif key == "prior_title":
        art["title"][0]["fragments"][0]["text"] = "预算9万元"
    elif key == "reversed":
        request["lines"].reverse()
    elif key == "across_cut":
        following["segment"] = 1
        request["last"] = 3
    elif key == "earlier_segment":
        current["segment"] = 1
    elif key == "panel":
        art["card_finish"] = "panel"
    elif key == "underline":
        plan["intent"]["motion"] = [dict(kind="underline", target=0)]
    elif key == "title":
        art["title"][0]["y"] = 0.8
    elif key == "face":
        plan["screen"]["78"][3] = 0.66
    elif key == "unknown":
        plan["screen"]["78"] = None
    elif key == "subtitle":
        current["layers"][0]["y"] = 0.75
    elif key == "contrast":
        request["ink"] = request["paper"]
    before = deepcopy(plan)
    ops, (skip,) = cards(plan, SimpleNamespace(fps=30))
    assert not ops and skip["reason"] == reason and plan == before
