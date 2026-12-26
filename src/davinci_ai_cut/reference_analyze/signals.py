"""FFmpeg 的逐帧画面变化与独立音量包络。只读主视频流和主音频流。"""

import math
import re
import subprocess
from collections.abc import Iterator
from fractions import Fraction

from davinci_ai_cut.common.errors import ExternalToolError, InputMediaError
from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.video_probe import VideoMetadata


def _metadata(video: str, stream: int, flag: str, filters: str) -> Iterator[tuple[int, dict]]:
    """只解析整型 PTS，避免用 FFmpeg 已经舍入的 pts_time 推算切点。"""
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        video,
        "-map",
        f"0:{stream}",
        flag,
        filters,
        "-f",
        "null",
        "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, check=True, timeout=600)
    except subprocess.CalledProcessError as exc:
        raise ExternalToolError(
            f"参考视频流 {stream} 分析失败：{exc.stderr.decode(errors='replace')[-1000:]}"
        ) from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExternalToolError(f"FFmpeg 无法执行参考视频分析：{exc}") from exc

    pts = None
    values = {}
    index = 0
    for line in result.stdout.decode().splitlines():
        if match := re.match(r"frame:\s*(\d+)\s+pts:\s*(-?\d+)\s+", line):
            if pts is not None:
                yield pts, values
            if int(match[1]) != index:
                raise ExternalToolError("FFmpeg 的帧元数据不连续。")
            pts = int(match[2])
            values = {}
            index += 1
        elif pts is not None and "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
        else:
            raise ExternalToolError(f"FFmpeg 输出的帧元数据无法解析：{line[:120]}")
    if pts is None:
        raise ExternalToolError(f"媒体流 {stream} 没有可用的分析帧。")
    yield pts, values


def detect_cuts(
    meta: VideoMetadata, threshold: float, min_gap: Fraction
) -> tuple[int, list[tuple[Fraction, float, int]]]:
    """按原始显示顺序扫描，在相距不足 min_gap 的切点中保留分数更高者。"""
    stats = meta.pts_interval_stats
    if not stats or not stats.time_base:
        raise InputMediaError("主视频流缺少可靠时间基准，无法确定镜头位置。")
    tick = Fraction(stats.time_base)
    filters = (
        f"setpts=PTS-STARTPTS,settb=expr={format_fraction(tick)},"
        "select='gte(scene,0)',metadata=print:key=lavfi.scene_score:file=-"
    )
    cuts: list[tuple[Fraction, float, int]] = []
    previous = -1
    count = 0
    for pts, fields in _metadata(meta.path, meta.video_stream_index, "-vf", filters):
        try:
            score = float(fields["lavfi.scene_score"])
        except (KeyError, ValueError) as exc:
            raise ExternalToolError("FFmpeg 缺少场景变化分数。") from exc
        if not 0 <= score <= 1 or pts <= previous:
            raise ExternalToolError("场景分数无效或视频显示时间不递增。")
        count += 1
        previous = pts
        if pts == 0 or score <= threshold:
            continue
        time = pts * tick
        if time >= Fraction(meta.duration):
            raise InputMediaError("场景切点超过探测到的视频时长。")
        if cuts and time - cuts[-1][0] < min_gap:
            if score > cuts[-1][1]:
                cuts[-1] = (time, score, count - 1)
        else:
            cuts.append((time, score, count - 1))
    return count, cuts


def audio_envelope(meta: VideoMetadata, window_ms: int) -> dict:
    """分窗测量各声道的整体 RMS dBFS。保留不满一个窗口的末尾采样。"""
    if meta.audio_stream_index is None:
        return {"status": "unavailable", "reason": "视频没有音轨。"}
    rate = meta.audio_sample_rate
    if not rate:
        return {"status": "unavailable", "reason": "音频采样率未知。"}
    offset = None
    if meta.audio_start_time is not None and meta.video_start_time is not None:
        offset = Fraction(meta.audio_start_time) - Fraction(meta.video_start_time)
    size = max(1, round(Fraction(rate * window_ms, 1000)))
    filters = (
        f"aformat=sample_fmts=fltp,asetnsamples=n={size}:p=0,asettb=1/{rate},"
        "asetpts=PTS-STARTPTS,astats=metadata=1:reset=1:measure_perchannel=none:"
        "measure_overall=RMS_level+Number_of_samples,ametadata=print:file=-"
    )
    windows = []
    previous_end = 0
    discontinuities = 0
    decoded = gaps = overlaps = max_offset = 0
    levels = []
    steps = []
    for pts, fields in _metadata(meta.path, meta.audio_stream_index, "-af", filters):
        try:
            level = float(fields["lavfi.astats.Overall.RMS_level"])
            samples = Fraction(fields["lavfi.astats.Overall.Number_of_samples"])
        except (KeyError, ValueError, ZeroDivisionError) as exc:
            raise ExternalToolError("FFmpeg 的 RMS 包络数据缺失或格式错误。") from exc
        if (
            not 0 < samples <= size
            or samples.denominator != 1
            or (not math.isfinite(level) and level != -math.inf)
        ):
            raise ExternalToolError("FFmpeg 的音频窗口大小或 RMS 无效。")
        delta = pts - previous_end
        if delta:
            discontinuities += 1
            gaps += max(delta, 0)
            overlaps += max(-delta, 0)
        max_offset = max(max_offset, abs(pts - decoded))
        if math.isfinite(level):
            levels.append(level)
            if windows and windows[-1]["rms_dbfs"] is not None:
                steps.append(level - windows[-1]["rms_dbfs"])
        previous_end = pts + int(samples)
        start = Fraction(pts, rate)
        windows.append(
            {
                "audio_start": format_fraction(start),
                "video_start": format_fraction(start + offset) if offset is not None else None,
                "sample_count": int(samples),
                "decoded_start_sample": decoded,
                "pts_delta_samples": delta,
                "rms_dbfs": None if level == -math.inf else level,
                "digital_silence": level == -math.inf,
            }
        )
        decoded += int(samples)
    return {
        "status": "measured",
        "method": "FFmpeg astats 全声道 RMS dBFS，数字静音以 null 表示。未作 LUFS 加权。",
        "sample_rate": rate,
        "window_samples": size,
        "requested_window_ms": window_ms,
        "video_offset": format_fraction(offset) if offset is not None else None,
        "window_pts_discontinuities": discontinuities,
        "coverage": {
            "window_count": len(windows),
            "decoded_samples_per_channel": decoded,
            "decoded_duration": format_fraction(Fraction(decoded, rate)),
            "last_window_samples": windows[-1]["sample_count"],
            "pts_gap_samples": gaps,
            "pts_overlap_samples": overlaps,
            "max_abs_pts_offset_samples": max_offset,
        },
        "level_summary": {
            "digital_silence_windows": len(windows) - len(levels),
            "min_rms_dbfs": min(levels, default=None),
            "max_rms_dbfs": max(levels, default=None),
            "range_db": round(max(levels) - min(levels), 6) if levels else None,
            "largest_adjacent_change_db": round(max(map(abs, steps)), 6) if steps else None,
            "basis": "仅统计非数字静音窗，变化量只比较直接相邻的两个有限读数。",
        },
        "timing_note": (
            "audio_start 与 video_start 依据窗口 PTS 和流起点，起点未知时视频坐标留空。"
            "decoded_start_sample 是逐窗累加的解码样本坐标。PTS 间隙或重叠不等于样本遗漏或重复。"
        ),
        "windows": windows,
    }
