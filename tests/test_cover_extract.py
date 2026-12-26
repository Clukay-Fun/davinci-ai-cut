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
from davinci_ai_cut.cover_extract.ranking import difference, rank, score, visual_similarity


def test_clear_still_first_and_remove_neighbors_and_duplicates():
    flat = bytes(25)
    dot = bytes([0] * 12 + [255] + [0] * 12)
    negative = bytes(255 - n for n in dot)
    still = score(0, F(0), dot, 5, 5, [dot, dot])
    near = score(1, F(1, 5), negative, 5, 5, [negative])
    duplicate = score(2, F(1), dot, 5, 5, [negative])
    moving = score(3, F(2), negative, 5, 5, [flat, dot])
    soft = score(4, F(3), flat, 5, 5, [flat])
    ranking = rank([soft, moving, duplicate, near, still], 3, F(1, 2), 2)
    # 有清晰帧时，不再像旧排名一样用纯色候选补满数量。
    assert ranking.selected == [still, moving]
    assert {d["frame_index"]: d["reason"] for d in ranking.discarded} == {
        1: "time_gap",
        2: "gray_duplicate",
        4: "low_detail",
    }
    assert soft.sharpness < ranking.threshold < still.sharpness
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
        CoverConfig(similarity_threshold=float("nan")),
        CoverConfig(similarity_threshold=0),
        CoverConfig(similarity_threshold=1.1),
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
        assert item["selection_reason"]
        assert item["quality_score"] > 0
        previous = report["candidates"][: rank_index - 1]
        assert [p["against_rank"] for p in item["comparisons"]] == list(range(1, rank_index))
        for pair, other in zip(item["comparisons"], previous, strict=True):
            assert pair["against_frame_index"] == other["frame_index"]
            assert pair["against_time"] == other["time"]
            assert F(pair["time_gap"]) == abs(F(item["time"]) - F(other["time"]))
        assert item["max_similarity_to_previous"] == max(
            (pair["similarity"] for pair in item["comparisons"]), default=None
        )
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
    assert "请求 5 张" in report["warnings"][0]
    assert "输出 1 张" in report["warnings"][0]
    assert sum(report["selection"]["discarded_counts"].values()) == 2


def test_grid_rejects_near_duplicate_with_light_and_texture_change_far_apart():
    original = bytes(44 if (i // 64 // 8 + i % 64 // 8) % 2 else 176 for i in range(64 * 64))
    # 整体亮度、像素噪声和小块细节均不同。单看平均灰度差或时间间距会重复选中。
    changed = bytes(
        x + (20 if i < 128 else 0) + (2 if i % 2 else 10) for i, x in enumerate(original)
    )
    first = score(0, F(0), original, 64, 64, [original])
    second = score(300, F(10), changed, 64, 64, [original])
    assert difference(original, changed) > 2
    sim = visual_similarity(first, second)
    assert 0.97 < sim < 1
    result = rank([first, second], 5, F(2), 2)
    assert result.selected == [first]
    assert result.discarded[0]["reason"] == "visual_duplicate"
    assert result.discarded[0]["similarity"] == sim
    assert result.discarded[0]["against_rank"] == 1
    assert len(rank([first, second], 5, F(2), 2, similarity_threshold=1).selected) == 2


def test_diversity_only_breaks_ties_between_similarly_good_frames():
    first_pixels = bytes(50 if i % 2 else 200 for i in range(100))

    def variant(i, changed, motion):
        pixels = bytes(250 - v if j < changed else v for j, v in enumerate(first_pixels))
        other = bytes(v + motion for v in pixels)
        return score(i, F(i), pixels, 10, 10, [other])

    first = variant(0, 0, 0)
    similar = variant(1, 10, 1)
    diverse = variant(2, 60, 1)
    extreme_motion = variant(3, 100, 40)
    assert visual_similarity(first, diverse) < visual_similarity(first, similar)
    assert visual_similarity(first, extreme_motion) < visual_similarity(first, diverse)
    result = rank([similar, first, extreme_motion, diverse], 2, F(0), 2)
    assert result.selected == [first, diverse]
    assert len(result.discarded) == 2
    assert result.quality[extreme_motion.frame] < result.quality[diverse.frame] * 0.9


def test_c_similar_to_a_but_not_b_is_rejected_against_the_set():
    pixels = bytes(50 if i % 2 else 200 for i in range(100))
    inverse = bytes(250 - v for v in pixels)
    brighter = bytes(v + 7 + i % 3 for i, v in enumerate(pixels))
    a = score(0, F(0), pixels, 10, 10, [pixels])
    b = score(90, F(3), inverse, 10, 10, [inverse])
    c = score(180, F(6), brighter, 10, 10, [pixels])
    assert difference(a.pixels, c.pixels) > 2
    assert visual_similarity(c, b) < 0.97 < visual_similarity(c, a)

    result = rank([a, b, c], 3, F(2), 2)
    assert result.selected == [a, b]
    (rejected,) = result.discarded
    assert rejected["frame_index"] == c.frame and rejected["compared_count"] == 2
    assert [p["similarity"] for p in result.comparisons[c.frame]] == [
        visual_similarity(c, a),
        visual_similarity(c, b),
    ]
    (conflict,) = rejected["conflicts"]
    assert conflict["reasons"] == ["visual_duplicate"]
    assert conflict["against_rank"] == 1 and conflict["against_frame_index"] == a.frame
    assert F(conflict["time_gap"]) == 6
    assert conflict["gray_difference"] == difference(a.pixels, c.pixels)
    assert conflict["similarity"] == visual_similarity(c, a)


def test_discarded_frame_lists_every_conflicting_rank_and_metric():
    pixels = bytes(50 if i % 2 else 200 for i in range(100))
    inverse = bytes(250 - v for v in pixels)
    a = score(0, F(0), pixels, 10, 10, [pixels])
    b = score(60, F(2), inverse, 10, 10, [inverse])
    c = score(30, F(1), pixels, 10, 10, [pixels])
    result = rank([c, b, a], 3, F(2), 2)
    assert result.selected == [a, b]
    (rejected,) = result.discarded
    assert rejected["reason"] == "time_gap"
    assert [(p["against_rank"], p["reasons"]) for p in rejected["conflicts"]] == [
        (1, ["time_gap", "gray_duplicate", "visual_duplicate"]),
        (2, ["time_gap"]),
    ]


def test_diversity_uses_worst_similarity_even_when_latest_pick_is_different():
    pixels = bytes(50 if i % 2 else 200 for i in range(100))

    def variant(i, changed):
        values = bytes(250 - v if j < changed else v for j, v in enumerate(pixels))
        # 仅 A 完全静止，其余帧只有一个像素变化，保证仍在同一质量档内。
        neighbor = values if i == 0 else bytes([values[0] + 1]) + values[1:]
        return score(i, F(i), values, 10, 10, [neighbor])

    a, b, c, d = (variant(i, n) for i, n in enumerate((0, 100, 10, 50)))
    assert visual_similarity(c, b) < visual_similarity(d, b)
    assert visual_similarity(c, a) > max(visual_similarity(d, x) for x in (a, b))
    result = rank([a, b, c, d], 4, F(0), 2)
    assert min(result.quality.values()) >= 0.9 * max(result.quality.values())
    assert result.selected == [a, b, d, c]
    assert max(p["similarity"] for p in result.comparisons[c.frame]) == visual_similarity(c, a)
