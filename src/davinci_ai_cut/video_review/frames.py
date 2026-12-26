"""按视频流实际 PTS 检查成片，不把静止候选解释为重影。"""

import re
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from davinci_ai_cut.common import ExternalToolError, InputMediaError, format_fraction
from davinci_ai_cut.common.srt import format_timestamp
from davinci_ai_cut.video_probe import VideoMetadata

from .temporal import blend_samples


@dataclass(frozen=True)
class ReviewConfig:
    min_border_ms: int = 400
    min_still_ms: int = 1000
    border_ratio: float = 0.02
    still_difference: float = 0.08
    max_vision_samples: int = 120

    def validate(self) -> None:
        if self.min_border_ms < 1 or self.min_still_ms < 1:
            raise InputMediaError("黑边与静止最短时长必须为正整数毫秒。")
        if not 0 < self.border_ratio < 0.5 or not 0 <= self.still_difference <= 255:
            raise InputMediaError("边宽比例须在 (0, 0.5)，静止平均差须在 [0, 255]。")
        if not 1 <= self.max_vision_samples <= 500:
            raise InputMediaError("Vision 最大抽样数须在 1 到 500 之间。")


def issue(
    kind: str, start: Fraction, end: Fraction, severity: str, evidence: dict, limitation: str
) -> dict:
    return {
        "kind": kind,
        "start": format_fraction(start),
        "end": format_fraction(end),
        "at": format_timestamp(start),
        "severity": severity,
        "evidence": evidence,
        "limitation": limitation,
    }


@dataclass(frozen=True)
class Frame:
    time: Fraction
    black_percent: int
    flat: bool
    borders: tuple[float, ...]
    change: float
    blend: dict | None = None


def _metadata(lines: Iterable[str]) -> Iterator[tuple[int, dict[str, str]]]:
    pts = None
    fields = {}
    for line in lines:
        if line.startswith("frame:"):
            if pts is not None:
                yield pts, fields
            match = re.search(r"\bpts:\s*(-?\d+)\b", line)
            if not match:
                raise ExternalToolError("FFmpeg 帧时间戳缺失。")
            pts = int(match[1])
            fields = {}
        elif line.startswith("lavfi."):
            name, _, value = line.strip().partition("=")
            fields[name.split(".")[-1]] = value
    if pts is not None:
        yield pts, fields


def _frame(time: Fraction, fields: dict, w: int, h: int, blend: dict | None) -> Frame:
    # 8-bit TV range。黑边以逐帧有效画面的四个原始边界估算，排除全黑或无法定位者。
    dark = int(fields["pblack"])
    flat = all(int(fields[c + "MAX"]) - int(fields[c + "MIN"]) <= 4 for c in "YUV")
    delta = max(float(fields[c + "DIF"]) for c in "YUV")
    x1, x2, y1, y2 = (int(fields[key]) for key in ("x1", "x2", "y1", "y2"))
    borders = ()
    if dark < 100 and not flat and x1 < x2 and y1 < y2:
        borders = (x1 / w, y1 / h, (w - 1 - x2) / w, (h - 1 - y2) / h)
    return Frame(time, dark, flat, borders, delta, blend)


