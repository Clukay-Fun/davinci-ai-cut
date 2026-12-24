"""
描述: 基于 ffprobe 的视频元数据探测与疑似可变帧率（VFR）检测模块。
主要功能:
    - 读取时长、逻辑/编码宽高、像素格式、旋转角度、显示宽高、帧率
      （优先 avg_frame_rate，保留两个原始值）及 duration_source / container_duration。
    - 按确定性策略选取主视频/主音频流并输出全局流索引 video_stream_index / audio_stream_index
      （排除 attached_pic 后优先 disposition.default == 1，否则回退第一条有效流）。
    - 读取音频编码、采样率、声道数及音视频起始时间（供后续 FCPXML 与转写映射使用）。
    - 默认开启不解码数据包级深度 VFR 检测，输出帧间隔分布、scan_mode、scan_truncated
      及实际参与统计的 PTS 数量（analyzed_pts_count / dropped_tail_pts_count）。
    - 根据主导帧间隔归类 timeline_frame_rate 至标准时间线帧率，无法判断时输出 None 并给出说明。
    - 截断且含 B 帧时采用基于 has_b_frames 的保守启发式尾部剔除策略（不保证覆盖所有编码器/GOP）。
    - 局部采样结果仅代表已分析区间，不代表整个视频。

时间基准契约:
    - video_start_time / audio_start_time: 流起始时间坐标（精确分数秒，允许 0 或负值）。
    - duration / container_duration: 持续时间长度（精确分数秒）。
    - PTS interval: 相邻显示帧的时间差（精确分数秒）。
    - Whisper timestamp: 后续转录模块输出的相对实际转录输入音频的时间。
    - Timeline timestamp: 后续时间线模块生成的剪辑后时间线坐标。
    - 在音频提取未引入额外时间偏移时，转录时间映射至视频相对时间的公式为：
      video_relative_time = transcription_time + audio_start_time - video_start_time。
    - 当任一起始时间缺失（None）时，下游不得擅自假定为零。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from davinci_ai_cut.common.errors import (
    ExternalToolError,
    InputMediaError,
    OutputConflictError,
)
from davinci_ai_cut.common.time_math import (
    format_fraction,
    match_standard_frame_rate,
    parse_positive_rational,
    parse_rational,
    relative_deviation,
)

VfrStatus = Literal["cfr", "mild_jitter", "vfr", "unknown"]
DurationSource = Literal["video_stream_duration_ts", "video_stream_duration", "format_duration"]
ScanMode = Literal["disabled", "full", "sampled"]

# region 数据结构定义


@dataclass(frozen=True)
class ProbeConfig:
    """
    视频探测配置参数。

    参数:
        - vfr_ratio_threshold: avg_frame_rate 与 r_frame_rate 相对偏差阈值，默认 0.01（1%）。
        - deep_vfr: 是否开启包级深度 VFR 检测（不解码），默认 True。
        - max_packets: 深度检测最大扫描数据包数量；None 表示扫描全部数据包。
        - mild_jitter_threshold: 轻微抖动相对中位数偏差阈值，默认 0.02（2%）。
        - severe_vfr_threshold: 明显可变帧率相对中位数偏差阈值，默认 0.08（8%）。
        - severe_outlier_ratio_threshold: 明显 VFR 异常间隔占比触发阈值，默认 0.0（任一超限即报）。
        - min_pts_count: 深度判定所需最少有效 PTS 数量，默认 3。
        - max_missing_pts_ratio: 深度判定允许的最大 PTS 缺失比例，默认 0.10（10%）。
        - max_distribution_bins: 输出帧间隔频率分布的最大分箱数，默认 20。
        - timeline_fps_tolerance: 归类标准时间线帧率允许的最大相对偏差，默认 0.005（0.5%）。
        - dominant_interval_min_ratio: 主导帧间隔众数最小占比阈值，默认 0.50（50%）。
        - timeout: 单次 ffprobe 调用超时时间（秒），默认 60.0。

    功能:
        - 集中管理所有可调判定阈值，避免硬编码魔法数字。
    """

    vfr_ratio_threshold: float = 0.01
    deep_vfr: bool = True
    max_packets: int | None = None
    mild_jitter_threshold: float = 0.02
    severe_vfr_threshold: float = 0.08
    severe_outlier_ratio_threshold: float = 0.0
    min_pts_count: int = 3
    max_missing_pts_ratio: float = 0.10
    max_distribution_bins: int = 20
    timeline_fps_tolerance: float = 0.005
    dominant_interval_min_ratio: float = 0.50
    timeout: float = 60.0

    def validate(self) -> None:
        """
        校验配置参数合法性。

        功能:
            - 拒绝负阈值、阈值倒挂、非法比例范围与非正超时/数量参数。
        """
        if self.vfr_ratio_threshold < 0:
            raise InputMediaError("vfr_ratio_threshold 不能为负数。")
        if self.mild_jitter_threshold < 0:
            raise InputMediaError("mild_jitter_threshold 不能为负数。")
        if self.severe_vfr_threshold < self.mild_jitter_threshold:
            raise InputMediaError("severe_vfr_threshold 不能小于 mild_jitter_threshold。")
        if not 0 <= self.severe_outlier_ratio_threshold <= 1:
            raise InputMediaError("severe_outlier_ratio_threshold 必须在 0 到 1 之间。")
        if self.max_packets is not None and self.max_packets < 1:
            raise InputMediaError("max_packets 必须为大于等于 1 的整数。")
        if self.min_pts_count < 3:
            raise InputMediaError("min_pts_count 必须为大于等于 3 的整数。")
        if not 0 <= self.max_missing_pts_ratio <= 1:
            raise InputMediaError("max_missing_pts_ratio 必须在 0 到 1 之间。")
        if self.max_distribution_bins < 1:
            raise InputMediaError("max_distribution_bins 必须为大于等于 1 的整数。")
        if self.timeline_fps_tolerance < 0:
            raise InputMediaError("timeline_fps_tolerance 不能为负数。")
        if not 0 < self.dominant_interval_min_ratio <= 1:
            raise InputMediaError("dominant_interval_min_ratio 必须在 (0, 1] 范围内。")
        if self.timeout <= 0:
            raise InputMediaError("timeout 必须大于 0。")


@dataclass(frozen=True)
class IntervalBin:
    """
    单个帧间隔分布分箱。

    参数:
        - interval: 帧间隔时长（秒），精确分数字符串。
        - ticks: 若基于整型 pts 与 time_base 计算，记录整型 tick 差值；否则为 None。
        - count: 该间隔出现次数。
        - ratio: 占全部正间隔数的比例（精确分数字符串）。

    功能:
        - 清晰描述每种帧间隔的频次与占比。
    """

    interval: str
    ticks: int | None
    count: int
    ratio: str


@dataclass(frozen=True)
class PtsIntervalStats:
    """
    数据包级 PTS 帧间隔统计与分布。

    参数:
        - time_base: 主视频流 time_base 分数字符串（基于 pts_time 回退计算时为 None）。
        - valid_pts_count: 扫描到的有效 PTS 数据包总数（剔除重排尾部之前）。
        - analyzed_pts_count: 剔除截断 B 帧重排尾部后实际参与统计和 min_pts_count 校验的 PTS 数。
        - dropped_tail_pts_count: 因局部采样截断及 has_b_frames 启发式剔除的尾部 PTS 数；
          恒满足 analyzed_pts_count + dropped_tail_pts_count == valid_pts_count。
        - missing_pts_count: 缺失/无效 PTS 数据包数量。
        - interval_count: 排序后正间隔总数。
        - duplicate_pts_count: 排序后重复 PTS 数量。
        - min_interval: 最小正间隔（秒，精确分数）；无正间隔时为 None。
        - median_interval: 中位数正间隔（秒，精确分数）；无正间隔时为 None。
        - max_interval: 最大正间隔（秒，精确分数）；无正间隔时为 None。
        - max_deviation_ratio: 最大正间隔相对中位数偏差（精确分数）；无法计算时为 None。
        - mild_outlier_count: 偏差位于 (mild_jitter_threshold, severe_vfr_threshold] 的间隔数。
        - severe_outlier_count: 偏差大于 severe_vfr_threshold 的间隔数。
        - unique_interval_count: 不同正间隔值的总种类数。
        - distribution_truncated: 分布列表是否因 max_distribution_bins 被截断。
        - distribution: 按 interval 升序排列的分布分箱列表。

    功能:
        - 输出可审计的帧间隔分布数据，支撑轻微抖动与明显可变帧率区分。
    """

    time_base: str | None
    valid_pts_count: int
    analyzed_pts_count: int
    dropped_tail_pts_count: int
    missing_pts_count: int
    interval_count: int
    duplicate_pts_count: int
    min_interval: str | None
    median_interval: str | None
    max_interval: str | None
    max_deviation_ratio: str | None
    mild_outlier_count: int
    severe_outlier_count: int
    unique_interval_count: int
    distribution_truncated: bool
    distribution: list[IntervalBin] = field(default_factory=list)


@dataclass(frozen=True)
class VideoMetadata:
    """
    视频探测结果数据结构。

    参数:
        - path: 输入视频绝对路径。
        - video_stream_index: 选中主视频流在容器中的全局 stream index（非负整数）。
        - audio_stream_index: 选中主音频流在容器中的全局 stream index；无音频为 None。
        - duration: 视频时长（持续时间长度，秒），精确分数字符串。
        - duration_source: duration 实际取值来源（video_stream_duration_ts /
          video_stream_duration / format_duration）。
        - container_duration: 容器 format.duration（持续时间长度，精确分数秒）；缺失为 None。
        - width: 编码显示裁切前逻辑宽度（ffprobe width 字段，像素）。
        - height: 编码显示裁切前逻辑高度（ffprobe height 字段，像素）。
        - coded_width: 宏块对齐编码宽度（ffprobe coded_width 字段，像素）；缺失为 None。
        - coded_height: 宏块对齐编码高度（ffprobe coded_height 字段，像素）；缺失为 None。
        - pixel_format: 视频像素格式（ffprobe pix_fmt 字段，如 yuv420p10le）；缺失为 None。
        - rotation: 旋转角度（度，保留 Display Matrix 或 tags.rotate 整数值；无旋转为 0）。
        - display_width: 应用旋转后的显示宽度（像素）。
        - display_height: 应用旋转后的显示高度（像素）。
        - frame_rate: 规范帧率分数字符串（优先取 avg_frame_rate，无效时回退 r_frame_rate）。
        - timeline_frame_rate: 根据帧间隔归类到标准时间线帧率的分数字符串；无法判断为 None。
        - timeline_frame_rate_reason: timeline_frame_rate 为 None 时的明确中文原因；有值时为 None。
        - avg_frame_rate: ffprobe 原始 avg_frame_rate 字段值。
        - r_frame_rate: ffprobe 原始 r_frame_rate 字段值。
        - video_codec: 主视频流编码名称。
        - video_start_time: 主视频流起始时间（秒，精确分数字符串）；缺失为 None。
        - has_audio: 是否存在至少一条音频流。
        - audio_codec: 主音频流编码名称；无音频时为 None。
        - audio_sample_rate: 主音频流采样率（Hz）；无音频或缺失时为 None。
        - audio_channels: 主音频流声道数；无音频或缺失时为 None。
        - audio_start_time: 主音频流起始时间（秒，精确分数字符串）；无音频或缺失为 None。
        - vfr_status: 四态判定结果（cfr / mild_jitter / vfr / unknown）。
        - suspected_vfr: 是否疑似明显可变帧率（仅 vfr_status == "vfr" 时为 True）。
        - scan_mode: 深度扫描模式（disabled / full / sampled）；sampled 仅代表已分析区间。
        - scan_truncated: 是否因 max_packets 哨兵包检测确认发生截断。
        - deep_vfr_checked: 是否实际执行了数据包级深度 VFR 扫描。
        - scanned_packets: 深度检测实际纳入统计的视频数据包数量（不含哨兵包）。
        - vfr_reasons: 触发判定（含轻微抖动、明显 VFR 或无法判断）的原因明细列表。
        - pts_interval_stats: 帧间隔分布与统计；未执行深度检测时为 None。

    功能:
        - 提供跨模块稳定的结构化结果与 JSON 序列化方法。
    """

    path: str
    video_stream_index: int
    audio_stream_index: int | None
    duration: str
    duration_source: DurationSource
    container_duration: str | None
    width: int
    height: int
    coded_width: int | None
    coded_height: int | None
    pixel_format: str | None
    rotation: int
    display_width: int
    display_height: int
    frame_rate: str
    timeline_frame_rate: str | None
    timeline_frame_rate_reason: str | None
    avg_frame_rate: str | None
    r_frame_rate: str | None
    video_codec: str
    video_start_time: str | None
    has_audio: bool
    audio_codec: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    audio_start_time: str | None
    vfr_status: VfrStatus
    suspected_vfr: bool
    scan_mode: ScanMode
    scan_truncated: bool
    deep_vfr_checked: bool
    scanned_packets: int
    vfr_reasons: list[str] = field(default_factory=list)
    pts_interval_stats: PtsIntervalStats | None = None

    def to_dict(self) -> dict[str, Any]:
        """
        将探测结果转换为可 JSON 序列化的字典。

        功能:
            - 返回浅拷贝后的标准 dict 结构。
        """
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        """
        将探测结果序列化为 UTF-8 JSON 字符串。

        参数:
            - indent: JSON 缩进空格数，默认 2。

        功能:
            - 输出保留中文字符的可读 JSON。
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


