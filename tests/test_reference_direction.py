"""Reference matching is explicit. Only the validated style projection enters the turns."""

from types import SimpleNamespace

import pytest

from davinci_ai_cut.edit_orchestrator import director, intake, review, visual, worker
from davinci_ai_cut.edit_orchestrator.baseline import canonical, digest, fingerprint, load
from davinci_ai_cut.edit_orchestrator.plan import _check
from davinci_ai_cut.edit_orchestrator.store import publish


@pytest.fixture
def profile(tmp_path):
    params = dict(
        subtitles=dict(
            font_style="sans",
            weight="medium",
            fill="#FFFAFA",
            accent="#FFE72C",
            outline="dark",
            shadow=1,
            center_y=0.38,
            glyph_height=0.04,
            max_rows=2,
            reveal="progressive",
            emphasis="active_word",
        ),
        title=dict(
            mode="persistent",
            rows=2,
            ink="#FECC33",
            center_y=0.85,
            backdrop="band",
            opacity=0.63,
            font_style="handwritten",
        ),
        cards=dict(mode="context", anchor="lower", max_ratio=0.9, entrance="slide_up"),
        framing=dict(movement="locked", face_width=0.28, headroom=0.32),
        color=dict(temperature="neutral", contrast="medium", saturation="low"),
        portrait=dict(lighting="soft", texture="unknown"),
        transitions=dict(primary="cuts", overlay_curve="linear", overlay_seconds=0.2),
        audio=dict(focus="speech", music="unknown", effects="unknown"),
        structure=dict(intro="none", progression="comparison", ending="speaker"),
    )
    identity = dict(sha256="a" * 64, size=10)
    notes = dict(
        ranges=[dict(start=0, end=3, observed="私有原片标题")],
        applicability="参考",
        native="Text+",
        limits="待测",
        check="抽查",
    )
    payload = dict(
        annotations=dict(
            schema_version="1.0",
            video=identity,
            srt=identity,
            parameters=params,
            sections=dict.fromkeys(params, notes),
        ),
        evidence=dict(reference=identity, review=identity, annotation=identity),
        measurements=dict(
            frames=60,
            matched=3,
            face_samples=3,
            face_width=0.28,
            center_y=0.38,
            glyph_height=0.04,
            rows={"1": 2, "2": 1},
            progressive=3,
        ),
    )
    path = tmp_path / "参考 规范.json"
    publish(path, payload | dict(digest=digest(payload)))
    return path


def test_profile_required_before_automatic_admission_and_resume(tmp_path, profile, monkeypatch):
    args = SimpleNamespace(allow_model=True)
    with pytest.raises(ValueError, match="--style-profile"):
        intake.options(args)
    job = tmp_path / "job"
    worker.initialize(job, dict(allow_model=True, retries=1))
    monkeypatch.setattr(worker, "prepare", lambda *a: pytest.fail("启动了无样片的旧任务"))
    with pytest.raises(ValueError, match="Style Profile"):
        worker.run(job)
    worker.record(job, "delivered", cut="cut-0-0")
    assert worker.launch(job)["state"] == "delivered"

    args.__dict__.update(
        style_profile=profile,
        video=profile,
        script=profile,
        script_origin=None,
        inputs=None,
        assets=None,
        retries=1,
        preferences="",
        model_dir=None,
        from_task=None,
    )
    config = intake.options(args)
    assert config["style_profile"]["identity"] == fingerprint(profile)
    assert "私有原片标题" not in canonical(intake.reference(config))
    profile.write_text(profile.read_text() + " ")
    with pytest.raises(ValueError, match="指纹"):
        intake.reference(config)


def test_only_current_quotes_and_profile_geometry_are_compiled(profile, tmp_path, monkeypatch):
    spec = intake.reference(
        dict(style_profile=dict(path=str(profile), identity=fingerprint(profile)))
    )
    tm = SimpleNamespace(source={"display_width": 1080, "display_height": 1920})
    cues = [
        dict(id=1, text="本期提醒", review=False),
        dict(id=2, text="记得先核实来电", review=False),
        dict(id=3, text="待核实", review=True),
    ]
    data = dict(cues=cues, style_profile=spec, profile_sha256=fingerprint(profile)["sha256"])

    def adapt(path, role, brief, request, schema, samples):
        assert role == "ai-director" and request["style_profile"] == spec
        assert "私有原片标题" not in canonical(request) and str(tmp_path) not in canonical(request)
        assert request["card_options"] == ["none"]
        assert not {"subtitle", "palette", "surface"} & schema["properties"].keys()
        answer = dict.fromkeys(schema["properties"], "适配")
        answer.update(
            card_finish="none",
            title=[
                dict(fragments=[dict(cue=i, text=v)], separator="none")
                for i, v in enumerate(("本期", "核实来电"), 1)
            ],
        )
        _check(answer, schema)
        return answer

    monkeypatch.setattr(visual, "ask", adapt)
    art, _ = visual.direct_art(tmp_path, data, None, True, tm)
    lookup = {v["id"]: dict(review=v["review"], layers=[dict(text=v["text"])]) for v in cues}
    upper, lower = visual.resolve_rows(art, lookup)
    assert upper["ink"] == lower["ink"] == "#FECC33"
    assert upper["backdrop"]["width"] == 1 and upper["backdrop"]["opacity"] == 0.63
    assert "backdrop" not in lower and (upper["y"] + lower["y"]) / 2 == pytest.approx(0.85)
    style = director.reference_style(dict(focus=[], reason="按词高亮"), spec, art, cues)
    _check(style, director.STYLE_REQUEST)
    assert style["animated"] == [1, 2] and style["tracking"] == "active_word"
    assert (style["fill"], style["accent"], style["y"]) == ("#FFFAFA", "#FFE72C", 0.38)
    art["title"][0]["fragments"][0]["text"] = "旧片标题"
    with pytest.raises(ValueError, match="引用"):
        visual.resolve_rows(art, lookup)
    with pytest.raises(ValueError, match="Style Profile"):
        visual.direct_art(tmp_path, data, None, True, tm, "1.1")


