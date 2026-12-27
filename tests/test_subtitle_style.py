"""Caption layout, timing, recovery and decoded evidence."""

import copy
import io
from contextlib import contextmanager
from fractions import Fraction

import pytest

from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.subtitle_style import evidence, layout


@pytest.fixture
def case():
    tm = build_timeline_map(
        Fraction(9),
        Fraction(30),
        [(Fraction(1), Fraction(3))],
        source={"display_width": 1080, "display_height": 1920},
    )
    c = dict(
        index=1,
        line=1,
        script="AI，30万元！",
        display_text="AI，\n30万元！",
        token_ids=[0, 1, 2, 3, 4],
        segment_index=1,
        timeline_start="1/1",
        timeline_end="2/1",
        start_ms=1000,
        end_ms=2000,
    )
    tokens = {
        i: dict(text=text, timestamp_valid=True, video_relative_time=str(3 + Fraction(i, 6)))
        for i, text in enumerate(["AI", "三", "十", "万", "元"])
    }
    report = dict(
        differences=[],
        cues=[c],
        normalized_equivalents=[dict(line=1, script="30万元！", token_ids=[1, 2, 3, 4])],
        max_gap_ms=800,
    )
    style = dict(
        font="Source Han Sans SC",
        face="Bold",
        size=0.1,
        y=0.27,
        plate=0.5,
        stroke=0.02,
        shadow=2,
        fill="#ffffff",
        accent="#ffaa00",
        animated=[1],
        focus=[dict(cue=1, word="30万元", zoom=1.1)],
        revision=dict(cue=1, fill="#00ddff"),
        reason="核对金额",
    )
    return tm, report, tokens, {1: c["script"]}, style


def test_caption_kept_segment_and_number(case):
    ops, errors = layout(*case)
    assert not errors and len(ops) == 1
    op = ops[0]
    assert [op["start"], op["end"]] == [30, 60]
    a, b, c = op["layers"]
    assert [a["text"], b["text"], c["text"]] == ["AI，", "30万元", "！"]
    assert a["y"] > b["y"] == c["y"]
    assert b["fill"] == "#ffaa00" and b["zoom"] > 1 and b["highlight"]
    assert [a["start"], b["start"], c["start"]] == [30, 35, 35]
    assert all(not layer["reveal"] for layer in op["layers"])
    case[2][1]["video_relative_time"] = "2"
    with pytest.raises(ValueError, match="剪口"):
        layout(*case)


def test_no_interpolation_at_shared_onsets(case):
    case[1]["cues"][0].update(script="AI很好", display_text="AI很好", token_ids=[0, 1, 2])
    case[2][1].update(text="很")
    case[2][2].update(text="好", video_relative_time="19/6")
    case[4].update(focus=[])
    op = layout(*case)[0][0]
    assert op["layers"][0]["reveal"] == [[30, 0.5], [35, 1.0]]
    case[2][1]["is_fallback_source"] = True
    ops, warnings = layout(*case)
    assert not ops[0]["layers"][0]["reveal"] and warnings[0]["display"] == "static"


def test_active_word_tracks_source_groups_and_hands_off_between_rows(case):
    style = case[-1]
    style.pop("revision")
    style.update(tracking="active_word", size=0.127, y=0.3891)
    with pytest.raises(ValueError, match="跟读强调"):
        layout(*case)
    style.update(focus=[])
    ops, warnings = layout(*case)
    assert not warnings
    upper, lower = ops[0]["layers"]
    assert (upper["text"], lower["text"]) == ("AI，", "30万元！")
    assert upper["y"] - lower["y"] == pytest.approx(0.04, abs=0.0001)
    assert (upper["y"] + lower["y"]) / 2 == pytest.approx(style["y"])
    assert upper["fill"] == lower["fill"] == style["fill"]
    assert upper["reveal"] == [[30, 1]] and lower["reveal"] == [[35, 1]]
    assert upper["active_end"] == lower["start"] == 35
    assert lower["active_end"] == ops[0]["end"] == 60

    # Keep a shared onset together across a break and do not invent a new time.
    case[1]["cues"][0].update(script="AI很好", display_text="AI很\n好", token_ids=[0, 1, 2])
    case[2][1].update(text="很")
    case[2][2].update(text="好", video_relative_time="19/6")
    upper, lower = layout(*case)[0][0]["layers"]
    assert upper["reveal"] == [[30, 2 / 3], [35, 1]] and lower["reveal"] == [[35, 1]]
    assert upper["active_end"] == lower["active_end"] == 60


