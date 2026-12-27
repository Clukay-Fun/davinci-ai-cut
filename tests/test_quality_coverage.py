"""Independent body and kept-utterance denominators for the plan-level gate."""

import json
from fractions import Fraction

import pytest

from davinci_ai_cut.edit_orchestrator.coverage import assess_content, build_content
from davinci_ai_cut.fcpxml_builder import build_timeline_map


def make_case(rows, *, script=None, changes=(), extra=(), equivalents=()):
    """Each row is (body line number, segment, timeline frame, text, spoken tokens)."""
    tm = build_timeline_map(Fraction(10), Fraction(30), [(Fraction(4), Fraction(5))])
    cues, tokens, ops = [], [], []
    for index, (line, segment, start, text, heard) in enumerate(rows, 1):
        ids = []
        for frame, word in enumerate(heard, start):
            ids.append(len(tokens))
            t = tm.map_timeline_time(Fraction(frame, 30)).source_time
            tokens.append(
                dict(token_id=ids[-1], video_relative_time=str(t), timestamp_valid=True, text=word)
            )
        stop = start + 30
        cues.append(
            dict(
                index=index,
                line=line,
                segment_index=segment,
                script=text,
                token_ids=ids,
                timeline_start=str(Fraction(start, 30)),
                timeline_end=str(Fraction(stop, 30)),
                start_ms=start * 1000 // 30,
                end_ms=stop * 1000 // 30,
                heard="".join(heard),
            )
        )
        ops.append(
            dict(
                action="fusion.caption",
                cue=index,
                start=start,
                end=stop,
                segment=segment,
                layers=[dict(text=text, start=start)],
            )
        )
    for frame, word in extra:
        tokens.append(
            dict(
                token_id=len(tokens),
                video_relative_time=str(Fraction(frame, 30)),
                timestamp_valid=True,
                text=word,
            )
        )
    report = dict(
        cues=cues,
        differences=list(changes),
        normalized_equivalents=list(equivalents),
        max_gap_ms=800,
    )
    content = build_content(
        script if script is not None else "\n".join(row[3] for row in rows),
        report,
        dict(tokens=tokens),
        tm,
    )
    return json.loads(json.dumps(content)), dict(operations=ops)


def assess(content, plan):
    issues = []
    m = assess_content(content, plan, issues)
    for score in m.values():
        assert score["total"] == sum(
            score[k] for k in ("matched", "unmatched", "unverified", "exempt")
        )
    return m, {i["code"] for i in issues if i["severity"] in {"H", "U"}}


def test_identical_occurrences_are_not_interchangeable_or_extensible():
    c, p = make_case([(1, 0, 0, "继续", "继续"), (2, 0, 60, "继续", "继续")])
    m, blocked = assess(c, p)
    assert not blocked and m["T"]["matched"] == 4 and m["F"]["status"] == "not_applicable"
    second = p["operations"].pop()
    m, blocked = assess(c, p)
    assert "MISSING_TEXT" in blocked and m["T"]["matched"] == 2
    assert m["A"]["unmatched_ids"] == [2, 3]
    p["operations"][0]["end"] = second["end"]
    m, blocked = assess(c, p)
    assert "CAPTION_MISMATCH" in blocked and not m["A"]["matched"]


def test_ambiguous_position_and_empty_inputs_are_not_automatic_success():
    c, p = make_case([(1, 0, 0, "好", "好")], script="好好")
    m, blocked = assess(c, p)
    assert "AMBIGUOUS_SPAN" in blocked and not m["T"]["matched"]
    m, blocked = assess(*make_case([]))
    assert {"NO_BODY", "UNVERIFIED_AUDIO"} <= blocked


