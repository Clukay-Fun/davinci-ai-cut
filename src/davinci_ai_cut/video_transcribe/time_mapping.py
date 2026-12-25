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
import shutil
import struct
import subprocess
from dataclasses import dataclass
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


@dataclass(frozen=True)
class EditListEntry:
    """
    ISO BMFF elst 单个原始编辑表条目（保留容器原始整数与 version）。

    参数:
        - segment_duration: 以 movie_timescale 表示的段时长（非负整数）。
        - media_time: 以 media_timescale 表示的起始媒体时间（-1 表示空编辑段）。
        - media_rate_integer: 播放速率整数部分（正常播放为 1）。
        - media_rate_fraction: 播放速率小数部分（正常播放为 0）。

    功能:
        - 保留精确原始值，交由校验函数使用 Fraction 统一换算为秒。
    """

    segment_duration: int
    media_time: int
    media_rate_integer: int
    media_rate_fraction: int


@dataclass(frozen=True)
class EditListInfo:
    """
    针对目标音轨解析得到的 ISO BMFF 编辑列表结构化证据。

    参数:
        - status: 状态标识（如 single_elst_verified、leading_empty_plus_single_elst 等）。
        - supported: 当前是否允许继续进入线性时间映射校验（False 时直接拒映）。
        - reason: 不支持或解析失败时的明确中文说明。
        - movie_timescale: mvhd.timescale（秒^-1）；非 ISOBMFF 或失败时为 None。
        - media_timescale: 目标音轨 mdhd.timescale（秒^-1）；非 ISOBMFF 或失败时为 None。
        - track_id: 目标音轨 tkhd.track_id；非 ISOBMFF 或失败时为 None。
        - entries: 目标音轨原始 elst 条目元组。

    功能:
        - 将轨道归属、原始时间基准与播放速率完整传递给 evaluate_time_mapping 做闭合验证。
    """

    status: str
    supported: bool
    reason: str | None = None
    movie_timescale: int | None = None
    media_timescale: int | None = None
    track_id: int | None = None
    entries: tuple[EditListEntry, ...] = ()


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


def _iter_bmff_boxes(fh: Any, end_offset: int) -> list[tuple[bytes, int, int]]:
    """
    只读遍历指定字节区间内的 ISO BMFF box 列表（跳过 mdat 等大载荷）。

    参数:
        - fh: 已打开的二进制只读文件句柄。
        - end_offset: 当前容器 box 的结束字节偏移。

    功能:
        - 兼容 32-bit size、64-bit largesize（size==1）与延展到容器末尾（size==0）。
        - 遇到截断或非法头时抛出 ValueError，避免将损坏结构误判为“无编辑列表”。
    """
    boxes: list[tuple[bytes, int, int]] = []
    while fh.tell() < end_offset:
        start = fh.tell()
        if end_offset - start < 8:
            raise ValueError(f"ISO BMFF box 头部被截断（偏移 {start}）。")
        raw_hdr = fh.read(8)
        size, box_type = struct.unpack(">I4s", raw_hdr)
        header_len = 8
        if size == 1:
            if end_offset - start < 16:
                raise ValueError(f"ISO BMFF largesize 头部被截断（偏移 {start}）。")
            size = struct.unpack(">Q", fh.read(8))[0]
            header_len = 16
        elif size == 0:
            size = end_offset - start
        if size < header_len or start + size > end_offset:
            raise ValueError(
                f"ISO BMFF box {box_type!r} 尺寸非法"
                f"（start={start}, size={size}, end={end_offset}）。"
            )
        data_start = start + header_len
        box_end = start + size
        boxes.append((box_type, data_start, box_end))
        fh.seek(box_end)
    return boxes


