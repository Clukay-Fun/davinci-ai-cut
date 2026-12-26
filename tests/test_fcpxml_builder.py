"""检查帧网格、素材边界、时间码、跨切口字幕与报告准入。"""

import json
import os
import xml.etree.ElementTree as ET
from dataclasses import replace
from fractions import Fraction as F
from itertools import pairwise
from pathlib import Path

import pytest

from davinci_ai_cut.common.errors import InputMediaError, OutputConflictError
from davinci_ai_cut.common.outputs import check_paths, read_json, write_outputs
from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.fcpxml_builder import TimelineMap, build_timeline_map
from davinci_ai_cut.fcpxml_builder.__main__ import main
from davinci_ai_cut.fcpxml_builder.fcpxml import parse_timecode, render_fcpxml
from davinci_ai_cut.fcpxml_builder.report import approved_cuts, check_metadata
from davinci_ai_cut.fcpxml_builder.srt import remap_srt
from davinci_ai_cut.silence_report import SilenceReportUnusableError, analyze_silence
from davinci_ai_cut.video_probe import probe_video
from test_silence_report import _make_video_and_transcript


@pytest.mark.parametrize("fps", [F(24_000, 1001), F(30_000, 1001), F(30)])
def test_quantization_and_continuous_offsets(fps):
    duration = F(101, 2) / fps
    cuts = [
        (F(1, 5) / fps, F(81, 10) / fps),
        (9 / fps, 12 / fps),
        (F(121, 10) / fps, F(129, 10) / fps),
        (42 / fps, duration),
    ]
    mapping = build_timeline_map(duration, fps, cuts)
    payload = mapping.to_dict()
    assert [(c.first, c.stop) for c in mapping.cuts if c.applied] == [(1, 8), (9, 12), (42, 49)]
    assert payload["dropped_cuts"] == [{"cut_index": 2, "reason": "quantized_to_empty"}]
    assert mapping.edited_duration == duration - 17 / fps
    assert payload["warnings"]
    segments = mapping.kept_segments
    assert segments[1].source_end - segments[1].source_start == 1 / fps
    assert segments[-1].source_end == duration
    assert segments[-1].source_end - segments[-1].source_start == F(3, 2) / fps
    for left, right in pairwise(segments):
        assert left.timeline_end == right.timeline_start
    for s in segments:
        for t in (s.source_start, (s.source_start + s.source_end) / 2):
            assert (
                mapping.map_timeline_time(mapping.map_source_time(t).timeline_time).source_time == t
            )
    assert mapping.map_timeline_time(mapping.edited_duration).source_time == duration
    assert mapping.map_timeline_time(mapping.edited_duration + 1).status == "out_of_bounds"


def test_cut_edges_and_ranges():
    mapping = build_timeline_map(F(10), F(25), [(0, 1), (3, 4), (4, 6), (8, 10)])
    assert mapping.map_source_time(F(-1)).status == "out_of_bounds"
    assert mapping.map_source_time(F(0)).nearest_prev_end is None
    assert mapping.map_source_time(F(1)).timeline_time == 0
    point = mapping.map_source_time(F(3))
    assert (point.status, point.cut_index, point.timeline_time) == ("deleted", 1, None)
    assert (point.nearest_prev_end, point.nearest_next_start) == (3, 6)
    assert mapping.map_source_time(F(6)).segment_index == 1
    assert mapping.map_timeline_time(F(2)).source_time == 6
    assert mapping.map_timeline_time(F(4)).source_time == 8
    assert mapping.map_source_time(F(9)).nearest_next_start is None
    assert not mapping.map_source_range(F(3), F(6))
    assert mapping.deleted_ranges(F(2), F(5)) == [(3, 4), (4, 5)]
    parts = mapping.map_source_range(F(2), F(7))
    assert all(p.partial for p in parts)
    assert mapping.map_timeline_range(F(1), F(3)) == parts


@pytest.mark.parametrize("cuts", [[(-1, 1)], [(0, 3)], [(0, 2)], [(0, 1), (0, 2)], [(1, 1)]])
def test_invalid_or_empty_timeline(cuts):
    with pytest.raises(InputMediaError):
        build_timeline_map(F(2), F(25), cuts)


def test_map_roundtrip_and_tamper():
    source = {"source_file_sha256": "a" * 64, "file_size_bytes": 12}
    mapping = build_timeline_map(F(3), F(30), [], source=source)
    payload = mapping.to_dict()
    assert TimelineMap.from_dict(payload) == mapping
    payload["kept_segments"][0]["timeline_end"] = "1/1"
    with pytest.raises(InputMediaError):
        TimelineMap.from_dict(payload)
    with pytest.raises(InputMediaError):
        TimelineMap.from_dict({"source": {}, "timeline": {}})


