"""把镜头边界、音量与可验证的字幕位置证据分别汇总。"""

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import median

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.outputs import read_json
from davinci_ai_cut.common.time_math import format_fraction, parse_rational
from davinci_ai_cut.reference_analyze.signals import audio_envelope, detect_cuts
from davinci_ai_cut.reference_analyze.spatial import (
    GRID,
    LOOKAHEAD,
    PIXEL_DELTA,
    SIDE,
    classify_changes,
)
from davinci_ai_cut.video_probe import probe_video
from davinci_ai_cut.video_transcribe import snapshot_source_file, verify_source_snapshot_unchanged


@dataclass(frozen=True)
class ReferenceConfig:
    scene_threshold: float = 0.3
    min_cut_gap_ms: int = 40
    window_ms: int = 100

    def validate(self) -> None:
        if not 0 < self.scene_threshold <= 1:
            raise InputMediaError("场景阈值须大于 0 且不超过 1。")
        if self.min_cut_gap_ms < 0:
            raise InputMediaError("相邻切点的最小间距须非负。")
        if not 10 <= self.window_ms <= 10000:
            raise InputMediaError("音频窗口须在 10–10000 毫秒之间。")


def _rhythm(duration: Fraction, cuts: list[Fraction]) -> dict:
    boundaries = [Fraction(0), *cuts, duration]
    shots = []
    lengths = []
    for start, end in zip(boundaries[:-1], boundaries[1:], strict=True):
        lengths.append(end - start)
        shots.append(
            {
                "start": format_fraction(start),
                "end": format_fraction(end),
                "duration": format_fraction(end - start),
            }
        )
    windows = []
    start = Fraction(0)
    while start < duration:
        end = min(start + 10, duration)
        windows.append(
            {
                "start": format_fraction(start),
                "end": format_fraction(end),
                "cut_count": bisect_left(cuts, end) - bisect_left(cuts, start),
            }
        )
        start = end
    return {
        "cut_count": len(cuts),
        "shot_count": len(shots),
        "cuts_per_minute": round(60 * len(cuts) / float(duration), 4),
        "min_duration": format_fraction(min(lengths)),
        "max_duration": format_fraction(max(lengths)),
        "mean_duration": format_fraction(duration / len(lengths)),
        "median_duration": format_fraction(median(lengths)),
        "shots": shots,
        "windows_10s": windows,
    }


