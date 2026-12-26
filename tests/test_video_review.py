"""成片像素检查、Vision 证据边界与输出保护。"""

import json
import subprocess
from fractions import Fraction
from types import SimpleNamespace

import pytest

from davinci_ai_cut.common import InputMediaError
from davinci_ai_cut.common.frame_selection import frame_selector
from davinci_ai_cut.common.srt import Cue
from davinci_ai_cut.video_review import ReviewConfig, captions
from davinci_ai_cut.video_review.__main__ import main
from davinci_ai_cut.video_review.frames import Frame, screen_checks


def test_cli_checks_real_decoded_default_video_stream_and_preserves_inputs(tmp_path):
    source = tmp_path / "多流 测试.mkv"
    output = tmp_path / "report.json"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=white:s=160x90:r=10:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=160x90:r=10:d=1[a];"
            "testsrc2=s=120x90:r=10:d=1,pad=160:90:20:0:black[b];"
            "[a][b]concat=n=2:v=1:a=0",
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-disposition:v:0",
            "0",
            "-disposition:v:1",
            "default",
            "-c:v",
            "ffv1",
            str(source),
        ],
        check=True,
    )
    original = source.read_bytes()
    args = [str(source), "--output", str(output)]
    assert main(args) == 0
    result = json.loads(output.read_text())
    assert result["schema_version"] == "1.0"
    assert result["source"]["video_stream_index"] == 1
    assert result["analysis"]["frame_count"] == 20
    assert result["checks"]["ghosting"]["status"] == "unverified"
    assert result["checks"]["face_overlap"]["status"] == "unverified"
    assert result["checks"]["subtitle_safe_area"]["status"] == "unverified"
    issues = {item["kind"]: item for item in result["issues"]}
    assert "flat_frame" not in issues
    assert issues["black_frame"]["start"] == "0/1"
    assert issues["black_frame"]["end"] == "1/1"
    assert issues["still_candidate"]["severity"] == "info"
    assert issues["still_candidate"]["evidence"]["frame_count"] == 10
    border = issues["black_border"]
    assert border["at"] == "00:00:01,000"
    assert border["end"] == "2/1"
    assert border["evidence"]["min_ratios"] == {"left": 0.125, "right": 0.125}
    assert main(args) == 1
    output.unlink()
    output.hardlink_to(source)
    assert main([*args, "--overwrite"]) == 1
    assert source.read_bytes() == original
    srt = tmp_path / "sub.srt"
    srt.write_text("not a subtitle")
    assert main([str(source), "--srt", str(srt), "-o", str(srt), "--overwrite"]) == 1
    assert main([str(source), "--srt", str(srt), "-o", str(tmp_path / "bad.json")]) == 1
    assert srt.read_text() == "not a subtitle"


def test_vfr_partial_tail_and_still_threshold():
    frames = [
        Frame(Fraction(0), 0, True, (), 0),
        Frame(Fraction(1, 4), 0, False, (0.02, 0, 0, 0), 1),
        Frame(Fraction(3, 4), 0, False, (0.02, 0, 0, 0), 0.08),
        Frame(Fraction(1), 0, False, (0, 0, 0, 0), 0.1),
    ]
    _, rows = screen_checks(frames, Fraction(1001, 1000), ReviewConfig(min_still_ms=750))
    assert [(r["kind"], r["start"], r["end"]) for r in rows] == [
        ("flat_frame", "0/1", "1/4"),
        ("black_border", "1/4", "1/1"),
        ("still_candidate", "1/4", "1/1"),
    ]
    checks, rows = screen_checks(frames[:1], Fraction(1, 3), ReviewConfig())
    assert checks["still_candidate"]["status"] == "unverified"
    assert checks["black_border"]["status"] == "unverified"
    assert rows[0]["end"] == "1/3"


def line(text, box):
    return {"text": text, "box": box, "confidence": 0.9}