# endregion

# region 外部工具调用


def _run_ffprobe_json(args: list[str], timeout: float) -> dict[str, Any]:
    """
    执行 ffprobe 命令并解析 JSON 输出。

    参数:
        - args: 传递给 ffprobe 的命令行参数列表。
        - timeout: 超时秒数。

    功能:
        - 检查 ffprobe 是否可用。
        - 在超时、非零退出码或非法 JSON 时抛出 ExternalToolError。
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
        raise ExternalToolError(f"ffprobe 执行超时（>{timeout} 秒）。") from exc
    except OSError as exc:
        raise ExternalToolError(f"调用 ffprobe 失败：{exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"退出码 {proc.returncode}"
        raise ExternalToolError(f"ffprobe 解析失败：{detail}")

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ExternalToolError(f"ffprobe 输出不是合法 JSON：{exc}") from exc

    if not isinstance(data, dict):
        raise ExternalToolError("ffprobe 输出的 JSON 根节点不是对象。")
    return data


# endregion

# region 元数据提取辅助函数


def _is_strict_positive_int(raw: Any) -> bool:
    """
    判断值是否为严格大于 0 的整数（显式排除 bool）。

    参数:
        - raw: 待检查值。

    功能:
        - 避免 Python 中 isinstance(True, int) 为 True 引发误判。
    """
    return isinstance(raw, int) and not isinstance(raw, bool) and raw > 0


def _parse_non_negative_int(raw: Any) -> int | None:
    """
    解析大于等于 0 的整数（显式排除 bool，兼容字符串数字）。

    参数:
        - raw: 原始字段值。

    功能:
        - 用于解析 stream.index、has_b_frames、disposition 标志等非负整数字段。
        - 遇布尔值、负数或 "N/A" 等非数字字符串时返回 None。
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            value = int(text)
            return value if value >= 0 else None
        except ValueError:
            return None
    return None


