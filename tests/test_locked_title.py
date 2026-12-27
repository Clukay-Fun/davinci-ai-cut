"""Locked user titles never require an invented cue or model-authored replacement."""

from hashlib import sha256
from types import SimpleNamespace

import pytest

from davinci_ai_cut.edit_orchestrator import locked_title, visual
from davinci_ai_cut.edit_orchestrator.plan import _check


def inputs(text):
    # Fingerprint the supplied file, not a reconstructed display string.
    raw = ("\ufeff" + text + "\r\n").encode()
    spec = dict(
        parameters=dict(
            title=dict(
                mode="persistent",
                rows=2,
                center_y=0.85,
                ink="#FFDF00",
                backdrop="band",
                opacity=0.6,
                font_style="handwritten",
            ),
            cards=dict(mode="none"),
            subtitles=dict(font_style="sans", weight="medium", fill="#FFFFFF", accent="#FFFF00"),
        ),
        title_cues=[1, 2],
    )
    return dict(
        locked_title=dict(text=text, sha256=sha256(raw).hexdigest()),
        preferences="改用普通偏好标题",
        cues=[dict(id=1, text="已核对的旧标题", review=False)],
        style_profile=spec,
        profile_sha256="b" * 64,
        title_rows=2,
        card_options=["none"],
    )


def choice():
    return dict.fromkeys(visual.ADAPTATION["properties"], "适配") | dict(
        title=[], card_finish="none"
    )


def test_independent_title_wins_over_registered_cues_and_model(tmp_path, monkeypatch):
    text = "借款2800多万元，公司为何只归还了1200多万元？"
    data = inputs(text)
    tm = SimpleNamespace(
        source={"display_width": 1080, "display_height": 1920},
        fps=30,
        kept_segments=[SimpleNamespace(timeline_start=0, timeline_end=3, source_start=0)],
    )

    def adapt(path, role, brief, request, schema, samples):
        assert request["locked_title"] == data["locked_title"] and request["require_title"] == 1
        assert "verified_whole_rows" not in request
        substitute = dict(fragments=[dict(cue=1, text="已核对")], separator="none")
        with pytest.raises(ValueError):
            _check(choice() | dict(title=[substitute]), schema)
        return choice()

    monkeypatch.setattr(visual, "ask", adapt)
    with pytest.raises(ValueError, match="reference.2"):
        visual.direct_art(tmp_path, data, None, True, tm, "reference.1")
    art, _ = visual.direct_art(tmp_path, data, None, False, tm, "reference.2")
    assert art["locked_title"] == data["locked_title"] and "title_cues" not in art
    plan = dict(
        operations=[dict(cue=1, layers=[dict(text=text)])],
        screen={"0": [0.3, 0.4, 0.5, 0.6]},
        style=art["subtitle"] | dict(accent=art["palette"]["accent"]),
        intent=dict(cards=[]),
    )
    visual.apply(plan, tm, art)
    (head,) = plan["headlines"]
    assert (head["action"], head["start"], head["end"]) == ("fusion.headline", 0, 90)
    assert [row["text"] for row in head["lines"]] == [
        "借款2800多万元，",
        "公司为何只归还了1200多万元？",
    ]
    body = "公司收到2800多万元借款，却仅归还了1200多万元。"
    assert not locked_title.conflicts(text, body)
    assert locked_title.conflicts(text.replace("1200", "2800"), body) == ["TITLE_AMOUNT_CONFLICT"]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_preserve_authored_line_break_and_space(newline):
    lines = [" 甲方的 30 万元，谁", "来 归还？ "]
    text = newline.join(lines)
    art = visual.compile_art(choice(), inputs(text))
    assert art["locked_title"]["text"] == text
    assert [row["text"] for row in visual.resolve_rows(art, {})] == lines
    assert locked_title.display_text(text) == "".join(lines)
    with pytest.raises(ValueError):
        locked_title.layout(text, 1, None)
    art["title"][0]["fragments"][0]["text"] = lines[0].strip()
    with pytest.raises(ValueError, match="锁定标题"):
        visual.resolve_rows(art, {})


@pytest.mark.parametrize(
    "bad",
    [
        "\n首行",
        "甲\r乙",
        "甲\n\n乙",
        "甲\n乙\n丙",
        "甲\u202e乙",
        "转账1,400多万\n元",
        "借款30 \n万元",
        "甲" * 50,
    ],
)
def test_unsafe_or_impossible_layout_fails_closed(bad):
    with pytest.raises(ValueError):
        visual.compile_art(choice(), inputs(bad))


def test_reject_unknown_fields_forged_quotes_and_changed_rows():
    data = inputs("说清楚，谁该还钱？")
    with pytest.raises(ValueError):
        visual.compile_art(choice() | dict(locked_title=data["locked_title"]), data)
    with pytest.raises(ValueError):
        visual.compile_art(choice() | dict(title=[dict(fragments=[])]), data)
    art = visual.compile_art(choice(), data)
    with pytest.raises(ValueError):
        visual.resolve_rows(art | dict(title_cues=[1, 2]), {})
    art["title"][0]["fragments"][0]["cue"] = 1
    with pytest.raises(ValueError):
        visual.resolve_rows(art, {})


@pytest.mark.parametrize(
    ("title", "body", "kind"),
    [
        ("甲欠乙三十万元", "甲欠乙九万元", "AMOUNT"),
        ("甲支付三十万元", "甲支付300,000元", None),
        ("1月3日到期", "2026年1月2日到期", "DATE"),
        ("甲已还款", "甲尚未还款", "NEGATION"),
        ("甲方无罪", "甲方有罪", "NEGATION"),
        ("乙方向甲方转账", "甲方向乙方转账", "RELATION"),
        ("主播打赏用户", "用户打赏主播", "RELATION"),
        ("母亲向女儿转账", "女儿向母亲转账", "RELATION"),
        ("原告起诉被告", "被告起诉原告", "RELATION"),
        ("王某借给李某", "李某借给王某", "RELATION"),
        ("甲未还款", "乙已还款", None),
        ("甲支付三万元", "乙支付五万元", None),
        ("甲向乙借款", "甲借给乙", "RELATION"),
        ("甲向乙借款", "乙借给甲", None),
        ("隐私保护的三个提醒", "销售方应承担责任。", None),
        ("还款30万元", "借款50万元", None),
    ],
)
def test_only_comparable_conflicts(title, body, kind):
    assert locked_title.conflicts(title, body) == ([f"TITLE_{kind}_CONFLICT"] if kind else [])
