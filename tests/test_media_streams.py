"""V2 must follow V1's global stream index for evidence and actual pictures."""

import re
from fractions import Fraction
from pathlib import Path

import pytest

from davinci_ai_cut.color_grade.grade import analyze
from davinci_ai_cut.edit_orchestrator import model
from davinci_ai_cut.edit_orchestrator.baseline import fingerprint, load
from davinci_ai_cut.edit_orchestrator.director import source_sample
from davinci_ai_cut.edit_orchestrator.store import publish
from davinci_ai_cut.edit_orchestrator.verify import check_baseline, tool
from davinci_ai_cut.fcpxml_builder import build_timeline_map
from davinci_ai_cut.smart_reframe import track
from davinci_ai_cut.video_probe import probe_video


def encode(target, *args):
    tool(["ffmpeg", "-v", "error", "-xerror", "-n", *args, "-c:v", "ffv1", str(target)])


def two_views(tmp_path, default_second=False):
    source = tmp_path / "source.mkv"
    encode(
        source,
        "-f",
        "lavfi",
        "-i",
        "color=red:size=96x160:rate=6:duration=1",
        "-f",
        "lavfi",
        "-i",
        "color=blue:size=192x320:rate=6:duration=1",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=1",
        "-map",
        "2:a",
        "-map",
        "0:v",
        "-map",
        "1:v",
        "-disposition:v:0",
        "0",
        "-disposition:v:1",
        "default" if default_second else "0",
        "-c:a",
        "pcm_s16le",
    )
    index = probe_video(source).video_stream_index
    tm = build_timeline_map(Fraction(1), Fraction(6), [], source=dict(video_stream_index=index))
    return source, tm


def rgb(path):
    return tool(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            "scale=1:1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )


@pytest.mark.parametrize(("index", "channel"), [(1, 0), (2, 2)])
def test_v1_stream_drives_sheet_grades_and_vision(tmp_path, monkeypatch, index, channel):
    source, tm = two_views(tmp_path, default_second=index == 2)
    bundle = dict(video=str(source))
    publish(tmp_path / "admitted.json", dict(hashes=dict(video=fingerprint(source))))
    item = source_sample(tmp_path, bundle, tm, dict(source_frames=[0, 3]))
    assert item.evidence()["video_stream_index"] == index
    image = tmp_path / "sample.jpg"
    model.sheet(image, item.path, item.frames, item.stream_index)
    assert rgb(image)[channel] > 230
    assert all(s["rgb"][channel] > 230 for s in analyze(bundle, tm)[0]["samples"])

    run = track.run

    def observe(args):
        if args[0] == "ffmpeg":
            return run(args)
        assert len(args[2:]) == 2
        assert all(rgb(Path(jpeg))[channel] > 230 for jpeg in args[2:])
        return "[]\n[]\n"

    monkeypatch.setattr(track, "run", observe)
    assert track.locate(source, {0: 0, 1: 3}, index) == {"0": [], "1": []}


def test_director_cache_cannot_be_reused_for_another_stream(tmp_path, monkeypatch):
    source, _ = two_views(tmp_path)
    path = tmp_path / "director.json"
    identity = fingerprint(source)

    def respond(prompt, schema, samples):
        ticket = re.search(r"ticket 原样返回 ([0-9a-f]{20})", prompt)[1]
        return dict(ticket=ticket, result={}), []

    monkeypatch.setattr(model, "invoke", respond)

    def request(index):
        item = model.Sample(source, [0, 3], identity, index)
        return model.ask(path, "ai-director", "", {}, model.fields(), [item])

    assert request(1) == {}
    assert load(path)["evidence"] == [dict(source=identity, frames=[0, 3], video_stream_index=1)]
    with pytest.raises(ValueError, match="模型证据版本冲突"):
        request(2)


def test_missing_picture_cannot_be_sent_as_padding(tmp_path, monkeypatch):
    source, _ = two_views(tmp_path)
    monkeypatch.setattr(model, "command", lambda *_: pytest.fail("不应调用模型"))
    path = tmp_path / "director.json"
    request = model.Sample(source, [0, 999], fingerprint(source), 1)
    with pytest.raises(ValueError, match="采样缺帧"):
        model.ask(path, "ai-director", "", {}, model.fields(), [request])
    assert not path.exists()
    assert load(path.with_suffix(".failed.json"))["reason"] == "采样缺帧"
    for frames in ([True], [1, 1], [0, 0.5], [-1], [1, 0]):
        with pytest.raises(ValueError, match="采样位置无效"):
            model.sheet(tmp_path / "bad.jpg", source, frames, 1)


def test_replaced_preview_blocked_before_cli(tmp_path, monkeypatch):
    source = tmp_path / "preview.mp4"
    source.write_bytes(b"accepted")
    request = model.Sample(source, [0], fingerprint(source))
    monkeypatch.setattr(model, "command", lambda *_: pytest.fail("不应调用模型"))
    monkeypatch.setattr(model, "sheet", lambda *_: source.write_bytes(b"replaced"))
    with pytest.raises(ValueError, match="采样文件"):
        model.ask(tmp_path / "critic.json", "review", "", {}, model.fields(), [request])


def test_wrong_baseline_video_rejected_even_with_identical_cut_length(tmp_path):
    source, tm = two_views(tmp_path, default_second=True)
    bundle = dict(video=str(source))
    first, second = tmp_path / "first.mkv", tmp_path / "second.mkv"
    for i, output in enumerate((first, second), 1):
        encode(output, "-i", str(source), "-map", f"0:{i}", "-vf", "scale=192:320")
    proof = check_baseline(second, bundle, tm)
    assert proof["frames"] == 6 and proof["video_stream_index"] == 2 and proof["max_mae"] < 1
    with pytest.raises(ValueError, match="基线与主视频流不符"):
        check_baseline(first, bundle, tm)
