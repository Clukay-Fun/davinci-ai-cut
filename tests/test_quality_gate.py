"""Exercise the real journal, review loop, final gate and publication with synthetic receipts."""

from fractions import Fraction
from types import SimpleNamespace

import pytest

from davinci_ai_cut.edit_orchestrator import handoff, quality, review, store, worker
from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, fingerprints, load
from davinci_ai_cut.fcpxml_builder import build_timeline_map


@pytest.fixture
def job(tmp_path, monkeypatch):
    root = tmp_path / "job"
    config = dict(
        allow_model=True,
        direction_schema="reference.1",
        preferences="",
        style_profile=dict(identity={"sha256": "a" * 64, "size": 1}),
        require_title=False,
        previous=None,
        retries=1,
    )
    worker.initialize(root, config)
    profile = dict(
        parameters=dict(
            portrait=dict(lighting="unknown", texture="unknown"),
            title=dict(mode="none", rows=0),
            framing=dict(face_width=0.25),
        )
    )
    line = "不要借款"
    tr = dict(
        tokens=[
            dict(token_id=i, text=c, timestamp_valid=True, video_relative_time=str(Fraction(i, 10)))
            for i, c in enumerate(line)
        ],
        speech_regions=[
            dict(
                method="rms_20ms_p95_10pct",
                coordinate_base="wav_relative",
                start_time="0",
                end_time="1",
            )
        ],
        time_mapping=dict(video_offset="0"),
    )
    cue = dict(
        index=1,
        line=1,
        script=line,
        token_ids=list(range(len(line))),
        segment_index=0,
        timeline_start="0",
        timeline_end="1",
        start_ms=0,
        end_ms=1000,
    )
    alignment = dict(cues=[cue], differences=[], max_gap_ms=800)
    bundle = dict(script_origin="original")
    for k, v in dict(
        video="source",
        script=line,
        transcript=tr,
        silence={},
        alignment=alignment,
        timeline={},
        srt="srt",
        fcpxml="xml",
    ).items():
        if isinstance(v, str):
            (root / k).write_text(v)
        else:
            store.publish(root / k, v)
        bundle[k] = str(root / k)
    hashes = fingerprints(bundle)
    tm = build_timeline_map(
        Fraction(1),
        Fraction(30),
        [],
        source=dict(
            source_file_sha256=hashes["video"]["sha256"],
            file_size_bytes=hashes["video"]["size"],
            video_stream_index=0,
            display_width=1080,
            display_height=1920,
        ),
    )
    baseline = digest([bundle, hashes])
    store.publish(root / "admitted.json", dict(bundle=bundle, hashes=hashes))
    layer = dict(start=0, text=line, reveal=[], size=0.11, y=0.39)
    op = dict(action="fusion.caption", cue=1, segment=0, start=0, end=30, layers=[layer])
    plan = dict(
        schema_version="2.8",
        operations=[op],
        screen={},
        baseline=baseline,
        run_id="run",
        fps="30/1",
        style=dict(font="Font", face="Regular"),
        review=[],
        skipped=[],
    )
    receipt = dict(
        status="ok",
        run="run",
        project="uid",
        timeline="tl",
        objects="speaker",
        frames="30",
        captions="1",
        layers="1",
        origin="0",
    )
    receipts = dict(
        bind=dict(project="uid"),
        after=receipt | dict(step="after", render="Complete", job="j"),
        backup=receipt | dict(step="backup", exported="true", drp_timing=dict(clips=1)),
    )
    proof = dict(
        frames=30,
        source_picture=dict(frames=30, video_stream_index=0),
        audio=dict(samples=100, sha256="pcm"),
        caption_effect=dict(layers={"1.1": dict(start=0, end=30, stable=30)}),
    )
    times = ["1/3", "2/3"]
    sample = dict(
        cue_index=1,
        start="0",
        end="1",
        expected=line,
        display_state="complete",
        caption=dict(text=line, boxes=[[0.3, 0.5, 0.6, 0.6]], possible_missing_edge=False),
        sampled_times=times,
        time=times[1],
        max_face_overlap=0,
        observations=[
            dict(
                time=t,
                matched_text=line,
                text_request_failed=False,
                ocr_confidence=0.6,
                face_request_failed=False,
                face_count=1,
            )
            for t in times
        ],
    )
    video = dict(
        schema_version="1.0",
        analysis=dict(frame_count=30),
        caption_samples=[sample],
        issues=[],
        checks={
            k: dict(total_cues=1, checked_cues=1, unverified_cues=[])
            for k in ("subtitle_safe_area", "subtitle_truncation", "face_overlap")
        },
    )
    case = SimpleNamespace(
        root=root,
        plan=plan,
        layer=layer,
        profile=profile,
        config=config,
        receipts=receipts,
        proof=proof,
        sample=sample,
        video=video,
        mode="keep",
        calls=[],
        direct_calls=0,
    )

    def direct(*args):
        assert load(root / "requirements.json")["job"] == worker.status(root)["job"]
        case.direct_calls += 1
        return dict(intent=dict(portrait=["effect"], moves=[]), degraded=[]), profile

    def execute(folder, version, *args):
        case.calls.append(version)
        cut = folder / f"cut-{version}-0"
        if cut.exists():
            return cut
        cut.mkdir(mode=0o700)
        state = dict(
            root=str(cut),
            project="p",
            run="run",
            sequence=0,
            limit=1,
            plan=digest(plan),
            baseline=baseline,
            status="verified",
            phase="done",
            receipts=receipts,
            proof=proof,
            artifacts={},
        )
        for name, file in (("after", "after.mp4"), ("backup", "backup.drp")):
            (cut / file).write_bytes(file.encode())
            state["artifacts"][name] = fingerprint(cut / file)
        for k in ("after", "backup"):
            receipts[k]["plan"] = digest(plan)
        receipts["backup"]["drp_timing"]["sha256"] = state["artifacts"]["backup"]["sha256"]
        after = state["artifacts"]["after"]
        video["source"] = dict(
            source_file_sha256=after["sha256"],
            file_size_bytes=after["size"],
            video_path=str(cut / "after.mp4"),
            srt_path=bundle["srt"],
        )
        store.publish(cut / "video-review.json", video)
        store.publish(cut / "edit-plan.json", plan)
        if case.mode == "safe" and version == 0:
            store.save(cut, state, "failed", phase="backup", status="stopped", error="构图异常")
            raise ValueError("构图异常")
        store.save(cut, state, "verified")
        return cut

    def inspect(cut, *args):
        if case.mode == "exception":
            raise ValueError("审片证据损坏")
        verdict = "keep"
        if case.mode in ("rollback", "proposal_error", "refuse", "limit"):
            verdict = (
                "revert" if case.mode == "rollback" and cut.name.startswith("cut-1") else "revise"
            )
        report = dict(verdict=verdict, version=digest(plan), findings=[], frames=[10])
        quality.checkpoint(cut / "review.json", report)
        return report

    def propose(cut, *args):
        if case.mode == "proposal_error":
            raise ValueError("提案异常")
        if case.mode == "refuse":
            store.publish(cut / "revision.json", dict(response=dict(result=dict(reason="保留"))))
            return None
        return dict(intent={}, ranges=[[1, 4]], patch={})

    monkeypatch.setattr(worker, "reference", lambda _: profile)
    monkeypatch.setattr(worker, "prepare", lambda *_: (bundle, tm))
    monkeypatch.setattr(worker, "_direct", direct)
    monkeypatch.setattr(worker, "execute", execute)
    monkeypatch.setattr(review, "inspect", inspect)
    monkeypatch.setattr(review, "context", lambda *_: (bundle, tm, plan))
    monkeypatch.setattr(review, "propose", propose)
    monkeypatch.setattr(review, "compare", lambda *_: dict(localized=True))
    monkeypatch.setattr(handoff, "audit", lambda *_: None)
    monkeypatch.setattr(handoff, "brief_text", lambda *_: "摘要")
    return case


