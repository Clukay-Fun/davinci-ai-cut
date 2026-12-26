from contextlib import nullcontext
from copy import deepcopy
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import pytest

from davinci_ai_cut.edit_orchestrator import sequence
from davinci_ai_cut.fcpxml_builder import build_timeline_map


@pytest.fixture
def helper(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import verify_visual_reopen

    return verify_visual_reopen


def test_recompile_only_quote_and_push(helper, monkeypatch):
    tm = build_timeline_map(
        Fraction(6), Fraction(30), [], source=dict(display_width=1080, display_height=1920)
    )
    ops = [
        dict(
            cue=i + 1,
            start=i * 90,
            end=i * 90 + 80,
            review=0,
            segment=0,
            layers=[dict(text=text, y=0.2, size=0.1, zoom=1)],
        )
        for i, text in enumerate(("共计30万元", "收款人"))
    ]

    def design(bundle, tm, run, baseline, style):
        return dict(run_id=run, baseline=baseline, operations=deepcopy(ops))

    monkeypatch.setattr(sequence, "design", design)
    track = {str(f): [[0.35, 0.51, 0.61, 0.64, 0.92]] for f in sequence.frames(tm)}
    intent = dict(
        style={},
        moves=[dict(first=2, last=2, ramp=12, scale=1.06, reason="关注问题")],
        cards=[
            dict(
                kind="note",
                first=1,
                last=1,
                lines=[dict(cue=1, text="30万元")],
                ink="#FFFFFF",
                paper="#122244",
                accent="#FFCC00",
                asset="",
                reason="金额",
            )
        ],
    )
    plan = sequence.compose({}, tm, "run", "baseline", intent, track)
    ctx = ({}, tm, plan)
    frozen = deepcopy(plan)
    options = dict(card=1, line=1, move=1, extend=2, scale=1.12)
    alt, trial = helper.alternative(ctx, **options)
    assert plan == frozen and plan["operations"] == alt["operations"]
    assert trial["text"] == "共计30万元" and max(k[1] for k in trial["keys"]) == 1.12
    assert [k[0] for k in trial["keys"]] == [k[0] for k in plan["moves"][0]["keys"]]
    for invalid in [dict(extend=3), dict(scale=1.07), dict(scale=2), dict(line=0)]:
        with pytest.raises(ValueError):
            helper.alternative(ctx, **(options | invalid))
    ops[0]["review"] = 1
    with pytest.raises(ValueError):
        helper.alternative(ctx, **options)


def test_trial_checks_both_intervals_and_outside(helper, monkeypatch):
    def verify(values):
        raw = b"".join(chunk.ljust(helper.W * helper.H * 3, bytes(1)) for chunk in values)
        monkeypatch.setattr(helper, "_diff", lambda a, b: nullcontext(BytesIO(raw)))
        return helper.differences(None, None, 7, dict(start=1, end=3), dict(start=4, end=6))

    delta = bytes([96]) * 200
    frames = [b"", delta, delta, b"", delta, delta, b""]
    proof = verify(frames)
    assert proof["title_changed"] == proof["move_changed"] == 2 and proof["control_frames"] == 3
    for i, new in [
        (0, delta),
        (1, b""),
        (2, bytes(1) * (helper.W * helper.H // 3) + delta),
        (6, delta),
    ]:
        damaged = frames.copy()
        damaged[i] = new
        with pytest.raises(ValueError):
            verify(damaged)
    with pytest.raises(ValueError):
        verify(frames[:4] + [b""] * 3)


def test_no_repeat_or_gui_under_lock(tmp_path, helper, monkeypatch):
    import verify_mix_reopen as shared

    from davinci_ai_cut.edit_orchestrator import bridge

    (tmp_path / "visual-intent.json").write_text("{}")
    with pytest.raises(ValueError, match="禁止重复"):
        helper.edit(None, tmp_path, {})

    def task(path):
        return (
            dict(plan="plan"),
            (),
            dict(moves=[{}], cards=[{}], library="local", folder="", project="p"),
        )

    def locked(action, *args):
        assert action == "assess"
        raise bridge.Waiting("locked")

    monkeypatch.setattr(shared, "completed", task)
    monkeypatch.setattr(bridge, "invoke", locked)
    with pytest.raises(bridge.Waiting):
        helper.import_copy(tmp_path, tmp_path, tmp_path / "copy", visual=True)
    assert not (tmp_path / "copy").exists()
