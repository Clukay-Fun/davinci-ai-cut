"""Phase C: real V1 alignment of synthetic words, no actual media or recognition."""

import json
from fractions import Fraction
from itertools import pairwise

import pytest

from davinci_ai_cut.edit_orchestrator.baseline import digest
from davinci_ai_cut.edit_orchestrator.coverage import build_content
from davinci_ai_cut.subtitle_align import align_script
from davinci_ai_cut.subtitle_style.captions import design as legacy_design
from davinci_ai_cut.subtitle_style.local import design, pages
from test_subtitle_align import _inputs

STYLE = dict(
    font="Source Han Sans SC",
    face="Medium",
    size=0.12,
    y=0.39,
    plate=0,
    stroke=0.025,
    shadow=3,
    fill="#ffffff",
    accent="#ffff00",
    animated=[],
    focus=[],
    reason="核对原文",
)


def aligned(script, heard, *, width=0, **options):
    transcript, tm = _inputs(heard, **options)
    _, report = align_script(script, transcript, tm, max_line_width=width)
    content = build_content(script, report, transcript, tm, local=True)
    return content, tm, transcript, report


def compile_plan(tmp_path, script, source, style):
    _, tm, transcript, report = source
    tm.source.update(display_width=1080, display_height=1920)
    bundle = {role: tmp_path / role for role in ("script", "transcript", "alignment")}
    bundle["script"].write_text(script)
    bundle["transcript"].write_text(json.dumps(transcript))
    bundle["alignment"].write_text(json.dumps(report))
    return design(bundle, tm, "run", "base", style)


def test_isolated_correction_static_only_locally(tmp_path):
    script = "请在这里等待。稍后出发。"
    source = aligned(
        script, "请再这里等待稍后出发", times=[0, 120, 240, 360, 480, 600, 1600, 1720, 1840, 1960]
    )
    visible, warnings = pages(source[0], STYLE)
    assert [(c["script"], c["review"]) for c in visible] == [
        ("请在这里等待。", True),
        ("稍后出发。", False),
    ]
    assert warnings[0]["reason"] == "script_correction"
    plan = compile_plan(tmp_path, script, source, STYLE | dict(animated=[2]))
    first, second = plan["operations"]
    assert first["review"] == 1 and first["span_ids"] == [[1, 0, 7]]
    assert all(
        not x["reveal"] and not x["highlight"] and "active_end" not in x for x in first["layers"]
    )
    assert second["evidence_frames"] == [second["layers"][0]["reveal"][-1][0], second["end"] - 1]
    with pytest.raises(ValueError, match="争议字幕"):
        compile_plan(tmp_path, script, source, STYLE | dict(animated=[1]))


@pytest.mark.parametrize(
    ("script", "heard"),
    [
        ("不要转账", "要转账"),
        ("要转账", "不要转账"),
        ("转账50万元", "转账五万元"),
        ("次月付款", "本月付款"),
        ("林某给赵某付款", "赵某给林某付款"),
        ("打赏十万美元", "打赏十万港元"),
    ],
)
def test_protected_clause_cannot_leave_a_reversed_fragment(script, heard):
    content, *_ = aligned(f"请走柜台，{script}。明日休息。", f"请走柜台{heard}明日休息")
    visible, warnings = pages(content, STYLE)
    assert [c["script"] for c in visible] == ["请走柜台，", "明日休息。"]
    assert any(w["reason"] == "fact_conflict" for w in warnings)


def test_no_merge_over_a_removed_interval():
    content, tm, *_ = aligned(
        "去银行，先核对", "去银行先核对", cuts=[(1000, 2000)], times=[0, 400, 800, 2000, 2200, 2400]
    )
    visible, _ = pages(content, STYLE)
    assert [c["segment_index"] for c in visible] == [0, 1]
    for c in visible:
        a, b = Fraction(c["source_start"]), Fraction(c["source_end"])
        assert not tm.deleted_ranges(a, b)
        assert tm.map_timeline_time(Fraction(c["timeline_start"])).source_time == a