def _unit(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1


def _caption_positions(review: Path | None, source: dict) -> dict:
    if review is None:
        return {
            "status": "unavailable",
            "reason": "未提供同一视频的 video_review 字幕框证据，仅凭文字或时间无法定位字幕。",
        }
    data = read_json(review)
    identity = data.get("source")
    keys = (
        "source_file_sha256",
        "file_size_bytes",
        "video_stream_index",
        "display_width",
        "display_height",
    )
    if (
        data.get("schema_version") != "1.0"
        or not isinstance(identity, dict)
        or any(
            type(identity.get(k)) is not type(source[k]) or identity[k] != source[k] for k in keys
        )
    ):
        raise InputMediaError("成片检查报告版本错误，或素材指纹、显示尺寸与参考视频不一致。")
    samples = data.get("caption_samples")
    if not isinstance(samples, list):
        raise InputMediaError("成片检查报告缺少 caption_samples 数组。")
    matched = []
    for sample in samples:
        if not isinstance(sample, dict):
            raise InputMediaError("成片检查报告字幕采样记录无效。")
        caption = sample.get("caption")
        if caption is None:
            continue
        value = sample.get("time")
        time = parse_rational(value) if isinstance(value, str) else None
        if (
            time is None
            or not 0 <= time < Fraction(source["duration"])
            or type(sample.get("cue_index")) is not int
            or not isinstance(caption, dict)
            or not _unit(caption.get("similarity"))
            or not _unit(caption.get("min_ocr_confidence"))
        ):
            raise InputMediaError("成片检查报告字幕时间或识别证据无效。")
        if caption["similarity"] < 0.78 or caption["min_ocr_confidence"] < 0.3:
            continue
        boxes = caption.get("boxes")
        if not isinstance(boxes, list) or not boxes:
            raise InputMediaError("成片检查报告缺少匹配字幕框。")
        for box in boxes:
            if not isinstance(box, list) or len(box) != 4 or not all(map(_unit, box)):
                raise InputMediaError("字幕坐标必须为四个 0–1 范围内的数值。")
            if box[0] >= box[2] or box[1] >= box[3]:
                raise InputMediaError("字幕框宽度或高度无效。")
        top = min(box[1] for box in boxes)
        bottom = max(box[3] for box in boxes)
        matched.append(
            {
                "cue_index": sample["cue_index"],
                "time": format_fraction(time),
                "left": min(box[0] for box in boxes),
                "top": top,
                "right": max(box[2] for box in boxes),
                "bottom": bottom,
                "center_y": (top + bottom) / 2,
                "similarity": caption["similarity"],
                "min_ocr_confidence": caption["min_ocr_confidence"],
            }
        )
    if not matched:
        return {"status": "unavailable", "reason": "成片检查没有匹配到可信的字幕位置。"}
    return {
        "status": "sampled",
        "basis": "video_review 与字幕匹配的抽样 OCR 框，左上角原点，按显示宽高归一化。",
        "sample_count": len(samples),
        "matched_count": len(matched),
        "median_center_y": median(s["center_y"] for s in matched),
        "samples": matched,
    }


def analyze_reference(
    video: Path,
    config: ReferenceConfig = ReferenceConfig(),
    *,
    review_report: Path | None = None,
) -> dict:
    """不读取工程数据，也不用响度变化作为画面切点。"""
    config.validate()
    snapshot = snapshot_source_file(video)
    meta = probe_video(snapshot.path)
    source = {
        **meta.to_dict(),
        "source_file_sha256": snapshot.sha256,
        "file_size_bytes": snapshot.file_size_bytes,
    }
    positions = _caption_positions(review_report, source)
    frame_count, cuts = detect_cuts(
        meta, config.scene_threshold, Fraction(config.min_cut_gap_ms, 1000)
    )
    evidence = classify_changes(meta, [i for _, _, i in cuts], frame_count)
    events = []
    suspected = []
    for (time, score, i), detail in zip(cuts, evidence, strict=True):
        events.append({"time": format_fraction(time), "score": score, "frame_index": i, **detail})
        if detail["shot_change_status"] == "suspected":
            suspected.append(time)

    duration = Fraction(meta.duration)
    rhythm = _rhythm(duration, suspected)
    rhythm.update(
        {
            "basis": "cut_count、镜头时长和分窗 cut_count 只使用疑似换镜，无人工确认。",
            "visual_change_count": len(events),
            "visual_changes_per_minute": round(60 * len(events) / float(duration), 4),
            "suspected_shot_change_count": len(suspected),
            "suspected_shot_changes_per_minute": rhythm["cuts_per_minute"],
            "classification_counts": dict(Counter(e["classification"] for e in events)),
        }
    )
    visual_times = [t for t, _, _ in cuts]
    for w in rhythm["windows_10s"]:
        w["visual_change_count"] = bisect_left(visual_times, Fraction(w["end"])) - bisect_left(
            visual_times, Fraction(w["start"])
        )
    sound = audio_envelope(meta, config.window_ms)
    verify_source_snapshot_unchanged(snapshot, video)
    return {
        "schema_version": "1.0",
        "source": source,
        "scene_detection": {
            "method": "FFmpeg scene_score 筛选突变，按邻帧空间分布与持续性分类。",
            "spatial_method": {
                "gray_side": SIDE,
                "tiles_per_side": GRID,
                "pixel_delta": PIXEL_DELTA,
                "lookahead_frames": LOOKAHEAD,
                "basis": (
                    "灰度差达到 pixel_delta 视为变化。格内变化至少 40% 时计入 active_tiles，"
                    "active_box 为这些格的归一化外框 [左,上,右,下]。"
                    "局部密集且框外稳定提示叠加变化。全域持续变化排除近黑或近白主导后才提示疑似换镜。"
                ),
            },
            "threshold": config.scene_threshold,
            "min_cut_gap_ms": config.min_cut_gap_ms,
            "frame_count": frame_count,
            "cuts": events,
            "limitations": (
                "cuts 保留所有视觉变化候选。空间分布不能确认镜头切换或图层语义。"
                "运动、闪光和图卡可能误报，相似画面的跳剪和渐变可能漏检。"
            ),
        },
        "rhythm": rhythm,
        "loudness_envelope": sound,
        "subtitle_positions": positions,
    }
