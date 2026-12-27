"""Whole-film choices, independent critique, and the video-only title carrier."""

import subprocess
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

import pytest

from davinci_ai_cut.edit_orchestrator import driver, headline, review, sequence, visual
from davinci_ai_cut.edit_orchestrator.plan import _check
from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.visual_insert.cards import cards

TM = build_timeline_map(
    Fraction(7),
    Fraction(30),
    [(Fraction(3), Fraction(4))],
    source={"display_width": 1080, "display_height": 1920},
)
CUES = {
    i: dict(
        cue=i, start=(i - 1) * 90, end=i * 90, segment=i - 1, review=False, layers=[dict(text=t)]
    )
    for i, t in enumerate(("请家长核实汇款", "一共需要30万元"), 1)
}
ROW = dict(
    fragments=[dict(cue=1, text="核实汇款")],
    separator="none",
    font="Source Han Serif SC",
    face="Bold",
    ink="#232528",
    size=0.11,
    x=0.5,
    y=0.84,
)
ART = dict(
    theme="核实汇款",
    audience="家长",
    genre="法律口播",
    direction="保留浅墙",
    palette=dict(primary="#232528", secondary="#FFFFFF", accent="#FFDD88"),
    subtitle=dict(font="Source Han Sans SC", face="Regular", fill="#FFFFFF"),
    title_strategy="提示行动",
    title=[ROW],
    hierarchy="主题优先",
    card_strategy="不重复金额",
    card_finish="none",
    composition="避开头部",
    motion="静态",
    exclusions="去除装饰",
    phone="轻描边",
)


def test_whole_film_title_crosses_edit_without_changing_cues(monkeypatch):
    def captions(*args):
        return dict(style=args[-1], operations=deepcopy(list(CUES.values())))

    monkeypatch.setattr(sequence, "design", captions)
    track = {str(f): [[0.34, 0.5, 0.61, 0.63, 0.95]] for f in sequence.frames(TM)}
    intent = dict(style=ART["subtitle"] | dict(accent="#FFDD88"), moves=[], cards=[], art=ART)
    plan = sequence.compose({}, TM, "task", "base", intent, track)
    assert plan["schema_version"] == "2.8" and plan["operations"] == list(CUES.values())
    (title,) = plan["headlines"]
    assert (title["action"], title["start"], title["end"]) == ("fusion.headline", 0, 180)
    assert title["lines"][0]["text"] == "核实汇款" and not plan["cards"]
    assert {0, 89, 90, 179} <= set(review.sample(plan, TM, ()))
    title["end"] -= 1
    with pytest.raises(ValueError, match="合成指令"):
        sequence.validate_sequence(plan, {}, TM, "task", "base")
    wrong = intent | dict(style=intent["style"] | dict(face="Bold"))
    with pytest.raises(ValueError, match="字幕与全片方案"):
        sequence.compose({}, TM, "task", "base", wrong, track)


def test_title_optional_but_strategy_required_and_layout_reserved():
    no_title = ART | dict(title=[])
    assert visual.resolve_rows(no_title, CUES) == []
    with pytest.raises(ValueError):
        visual.resolve_rows(no_title, CUES, required=True)
    for invalid in (
        {k: v for k, v in ART.items() if k != "title_strategy"},
        ART | dict(card_finish="panel"),
        ART | dict(title=[ROW, ROW | dict(y=0.85)]),
        ART | dict(title=[ROW | dict(x=0.18, size=0.15)]),
    ):
        with pytest.raises(ValueError):
            visual.resolve_rows(invalid, CUES)


def test_reject_misleading_number_dispute_and_reassembled_full_subtitle():
    for cue, text in ((2, "30万"), (2, "0万元"), (2, "20万元"), (1, "请家长核实汇款")):
        row = ROW | dict(fragments=[dict(cue=cue, text=text)])
        with pytest.raises(ValueError):
            visual.resolve_rows(ART | dict(title=[row]), CUES)
    first = ROW | dict(fragments=[dict(cue=1, text="请家长")], y=0.91, size=0.08)
    with pytest.raises(ValueError, match="重复"):
        visual.resolve_rows(ART | dict(title=[first, ROW]), CUES)
    with pytest.raises(ValueError):
        visual.resolve_rows(ART, CUES | {1: CUES[1] | dict(review=True)})