def blocked(case):
    root = case.root
    with pytest.raises(ValueError):
        worker.run(root)
    status = worker.status(root)
    assert status["state"] == "stopped"
    assert worker.launch(root) == status
    assert not (root / "delivery.json").exists() and not (root / "delivery.txt").exists()
    report = load(root / status["quality"])
    assert report["decision"] == "blocked" and report["reason_code"] == status["reason_code"]
    return report


def test_technical_release_still_requires_human_acceptance(job):
    worker.run(job.root)
    assert worker.status(job.root)["state"] == "delivered"
    result = load(job.root / "delivery.json")
    report = load(job.root / "quality.json")
    assert result["release"] == report["decision"] == "manual_review_required"
    assert result["quality"]["sha256"] == fingerprint(job.root / "quality.json")["sha256"]
    for key, score in report["observed"].items():
        assert score["matched"] == score["total"] == report["metrics"][key]["matched"]
    assert report["metrics"]["F"]["matched"] > 0
    worker.run(job.root)
    assert job.calls == [0]


@pytest.mark.parametrize(
    ("mode", "calls", "chosen"),
    [
        ("keep", [0], 0),
        ("safe", [0, "safe"], "safe"),
        ("refuse", [0], 0),
        ("proposal_error", [0], 0),
        ("rollback", [0, 1], 0),
        ("limit", [0, 1, 2], 2),
    ],
)
def test_all_routes_gate_the_selected_version(job, mode, calls, chosen):
    job.mode = mode
    job.layer["text"] = "要借款"
    report = blocked(job)
    assert job.calls == calls and report["cut"] == f"cut-{chosen}-0"
    assert report["reason_code"] == "quality_defect"
    assert {"MISSING_TEXT", "MISSING_FACT"} <= {i["code"] for i in report["issues"]}
    for v in calls:
        cut = job.root / f"cut-{v}-0"
        assert (cut / "after.mp4").read_bytes() == b"after.mp4"
        assert (cut / "backup.drp").read_bytes() == b"backup.drp"


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_uid",
        "stale",
        "one_frame",
        "same_frame",
        "no_layer",
        "early",
        "conflict",
        "title",
        "portrait",
        "portrait_plan",
        "missing",
        "no_face",
        "late_conflict",
        "incomplete",
    ],
)
def test_full_planned_text_is_not_sufficient(job, fault):
    if fault == "wrong_uid":
        job.receipts["backup"]["timeline"] = "changed"
    elif fault == "stale":
        job.receipts["after"]["run"] = "other"
    elif fault == "one_frame":
        job.sample["observations"].pop()
    elif fault == "same_frame":
        job.sample["observations"][1]["time"] = "1/3"
    elif fault == "early":
        job.layer["reveal"] = [[0, 0.2], [29, 1.0]]
        job.proof["caption_effect"]["layers"]["1.1"]["stable"] = 1
    elif fault == "no_layer":
        job.proof["caption_effect"]["layers"].clear()
    elif fault == "conflict":
        job.sample["observations"][1]["matched_text"] = "要借款"
    elif fault == "title":
        job.profile["parameters"]["title"] = dict(mode="persistent", rows=2)
    elif fault.startswith("portrait"):
        job.profile["parameters"]["portrait"]["lighting"] = "soft"
        if fault == "portrait_plan":
            job.plan["portrait"] = [dict(id="face", kind="light")]
            for k in ("after", "backup"):
                job.receipts[k]["portraits"] = "1"
    elif fault == "missing":
        job.video["caption_samples"].clear()
    elif fault == "no_face":
        del job.sample["max_face_overlap"]
        for hit in job.sample["observations"]:
            hit.update(face_request_failed=True, face_count=0)
    elif fault == "late_conflict":
        job.sample["sampled_times"].append("5/6")
        job.sample["observations"].append(
            job.sample["observations"][0] | dict(time="5/6", matched_text="要借款")
        )
    elif fault == "incomplete":
        job.video["checks"]["subtitle_truncation"]["checked_cues"] = 0
    report = blocked(job)
    assert report["metrics"]["T"]["matched"] == report["metrics"]["T"]["total"]
    assert report["reason_code"] in ("quality_defect", "insufficient_evidence")
    if fault == "missing":
        assert report["observed"]["T"]["unverified"] == 4
        assert report["observed"]["T"]["unmatched"] == 0


