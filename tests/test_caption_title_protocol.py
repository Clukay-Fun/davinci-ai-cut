"""Drive formal admission, compilation, rebind checks and release inputs without Resolve."""

import argparse
from copy import deepcopy
from pathlib import Path

import pytest

from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.edit_orchestrator import (
    director,
    intake,
    protocol,
    quality,
    sequence,
    store,
    visual,
    worker,
)
from davinci_ai_cut.edit_orchestrator.__main__ import configure_parser
from davinci_ai_cut.edit_orchestrator.baseline import (
    canonical,
    digest,
    fingerprint,
    fingerprints,
    load,
)
from davinci_ai_cut.smart_reframe.track import frames
from davinci_ai_cut.subtitle_align import align_script
from test_locked_title import choice
from test_reference_direction import profile as profile
from test_subtitle_align import VIDEO, _inputs


def _options(root, style, *more):
    parser = argparse.ArgumentParser()
    configure_parser(parser)
    args = parser.parse_args(
        ["start", "--allow-model", "--style-profile", str(style), *map(str, more), str(root)]
    )
    return intake.options(args)


def _raw(tmp_path, style, title=None):
    video = tmp_path / "raw"
    video.write_bytes(VIDEO)
    script = tmp_path / "body"
    script.write_text("仅朗读正文")
    args = ["--video", video, "--script", script]
    if title:
        args.extend(["--title-file", title])
    return _options(tmp_path / "job", style, *args)


@pytest.mark.parametrize("raw", [b"", b"\xff", b"\xef\xbb\xbf\n", b"a\x00b", b"a\n\n", b"a\tb"])
def test_explicit_file_cannot_fall_back_to_auto(tmp_path, profile, raw):
    path = tmp_path / "题目"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        _raw(tmp_path, profile, path)


def test_file_role_and_raw_identity(tmp_path, profile):
    assert _raw(tmp_path, profile)["title_input"] == {"mode": "auto"}
    file = tmp_path / "标题 #1.txt"
    file.write_bytes("\ufeff 金额 ？\r\n第二行！ \r\n".encode())
    cfg = _raw(tmp_path, profile, file)
    assert cfg["snapshot"]["title"] == fingerprint(file)
    assert cfg["require_title"] and cfg["direction_schema"] == "reference.2"
    assert intake.title_lock(cfg) == {
        "text": " 金额 ？\r\n第二行！ ",
        "sha256": fingerprint(file)["sha256"],
    }
    file.write_bytes(file.read_bytes()[3:])
    with pytest.raises(ValueError, match="指纹"):
        intake.snapshot(cfg)
    with pytest.raises(ValueError, match="分开"):
        _raw(tmp_path, profile, tmp_path / "body")
    link = tmp_path / "link"
    link.symlink_to(file)
    with pytest.raises(ValueError):
        _raw(tmp_path, profile, link)


def _task(tmp_path, style, *, title, text):
    tr, tm = _inputs(text)
    tr["text"] = text
    tr["speech_regions"] = [
        dict(method="rms_20ms", coordinate_base="wav_relative", start_time="0", end_time="1/2")
    ]
    tm.source.update(display_width=1080, display_height=1920)
    srt, report = align_script(text, tr, tm, max_line_width=0)
    bundle = dict(script_origin="original")
    for key, value in dict(
        video=VIDEO,
        script=text.encode(),
        transcript=tr,
        alignment=report,
        timeline={},
        silence={},
        fcpxml=b"original",
        srt=srt.encode(),
    ).items():
        path = tmp_path / key
        if isinstance(value, bytes):
            path.write_bytes(value)
        else:
            store.publish(path, value)
        bundle[key] = str(path)
    root = tmp_path / "job"
    store.publish(tmp_path / "inputs.json", bundle)
    args = ["--inputs", tmp_path / "inputs.json", "--preferences", "改用其他题目"]
    if title:
        path = tmp_path / "title.txt"
        path.write_text(title + "\n")
        args.extend(["--title-file", path])
    config = _options(root, style, *args)
    worker.initialize(root, config)
    hashes = fingerprints(bundle)
    store.publish(root / "admitted.json", dict(bundle=bundle, hashes=hashes))
    req = quality.build_requirements(
        worker.status(root)["job"], config, bundle, hashes, tm, intake.reference(config)
    )
    store.publish(root / "requirements.json", req)
    return root, bundle, hashes, tm, req, config


def test_conflicting_title_stops_before_model_or_native(tmp_path, profile, monkeypatch):
    root, bundle, _, tm, _, _ = _task(tmp_path, profile, title="借款九万元？", text="借款三万元")
    monkeypatch.setattr(worker, "prepare", lambda *a: (bundle, tm))
    monkeypatch.setattr(worker, "_direct", lambda *a: pytest.fail("conflict reached model"))
    with pytest.raises(quality.Blocked):
        worker.run(root)
    assert worker.status(root)["state"] == "stopped"
    result = load(root / "quality.json")
    assert result["decision"] == "blocked"
    assert {i["code"] for i in result["issues"]} == {"TITLE_AMOUNT_CONFLICT"}
    assert not (root / "delivery.json").exists()


