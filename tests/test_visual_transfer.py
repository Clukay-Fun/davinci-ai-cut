"""C-stage local visual fitting, loss boundaries and native contrast evidence."""

from copy import deepcopy
from fractions import Fraction
from types import SimpleNamespace

import pytest

from davinci_ai_cut.edit_orchestrator import adaptation, driver, protocol, store
from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load
from davinci_ai_cut.portrait_enhance import comparison, measure, transfer
from davinci_ai_cut.smart_reframe.moves import zoom

TARGETS = dict(
    color=dict(temperature="neutral", saturation="low"),
    portrait=dict(lighting="soft"),
    framing=dict(movement="locked", headroom=0.29, face_width=0.26),
    subtitles=dict(center_y=0.36),
)


def fixture(n=120):
    tm = SimpleNamespace(
        kept_segments=[
            SimpleNamespace(timeline_start=0, timeline_end=Fraction(n, 30), source_start=2)
        ],
        fps=Fraction(30),
        source=dict(display_width=1080, display_height=1920, video_stream_index=1),
    )
    rows = [
        dict(
            frame=f,
            source=60 + f,
            faces=[[0.39, 0.52, 0.61, 0.64, 0.97, 0, 0, 1]],
            hands=[[0.28, 0.21, 0.49, 0.32]],
            levels=[[10, 115, 221]],
            neutral=[219, 212, 206],
            background=[[202, 217, 226]],
            skin=dict(
                valid=0.94,
                zones=[45, 46, 47],
                distribution=[[125, 150, 185], [40, 50, 66], [10, 18, 31]],
                gradient=3.8,
                headroom=0.31,
            ),
        )
        for f in range(n)
    ]
    return tm, rows


@pytest.mark.parametrize(
    "reason",
    [
        "lost",
        "ambiguous_faces",
        "hand_occlusion",
        "pose_or_landmarks",
        "track_jump",
        "skin_uncertain",
        "head_uncertain",
    ],
)
def test_failure_is_local_and_requires_a_new_stable_run(reason):
    tm, rows = fixture()
    r = rows[60]
    if reason == "lost":
        r["faces"] = []
    elif reason == "ambiguous_faces":
        r["faces"] *= 2
    elif reason == "hand_occlusion":
        r["hands"] = [[0.4, 0.51, 0.5, 0.6]]
    elif reason == "pose_or_landmarks":
        r["faces"][0][5] = 0.65
    elif reason == "track_jump":
        r["faces"][0][0] += 0.06
    elif reason == "head_uncertain":
        r["skin"]["headroom"] = None
    else:
        r["skin"]["zones"] = [0, 0, 0]
    result = transfer.fit(rows, tm, TARGETS)
    assert reason in {s["reason"] for s in result["skipped"]}
    for effect in ("light", "tone", "soften"):
        left, right = [v for v in result["portrait"] if v["kind"] == effect]
        assert left["end"] < 60 < right["start"]
        for op in (left, right):
            assert op["keys"][0][0] == op["start"] and op["keys"][-1][0] == op["end"] - 1
    if reason == "lost":
        assert result["crop"]["scale"] == 1


def test_scale_change_tracks_the_current_subject_and_protects_hands():
    tm, rows = fixture()
    first = transfer.fit(rows, tm, TARGETS)
    assert first["crop"]["scale"] > 1 and not first["moves"]
    rows[50]["hands"] = [[0.002, 0.2, 0.25, 0.35]]
    assert transfer.fit(rows, tm, TARGETS)["crop"]["scale"] == 1
    rows[50]["hands"] = rows[0]["hands"]
    for r in rows:
        r["faces"][0][2] = 0.68
        r["neutral"] = [203, 210, 222]
        r["skin"]["gradient"] = 1.8
    second = transfer.fit(rows, tm, TARGETS)
    assert second["grades"][0]["slope"][0] > 1 > first["grades"][0]["slope"][0]
    assert second["crop"]["scale"] == 1
    assert second["portrait"][-1]["mix"] < first["portrait"][-1]["mix"]
    assert second["portrait"][0]["keys"] != first["portrait"][0]["keys"]


