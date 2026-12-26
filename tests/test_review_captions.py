"""以抽样 OCR 读数验证动画、字幕截断及检测覆盖率。"""

from fractions import Fraction
from types import SimpleNamespace

import pytest

from davinci_ai_cut.common.srt import Cue
from davinci_ai_cut.video_review import captions

FACE = [0.42, 0.15, 0.58, 0.38]


def observation(text=None, *, box=(0.25, 0.59, 0.75, 0.63), face=True, confidence=1):
    lines = [{"text": text, "box": box, "confidence": confidence}] if text else []
    return {"lines": lines, "faces": [FACE] if face else []}


def review(monkeypatch, texts, get_row, *, limit=120):
    def observe(meta, indices, *, filters=None):
        return {i: get_row(i, filters) for i in indices}

    monkeypatch.setattr(captions, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(captions.shutil, "which", lambda _: "/usr/bin/swift")
    monkeypatch.setattr(captions, "_observations", observe)
    meta = SimpleNamespace(duration=str(len(texts)), display_width=1080, display_height=1920)
    cues = [Cue(i + 1, Fraction(i), Fraction(i + 1), text) for i, text in enumerate(texts)]
    times = [Fraction(i, 100) for i in range(100 * len(texts))]
    return captions.caption_checks(meta, times, cues, limit)


def test_progressive_caption_completes_before_fade(monkeypatch):
    # 半程缺尾，后段完整，90% 时文字已消失。越出安全区与文字被截断分别判定。
    text = "欢迎大家来参加"

    def row(i, filters):
        assert filters is None
        if i == 90:
            return observation()
        return observation(text[:-1] if i <= 50 else text, box=(0.1, 0.55, 0.9, 0.61))

    checks, samples, issues = review(monkeypatch, [text], row)
    assert samples[0]["display_state"] == "progressive_reveal"
    assert samples[0]["time"] == "17/20"
    assert [item["kind"] for item in issues] == ["subtitle_outside_safe_area"]
    assert checks["subtitle_truncation"]["coverage_ratio"] == 1


@pytest.mark.parametrize("partial", ["欢迎大家来参", "迎大家来参加"])
def test_truncation_requires_repeated_same_missing_edge_in_late_frames(monkeypatch, partial):
    expected = "欢迎大家来参加"
    checks, samples, issues = review(monkeypatch, [expected], lambda *_: observation(partial))
    assert samples[0]["display_state"] == "persistent_missing_edge"
    assert [i["kind"] for i in issues] == ["subtitle_truncation_candidate"]
    assert issues[0]["evidence"]["observations"][-1]["matched_text"] == partial
    assert checks["subtitle_truncation"]["checked_cues"] == 1


def test_missing_text_in_one_frame_and_ocr_errors_are_not_truncation(monkeypatch):
    texts = ["欢迎大家来参加", "听说春天会下雨"]

    def row(i, filters):
        if i == 90:
            return observation(texts[0][:-1])
        if i >= 100:
            return observation("听说春大会下雨")
        return observation()

    checks, samples, issues = review(monkeypatch, texts, row)
    assert not issues
    assert all(s["display_state"] == "inconclusive" for s in samples)
    assert checks["subtitle_safe_area"]["checked_cues"] == 2
    assert checks["subtitle_truncation"]["unverified_count"] == 2


def test_independent_detection_and_same_frame_overlap_coverage(monkeypatch):
    texts = ["字幕文字", "识别失败", "检测失败", "时间错开"]

    def row(i, filters):
        if i < 100:
            return observation(texts[0])
        if i < 200:
            return {"faces": [FACE], "text_error": "failed"}
        if i < 300:
            return {"lines": observation(texts[2])["lines"], "face_error": "failed"}
        return observation(texts[3] if i == 350 else None, face=i != 350)

    checks, _, _ = review(monkeypatch, texts, row)
    assert checks["subtitle_detection"]["coverage_ratio"] == 0.75
    assert checks["subtitle_safe_area"]["coverage_ratio"] == 0.75
    assert checks["face_detection"]["coverage_ratio"] == 0.75
    assert checks["face_detection"]["unverified_cues"] == [
        {"cue_index": 3, "start": "2/1", "end": "3/1", "reason": "人脸检测请求失败。"}
    ]
    assert checks["face_overlap"]["coverage_ratio"] == 0.25
    assert [u["cue_index"] for u in checks["face_overlap"]["unverified_cues"]] == [2, 3, 4]


def test_limited_sampling_counts_skipped_cues(monkeypatch):
    checks, _, _ = review(
        monkeypatch, ["第一条", "第二条", "第三条"], lambda *_: observation("第二条"), limit=1
    )
    for check in checks.values():
        assert check["total_cues"] == 3 and check["checked_cues"] == 1
        assert [u["cue_index"] for u in check["unverified_cues"]] == [1, 3]


@pytest.mark.parametrize("mode", ["native", "high_contrast", "touch", "single", "near", "weak"])
def test_local_recheck_uses_exact_text_twice_and_maps_back_to_display(monkeypatch, mode):
    texts = ["第一条字幕", "第二条字幕", "第三条字幕"]

    def row(i, filters):
        if not filters:
            return observation(texts[i // 100] if i // 100 != 1 else None)
        assert filters.startswith("crop=iw:192:0:1036")
        if mode == "high_contrast" and "lut" not in filters:
            return observation()
        if mode == "single" and i != 175:
            return observation()
        line = texts[1] if mode != "near" else "第二条字"
        y1 = 1.0 if mode == "touch" else 0.9
        return observation(
            line, box=(0.2, 0.5, 0.8, y1), face=False, confidence=0.1 if mode == "weak" else 1
        )

    checks, samples, issues = review(monkeypatch, texts, row)
    data = samples[1]
    assert checks["face_detection"]["checked_cues"] == 3
    assert not issues
    if mode in {"native", "high_contrast"}:
        assert data["caption"]["region_retry"] == mode
        assert data["caption"]["boxes"][0][1] == pytest.approx((1036 + 96) / 1920)
        assert data["face_boxes"] == [FACE]
        assert checks["face_overlap"]["checked_cues"] == 3
    else:
        assert data["caption"] is None and data["display_state"] == "unlocalized"
        assert checks["face_overlap"]["unverified_count"] == 1
        assert checks["subtitle_safe_area"]["unverified_cues"][0]["cue_index"] == 2
