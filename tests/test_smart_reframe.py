from fractions import Fraction
from types import SimpleNamespace

import pytest

from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.smart_reframe.check import evaluate
from davinci_ai_cut.smart_reframe.moves import plan_moves, screen, zoom
from davinci_ai_cut.smart_reframe.track import frames, subject

TM = SimpleNamespace(source={"display_width": 1080, "display_height": 1920})
CUES = [
    dict(
        cue=i + 1,
        start=10 * i,
        end=10 * i + 10,
        segment=0,
        layers=[dict(y=0.24, size=0.1, zoom=1.08)],
    )
    for i in range(6)
]
TRACK = {str(f): [[0.32 + f * 0.001, 0.5, 0.57 + f * 0.001, 0.64, 0.83]] for f in range(0, 60, 5)}
INTENT = dict(first=1, last=5, scale=1.2, ramp=8, reason="test")


def test_subject_anchored_easing_and_decoded_evidence():
    moves, skipped = plan_moves(CUES, TRACK, [INTENT], TM)
    assert not skipped and len(moves) == 1
    m = moves[0]
    assert m["pivot"] == [0.4675, 0.57]
    assert zoom(m, 0) == zoom(m, 49) == zoom(m, 50) == 1
    assert zoom(m, 4) == 1.1 and zoom(m, 9) == 1.2
    new = screen(TRACK, moves)
    assert new["55"] == subject(TRACK["55"])
    observed = {f: [b + [0.81]] for f, b in new.items()}
    assert evaluate(m, TRACK, observed, 0.3)["observed_scale"] == pytest.approx(1.2)
    with pytest.raises(ValueError, match="缩放"):
        evaluate(m, TRACK, TRACK, 0.3)


@pytest.mark.parametrize(
    "faces",
    [
        [],
        TRACK["10"] * 2,
        [[0.2, 0.55, 0.49, 0.77, 0.4]],
        [[0.27, 0.78, 0.53, 0.91, 0.8]],
        [[0.4, 0.22, 0.62, 0.34, 0.8]],
        [[0.7, 0.4, 0.92, 0.57, 0.93]],
    ],
)
def test_missing_ambiguous_and_unsafe(faces):
    moves, skipped = plan_moves(CUES, TRACK | {"10": faces}, [INTENT], TM)
    assert not moves and skipped[0]["reason"] == "unreliable_subject"


def test_margin_crossing_overlap_and_insufficient_duration():
    high = {k: [[0.36, 0.73, 0.59, 0.88, 0.94]] for k in TRACK}
    assert plan_moves(CUES, high, [INTENT], TM)[1][0]["reason"] == "face_or_caption_margin"
    assert (
        plan_moves(CUES, TRACK, [INTENT | dict(last=1)], TM)[1][0]["reason"]
        == "insufficient_duration"
    )
    for req in [
        INTENT | dict(scale=0.7),
        INTENT | dict(scale=2),
        INTENT | dict(last=7),
        INTENT | dict(zoom=True),
    ]:
        with pytest.raises(ValueError):
            plan_moves(CUES, TRACK, [req], TM)
    with pytest.raises(ValueError, match="重叠"):
        plan_moves(CUES, TRACK, [INTENT, INTENT], TM)
    with pytest.raises(ValueError, match="剪口"):
        plan_moves([*CUES[:4], CUES[4] | dict(segment=1)], TRACK, [INTENT], TM)


def test_sampling_follows_source_cuts_and_includes_edges():
    tm = build_timeline_map(Fraction(4), Fraction(30), [(Fraction(1), Fraction(2))])
    samples = frames(tm)
    assert samples[0] == 0 and samples[29] == 29 and samples[30] == 60 and samples[89] == 119
    assert not set(samples.values()).intersection(range(30, 60))


def test_center_is_neutral_on_return_and_dark_edges_rejected():
    from davinci_ai_cut.smart_reframe.check import check_frame

    a = bytes([120] * 48)
    assert check_frame(a, a, 6, 0, True) == 0
    for b in (a[:-6] + bytes(6), (bytes([120] * 5) + bytes(1)) * 8):
        with pytest.raises(ValueError, match="暗边"):
            check_frame(a, b, 6, 7, False)
    with pytest.raises(ValueError, match="复位"):
        check_frame(a, bytes([104] * 48), 6, 7, True)


def test_rejected_render_retains_proof_and_requires_fresh_inspection(tmp_path, monkeypatch):
    from davinci_ai_cut.edit_orchestrator import driver

    old = dict(
        phase="backup",
        status="stopped",
        error="dark border",
        receipts={"after": {"render": "Complete"}},
        artifacts={"checkpoint": 1, "after": 2},
    )
    monkeypatch.setattr(driver, "current", lambda f: old)
    monkeypatch.setattr(driver, "context", lambda f, s: ())
    monkeypatch.setattr(
        driver,
        "request_for",
        lambda f, s: dict(
            step=s["phase"], request="n", project="p", filename="after", directory="d", exists=True
        ),
    )

    def inspect(q, r):
        assert q == dict(step="inspect", request="n", project="p")
        assert r["same"]

    monkeypatch.setattr(driver, "check_receipt", inspect)
    assert driver.authorize_switch(tmp_path, lambda q: dict(same=True)) == dict(
        project="p", request="n"
    )
    assert old["status"] == "stopped"
    old["job"] = "pending"
    with pytest.raises(ValueError, match="前任务"):
        driver.authorize_switch(tmp_path, lambda _: pytest.fail("must not send"))