def test_dynamic_motion_returns_and_never_traverses_a_cut():
    tm, rows = fixture()
    tm.kept_segments[0].timeline_end = Fraction(2)
    tm.kept_segments.append(SimpleNamespace(timeline_start=2, timeline_end=4, source_start=8))
    targets = deepcopy(TARGETS)
    targets["framing"]["movement"] = "dynamic"
    with pytest.raises(ValueError, match="剪口"):
        transfer.fit(rows, tm, targets)
    for r in rows[60:]:
        r["source"] += 120
    fit = transfer.fit(rows, tm, targets)
    assert len(fit["moves"]) == 2
    for op in [*fit["moves"], *fit["portrait"]]:
        assert op["start"] >= 60 or op["end"] <= 60
    for m in fit["moves"]:
        assert zoom(m, m["start"]) == zoom(m, m["end"] - 1) == 1
        assert 1 < zoom(m, m["start"] + 30) <= 1.08
    rows[24]["hands"] = []
    assert len(transfer.fit(rows, tm, targets)["moves"]) == 1


def test_no_neutral_or_no_headroom_does_not_invent_a_grade_or_skin_light():
    tm, rows = fixture()
    for r in rows:
        r["neutral"] = None
        r["skin"]["distribution"][0] = [190, 213, 251]
    controls = transfer.fit(rows, tm, TARGETS)
    assert not controls["grades"] and not any(o["kind"] == "light" for o in controls["portrait"])
    assert "neutral_unavailable" in {r["reason"] for r in controls["skipped"]}


def test_evidence_is_source_bound_and_does_not_leak_into_director(tmp_path, monkeypatch):
    tm, rows = fixture()
    video = tmp_path / "v"
    video.write_bytes(b"first")
    req = dict(
        registered=False,
        content=dict(speech=dict(schema="retained_speech.1")),
        job="job",
        sources=dict(video=fingerprint(video), timeline="map"),
        stream=1,
        dimensions=[1080, 1920],
        fps="30",
        profile="style",
        title=dict(source=dict(mode="auto")),
    )
    cfg = dict(visual_transfer=transfer.VERSION)
    profile = dict(parameters=TARGETS)
    monkeypatch.setattr(measure, "metadata", lambda *args: dict(index=1, color_transfer="bt709"))
    monkeypatch.setattr(measure, "collect", lambda *args: rows)

    def apply(q, create=False):
        return adaptation.prepare(
            tmp_path, q, cfg, dict(video=str(video)), tm, profile, create=create
        )

    assert "visual" not in apply(req | dict(registered=True))
    measured = apply(req, True)
    assert apply(req) == measured
    assert protocol.binding(measured)["adaptation"] == digest(load(tmp_path / "adaptation.json"))
    store.publish(tmp_path / "requirements.json", measured)
    data = adaptation.briefing(tmp_path, {})["current_visual"]
    assert "observations" not in data and "track" not in data and str(tmp_path) not in str(data)
    for wrong in [
        dict(job="different"),
        dict(profile="other"),
        dict(stream=2),
        dict(sources=req["sources"] | dict(video=dict(sha256="different"))),
    ]:
        with pytest.raises(ValueError, match="来源"):
            apply(req | wrong)
    (tmp_path / "adaptation.json").unlink()
    with pytest.raises(ValueError, match="丢失"):
        apply(req, True)


def test_measurement_is_admitted_before_reading_model_and_protects_source(tmp_path, monkeypatch):
    tm, rows = fixture()
    video = tmp_path / "v"
    video.write_bytes(b"first")
    req = dict(
        registered=False,
        content=dict(speech={}),
        job="job",
        sources=dict(video=fingerprint(video), timeline="map"),
        stream=1,
        dimensions=[1080, 1920],
        fps="30",
        profile="style",
    )
    monkeypatch.setattr(measure, "metadata", lambda *args: dict(index=1))

    def changed(*args):
        video.write_bytes(b"changed")
        return rows

    monkeypatch.setattr(measure, "collect", changed)
    with pytest.raises(ValueError, match="原片改变"):
        adaptation.prepare(
            tmp_path,
            req,
            dict(visual_transfer=transfer.VERSION),
            dict(video=str(video)),
            tm,
            dict(parameters=TARGETS),
            create=True,
        )
    assert not (tmp_path / "adaptation.json").exists()


def test_probes_are_scoped_and_missing_passes_cannot_pass():
    tm, rows = fixture()
    fit = transfer.fit(rows, tm, TARGETS)
    plan = dict(
        run_id="test-run",
        intent=dict(transfer=fit),
        tracks=fit["track"],
        moves=[],
        skipped=[],
        operations=[],
        screen={},
    )
    adaptation.apply(plan, fit, tm)
    assert driver.passes(plan) == ["noLight", "noTone", "noSoften", "noGrade", "checkOn"]
    assert not driver.passes(plan | dict(intent={}))
    errors = []
    req = dict(visual=dict(controls=fit), spans=[[0, 120, 60]])
    assert not adaptation.check_passes(req, plan, dict(proof={}), lambda *v: errors.append(v))
    assert errors[-1][:2] == ("U", "FIT_EVIDENCE")
    assert not adaptation.check_passes(
        req, plan | dict(portrait=[]), dict(proof={}), lambda *v: errors.append(v)
    )
    assert errors[-1][:2] == ("H", "VISUAL_PLAN_CONFLICT")