def test_unexpected_exception_records_stop_without_discarding_render(job):
    job.mode = "exception"
    assert blocked(job)["reason_code"] == "execution_error"
    assert (job.root / "cut-0-0/backup.drp").is_file()


@pytest.mark.parametrize("tamper", ["requirements.json", "quality.json", "none"])
def test_resume_after_gate_before_publication(job, monkeypatch, tamper):
    def interrupt(*args):
        raise SystemExit(86)

    with monkeypatch.context() as patch, pytest.raises(SystemExit):
        patch.setattr(handoff, "audit", interrupt)
        worker.run(job.root)
    marker = job.root / "quality.json"
    previous = marker.read_bytes()
    if tamper == "none":
        worker.run(job.root)
        assert worker.status(job.root)["state"] == "delivered"
        assert marker.read_bytes() == previous
    else:
        (job.root / tamper).write_text("{}")
        assert blocked(job)["reason_code"] == "execution_error"
        assert (job.root / tamper).read_text() == "{}"
        if tamper == "requirements.json":
            assert job.direct_calls == 1


@pytest.mark.parametrize("file", ["after.mp4", "backup.drp", "video-review.json"])
def test_evidence_replaced_during_handoff_is_not_published(job, monkeypatch, file):
    def replace(*args):
        (job.root / "cut-0-0" / file).write_text("{}")

    monkeypatch.setattr(handoff, "audit", replace)
    with pytest.raises((ValueError, KeyError)):
        worker.run(job.root)
    status = worker.status(job.root)
    assert status["state"] == "stopped"
    assert load(job.root / status["quality"])["decision"] == "blocked"
    assert not list(job.root.glob("delivery.*"))