def test_remap_srt():
    text = (
        "\ufeff7\r\n0:00:00.2 --> 00:00:03,000 X1:23\r\n你好\r\n第二行\r\n\r\n"
        "00:00:01,000 --> 00:00:01,300\n删去\n\n"
        "00:00:02,200 --> 00:00:04,200\n部分\n"
    )
    mapping = build_timeline_map(F(4), F(25), [(1, 2)])
    output, report = remap_srt(text, mapping)
    cues = parse_srt(output)
    assert [(cue.start, cue.end) for cue in cues] == [(F(1, 5), 1), (1, 2), (F(6, 5), 3)]
    assert [cue.text for cue in cues] == ["你好\n第二行", "你好\n第二行", "部分"]
    assert report["dropped_cues"][0]["reason"] == "fully_deleted"
    assert report["split_cues"][0]["index"] == 7
    assert report["split_cues"][1]["clipped_at_end"]
    short = build_timeline_map(F(1, 5000), F(25), [])
    assert (
        remap_srt("00:00:00,000 --> 00:00:01,000\n尾", short)[1]["dropped_cues"][0]["reason"]
        == "rounded_to_zero"
    )
    with pytest.raises(InputMediaError, match="第 2 行"):
        parse_srt("1\n坏时间 --> 00:00:01,000\n字幕")


def test_source_timecode():
    fps = F(30000, 1001)
    assert parse_timecode("01:00:00:00", F(25)) == 3600
    assert parse_timecode("00:01:00;02", fps) == 1800 / fps
    assert parse_timecode("00:10:00;00", fps) == 17982 / fps
    for label in ("00:01:00;01", "00:60:00:01", "00:01:00:30", "bad"):
        with pytest.raises(InputMediaError):
            parse_timecode(label, fps)
    with pytest.raises(InputMediaError):
        parse_timecode("00:00:00;00", F(30))


def test_original_uri_display_rotation_and_source_tc(tmp_path):
    video = tmp_path / "甲 & 乙#1.mov"
    source = dict(
        video_path=str(video),
        display_width=1080,
        display_height=1920,
        rotation=-90,
        source_tc_start="3600/1",
        source_tc_format="NDF",
        audio_channels=2,
        audio_sample_rate=48000,
    )
    mapping = build_timeline_map(
        F(6343, 120),
        F(30),
        [(F(107, 16000), F(5887, 2000))],
        source=source,
        timeline_name="甲 & 乙",
    )
    root = ET.fromstring(render_fcpxml(mapping))
    assert root.get("version") == "1.10"
    fmt = root.find(".//format")
    assert [fmt.get(x) for x in ("width", "height", "frameDuration")] == ["1080", "1920", "1/30s"]
    assert root.find(".//media-rep").get("src") == video.resolve().as_uri()
    asset = root.find(".//asset")
    assert (asset.get("audioRate"), asset.get("duration")) == ("48000", "6343/120s")
    assert not root.findall(".//adjust-transform")
    first, second = root.findall(".//asset-clip")
    assert first.get("duration") == "1/30s"
    assert second.get("start") == f"{3600 + F(88, 30)}s"
    assert second.get("offset") == "1/30s"
    assert F(second.get("start")[:-1]) + F(second.get("duration")[:-1]) == 3600 + mapping.duration


@pytest.fixture
def media(tmp_path):
    video, transcript, data = _make_video_and_transcript(
        tmp_path,
        name="sample.mov",
        audio_filter="aevalsrc=0.2*sin(2*PI*400*t)*not(between(t\\,0.4\\,1.1)):s=16000:d=1.5",
    )
    data["time_mapping"].update(scan_complete=True, discontinuity_events=[])
    transcript.write_text(json.dumps(data))
    payload = analyze_silence(video, transcript).to_dict()
    assert approved_cuts(payload)
    path = tmp_path / "silence.json"
    path.write_text(json.dumps(payload))
    return video, path, payload


def test_report_admission_and_fps(media):
    video, path, report = media
    meta = probe_video(video)
    for status in ("vfr", "unknown"):
        with pytest.raises(SilenceReportUnusableError):
            check_metadata(replace(meta, vfr_status=status), report["source"], None)
    with pytest.raises(InputMediaError):
        check_metadata(replace(meta, timeline_frame_rate=None), report["source"], None)
    with pytest.raises(InputMediaError):
        check_metadata(meta, report["source"], F(60))
    for field, key, value in [
        ("usability", "usable_for_auto_cut", False),
        ("time_mapping", "scan_complete", False),
        ("time_mapping", "video_offset", "1/3"),
        ("source", "transcript_schema_version", "1.0"),
        ("summary", "overlap_with_protection_samples", 1),
    ]:
        data = read_json(path)
        data[field][key] = value
        with pytest.raises(SilenceReportUnusableError):
            approved_cuts(data)
    report["suggested_cut_ranges"][0]["sub_pause_end_sample"] = 0
    with pytest.raises(SilenceReportUnusableError):
        approved_cuts(report)


