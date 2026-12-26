"""16-A regression tests. Real Resolve runs are separately recorded."""

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from davinci_ai_cut.cli import main
from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.edit_orchestrator import bridge, driver, plan, store
from davinci_ai_cut.edit_orchestrator.baseline import admit, load
from davinci_ai_cut.edit_orchestrator.verify import verify
from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.silence_report import analyze_silence
from test_silence_report import _make_tok, _make_video_and_transcript


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    a = _make_tok(0, 120, "甲")
    b = _make_tok(1, 1200, "乙")
    for tok in (a, b):
        tok["video_relative_time"] = tok["wav_relative_time"]
    video, transcript, tr = _make_video_and_transcript(
        tmp_path,
        name="sample.mov",
        audio_filter="sine=frequency=440:sample_rate=16000:duration=1.5,volume=0:enable='between(t,0.3,1.08)'",
        tokens=[a, b],
    )
    tr["speech_regions"] = []
    tr["time_mapping"].update(scan_complete=True, discontinuity_events=[])
    tr["audio"]["extracted_audio_origin"] = "0/1"
    transcript.write_text(json.dumps(tr))
    silence = tmp_path / "silence.json"
    silence.write_text(json.dumps(analyze_silence(video, transcript).to_dict()))
    script = tmp_path / "original.txt"
    script.write_text("甲\n乙")
    xml = tmp_path / "rough.fcpxml"
    timeline = tmp_path / "tm.json"
    srt = tmp_path / "aligned.srt"
    alignment = tmp_path / "alignment.json"
    assert (
        main(
            [
                "fcpxml-builder",
                str(video),
                "--silence-report",
                str(silence),
                "--output",
                str(xml),
                "--map-output",
                str(timeline),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "subtitle-align",
                str(video),
                "--script",
                str(script),
                "--transcript",
                str(transcript),
                "--timeline-map",
                str(timeline),
                "--output",
                str(srt),
                "--report",
                str(alignment),
            ]
        )
        == 0
    )
    return dict(
        video=str(video),
        transcript=str(transcript),
        silence=str(silence),
        script=str(script),
        script_origin="original",
        timeline=str(timeline),
        fcpxml=str(xml),
        alignment=str(alignment),
        srt=str(srt),
    )


def test_real_admission_idempotent_and_foreign_state(tmp_path, bundle):
    root = tmp_path / "run"
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(bundle))
    args = ["v2", "submit", str(root), "--inputs", str(inputs)]
    assert main(args) == 0
    s = store.current(root)
    assert main(args) == 0 and store.current(root) == s
    assert main([*args, "--saturation", "0.5"]) != 0
    assert main(["v2", "status", str(root)]) == 0
    assert main(["v2", "note", str(root), "--action", "启动", "--reason", "16-A"]) == 0
    assert store.current(root)["interventions"][0]["phase"] == "bind"
    with store.writer(), pytest.raises(ValueError, match="占用"):
        driver.advance(root)
    (root / "edit-plan.json").write_text("{}")
    state = driver.advance(root, send=lambda _: pytest.fail("unsafe call"))
    assert "计划" in state["error"]


@pytest.mark.parametrize(
    "role", ["video", "script", "srt", "fcpxml", "alignment", "transcript", "timeline"]
)
def test_reject_stale_inputs(bundle, role):
    file = Path(bundle[role])
    if role in {"alignment", "timeline", "transcript"}:
        data = load(file)
        if role == "alignment":
            data["cues"][0]["start_ms"] += 20
        elif role == "timeline":
            data["kept_segments"][0]["timeline_end_frame"] += 1
        else:
            data["coverage"]["input_coverage_complete"] = False
        file.write_text(json.dumps(data))
    else:
        file.write_bytes(file.read_bytes() + b"modified")
    with pytest.raises((DavinciAiCutError, ValueError)):
        admit(bundle)


def test_schema_closed_and_fractional():
    fps = Fraction(30000, 1001)
    tm = build_timeline_map(Fraction(4), fps, [(Fraction(1), Fraction(2))])
    run = "a" * 32
    baseline = "b" * 64
    data = plan.build(run, baseline, tm)
    op = plan.validate(data, run, baseline, tm)
    assert [op["start"], op["end"]] == [30, 90]
    for change in (
        {"action": "load_script"},
        {"start": -1},
        {"end": 91},
        {"segment": True},
        {"path": "/tmp/a"},
        {"saturation": float("nan")},
        {"depends_on": ["verify-color"]},
    ):
        with pytest.raises(ValueError):
            plan.validate({**data, "operations": [op | change]}, run, baseline, tm)
    for change in (
        {"revision": 2},
        {"fps": "30/1"},
        {"baseline": "c" * 64},
        {"operations": []},
        {"schema_version": "1.0"},
    ):
        with pytest.raises(ValueError):
            plan.validate(data | change, run, baseline, tm)