def scan_frames(meta: VideoMetadata) -> tuple[list[Frame], dict]:
    """一次解码，以原生时基标记每帧。过滤器读数与极小灰度帧仅暂存于本地。"""
    stats = meta.pts_interval_stats
    tick = Fraction(stats.time_base if stats and stats.time_base else "1/1000000")
    scale = min(1, 320 / max(meta.display_width, meta.display_height))
    w, h = (max(2, round(x * scale / 2) * 2) for x in (meta.display_width, meta.display_height))
    factor = min(1, 80 / max(w, h))
    gw, gh = (max(2, round(x * factor)) for x in (w, h))
    filters = (
        f"settb={format_fraction(tick)},setpts=PTS-STARTPTS,"
        f"scale={w}:{h}:out_range=tv,format=yuv420p,signalstats,"
        "blackframe=amount=0:threshold=30,cropdetect=limit=30:round=2:reset=1:skip=0,"
        f"metadata=mode=print:file=-,scale={gw}:{gh},format=gray"
    )
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-i",
        meta.path,
        "-map",
        f"0:{meta.video_stream_index}",
        "-vf",
        filters,
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
    ]
    frames = []
    with TemporaryDirectory() as directory, TemporaryFile(mode="w+", encoding="utf-8") as readings:
        raw = Path(directory) / "small.gray"
        try:
            subprocess.run(
                [*command, raw], check=True, stdout=readings, stderr=subprocess.PIPE, timeout=600
            )
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode(errors="replace")[-500:]
            raise ExternalToolError(f"FFmpeg 解码成片失败：{detail}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ExternalToolError("FFmpeg 检查成片超时。") from exc
        readings.seek(0)
        with raw.open("rb") as gray:
            try:
                for (pts, fields), blend in zip(
                    _metadata(readings), blend_samples(gray, gw, gh), strict=True
                ):
                    time = tick * pts
                    if (frames and time <= frames[-1].time) or (not frames and time != 0):
                        raise ExternalToolError("成片帧时间戳异常，无法可靠定位问题。")
                    frames.append(_frame(time, fields, w, h, blend))
            except (KeyError, ValueError) as exc:
                raise ExternalToolError(f"FFmpeg 帧分析指标缺失或无效：{exc}") from exc
    if not frames or frames[-1].time >= Fraction(meta.duration):
        raise ExternalToolError("没有可检查的视频帧，或帧时间与视频时长不一致。")
    return frames, {
        "frame_count": len(frames),
        "width": w,
        "height": h,
        "blend_gray_size": [gw, gh],
        "time_base": format_fraction(tick),
        "method": "逐帧缩小至 8 位 YUV，时间相对第一帧。极窄黑边或局部运动可能漏检。",
    }


def _runs(flags: Iterable[bool]) -> Iterator[tuple[int, int]]:
    start = None
    count = 0
    for count, yes in enumerate(flags, 1):
        if yes and start is None:
            start = count - 1
        elif not yes and start is not None:
            yield start, count - 1
            start = None
    if start is not None:
        yield start, count


def _black_background(frame: Frame) -> bool:
    """至少七成暗底且有前景。稳定的上下或左右双侧黑边仍走逐边检查。"""
    return (
        not frame.flat
        and 70 <= frame.black_percent < 100
        and (not frame.borders or min(frame.borders) >= 0.05 or max(frame.borders) < 0.02)
    )


def _background_checks(
    frames: list[Frame], times: list[Fraction], config: ReviewConfig
) -> tuple[dict, list[dict]]:
    issues = []
    dark = [_black_background(f) for f in frames]
    for kind, flags in (
        ("black_frame", (f.black_percent == 100 for f in frames)),
        ("flat_frame", (f.flat and f.black_percent < 100 for f in frames)),
    ):
        for first, last in _runs(flags):
            evidence = {"frame_count": last - first}
            if kind == "black_frame":
                evidence["min_percent_y_below_30"] = 100
            else:
                evidence["max_channel_range"] = 4
            issues.append(
                issue(
                    kind,
                    times[first],
                    times[last],
                    "warning",
                    evidence,
                    "深色场景、淡出或有意的纯色转场也可能命中。",
                )
            )

    for first, last in _runs(dark):
        run = frames[first:last]
        enclosed = [f for f in run if f.borders and min(f.borders) >= 0.05]
        foreground_change = sum(f.change > config.still_difference for f in run[1:])
        transition = first > 0 and frames[first - 1].black_percent < 50 and run[0].change >= 12
        at_tail = last == len(frames)
        card = (
            at_tail
            and transition
            and times[last] - times[first] >= Fraction(config.min_border_ms, 1000)
            and len(enclosed) >= len(run) * 0.8
            and foreground_change >= 2
        )
        issues.append(
            issue(
                "end_card_candidate" if card else "dark_background",
                times[first],
                times[last],
                "info",
                {
                    "frame_count": len(run),
                    "at_tail": at_tail,
                    "transition_from_bright_scene": transition,
                    "enclosed_foreground_frames": len(enclosed),
                    "changing_frames": foreground_change,
                    "min_percent_y_below_30": min(f.black_percent for f in run),
                },
                "暗底且有前景。画面意图无法自动确认，请复核图卡、片尾或实际留边。",
            )
        )

    borders = {}
    for side, label in enumerate(("left", "top", "right", "bottom")):
        widths = [f.borders[side] if f.borders and not dark[i] else 0 for i, f in enumerate(frames)]
        for first, last in _runs(width >= config.border_ratio for width in widths):
            if times[last] - times[first] >= Fraction(config.min_border_ms, 1000):
                borders.setdefault((first, last), {})[label] = min(widths[first:last])
    for (first, last), sides in borders.items():
        issues.append(
            issue(
                "black_border",
                times[first],
                times[last],
                "warning",
                {"min_ratios": sides, "frame_count": last - first},
                "按持续暗边估算，深色背景与有意留边需人工区分。",
            )
        )

    visible = sum(bool(f.borders) and not dark[i] for i, f in enumerate(frames))
    return {
        "abnormal_frames": {
            "status": "analyzed",
            "frames": len(frames),
            "method": "全黑帧按缩略图全部 Y<30，纯色按 Y/U/V 各自极差均 ≤4。暗底有前景单独复核。",
            "dark_background_frames": sum(dark),
        },
        "black_border": {
            "status": "analyzed" if visible else "unverified",
            "frames": visible,
            "method": "逐边检测，排除全黑、纯色、暗底图形与边界不明帧。",
        },
    }, issues


def _motion_checks(
    frames: list[Frame], times: list[Fraction], config: ReviewConfig
) -> tuple[dict, list[dict]]:
    issues = []
    pairs = len(frames) - 1
    # 第 i 帧的差值比较 i-1 与 i。连续命中的 k 对包含 k+1 帧。
    similar = [f.change <= config.still_difference for f in frames[1:]]
    exact = sum(f.change == 0 for f in frames[1:])
    freeze_count = 0

    def moving(group: list[Frame]) -> bool:
        # 要求两侧都有多帧运动。单次跳切不足以证明中间发生卡顿。
        return sum(max(0.25, config.still_difference) < f.change < 25 for f in group) >= 2

    for first, last in _runs(similar):
        stop = last + 1
        held = times[stop] - times[first] >= Fraction(config.min_still_ms, 1000)
        prior = moving(frames[max(1, first - 3) : first + 1])
        later = moving(frames[stop : stop + 4])
        run = frames[first:stop]
        changes = [f.change for f in run[1:]]
        static = (
            first == 0 and stop == len(frames) or all(f.flat or _black_background(f) for f in run)
        )
        if not held:
            kind = "adjacent_duplicate" if max(changes) == 0 else "near_duplicate"
            classification = kind
        elif prior and later and not static:
            kind = classification = "freeze_candidate"
            freeze_count += 1
        else:
            kind = "still_candidate"
            classification = "static_scene" if static else "undetermined"
        issues.append(
            issue(
                kind,
                times[first],
                times[stop],
                "warning" if kind == "freeze_candidate" else "info",
                {
                    "classification": classification,
                    "frame_count": stop - first,
                    "identical_pairs": changes.count(0),
                    "max_mean_abs_channel_difference": max(changes),
                    "motion_before": prior,
                    "motion_after": later,
                },
                "比较缩略图，静止内容、定格与编码重复可能相同。运动中断只提示复核，不能证明冻结或重影。",
            )
        )

    tested = sum(f.blend is not None for f in frames)
    hits = 0
    for i, frame in enumerate(frames):
        if frame.blend:
            hits += 1
            issues.append(
                issue(
                    "ghosting_candidate",
                    times[i],
                    times[i + 1],
                    "warning",
                    {"frame_index": i, "neighbor_frames": [i - 1, i + 1], **frame.blend},
                    "移动区域接近前后帧等权叠加。转场、运动模糊也会命中，不能据此确认重影。",
                )
            )
    status = "analyzed" if pairs else "unverified"
    return {
        "duplicate_frames": {
            "status": status,
            "pairs": pairs,
            "identical_pairs": exact,
            "near_duplicate_pairs": sum(similar) - exact,
            "method": "缩小后相邻帧 Y/U/V 最大通道平均绝对差为零或不超过静止阈值，含长静止区间。",
        },
        "still_candidate": {
            "status": status,
            "pairs": pairs,
            "freeze_candidates": freeze_count,
            "method": "连续相似且达到时长门槛后，检查两侧持续运动，区分静态、疑似冻结与未确定。",
        },
        "temporal_blend": {
            "status": "analyzed" if tested else "unverified",
            "triplets": tested,
            "candidates": hits,
            "method": "反差足够、双向变化的局部区域内，至少 85% 像素接近前后帧亮度中点。",
        },
        "ghosting": {
            "status": "unverified",
            "reason": "只筛查三帧等权混合线索，无法排除持续双影、弱残像、复杂运动或其他混合比例。",
        },
    }, issues


def screen_checks(
    frames: list[Frame], duration: Fraction, config: ReviewConfig
) -> tuple[dict, list[dict]]:
    times = [f.time for f in frames] + [duration]
    background, rows = _background_checks(frames, times, config)
    motion, extra = _motion_checks(frames, times, config)
    return {**background, **motion}, rows + extra
