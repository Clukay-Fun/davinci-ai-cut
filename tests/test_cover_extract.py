"""封面抽帧、排名与实际 PNG 的回归验证。"""

import json
import struct
import subprocess
from fractions import Fraction as F
from pathlib import Path

import pytest

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.frame_selection import frame_selector
from davinci_ai_cut.cover_extract import CoverConfig
from davinci_ai_cut.cover_extract.__main__ import main
from davinci_ai_cut.cover_extract.extract import _sample
from davinci_ai_cut.cover_extract.ranking import rank, score


def test_clear_still_first_and_remove_neighbors_and_duplicates():
    flat = bytes(25)
    dot = bytes([0] * 12 + [255] + [0] * 12)
    negative = bytes(255 - n for n in dot)
    still = score(0, F(0), dot, 5, 5, [dot, dot])
    near = score(1, F(1, 5), negative, 5, 5, [negative])
    duplicate = score(2, F(1), dot, 5, 5, [negative])
    moving = score(3, F(2), negative, 5, 5, [flat, dot])
    soft = score(4, F(3), flat, 5, 5, [flat])
    results, threshold = rank([soft, moving, duplicate, near, still], 3, F(1, 2), 2)
    assert results == [still, moving, soft]
    assert soft.sharpness < threshold < still.sharpness
    assert still.motion == 0 < moving.motion
    with pytest.raises(InputMediaError):
        score(0, F(0), flat, 5, 5, [b""])


def test_nonuniform_pts_and_sparse_half_open_range():
    times = [F(0), F(1, 25), F(2, 25), F(1, 4), F(1, 3)]
    assert _sample(times, F(1, 30), F(1, 3), F(1, 10)) == [1, 3]
    assert _sample(times, F(0), F(1), F(1, 60)) == list(range(len(times)))
    with pytest.raises(InputMediaError):
        _sample(times, F(1, 2), F(1), F(1))


@pytest.mark.parametrize(
    "config",
    [
        CoverConfig(interval=F(0)),
        CoverConfig(count=0),
        CoverConfig(duplicate_threshold=float("nan")),
        CoverConfig(start=F(2)),
        CoverConfig(end=F(3)),
        CoverConfig(min_gap=F(-1)),
        CoverConfig(interval=F(1, 1000)),
    ],
)
def test_invalid_parameters(config):
    with pytest.raises(InputMediaError):
        config.bounds(F(2))


def test_long_frame_selection_is_accepted_by_ffmpeg():
    # 线性累加 eq(n,...) 会超过 FFmpeg 的表达式深度限制。
    indices = list(range(0, 1200, 3))
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=8x8:r=120:d=10",
            "-vf",
            f"select='{frame_selector(indices)}',format=gray",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    assert len(result.stdout) == 8 * 8 * len(indices)


def test_cli_keeps_display_size_and_only_writes_selected_frames(tmp_path: Path):
    src = tmp_path / "source.mp4"
    video = tmp_path / "旋转 后.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=96x64:r=10:d=1",
            "-c:v",
            "libx264",
            str(src),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-display_rotation:v:0",
            "90",
            "-i",
            str(src),
            "-c",
            "copy",
            str(video),
        ],
        check=True,
    )
    output = tmp_path / "png"
    args = [
        str(video),
        "--output-dir",
        str(output),
        "--start",
        "1/5",
        "--end",
        "0.9",
        "--interval",
        "0.2",
        "--min-gap",
        "0",
        "--duplicate-threshold",
        "0",
        "--count",
        "3",
    ]
    assert main(args) == 0
    report = json.loads((output / "cover_report.json").read_bytes())
    assert report["sampling"]["sample_count"] == 4
    assert report["schema_version"] == "1.0"
    assert report["source"]["display_width"] == 64
    assert len(report["candidates"]) == 3
    for rank_index, item in enumerate(report["candidates"], 1):
        assert item["rank"] == rank_index
        assert item["frame_index"] in (2, 4, 6, 8)
        assert F(item["time"]) == F(item["frame_index"], 10)
        png = Path(item["path"]).read_bytes()
        assert png.startswith(b"\x89PNG")
        assert struct.unpack(">II", png[16:24]) == (64, 96)
        expected = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(video),
                "-vf",
                f"select='eq(n,{item['frame_index']})'",
                "-frames:v",
                "1",
                "-c:v",
                "png",
                "-f",
                "image2pipe",
                "-",
            ]
        )
        assert png == expected
    assert main(args) == 1
    original = video.read_bytes()
    first = output / "cover_01.png"
    first.unlink()
    first.hardlink_to(video)
    assert main([*args, "--overwrite"]) == 1
    assert video.read_bytes() == original


def test_static_short_clip_reports_only_unique_frame(tmp_path: Path):
    video = tmp_path / "flat.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=white:s=64x64:r=30:d=0.1",
            "-c:v",
            "libx264",
            str(video),
        ],
        check=True,
    )
    assert (
        main([str(video), "--output-dir", str(tmp_path), "--interval", "0.01", "--min-gap", "0"])
        == 0
    )
    report = json.loads((tmp_path / "cover_report.json").read_bytes())
    assert report["sampling"]["sample_count"] == 3
    assert len(report["candidates"]) == 1
    assert report["candidates"][0]["low_detail"]
    assert report["warnings"]
