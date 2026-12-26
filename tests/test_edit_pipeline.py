"""经统一命令行串起各模块。使用临时带声视频和已审计的定时 token，不加载模型。"""

import json
import xml.etree.ElementTree as ET
from fractions import Fraction as F
from pathlib import Path

import pytest

from davinci_ai_cut.cli import main
from davinci_ai_cut.common.outputs import read_json
from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.fcpxml_builder import TimelineMap
from davinci_ai_cut.video_transcribe import snapshot_source_file
from test_silence_report import _make_tok, _make_video_and_transcript


@pytest.mark.parametrize(
    "command",
    [
        "fcpxml-builder",
        "subtitle-align",
        "cover-extract",
        "reference-analyze",
        "video-review",
    ],
)
def test_registered_command_help_and_errors(command, capsys):
    with pytest.raises(SystemExit) as success:
        main([command, "--help"])
    assert success.value.code == 0
    assert "--overwrite" in capsys.readouterr().out
    with pytest.raises(SystemExit) as failure:
        main([command])
    assert failure.value.code == 1


def run(*args: str | Path) -> int:
    return main([str(arg) for arg in args])


def test_real_report_xml_map_and_script_alignment(tmp_path):
    tokens = [_make_tok(0, 180, "甲"), _make_tok(1, 1200, "乙")]
    for token in tokens:
        token["video_relative_time"] = token["wav_relative_time"]
    video, transcript, data = _make_video_and_transcript(
        tmp_path,
        name="原片 & 测试.mov",
        tokens=tokens,
        audio_filter=r"aevalsrc=0.2*sin(2*PI*400*t)*not(between(t\,0.4\,1.1)):s=16000:d=1.5",
    )
    data["time_mapping"].update(scan_complete=True, discontinuity_events=[])
    data["audio"]["extracted_audio_origin"] = "0/1"
    data["speech_regions"] = []
    transcript.write_text(json.dumps(data))
    original = snapshot_source_file(video)
    script = tmp_path / "script.txt"
    script.write_text("甲\n乙")
    pauses = tmp_path / "pauses.json"
    xml = tmp_path / "edit.fcpxml"
    mapping = tmp_path / "timeline_map.json"
    aligned = tmp_path / "aligned.srt"
    assert run("silence-report", video, "--transcript", transcript, "--output", pauses) == 0
    assert (
        run(
            "fcpxml-builder",
            video,
            "--silence-report",
            pauses,
            "--output",
            xml,
            "--map-output",
            mapping,
        )
        == 0
    )
    arguments = (
        "subtitle-align",
        video,
        "--script",
        script,
        "--transcript",
        transcript,
        "--timeline-map",
        mapping,
        "--output",
        aligned,
    )
    assert run(*arguments) == 0
    payload = read_json(mapping)
    timeline = TimelineMap.from_dict(payload)
    cues = parse_srt(aligned.read_text())
    assert [c.text for c in cues] == ["甲", "乙"]
    assert cues[0].start == F(18, 100) and cues[1].start < F(6, 5)
    assert len(timeline.cuts) == 1
    assert [timeline.map_timeline_time(c.start).source_time for c in cues] == [F(18, 100), F(6, 5)]
    for cue in cues:
        assert len(timeline.map_timeline_range(cue.start, cue.end)) == 1
    root = ET.parse(xml).getroot()
    assert root.find(".//media-rep").get("src") == video.resolve().as_uri()
    clips = root.findall(".//asset-clip")
    assert len(clips) == len(timeline.kept_segments) == 2
    for clip, segment in zip(clips, timeline.kept_segments, strict=True):
        assert F(clip.get("offset")[:-1]) == segment.timeline_start
        assert F(clip.get("duration")[:-1]) == segment.source_end - segment.source_start
    payload["kept_segments"][0]["timeline_end"] = "0/1"
    mapping.write_text(json.dumps(payload))
    assert run(*arguments, "--overwrite") == 1
    assert parse_srt(aligned.read_text()) == cues
    assert snapshot_source_file(video) == original


def test_cover_review_and_reference_share_source_identity(tmp_path):
    video, _, _ = _make_video_and_transcript(tmp_path, name="reference.mov")
    review = tmp_path / "review.json"
    reference = tmp_path / "reference.json"
    folder = tmp_path / "covers"
    assert run("cover-extract", video, "--output-dir", folder, "--count", "2") == 0
    assert run("video-review", video, "--output", review) == 0
    assert run("reference-analyze", video, "--review-report", review, "--output", reference) == 0
    analysis = read_json(reference)
    checks = read_json(review)
    covers = read_json(folder / "cover_report.json")
    assert len({d["source"]["source_file_sha256"] for d in (covers, analysis, checks)}) == 1
    assert len(covers["candidates"]) == 1  # 全黑画面去重
    assert checks["checks"]["face_overlap"]["status"] == "unverified"
    assert analysis["subtitle_positions"]["status"] == "unavailable"
    assert analysis["scene_detection"]["frame_count"] == checks["analysis"]["frame_count"]
    assert analysis["rhythm"]["cut_count"] == 0
    assert analysis["loudness_envelope"]["status"] == "measured"