@pytest.fixture
def calibrated(profile):
    report = load(profile)
    report.pop("digest")
    ink = dict(
        face="Regular",
        size=0.1,
        spacing=1,
        stroke=0.02,
        opacity=1,
        shadow=1,
        shadow_alpha=0.6,
        dx=0.01,
        dy=-0.01,
    )
    source = dict(size=42, sha256="b" * 64)
    report["annotations"].update(
        schema_version="1.1",
        calibration=dict(
            source_sha256=source["sha256"],
            title_cues=[1, 2],
            typography=dict(
                title=ink | dict(font="Kaiti SC"),
                subtitle=ink | dict(font="Source Han Sans SC"),
                title_gap=0.041,
                title_offset=0,
            ),
            registered=dict(
                crop=dict(scale=1, x=0, y=0),
                balance=dict(slope=[1] * 3, offset=[0] * 3, power=[1] * 3, saturation=1),
                skin=dict(light=0.2, tone=0.2, soften=0.1),
            ),
        ),
    )
    report["measurements"]["cue_fit"] = dict(
        samples=[
            dict(
                cue=i,
                signature=digest(text),
                length=len(text),
                line_break=2,
                first=30 * i,
                stop=30 * (i + 1),
                phrases=[dict(end=2, first=0, stop=12), dict(end=len(text), first=12, stop=30)],
            )
            for i, text in enumerate(("本期提醒", "核实来电"), 1)
        ],
        max_width=0.8,
        line_step=0.04,
        wrap_em=12,
    )
    path = profile.with_name("校准.json")
    publish(path, report | dict(digest=digest(report)))
    return dict(
        style_profile=dict(path=str(path), identity=fingerprint(path)),
        snapshot=dict(video=source, script=report["annotations"]["srt"]),
    )


@pytest.mark.parametrize("changed", ["video", "script", "unbound"])
def test_only_same_recording_and_script_keep_reference_word_onsets(calibrated, changed):
    original = intake.reference(calibrated)
    if changed == "unbound":
        calibrated.pop("snapshot")
    else:
        calibrated["snapshot"][changed] = dict(sha256="f" * 64, size=15)
    adapted = intake.reference(calibrated)
    assert "title_cues" not in adapted
    assert ("registered" in adapted) == (changed == "script")
    for before, after in zip(
        original["cue_fit"]["samples"], adapted["cue_fit"]["samples"], strict=True
    ):
        assert before["groups"][-1] == dict(end=4, progress=4000)
        assert after == before | dict(groups=[])


def test_verified_title_requires_whole_reference_sentence_after_v1_split(calibrated):
    spec = intake.reference(calibrated)
    cues = [dict(id=1, text="本期\n提醒", review=False), dict(id=2, text="核实来电", review=False)]
    data = dict(
        cues=cues,
        style_profile=spec,
        title_rows=2,
        card_options=["none"],
        profile_sha256=calibrated["style_profile"]["identity"]["sha256"],
    )
    choice = dict(title=[], card_finish="none")
    art = visual.compile_art(choice, data)
    assert [r["fragments"][0]["text"] for r in art["title"]] == ["本期提醒", "核实来电"]
    with pytest.raises(ValueError, match="整句证据"):
        visual.compile_art(choice, data | dict(style_profile=spec | dict(cue_fit={})))
    cues[0]["text"], cues[1]["text"] = "本期", "提醒"
    with pytest.raises(ValueError, match="参考原句"):
        visual.compile_art(choice, data)


