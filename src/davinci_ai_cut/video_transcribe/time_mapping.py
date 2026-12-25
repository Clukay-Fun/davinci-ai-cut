"""
描述: 音频流逐包 PTS 连续性检测、edit list 线索核查与线性时间映射模块。
主要功能:
    - 通过 ffprobe 扫描选中音频流全部包的 pts、duration 与 packet_side_data（不解码）。
    - 使用 Fraction 检测正向空洞、负向重叠、PTS 倒退、缺失、无效 time_base、空扫描、
      累计净偏移以及中途最大绝对偏移漂移（防正负抵消）。
    - 按编码格式与采样率/time_base 单位换算严格校验 Skip Samples priming 一致性，
      不将 AAC 专用规则套用到所有编码格式，不武断归因尾部时长差。
    - 保守识别疑似复杂多段 edit list / 空编辑段并标为不可映射。
    - 在不可映射时保持 video_offset=None 与 video_relative_time=None。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from davinci_ai_cut.common.errors import ExternalToolError
from davinci_ai_cut.common.time_math import (
    format_fraction,
    parse_positive_rational,
    parse_rational,
)
from davinci_ai_cut.video_transcribe.models import (
    TimeMapping,
    TranscribeConfig,
    format_optional_fraction,
    ms_to_fraction,
)

# region 常量与辅助函数

MAP_FORMULA = "video_relative_time = wav_relative_time + extracted_audio_origin - video_start_time"
# 已知存在 encoder priming / Skip Samples side data 语义的编码格式
PRIMING_CODECS: frozenset[str] = frozenset({"aac", "opus", "mp3", "vorbis", "mp2", "ac3", "eac3"})
ISOBMFF_SUFFIXES: frozenset[str] = frozenset({".mp4", ".mov", ".m4v", ".m4a", ".3gp", ".3g2"})
MAX_EVENT_RECORDS = 20

_ELST_PATTERN = re.compile(
    r"Processing st:\s*(\d+),\s*edit list\s*(\d+)\s*-\s*media time:\s*(-?\d+),\s*duration:\s*(\d+)"
)


def _run_ffprobe_json(args: list[str], timeout: float) -> dict[str, Any]:
    """
    执行 ffprobe 并解析 JSON 输出。

    参数:
        - args: 命令行参数列表。
        - timeout: 超时秒数。

    功能:
        - 检查 ffprobe 可用性，失败或非法 JSON 时抛出 ExternalToolError。
    """
    if shutil.which("ffprobe") is None:
        raise ExternalToolError("未在 PATH 中找到 ffprobe，请先安装 FFmpeg。")

    cmd = ["ffprobe", "-v", "error", "-print_format", "json", *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ExternalToolError(f"ffprobe 扫描音频流超时（>{timeout} 秒）。") from exc
    except OSError as exc:
        raise ExternalToolError(f"调用 ffprobe 失败：{exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"退出码 {proc.returncode}"
        raise ExternalToolError(f"ffprobe 扫描音频流失败：{detail}")

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ExternalToolError(f"ffprobe 输出不是合法 JSON：{exc}") from exc

    if not isinstance(payload, dict):
        raise ExternalToolError("ffprobe 输出的 JSON 根节点不是对象。")
    return payload


def _parse_int_strict(raw: Any) -> int | None:
    """
    解析严格整数（显式排除 bool，兼容整数字符串）。

    参数:
        - raw: 原始字段值。

    功能:
        - 非整数或 bool 返回 None。
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


def _extract_stream_start_fraction(stream: dict[str, Any]) -> Fraction | None:
    """
    从流字典提取精确起始时间（Fraction 秒，允许 0 或负值）。

    参数:
        - stream: ffprobe 返回的音频流字典。

    功能:
        - 优先使用整型 start_pts * time_base；缺失时回退 start_time；均缺失返回 None。
    """
    tb = parse_positive_rational(stream.get("time_base"))
    sp = _parse_int_strict(stream.get("start_pts"))
    if tb is not None and sp is not None:
        return Fraction(sp, 1) * tb
    return parse_rational(stream.get("start_time"))


