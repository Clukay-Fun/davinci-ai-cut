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