@pytest.mark.parametrize("kind", ["light", "tone", "soften"])
def test_noise_background_and_texture_guard(kind):
    row = dict(
        mae=2,
        background=0.1,
        light=5,
        clipped=0,
        noise=0.05,
        noise_chroma=0.05,
        spread_delta=-0.1,
        chroma=-0.3,
        chroma_mae=0.25,
        texture=-0.1,
        texture_before=2,
        texture_after=1.9,
        edge_ratio=0.98,
    )
    assert comparison.conclude(kind, [row])["signal"] == "measured"
    for invalid in [dict(noise=7), dict(background=3), dict(clipped=1)]:
        assert comparison.conclude(kind, [row | invalid])["signal"] == "inconclusive"
    if kind == "soften":
        assert (
            comparison.conclude(kind, [row | dict(texture_after=0.2)])["signal"] == "inconclusive"
        )


def test_intervening_motion_and_untracked_edge_do_not_drive_face_masks():
    tm, rows = fixture()
    rows[4]["faces"][0][0] += 0.018
    rows[4]["faces"][0][2] += 0.018
    controls = transfer.fit(rows, tm, TARGETS)
    assert not controls["portrait"]
    assert controls["skipped"][-1]["reason"] == "unstable_or_over_budget"
    rows[4] = deepcopy(rows[5]) | dict(frame=4, source=64)
    rows[33]["faces"].append([0.005, 0.12, 0.20, 0.3, 1, 0, 0, 1])
    assert transfer.fit(rows, tm, TARGETS)["crop"]["scale"] == 1


def test_replay_rejects_forged_controls_and_legacy_injection(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="旧计划"):
        protocol.validate_intent(dict(transfer={}))
    tm, rows = fixture()
    video = tmp_path / "v"
    video.write_bytes(b"film")
    req = dict(
        registered=False,
        content=dict(speech={}),
        job="job",
        sources=dict(video=fingerprint(video), timeline="map"),
        stream=1,
        dimensions=[1080, 1920],
        fps="30",
        profile="style",
    )
    args = (
        tmp_path,
        req,
        dict(visual_transfer=transfer.VERSION),
        dict(video=str(video)),
        tm,
        dict(parameters=TARGETS),
    )
    monkeypatch.setattr(measure, "metadata", lambda *a: dict(index=1, color_transfer="smpte2084"))
    with pytest.raises(ValueError, match="HDR"):
        adaptation.prepare(*args, create=True)
    monkeypatch.setattr(measure, "metadata", lambda *a: dict(index=1, color_transfer="bt709"))
    monkeypatch.setattr(measure, "collect", lambda *a: rows)
    adaptation.prepare(*args, create=True)
    path = tmp_path / "adaptation.json"
    data = load(path)
    data["controls"]["portrait"][0]["mix"] = 0.02
    path.unlink()
    store.publish(path, data)
    with pytest.raises(ValueError, match="适配与测量"):
        adaptation.prepare(*args)


def test_missing_and_displaced_rendered_faces_remain_distinct():
    from davinci_ai_cut.smart_reframe.check import current_framing

    expected = [0.39, 0.5, 0.61, 0.62]
    p = dict(screen=dict.fromkeys(["2", "11", "14"], expected), operations=[])
    q = current_framing(
        p, {"2": [[*expected, 1]], "11": [[0.47, 0.5, 0.69, 0.62, 1]], "14": []}, 9 / 16
    )
    assert q["missing"] == [14] and q["max_error"] == pytest.approx(0.08)
    assert q["face_width"] == pytest.approx(0.22)