def test_safe_area_and_faces_from_display_geometry():
    assert captions.safe_area(540, 960) == (60 / 1080, 170 / 1920, 960 / 1080, 1520 / 1920)
    assert captions.safe_area(1920, 1080) == (0.05, 60 / 1080, 0.95, 1020 / 1080)
    face = (0.25, 0.5, 0.75, 0.75)
    assert captions.face_overlap(face, [(0, 0, 0.5, 0.625)]) == 0.25
    assert captions.face_overlap(face, [(0, 0, 0.5, 0.625)] * 2) == 0.25
    assert captions.face_overlap(face, [(0, 0, 0.5, 0.4)]) == 0


def test_title_excluded_and_later_two_line_caption_preferred(monkeypatch):
    cues = [
        Cue(1, Fraction(0), Fraction(1), "新年有新气象"),
        Cue(2, Fraction(1), Fraction(2), "出门看天空"),
    ]
    title = line(cues[0].text, [0.1, 0.1, 0.9, 0.15])
    assert captions.match_caption(cues[0].text, [title]) is None
    face = [0.4, 0.5, 0.6, 0.7]
    samples = {
        5: {"lines": [title, line("新年有新气", [0.1, 0.55, 0.9, 0.6])], "faces": [face]},
        9: {
            "lines": [
                title,
                line("新年有", [0.1, 0.55, 0.93, 0.6]),
                line("新气象", [0.1, 0.61, 0.65, 0.66]),
            ],
            "faces": [face],
        },
        15: {"lines": [line("出门看天", [0.25, 0.5, 0.75, 0.55])], "faces": []},
        19: {"lines": [title], "faces": [face]},
    }

    def observe(meta, indices):
        assert indices == [3, 5, 6, 7, 8, 9, 13, 15, 16, 17, 18, 19]
        return {i: samples.get(i, {"lines": [], "faces": []}) for i in indices}

    monkeypatch.setattr(captions, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(captions.shutil, "which", lambda _: "/usr/bin/swift")
    monkeypatch.setattr(captions, "_observations", observe)
    meta = SimpleNamespace(duration="2/1", display_width=1080, display_height=1920)
    times = [Fraction(n, 10) for n in range(20)]
    checks, evidence, rows = captions.caption_checks(meta, times, cues, 2)
    assert checks["face_overlap"]["status"] == "partial"
    assert checks["face_overlap"]["checked_cues"] == 1
    assert checks["subtitle_safe_area"]["status"] == "sampled"
    assert [item["time"] for item in evidence] == ["9/10", "3/2"]
    assert evidence[0]["caption"]["text"] == "新年有\n新气象"
    assert evidence[0]["display_state"] == "progressive_reveal"
    assert evidence[1]["display_state"] == "inconclusive"
    assert checks["subtitle_truncation"]["unverified_count"] == 1
    assert [(r["kind"], r["start"]) for r in rows] == [
        ("subtitle_outside_safe_area", "9/10"),
        ("face_overlap", "9/10"),
    ]

    def unavailable(meta, indices):
        raise subprocess.TimeoutExpired("swift", 300)

    monkeypatch.setattr(captions, "_observations", unavailable)
    checks, samples, issues = captions.caption_checks(meta, times, cues, 2)
    assert not samples and not issues
    assert all(report["status"] == "unverified" for report in checks.values())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"border_ratio": float("nan")},
        {"still_difference": float("inf")},
        {"min_border_ms": 0},
        {"min_still_ms": -1},
        {"max_vision_samples": 0},
    ],
)
def test_invalid_threshold(kwargs):
    with pytest.raises(InputMediaError):
        ReviewConfig(**kwargs).validate()


def test_ffmpeg_long_selection():
    expr = frame_selector(list(range(0, 1000, 2)))
    selected = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=8x8:r=100:d=10",
            "-vf",
            f"select='{expr}'",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        ],
        check=True,
        capture_output=True,
    )
    assert len(selected.stdout) == 500 * 8 * 8 * 3 // 2