def _compile(root, bundle, h, tm, cfg, monkeypatch):
    monkeypatch.setattr(
        director,
        "analyze",
        lambda *args: [dict(segment=0, start=0, end=900, samples=[dict(source_frame=12)])],
    )
    data = director.material(bundle, tm, cfg, h)
    assert str(root.parent) not in canonical(data)
    selected = choice()
    if "locked_title" not in data:
        selected["title"] = [
            dict(fragments=[dict(cue=1, text=t)], separator="none") for t in ["先看", "材料"]
        ]
    art = visual.compile_art(
        selected, data | visual.reference_layout(data, tm, cfg["require_title"])
    )
    answer = dict(
        purpose="核对",
        omissions="无授权音源",
        style=dict(focus=[], reason="样片"),
        moves=[],
        portrait=[],
        grades=[],
        cards=[],
        motion=[],
        music=[],
        effects=[],
    )
    intent = director.translate(answer, bundle, tm, cfg, art, data, root=root)["intent"]
    tracks = {str(f): [] for f in frames(tm)}
    plan = sequence.compose(bundle, tm, "run", digest([bundle, h]), intent, tracks)
    return plan, data


@pytest.mark.parametrize("title", ["用户指定，真的 3 次？", "原题不改！\n保留 空格？", None])
def test_compile_and_replay_with_independent_sampling(tmp_path, profile, monkeypatch, title):
    text = "先看材料需要准备哪些内容随后逐项检查之后我们再继续完成其他的申请步骤"
    root, bundle, h, tm, req, cfg = _task(tmp_path, profile, title=title, text=text)
    plan, data = _compile(root, bundle, h, tm, cfg, monkeypatch)
    assert len(data["cues"]) > 1
    assert plan["schema_version"] == "2.9"
    assert plan["intent"]["protocol"]["requirements"] == digest(req)
    assert [c["id"] for c in data["cues"]] == [o["cue"] for o in plan["operations"]]
    assert plan["headlines"][0]["end"] == 900
    protocol.verify_job(root, bundle, h, tm, plan)
    sequence.validate_sequence(plan, bundle, tm, "run", plan["baseline"])
    if title:
        assert "".join(r["text"] for r in plan["headlines"][0]["lines"]) == title.replace("\n", "")
        bad = deepcopy(plan)
        bad["intent"]["art"]["locked_title"]["text"] += "。"
        with pytest.raises(ValueError):
            protocol.verify_job(root, bundle, h, tm, bad)
        with pytest.raises(ValueError):
            sequence.validate_sequence(bad, bundle, tm, "run", plan["baseline"])
    cut = root / "cut"
    cut.mkdir()
    partial = plan | dict(operations=plan["operations"][:1])
    sample = Path(protocol.sample_script(cut, partial, bundle["srt"], create=True))
    assert len(parse_srt(sample.read_text())) == len(plan["operations"])
    assert sample != Path(bundle["srt"])
    sample.write_text("篡改")
    with pytest.raises(ValueError):
        protocol.sample_script(cut, plan, bundle["srt"])
    if title:
        Path(cfg["title_input"]["path"]).write_text(title + "！")
        with pytest.raises(ValueError, match="指纹"):
            protocol.verify_job(root, bundle, h, tm, plan)


def test_per_layer_receipts_reject_reordered_or_altered_text():
    pages = [dict(cue=12, layers=[dict(text="原"), dict(text="字")])]
    lines = [dict(text="9？"), dict(text="：")]
    receipt = dict(pageText="12.1:3:原12.2:3:字", themeText="4:9？3:：")
    assert protocol.readback_matches(pages, lines, receipt)
    for key in receipt:
        changed = receipt | {key: receipt[key][:-1]}
        assert not protocol.readback_matches(pages, lines, changed)
    assert not protocol.readback_matches(pages, lines[::-1], receipt)
    assert not protocol.readback_matches(pages, lines, {})