def test_probe_chain_fails_closed_on_wrong_pass_or_missing_recovery():
    tm, rows = fixture()
    fit = transfer.fit(rows, tm, TARGETS)
    p = dict(
        run_id="x",
        intent=dict(transfer=fit),
        tracks=fit["track"],
        screen={},
        operations=[],
        moves=[],
        skipped=[],
        headlines=[],
    )
    adaptation.apply(p, fit, tm)
    req = dict(visual=dict(controls=fit), spans=[[0, 120, 60]])
    errors = []
    steps = driver.passes(p)
    receipt = dict(objects="v,m", themeText="", pageText="", status="ok", render="Complete")

    def sample(step):
        c = p["colors"][0]
        params = c["params"]
        triplets = [" ".join(map(str, params[k])) for k in ("slope", "offset", "power")]
        colors = "|".join(
            ["v", c["label"], str(step != "noGrade").lower(), *triplets, str(params["saturation"])]
        )
        return receipt | dict(step=step, job=step, colors=colors, visualOff=driver.PROBES.get(step))

    state = dict(
        proof=dict(visual_passes=steps),
        artifacts=dict.fromkeys(steps),
        receipts={v: sample(v) for v in ["after", *steps]},
    )

    def run():
        errors.clear()
        assert not adaptation.check_passes(req, p, state, lambda *v: errors.append(v))
        return errors[-1][:2]

    assert run() == ("U", "FIT_WINDOW")
    state["receipts"]["checkOn"]["job"] = "after"
    assert run() == ("H", "FIT_RECEIPT")
    state["receipts"]["checkOn"] = sample("checkOn")
    state["receipts"]["noGrade"]["colors"] = sample("after")["colors"]
    assert run() == ("H", "FIT_GRADE_RECEIPT")
    p["colors"][0]["params"]["saturation"] = 1.1
    assert run() == ("H", "VISUAL_PLAN_CONFLICT")


def test_shutter_evidence_includes_gaps_and_boundaries():
    tm, rows = fixture()
    rows[60]["faces"] = []
    fit = transfer.fit(rows, tm, TARGETS)
    plan = dict(intent=dict(transfer=fit), portrait=fit["portrait"])
    frames = comparison.gap_frames(plan)
    assert {0, 55, 56, 60, 64, 65, 119} <= set(frames)
    assert comparison.grade_frames(dict(start=10, end=11)) == [10]
    op = fit["portrait"][0]
    assert not comparison.matches(op, dict(signal="measured", samples=8))
    assert not comparison.matches(op, dict(frames=[dict(frame=60)], signal="measured"))


def test_current_local_plan_is_bound_at_start_and_keeps_legacy_prompt(monkeypatch, tmp_path):
    from davinci_ai_cut.edit_orchestrator import director, worker

    seen = []
    monkeypatch.setattr(worker, "options", lambda a: {"old": "value"})
    monkeypatch.setattr(worker, "initialize", lambda root, cfg: seen.append(cfg))
    monkeypatch.setattr(worker, "launch", lambda root: dict(state="queued"))
    assert worker.handle(SimpleNamespace(operation="start"), tmp_path) == 0
    assert seen == [dict(old="value", visual_transfer=transfer.VERSION, repair_protocol="repair.1")]
    assert director.brief_for({}) == director.BRIEF
    assert "current_visual" in director.brief_for(dict(current_visual={}))


def test_static_white_and_covered_patches_do_not_pass_for_skin():
    obs = dict(faces=[[0.35, 0.51, 0.56, 0.63, 1, 0, 0, 1]], hands=[])
    image = bytes([211, 211, 211]) * (measure.W * measure.H)
    measure.sample(image, obs)
    assert obs["neutral"] == [211] * 3
    assert obs["skin"]["valid"] == 0
    assert transfer.reason(obs) == "skin_uncertain"


@pytest.mark.parametrize("sparse_good, dense_good", [(True, False), (False, True), (True, True)])
def test_tone_requires_both_sample_schedules(sparse_good, dense_good):
    op = dict(kind="tone", keys=[[i] for i in range(23)])
    pins = {1, 6, 11, 16, 21}
    rows = [
        dict(
            frame=f,
            mae=1,
            background=0.1,
            light=0,
            clipped=0,
            noise=0.1,
            noise_chroma=0.01,
            spread_delta=-0.12 if (sparse_good if f in pins else dense_good) else 0.1,
            chroma=-0.3,
            chroma_mae=0.25,
            texture=0,
        )
        for f in range(1, 22)
    ]
    proof = comparison.window(op, rows)
    assert (proof["signal"] == "measured") == (sparse_good and dense_good)
    assert (proof["sparse"]["signal"] == "measured") == sparse_good
    assert (proof["interior_signal"] == "measured") == dense_good
    assert comparison.matches(op, proof)
    assert not comparison.matches(op, proof | dict(frames=rows[:-1]))