@pytest.mark.parametrize("weight,face", [("medium", "Regular"), ("bold", "Bold")])
def test_legacy_handwritten_caption_selects_supported_kaiti_weight(profile, weight, face):
    spec = intake.reference(
        dict(style_profile=dict(path=str(profile), identity=fingerprint(profile)))
    )
    spec["parameters"]["subtitles"].update(font_style="handwritten", weight=weight)
    art = visual.compile_art(
        dict(title=[], card_finish="none"),
        dict(style_profile=spec, title_rows=0, card_options=["none"], profile_sha256="a" * 64),
    )
    style = director.reference_style(dict(focus=[], reason="手写字幕"), spec, art, [])
    assert (style["font"], style["face"]) == ("Kaiti SC", face)
    _check(style, director.STYLE_REQUEST)


def test_review_uses_safe_profile_and_actual_frames_without_director_opinion(
    profile, tmp_path, monkeypatch
):
    spec = intake.reference(
        dict(style_profile=dict(path=str(profile), identity=fingerprint(profile)))
    )
    state = dict(plan="v", artifacts={"after": {"sha256": "a"}})
    monkeypatch.setattr(review, "current", lambda _: state)
    op = dict(
        id="cue-1",
        start=1,
        end=30,
        reason="先前导演说完美",
        layers=[dict(text="当期文字", highlight=False, size=0.1, reveal=[[1, 1]], active_end=30)],
    )
    script = tmp_path / "本期.txt"
    script.write_text("当期文字\n尚未排版")
    publish(tmp_path / "fingerprints.json", dict(script=fingerprint(script)))
    monkeypatch.setattr(
        review, "context", lambda *_: (dict(script=str(script)), None, dict(operations=[op]))
    )
    monkeypatch.setattr(review, "sample", lambda *_: [15])
    checks = dict.fromkeys(
        ("face_detection", "face_overlap", "subtitle_safe_area", "subtitle_truncation"), {}
    )
    publish(
        tmp_path / "video-review.json",
        dict(source=dict(source_file_sha256="a"), checks=checks, issues=[]),
    )

    def observe(path, role, brief, data, schema, samples):
        assert role == "review" and data["style_profile"] == spec
        assert samples[0].frames == [15] and data["full_copy"] == script.read_text()
        assert data["objects"]["cue-1"]["active_word"]
        assert "先前导演" not in canonical(data) and "私有原片标题" not in canonical(data)
        return dict(
            verdict="keep",
            findings=[],
            observation="已看见",
            unseen="声音",
            verification=dict.fromkeys(
                schema["properties"]["verification"]["properties"], "待核实"
            ),
        )

    monkeypatch.setattr(review, "ask", observe)
    result = review.inspect(tmp_path, SimpleNamespace(fps=30), style_profile=spec)
    assert result == load(tmp_path / "review.json")
    assert result["listen"] == "pending" and result["verification"]["fidelity"] == "待核实"


def test_registered_effects_are_atomic_across_cuts(calibrated):
    from davinci_ai_cut.reference_style.calibration import bind

    spec = intake.reference(calibrated)
    span = SimpleNamespace(timeline_start=0, timeline_end=1, source_start=0)
    for n in (16, 17):
        tm = SimpleNamespace(kept_segments=[span] * n, fps=30)
        ops = [dict(segment=i, cue=i + 1) for i in range(n)]
        intent = dict(grades=[], portrait=[], moves=[])
        notices = bind(intent, spec, tm, ops)
        assert not intent["grades"]  # identity CDL is not a correction
        if n == 16:
            assert not notices and len(intent["portrait"]) == 48
        else:
            assert notices[0]["module"] == 10 and not intent["portrait"]
    spec["registered"]["balance"]["power"][1] = 0.96
    bind(intent, spec, tm, ops)
    assert len(intent["grades"]) == 17 and not intent["portrait"]
    with pytest.raises(ValueError, match="第二套"):
        bind(intent, spec, tm, ops)


def test_registered_geometry_and_native_diagnostic_guards(calibrated):
    from davinci_ai_cut.reference_style import calibration as cal

    crop = dict(scale=1.1, x=0.02, y=-0.01)
    plan = dict(moves=[], screen={"0": [0.3, 0.4, 0.5, 0.6], "1": None})
    cal.project_screen(plan, crop)
    assert plan["screen"]["0"] == pytest.approx([0.30, 0.38, 0.52, 0.60])
    assert plan["screen"]["1"] is None
    assert "crop=1080:1920:32:77" in cal.framing_filter(crop)
    with pytest.raises(ValueError, match="画布边缘"):
        cal.check_crop(crop | dict(scale=1))
    with pytest.raises(ValueError, match="裁切人脸"):
        cal.project_screen(dict(moves=[], screen={"0": [0.2, 0.3, 0.96, 0.6]}), crop)
    spec = intake.reference(calibrated)
    params = spec["registered"]["balance"]
    params["offset"][1] = "0;movie"
    with pytest.raises(ValueError):
        cal.balance_filter(params)
    ink = spec["typography"]
    ink["title"]["weight_edge"] = 0.015
    with pytest.raises(ValueError, match="字重补偿"):
        cal.check_type(ink)