@pytest.mark.parametrize("fault", [None, "themeText", "pageText", "one_frame"])
def test_release_with_locked_native_receipts(tmp_path, profile, monkeypatch, fault):
    """Only the native and OCR observations are synthetic. Run the actual release twice."""
    from fractions import Fraction

    spec = load(profile)
    spec.pop("digest")
    spec["annotations"]["parameters"]["portrait"]["lighting"] = "unknown"
    style = tmp_path / "plain.json"
    store.publish(style, spec | dict(digest=digest(spec)))
    text = "请稍候"
    root, bundle, h, tm, req, cfg = _task(tmp_path, style, title="温馨提示，注意时间。", text=text)
    plan, _ = _compile(root, bundle, h, tm, cfg, monkeypatch)
    (op,) = plan["operations"]
    (cue,) = protocol.expected_cues(req, plan)
    (layer,) = op["layers"]
    first, last = op["evidence_frames"]
    assert first < last
    cut = root / "cut-0-0"
    cut.mkdir(mode=0o700)
    srt = protocol.sample_script(cut, plan, bundle["srt"], create=True)
    artifacts = {}
    for k, name in (("after", "after.mp4"), ("backup", "backup.drp")):
        (cut / name).write_bytes(name.encode())
        artifacts[k] = fingerprint(cut / name)
    rows = plan["headlines"][0]["lines"]

    def pack(value):
        return f"{len(value.encode())}:{value}"

    receipt = dict(
        status="ok",
        run="run",
        project="uid",
        timeline="tl",
        objects="clip,source",
        frames="900",
        captions="1",
        layers="1",
        origin="0",
        plan=digest(plan),
        titleRows="2",
        theme="title,carrier",
        themeText="".join(pack(r["text"]) for r in rows),
        pageText="1.1:" + pack(text),
    )
    receipts = dict(
        bind=dict(project="uid"),
        after=receipt | dict(step="after", render="Complete", job="j", request="a"),
        backup=receipt
        | dict(
            step="backup",
            exported="true",
            request="b",
            drp_timing=dict(clips=1, sha256=artifacts["backup"]["sha256"]),
        ),
    )
    if fault in ("pageText", "themeText"):
        receipts["backup"][fault] += "！"
    proof = dict(
        frames=900,
        source_picture=dict(frames=900, video_stream_index=0),
        audio=dict(samples=100, sha256="pcm"),
        caption_effect=dict(
            layers={"1.1": dict(start=layer["start"], end=op["end"], stable=1)},
            title_region_frames=[900, 900],
            title_ink=dict(frames=900, min_pixels_per_line=[15, 15]),
        ),
    )
    shared = dict(project="p", plan=digest(plan), proof=proof, artifacts=artifacts)
    state = dict(
        **shared,
        root=str(cut),
        sequence=0,
        run="run",
        limit=1,
        baseline=plan["baseline"],
        phase="done",
        status="verified",
        receipts=receipts,
    )
    store.save(cut, state, "verified")
    review = dict(version=digest(plan), verdict="keep", findings=[])
    original = str(cut / "after.mp4")
    result = dict(
        **shared,
        cut=cut.name,
        review=review,
        style_profile=req["profile"],
        original=original,
        drp=str(cut / "backup.drp"),
        release="manual_review_required",
    )
    times = [str(Fraction(f, 30)) for f in ([first] if fault == "one_frame" else [first, last])]
    video = dict(
        schema_version="1.0",
        analysis=dict(frame_count=900),
        issues=[],
        source=dict(
            video_path=original,
            srt_path=srt,
            file_size_bytes=artifacts["after"]["size"],
            source_file_sha256=artifacts["after"]["sha256"],
        ),
        checks={
            k: dict(total_cues=1, checked_cues=1, unverified_cues=[])
            for k in ("subtitle_safe_area", "subtitle_truncation", "face_overlap")
        },
        caption_samples=[
            dict(
                cue_index=1,
                expected=text,
                display_state="complete",
                max_face_overlap=0,
                start=str(Fraction(cue["start_ms"], 1000)),
                end=str(Fraction(cue["end_ms"], 1000)),
                caption=dict(boxes=[[0.3, 0.5, 0.6, 0.6]], possible_missing_edge=False, text=text),
                sampled_times=times,
                time=times[-1],
                observations=[
                    dict(
                        time=t,
                        matched_text=text,
                        text_request_failed=False,
                        face_request_failed=False,
                        ocr_confidence=0.9,
                        face_count=1,
                    )
                    for t in times
                ],
            )
        ],
    )
    for name, value in (("review", review), ("edit-plan", plan), ("video-review", video)):
        store.publish(cut / (name + ".json"), value)
    for _ in range(2):
        if fault:
            with pytest.raises(quality.Blocked):
                quality.release(root, result, req)
        else:
            assert quality.release(root, result, req)["decision"] == "manual_review_required"
    index = load(cut / "object-evidence.json")
    assert index["captions"][0]["stable_confirmed"] == (not fault)
    assert index["native"] == (fault not in ("themeText", "pageText"))
    assert load(root / "quality.json")["text_objects"] == digest(index)
    Path(cfg["title_input"]["path"]).write_text("另一条标题")
    with pytest.raises(ValueError, match="指纹"):
        quality.release(root, result, req)