def test_split_word_join_only_at_the_same_exact_boundary():
    content, *_ = aligned("大家一起去银行转账结清费用", "大家一起去银行转账结清费用", width=8)
    original = content["cues"]
    assert len(original) == 1
    c = original[0]
    split = c["token_ids"].index(8)
    t = content["tokens"][split]
    content["cues"] = [
        c
        | dict(
            script=c["script"][:split],
            token_ids=c["token_ids"][:split],
            span=[0, split],
            end=t["frame"],
            timeline_end=t["timeline_time"],
        ),
        c
        | dict(
            index=2,
            script=c["script"][split:],
            token_ids=c["token_ids"][split:],
            span=[split, len(c["script"])],
            start=t["frame"],
            timeline_start=t["timeline_time"],
        ),
    ]
    visible, _ = pages(content, STYLE)
    assert len(visible) == 1 and visible[0]["token_ids"] == c["token_ids"]
    assert "转账" in visible[0]["display_text"]
    content["cues"][0]["timeline_end"] = str(Fraction(t["timeline_time"]) - Fraction(1, 200))
    visible, warnings = pages(content, STYLE)
    assert not visible and warnings[0]["reason"] == "protected_boundary"


@pytest.mark.parametrize("cuts", [(), ((1000, 2000),)])
@pytest.mark.parametrize(
    ("script", "heard", "times"),
    [
        ("请不要转账", "请不要转账", [0, 400, 2000, 2200, 2400]),
        ("打赏50多万元", "打赏五十多万元", [0, 180, 360, 540, 2000, 2200, 2400]),
        ("打赏十万美元", "打赏十万美元", [0, 180, 360, 540, 2000, 2200]),
        ("打赏十万港元", "打赏十万港元", [0, 180, 360, 540, 2000, 2200]),
        ("请去银行转账", "请去银行转账", [0, 200, 400, 600, 800, 2000]),
    ],
)
def test_no_unsafe_fragment_across_speech_gap_or_cut(tmp_path, cuts, script, heard, times):
    source = aligned(script, heard, times=times, cuts=cuts)
    content = source[0]
    assert len(content["cues"]) == 2
    visible, warnings = pages(content, STYLE)
    assert not visible
    conflict = next(w for w in warnings if w["reason"] == "protected_boundary")
    assert conflict["boundary"] == content["cues"][0]["span"][1]
    assert conflict["span"] == [0, len(script)]
    with pytest.raises(ValueError, match="受保护短语无法安全合页，第 1 行"):
        compile_plan(tmp_path, script, source, STYLE)


def test_split_negation_preserves_unrelated_phrases():
    content, *_ = aligned(
        "请先核对。请不要转账。明天再来。",
        "请先核对请不要转账明天再来",
        times=[0, 100, 200, 300, 400, 500, 2000, 2100, 2200, 2300, 2400, 2500, 2600],
        cuts=((1000, 2000),),
    )
    visible, warnings = pages(content, STYLE)
    assert [c["script"] for c in visible] == ["请先核对。", "明天再来。"]
    assert [c["segment_index"] for c in visible] == [0, 1]
    assert warnings[0]["span"] == [5, 11]


def test_contiguous_negation_and_predicate_share_one_page():
    text = "请大家务必记住不要向陌生人转账以免上当受骗"
    content, *_ = aligned(text, text, width=9)
    assert len(content["cues"]) == 2
    visible, warnings = pages(content, STYLE)
    assert len(visible) == 1 and not warnings
    assert "不要向陌生人转账" in visible[0]["display_text"]
    assert visible[0]["script"] == text