def _parse_isobmff_edit_lists(path: Path) -> tuple[int, list[dict[str, Any]]]:
    """
    使用纯标准库只读解析 ISO BMFF（MP4/MOV）的 movie timescale 与各轨道原始 elst。

    参数:
        - path: 输入媒体文件路径。

    功能:
        - 仅读取 moov/mvhd 与 trak/{tkhd,edts/elst,mdia/{mdhd,hdlr}}，跳过 mdat。
        - 保留原始 movie_timescale、media_timescale、track_id、handler 及 elst 速率字段。
        - 结构不完整、缺少 mvhd/mdhd、或 elst 长度与 entry_count 不符时抛出 ValueError。
    """
    file_size = path.stat().st_size
    movie_timescale: int | None = None
    tracks: list[dict[str, Any]] = []
    found_moov = False

    with path.open("rb") as fh:
        top_boxes = _iter_bmff_boxes(fh, file_size)
        for btype, dstart, dend in top_boxes:
            if btype != b"moov":
                continue
            if found_moov:
                raise ValueError("检测到多个顶层 moov box，容器结构异常。")
            found_moov = True
            fh.seek(dstart)
            for ctype, cstart, cend in _iter_bmff_boxes(fh, dend):
                if ctype == b"mvhd":
                    if cend - cstart < 20:
                        raise ValueError("mvhd box 长度不足。")
                    fh.seek(cstart)
                    version = fh.read(1)[0]
                    fh.read(3)
                    if version == 1:
                        if cend - cstart < 32:
                            raise ValueError("mvhd v1 box 长度不足。")
                        _c, _m, mts, _dur = struct.unpack(">QQIQ", fh.read(28))
                    elif version == 0:
                        _c, _m, mts, _dur = struct.unpack(">IIII", fh.read(16))
                    else:
                        raise ValueError(f"不支持的 mvhd version={version}。")
                    if mts <= 0:
                        raise ValueError(f"mvhd movie_timescale 非正值：{mts}。")
                    movie_timescale = int(mts)
                elif ctype == b"trak":
                    track: dict[str, Any] = {
                        "track_id": None,
                        "handler": None,
                        "media_timescale": None,
                        "elst_present": False,
                        "elst": [],
                    }
                    fh.seek(cstart)
                    for ttype, tstart, tend in _iter_bmff_boxes(fh, cend):
                        if ttype == b"tkhd":
                            if tend - tstart < 16:
                                raise ValueError("tkhd box 长度不足。")
                            fh.seek(tstart)
                            version = fh.read(1)[0]
                            fh.read(3)
                            if version == 1:
                                if tend - tstart < 24:
                                    raise ValueError("tkhd v1 box 长度不足。")
                                _c, _m, tid = struct.unpack(">QQI", fh.read(20))
                            elif version == 0:
                                _c, _m, tid = struct.unpack(">III", fh.read(12))
                            else:
                                raise ValueError(f"不支持的 tkhd version={version}。")
                            track["track_id"] = int(tid)
                        elif ttype == b"edts":
                            fh.seek(tstart)
                            for etype, estart, eend in _iter_bmff_boxes(fh, tend):
                                if etype != b"elst":
                                    continue
                                if track["elst_present"]:
                                    raise ValueError("同一轨道存在多个 elst box，结构不支持。")
                                track["elst_present"] = True
                                if eend - estart < 8:
                                    raise ValueError("elst box 长度不足。")
                                fh.seek(estart)
                                version = fh.read(1)[0]
                                fh.read(3)
                                entry_count = struct.unpack(">I", fh.read(4))[0]
                                if version == 1:
                                    entry_size, fmt = 20, ">Qqhh"
                                elif version == 0:
                                    entry_size, fmt = 12, ">Iihh"
                                else:
                                    raise ValueError(f"不支持的 elst version={version}。")
                                expected_len = 8 + entry_count * entry_size
                                if eend - estart < expected_len:
                                    raise ValueError("elst 条目数据被截断。")
                                entries: list[EditListEntry] = []
                                for _ in range(entry_count):
                                    sd, mt, mr_i, mr_f = struct.unpack(fmt, fh.read(entry_size))
                                    entries.append(
                                        EditListEntry(
                                            segment_duration=int(sd),
                                            media_time=int(mt),
                                            media_rate_integer=int(mr_i),
                                            media_rate_fraction=int(mr_f),
                                        )
                                    )
                                track["elst"] = entries
                        elif ttype == b"mdia":
                            fh.seek(tstart)
                            for mtype, mstart, mend in _iter_bmff_boxes(fh, tend):
                                if mtype == b"mdhd":
                                    if mend - mstart < 20:
                                        raise ValueError("mdhd box 长度不足。")
                                    fh.seek(mstart)
                                    version = fh.read(1)[0]
                                    fh.read(3)
                                    if version == 1:
                                        if mend - mstart < 32:
                                            raise ValueError("mdhd v1 box 长度不足。")
                                        _c, _m, mdts, _mdur = struct.unpack(">QQIQ", fh.read(28))
                                    elif version == 0:
                                        _c, _m, mdts, _mdur = struct.unpack(">IIII", fh.read(16))
                                    else:
                                        raise ValueError(f"不支持的 mdhd version={version}。")
                                    if mdts <= 0:
                                        raise ValueError(f"mdhd media_timescale 非正值：{mdts}。")
                                    track["media_timescale"] = int(mdts)
                                elif mtype == b"hdlr":
                                    if mend - mstart < 12:
                                        raise ValueError("hdlr box 长度不足。")
                                    fh.seek(mstart + 8)
                                    track["handler"] = fh.read(4).decode("ascii", errors="replace")
                    tracks.append(track)

    if not found_moov or movie_timescale is None:
        raise ValueError("ISO BMFF 容器缺少有效的 moov/mvhd 元数据。")
    return movie_timescale, tracks


