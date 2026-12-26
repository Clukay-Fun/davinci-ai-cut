"""精确半开区间映射。只有删除边界取整，保留片段的尾端以源时长为限。"""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.time_math import format_fraction as fmt
from davinci_ai_cut.video_transcribe import validate_source_identity_fields


@dataclass(frozen=True)
class Point:
    status: str
    source_time: Fraction | None = None
    timeline_time: Fraction | None = None
    segment_index: int | None = None
    cut_index: int | None = None
    nearest_prev_end: Fraction | None = None
    nearest_next_start: Fraction | None = None


@dataclass(frozen=True)
class Segment:
    segment_index: int
    source_start: Fraction
    source_end: Fraction
    timeline_start: Fraction
    timeline_end: Fraction
    partial: bool = False

    def to_dict(self, fps: Fraction) -> dict:
        result = {"segment_index": self.segment_index}
        for key in ("source_start", "source_end", "timeline_start", "timeline_end"):
            value = getattr(self, key)
            result[key] = fmt(value)
            # 尾帧的帧号上界只表示帧计数，绝不反推媒体时长。
            result[f"{key}_frame"] = ceil(value * fps)
        return result


@dataclass(frozen=True)
class Cut:
    index: int
    start: Fraction
    end: Fraction
    first: int
    stop: int
    tail_guard: bool

    @property
    def applied(self) -> bool:
        return self.stop > self.first