def _extract_stream_duration_fraction(stream: dict[str, Any]) -> Fraction | None:
    """
    从流字典提取精确音频时长（Fraction 秒）。

    参数:
        - stream: ffprobe 返回的音频流字典。

    功能:
        - 优先使用 duration_ts * time_base；缺失时回退 duration。
    """
    tb = parse_positive_rational(stream.get("time_base"))
    dur_ts = _parse_int_strict(stream.get("duration_ts"))
    if tb is not None and dur_ts is not None and dur_ts > 0:
        return Fraction(dur_ts, 1) * tb
    return parse_positive_rational(stream.get("duration"))


# endregion

# region 音频流扫描与 edit list 检查


def probe_audio_stream_detail(
    input_path: str | Path,
    audio_stream_index: int,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """
    读取指定全局音频流索引的完整流头信息。

    参数:
        - input_path: 输入视频路径。
        - audio_stream_index: 全局音频流索引。
        - timeout: 超时秒数。

    功能:
        - 返回 codec_name、time_base、start_pts、start_time、duration_ts、sample_rate 等字段。
    """
    payload = _run_ffprobe_json(
        [
            "-select_streams",
            str(audio_stream_index),
            "-show_streams",
            str(Path(input_path).expanduser().resolve()),
        ],
        timeout=timeout,
    )
    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise ExternalToolError(f"未找到全局索引为 {audio_stream_index} 的音频流元数据。")
    return streams[0]


def scan_audio_packets(
    input_path: str | Path,
    audio_stream_index: int,
    timeout: float = 60.0,
) -> list[dict[str, Any]]:
    """
    不解码扫描指定音频流的全部数据包 pts、duration 与 packet_side_data。

    参数:
        - input_path: 输入视频路径。
        - audio_stream_index: 全局音频流索引。
        - timeout: 超时秒数。

    功能:
        - 返回 ffprobe packets 列表；结构异常时抛出 ExternalToolError。
    """
    payload = _run_ffprobe_json(
        [
            "-select_streams",
            str(audio_stream_index),
            "-show_entries",
            "packet=pts,duration:packet_side_data",
            str(Path(input_path).expanduser().resolve()),
        ],
        timeout=timeout,
    )
    packets = payload.get("packets")
    if not isinstance(packets, list):
        raise ExternalToolError("ffprobe 音频包扫描输出缺少 packets 列表。")
    return packets


def inspect_edit_list_risk(
    input_path: str | Path,
    audio_stream_index: int,
    timeout: float = 60.0,
) -> tuple[str, bool, str | None]:
    """
    检查 ISO BMFF（MP4/MOV）容器目标音频流的 edit list（elst）是否存在复杂不支持形态。

    参数:
        - input_path: 输入视频路径。
        - audio_stream_index: 全局音频流索引。
        - timeout: 超时秒数。

    功能:
        - 非 ISOBMFF 后缀返回 ("not_applicable", True, None)。
        - 解析 ffprobe -v trace 中目标音频流的 elst 条目：
          - 若发现多段 edit list（条目数 > 1）或 media_time == -1 空编辑段，
            标记 unsupported=False 并返回说明。
          - 若 trace 执行失败或超时，保守标记无法确认（"trace_failed", False, 原因）。
          - 注意：部分非标容器或不同 FFmpeg 版本 trace 格式可能变化，已记录为已知限制。
    """
    path = Path(input_path).expanduser().resolve()
    if path.suffix.lower() not in ISOBMFF_SUFFIXES:
        return "not_applicable", True, None
    if shutil.which("ffprobe") is None:
        return "trace_unavailable", False, "未找到 ffprobe，无法检查 edit list。"

    cmd = ["ffprobe", "-v", "trace", "-i", str(path)]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return "trace_failed", False, f"检查 edit list 失败：{exc}"

    # 即使某些非标流返回非零，也优先看 trace 是否产出有效解析
    if proc.returncode != 0 and not proc.stderr:
        return "trace_failed", False, f"ffprobe trace 异常退出（{proc.returncode}）。"

    entries: list[tuple[int, int, int]] = []
    for line in proc.stderr.splitlines():
        match = _ELST_PATTERN.search(line)
        if not match:
            continue
        st_idx = int(match.group(1))
        if st_idx != audio_stream_index:
            continue
        edit_idx = int(match.group(2))
        media_time = int(match.group(3))
        duration = int(match.group(4))
        entries.append((edit_idx, media_time, duration))

    if not entries:
        return "no_elst_detected", True, None
    if len(entries) > 1:
        return (
            "multi_segment_elst",
            False,
            f"检测到音频流包含 {len(entries)} 段 edit list（多段编辑表暂不支持线性映射）。",
        )
    _edit_idx, media_time, _duration = entries[0]
    if media_time == -1:
        return (
            "empty_edit_elst",
            False,
            "检测到音频流包含 media_time=-1 的空编辑段（暂不支持线性映射）。",
        )
    if media_time < 0:
        return (
            "negative_media_time_elst",
            False,
            f"检测到音频流包含非预期负 media_time={media_time}（暂不支持线性映射）。",
        )
    return f"single_elst_media_time_{media_time}", True, None


# endregion

# region 纯函数连续性判定与坐标映射


def _extract_first_skip_samples(first_packet: dict[str, Any] | None) -> int | None:
    """
    从首个音频包 side_data_list 中提取 Skip Samples 数值。

    参数:
        - first_packet: 首个音频包字典。

    功能:
        - 仅读取 side_data_type == "Skip Samples" 且为非负整数的 skip_samples。
    """
    if not isinstance(first_packet, dict):
        return None
    side_data_list = first_packet.get("side_data_list")
    if not isinstance(side_data_list, list):
        return None
    for item in side_data_list:
        if not isinstance(item, dict):
            continue
        if item.get("side_data_type") == "Skip Samples":
            val = _parse_int_strict(item.get("skip_samples"))
            if val is not None and val >= 0:
                return val
    return None


def evaluate_time_mapping(
    *,
    video_start_time: Fraction | None,
    audio_stream: dict[str, Any],
    packets: list[dict[str, Any]],
    wav_duration: Fraction,
    config: TranscribeConfig,
    edit_list_result: tuple[str, bool, str | None] = ("not_checked", True, None),
    scan_complete: bool = True,
) -> tuple[TimeMapping, Fraction | None, Fraction | None, str | None]:
    """
    评估音频 PTS 连续性、priming 一致性与线性时间映射可靠性（纯函数，约束 C05）。

    参数:
        - video_start_time: 主视频流起始时间（精确 Fraction）；缺失为 None。
        - audio_stream: 主音频流元数据字典。
        - packets: 音频包列表。
        - wav_duration: 提取后的 WAV 精确时长（Fraction）。
        - config: 转录配置阈值。
        - edit_list_result: (status_label, supported, reason) 三元组。
        - scan_complete: 扫描是否完整无报错。

    功能:
        - 使用 Fraction 检测单次空洞/重叠、PTS 倒退、缺失、无效 time_base、空扫描、
          累计净偏移与中途最大绝对累计偏移（防止正负抵消）。
        - 严格在确认 time_base 与 sample_rate 单位一致且编码属于 priming 格式时，
          才核验首包 Skip Samples 与流 start_pts 闭合性。
        - 返回 (TimeMapping, extracted_audio_origin, tail_duration_diff, tail_diff_note)。
    """
    gap_thresh = ms_to_fraction(config.pts_gap_threshold_ms)
    drift_thresh = ms_to_fraction(config.pts_drift_threshold_ms)
    edit_status, edit_ok, edit_reason = edit_list_result

    codec_name = str(audio_stream.get("codec_name") or "").strip().lower()
    time_base = parse_positive_rational(audio_stream.get("time_base"))
    audio_sample_rate = _parse_int_strict(audio_stream.get("sample_rate"))
    stream_start_pts = _parse_int_strict(audio_stream.get("start_pts"))
    audio_start_time = _extract_stream_start_fraction(audio_stream)
    stream_duration = _extract_stream_duration_fraction(audio_stream)

    tail_diff: Fraction | None = (
        wav_duration - stream_duration if stream_duration is not None else None
    )
    tail_note: str | None = None
    if tail_diff is not None and tail_diff != 0:
        tail_note = (
            f"提取 WAV 时长与源音轨声明时长差 {format_fraction(tail_diff)} 秒"
            "（可能涉及编码末帧填充、重采样取整或容器声明偏差；不凭差值小于一帧武断归因）。"
        )

    def _make_unmapped(
        status: Any,
        reason: str,
        *,
        packet_count: int = len(packets),
        missing_pts_count: int = 0,
        missing_duration_count: int = 0,
        regression_count: int = 0,
        max_pos_gap: Fraction | None = None,
        max_neg_overlap: Fraction | None = None,
        max_abs_drift: Fraction | None = None,
        final_drift: Fraction | None = None,
        skip_samples: int | None = None,
        priming_ok: bool | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> tuple[TimeMapping, Fraction | None, Fraction | None, str | None]:
        return (
            TimeMapping(
                mappable=False,
                status=status,
                formula=MAP_FORMULA,
                video_offset=None,
                discontinuity_threshold=format_fraction(gap_thresh),
                drift_threshold=format_fraction(drift_thresh),
                max_missing_pts_ratio=config.max_missing_audio_pts_ratio,
                packet_count=packet_count,
                missing_pts_count=missing_pts_count,
                missing_duration_count=missing_duration_count,
                regression_count=regression_count,
                max_positive_gap=format_optional_fraction(max_pos_gap),
                max_negative_overlap=format_optional_fraction(max_neg_overlap),
                max_abs_cumulative_drift=format_optional_fraction(max_abs_drift),
                final_net_drift=format_optional_fraction(final_drift),
                priming_skip_samples=skip_samples,
                priming_consistent_with_start_pts=priming_ok,
                edit_list_status=edit_status,
                scan_complete=scan_complete,
                discontinuity_events=(events or [])[:MAX_EVENT_RECORDS],
                reason=reason,
            ),
            None,
            tail_diff,
            tail_note,
        )

    if not scan_complete:
        return _make_unmapped("unmapped_unknown", "音频包扫描未完整完成，无法确认时间映射可靠性。")
    if not edit_ok:
        return _make_unmapped(
            "unmapped_edit_list_unsupported",
            edit_reason or f"音频流 edit list 状态不支持线性映射（{edit_status}）。",
        )
    if video_start_time is None:
        return _make_unmapped(
            "unmapped_missing_start_time",
            "主视频流起始时间缺失，严禁擅自假定为零。",
        )
    if audio_start_time is None:
        return _make_unmapped(
            "unmapped_missing_start_time",
            "主音频流起始时间缺失，严禁擅自假定为零。",
        )
    if time_base is None:
        return _make_unmapped(
            "unmapped_unknown",
            "音频流缺少有效的正数 time_base，无法精确验证 PTS 连续性。",
        )
    if not packets:
        return _make_unmapped(
            "unmapped_audio_pts_missing",
            "音频包扫描结果为空，无法验证 PTS 连续性。",
            packet_count=0,
        )

    # priming 校验：仅对已知具备 priming 语义的编码格式，且先换算至 time_base 单位后再比较
    first_pkt = packets[0] if isinstance(packets[0], dict) else None
    skip_samples = _extract_first_skip_samples(first_pkt)
    priming_ok: bool | None = None
    first_pts_int = _parse_int_strict(first_pkt.get("pts")) if first_pkt is not None else None
    if codec_name in PRIMING_CODECS and skip_samples is not None:
        if audio_sample_rate is None or audio_sample_rate <= 0:
            return _make_unmapped(
                "unmapped_unknown",
                "存在 Skip Samples 但缺少有效音频采样率，无法确认时间单位一致性。",
                skip_samples=skip_samples,
            )
        if first_pts_int is None or stream_start_pts is None:
            return _make_unmapped(
                "unmapped_unknown",
                "存在 Skip Samples 但缺少首包 pts 或流 start_pts，无法核验解码原点。",
                skip_samples=skip_samples,
            )
        # 严格单位换算（均转秒后比较）：
        # skip_samples / sample_rate 与 (stream_start_pts - first_pts) * time_base
        skip_sec = Fraction(skip_samples, audio_sample_rate)
        delta_sec = Fraction(stream_start_pts - first_pts_int, 1) * time_base
        diff_sec = abs(delta_sec - skip_sec)
        # 容忍不超过 1 个 time_base tick 的整数取整误差
        priming_ok = diff_sec <= time_base
        if not priming_ok:
            return _make_unmapped(
                "unmapped_unknown",
                f"首包 Skip Samples（换算 {format_fraction(skip_sec)} 秒）"
                f"与流起始偏移（{format_fraction(delta_sec)} 秒）不一致，无法确认解码原点。",
                skip_samples=skip_samples,
                priming_ok=False,
            )
    elif first_pts_int is not None and stream_start_pts is not None:
        first_pts_sec = Fraction(first_pts_int, 1) * time_base
        # 若首包与流起始时间不同且没有可解释的 Skip Samples priming 依据，保守拒映
        if abs(first_pts_sec - audio_start_time) > gap_thresh:
            return _make_unmapped(
                "unmapped_unknown",
                f"首包时间（{format_fraction(first_pts_sec)} 秒）与流起始时间"
                f"（{format_fraction(audio_start_time)} 秒）差异超过阈值，"
                "且无一致的 Skip Samples priming 依据，无法确认提取音频原点。",
                skip_samples=skip_samples,
                priming_ok=False,
            )

    missing_pts_count = 0
    missing_duration_count = 0
    regression_count = 0
    max_pos_gap = Fraction(0, 1)
    max_neg_overlap = Fraction(0, 1)
    max_abs_gap_ticks = 0
    cum_drift = Fraction(0, 1)
    max_abs_drift = Fraction(0, 1)
    events: list[dict[str, Any]] = []
    prev_pts: int | None = None
    prev_dur: int | None = None
    prev_index: int | None = None
    valid_pts_and_dur_first: int | None = None
    valid_pts_and_dur_last_end: int | None = None

    for idx, pkt in enumerate(packets):
        if not isinstance(pkt, dict):
            missing_pts_count += 1
            missing_duration_count += 1
            events.append({"packet_index": idx, "type": "invalid_packet_entry"})
            continue

        pts = _parse_int_strict(pkt.get("pts"))
        dur = _parse_int_strict(pkt.get("duration"))
        if pts is None:
            missing_pts_count += 1
            events.append({"packet_index": idx, "type": "missing_pts"})
            continue
        if dur is None or dur <= 0:
            missing_duration_count += 1
            events.append({"packet_index": idx, "type": "missing_or_invalid_duration", "raw": dur})
        else:
            if valid_pts_and_dur_first is None:
                valid_pts_and_dur_first = pts
            valid_pts_and_dur_last_end = pts + dur

        if prev_pts is not None:
            if pts < prev_pts:
                regression_count += 1
                events.append(
                    {
                        "packet_index": idx,
                        "type": "pts_regression",
                        "prev_packet_index": prev_index,
                        "prev_pts": prev_pts,
                        "curr_pts": pts,
                    }
                )
            elif prev_dur is not None and prev_dur > 0:
                gap_ticks = pts - (prev_pts + prev_dur)
                if abs(gap_ticks) > max_abs_gap_ticks:
                    max_abs_gap_ticks = abs(gap_ticks)
                gap_sec = Fraction(gap_ticks, 1) * time_base
                cum_drift += gap_sec
                if abs(cum_drift) > max_abs_drift:
                    max_abs_drift = abs(cum_drift)
                if gap_sec > max_pos_gap:
                    max_pos_gap = gap_sec
                if gap_sec < max_neg_overlap:
                    max_neg_overlap = gap_sec
                if abs(gap_sec) > gap_thresh:
                    events.append(
                        {
                            "packet_index": idx,
                            "type": "pts_gap" if gap_sec > 0 else "pts_overlap",
                            "prev_packet_index": prev_index,
                            "gap_ticks": gap_ticks,
                            "gap_seconds": format_fraction(gap_sec),
                            "cumulative_drift_seconds": format_fraction(cum_drift),
                        }
                    )

        prev_pts = pts
        prev_dur = dur if (dur is not None and dur > 0) else None
        prev_index = idx

    total_packets = len(packets)
    missing_ratio = Fraction(missing_pts_count, total_packets)
    max_missing_ratio = Fraction(str(config.max_missing_audio_pts_ratio))
    if missing_ratio > max_missing_ratio:
        return _make_unmapped(
            "unmapped_audio_pts_missing",
            f"音频包 PTS 缺失 {missing_pts_count}/{total_packets}"
            f"（超过阈值 {config.max_missing_audio_pts_ratio:.2%}）。",
            missing_pts_count=missing_pts_count,
            missing_duration_count=missing_duration_count,
            regression_count=regression_count,
            max_pos_gap=max_pos_gap,
            max_neg_overlap=max_neg_overlap,
            max_abs_drift=max_abs_drift,
            final_drift=cum_drift,
            skip_samples=skip_samples,
            priming_ok=priming_ok,
            events=events,
        )

    if missing_duration_count > 0:
        return _make_unmapped(
            "unmapped_audio_pts_missing",
            f"检测到 {missing_duration_count}/{total_packets} 个音频包缺失或包含无效 duration，"
            "无法完整验证包间连续性。",
            missing_pts_count=missing_pts_count,
            missing_duration_count=missing_duration_count,
            regression_count=regression_count,
            max_pos_gap=max_pos_gap,
            max_neg_overlap=max_neg_overlap,
            max_abs_drift=max_abs_drift,
            final_drift=cum_drift,
            skip_samples=skip_samples,
            priming_ok=priming_ok,
            events=events,
        )

    if regression_count > 0:
        return _make_unmapped(
            "unmapped_audio_pts_discontinuity",
            f"检测到 {regression_count} 处音频包 PTS 倒退。",
            missing_pts_count=missing_pts_count,
            missing_duration_count=missing_duration_count,
            regression_count=regression_count,
            max_pos_gap=max_pos_gap,
            max_neg_overlap=max_neg_overlap,
            max_abs_drift=max_abs_drift,
            final_drift=cum_drift,
            skip_samples=skip_samples,
            priming_ok=priming_ok,
            events=events,
        )

    if max_pos_gap > gap_thresh or abs(max_neg_overlap) > gap_thresh:
        return _make_unmapped(
            "unmapped_audio_pts_discontinuity",
            f"检测到单次音频包 PTS 不连续：最大空洞 {format_fraction(max_pos_gap)} 秒、"
            f"最大重叠 {format_fraction(max_neg_overlap)} 秒"
            f"（阈值 {format_fraction(gap_thresh)} 秒）。",
            missing_pts_count=missing_pts_count,
            missing_duration_count=missing_duration_count,
            regression_count=regression_count,
            max_pos_gap=max_pos_gap,
            max_neg_overlap=max_neg_overlap,
            max_abs_drift=max_abs_drift,
            final_drift=cum_drift,
            skip_samples=skip_samples,
            priming_ok=priming_ok,
            events=events,
        )

    if max_abs_drift > drift_thresh:
        # 守恒核查：粗粒度容器（如 Matroska time_base=1/1000）对每包 21.333ms 向下取整为 21ms，
        # 会令相邻包产生频繁的 +1 tick 虚假累计漂移；若全流最大单次间隙 <= 1 tick 且
        # 包 PTS 跨度扣除 priming 后与实测 WAV 时长偏差 <= 2 ticks，
        # 则判定为整数截断量化而非物理漂移。
        pts_span_consistent = False
        if (
            max_abs_gap_ticks <= 1
            and valid_pts_and_dur_first is not None
            and valid_pts_and_dur_last_end is not None
        ):
            pts_span_sec = (
                Fraction(valid_pts_and_dur_last_end - valid_pts_and_dur_first, 1) * time_base
            )
            priming_sec = (
                Fraction(skip_samples, audio_sample_rate)
                if (
                    codec_name in PRIMING_CODECS
                    and skip_samples is not None
                    and audio_sample_rate is not None
                    and audio_sample_rate > 0
                )
                else Fraction(0, 1)
            )
            expected_wav_span = pts_span_sec - priming_sec
            if abs(expected_wav_span - wav_duration) <= 2 * time_base:
                pts_span_consistent = True

        if not pts_span_consistent:
            return _make_unmapped(
                "unmapped_audio_pts_discontinuity",
                f"检测到音频包累计时间漂移超限：中途最大绝对偏移"
                f" {format_fraction(max_abs_drift)} 秒"
                f"（最终净偏移 {format_fraction(cum_drift)} 秒，"
                f"阈值 {format_fraction(drift_thresh)} 秒）。",
                missing_pts_count=missing_pts_count,
                missing_duration_count=missing_duration_count,
                regression_count=regression_count,
                max_pos_gap=max_pos_gap,
                max_neg_overlap=max_neg_overlap,
                max_abs_drift=max_abs_drift,
                final_drift=cum_drift,
                skip_samples=skip_samples,
                priming_ok=priming_ok,
                events=events,
            )

    # 通过所有连续性与解码原点校验后，采用流起始时间作为 extracted_audio_origin
    extracted_origin = audio_start_time
    video_offset = extracted_origin - video_start_time
    return (
        TimeMapping(
            mappable=True,
            status="mapped_linear",
            formula=MAP_FORMULA,
            video_offset=format_fraction(video_offset),
            discontinuity_threshold=format_fraction(gap_thresh),
            drift_threshold=format_fraction(drift_thresh),
            max_missing_pts_ratio=config.max_missing_audio_pts_ratio,
            packet_count=total_packets,
            missing_pts_count=missing_pts_count,
            missing_duration_count=missing_duration_count,
            regression_count=regression_count,
            max_positive_gap=format_fraction(max_pos_gap),
            max_negative_overlap=format_fraction(max_neg_overlap),
            max_abs_cumulative_drift=format_fraction(max_abs_drift),
            final_net_drift=format_fraction(cum_drift),
            priming_skip_samples=skip_samples,
            priming_consistent_with_start_pts=priming_ok,
            edit_list_status=edit_status,
            scan_complete=True,
            discontinuity_events=events[:MAX_EVENT_RECORDS],
            reason=None,
        ),
        extracted_origin,
        tail_diff,
        tail_note,
    )


def map_wav_to_video_time(
    wav_relative_time: Fraction | None,
    time_mapping: TimeMapping,
) -> Fraction | None:
    """
    在确认时间映射可靠的前提下，将 WAV 相对时间映射至视频相对时间。

    参数:
        - wav_relative_time: WAV 相对精确秒数（允许 None）。
        - time_mapping: TimeMapping 审计对象。

    功能:
        - 不可映射或输入为 None 时返回 None。
        - 允许返回负的视频相对时间，绝不静默截断为 0。
    """
    if wav_relative_time is None or not time_mapping.mappable or time_mapping.video_offset is None:
        return None
    return wav_relative_time + Fraction(time_mapping.video_offset)


# endregion
