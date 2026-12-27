"""Regression for active phrases crossing rows, source identity and visual timing."""

import copy
import subprocess
from fractions import Fraction

import pytest

from davinci_ai_cut.common.srt import Cue
from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.reference_style.cue_fit import measure, project
from davinci_ai_cut.subtitle_style.captions import _write_on, layout


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    # Two full-width glyphs on row 1 and one centred on row 2. At frame 8, a single
    # phrase is yellow on BOTH lines. Stream 0 deliberately has no colour evidence.
    path = tmp_path_factory.mktemp("cue_fit") / "参考 短语.mp4"
    blank = "color=gray:s=540x960:r=20:d=1"
    paint = (
        ",drawbox=x=204:y=566:w=60:h=26:c=yellow:t=fill:enable='lt(n,8)'"
        ",drawbox=x=276:y=566:w=60:h=26:c=yellow:t=fill:enable='gte(n,8)'"
        ",drawbox=x=240:y=604:w=60:h=26:c=yellow:t=fill:enable='gte(n,8)'"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            blank,
            "-f",
            "lavfi",
            "-i",
            blank + paint,
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-c:v",
            "mpeg4",
            str(path),
        ],
        check=True,
    )
    cues = [Cue(1, Fraction(0), Fraction(1), "去学习")]
    sample = dict(
        caption=dict(
            text="；去学\n习",
            similarity=1,
            min_ocr_confidence=1,
            boxes=[
                [198 / 540, 560 / 960, 342 / 540, 598 / 960],
                [234 / 540, 598 / 960, 306 / 540, 636 / 960],
            ],
        )
    )
    return path, Fraction(20), [sample], cues


def test_measure_uses_selected_stream_and_exact_caption_rows(evidence):
    path, *args = evidence
    facts = measure(path, 1, *args)
    sample = facts["samples"][0]
    assert sample["line_break"] == 2
    assert sample["phrases"] == [dict(end=1, first=0, stop=8), dict(end=3, first=8, stop=20)]
    fit = project(facts)
    assert "去学" not in str(fit) and "first" not in str(fit)
    assert fit["samples"][0]["groups"] == [dict(end=1, progress=0), dict(end=3, progress=4000)]
    assert project(measure(path, 0, *args))["samples"][0]["groups"] == []
    sample["phrases"][1]["first"] = 7
    with pytest.raises(ValueError, match="黄字帧"):
        project(facts)


@pytest.fixture
def target(evidence):
    path, *args = evidence
    fit = project(measure(path, 1, *args))
    tm = build_timeline_map(
        Fraction(5),
        Fraction(30),
        [(Fraction(1), Fraction(3))],
        source={"display_width": 1080, "display_height": 1920},
    )
    cue = dict(
        index=1,
        line=1,
        script="去学习",
        display_text="去\n学习",
        token_ids=[0, 1, 2],
        segment_index=1,
        timeline_start="1/1",
        timeline_end="2/1",
        start_ms=1000,
        end_ms=2000,
    )
    tokens = {
        i: dict(text=ch, timestamp_valid=True, video_relative_time=str(3 + Fraction(offset, 30)))
        for i, (ch, offset) in enumerate(zip("去学习", [0, 18, 28], strict=True))
    }
    report = dict(differences=[], cues=[cue], normalized_equivalents=[], max_gap_ms=800)
    style = dict(
        font="PingFang SC",
        face="Semibold",
        size=0.118,
        spacing=1.065,
        y=0.389,
        plate=0,
        stroke=0.02,
        shadow=1,
        fill="#ffffff",
        accent="#ffff00",
        animated=[1],
        focus=[],
        tracking="active_word",
        cue_fit=fit,
        reason="同文逐词分组",
    )
    return tm, report, tokens, {1: cue["script"]}, style


def test_retime_visual_groups_without_altering_media_or_speech(target):
    _, report, tokens, _, style = target
    saved = copy.deepcopy((report, tokens))
    ops, warnings = layout(*target)
    assert not warnings and (report, tokens) == saved
    assert len(ops) == 1 and (ops[0]["start"], ops[0]["end"]) == (30, 60)
    a, b = ops[0]["layers"]
    assert [a["text"], b["text"]] == ["去学", "习"]
    assert a["x"] == b["x"] == 0.5
    assert a["y"] - b["y"] == pytest.approx(38 / 960, abs=1e-6)
    assert a["reveal"] == [[30, 0.475], [42, 1]] and b["reveal"] == [[42, 1]]
    assert a["active_end"] == b["active_end"] == 60
    # A replacement line of identical length cannot inherit the old grouping.
    tokens[0]["text"] = "来"
    report["cues"][0].update(script="来学习", display_text="来学\n习")
    a, b = layout(*target)[0][0]["layers"]
    assert a["reveal"] == [[30, 0.475], [48, 1]] and b["reveal"] == [[58, 1]]
    style["cue_fit"]["samples"][0]["groups"][-1]["end"] = 2
    with pytest.raises(ValueError, match="样片分组"):
        layout(*target)


def test_intermediate_textplus_boundaries_survive_decimal_serialization():
    from math import ceil

    for n in (6, 7, 9, 11, 12, 128):
        for k in range(n + 1):
            assert _write_on(k, n, {}) == k / n
            value = _write_on(k, n, dict(write_on="interior"))
            if k in (0, n):
                assert value == k / n
            else:
                assert (k - 1) / n < value < k / n
            assert ceil(round(value, 6) * n) == k


def test_reference_never_authorizes_unknown_or_disputed_token_time(target):
    _, report, tokens, _, _ = target
    tokens[2]["timestamp_valid"] = False
    ops, errors = layout(*target)
    assert errors[0]["reason"] == "onset_evidence"
    assert all(not layer["reveal"] for layer in ops[0]["layers"])
    tokens[2]["timestamp_valid"] = True
    report["differences"] = [dict(kind="possible_misread", line=1)]
    ops, errors = layout(*target)
    assert errors[0]["display"] == "static"
    assert all("active_end" not in layer for layer in ops[0]["layers"])
    report["differences"] = []
    tokens[2]["video_relative_time"] = "2"
    with pytest.raises(ValueError, match="剪口"):
        layout(*target)