@dataclass(frozen=True)
class TimelineMap:
    duration: Fraction
    fps: Fraction
    cuts: tuple[Cut, ...]
    kept_segments: tuple[Segment, ...]
    source: dict
    timeline_name: str

    @property
    def edited_duration(self) -> Fraction:
        return self.kept_segments[-1].timeline_end

    def map_source_time(self, t: Fraction) -> Point:
        if not 0 <= t < self.duration:
            return Point("out_of_bounds")
        for s in self.kept_segments:
            if s.source_start <= t < s.source_end:
                return Point("kept", t, s.timeline_start + t - s.source_start, s.segment_index)
        cut = next(c for c in self.cuts if c.first <= t * self.fps < c.stop)
        prev = [s.source_end for s in self.kept_segments if s.source_end <= t]
        following = next((s.source_start for s in self.kept_segments if s.source_start > t), None)
        return Point(
            "deleted",
            t,
            cut_index=cut.index,
            nearest_prev_end=prev[-1] if prev else None,
            nearest_next_start=following,
        )

    def map_timeline_time(self, t: Fraction) -> Point:
        if not 0 <= t <= self.edited_duration:
            return Point("out_of_bounds")
        for s in self.kept_segments:
            if t < s.timeline_end:
                return Point("kept", s.source_start + t - s.timeline_start, t, s.segment_index)
        last = self.kept_segments[-1]
        return Point("kept", last.source_end, t, last.segment_index)

    def map_source_range(self, start: Fraction, end: Fraction) -> tuple[Segment, ...]:
        return self._intersections(start, end, reverse=False)

    def map_timeline_range(self, start: Fraction, end: Fraction) -> tuple[Segment, ...]:
        return self._intersections(start, end, reverse=True)

    def deleted_ranges(self, start: Fraction, end: Fraction) -> list[tuple[Fraction, Fraction]]:
        return (
            [
                (max(start, c.first / self.fps), min(end, c.stop / self.fps))
                for c in self.cuts
                if c.applied and c.first < end * self.fps and start * self.fps < c.stop
            ]
            if end > start
            else []
        )

    def _intersections(
        self, start: Fraction, end: Fraction, *, reverse: bool
    ) -> tuple[Segment, ...]:
        parts = []
        for s in self.kept_segments:
            delta = s.timeline_start - s.source_start
            origin = delta if reverse else Fraction(0)
            a = max(s.source_start, start - origin)
            b = min(s.source_end, end - origin)
            if b > a:
                parts.append(
                    Segment(s.segment_index, a, b, a + delta, b + delta, b - a != end - start)
                )
        return tuple(parts)

    def to_dict(self) -> dict:
        applied, dropped = [], []
        removed = self.duration - self.edited_duration
        suggested = sum((c.end - c.start for c in self.cuts), Fraction(0))
        for c in self.cuts:
            if not c.applied:
                reason = "preserve_tail_frame" if c.tail_guard else "quantized_to_empty"
                dropped.append({"cut_index": c.index, "reason": reason})
                continue
            a, b = c.first / self.fps, c.stop / self.fps
            applied.append(
                {
                    "cut_index": c.index,
                    "source_start_frame": c.first,
                    "source_end_frame": c.stop,
                    "source_start": fmt(a),
                    "source_end": fmt(b),
                    "head_retained": fmt(a - c.start),
                    "tail_retained": fmt(c.end - b),
                    "tail_guard": c.tail_guard,
                }
            )
        frames = self.duration * self.fps
        tail = self.duration - floor(frames) / self.fps
        warnings = []
        if tail:
            warnings.append(f"保留精确尾段 {fmt(tail)} 秒，需在 Resolve 检查尾帧取整与尾音。")
        if any(c.tail_guard for c in self.cuts):
            warnings.append("末次删除缩短一帧，避免不足一帧的尾段成为独立剪辑。")
        if self.source.get("vfr_status") == "mild_jitter":
            warnings.append("轻微帧间隔抖动，按探测的时间线帧率和视频相对秒映射。")
        return {
            "schema_version": "1.0",
            "source": dict(self.source),
            "timeline": {
                "fcpxml_version": "1.10",
                "timeline_name": self.timeline_name,
                "fps": fmt(self.fps),
                "frame_duration": fmt(1 / self.fps),
                "source_frames_floor": floor(frames),
                "source_frames_ceil": ceil(frames),
                "timeline_end_frame": ceil(self.edited_duration * self.fps),
                "tail_handling": "exact_partial_frame" if tail else "whole_frames",
                "tail_remainder_duration": fmt(tail),
                "original_duration": fmt(self.duration),
                "edited_duration": fmt(self.edited_duration),
                "total_removed_duration": fmt(removed),
                "quantization_delta_total": fmt(suggested - removed),
            },
            "original_suggested_cuts": [
                {"video_start_time": fmt(c.start), "video_end_time": fmt(c.end)} for c in self.cuts
            ],
            "applied_cuts": applied,
            "dropped_cuts": dropped,
            "kept_segments": [s.to_dict(self.fps) for s in self.kept_segments],
            "srt_remap": None,
            "warnings": warnings,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "TimelineMap":
        """从原始裁切重建，复核每个派生边界，拒绝手改或不连续的映射。"""
        try:
            source, timeline = payload["source"], payload["timeline"]
            if validate_source_identity_fields(source):
                raise ValueError("缺少有效素材身份")
            if source.get("vfr_status") not in (None, "cfr", "mild_jitter"):
                raise ValueError("帧率不可靠")
            result = build_timeline_map(
                Fraction(source["video_duration"]),
                Fraction(timeline["fps"]),
                [
                    (Fraction(c["video_start_time"]), Fraction(c["video_end_time"]))
                    for c in payload["original_suggested_cuts"]
                ],
                source=source,
                timeline_name=timeline["timeline_name"],
            )
            for key, expected in result.to_dict().items():
                if key not in ("srt_remap", "warnings") and payload[key] != expected:
                    raise ValueError(f"{key} 与重算结果不一致")
            return result
        except (TypeError, KeyError, ValueError, ZeroDivisionError, OverflowError) as exc:
            raise InputMediaError(f"时间映射文件无效（{exc}）") from exc


def build_timeline_map(
    duration: Fraction,
    fps: Fraction,
    cuts: list[tuple[Fraction, Fraction]],
    *,
    source: dict | None = None,
    timeline_name: str = "davinci-ai-cut",
) -> TimelineMap:
    """先向内量化删除区间，再严格求补集，保留任意短片段。"""
    if not (duration > 0 and fps > 0 and isinstance(timeline_name, str) and timeline_name.strip()):
        raise InputMediaError("时长、帧率必须为正，时间线名称不能为空")
    duration, fps = Fraction(duration), Fraction(fps)
    segments, records = [], []
    cursor = offset = previous_end = Fraction(0)

    def keep_until(stop: Fraction) -> None:
        nonlocal offset
        if stop > cursor:
            next_offset = offset + stop - cursor
            segments.append(Segment(len(segments), cursor, stop, offset, next_offset))
            offset = next_offset

    for i, (start, end) in enumerate(cuts):
        if not previous_end <= start < end <= duration:
            raise InputMediaError(f"裁切区间 {i} 越界、逆序或重叠")
        previous_end = end
        first, stop = ceil(start * fps), floor(end * fps)
        # 最后不足一帧的片段可能被 NLE 取整为零。只缩短删除，给尾段留一帧。
        guard = first < stop and stop < duration * fps < stop + 1
        cut = Cut(i, Fraction(start), Fraction(end), first, stop - int(guard), guard)
        records.append(cut)
        if cut.applied:
            keep_until(cut.first / fps)
            cursor = cut.stop / fps
    keep_until(duration)
    if not segments:
        raise InputMediaError("裁切后没有可保留的画面")
    info = dict(source or {}, video_duration=fmt(duration))
    return TimelineMap(duration, fps, tuple(records), tuple(segments), info, timeline_name)