def test_long_script_uses_true_onsets_without_excessive_shrinking(tmp_path):
    script = "请认真核实对方身份，再仔细确认30万元收款账号，完成之后及时向家人说明情况。"
    source = aligned(
        script, "请认真核实对方身份再仔细确认三十万元收款账号完成之后及时向家人说明情况", offset=60
    )
    content = source[0]
    assert len(content["cues"]) == 1
    visible, warnings = pages(content, STYLE)
    assert len(visible) > 1 and not warnings and "".join(p["script"] for p in visible) == script
    assert [i for p in visible for i in p["token_ids"]] == content["cues"][0]["token_ids"]
    assert all(
        a["end"] == b["start"] and a["timeline_end"] == b["timeline_start"]
        for a, b in pairwise(visible)
    )
    assert all(p["start"] == content["tokens"][p["token_ids"][0]]["frame"] for p in visible)
    assert all(len(p["display_text"].splitlines()) <= 2 for p in visible)
    assert any("30万元" in p["display_text"] for p in visible)
    plan = compile_plan(
        tmp_path, script, source, STYLE | dict(animated=[p["index"] for p in visible])
    )
    assert min(layer["size"] for op in plan["operations"] for layer in op["layers"]) >= 0.096
    assert not pages(content, STYLE | dict(size=0.04))[0]


def test_shared_onset_cannot_be_sliced_to_manufacture_more_pages():
    text = "文字过长缺乏可靠的分页时刻" * 4
    content, *_ = aligned(text, text, times=[50] * len(text))
    assert len(content["cues"]) == 1
    visible, warnings = pages(content, STYLE)
    assert not visible and warnings[0]["reason"] == "no_readable_layout"


def test_registered_visual_progress_requires_whole_matching_occurrence(tmp_path):
    text = "请先核对"
    source = aligned(text, text, times=[10, 200, 420, 640])
    sample = dict(
        cue=1,
        length=4,
        signature=digest(text),
        line_break=2,
        groups=[dict(end=2, progress=0), dict(end=4, progress=2000)],
    )
    fit = dict(version="1.0", samples=[sample], max_width=0.8, line_step=0.04, wrap_em=11)
    style = STYLE | dict(tracking="active_word", cue_fit=fit, animated=[1])
    (page,), warnings = pages(source[0], style)
    assert not warnings and page["display_text"] == "请先\n核对"
    op = compile_plan(tmp_path, text, source, style)["operations"][0]
    bundle = {role: tmp_path / role for role in ("script", "transcript", "alignment")}
    old = legacy_design(bundle, source[1], "run", "base", style)["operations"][0]
    assert op["layers"] == old["layers"]
    cue = source[0]["cues"][0]
    for key in ("start", "end", "token_ids", "timeline_start", "timeline_end"):
        assert page[key] == cue[key]
    # profile.py removes groups for a different source even with identical text.
    for other, phrases in [(text, []), ("请先确认", sample["groups"])]:
        current = aligned(other, other, times=[10, 200, 420, 640])
        foreign = style | dict(cue_fit=fit | dict(samples=[sample | dict(groups=phrases)]))
        actual = compile_plan(tmp_path, other, current, foreign)["operations"][0]
        assert len(actual["layers"]) == 1
        assert [at for at, _ in actual["layers"][0]["reveal"]] == [
            t["frame"] for t in current[0]["tokens"]
        ]


@pytest.mark.parametrize(
    "text, spoken",
    [
        ("他的母亲答应了", "他的父亲答应了"),
        ("母亲向女儿转账", "女儿向母亲转账"),
        ("妈妈是担保人", "姐姐是担保人"),
        ("原告起诉被告", "被告起诉原告"),
    ],
)
def test_disputed_parties_never_leave_a_misleading_predicate(text, spoken):
    content, *_ = aligned(text + "。请核实。", spoken + "请核实")
    visible, warnings = pages(content, STYLE)
    assert [p["script"] for p in visible] == ["请核实。"]
    assert any(w["reason"] == "fact_conflict" for w in warnings)
