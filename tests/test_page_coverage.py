"""Exercise real alignment and page layout against immutable source denominators."""

import pytest

from davinci_ai_cut.edit_orchestrator.coverage import assess_content
from test_local_captions import STYLE, aligned, compile_plan


def _case(tmp_path, script, spoken, **options):
    source = aligned(script, spoken, **options)
    plan = compile_plan(tmp_path, script, source, STYLE)
    assert plan["schema_version"] == "2.9"
    return source[0], plan


def _check(content, plan):
    issues = []
    scores = assess_content(content, plan, issues)
    for score in scores.values():
        assert score["total"] == sum(
            score[k] for k in ("matched", "unmatched", "unverified", "exempt")
        )
    return scores, {i["code"]: i["severity"] for i in issues}


def test_split_pages_never_credit_siblings_or_erase_the_denominator(tmp_path):
    words = "这份材料需要按照区域准备核对完成后提交申请之后请耐心等待结果通知"
    content, plan = _case(tmp_path, words, words)
    assert len(content["cues"]) == 1
    ops = plan["operations"]
    assert len(ops) > 1 and all(o["origin"] == 1 for o in ops)
    full, issues = _check(content, plan)
    assert not issues
    assert full["T"]["matched"] == full["A"]["matched"] == len(words)
    for op in ops:
        # The independent OCR pass supplies only the pages with stable pixel evidence.
        part, issues = _check(content, plan | dict(operations=[op]))
        assert issues["MISSING_TEXT"] == "H"
        assert part["T"]["matched"] == part["A"]["matched"] == len(op["token_ids"])
        assert part["A"]["total"] == len(words)
        assert part["T"]["missing_pages"] == [o["cue"] for o in ops if o is not op]
        assert part["T"]["missing_cues"] == [1]
    repeated, issues = _check(content, plan | dict(operations=ops + [ops[-1]]))
    assert issues["UNEXPECTED_CAPTION"] == "H" and repeated == full
    downgraded, issues = _check(content, plan | dict(schema_version="2.8"))
    assert issues["CAPTION_SCHEMA"] == "H" and not downgraded["T"]["matched"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "cue-21"),
        ("origin", 2),
        ("span", [0, 2]),
        ("span_ids", [[2, 0, 6]]),
        ("token_ids", [0, 1, 2]),
        ("start", 1),
        ("end", 18),
        ("segment", 1),
        ("evidence_frames", [1, 18]),
        ("text", "付款50元。"),
        ("size", 0.04),
    ],
)
def test_forged_page_loses_original_occurrence_and_fact(tmp_path, field, value):
    content, plan = _case(tmp_path, "付款15元。", "付款十五元")
    (op,) = plan["operations"]
    good, issues = _check(content, plan)
    assert not issues and good["F"]["matched"]
    if field in {"text", "size"}:
        op["layers"][0][field] = value
    else:
        op[field] = value
    bad, issues = _check(content, plan)
    assert issues["CAPTION_MISMATCH"] == issues["MISSING_FACT"] == "H"
    assert all(not s["matched"] for s in bad.values())


def test_ordinary_homophone_requires_static_original_and_two_anchors(tmp_path):
    content, plan = _case(tmp_path, "请在门口等候。", "请再门口等候")
    scores, issues = _check(content, plan)
    assert issues == {"SCRIPT_CORRECTION": "W"}
    assert scores["A"]["matched"] == 6
    (op,) = plan["operations"]
    assert op["review"] and content["tokens"][1]["text"] == "再"
    op["layers"][0]["highlight"] = 1
    assert _check(content, plan)[1]["CAPTION_MISMATCH"] == "H"
    content, plan = _case(tmp_path, "请在门口等候。", "请到门口等候")
    scores, issues = _check(content, plan)
    assert issues["SCRIPT_DIFFERENCES"] == "U" and scores["A"]["unverified_ids"] == [1]


def test_fact_conflict_leaves_a_local_gap_with_original_denominators(tmp_path):
    content, plan = _case(tmp_path, "本次请先核对合同。要付15元。", "本次请先核对合同要付五十元")
    scores, issues = _check(content, plan)
    assert issues["MISSING_FACT"] == "H" and issues["UNVERIFIED_AUDIO"] == "U"
    assert scores["T"]["matched"] == len("本次请先核对合同")
    assert scores["A"]["total"] == len("本次请先核对合同要付五十元")
    assert scores["T"]["missing_cues"] == [1]


def test_correction_does_not_clear_its_protected_context_or_taint_the_next_one(tmp_path):
    content, plan = _case(
        tmp_path, "请再出发，别着急。请不要签字。", "请在出发别着急请不要签字", width=5
    )
    scores, issues = _check(content, plan)
    assert issues["UNVERIFIED_FACT"] == "U"
    assert "SCRIPT_CORRECTION" not in issues
    assert scores["F"]["unverified_ids"] == [0] and scores["F"]["matched"] == 1
    assert scores["A"]["unverified_ids"] == [1]


@pytest.mark.parametrize(("script", "spoken"), [("请再转钱", "请在转钱"), ("请在转钱", "请再转钱")])
def test_same_sound_can_change_the_number_of_transactions(tmp_path, script, spoken):
    content, plan = _case(tmp_path, script, spoken)
    scores, issues = _check(content, plan)
    assert issues["SCRIPT_DIFFERENCES"] == "U" and "SCRIPT_CORRECTION" not in issues
    assert scores["A"]["unverified_ids"] == [1]


@pytest.mark.parametrize(
    ("script", "spoken", "times", "cuts"),
    [
        ("请不要转账", "请不要转账", [0, 400, 2000, 2200, 2400], []),
        ("请不要转账", "请不要转账", [0, 400, 2000, 2200, 2400], [(1000, 2000)]),
        ("打赏50多万元", "打赏五十多万元", [0, 180, 360, 540, 2000, 2200, 2400], [(1000, 2000)]),
    ],
)
def test_inherited_split_of_protected_text_is_unverified(script, spoken, times, cuts):
    content, *_ = aligned(script, spoken, times=times, cuts=cuts)
    assert len(content["cues"]) == 2
    scores, issues = _check(content, dict(schema_version="2.9", style=STYLE, operations=[]))
    assert issues["PROTECTED_BOUNDARY"] == issues["UNVERIFIED_FACT"] == "U"
    assert issues["MISSING_TEXT"] == issues["MISSING_AUDIO_CAPTIONS"] == "H"
    assert scores["F"]["total"] == scores["F"]["unverified"] > 0


def test_contiguous_merge_uses_both_cues_and_rejects_cross_cut(tmp_path):
    text = "银行转账不能作废"
    content, plan = _case(tmp_path, text, text, width=3)
    assert len(content["cues"]) == 2 and len(plan["operations"]) == 1
    scores, issues = _check(content, plan)
    assert not issues and scores["A"]["matched"] == len(text)
    cut, plan2 = _case(
        tmp_path,
        text,
        text,
        times=[0, 200, 400, 600, 1800, 2000, 2200, 2400],
        cuts=((800, 1800),),
    )
    assert len(plan2["operations"]) == 2 and not _check(cut, plan2)[1]
    assert _check(cut, plan)[1]["CAPTION_MISMATCH"] == "H"
