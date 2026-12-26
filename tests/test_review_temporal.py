"""可复现的无损帧序列，分别验证背景、停顿与时域混合。"""

import subprocess

from davinci_ai_cut.video_review import review_video

W, H = 160, 90


def _box(x, background=80, level=224):
    frame = bytearray([background]) * (W * H)
    for y in range(28, 60):
        start = y * W + x
        frame[start : start + 28] = bytes([level]) * 28
    return bytes(frame)


def _check(path, frames):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-s",
            f"{W}x{H}",
            "-r",
            "10",
            "-i",
            "-",
            "-c:v",
            "ffv1",
            str(path),
        ],
        input=b"".join(frames),
        check=True,
    )
    return review_video(path)


def test_static_short_duplicate_and_freeze_have_different_evidence(tmp_path):
    stationary = _check(tmp_path / "still.mkv", [_box(20)] * 15)
    assert stationary["checks"]["duplicate_frames"]["identical_pairs"] == 14
    (hold,) = stationary["issues"]
    assert hold["evidence"]["classification"] == "static_scene"
    assert hold["severity"] == "info"

    moving = [_box(x) for x in range(12, 120, 6)]
    sample = moving[:3] + [moving[2]] + moving[3:10] + [moving[9]] * 11 + moving[10:]
    result = _check(tmp_path / "freeze.mkv", sample)
    assert result["checks"]["duplicate_frames"]["identical_pairs"] == 12
    assert result["checks"]["temporal_blend"]["candidates"] == 0
    repeat, frozen = result["issues"]
    assert (repeat["kind"], repeat["at"]) == ("adjacent_duplicate", "00:00:00,200")
    assert (frozen["kind"], frozen["start"], frozen["end"]) == ("freeze_candidate", "1/1", "11/5")
    assert frozen["evidence"]["motion_before"] and frozen["evidence"]["motion_after"]


def test_only_a_moving_region_blended_with_its_neighbors_is_flagged(tmp_path):
    a, b = _box(20), _box(100)
    double = bytes((x + y) // 2 for x, y in zip(a, b, strict=True))
    result = _check(tmp_path / "mix.mkv", [a, double, b])
    (hit,) = result["issues"]
    assert (hit["kind"], hit["at"]) == ("ghosting_candidate", "00:00:00,100")
    assert hit["evidence"]["neighbor_frames"] == [0, 2]
    assert result["checks"]["temporal_blend"]["triplets"] == 1
    assert result["checks"]["ghosting"]["status"] == "unverified"
    assert result["checks"]["duplicate_frames"]["identical_pairs"] == 0

    clean = _check(tmp_path / "moving.mkv", [a, _box(60), b])
    assert not clean["issues"]
    fade = _check(tmp_path / "fade.mkv", [_box(20, level=v) for v in (120, 160, 200)])
    assert not fade["issues"]


def test_black_tail_is_not_silenced_and_card_requires_context(tmp_path):
    body = [_box(18), _box(30), _box(42)]
    black = _check(tmp_path / "black.mkv", body + [bytes(W * H)] * 7)
    assert any(row["kind"] == "black_frame" and row["start"] == "3/10" for row in black["issues"])
    assert not any(row["kind"] == "end_card_candidate" for row in black["issues"])

    graphic = [_box(x, background=0) for x in range(52, 92, 5)]
    card = _check(tmp_path / "card.mkv", body + graphic)
    assert [(r["kind"], r["start"]) for r in card["issues"]] == [("end_card_candidate", "3/10")]
    interior = _check(tmp_path / "dark.mkv", body + graphic + body)
    assert [r["kind"] for r in interior["issues"]] == ["dark_background"]
    uncertain = _check(tmp_path / "unverified.mkv", body + [graphic[0]] * 8)
    assert "dark_background" in {r["kind"] for r in uncertain["issues"]}
    assert not any(r["kind"] == "end_card_candidate" for r in uncertain["issues"])