def _parse_flag(disposition: Any, key: str) -> int:
    """
    安全读取 ffprobe disposition 标志位。

    参数:
        - disposition: 流的 disposition 字典或空值。
        - key: 标志名（如 attached_pic、default）。

    功能:
        - 标志值为合法整数 1 时返回 1，其余情况（含缺失、bool、非法文本）返回 0。
    """
    if not isinstance(disposition, dict):
        return 0
    parsed = _parse_non_negative_int(disposition.get(key))
    return parsed if parsed is not None else 0


def _require_valid_stream_index(stream: dict[str, Any], label: str) -> int:
    """
    校验并返回流在容器中的全局 index（非负整数，排除 bool）。

    参数:
        - stream: 流字典。
        - label: 错误提示用流名称。

    功能:
        - 若 index 缺失、为 bool、负数或非整数，抛出 InputMediaError。
    """
    index = _parse_non_negative_int(stream.get("index"))
    if index is None:
        raise InputMediaError(f"{label}缺少有效的 index 字段。")
    return index


def _select_main_video_stream(streams: list[dict[str, Any]]) -> dict[str, Any]:
    """
    从流列表中确定性地选择主视频流。

    参数:
        - streams: ffprobe 返回的 streams 列表。

    功能:
        - 先排除 codec_type != "video" 或 disposition.attached_pic == 1 的内嵌封面流。
        - 在候选流中优先选择 disposition.default == 1 的第一条流；无 default 标记时回退第一条。
        - 若不存在有效视频流，抛出 InputMediaError。
    """
    candidates = [
        stream
        for stream in streams
        if stream.get("codec_type") == "video"
        and _parse_flag(stream.get("disposition"), "attached_pic") != 1
    ]
    if not candidates:
        raise InputMediaError("输入文件中未找到有效视频流。")
    for stream in candidates:
        if _parse_flag(stream.get("disposition"), "default") == 1:
            return stream
    return candidates[0]


def _select_main_audio_stream(streams: list[dict[str, Any]]) -> dict[str, Any] | None:
    """
    从流列表中确定性地选择主音频流。

    参数:
        - streams: ffprobe 返回的 streams 列表。

    功能:
        - 在 codec_type == "audio" 的候选流中优先选择 disposition.default == 1 的第一条流；
          无 default 标记时回退第一条有效音频流；无音频返回 None。
    """
    candidates = [stream for stream in streams if stream.get("codec_type") == "audio"]
    if not candidates:
        return None
    for stream in candidates:
        if _parse_flag(stream.get("disposition"), "default") == 1:
            return stream
    return candidates[0]


