"""Exact presented samples, not compressed packets or rescaled clocks."""

import subprocess
from dataclasses import replace

import pytest

from davinci_ai_cut.edit_orchestrator import repair_compare as pixels


def encode(path, frames, *, tb=15360):
    # Intra lossless only in this test. A one-code-value mutation must survive.
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-video_size",
            "64x96",
            "-framerate",
            "30",
            "-pixel_format",
            "yuv420p",
            "-i",
            "-",
            "-vf",
            "setsar=1,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
            "-c:v",
            "libx264",
            "-g",
            "1",
            "-crf",
            "0",
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-video_track_timescale",
            str(tb),
            str(path),
        ],
        check=True,
        input=b"".join(frames),
    )
    return pixels.hashes(path, len(frames))


def ramp():
    return bytearray((x + 2 * y) % 170 + 36 for y in range(96) for x in range(64)) + bytearray(
        [128] * 3072
    )


def test_raw_frame_integrity_boundaries_and_title_band(tmp_path):
    frames = [ramp() for _ in range(6)]
    before = encode(tmp_path / "base.mp4", frames)
    scopes = [dict(start=2, end=4)]
    assert before.timing == tuple((512 * i, 512) for i in range(6))
    frames[2][4] += 1
    inside = encode(tmp_path / "inside.mp4", frames)
    assert pixels.stats(before, inside, scopes)["inside_changed"] == [1]
    assert pixels.stats(before, inside, scopes)["outside_changed"] == []
    crop = pixels.hashes(tmp_path / "base.mp4", 6, exclude_title=True)
    assert crop == pixels.hashes(tmp_path / "inside.mp4", 6, exclude_title=True)
    # A gate one frame early, exactly at end, or a nearly invisible UV leak.
    frames[1][60 * 64 + 5] += 1
    frames[4][-1] += 1
    spill = encode(tmp_path / "spill.mp4", frames)
    assert pixels.stats(before, spill, scopes)["outside_changed"] == [1, 4]
    assert crop != pixels.hashes(tmp_path / "spill.mp4", 6, exclude_title=True)
    with pytest.raises(ValueError, match="帧数"):
        pixels.hashes(tmp_path / "base.mp4", 5)
    with pytest.raises(ValueError, match="时基"):
        pixels.stats(spill, encode(tmp_path / "clock.mp4", frames, tb=30000), scopes)


@pytest.mark.parametrize("drift", ["zoom", "grade", "caption"])
def test_actual_decoded_off_target_changes(tmp_path, drift):
    frames = [ramp() for _ in range(5)]
    before = encode(tmp_path / "base.mp4", frames)
    frames[2][0] += 1
    for i, frame in enumerate(frames):
        if drift == "zoom":
            orig = bytes(frame)
            for y in range(96):
                for x in range(64):
                    frame[y * 64 + x] = orig[(y * 9 // 10 + 5) * 64 + x * 9 // 10 + 3]
        if drift == "grade":
            frame[:6144] = bytes(v + 1 for v in frame[:6144])
        if drift == "caption" and i == 3:
            frame[65 * 64 : 66 * 64] = bytes([200]) * 64
    after = encode(tmp_path / "changed.mp4", frames)
    result = pixels.stats(before, after, [dict(start=2, end=3)])
    assert result["outside_changed"] == ([3] if drift == "caption" else [0, 1, 3, 4])


def probe():
    picture = dict(
        width=64,
        height=96,
        sample_aspect_ratio="1:1",
        pix_fmt="yuv420p",
        color_range="tv",
        color_space="bt709",
        color_transfer="bt709",
        color_primaries="bt709",
        chroma_location="left",
    )
    stream = dict(
        **picture,
        codec_name="h264",
        profile="High",
        level=40,
        field_order="progressive",
        time_base="1/15360",
        start_pts=0,
        nb_frames="2",
        avg_frame_rate="30/1",
        r_frame_rate="30/1",
    )
    frames = [
        dict(
            **picture, pts=i * 512, best_effort_timestamp=i * 512, duration=512, interlaced_frame=0
        )
        for i in range(2)
    ]
    return dict(streams=[stream], frames=frames)


@pytest.mark.parametrize(
    "field,value",
    [
        ("pts", 511),
        ("duration", 513),
        ("best_effort_timestamp", 0),
        ("pix_fmt", "yuv422p"),
        ("width", 62),
        ("color_range", "pc"),
        ("color_space", "unknown"),
        ("interlaced_frame", 1),
        ("sample_aspect_ratio", "2:1"),
        ("chroma_location", "center"),
    ],
)
def test_frame_never_negotiates_a_different_format_or_clock(field, value):
    doc = probe()
    pixels.validate_probe(doc, 2)
    doc["frames"][1][field] = value
    with pytest.raises(ValueError):
        pixels.validate_probe(doc, 2)


def test_reject_uniform_conversion_and_rotated_streams():
    for field, value in [
        ("pix_fmt", "yuv444p"),
        ("color_primaries", "unknown"),
        ("side_data_list", [dict(side_data_type="Display Matrix")]),
    ]:
        doc = probe()
        for s in doc["streams"] + doc["frames"]:
            s[field] = value
        with pytest.raises(ValueError):
            pixels.validate_probe(doc, 2)


def test_framehash_metadata_and_buffer_contract():
    fmt, clock = pixels.validate_probe(probe(), 2)
    raw = (
        "#format: frame checksums\n#version: 2\n#hash: SHA256\n#tb 0: 1/15360\n"
        "#media_type 0: video\n#codec_id 0: rawvideo\n#dimensions 0: 64x96\n#sar 0: 1/1\n"
        f"0,0,0,512,9216,{'a' * 64}\n0,512,512,512,9216,{'b' * 64}\n"
    )
    before = pixels.parse(raw.encode(), fmt, clock)
    assert before == pixels.parse(raw.replace(",", ",  ").encode(), fmt, clock)
    for key, value in [
        ("1/15360", "1/30"),
        ("9216", "9215"),
        ("512,512", "511,511"),
        ("rawvideo", "h264"),
        ("SHA256", "MD5"),
        ("b" * 64, "b" * 63),
        ("64x96", "96x64"),
    ]:
        with pytest.raises(ValueError):
            pixels.parse(raw.replace(key, value).encode(), fmt, clock)
    with pytest.raises(ValueError, match="色彩"):
        pixels.stats(before, replace(before, format=fmt | dict(color_space="bt2020nc")), [])