def test_title_comparison_uses_independent_text_and_keeps_punctuation(job):
    job.profile["parameters"]["title"] = dict(mode="persistent", rows=2)
    job.plan["headlines"] = [
        dict(start=0, end=30, lines=[dict(text="先核对"), dict(text="再签字？")])
    ]
    job.proof["caption_effect"]["title_region_frames"] = [30, 30]
    for key in ("after", "backup"):
        job.receipts[key].update(titleRows="2", theme="theme,carrier")
    worker.run(job.root)
    cut = job.root / "cut-0-0"
    req = load(job.root / "requirements.json")
    state = store.current(cut)
    review_data = load(cut / "review.json")

    def compare(title):
        req["title"]["expected"] = title
        return quality.evaluate(req, job.plan, state, job.video, review_data)

    assert compare("先核对再签字？")["checks"]["title"]["content"] == "match"
    mismatch = compare("先核对再签字！")
    assert mismatch["decision"] == "blocked"
    assert "TITLE_MISMATCH" in {i["code"] for i in mismatch["issues"]}


def test_candidate_size_is_a_scoped_warning_not_a_cross_font_rule(job):
    job.profile["typography"] = dict(subtitle=dict(size=0.12, font="Font", face="Regular"))
    job.layer["size"] = 0.09
    worker.run(job.root)
    report = load(job.root / "quality.json")
    assert report["decision"] == "manual_review_required"
    assert any(i["code"] == "SMALL_TYPE" and i["severity"] == "W" for i in report["issues"])


def test_no_credit_for_stretching_a_caption_over_an_unanchored_acoustic_region(job):
    worker.run(job.root)
    cut = job.root / "cut-0-0"
    req = load(job.root / "requirements.json")
    req["speech_regions"] = [["0", "1/2"], ["4/5", "1"]]
    report = quality.evaluate(
        req, job.plan, store.current(cut), job.video, load(cut / "review.json")
    )
    assert report["acoustic"]["gaps"] == []
    assert report["decision"] == "blocked"
    assert "RMS_NO_ANCHOR" in {i["code"] for i in report["issues"]}
