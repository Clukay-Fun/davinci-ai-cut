import pytest

from davinci_ai_cut.edit_orchestrator.sequence import enrich, readback
from davinci_ai_cut.portrait_enhance.check import evidence, metrics
from davinci_ai_cut.portrait_enhance.plan import build, track

SCREEN = {str(n): [0.36 + n * 0.0004, 0.50, 0.60 + n * 0.0004, 0.64] for n in range(2, 100, 6)}
PLAN = dict(
    screen=SCREEN,
    operations=[
        dict(cue=1, start=0, end=40, segment=0),
        dict(cue=2, start=40, end=70, segment=0),
        dict(cue=3, start=70, end=100, segment=1),
    ],
    moves=[dict(id="push", start=0, end=40)],
)
BASE = dict(first=1, last=2, mix=0.2, reason="可逆处理", effect="light")


def test_native_operations_use_actual_track_not_extrapolation():
    ops, skipped = build(PLAN, [BASE | dict(effect=k) for k in ("light", "tone", "soften")])
    assert not skipped and len(ops) == 3 and len({o["id"] for o in ops}) == 3
    assert all(o["start"] == 2 and o["end"] == 69 and o["depends_on"] == ["push"] for o in ops)
    assert ops[0]["keys"][0][1] == 0.4808
    q = {"step": "apply"}
    enrich(q, dict(moves=[], portrait=ops, intent={"test_portrait": True}))
    assert q["testPortrait"] and len(q["portraits"]) == 3
    readback(q, {"portraits": "3", "moves": "0"})
    with pytest.raises(ValueError):
        readback(q, {"portraits": "2", "moves": "0"})


def test_occlusion_discontinuity_and_reappearance():
    for lost in (None, [0.63, 0.51, 0.84, 0.65], [0.4, 0.73, 0.66, 0.97]):
        plan = PLAN | dict(screen=SCREEN | {"20": lost})
        ops, skipped = build(plan, [BASE | dict(last=1), BASE | dict(first=2)])
        assert len(skipped) == 1 and skipped[0]["reason"] == "unreliable_portrait_track"
        assert len(ops) == 1 and ops[0]["start"] == 44
    assert not track(SCREEN, 0, 10)


def test_rejects_unsafe_strength_cross_cut_and_commands():
    for wrong in (
        dict(effect="replace"),
        dict(last=3),
        dict(first=4),
        dict(mix=0.57),
        dict(mix=0.29, effect="soften"),
        dict(lua="x"),
    ):
        with pytest.raises(ValueError):
            build(PLAN, [BASE | wrong])
    with pytest.raises(ValueError):
        build(PLAN, [BASE, BASE])


def test_static_signal_does_not_imply_tracking_or_perception():
    w, h = 200, 350
    image = bytearray([100] * (3 * w * h))
    changed = image.copy()
    for y in range(110, 196):
        changed[y * w + 62 : y * w + 136] = bytes([106] * 74)
    key = [6, 0.5, 0.565, 0.24, 0.135]
    row = metrics(image, changed, w, h, key)
    assert row["background"] == 0 and row["light"] == 6
    proof = evidence("light", [row])
    assert proof["signal"] == "measured" and proof["naturalness"] == "pending"
    assert proof["occlusion"] == "not_tested"
    for k in ("tone", "soften"):
        assert evidence(k, [row])["signal"] == "inconclusive"
    assert evidence("light", [row | dict(background=5)])["signal"] == "inconclusive"
