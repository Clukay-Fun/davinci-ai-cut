from types import SimpleNamespace

import pytest

from davinci_ai_cut.visual_insert.assets import catalog
from davinci_ai_cut.visual_insert.cards import cards, quote

TM = SimpleNamespace(fps=30)
CUES = [
    dict(
        cue=i,
        start=(i - 1) * 96,
        end=i * 96,
        segment=int(i > 3),
        review=0,
        layers=[dict(text=text)],
    )
    for i, text in enumerate(["共30万元", "约9万元", "不要支付", "核实"], 1)
]
IMAGE = dict(
    kind="image",
    first=1,
    last=2,
    asset="phone",
    lines=[dict(cue=1, text="30万元")],
    ink="#FFFFFF",
    paper="#122244",
    accent="#FF8844",
    reason="示意",
)
PLAN = dict(operations=CUES, screen={str(n): [0.35, 0.51, 0.62, 0.64] for n in range(0, 400, 6)})


def test_exact_quote_and_protected_units_negation():
    cues = {o["cue"]: o for o in CUES}
    assert quote(cues, dict(cue=1, text="30万元"))
    for number, text in [(1, "30"), (1, "30万"), (1, "3万元"), (3, "支付"), (7, "核实")]:
        assert not quote(cues, dict(cue=number, text=text))
    assert not quote({1: CUES[0] | dict(review=1)}, dict(cue=1, text="30万元"))


def run(*items, **options):
    return cards(PLAN | dict(intent=dict(cards=list(items), **options)), TM)


def test_occupied_track_and_reviewed_image_swap():
    ops, skips = run(IMAGE, IMAGE, replace_image="message")
    assert len(ops) == 1 and ops[0]["origin"]["source"] == "project"
    assert ops[0]["end"] == 150 and skips[0]["reason"] == "occupied"
    with pytest.raises(ValueError):
        run(IMAGE, replace_image="phone")
    with pytest.raises(ValueError):
        catalog({"outside": {"path": "/tmp/f.png", "approved": False}})


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (dict(asset="unapproved"), "missing_image_license"),
        (dict(last=1), "still_handle"),
        (dict(last=4), "cut_boundary"),
        (dict(ink="#122244"), "readability"),
        (dict(lines=[dict(cue=1, text="20万元")]), "unsupported_quote"),
    ],
)
def test_local_omission(change, reason):
    ops, skips = run(IMAGE | change)
    assert not ops and skips[0]["reason"] == reason


def test_headroom_and_unknown_motion_reject():
    p = PLAN | dict(screen={"10": None}, intent=dict(cards=[IMAGE]))
    assert cards(p, TM)[1][0]["reason"] == "headroom"
    with pytest.raises(ValueError):
        run(IMAGE | dict(script="unsafe"))


def test_signed_chinese_and_fullwidth_amounts_stay_whole():
    for amount, part in [
        ("３０万元", "０万元"),
        ("三十万元", "十万元"),
        ("-30万元", "30万元"),
        ("1.5万亿元", "1.5万"),
        ("３，２００美元", "２００美元"),
        ("负三十元", "三十元"),
    ]:
        cues = {1: dict(review=False, layers=[dict(text="合计" + amount)])}
        assert quote(cues, dict(cue=1, text=amount))
        assert not quote(cues, dict(cue=1, text=part))