def _parse_ffprobe_stream_id(raw_id: Any) -> int | None:
    """
    解析 ffprobe stream.id（通常为十六进制字符串如 "0x2"）。

    参数:
        - raw_id: ffprobe 返回的 id 字段值。

    功能:
        - 严格排除 bool 与非法字符串，返回非负整数 track_id。
    """
    if raw_id is None or isinstance(raw_id, bool):
        return None
    if isinstance(raw_id, int):
        return raw_id if raw_id > 0 else None
    if isinstance(raw_id, str):
        text = raw_id.strip()
        if not text:
            return None
        try:
            val = int(text, 0)
            return val if val > 0 else None
        except ValueError:
            return None
    return None


def inspect_edit_list_risk(
    input_path: str | Path,
    audio_stream_index: int,
    timeout: float = 60.0,
    *,
    audio_stream: dict[str, Any] | None = None,
) -> EditListInfo:
    """
    只读解析并初步评估目标音轨在 ISO BMFF（MP4/MOV）容器中的编辑列表（elst）。

    参数:
        - input_path: 输入视频路径。
        - audio_stream_index: 全局音频流索引。
        - timeout: 超时秒数（仅在未传 audio_stream 时补查流元数据）。
        - audio_stream: 可选已读取的音频流元数据字典（用于获取 ffprobe stream.id 匹配 track_id）。

    功能:
        - 非 ISOBMFF 后缀返回 EditListInfo(status="not_applicable", supported=True)。
        - 使用纯标准库解析 moov/mvhd/tkhd/hdlr/mdhd/elst，获取 ffprobe trace 不提供的
          movie_timescale 与播放速率（media_rate_integer/fraction），绝不把解析失败当作无风险。
        - 严格按 stream.id == tkhd.track_id 且 handler=="soun" 确认轨道归属，歧义时拒映。
        - 放行候选仅包括：无 elst、单段正常速率有效 elst、以及
          “前导空编辑段(media_time=-1) + 单一正常速率有效媒体段”简单双段 elst；
          最终时间闭合与解码样本数一致性在 evaluate_time_mapping 中严格校验。
    """
    path = Path(input_path).expanduser().resolve()
    if path.suffix.lower() not in ISOBMFF_SUFFIXES:
        return EditListInfo(status="not_applicable", supported=True)

    stream_meta = audio_stream
    if stream_meta is None:
        try:
            stream_meta = probe_audio_stream_detail(path, audio_stream_index, timeout=timeout)
        except ExternalToolError as exc:
            return EditListInfo(
                status="stream_id_lookup_failed",
                supported=False,
                reason=f"无法获取目标音频流 id 以核验编辑列表轨道归属：{exc}",
            )

    expected_track_id = _parse_ffprobe_stream_id(stream_meta.get("id"))
    if expected_track_id is None:
        return EditListInfo(
            status="track_attribution_ambiguous",
            supported=False,
            reason="目标音频流缺少有效 id（track_id），无法可靠确认编辑列表轨道归属。",
        )

    try:
        movie_timescale, tracks = _parse_isobmff_edit_lists(path)
    except (OSError, ValueError, struct.error) as exc:
        return EditListInfo(
            status="elst_parse_failed",
            supported=False,
            reason=f"ISO BMFF 编辑列表解析失败或结构不完整：{exc}",
        )

    matched = [t for t in tracks if t["track_id"] == expected_track_id]
    if len(matched) != 1:
        return EditListInfo(
            status="track_attribution_ambiguous",
            supported=False,
            reason=(
                f"track_id={expected_track_id} 在容器 trak 中匹配到 {len(matched)} 条记录，"
                "轨道归属不明确。"
            ),
        )
    track = matched[0]
    if track["handler"] != "soun":
        return EditListInfo(
            status="track_attribution_ambiguous",
            supported=False,
            reason=(
                f"track_id={expected_track_id} 的 handler={track['handler']!r} 非音频轨 'soun'，"
                "轨道归属异常。"
            ),
        )
    media_timescale = track["media_timescale"]
    if media_timescale is None or media_timescale <= 0:
        return EditListInfo(
            status="elst_missing_timescale",
            supported=False,
            reason="目标音频轨缺少有效的 media_timescale（mdhd）。",
            movie_timescale=movie_timescale,
            track_id=expected_track_id,
        )

    entries: tuple[EditListEntry, ...] = tuple(track["elst"])
    if not track["elst_present"] or not entries:
        return EditListInfo(
            status="no_elst_detected",
            supported=True,
            movie_timescale=movie_timescale,
            media_timescale=media_timescale,
            track_id=expected_track_id,
            entries=(),
        )

    # 所有条目播放速率必须严格等于正常 1.0（integer=1, fraction=0）
    for idx, entry in enumerate(entries):
        if entry.media_rate_integer != 1 or entry.media_rate_fraction != 0:
            return EditListInfo(
                status="non_unit_media_rate",
                supported=False,
                reason=(
                    f"编辑列表第 {idx} 段播放速率异常"
                    f"（integer={entry.media_rate_integer}, "
                    f"fraction={entry.media_rate_fraction}），"
                    "仅支持正常 1.0 速率。"
                ),
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )

    if len(entries) == 1:
        e0 = entries[0]
        if e0.media_time == -1:
            return EditListInfo(
                status="empty_edit_elst",
                supported=False,
                reason="音频流仅包含 media_time=-1 的空编辑段，不支持线性映射。",
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )
        if e0.media_time < 0 or e0.segment_duration <= 0:
            return EditListInfo(
                status="invalid_single_elst",
                supported=False,
                reason=(
                    f"单段编辑列表字段异常（media_time={e0.media_time}, "
                    f"segment_duration={e0.segment_duration}）。"
                ),
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )
        return EditListInfo(
            status=f"single_elst_media_time_{e0.media_time}",
            supported=True,
            movie_timescale=movie_timescale,
            media_timescale=media_timescale,
            track_id=expected_track_id,
            entries=entries,
        )

    if len(entries) == 2:
        e0, e1 = entries
        if e0.media_time == -1 and e1.media_time == -1:
            return EditListInfo(
                status="empty_edit_elst",
                supported=False,
                reason="双段编辑列表均为 media_time=-1 空编辑段，不支持线性映射。",
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )
        if e0.media_time >= 0 and e1.media_time >= 0:
            return EditListInfo(
                status="two_valid_media_segments_elst",
                supported=False,
                reason="检测到两个有效媒体段拼接的 edit list，不支持线性映射。",
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )
        if e0.media_time >= 0 and e1.media_time == -1:
            return EditListInfo(
                status="trailing_empty_edit_elst",
                supported=False,
                reason="检测到尾部存在 media_time=-1 空编辑段，不支持线性映射。",
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )
        if (
            e0.media_time != -1
            or e1.media_time < 0
            or e0.segment_duration <= 0
            or e1.segment_duration <= 0
        ):
            return EditListInfo(
                status="invalid_dual_elst",
                supported=False,
                reason=(
                    f"双段编辑列表结构不符合“前导空编辑段 + 单一有效媒体段”（e0={e0}, e1={e1}）。"
                ),
                movie_timescale=movie_timescale,
                media_timescale=media_timescale,
                track_id=expected_track_id,
                entries=entries,
            )
        return EditListInfo(
            status="leading_empty_plus_single_elst_candidate",
            supported=True,
            movie_timescale=movie_timescale,
            media_timescale=media_timescale,
            track_id=expected_track_id,
            entries=entries,
        )

    return EditListInfo(
        status="multi_segment_elst",
        supported=False,
        reason=f"检测到音频流包含 {len(entries)} 段复杂 edit list（超过简单双段白名单）。",
        movie_timescale=movie_timescale,
        media_timescale=media_timescale,
        track_id=expected_track_id,
        entries=entries,
    )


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