def test_quoting_two_real_numbers_cannot_invent_a_larger_amount():
    cues = {
        1: dict(review=False, layers=[dict(text="共有3名同学")]),
        2: dict(review=False, layers=[dict(text="合计支付20万元")]),
    }
    row = ROW | dict(fragments=[dict(cue=1, text="3"), dict(cue=2, text="20万元")])
    with pytest.raises(ValueError, match="标题拼接"):
        visual.resolve_rows(ART | dict(title=[row]), cues)
    (safe,) = visual.resolve_rows(ART | dict(title=[row | dict(separator="bar")]), cues)
    assert safe["text"] == "3｜20万元"


def test_omit_repeated_card_but_allow_earlier_evidence():
    card = dict(
        kind="note",
        first=2,
        last=2,
        asset="",
        lines=[dict(cue=2, text="30万元")],
        ink="#222222",
        paper="#FFFFFF",
        accent="#FFDD88",
        reason="提醒核对",
    )
    plan = dict(
        operations=list(CUES.values()),
        screen={"100": [0.36, 0.51, 0.63, 0.64]},
        intent=dict(art=ART | dict(title=[], card_finish="type"), cards=[card]),
    )
    ops, skipped = cards(plan, TM)
    assert not ops and skipped[0]["reason"] == "redundant_copy"
    card["lines"] = [dict(cue=1, text="核实汇款")]
    ops, skipped = cards(plan, TM)
    assert not skipped and ops[0]["finish"] == "type"


def test_carrier_is_transparent_and_replay_checks_fingerprint(tmp_path, monkeypatch):
    plan = dict(headlines=[dict(end=2)])
    path = Path(headline.carrier(tmp_path, plan, TM))
    alpha = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", "alphaextract", "-f", "rawvideo", "-"]
    )
    assert alpha == bytes(2 * 1080 * 1920)
    assert headline.carrier(tmp_path, plan, TM) == str(path)
    monkeypatch.setattr(headline, "tool", lambda _: pytest.fail("校验阶段禁止重新生成"))
    headline.verify_carrier(tmp_path, plan)
    path.write_bytes(b"replaced")
    with pytest.raises(ValueError):
        headline.verify_carrier(tmp_path, plan)
    assert path.read_bytes() == b"replaced"
    path.unlink()
    with pytest.raises(ValueError):
        headline.verify_carrier(tmp_path, plan)
    assert not path.exists()


def test_title_receipt_must_be_independent_and_bound_to_first_readback():
    request = dict(moves=[], headline=dict(lines=[ROW]))
    receipt = dict(theme="title,alpha", objects="picture,source", titleRows="1", moves="0")
    sequence.readback(request, receipt)
    with pytest.raises(ValueError):
        sequence.readback(request, receipt | dict(theme="picture,alpha"))
    request["themeIdentity"] = receipt["theme"]
    for change in (dict(theme="other,alpha"), dict(titleRows="0")):
        with pytest.raises(ValueError):
            sequence.readback(request, receipt | change)


def test_reference_review_requires_content_and_render_verification():
    report = dict(observation="未见遮挡", unseen="连续动态未核对", verdict="keep", findings=[])
    with pytest.raises(ValueError):
        _check(report, review.REVIEW)
    checks = dict(
        fidelity="标题色与样片一致",
        content="当前金额完整",
        stability="抽帧未见主题跳位",
        readability="小屏副标题偏小",
        differences="手写字型用现有字族替代",
    )
    _check(report | dict(verification=checks), review.REVIEW)
    del checks["content"]
    with pytest.raises(ValueError):
        _check(report | dict(verification=checks), review.REVIEW)


def test_opt_in_surface_and_canvas_guard():
    surface = dict(color="#FFFBE0", opacity=0.12, reason="压低横向亮度波动")
    (layer,) = visual.resolve_rows(ART | dict(surface=surface), CUES)
    assert layer["backdrop"]["opacity"] == 0.12
    with pytest.raises(ValueError):
        visual.resolve_rows(ART | dict(surface=surface | dict(opacity=0.85)), CUES)
    with pytest.raises(ValueError, match="无标题"):
        visual.resolve_rows(ART | dict(title=[], surface=surface), CUES)
    (plain,) = visual.resolve_rows(ART | dict(surface=surface | dict(opacity=0)), CUES)
    assert "backdrop" not in plain
    landscape = build_timeline_map(
        Fraction(3), Fraction(30), [], source={"display_width": 1920, "display_height": 1080}
    )
    with pytest.raises(ValueError, match="竖屏"):
        visual.direct_art(None, {}, None, True, landscape)