@pytest.mark.parametrize("reason", ["fallback", "disputed", "static"])
def test_no_tracking_without_reliable_animation(case, reason):
    case[-1].pop("revision")
    case[-1].update(tracking="active_word", focus=[])
    if reason == "fallback":
        case[2][1]["is_fallback_source"] = True
    elif reason == "disputed":
        case[1]["differences"] = [dict(kind="possible_misread", line=1)]
    else:
        case[-1].update(animated=[])
    ops, warnings = layout(*case)
    assert bool(warnings) == (reason != "static")
    assert len(ops) == 1 and ops[0]["review"] == (reason == "disputed")
    for row in ops[0]["layers"]:
        assert row["start"] == 30 and not row["reveal"] and "active_end" not in row


@pytest.mark.parametrize("text", ["AI，不转账！", "AI，300万元！"])
def test_conflict_static_or_omit(case, text):
    c = case[1]["cues"][0]
    case[3][1] = text
    case[1]["differences"] = [dict(kind="possible_misread", line=1)]
    c.update(script="AI，", display_text="AI，", end_ms=1150)
    assert not layout(*case)[0]
    end = c | dict(script=text[-2:], display_text=text[-2:], start_ms=1650, end_ms=2000, index=2)
    case[1]["cues"].append(end)
    ops, warnings = layout(*case)
    assert warnings[0]["display"] == "static"
    assert len(ops) == 1 and ops[0]["review"]
    assert ops[0]["layers"][0]["text"] == text
    assert not ops[0]["layers"][0]["reveal"] and not ops[0]["layers"][0]["highlight"]
    end["segment_index"] = 0
    assert not layout(*case)[0]


def test_style_rejects_unsafe_or_foreign_fields(case):
    for change in (
        dict(font="../font"),
        dict(size=1),
        dict(stroke=False),
        dict(animated=[1, 1]),
        dict(script="rewrite"),
        dict(animated=[7]),
        dict(plate=float("nan")),
    ):
        with pytest.raises(ValueError):
            layout(*case[:-1], case[-1] | change)
    case[-1]["focus"][0]["word"] = "50万元"
    with pytest.raises(ValueError, match="强调"):
        layout(*case)


def test_empty_report_and_overflow(case):
    case[-1].update(focus=[], animated=[])
    case[1]["cues"][0].update(script="字" * 80, display_text="字" * 80)
    ops, warnings = layout(*case)
    assert not ops and warnings[0]["display"] == "omitted"
    case[1]["cues"].clear()
    case[1]["differences"] = [dict(kind="missing", line=1)]
    assert not layout(*case)[0]


def test_decode_requires_change_and_protects_neighbours(monkeypatch, case):
    ops, _ = layout(*case)
    op = copy.deepcopy(ops[0])
    layer = op["layers"][1]
    layer["start"] = 1
    op["end"] = 2
    plan = dict(style=case[-1], operations=[op])
    blank = bytes(evidence.W * evidence.H * 3)
    frames = [blank] * 3

    @contextmanager
    def fake(a, b):
        yield io.BytesIO(b"".join(frames))

    monkeypatch.setattr(evidence, "_diff", fake)
    with pytest.raises(ValueError, match="稳定帧"):
        evidence.compare(None, None, plan, 3, revision=True)
    changed = bytearray(blank)
    x, y, _, _ = evidence._bounds(layer)
    at = evidence.W * evidence.H + y * evidence.W + x
    changed[at : at + 7] = bytes([255]) * 7
    frames[1] = bytes(changed)
    result = evidence.compare(None, None, plan, 3, revision=True)
    assert result["control_frames"] == 2 and result["control_max"] == 0
    frames[2] = bytes([255]) * len(blank)
    with pytest.raises(ValueError, match="区间外"):
        evidence.compare(None, None, plan, 3, revision=True)


def test_admitted_plan_recomputed_and_optional_revision(case, tmp_path):
    import json

    from davinci_ai_cut.subtitle_style import design
    from davinci_ai_cut.subtitle_style.captions import validate_captions

    tm, report, tokens, lines, style = case
    for i, entry in tokens.items():
        entry["token_id"] = i
    data = dict(
        alignment=json.dumps(report),
        script=lines[1],
        transcript=json.dumps(dict(tokens=list(tokens.values()))),
    )
    paths = {}
    for name, value in data.items():
        path = tmp_path / name
        path.write_text(value)
        paths[name] = str(path)
    args = paths, tm, "a" * 32, "f" * 64
    valid = design(*args, style)
    assert validate_captions(valid, *args) == valid
    for change in (dict(start=1), dict(action="shell"), dict(layers=[])):
        invalid = valid | dict(operations=[valid["operations"][0] | change])
        with pytest.raises(ValueError, match="字幕计划"):
            validate_captions(invalid, *args)
    style.pop("revision")
    style.update(animated=[], focus=[])
    assert "revision" not in design(*args, style)["style"]