def _normalize_edit_list_info(
    raw: EditListInfo | tuple[str, bool, str | None],
) -> EditListInfo:
    """
    将 EditListInfo 或兼容 3 元组统一转为 EditListInfo。

    参数:
        - raw: EditListInfo 实例或 (status, supported, reason) 三元组。

    功能:
        - 保持内部调用及既有测试向后兼容。
    """
    if isinstance(raw, EditListInfo):
        return raw
    status, supported, reason = raw
    return EditListInfo(status=status, supported=supported, reason=reason)


def _verify_elst_closure(
    *,
    edit_info: EditListInfo,
    codec_name: str,
    audio_sample_rate: int | None,
    time_base: Fraction,
    audio_start_time: Fraction,
    first_pts_int: int | None,
    skip_samples: int | None,
    wav_duration: Fraction,
    gap_thresh: Fraction,
) -> tuple[bool, str | None, str, bool | None]:
    """
    使用 Fraction 将编辑列表字段统一转换为秒，并与首包/priming/WAV 解码时长做闭合验证。

    参数:
        - edit_info: 已通过轨道归属与速率检查的 EditListInfo。
        - codec_name: 小写编码名称。
        - audio_sample_rate: 音频采样率（Hz）。
        - time_base: 音频流 time_base（Fraction 秒/tick）。
        - audio_start_time: 音频流起始时间（Fraction 秒）。
        - first_pts_int: 首个音频包整型 pts。
        - skip_samples: 首包声明的 Skip Samples。
        - wav_duration: 实际解码提取 WAV 精确时长（Fraction 秒）。
        - gap_thresh: 单次间隙阈值（Fraction 秒）。

    功能:
        - 区分 movie_timescale（用于 segment_duration）与 media_timescale（用于 media_time）。
        - 校验前导空编辑段（若有）与 audio_start_time 一致。
        - 校验有效媒体段 media_time 与 Skip Samples / first_pkt.pts 一致。
        - 校验解码 WAV 时长与有效媒体段时长无明显偏差（<= 1 编码帧 + 5ms，或 5ms）。
        - 返回 (ok, error_reason, updated_status, priming_consistent)。
    """
    entries = edit_info.entries
    if not entries:
        return True, None, edit_info.status, None

    movie_ts = edit_info.movie_timescale
    media_ts = edit_info.media_timescale
    if movie_ts is None or movie_ts <= 0 or media_ts is None or media_ts <= 0:
        return (
            False,
            "编辑列表缺少有效的 movie_timescale 或 media_timescale。",
            edit_info.status,
            None,
        )

    movie_tick = Fraction(1, movie_ts)
    media_tick = Fraction(1, media_ts)
    # 校验所有条目的速率（防止调用方绕过 inspect_edit_list_risk 直接构造 EditListInfo）
    for idx, entry in enumerate(entries):
        if entry.media_rate_integer != 1 or entry.media_rate_fraction != 0:
            return (
                False,
                f"编辑列表第 {idx} 段播放速率非 1.0"
                f"（{entry.media_rate_integer}, {entry.media_rate_fraction}）。",
                "non_unit_media_rate",
                None,
            )

    if len(entries) == 2:
        e_empty, e_valid = entries
        if e_empty.media_time != -1 or e_valid.media_time < 0:
            return (
                False,
                "双段编辑列表不符合“前导空编辑段 + 单一有效媒体段”。",
                "invalid_dual_elst",
                None,
            )
        if e_empty.segment_duration <= 0 or e_valid.segment_duration <= 0:
            return (
                False,
                "双段编辑列表存在非正段时长。",
                "invalid_dual_elst",
                None,
            )
        empty_dur_sec = Fraction(e_empty.segment_duration, movie_ts)
        origin_tol = max(movie_tick, time_base)
        if abs(empty_dur_sec - audio_start_time) > origin_tol:
            return (
                False,
                f"前导空编辑段时长（{format_fraction(empty_dur_sec)} 秒）"
                f"与音频流起始时间（{format_fraction(audio_start_time)} 秒）不一致"
                f"（容差 {format_fraction(origin_tol)} 秒）。",
                "dual_elst_origin_mismatch",
                None,
            )
        valid_entry = e_valid
        verified_status = "leading_empty_plus_single_elst_verified"
    elif len(entries) == 1:
        valid_entry = entries[0]
        if valid_entry.media_time < 0 or valid_entry.segment_duration <= 0:
            return False, "单段编辑列表字段非法。", "invalid_single_elst", None
        verified_status = f"single_elst_media_time_{valid_entry.media_time}"
    else:
        return (
            False,
            f"不支持的编辑列表段数：{len(entries)}。",
            "multi_segment_elst",
            None,
        )

    valid_dur_sec = Fraction(valid_entry.segment_duration, movie_ts)
    media_time_sec = Fraction(valid_entry.media_time, media_ts)
    priming_ok: bool | None = None

    if first_pts_int is None:
        return False, "缺少首包 PTS，无法与编辑列表闭合校验。", verified_status, None
    first_pts_sec = Fraction(first_pts_int, 1) * time_base

    # 若编码格式属于 priming 格式且首包提供 Skip Samples，严格核验三方单位换算闭合
    if codec_name in PRIMING_CODECS and skip_samples is not None:
        if audio_sample_rate is None or audio_sample_rate <= 0:
            return (
                False,
                "存在 Skip Samples 但缺少有效音频采样率，无法确认单位一致性。",
                verified_status,
                None,
            )
        skip_sec = Fraction(skip_samples, audio_sample_rate)
        sample_tick = Fraction(1, audio_sample_rate)
        unit_tol = max(media_tick, sample_tick, time_base)
        if abs(media_time_sec - skip_sec) > unit_tol:
            return (
                False,
                f"有效媒体段 media_time（{format_fraction(media_time_sec)} 秒）"
                f"与 Skip Samples（{format_fraction(skip_sec)} 秒）不一致。",
                "elst_priming_mismatch",
                False,
            )
        if abs((first_pts_sec + media_time_sec) - audio_start_time) > max(unit_tol, movie_tick):
            return (
                False,
                f"首包 PTS（{format_fraction(first_pts_sec)} 秒）"
                f" + media_time（{format_fraction(media_time_sec)} 秒）"
                f"与音频起始时间（{format_fraction(audio_start_time)} 秒）不一致。",
                "elst_start_pts_mismatch",
                False,
            )
        priming_ok = True
    else:
        # 对无 Skip Samples 的情形：AAC 且 media_time>0 且首包负 PTS 无法核实跳过样本时保守拒映
        if codec_name in PRIMING_CODECS and valid_entry.media_time > 0 and first_pts_sec < 0:
            return (
                False,
                "含负首包 PTS 且 media_time > 0 的压缩音频缺少 Skip Samples 依据，"
                "无法确认解码器 priming 处理。",
                "elst_priming_unverified",
                False,
            )
        align_tol = max(media_tick, time_base, gap_thresh if len(entries) == 1 else movie_tick)
        if abs((first_pts_sec + media_time_sec) - audio_start_time) > align_tol:
            return (
                False,
                f"首包 PTS（{format_fraction(first_pts_sec)} 秒）"
                f" + media_time（{format_fraction(media_time_sec)} 秒）"
                f"与音频起始时间（{format_fraction(audio_start_time)} 秒）不一致。",
                "elst_start_pts_mismatch",
                None,
            )

    # 校验实际解码 WAV 时长与有效媒体段时长是否明显不一致
    if codec_name == "aac" and audio_sample_rate is not None and audio_sample_rate > 0:
        valid_dur_tol = Fraction(1024, audio_sample_rate) + Fraction(5, 1000)
    else:
        valid_dur_tol = max(movie_tick, Fraction(5, 1000))
    if abs(wav_duration - valid_dur_sec) > valid_dur_tol:
        return (
            False,
            f"实际解码 WAV 时长（{format_fraction(wav_duration)} 秒）"
            f"与有效媒体段声明时长（{format_fraction(valid_dur_sec)} 秒）偏差超过容差"
            f"（{format_fraction(valid_dur_tol)} 秒）。",
            "decoded_wav_duration_mismatch",
            priming_ok,
        )

    return True, None, verified_status, priming_ok


