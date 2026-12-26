"""镜头、音频包络与字幕框证据。"""

import json
import subprocess
from fractions import Fraction as F
from pathlib import Path

import pytest

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.reference_analyze import ReferenceConfig, analyze_reference
from davinci_ai_cut.reference_analyze.__main__ import main
from davinci_ai_cut.reference_analyze.report import _caption_positions, _rhythm


def _movie(path: Path, *, audio: bool, cut: bool) -> None:
    color = "color=black:s=96x64:r=30000/1001:d=1"
    if cut:
        color += ",drawbox=color=white:t=fill:enable='gte(n,10)'"
    args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", color]
    if audio:
        sound = "aevalsrc=exprs='if(lt(t,0.5),0,0.5*sin(2*PI*200*t))':s=48000:d=0.955"
        args += ["-f", "lavfi", "-i", sound, "-map", "1:a", "-c:a", "pcm_s16le"]
    subprocess.run([*args, "-map", "0:v", "-c:v", "libx264", str(path)], check=True)


def test_actual_cfr_cut_uses_pts_not_milliseconds_and_no_audio(tmp_path: Path):
    movie = tmp_path / "镜头.mov"
    _movie(movie, audio=False, cut=True)
    output = tmp_path / "reference.json"
    args = [str(movie), "--output", str(output)]
    assert main(args) == 0
    data = json.loads(output.read_text())
    assert data["schema_version"] == "1.0"
    assert data["scene_detection"]["frame_count"] == 30
    cuts = data["scene_detection"]["cuts"]
    assert len(cuts) == 1 and cuts[0]["score"] > 0.3
    assert F(cuts[0]["time"]) == F(10 * 1001, 30000)
    assert data["rhythm"]["shot_count"] == 2
    assert data["rhythm"]["median_duration"] == "1001/2000"
    assert data["loudness_envelope"]["status"] == "unavailable"
    assert data["subtitle_positions"]["status"] == "unavailable"
    assert main(args) == 1
    assert main([*args, "--overwrite", "--scene-threshold", "1"]) == 0
    assert json.loads(output.read_text())["rhythm"]["cut_count"] == 0
    original = movie.read_bytes()
    assert main([str(movie), "--output", str(movie), "--overwrite"]) == 1
    assert movie.read_bytes() == original


def test_rms_change_does_not_create_a_cut_and_tail_is_not_padded(tmp_path: Path):
    movie = tmp_path / "音频在前.mov"
    _movie(movie, audio=True, cut=False)
    data = analyze_reference(movie)
    assert data["source"]["audio_stream_index"] == 0
    assert data["source"]["video_stream_index"] == 1
    assert data["rhythm"]["cut_count"] == 0
    assert data["rhythm"]["shot_count"] == 1
    env = data["loudness_envelope"]
    assert env["window_samples"] == 4800
    assert len(env["windows"]) == 10
    silent, loud = env["windows"][1], env["windows"][6]
    assert silent["rms_dbfs"] is None and silent["digital_silence"]
    assert loud["rms_dbfs"] == pytest.approx(-9.03, abs=0.01)
    assert loud["video_start"] == "3/5"
    assert env["windows"][-1]["sample_count"] == 2640
    json.dumps(data, allow_nan=False)


def test_rhythm_window_edges_are_not_double_counted():
    result = _rhythm(F(25), [F(1), F(10), F(11), F(12)])
    assert [w["cut_count"] for w in result["windows_10s"]] == [1, 3, 0]
    assert result["mean_duration"] == "5/1"
    assert result["median_duration"] == "1/1"
    assert result["cuts_per_minute"] == 9.6
    assert sum(F(s["duration"]) for s in result["shots"]) == F(25)


@pytest.mark.parametrize(
    "config",
    [
        ReferenceConfig(scene_threshold=float("nan")),
        ReferenceConfig(scene_threshold=0),
        ReferenceConfig(min_cut_gap_ms=-1),
        ReferenceConfig(window_ms=0),
    ],
)
def test_invalid_parameters(config):
    with pytest.raises(InputMediaError):
        config.validate()


def test_verified_caption_samples_only(tmp_path: Path):
    source = {
        "source_file_sha256": "a" * 64,
        "file_size_bytes": 8234,
        "video_stream_index": 0,
        "display_width": 720,
        "display_height": 1280,
        "duration": "2/1",
    }
    path = tmp_path / "review.json"
    caption = {
        "similarity": 0.9,
        "min_ocr_confidence": 0.8,
        "boxes": [[0.1, 0.5, 0.9, 0.6], [0.25, 0.62, 0.8, 0.7]],
    }
    data = {
        "schema_version": "1.0",
        "source": source,
        "caption_samples": [
            {"cue_index": 1, "time": "1/4", "caption": caption},
            {"cue_index": 2, "time": "1/2", "caption": None},
        ],
    }
    path.write_text(json.dumps(data))
    positions = _caption_positions(path, source)
    assert positions["status"] == "sampled"
    assert positions["matched_count"] == 1 and positions["sample_count"] == 2
    assert positions["median_center_y"] == pytest.approx(0.6)
    assert positions["samples"][0]["left"] == 0.1
    with pytest.raises(InputMediaError):
        _caption_positions(path, {**source, "source_file_sha256": "b" * 64})
    caption["similarity"] = 0.4
    path.write_text(json.dumps(data))
    assert _caption_positions(path, source)["status"] == "unavailable"
    caption["similarity"] = 1.0
    caption["boxes"] = [[1, 0, 0, 1]]
    path.write_text(json.dumps(data))
    with pytest.raises(InputMediaError):
        _caption_positions(path, source)


def test_short_flash_and_audio_origin(tmp_path: Path):
    video = tmp_path / "flash.mov"
    flash = "color=black:s=64x64:r=60:d=0.5,drawbox=color=gray:t=fill:enable='between(n,10,11)'"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            flash,
            "-itsoffset",
            "0.125",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=400:duration=0.34:sample_rate=48000",
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            str(video),
        ],
        check=True,
    )
    separate = analyze_reference(video, ReferenceConfig(min_cut_gap_ms=0))
    assert [c["time"] for c in separate["scene_detection"]["cuts"]] == ["1/6", "1/5"]
    assert analyze_reference(video)["rhythm"]["cut_count"] == 1
    first = separate["loudness_envelope"]["windows"][0]
    assert first["audio_start"] == "0/1" and first["video_start"] == "1/8"
