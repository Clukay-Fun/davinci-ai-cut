"""Camera signal and native Color safety boundaries."""

from fractions import Fraction

import pytest

from davinci_ai_cut.color_grade.grade import (
    NEUTRAL,
    measure,
    operations,
    transform,
    verify_readback,
)
from davinci_ai_cut.edit_orchestrator import bridge, driver, store
from davinci_ai_cut.fcpxml_builder import build_timeline_map


def test_signal_neutrals_dark_light_and_mixed():
    bright = bytes([221, 218, 210])
    dark = bytes([2, 3, 1])
    warm = bytes([247, 128, 33])
    assert measure(bright * 1024)["neutral_rgb"] == [221, 218, 210]
    assert measure(dark * 1024)["shadows"] == 1024
    assert measure(bytes([255]) * 3072)["highlights"] == 1024
    mixed = measure((dark + warm) * 512)
    assert mixed["neutral_rgb"] is None
    assert mixed["luma"][0] < 5 and mixed["luma"][2] > 100
    assert transform(bright, NEUTRAL) == list(bright)
    assert transform(bright, NEUTRAL | dict(slope=[0.99, 1, 1.01])) == [219, 218, 212]


def test_closed_plan_and_noop():
    tm = build_timeline_map(Fraction(4), Fraction(30), [(Fraction(1), Fraction(2))])
    keep = NEUTRAL | dict(segment=0, reason="保持")
    op = keep | dict(segment=1, slope=[0.99, 1, 1.01], reason="纠正亮部偏色")
    good = operations(tm, "a" * 32, dict(grades=[keep, op]))
    assert len(good) == 1 and good[0]["segment"] == 1
    assert (good[0]["start"], good[0]["end"]) == (30, 90)
    for values in (
        [keep],
        [op, op],
        [op | dict(segment=2)],
        [op | dict(power=[1, 2])],
        [op | dict(slope=[False, 1, 1])],
        [op | dict(offset=[1, 0, 0])],
        [op | dict(path="look.drx")],
        [op | dict(saturation=float("nan"))],
    ):
        with pytest.raises(ValueError):
            operations(tm, "b" * 32, dict(grades=values))


def test_color_identity_and_actual_channels():
    color = NEUTRAL | dict(index=2, label="label", power=[1, 0.99, 1])
    q = dict(colors=[color], enabled=True)
    ids = ["one", "media", "two", "media"]
    row = "two|label|true|1 1 1|0 0 0|1 0.99 1|1"
    verify_readback(q, dict(colors=row), ids)
    for old, new in [
        ("two", "one"),
        ("label", "other"),
        ("true", "false"),
        ("0.99", "1"),
        ("0 0 0", "0 0"),
    ]:
        with pytest.raises(ValueError):
            verify_readback(q, dict(colors=row.replace(old, new)), ids)


def test_switch_requires_completed_and_idle_task(monkeypatch, tmp_path):
    s = {"phase": "prepare", "status": "waiting"}
    monkeypatch.setattr(store, "current", lambda _: s)
    monkeypatch.setattr(driver, "current", lambda _: s)
    with pytest.raises(ValueError, match="尚未完成"):
        driver.authorize_switch(tmp_path, lambda _: pytest.fail("active"))
    s.update(phase="done", status="verified", proof=dict(frames=25), receipts={"after": {}})
    monkeypatch.setattr(driver, "context", lambda *_: ())
    monkeypatch.setattr(
        driver, "request_for", lambda *_: dict(job="id", directory="dir", filename="x")
    )

    def busy(q):
        assert q == dict(step="inspect")
        return dict(error="busy")

    with pytest.raises(bridge.Waiting):
        driver.authorize_switch(tmp_path, busy)