def test_theme_allows_optional_transparent_comparison_and_critic_samples_it(monkeypatch):

    tm = build_timeline_map(
        Fraction(10), Fraction(30), [], source={"display_width": 1080, "display_height": 1920}
    )
    style = ART["subtitle"] | dict(accent="#FFDD88")
    cues = [
        dict(
            id=f"cue-{n}",
            cue=n,
            segment=0,
            start=start,
            end=end,
            review=False,
            layers=[dict(text=text, x=0.5, y=0.29, size=0.1, zoom=1)],
        )
        for n, start, end, text in (
            (1, 2, 59, "实际需要8万元"),
            (2, 60, 120, "却计划汇20万元"),
            (3, 140, 202, "请家长核实汇款"),
        )
    ]

    def captions(*args):
        return dict(style=style, operations=deepcopy(cues))

    monkeypatch.setattr(sequence, "design", captions)
    art = ART | dict(
        card_finish="type",
        title=[ROW | dict(y=0.89, fragments=[dict(cue=3, text="核实汇款")])],
        surface=dict(color="#F0EADE", opacity=0.15, reason="浅墙明暗变化"),
    )
    track = {str(f): [[0.34, 0.5, 0.61, 0.63, 0.95]] for f in sequence.frames(tm)}
    card = dict(
        kind="compare",
        first=2,
        last=2,
        lines=[dict(cue=1, text="需要8万元"), dict(cue=2, text="汇20万元")],
        reason="保留预算与计划汇款的差异",
        asset="",
        ink="#213242",
        paper="#EEEEDD",
        accent="#FFDD88",
    )
    base = dict(art=art, style=style, cards=[], moves=[])
    plain = sequence.compose({}, tm, "task", "base", base, track)
    both = sequence.compose({}, tm, "task", "base", base | dict(cards=[card]), track)
    assert both["headlines"] == plain["headlines"]
    assert both["operations"] == plain["operations"]
    assert both["cards"][0]["finish"] == "type" and not plain["cards"]
    # A card might fit below the glyphs but intrude into a full-width band.
    tight = deepcopy(both)
    tight["intent"]["art"]["title"][0].update(y=0.852, size=0.1)
    tight["screen"] = {"90": [0.25, 0.401, 0.6, 0.601]}
    assert cards(tight, tm)[0]
    tight["intent"]["art"]["surface"].update(shape="band", center_y=0.852)
    fitted, omitted = cards(tight, tm)
    assert not fitted and omitted[0]["reason"] == "theme_space"
    assert 90 in review.sample(both, tm, ())
    assert sequence.validate_sequence(both, {}, tm, "task", "base") == both
    both["cards"][0]["lines"][0]["y"] = 0.89
    with pytest.raises(ValueError, match="合成指令"):
        sequence.validate_sequence(both, {}, tm, "task", "base")


def test_surface_readback_requires_matching_blend_receipt():
    q = dict(moves=[], headline=dict(lines=[ROW]), surfaceMode="blend")
    r = dict(theme="item,carrier", objects="picture,source", titleRows="1", moves="0")
    with pytest.raises(ValueError, match="标题回读"):
        sequence.readback(q, r)
    sequence.readback(q, r | dict(surfaceMode="blend"))


def test_band_draft_is_activated_before_shading_and_bound_on_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(headline, "carrier", lambda *_: "local.mov")
    op = dict(
        schema_version="2.8",
        style=ART["subtitle"],
        moves=[],
        operations=[CUES[1] | dict(layers=[])],
        headlines=[dict(lines=[ROW | dict(backdrop=dict(center_y=0.85))])],
    )
    base = dict(objects="clips", timeline="source", origin="0", balance="neutral")
    draft = base | dict(timeline="edit")
    receipts = dict(
        prepare=base,
        duplicate=draft,
        bind=dict(library="local", folder="", project="uid"),
    )
    state = dict(run="r", plan="p", project="task", status="ready", attempt=0, receipts=receipts)

    def request(step):
        return driver.request_for(
            tmp_path, state | dict(phase=step), dict(video="v", fcpxml="x"), TM, op
        )

    create = request("apply")
    assert create["headline"]["path"] == "local.mov" and "exportDir" not in create
    assert create["active"] == "Edit" and create["surfaceMode"] == "blend"
    receipts["apply"] = draft | dict(theme="draft_title,alpha")
    export = request("materialize")
    assert export["draftTheme"] == receipts["apply"]["theme"]
    assert "themeIdentity" not in export and export["exportDir"]
    del op["headlines"][0]["lines"][0]["backdrop"]
    assert "headline" not in request("apply")