def test_same_segment_static_merge_and_unpaired_anchor():
    rows = [(1, 0, 0, "请", "请"), (1, 0, 33, "稍等", "稍等")]
    c, p = make_case(
        rows,
        script="请先稍等",
        changes=[dict(line=1, kind="missing")],
        extra=[(140, "删"), (165, "啊")],
    )
    p["operations"] = [p["operations"][0] | dict(review=1, layers=[dict(text="请先稍等")], end=63)]
    m, blocked = assess(c, p)
    assert m["T"]["matched"] == 4 and m["A"]["matched"] == 3
    assert m["A"]["total"] == 4 and m["A"]["unpaired_ids"] == [4]
    assert {"SCRIPT_DIFFERENCES", "UNVERIFIED_AUDIO"} <= blocked


def test_no_static_merge_across_cut_even_without_a_timeline_gap():
    rows = [(1, 0, 90, "天气", "天气"), (1, 1, 120, "不错", "不错")]
    c, p = make_case(rows, script="天气不错", changes=[dict(line=1, kind="possible_misread")])
    p["operations"] = [p["operations"][0] | dict(review=1, layers=[dict(text="天气不错")], end=150)]
    m, blocked = assess(c, p)
    assert "CAPTION_MISMATCH" in blocked and not m["A"]["matched"]


@pytest.mark.parametrize(
    ("text", "changed"),
    [
        ("净值为−3.5％", "净值为3.5％"),
        ("上限为2%", "上限为2"),
        ("借款10万元", "借款10元"),
        ("小林向小赵付款", "小赵向小林付款"),
        ("5月6日办理", "6月5日办理"),
        ("不要签字", "要签字"),
        ("仅在确认后", "在确认后"),
    ],
)
def test_protected_assertion_uses_exact_original_text(text, changed):
    c, p = make_case([(1, 0, 0, text, [text])])
    p["operations"][0]["layers"][0]["text"] = changed
    m, blocked = assess(c, p)
    assert "MISSING_FACT" in blocked and m["F"]["unmatched"] > 0


def test_ambiguous_polarity_blocks_even_if_body_matches():
    c, p = make_case(
        [(1, 0, 0, "不要签字", "要签字")], changes=[dict(line=1, kind="possible_misread")]
    )
    m, blocked = assess(c, p)
    assert m["T"]["matched"] == 4
    assert "UNVERIFIED_FACT" in blocked and m["F"]["unverified"] > 0


def test_equal_number_has_one_kept_anchor_per_spoken_token():
    c, p = make_case(
        [(1, 1, 120, "15元", "十五元")],
        equivalents=[dict(line=1, script="15元", heard="十五元", token_ids=[0, 1, 2])],
    )
    m, blocked = assess(c, p)
    assert not blocked and m["A"]["matched"] == 3 and m["F"]["matched"] == 1
    p["operations"] *= 2
    m, blocked = assess(c, p)
    assert "UNEXPECTED_CAPTION" in blocked and m["T"]["matched"] == 3


@pytest.mark.parametrize(
    ("text", "heard"),
    [
        ("15元", "五十元"),
        ("不会签", "会签"),
        ("2027年", "2028年"),
        ("甲给乙", "乙给甲"),
        ("−3%", "3"),
    ],
)
def test_spoken_conflict_cannot_be_resolved_by_matching_the_script_alone(text, heard):
    c, p = make_case([(1, 0, 0, text, heard)])
    m, blocked = assess(c, p)
    assert m["T"]["matched"] == m["T"]["total"]
    assert not m["A"]["matched"] and m["A"]["unverified"] == len(heard)
    assert "UNVERIFIED_FACT" in blocked and m["F"]["unverified"] > 0


def test_srt_numbers_and_timecodes_are_not_body_content_or_evidence():
    c, p = make_case(
        [(1, 0, 0, "你好", "你好")],
        script="8\r\n00:09:10,000 --> 00:09:12,000\r\n你好\r\n",
    )
    m, blocked = assess(c, p)
    assert not blocked and m["T"]["total"] == 2 and not m["F"]["total"]
    assert c["cues"][0]["start"] == 0