def test_cli_identity_and_overwrite(media, tmp_path):
    video, report, payload = media
    output = tmp_path / "timeline.fcpxml"
    map_path = tmp_path / "timeline.timeline_map.json"
    srt = tmp_path / "test.srt"
    srt.write_text("00:00:00,100 --> 00:00:01,400\n测试")
    args = [str(video), "--silence-report", str(report), "--output", str(output)]
    assert main([*args, "--input-srt", str(srt)]) == 1
    assert main([*args, "--map-output", str(output)]) == 1
    assert main([*args, "--map-output", str(report), "--overwrite"]) == 1
    assert main([*args, "--fps", "30/0"]) == 1
    assert not output.exists()
    assert main([*args, "--input-srt", str(srt), "--output-srt", str(tmp_path / "out.srt")]) == 0
    assert read_json(map_path)["srt_remap"]["split_cues"]
    assert main(args) == 1
    assert main([*args, "--overwrite"]) == 0
    original = output.read_bytes()
    payload["source"]["source_file_sha256"] = "0" * 64
    report.write_text(json.dumps(payload))
    assert main([*args, "--overwrite"]) == 1
    payload["schema_version"] = "0.9"
    report.write_text(json.dumps(payload))
    assert main([*args, "--overwrite"]) == 2
    assert output.read_bytes() == original


def test_safe_outputs_restore_on_late_failure(tmp_path, monkeypatch):
    video = tmp_path / "video.mov"
    video.write_bytes(b"original")
    for name, link in [("symlink", Path.symlink_to), ("hardlink", Path.hardlink_to)]:
        alias = tmp_path / name
        link(alias, video)
        with pytest.raises(OutputConflictError):
            check_paths([alias], inputs=[video], overwrite=True)
    first, second = tmp_path / "first", tmp_path / "second"
    first.write_text("keep")
    second.write_text("also keep")
    before = set(tmp_path.iterdir())
    replace_file = os.replace

    def fail_on_second(src, dst):
        if dst == second:
            raise OSError("publish failed")
        replace_file(src, dst)

    monkeypatch.setattr(os, "replace", fail_on_second)
    with pytest.raises(OSError, match="publish failed"):
        write_outputs({first: "new", second: "new"}, inputs=[video], overwrite=True)
    assert first.read_text() == "keep" and second.read_text() == "also keep"
    assert set(tmp_path.iterdir()) == before


def test_keep_full_frame_when_tail_would_be_too_short():
    duration = F(6443, 75)
    mapping = build_timeline_map(duration, F(30), [(F(2496, 30), duration)])
    assert mapping.cuts[-1].stop == 2576
    tail = mapping.kept_segments[-1]
    assert tail.source_end == duration
    assert (tail.source_end - tail.source_start) * 30 == F(6, 5)
    single = build_timeline_map(duration, F(30), [(F(2576, 30), duration)])
    assert single.to_dict()["dropped_cuts"][0]["reason"] == "preserve_tail_frame"
    assert single.edited_duration == duration


def test_new_files_rollback_and_no_replace_race(tmp_path, monkeypatch):
    first = tmp_path / "first"
    other = tmp_path / "other"
    link = os.link

    def publish(src, dst):
        if dst == other:
            other.write_text("concurrent")
        link(src, dst)

    monkeypatch.setattr(os, "link", publish)
    with pytest.raises(FileExistsError):
        write_outputs({first: "first", other: "second"}, inputs=[])
    assert list(tmp_path.iterdir()) == [other]
    assert other.read_text() == "concurrent"


@pytest.mark.parametrize("value", ['{"key":1,"key":2}', '{"v":NaN}', "[]"])
def test_reject_invalid_json(tmp_path, value):
    path = tmp_path / "invalid.json"
    path.write_text(value)
    with pytest.raises(InputMediaError):
        read_json(path)


def test_quoted_home_input_is_protected(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    video = tmp_path / "original.mov"
    video.write_bytes(b"original")
    with pytest.raises(OutputConflictError):
        write_outputs({video: "other"}, inputs=[Path("~/original.mov")], overwrite=True)
    assert video.read_bytes() == b"original"