def evaluate_time_mapping(
    *,
    video_start_time: Fraction | None,
    audio_stream: dict[str, Any],
    packets: list[dict[str, Any]],
    wav_duration: Fraction,
    config: TranscribeConfig,
    edit_list_result: EditListInfo | tuple[str, bool, str | None] = ("not_checked", True, None),
    scan_complete: bool = True,
) -> tuple[TimeMapping, Fraction | None, Fraction | None, str | None]:
    """
    评估音频 PTS 连续性、edit list / priming 一致性与线性时间映射可靠性（约束 C05）。

    参数:
        - video_start_time: 主视频流起始时间（精确 Fraction）；缺失为 None。
        - audio_stream: 主音频流元数据字典。
        - packets: 音频包列表。
        - wav_duration: 提取后的 WAV 精确时长（Fraction）。
        - config: 转录配置阈值。
        - edit_list_result: EditListInfo 对象或兼容三元组 (status, supported, reason)。
        - scan_complete: 扫描是否完整无报错。

    功能:
        - 使用 Fraction 检测单次空洞/重叠、PTS 倒退、缺失、无效 time_base、空扫描、
          累计净偏移与中途最大绝对累计偏移（防止正负抵消）。
        - 若提供带原始 entries 的 EditListInfo，使用 movie_timescale / media_timescale
          严格校验单段及简单双段 edit list（含速率 1.0、priming 与解码样本数一致性）。
        - 粗粒度容器 duration 向下取整量化仅在无负重叠、单次 <= 1 tick、总跨度守恒
          且局部线性偏差 <= 2 ticks 时才豁免。
        - 返回 (TimeMapping, extracted_audio_origin, tail_duration_diff, tail_diff_note)。
    """
    gap_thresh = ms_to_fraction(config.pts_gap_threshold_ms)
    drift_thresh = ms_to_fraction(config.pts_drift_threshold_ms)
    edit_info = _normalize_edit_list_info(edit_list_result)
    edit_status = edit_info.status
    edit_ok = edit_info.supported
    edit_reason = edit_info.reason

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
        edit_status_override: str | None = None,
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
                edit_list_status=edit_status_override or edit_status,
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

    first_pkt = packets[0] if isinstance(packets[0], dict) else None
    skip_samples = _extract_first_skip_samples(first_pkt)
    priming_ok: bool | None = None
    first_pts_int = _parse_int_strict(first_pkt.get("pts")) if first_pkt is not None else None

    # 当存在 ISO BMFF 原始 edit list 条目时，优先执行跨时间基准的完整闭合校验
    if edit_info.entries:
        elst_ok, elst_err, verified_elst_status, priming_ok = _verify_elst_closure(
            edit_info=edit_info,
            codec_name=codec_name,
            audio_sample_rate=audio_sample_rate,
            time_base=time_base,
            audio_start_time=audio_start_time,
            first_pts_int=first_pts_int,
            skip_samples=skip_samples,
            wav_duration=wav_duration,
            gap_thresh=gap_thresh,
        )
        edit_status = verified_elst_status
        if not elst_ok:
            return _make_unmapped(
                "unmapped_edit_list_unsupported",
                elst_err or f"编辑列表闭合校验失败（{verified_elst_status}）。",
                skip_samples=skip_samples,
                priming_ok=priming_ok,
                edit_status_override=verified_elst_status,
            )
    elif codec_name in PRIMING_CODECS and skip_samples is not None:
        # 非 ISOBMFF 或无 elst 时，沿用 priming 与 time_base 单位换算校验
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
    cum_drift_trace: list[Fraction] = []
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
                cum_drift_trace.append(cum_drift)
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
        # 严格局部量化判据（修复仅看总跨度可能掩盖正负抵消/突发混合间隙的漏洞）：
        # 仅当同时满足：
        # 1) 无任何负向重叠（排除正负抵消）；
        # 2) 单次间隙 <= 1 tick（仅允许 floor 量化补齐的 +1 tick）；
        # 3) 包 PTS 跨度扣除 priming 后与实测 WAV 时长偏差 <= 2 ticks；
        # 4) 任意包位置累计漂移偏离全局均匀斜率不超过 2 ticks（排除正常量化+突发空洞混合）。
        is_uniform_floor_rounding = False
        if (
            max_neg_overlap == 0
            and max_abs_gap_ticks == 1
            and cum_drift_trace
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
                total_steps = len(cum_drift_trace)
                max_linear_dev = max(
                    abs(val - (cum_drift * Fraction(step_idx + 1, total_steps)))
                    for step_idx, val in enumerate(cum_drift_trace)
                )
                if max_linear_dev <= 2 * time_base:
                    is_uniform_floor_rounding = True

        if not is_uniform_floor_rounding:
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

    # 通过所有连续性、编辑列表与解码原点校验后，采用流起始时间作为 extracted_audio_origin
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
