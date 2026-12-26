"""按视频流实际 PTS 检查成片，不把静止候选解释为重影。"""

import re
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from tempfile import TemporaryFile

from davinci_ai_cut.common import ExternalToolError, InputMediaError, format_fraction
from davinci_ai_cut.common.srt import format_timestamp
from davinci_ai_cut.video_probe import VideoMetadata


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


def _frame(time: Fraction, fields: dict, w: int, h: int) -> Frame:
    # 8-bit TV range。黑边以逐帧有效画面的四个原始边界估算，排除全黑或无法定位者。
    dark = int(fields["pblack"])
    flat = all(int(fields[c + "MAX"]) - int(fields[c + "MIN"]) <= 4 for c in "YUV")
    delta = max(float(fields[c + "DIF"]) for c in "YUV")
    x1, x2, y1, y2 = (int(fields[key]) for key in ("x1", "x2", "y1", "y2"))
    borders = ()
    if dark < 98 and not flat and x1 < x2 and y1 < y2:
        borders = (x1 / w, y1 / h, (w - 1 - x2) / w, (h - 1 - y2) / h)
    return Frame(time, dark, flat, borders, delta)


def scan_frames(meta: VideoMetadata) -> tuple[list[Frame], dict]:
    """完整解码选中流，以原生时基标记每帧。仅暂存过滤器读数。"""
    stats = meta.pts_interval_stats
    tick = Fraction(stats.time_base if stats and stats.time_base else "1/1000000")
    scale = min(1, 320 / max(meta.display_width, meta.display_height))
    w, h = (max(2, round(x * scale / 2) * 2) for x in (meta.display_width, meta.display_height))
    filters = (
        f"settb={format_fraction(tick)},setpts=PTS-STARTPTS,"
        f"scale={w}:{h}:out_range=tv,format=yuv420p,signalstats,"
        "blackframe=amount=0:threshold=30,cropdetect=limit=30:round=2:reset=1:skip=0,"
        "metadata=mode=print:file=-"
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
        "-f",
        "null",
        "-",
    ]
    frames = []
    with TemporaryFile(mode="w+", encoding="utf-8") as readings:
        try:
            subprocess.run(
                command, check=True, stdout=readings, stderr=subprocess.PIPE, timeout=600
            )
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode(errors="replace")[-500:]
            raise ExternalToolError(f"FFmpeg 解码成片失败：{detail}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ExternalToolError("FFmpeg 检查成片超时。") from exc
        readings.seek(0)
        for pts, fields in _metadata(readings):
            time = tick * pts
            if (frames and time <= frames[-1].time) or (not frames and time != 0):
                raise ExternalToolError("成片帧时间戳异常，无法可靠定位问题。")
            try:
                frames.append(_frame(time, fields, w, h))
            except (KeyError, ValueError) as exc:
                raise ExternalToolError(f"FFmpeg 帧分析指标缺失或无效：{exc}") from exc
    if not frames or frames[-1].time >= Fraction(meta.duration):
        raise ExternalToolError("没有可检查的视频帧，或帧时间与视频时长不一致。")
    return frames, {
        "frame_count": len(frames),
        "width": w,
        "height": h,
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


def screen_checks(
    frames: list[Frame], duration: Fraction, config: ReviewConfig
) -> tuple[dict, list[dict]]:
    times = [f.time for f in frames] + [duration]
    issues = []
    for kind, flags in (
        ("black_frame", (f.black_percent >= 98 for f in frames)),
        ("flat_frame", (f.flat and f.black_percent < 98 for f in frames)),
    ):
        for first, last in _runs(flags):
            evidence = {"frame_count": last - first}
            if kind == "black_frame":
                evidence["min_percent_y_below_30"] = min(
                    f.black_percent for f in frames[first:last]
                )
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

    borders = {}
    for side, label in enumerate(("left", "top", "right", "bottom")):
        widths = [f.borders[side] if f.borders else 0 for f in frames]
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

    # 第 i 帧的差值比较 i-1 与 i，首帧没有可比较的前帧。
    for first, last in _runs(f.change <= config.still_difference for f in frames[1:]):
        if times[last + 1] - times[first] >= Fraction(config.min_still_ms, 1000):
            issues.append(
                issue(
                    "still_candidate",
                    times[first],
                    times[last + 1],
                    "info",
                    {
                        "frame_count": last + 1 - first,
                        "max_mean_abs_channel_difference": max(
                            f.change for f in frames[first + 1 : last + 1]
                        ),
                    },
                    "相邻帧差异小。片头、定格和图卡等也会命中，需人工确认是否卡帧。",
                )
            )

    visible = sum(bool(f.borders) for f in frames)
    return {
        "abnormal_frames": {
            "status": "analyzed",
            "frames": len(frames),
            "method": "至少 98% 像素 Y<30，或 Y/U/V 各自极差均 ≤4。",
        },
        "black_border": {
            "status": "analyzed" if visible else "unverified",
            "frames": visible,
            "method": "逐边检测，排除全黑、纯色与边界不明帧。",
        },
        "still_candidate": {
            "status": "analyzed" if len(frames) > 1 else "unverified",
            "pairs": len(frames) - 1,
            "method": "相邻帧各通道平均绝对差的最大值。",
        },
        "ghosting": {"status": "unverified", "reason": "静止检测无法证明存在或排除叠影。"},
    }, issues