def _parse_positive_int(raw: Any) -> int | None:
    """
    解析严格大于零的整数（兼容 ffprobe 字符串数字如 "48000"）。

    参数:
        - raw: 原始字段值。

    功能:
        - 排除布尔值、非整数与非正值，解析失败返回 None。
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            value = int(text)
            return value if value > 0 else None
        except ValueError:
            return None
    return None


def _extract_start_time(stream: dict[str, Any] | None) -> str | None:
    """
    提取媒体流的精确起始时间（秒，允许 0 或负值）。

    参数:
        - stream: 视频流或音频流字典；可为 None。

    功能:
        - 优先使用整型 start_pts * time_base 精确计算。
        - 缺失时回退解析 start_time；均无效时返回 None。
    """
    if stream is None:
        return None
    time_base = parse_positive_rational(stream.get("time_base"))
    start_pts = stream.get("start_pts")
    if time_base is not None and isinstance(start_pts, int) and not isinstance(start_pts, bool):
        return format_fraction(Fraction(start_pts, 1) * time_base)

    parsed_start = parse_rational(stream.get("start_time"))
    if parsed_start is not None:
        return format_fraction(parsed_start)
    return None


def _extract_rotation(video_stream: dict[str, Any]) -> int:
    """
    提取主视频流的旋转角度（整数度）。

    参数:
        - video_stream: ffprobe 返回的主视频流字典。

    功能:
        - 优先读取 side_data_list 中 Display Matrix 的 rotation 字段。
        - 若缺失，回退读取 tags.rotate 字段。
        - 未检测到旋转信息时返回 0，并将 -0 归一化为 0。
    """
    side_data_list = video_stream.get("side_data_list") or []
    for item in side_data_list:
        if isinstance(item, dict) and "rotation" in item:
            raw_rot = item.get("rotation")
            if raw_rot is not None:
                try:
                    angle = int(round(float(raw_rot)))
                    return 0 if angle == 0 else angle
                except (TypeError, ValueError):
                    pass

    tags = video_stream.get("tags") or {}
    if isinstance(tags, dict) and tags.get("rotate") is not None:
        try:
            angle = int(round(float(tags["rotate"])))
            return 0 if angle == 0 else angle
        except (TypeError, ValueError):
            pass

    return 0


def _compute_display_size(width: int, height: int, rotation: int) -> tuple[int, int]:
    """
    计算应用旋转角度后的显示宽高。

    参数:
        - width: 编码物理宽度。
        - height: 编码物理高度。
        - rotation: 旋转角度（度）。

    功能:
        - 当旋转角度为 90° 的奇数倍（如 90、-90、270、-270）时交换宽高。
        - 当前版本未对非 1:1 像素宽高比（SAR）做额外缩放。
    """
    normalized = abs(rotation) % 180
    if normalized == 90:
        return height, width
    return width, height


def _extract_duration(
    video_stream: dict[str, Any],
    fmt: dict[str, Any],
) -> tuple[Fraction, DurationSource]:
    """
    提取精确视频时长（持续时间长度，单位：秒）及其来源标识。

    参数:
        - video_stream: 主视频流字典。
        - fmt: 容器 format 字典。

    功能:
        - 优先使用 duration_ts * time_base（排除 bool 与非正值），
          来源标记为 "video_stream_duration_ts"。
        - 其次使用流级 duration，来源标记为 "video_stream_duration"。
        - 最后回退到容器 format.duration，来源标记为 "format_duration"。
        - 若均无法得到正数时长，抛出 InputMediaError。
    """
    time_base = parse_positive_rational(video_stream.get("time_base"))
    duration_ts = video_stream.get("duration_ts")
    if time_base is not None and _is_strict_positive_int(duration_ts):
        return Fraction(duration_ts, 1) * time_base, "video_stream_duration_ts"

    stream_duration = parse_positive_rational(video_stream.get("duration"))
    if stream_duration is not None:
        return stream_duration, "video_stream_duration"

    format_duration = parse_positive_rational(fmt.get("duration"))
    if format_duration is not None:
        return format_duration, "format_duration"

    raise InputMediaError("无法从输入文件中提取有效的视频时长。")


def _extract_frame_rates(
    video_stream: dict[str, Any],
) -> tuple[Fraction, str | None, str | None]:
    """
    提取主视频流帧率。

    参数:
        - video_stream: 主视频流字典。

    功能:
        - 原样保留 avg_frame_rate 与 r_frame_rate 两个字符串字段。
        - 规范帧率优先取有效正分数 avg_frame_rate，无效时回退 r_frame_rate。
    """
    raw_avg = video_stream.get("avg_frame_rate")
    raw_r = video_stream.get("r_frame_rate")
    avg_str = str(raw_avg) if raw_avg is not None else None
    r_str = str(raw_r) if raw_r is not None else None

    avg_frac = parse_positive_rational(avg_str)
    r_frac = parse_positive_rational(r_str)

    if avg_frac is not None:
        return avg_frac, avg_str, r_str
    if r_frac is not None:
        return r_frac, avg_str, r_str

    raise InputMediaError("主视频流缺少有效的 avg_frame_rate 和 r_frame_rate。")


# endregion

# region 深度 VFR 检测与帧率归类


def _extract_packet_pts(
    packets: list[dict[str, Any]],
    time_base: Fraction | None,
) -> tuple[list[tuple[Fraction, int | None]], int, bool]:
    """
    从数据包列表中提取精确 PTS（秒）及可选整型 tick 值。

    参数:
        - packets: ffprobe 返回的数据包字典列表。
        - time_base: 主视频流 time_base 分数，可为 None。

    功能:
        - 优先使用整型 pts * time_base，避免 pts_time 小数四舍五入抖动。
        - 缺失整型 pts 或 time_base 时回退解析 pts_time（ticks 记为 None）。
        - 统计缺失/无效 PTS 数据包数量，并标识是否全部使用整型 pts。
    """
    items: list[tuple[Fraction, int | None]] = []
    missing_count = 0
    all_integer_pts = time_base is not None

    for pkt in packets:
        if not isinstance(pkt, dict):
            missing_count += 1
            continue
        raw_pts = pkt.get("pts")
        if time_base is not None and isinstance(raw_pts, int) and not isinstance(raw_pts, bool):
            items.append((Fraction(raw_pts, 1) * time_base, raw_pts))
            continue
        parsed_pts_time = parse_rational(pkt.get("pts_time"))
        if parsed_pts_time is not None:
            all_integer_pts = False
            items.append((parsed_pts_time, None))
        else:
            missing_count += 1

    return items, missing_count, all_integer_pts and bool(items)


def _median_fraction(sorted_values: list[Fraction]) -> Fraction:
    """
    计算已升序排序有理数列表的中位数。

    参数:
        - sorted_values: 非空且已升序排序的 Fraction 列表。

    功能:
        - 奇数长度取中间元素，偶数长度取中间两元素的算术平均。
    """
    count = len(sorted_values)
    mid = count // 2
    if count % 2 == 1:
        return sorted_values[mid]
    return (sorted_values[mid - 1] + sorted_values[mid]) / 2


def _build_distribution(
    delta_pairs: list[tuple[Fraction, int | None]],
    max_bins: int,
) -> tuple[list[IntervalBin], int, bool]:
    """
    构建正帧间隔的频率分布分箱。

    参数:
        - delta_pairs: (interval_seconds, tick_delta) 列表。
        - max_bins: 最大保留分箱数。

    功能:
        - 统计各唯一间隔出现次数，超出 max_bins 时保留频次最高的 top-N。
        - 最终按 interval 升序输出，ratio 使用精确分数字符串。
    """
    total = len(delta_pairs)
    if total == 0:
        return [], 0, False

    counts = Counter(delta_pairs)
    unique_count = len(counts)
    truncated = unique_count > max_bins

    selected = counts.most_common(max_bins) if truncated else list(counts.items())
    selected.sort(key=lambda entry: entry[0][0])

    bins = [
        IntervalBin(
            interval=format_fraction(interval),
            ticks=ticks,
            count=count,
            ratio=format_fraction(Fraction(count, total)),
        )
        for (interval, ticks), count in selected
    ]
    return bins, unique_count, truncated


def _infer_timeline_frame_rate(
    positive_deltas: list[Fraction],
    config: ProbeConfig,
) -> tuple[str | None, str | None]:
    """
    根据正帧间隔分布归类标准时间线帧率，并返回无法归类时的原因。

    参数:
        - positive_deltas: 正帧间隔列表（单位：秒，精确 Fraction）。
        - config: 探测配置。

    功能:
        - 至少需要 2 个正间隔；取出现频次最高的间隔作为主导间隔。
        - 若主导间隔占比低于 dominant_interval_min_ratio，返回 (None, 原因)。
        - 将 1 / dominant_interval 按 timeline_fps_tolerance 匹配至标准帧率；
          失败时返回 (None, 原因)，成功时返回 (标准帧率分数字符串, None)。
    """
    if len(positive_deltas) < 2:
        return None, f"无法归类：有效正帧间隔数量为 {len(positive_deltas)}，少于最小要求 2"

    counter = Counter(positive_deltas)
    dominant_interval, dominant_count = counter.most_common(1)[0]
    if dominant_interval <= 0:
        return None, "无法归类：主导帧间隔非正值"

    dominant_ratio = Fraction(dominant_count, len(positive_deltas))
    if dominant_ratio < Fraction(str(config.dominant_interval_min_ratio)):
        return (
            None,
            f"无法归类：主导帧间隔 {format_fraction(dominant_interval)} 秒占比 "
            f"{float(dominant_ratio):.2%}，低于最小要求 {config.dominant_interval_min_ratio:.2%}",
        )

    candidate_fps = Fraction(1, 1) / dominant_interval
    matched = match_standard_frame_rate(
        candidate_fps,
        tolerance=Fraction(str(config.timeline_fps_tolerance)),
    )
    if matched is None:
        return (
            None,
            f"无法归类：主导帧率 {format_fraction(candidate_fps)} 偏离所有标准时间线帧率"
            f"（容差 {config.timeline_fps_tolerance:.2%}）",
        )
    return format_fraction(matched), None


def _analyze_pts_intervals(
    pts_entries: list[tuple[Fraction, int | None]],
    *,
    scanned_packets: int,
    missing_pts_count: int,
    time_base_str: str | None,
    has_b_frames: int,
    truncated_by_limit: bool,
    config: ProbeConfig,
) -> tuple[VfrStatus, list[str], PtsIntervalStats, str | None, str | None]:
    """
    按 PTS 排序后分析帧间隔分布，区分 cfr / mild_jitter / vfr / unknown。

    参数:
        - pts_entries: (pts_seconds, raw_pts) 列表。
        - scanned_packets: 扫描到的总数据包数量。
        - missing_pts_count: 缺失/无效 PTS 的数据包数量。
        - time_base_str: 全部采用整型 pts 时记录原始 time_base，否则为 None。
        - has_b_frames: 主视频流声明的 B 帧重排深度。
        - truncated_by_limit: 是否因 max_packets 限制截断了读取。
        - config: 探测配置。

    功能:
        - PTS 缺失率超阈值或剔除重排尾部后实际参与统计的 PTS 不足时，标明 unknown
          且 timeline_frame_rate 为 None。
        - 先按 PTS 升序排序；仅在确认截断且 has_b_frames > 0 时执行保守启发式尾部剔除
          （剔除量不超过有效 PTS 总数，不宣称覆盖所有编码器及 GOP 结构）。
        - 恒满足 analyzed_pts_count + dropped_tail_pts_count == valid_pts_count。
        - 局部采样结果仅代表已分析区间，不代表整个视频。
    """
    valid_count = len(pts_entries)
    ordered = sorted(pts_entries, key=lambda entry: entry[0])
    dropped_tail_count = 0
    if truncated_by_limit and has_b_frames > 0:
        # 保守启发式策略：实际剔除点数不超过有效 PTS 总数；
        # 不跳过剔除，防止剩余点数 < 3 时把 B 帧重排空洞误判为 VFR。
        dropped_tail_count = min(has_b_frames, valid_count)
        if dropped_tail_count > 0:
            ordered = ordered[:-dropped_tail_count]
    analyzed_count = len(ordered)

    delta_pairs: list[tuple[Fraction, int | None]] = []
    positive_deltas: list[Fraction] = []
    duplicate_count = 0
    for idx in range(len(ordered) - 1):
        cur_pts, cur_tick = ordered[idx]
        nxt_pts, nxt_tick = ordered[idx + 1]
        delta_sec = nxt_pts - cur_pts
        if delta_sec == 0:
            duplicate_count += 1
        elif delta_sec > 0:
            tick_delta = (
                nxt_tick - cur_tick if cur_tick is not None and nxt_tick is not None else None
            )
            delta_pairs.append((delta_sec, tick_delta))
            positive_deltas.append(delta_sec)

    bins, unique_count, dist_truncated = _build_distribution(
        delta_pairs,
        config.max_distribution_bins,
    )

    if scanned_packets == 0:
        stats = PtsIntervalStats(
            time_base=time_base_str,
            valid_pts_count=valid_count,
            analyzed_pts_count=0,
            dropped_tail_pts_count=0,
            missing_pts_count=missing_pts_count,
            interval_count=0,
            duplicate_pts_count=0,
            min_interval=None,
            median_interval=None,
            max_interval=None,
            max_deviation_ratio=None,
            mild_outlier_count=0,
            severe_outlier_count=0,
            unique_interval_count=0,
            distribution_truncated=False,
            distribution=[],
        )
        return (
            "unknown",
            ["无法判断：未读取到任何视频数据包"],
            stats,
            None,
            "无法判断：未读取到任何视频数据包",
        )

    missing_ratio = Fraction(missing_pts_count, scanned_packets)
    insufficient_reasons: list[str] = []
    if missing_ratio > Fraction(str(config.max_missing_pts_ratio)):
        insufficient_reasons.append(
            f"无法判断：数据包 PTS 缺失 {missing_pts_count}/{scanned_packets}"
            f"（占比 {float(missing_ratio):.2%}，超过阈值 {config.max_missing_pts_ratio:.2%}）"
        )
    if analyzed_count < config.min_pts_count:
        if dropped_tail_count > 0:
            insufficient_reasons.append(
                f"无法判断：剔除 {dropped_tail_count} 个截断重排尾部点后，"
                f"实际参与统计的 PTS 数量为 {analyzed_count}（有效 {valid_count}），"
                f"少于最小要求 {config.min_pts_count}"
            )
        else:
            insufficient_reasons.append(
                f"无法判断：实际参与统计的 PTS 数量为 {analyzed_count}，"
                f"少于最小要求 {config.min_pts_count}"
            )

    sorted_deltas = sorted(positive_deltas)
    min_interval_str = format_fraction(sorted_deltas[0]) if sorted_deltas else None
    max_interval_str = format_fraction(sorted_deltas[-1]) if sorted_deltas else None
    median_interval = _median_fraction(sorted_deltas) if sorted_deltas else None
    median_interval_str = format_fraction(median_interval) if median_interval is not None else None

    if insufficient_reasons or len(positive_deltas) < 2 or median_interval is None:
        if not insufficient_reasons and duplicate_count > 0:
            stats = PtsIntervalStats(
                time_base=time_base_str,
                valid_pts_count=valid_count,
                analyzed_pts_count=analyzed_count,
                dropped_tail_pts_count=dropped_tail_count,
                missing_pts_count=missing_pts_count,
                interval_count=len(positive_deltas),
                duplicate_pts_count=duplicate_count,
                min_interval=min_interval_str,
                median_interval=median_interval_str,
                max_interval=max_interval_str,
                max_deviation_ratio=None,
                mild_outlier_count=0,
                severe_outlier_count=0,
                unique_interval_count=unique_count,
                distribution_truncated=dist_truncated,
                distribution=bins,
            )
            dup_reason = (
                f"数据包 PTS 排序后检测到 {duplicate_count} 处重复时间戳，"
                f"且正帧间隔不足（{len(positive_deltas)} 个）"
            )
            if truncated_by_limit:
                dup_reason += f"（局部采样前 {scanned_packets} 个包，仅代表已分析区间）"
            return "vfr", [dup_reason], stats, None, f"无法判断：{dup_reason}"
        if insufficient_reasons and duplicate_count > 0:
            insufficient_reasons.append(f"附注：已分析样本中检测到 {duplicate_count} 处重复时间戳")
        if not insufficient_reasons:
            insufficient_reasons.append(
                f"无法判断：有效正帧间隔数量为 {len(positive_deltas)}，少于最小要求 2"
            )
        stats = PtsIntervalStats(
            time_base=time_base_str,
            valid_pts_count=valid_count,
            analyzed_pts_count=analyzed_count,
            dropped_tail_pts_count=dropped_tail_count,
            missing_pts_count=missing_pts_count,
            interval_count=len(positive_deltas),
            duplicate_pts_count=duplicate_count,
            min_interval=min_interval_str,
            median_interval=median_interval_str,
            max_interval=max_interval_str,
            max_deviation_ratio=None,
            mild_outlier_count=0,
            severe_outlier_count=0,
            unique_interval_count=unique_count,
            distribution_truncated=dist_truncated,
            distribution=bins,
        )
        return "unknown", insufficient_reasons, stats, None, "；".join(insufficient_reasons)

    mild_frac = Fraction(str(config.mild_jitter_threshold))
    severe_frac = Fraction(str(config.severe_vfr_threshold))
    deviations = [relative_deviation(delta, median_interval) for delta in positive_deltas]
    max_dev = max(deviations)
    severe_count = sum(1 for dev in deviations if dev > severe_frac)
    mild_count = sum(1 for dev in deviations if mild_frac < dev <= severe_frac)
    severe_ratio = severe_count / len(positive_deltas)

    stats = PtsIntervalStats(
        time_base=time_base_str,
        valid_pts_count=valid_count,
        analyzed_pts_count=analyzed_count,
        dropped_tail_pts_count=dropped_tail_count,
        missing_pts_count=missing_pts_count,
        interval_count=len(positive_deltas),
        duplicate_pts_count=duplicate_count,
        min_interval=min_interval_str,
        median_interval=median_interval_str,
        max_interval=max_interval_str,
        max_deviation_ratio=format_fraction(max_dev),
        mild_outlier_count=mild_count,
        severe_outlier_count=severe_count,
        unique_interval_count=unique_count,
        distribution_truncated=dist_truncated,
        distribution=bins,
    )

    timeline_fps, timeline_fps_reason = _infer_timeline_frame_rate(positive_deltas, config)
    reasons: list[str] = []
    status: VfrStatus = "cfr"
    scope_note = (
        f"（局部采样前 {scanned_packets} 个包，结果仅代表已分析区间，不代表整个视频）"
        if truncated_by_limit
        else ""
    )

    if duplicate_count > 0:
        status = "vfr"
        reasons.append(f"数据包 PTS 排序后检测到 {duplicate_count} 处重复时间戳{scope_note}")

    if severe_count > 0 and severe_ratio >= config.severe_outlier_ratio_threshold:
        status = "vfr"
        reasons.append(
            "检测到明显可变帧率间隔："
            f"偏差>{config.severe_vfr_threshold:.2%} 共 {severe_count}/{len(positive_deltas)}"
            f"（占比 {severe_ratio:.2%}，最大相对偏差 {float(max_dev):.2%}，"
            f"中位间隔 {format_fraction(median_interval)} 秒）{scope_note}"
        )
    elif mild_count > 0 or severe_count > 0:
        if status == "cfr":
            status = "mild_jitter"
        affected = mild_count + severe_count
        reasons.append(
            "检测到轻微帧间隔抖动："
            f"偏差>{config.mild_jitter_threshold:.2%} 共 {affected}/{len(positive_deltas)}"
            f"（最大相对偏差 {float(max_dev):.2%}，"
            f"中位间隔 {format_fraction(median_interval)} 秒）{scope_note}"
        )
    elif truncated_by_limit:
        reasons.append(
            f"局部采样前 {scanned_packets} 个包：当前结果仅代表已分析区间，不代表整个视频"
        )

    if timeline_fps_reason is not None and truncated_by_limit:
        timeline_fps_reason = f"{timeline_fps_reason}{scope_note}"

    return status, reasons, stats, timeline_fps, timeline_fps_reason


def _probe_video_packets(
    input_path: Path,
    stream_index: int,
    config: ProbeConfig,
) -> tuple[list[dict[str, Any]], bool]:
    """
    使用 ffprobe 扫描视频数据包时间戳（不解码像素帧），并返回真实截断状态。

    参数:
        - input_path: 输入视频路径。
        - stream_index: 主视频流在容器中的全局 index。
        - config: 探测配置。

    功能:
        - 仅查询 packet=pts,pts_time，不调用 -show_frames 进行解码。
        - 未设置 max_packets 时扫描全部数据包，返回 (packets, False)。
        - 设置 max_packets 时向 ffprobe 多请求 1 个哨兵包（%+#{max_packets + 1}）：
          若读到第 max_packets + 1 个包，说明仍有后续数据（truncated=True），
          并仅返回前 max_packets 个包；否则说明已完整读取（truncated=False）。
    """
    args = [
        "-select_streams",
        str(stream_index),
        "-show_entries",
        "packet=pts,pts_time",
    ]
    if config.max_packets is not None:
        args.extend(["-read_intervals", f"%+#{config.max_packets + 1}"])
    args.append(str(input_path))

    payload = _run_ffprobe_json(args, timeout=config.timeout)
    packets = payload.get("packets")
    if not isinstance(packets, list):
        raise ExternalToolError("ffprobe 数据包输出缺少 packets 列表。")
    if config.max_packets is None:
        return packets, False
    if len(packets) > config.max_packets:
        return packets[: config.max_packets], True
    return packets, False


# endregion

# region 核心探测与输出入口


def _detect_header_vfr(
    avg_str: str | None,
    r_str: str | None,
    ratio_threshold: float,
) -> list[str]:
    """
    基于流头帧率字段判断是否明显可变帧率。

    参数:
        - avg_str: 原始 avg_frame_rate 字符串。
        - r_str: 原始 r_frame_rate 字符串。
        - ratio_threshold: 相对偏差阈值。

    功能:
        - 比较 r_frame_rate 与 avg_frame_rate，超过阈值时返回原因说明。
    """
    avg_frac = parse_positive_rational(avg_str)
    r_frac = parse_positive_rational(r_str)
    if avg_frac is None or r_frac is None:
        return []

    deviation = relative_deviation(avg_frac, r_frac)
    if deviation > Fraction(str(ratio_threshold)):
        return [
            "流头帧率不一致："
            f"avg_frame_rate={format_fraction(avg_frac)} 与 "
            f"r_frame_rate={format_fraction(r_frac)} 相对偏差 "
            f"{float(deviation):.2%}（阈值 {ratio_threshold:.2%}）"
        ]
    return []


def probe_video(input_path: str | Path, config: ProbeConfig | None = None) -> VideoMetadata:
    """
    探测单个视频文件的元数据、帧间隔分布及 VFR 状态。

    参数:
        - input_path: 输入视频路径。
        - config: 可选探测配置；未传时使用默认配置（深度 VFR 检测开启并扫描全部数据包）。

    功能:
        - 校验路径与配置参数。
        - 读取流元数据、旋转角度、显示宽高、编码、帧率、音频采样率/声道数与音视频起始时间。
        - 结合流头帧率对比及可选数据包级 PTS 排序间隔分析生成 VideoMetadata。
    """
    cfg = config or ProbeConfig()
    cfg.validate()

    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise InputMediaError(f"输入文件不存在：{path}")
    if not path.is_file():
        raise InputMediaError(f"输入路径不是文件：{path}")

    meta_json = _run_ffprobe_json(
        ["-show_format", "-show_streams", str(path)],
        timeout=cfg.timeout,
    )
    streams = meta_json.get("streams")
    fmt = meta_json.get("format") or {}
    if not isinstance(streams, list):
        raise ExternalToolError("ffprobe 输出缺少 streams 列表。")
    if not isinstance(fmt, dict):
        raise ExternalToolError("ffprobe 输出的 format 字段格式异常。")

    video_stream = _select_main_video_stream(streams)
    audio_stream = _select_main_audio_stream(streams)
    video_stream_index = _require_valid_stream_index(video_stream, "主视频流")
    audio_stream_index = (
        _require_valid_stream_index(audio_stream, "主音频流") if audio_stream is not None else None
    )

    raw_width = video_stream.get("width")
    raw_height = video_stream.get("height")
    if not _is_strict_positive_int(raw_width) or not _is_strict_positive_int(raw_height):
        raise InputMediaError("主视频流缺少有效的分辨率信息。")

    video_codec = video_stream.get("codec_name")
    if not video_codec or not isinstance(video_codec, str):
        raise InputMediaError("主视频流缺少有效的编码信息。")

    coded_width = _parse_positive_int(video_stream.get("coded_width"))
    coded_height = _parse_positive_int(video_stream.get("coded_height"))
    raw_pix_fmt = video_stream.get("pix_fmt")
    pixel_format = (
        raw_pix_fmt.strip() if isinstance(raw_pix_fmt, str) and raw_pix_fmt.strip() else None
    )

    rotation = _extract_rotation(video_stream)
    display_width, display_height = _compute_display_size(raw_width, raw_height, rotation)
    duration, duration_source = _extract_duration(video_stream, fmt)
    container_duration_frac = parse_positive_rational(fmt.get("duration"))
    container_duration = (
        format_fraction(container_duration_frac) if container_duration_frac is not None else None
    )
    frame_rate, avg_str, r_str = _extract_frame_rates(video_stream)
    video_start_time = _extract_start_time(video_stream)

    has_audio = audio_stream is not None
    audio_codec = (
        str(audio_stream["codec_name"])
        if audio_stream is not None and audio_stream.get("codec_name")
        else None
    )
    audio_sample_rate = (
        _parse_positive_int(audio_stream.get("sample_rate")) if audio_stream is not None else None
    )
    audio_channels = (
        _parse_positive_int(audio_stream.get("channels")) if audio_stream is not None else None
    )
    audio_start_time = _extract_start_time(audio_stream)

    header_reasons = _detect_header_vfr(avg_str, r_str, cfg.vfr_ratio_threshold)
    vfr_reasons = list(header_reasons)
    vfr_status: VfrStatus = "vfr" if header_reasons else "unknown"
    timeline_frame_rate: str | None = None
    timeline_frame_rate_reason: str | None = None
    interval_stats: PtsIntervalStats | None = None

    deep_vfr_checked = False
    scanned_packets = 0
    scan_mode: ScanMode = "disabled"
    scan_truncated = False
    if cfg.deep_vfr:
        packets, truncated = _probe_video_packets(path, video_stream_index, cfg)
        scanned_packets = len(packets)
        deep_vfr_checked = True
        scan_truncated = truncated
        scan_mode = "sampled" if truncated else "full"

        time_base = parse_positive_rational(video_stream.get("time_base"))
        pts_entries, missing_pts_count, all_int_pts = _extract_packet_pts(packets, time_base)
        time_base_str = (
            format_fraction(time_base) if all_int_pts and time_base is not None else None
        )
        has_b_frames = _parse_non_negative_int(video_stream.get("has_b_frames")) or 0
        # 仅在确实读到第 max_packets + 1 个哨兵包（truncated=True）时，
        # 才在 _analyze_pts_intervals 中执行基于 has_b_frames 的保守启发式尾部剔除。

        (
            deep_status,
            deep_reasons,
            interval_stats,
            timeline_frame_rate,
            timeline_frame_rate_reason,
        ) = _analyze_pts_intervals(
            pts_entries=pts_entries,
            scanned_packets=scanned_packets,
            missing_pts_count=missing_pts_count,
            time_base_str=time_base_str,
            has_b_frames=has_b_frames,
            truncated_by_limit=truncated,
            config=cfg,
        )
        vfr_reasons.extend(deep_reasons)
        # 区分流头 VFR 异常证据与深度检测结论：流头已明显不一致时保留 vfr，
        # 同时在 vfr_reasons 中保留深度检测的 unknown 或采样说明，避免静默丢弃证据。
        vfr_status = "vfr" if header_reasons else deep_status
    else:
        timeline_frame_rate_reason = "无法判断：已关闭深度 PTS 检测，无法根据帧间隔归类标准帧率"
        if not header_reasons:
            vfr_reasons.append("无法判断：已关闭深度 PTS 检测，仅靠流头无法排除可变帧率")

    return VideoMetadata(
        path=str(path),
        video_stream_index=video_stream_index,
        audio_stream_index=audio_stream_index,
        duration=format_fraction(duration),
        duration_source=duration_source,
        container_duration=container_duration,
        width=raw_width,
        height=raw_height,
        coded_width=coded_width,
        coded_height=coded_height,
        pixel_format=pixel_format,
        rotation=rotation,
        display_width=display_width,
        display_height=display_height,
        frame_rate=format_fraction(frame_rate),
        timeline_frame_rate=timeline_frame_rate,
        timeline_frame_rate_reason=timeline_frame_rate_reason,
        avg_frame_rate=avg_str,
        r_frame_rate=r_str,
        video_codec=video_codec,
        video_start_time=video_start_time,
        has_audio=has_audio,
        audio_codec=audio_codec,
        audio_sample_rate=audio_sample_rate,
        audio_channels=audio_channels,
        audio_start_time=audio_start_time,
        vfr_status=vfr_status,
        suspected_vfr=vfr_status == "vfr",
        scan_mode=scan_mode,
        scan_truncated=scan_truncated,
        deep_vfr_checked=deep_vfr_checked,
        scanned_packets=scanned_packets,
        vfr_reasons=vfr_reasons,
        pts_interval_stats=interval_stats,
    )


def write_probe_output(
    metadata: VideoMetadata,
    output_path: str | Path,
    input_path: str | Path,
    overwrite: bool = False,
) -> Path:
    """
    将探测结果 JSON 写入目标文件，并执行防覆盖校验。

    参数:
        - metadata: 探测结果对象。
        - output_path: 目标 JSON 文件路径。
        - input_path: 原始输入视频路径，用于禁止覆盖源素材。
        - overwrite: 目标文件已存在时是否允许覆盖，默认 False。

    功能:
        - 禁止将输出写入输入视频路径。
        - 默认拒绝覆盖已存在文件，父目录不存在时自动创建。
    """
    src = Path(input_path).expanduser().resolve()
    dst = Path(output_path).expanduser().resolve()
    if dst == src:
        raise OutputConflictError("输出路径不能与输入视频路径相同，禁止覆盖原始素材。")
    if dst.exists() and not overwrite:
        raise OutputConflictError(f"输出文件已存在：{dst}（如需覆盖请显式传入 --overwrite）。")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(metadata.to_json() + "\n", encoding="utf-8")
    return dst


# endregion