def test_bind_interrupt_wait_and_limit(bundle, tmp_path):
    root = tmp_path / "run"
    store.submit(bundle, root, limit=1)

    def interrupted(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        driver.advance(root, interrupted)
    assert store.current(root)["status"] == "inflight"

    def bind(q):
        assert q["reconcile"]
        return {k: str(q[k]) for k in bridge.KEYS} | dict(
            status="ok", project="idA", library="local", folder=""
        )

    assert driver.advance(root, bind)["phase"] == "prepare"

    def waiting(_):
        raise bridge.Waiting("other project")

    assert driver.advance(root, waiting)["attempt"] == 0

    def wrong(q):
        return {k: str(q[k]) for k in bridge.KEYS} | dict(
            status="ok", project="idB", library="local", folder=""
        )

    s = driver.advance(root, wrong)
    assert s["status"] == "retry" and "工程" in s["error"]
    assert driver.advance(root, wrong)["status"] == "stopped"
    with pytest.raises(ValueError, match="停止"):
        driver.advance(root, lambda _: pytest.fail("exhausted"))


def test_receipt_replay_and_partial():
    q = {k: k for k in bridge.KEYS}
    row = {**q, "status": "error", "partial": "label", "error": "set_cdl"}
    line = "DAC2/request/" + ";".join(k + "=" + v.encode().hex() for k, v in row.items()) + "/END"
    assert bridge.decode(q, line) == row
    for key in bridge.KEYS:
        with pytest.raises(ValueError):
            bridge.decode(q | {key: "other"}, line)
    with pytest.raises(ValueError, match="set_cdl"):
        driver.check_receipt(q, row)


def test_stage_links_fail_closed(tmp_path, bundle):
    root = tmp_path / "run"
    store.submit(bundle, root)
    (root / "media").symlink_to(tmp_path, target_is_directory=True)
    s = driver.advance(root, lambda _: pytest.fail("must not write"))
    assert "媒体目录" in s["error"]
    assert not (tmp_path / "timeline.fcpxml").exists()


def test_decoded_control_and_missing_effect(tmp_path):
    tm = build_timeline_map(
        Fraction(3),
        Fraction(25),
        [(Fraction(1), Fraction(2))],
        source={
            "display_width": 96,
            "display_height": 96,
            "audio_channels": 2,
            "video_stream_index": 0,
        },
    )
    src = tmp_path / "source.mp4"

    def encode(path, duration, filters):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=red:size=96x96:r=25:d={duration}",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=930:sample_rate=48000:duration={duration}",
                "-vf",
                filters,
                "-ac",
                "2",
                "-c:a",
                "aac",
                "-c:v",
                "libx264",
                str(path),
            ],
            check=True,
        )

    encode(src, 3, "null")
    encode(tmp_path / "before.mp4", 2, "null")
    encode(tmp_path / "after.mp4", 2, "hue=s=0:enable='lt(n,25)'")
    (tmp_path / "restored.mp4").write_bytes((tmp_path / "before.mp4").read_bytes())
    op = dict(start=0, end=25, saturation=0)
    stats = verify(tmp_path, {"video": str(src)}, tm, op)
    assert stats["frames"] == 50 and stats["control_frames"] == 25
    (tmp_path / "after.mp4").write_bytes((tmp_path / "before.mp4").read_bytes())
    with pytest.raises(ValueError, match="实际调色"):
        verify(tmp_path, {"video": str(src)}, tm, op)
    (tmp_path / "after.mp4").write_bytes(b"bad")
    with pytest.raises(ValueError):
        verify(tmp_path, {"video": str(src)}, tm, op)


def test_render_recovery_and_foreign_job(tmp_path, bundle):
    root = tmp_path / "run"
    state = store.submit(bundle, root)
    bind = dict(project="uid", library="local", folder="")
    ctx = driver.context(root, state)
    op = ctx[2]
    objects = ",".join(f"item{i},media" for i in range(len(ctx[1].kept_segments) * 2))
    snapshot = bind | dict(
        timeline="parent",
        origin="108000",
        objects=objects,
        target=f"item{op['segment']}",
        frames=str(plan.segments(ctx[1])[-1][1]),
        enabled="true",
        label="",
        saturation="1",
        balance="neutral",
    )
    store.save(root, state, "test", phase="before", receipts={"bind": bind, "prepare": snapshot})
    seen = []

    def check(q):
        seen.append(q)
        assert q["origin"] == 108000
        return (
            {k: str(q[k]) for k in bridge.KEYS}
            | snapshot
            | dict(status="ok", job="job1", render="Rendering")
        )

    assert driver.advance(root, check)["status"] == "rendering"

    def wrong_job(q):
        assert q["job"] == "job1"
        return check(q) | dict(job="job2", render="Complete")

    s = driver.advance(root, wrong_job)
    assert s["status"] == "retry" and s["phase"] == "before"
    assert seen[0]["request"] != seen[1]["request"]
    (root / "before.mp4").symlink_to(bundle["video"])
    assert driver.advance(root, lambda _: pytest.fail("must not render"))["phase"] == "before"


def test_malformed_json_and_invalid_drp(tmp_path):
    path = tmp_path / "input.json"
    for doc in ('{"a":1,"a":2}', '{"saturation":NaN}'):
        path.write_text(doc)
        with pytest.raises(ValueError):
            load(path)
    with pytest.raises(ValueError, match="DRP"):
        driver.verify_drp(path, {})


def test_partial_media_copy_is_not_published(tmp_path, bundle, monkeypatch):
    from davinci_ai_cut.edit_orchestrator import baseline

    root = tmp_path / "run"
    s = store.submit(bundle, root)

    def interrupted(src, out, size):
        out.write(src.read(4))
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(baseline.shutil, "copyfileobj", interrupted)
        with pytest.raises(KeyboardInterrupt):
            driver.context(root, s)
    path = root / "media" / Path(bundle["video"]).name
    assert not path.exists()
    staged, _, _ = driver.context(root, s)
    assert path.read_bytes() == Path(bundle["video"]).read_bytes()
    assert Path(staged["fcpxml"]).read_bytes().count(path.as_uri().encode()) == 1
    store.save(root, s, "test", phase="done", status="verified", proof={"frames": 30})
    path.write_bytes(b"changed")
    assert driver.advance(root)["status"] == "stopped"


def test_state_cannot_change_identity(tmp_path, bundle):
    root = tmp_path / "run"
    s = store.submit(bundle, root)
    store.save(root, s, "test", run="b" * 32, project="DAC_" + "b" * 32)
    with pytest.raises(ValueError, match="任务身份"):
        driver.advance(root)
