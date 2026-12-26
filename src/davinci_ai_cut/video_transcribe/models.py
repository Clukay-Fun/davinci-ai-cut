"""
描述: video_transcribe 模块数据结构、参数校验与下游可用性校验契约。
主要功能:
    - 定义版本化 transcript.json（schema_version="1.0"）的完整数据结构。
    - 严格禁用 NaN/Infinity 的 JSON 序列化（allow_nan=False）。
    - 区分原始 ASR 浮点时间值与微秒定标量化后的 Fraction 时间字符串（1/1000000 秒）。
    - 区分容器时间映射可靠性（time_mapping.mappable）与 ASR 时间戳可用性
      （usability.asr_timestamps_usable），提供下游显式阻断校验接口。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from davinci_ai_cut.common.errors import DavinciAiCutError, InputMediaError
from davinci_ai_cut.common.time_math import format_fraction

# region 常量与类型别名

SCHEMA_VERSION = "1.1"
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_HASH_CHUNK_BYTES = 1024 * 1024
# 微秒定标量化因子：Fraction 仅保证后续换算不引入额外漂移，
# 从 float 转为微秒 Fraction 属于明确的量化转换，不提升模型原生 60ms 分辨率。
QUANTIZATION_SCALE = 1_000_000
QUANTIZATION_UNIT = "1/1000000"

TimeMappingStatus = Literal[
    "mapped_linear",
    "unmapped_missing_start_time",
    "unmapped_audio_pts_discontinuity",
    "unmapped_audio_pts_missing",
    "unmapped_edit_list_unsupported",
    "unmapped_unknown",
]

UsabilityStatus = Literal[
    "usable",
    "unusable_time_mapping",
    "unusable_asr_timestamps",
    "unusable_no_speech_region",
    "unusable_incomplete_coverage",
    "unusable_both",
]

ChunkSplitMode = Literal["natural", "low_energy_split", "forced_split"]


class TranscriptUnusableError(DavinciAiCutError):
    """
    转录结果不可用于自动剪辑的异常类。

    功能:
        - 供下游模块在检测到时间映射不可靠或关键 ASR 时间戳异常时显式阻断。
    """


# endregion

# region 数值与时间转换辅助函数


def _is_real_number(value: Any) -> bool:
    """
    判断值是否为实数（显式排除 bool）。

    参数:
        - value: 待校验值。

    功能:
        - 防止 bool 被误判为 int/float 参数。
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def serialize_raw_float(value: Any) -> float | str | None:
    """
    将原始 ASR 浮点时间戳转为可安全 JSON 序列化的表示。

    参数:
        - value: 原始时间戳值。

    功能:
        - 有限数值原样返回 float。
        - NaN / +Inf / -Inf 转换为字符串 "NaN" / "Infinity" / "-Infinity"。
        - None 或无法解析为数字的值返回 None（或保留字符串表示供诊断）。
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        fval = float(value)
        if math.isnan(fval):
            return "NaN"
        if math.isinf(fval):
            return "Infinity" if fval > 0 else "-Infinity"
        return fval
    return str(value)


def quantize_seconds_to_fraction(value: Any) -> Fraction | None:
    """
    将有限浮点秒数按微秒定标量化为精确 Fraction。

    参数:
        - value: 原始秒数（int/float）。

    功能:
        - 仅接受有限实数（排除 bool、NaN、Infinity）。
        - 量化精度为 1/1000000 秒，防止二进制浮点尾数膨胀分母。
        - 注意：本函数执行的是显式量化转换，并非完全无舍入误差。
    """
    if not _is_real_number(value):
        return None
    fval = float(value)
    if not math.isfinite(fval):
        return None
    micros = round(fval * QUANTIZATION_SCALE)
    return Fraction(micros, QUANTIZATION_SCALE)


def ms_to_fraction(ms: int | float) -> Fraction:
    """
    将毫秒数转换为精确 Fraction 秒值（用于参数阈值与采样窗口）。

    参数:
        - ms: 毫秒数值。

    功能:
        - 整数毫秒直接构造 Fraction(ms, 1000)；浮点毫秒通过字符串构造避免尾数误差。
    """
    if isinstance(ms, int) and not isinstance(ms, bool):
        return Fraction(ms, 1000)
    return Fraction(str(ms)) / Fraction(1000, 1)


def sample_index_to_fraction(sample_index: int, sample_rate: int) -> Fraction:
    """
    将采样索引精确转换为秒值 Fraction。

    参数:
        - sample_index: 非负采样索引。
        - sample_rate: 采样率（Hz，严格大于 0）。

    功能:
        - 返回 sample_index / sample_rate 的精确有理数。
    """
    if sample_rate <= 0:
        raise ValueError("sample_rate 必须大于 0。")
    return Fraction(sample_index, sample_rate)


def format_optional_fraction(value: Fraction | None) -> str | None:
    """
    将可选 Fraction 格式化为分数字符串，None 保持为 None。

    参数:
        - value: 可选精确有理数。

    功能:
        - 统一输出约分后的 "分子/分母" 或 None。
    """
    return format_fraction(value) if value is not None else None


# endregion

# region 配置与数据契约定义


@dataclass(frozen=True)
class TranscribeConfig:
    """
    video_transcribe 运行配置与参数阈值。

    参数:
        - model_dir: 显式指定的 SenseVoice 模型目录；None 时回退环境变量。
        - language: 识别语种代码，默认 "zh"。
        - num_threads: CPU 推理线程数，默认 2。
        - timeout: 单次外部工具（ffmpeg/ffprobe）超时时间（秒），默认 60.0。
        - rms_window_ms: RMS 能量窗口长度（毫秒），默认 20。
        - rms_min_threshold: RMS 能量绝对下限阈值，默认 0.004。
        - rms_p95_ratio: RMS 相对 95 分位能量比例，默认 0.10。
        - min_silence_ms: 合并相邻语音区域的最小静音间隙（毫秒），默认 200。
        - chunk_max_ms: 核心语音区域合并目标上限（毫秒），默认 20000。
        - chunk_pad_ms: 切片前后上下文填充长度（毫秒），默认 300。
        - hard_input_max_ms: 送入 ASR 模型的实际音频硬上限（毫秒，含上下文填充），默认 22000。
        - split_search_ms: 超长连续语音在目标切点前搜索低能量谷底的窗口（毫秒），默认 2000。
        - boundary_conflict_window_ms: 相邻分段归属界线两侧冲突诊断邻域（毫秒），默认 120。
        - pts_gap_threshold_ms: 单次音频包 PTS 间隙/重叠阈值（毫秒），默认 5.0。
        - pts_drift_threshold_ms: 累计净偏移与中途最大绝对漂移阈值（毫秒），默认 10.0。
        - max_missing_audio_pts_ratio: 允许的音频包 PTS 缺失最大比例，默认 0.0。

    功能:
        - 集中管理所有可调阈值，并在 validate() 中拦截非法与极端冲突配置。
    """

    model_dir: str | None = None
    language: str = "zh"
    num_threads: int = 2
    timeout: float = 60.0
    rms_window_ms: int = 20
    rms_min_threshold: float = 0.004
    rms_p95_ratio: float = 0.10
    min_silence_ms: int = 200
    chunk_max_ms: int = 20_000
    chunk_pad_ms: int = 300
    hard_input_max_ms: int = 22_000
    split_search_ms: int = 2_000
    boundary_conflict_window_ms: int = 120
    pts_gap_threshold_ms: float = 5.0
    pts_drift_threshold_ms: float = 10.0
    max_missing_audio_pts_ratio: float = 0.0

    def validate(self) -> None:
        """
        校验所有配置参数合法性与约束一致性。

        功能:
            - 拒绝 bool、非有限值、负数、阈值倒挂及导致核心分段长度为非正数的极端配置。
        """
        if not isinstance(self.language, str) or not self.language.strip():
            raise InputMediaError("language 必须为非空字符串。")
        if isinstance(self.num_threads, bool) or not isinstance(self.num_threads, int):
            raise InputMediaError("num_threads 必须为整数。")
        if self.num_threads < 1:
            raise InputMediaError("num_threads 必须大于等于 1。")
        if (
            not _is_real_number(self.timeout)
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise InputMediaError("timeout 必须为大于 0 的有限数字。")
        if (
            isinstance(self.rms_window_ms, bool)
            or not isinstance(self.rms_window_ms, int)
            or self.rms_window_ms < 1
        ):
            raise InputMediaError("rms_window_ms 必须为大于等于 1 的整数。")
        if (
            not _is_real_number(self.rms_min_threshold)
            or not math.isfinite(self.rms_min_threshold)
            or self.rms_min_threshold <= 0
        ):
            raise InputMediaError("rms_min_threshold 必须为大于 0 的有限数字。")
        if (
            not _is_real_number(self.rms_p95_ratio)
            or not math.isfinite(self.rms_p95_ratio)
            or not 0 < self.rms_p95_ratio <= 1
        ):
            raise InputMediaError("rms_p95_ratio 必须在 (0, 1] 范围内。")
        if (
            isinstance(self.min_silence_ms, bool)
            or not isinstance(self.min_silence_ms, int)
            or self.min_silence_ms < 0
        ):
            raise InputMediaError("min_silence_ms 必须为大于等于 0 的整数。")
        if (
            isinstance(self.chunk_max_ms, bool)
            or not isinstance(self.chunk_max_ms, int)
            or self.chunk_max_ms < 100
        ):
            raise InputMediaError("chunk_max_ms 必须为大于等于 100 的整数。")
        if (
            isinstance(self.chunk_pad_ms, bool)
            or not isinstance(self.chunk_pad_ms, int)
            or self.chunk_pad_ms < 0
        ):
            raise InputMediaError("chunk_pad_ms 必须为大于等于 0 的整数。")
        if (
            isinstance(self.hard_input_max_ms, bool)
            or not isinstance(self.hard_input_max_ms, int)
            or self.hard_input_max_ms < 100
        ):
            raise InputMediaError("hard_input_max_ms 必须为大于等于 100 的整数。")
        usable_core_ms = self.hard_input_max_ms - 2 * self.chunk_pad_ms
        if usable_core_ms < 100:
            raise InputMediaError(
                "hard_input_max_ms 减去双侧 chunk_pad_ms 后剩余可用核心长度必须 >= 100ms"
                f"（当前：{usable_core_ms}ms）。"
            )
        if (
            isinstance(self.split_search_ms, bool)
            or not isinstance(self.split_search_ms, int)
            or self.split_search_ms < 0
        ):
            raise InputMediaError("split_search_ms 必须为大于等于 0 的整数。")
        if (
            isinstance(self.boundary_conflict_window_ms, bool)
            or not isinstance(self.boundary_conflict_window_ms, int)
            or self.boundary_conflict_window_ms < 0
        ):
            raise InputMediaError("boundary_conflict_window_ms 必须为大于等于 0 的整数。")
        if (
            not _is_real_number(self.pts_gap_threshold_ms)
            or not math.isfinite(self.pts_gap_threshold_ms)
            or self.pts_gap_threshold_ms < 0
        ):
            raise InputMediaError("pts_gap_threshold_ms 必须为大于等于 0 的有限数字。")
        if (
            not _is_real_number(self.pts_drift_threshold_ms)
            or not math.isfinite(self.pts_drift_threshold_ms)
            or self.pts_drift_threshold_ms < 0
        ):
            raise InputMediaError("pts_drift_threshold_ms 必须为大于等于 0 的有限数字。")
        if (
            not _is_real_number(self.max_missing_audio_pts_ratio)
            or not math.isfinite(self.max_missing_audio_pts_ratio)
            or not 0 <= self.max_missing_audio_pts_ratio <= 1
        ):
            raise InputMediaError("max_missing_audio_pts_ratio 必须在 [0, 1] 范围内。")


@dataclass(frozen=True)
class SourceInfo:
    """
    输入媒体源信息（来自 video_probe 实时探测与源文件身份快照）。

    参数:
        - path: 输入视频绝对路径（仅运行时填写，不含硬编码个人路径）。
        - video_stream_index: 主视频流全局索引。
        - audio_stream_index: 主音频流全局索引。
        - video_codec: 主视频编码名称。
        - audio_codec: 主音频编码名称；缺失为 None。
        - video_start_time: 主视频起始时间（秒，精确分数字符串）；缺失为 None。
        - audio_start_time: 主音频起始时间（秒，精确分数字符串）；缺失为 None。
        - audio_sample_rate: 源音频采样率（Hz）；缺失为 None。
        - audio_channels: 源音频声道数；缺失为 None。
        - source_file_sha256: 原始输入视频完整内容的 64 位小写十六进制 SHA-256 摘要。
        - file_size_bytes: 原始输入视频字节大小（非负整数，非 bool）。

    功能:
        - 记录输入文件身份指纹及流级起始时间基准。
    """

    path: str
    video_stream_index: int
    audio_stream_index: int
    video_codec: str
    audio_codec: str | None
    video_start_time: str | None
    audio_start_time: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    source_file_sha256: str
    file_size_bytes: int


@dataclass(frozen=True)
class SourceFileSnapshot:
    """
    原始输入视频文件在单次读取时的身份快照（用于并发修改防护）。

    参数:
        - path: 规范化后的源文件路径。
        - sha256: 64 位小写十六进制 SHA-256 摘要。
        - file_size_bytes: 文件字节大小。
        - st_dev: 文件所在设备编号。
        - st_ino: 文件 inode 编号。
        - st_mtime_ns: 文件纳秒级修改时间。

    功能:
        - 支撑转录处理前后及下游身份校验时的并发修改/替换检测。
    """

    path: Path
    sha256: str
    file_size_bytes: int
    st_dev: int
    st_ino: int
    st_mtime_ns: int


@dataclass(frozen=True)
class EngineInfo:
    """
    单一 ASR 引擎与模型运行配置信息。

    参数:
        - name: 引擎逻辑名称，固定 "sensevoice"。
        - backend: 推理绑定库名，固定 "sherpa-onnx"。
        - backend_version: 实际运行库版本字符串。
        - model_id: 模型标识名（取模型目录名，不含个人绝对路径）。
        - model_files_sha256: 关键模型文件 SHA256 映射。
        - provider: 推理设备，默认 "cpu"。
        - language: 识别语种代码。
        - num_threads: CPU 线程数。
        - use_itn: 是否启用逆文本规整，固定 False。
        - model_loaded: 本次运行是否实际加载了模型（全静音可跳过推理）。
        - model_load_ms: 模型加载耗时（毫秒）；未加载时为 None。

    功能:
        - 提供完整可审计的引擎与模型元数据，不含任何用户绝对路径。
    """

    name: str
    backend: str
    backend_version: str
    model_id: str
    model_files_sha256: dict[str, str]
    provider: str
    language: str
    num_threads: int
    use_itn: bool
    model_loaded: bool
    model_load_ms: float | None


@dataclass(frozen=True)
class AudioInfo:
    """
    统一提取的 16kHz 单声道 PCM16 WAV 音频元数据。

    参数:
        - sample_rate: 采样率（Hz），固定 16000。
        - channels: 声道数，固定 1。
        - sample_width_bytes: 位宽字节数，固定 2。
        - sample_count: 实际采样帧总数。
        - duration: 精确 WAV 时长（sample_count / sample_rate 分数秒字符串）。
        - extracted_audio_origin: 提取音频第 0 采样对应的源时间原点（分数秒）；不可靠为 None。
        - tail_duration_diff: WAV 时长减源音轨声明时长（分数秒）；无法计算为 None。
          注意：不做“小于一帧必为 AAC 尾部填充”的武断断言。
        - tail_duration_diff_note: 对时长差的保守说明。

    功能:
        - 明确区分 WAV 采样时间与容器/流时间。
    """

    sample_rate: int
    channels: int
    sample_width_bytes: int
    sample_count: int
    duration: str
    extracted_audio_origin: str | None
    tail_duration_diff: str | None
    tail_duration_diff_note: str | None


@dataclass(frozen=True)
class TimeMapping:
    """
    音频 PTS 连续性审计与线性时间映射状态。

    参数:
        - mappable: 是否允许使用线性公式将 WAV 相对时间映射至视频相对时间。
        - status: 映射状态枚举。
        - formula: 映射公式说明字符串。
        - video_offset: extracted_audio_origin - video_start_time（精确分数秒）；不可映射为 None。
        - discontinuity_threshold: 单次间隙判定阈值（分数秒）。
        - drift_threshold: 累计净偏移/中途最大绝对漂移阈值（分数秒）。
        - max_missing_pts_ratio: 允许的 PTS 缺失比例。
        - packet_count: 扫描到的音频数据包总数。
        - missing_pts_count: 缺失或无效 PTS 的数据包数。
        - missing_duration_count: 缺失或无效 duration 的数据包数。
        - regression_count: PTS 倒退次数。
        - max_positive_gap: 最大正向空洞（分数秒）。
        - max_negative_overlap: 最大负向重叠（分数秒，非正数）。
        - max_abs_cumulative_drift: 扫描过程中最大绝对累计偏移（分数秒，防正负抵消）。
        - final_net_drift: 扫描结束时的累计净偏移（分数秒）。
        - priming_skip_samples: 首包声明的 Skip Samples 数；缺失为 None。
        - priming_consistent_with_start_pts: 单位换算后 priming 是否与流 start_pts 闭合一致；
          非适用编码或无数据时为 None。
        - edit_list_status: edit list（elst）检查状态说明。
        - scan_complete: 本次音频包扫描是否完整无报错。
        - discontinuity_events: 异常事件明细列表（最多保留前若干条用于审计）。
        - reason: 不可映射时的明确中文原因；可映射时为 None。

    功能:
        - 为下游模块提供可验证的容器/流级时间映射可靠性依据。
    """

    mappable: bool
    status: TimeMappingStatus
    formula: str
    video_offset: str | None
    discontinuity_threshold: str
    drift_threshold: str
    max_missing_pts_ratio: float
    packet_count: int
    missing_pts_count: int
    missing_duration_count: int
    regression_count: int
    max_positive_gap: str | None
    max_negative_overlap: str | None
    max_abs_cumulative_drift: str | None
    final_net_drift: str | None
    priming_skip_samples: int | None
    priming_consistent_with_start_pts: bool | None
    edit_list_status: str
    scan_complete: bool
    discontinuity_events: list[dict[str, Any]] = field(default_factory=list)
    reason: str | None = None


@dataclass(frozen=True)
class UsabilityInfo:
    """
    转录结果对自动剪辑工作流的技术准入可用性状态。

    参数:
        - status: 综合状态枚举（usable / unusable_time_mapping / unusable_asr_timestamps /
          unusable_no_speech_region / unusable_incomplete_coverage / unusable_both）。
        - time_mapping_mappable: 容器与流级时间映射是否可靠。
        - asr_timestamps_usable: ASR 原生 token 时间戳是否可用于自动剪辑。
        - usable_for_auto_cut: 仅当时间映射可靠、ASR 时间戳有效、存在可用语音区域
          （或非空兜底转录）且非零音频输入/ownership 覆盖审计完整时为 True。
          注意：True 仅表示满足当前技术准入条件，不保证 ASR 识别文本准确，
          也不保证所有 token 都是真实语音。
        - reasons: 不可用原因明细列表。

    功能:
        - 严格区分容器时间映射失败、ASR 时间戳异常、无可用语音区域与覆盖审计失败（约束 C03/C04）。
    """

    status: UsabilityStatus
    time_mapping_mappable: bool
    asr_timestamps_usable: bool
    usable_for_auto_cut: bool
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CoverageInfo:
    """
    基于整数采样半开区间的实际 ASR 输入覆盖与 token ownership 一致性审计摘要。

    参数:
        - total_sample_count: 提取 WAV 音频总采样数。
        - nonzero_sample_count: 音频中非零 PCM 采样总数（允许 -0.0 计作 0）。
        - covered_input_sample_count: 所有 chunk 实际输入区间并集覆盖的采样数。
        - uncovered_nonzero_sample_count: 未被任何 chunk 实际输入覆盖的非零采样数。
        - ownership_mismatch_nonzero_sample_count: 位于某 chunk ownership 窗内、
          但未进入该 chunk 自身实际输入区间的非零采样数。
        - input_coverage_complete: uncovered_nonzero_sample_count == 0。
        - ownership_coverage_complete: ownership_mismatch_nonzero_sample_count == 0
          且 ownership 规划无空洞、无重叠、边界合法。
        - nonzero_coverage_complete: 输入覆盖完整且 ownership 一致性完整。
        - full_audio_fallback_used: 是否触发整段无 RMS 区域全音频兜底。
        - gap_fallback_chunk_count: 未覆盖非零间隙补盲分段数量。
        - gap_fallback_input_sample_count: 所有补盲 chunk 实际输入区间并集采样数。
        - gap_fallback_input_duration: 补盲实际输入并集时长（精确分数秒）。
        - fallback_token_count: 归属自兜底或补盲分段的顶层 token 数量。
        - has_fallback_source_tokens: 是否存在兜底或补盲来源 token。
        - uncovered_nonzero_ranges_preview: 未覆盖非零区间采样预览（正常为空）。
        - ownership_mismatch_ranges_preview: ownership 与输入不一致非零区间预览（正常为空）。
        - rms_diagnostics: 轻量 RMS 检测诊断摘要（不序列化逐窗序列）。

    功能:
        - 为下游模块提供无需解析中文 warning 的机读覆盖与补盲来源依据。
        - 补盲区域仅表示不确定音频，不得整体作为确定语音保护区间。
    """

    total_sample_count: int
    nonzero_sample_count: int
    covered_input_sample_count: int
    uncovered_nonzero_sample_count: int
    ownership_mismatch_nonzero_sample_count: int
    input_coverage_complete: bool
    ownership_coverage_complete: bool
    nonzero_coverage_complete: bool
    full_audio_fallback_used: bool
    gap_fallback_chunk_count: int
    gap_fallback_input_sample_count: int
    gap_fallback_input_duration: str
    fallback_token_count: int
    has_fallback_source_tokens: bool
    uncovered_nonzero_ranges_preview: list[dict[str, Any]] = field(default_factory=list)
    ownership_mismatch_ranges_preview: list[dict[str, Any]] = field(default_factory=list)
    rms_diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SpeechRegion:
    """
    基于 RMS 检测的声学语音区域（仅用于 ASR 分段辅助，非 ASR 原生时间戳）。

    参数:
        - region_id: 区域序号（从 0 开始）。
        - start_time: 区域起点（wav_relative，精确分数秒）。
        - end_time: 区域终点（wav_relative，精确分数秒）。
        - coordinate_base: 坐标基准，固定 "wav_relative"。
        - method: 检测方法标识。
        - chunk_id: 归属的 ASR 输入分段 ID。

    功能:
        - 保留声学检测边界，与 ASR 原生 token 时间点严格分离。
    """

    region_id: int
    start_time: str
    end_time: str
    coordinate_base: str
    method: str
    chunk_id: int


@dataclass(frozen=True)
class ChunkTokenRaw:
    """
    单个 ASR 分段输出的原始 token 记录（无损审计，不因去重而丢失）。

    参数:
        - raw_index: 该分段内原始 token 下标。
        - text: 原始 token 文本。
        - native_timestamp_raw: 模型返回的原始浮点秒数（非有限值序列化为字符串）。
        - native_timestamp: 微秒定标量化后的分段内相对秒数 Fraction 字符串；无效为 None。
        - native_end_time: 原生 token 结束时间；本模型 durations 为空时固定为 None。
        - wav_relative_time: 叠加实际填充输入起点后的 WAV 相对时间（Fraction 字符串）；无效为 None。
        - is_multi_char: 去空白后码点数是否大于 1。
        - is_empty: 去空白后是否为空字符串。
        - flags: 该 token 触发的异常或诊断标签列表。
        - ownership_kept: 是否被纳入顶层 tokens 集合。
        - ownership_reason: 保留或排除原因说明。

    功能:
        - 保证所有分段原生识别结果均可无损追溯。
    """

    raw_index: int
    text: str
    native_timestamp_raw: float | str | None
    native_timestamp: str | None
    native_end_time: str | None
    wav_relative_time: str | None
    is_multi_char: bool
    is_empty: bool
    flags: list[str] = field(default_factory=list)
    ownership_kept: bool = True
    ownership_reason: str = "in_ownership_window"


@dataclass(frozen=True)
class ChunkRecord:
    """
    单个 ASR 输入分段记录。

    参数:
        - chunk_id: 分段编号（从 0 开始）。
        - core_start_time: 核心语音区域起点（wav_relative，精确分数秒）。
        - core_end_time: 核心语音区域终点（wav_relative，精确分数秒）。
        - input_start_time: 含上下文填充的实际送入模型起点（精确分数秒）。
        - input_end_time: 含上下文填充的实际送入模型终点（精确分数秒）。
        - input_duration: 实际送入模型音频长度（精确分数秒）。
        - input_sample_start: 实际切片起始采样索引（含）。
        - input_sample_end: 实际切片结束采样索引（不含）。
        - ownership_start_time: 归属窗左界（含，精确分数秒）。
        - ownership_end_time: 归属窗右界（非末段不含、末段含，精确分数秒）。
        - ownership_right_inclusive: 归属窗右界是否闭合（仅末段 True）。
        - split_mode: 分段来源（natural / low_energy_split / forced_split）。
        - raw_text: 模型对该分段返回的原始文本。
        - raw_durations_present: 原生 result.durations 是否非空。
        - raw_durations_count: 原生 result.durations 实际元素数量。
        - timestamp_quantization: 浮点到 Fraction 的量化精度说明。
        - infer_ms: 该分段推理耗时（毫秒）。
        - raw_tokens: 无损保留的原始 token 列表。
        - warnings: 该分段诊断与异常说明列表。
        - region_methods: 该分段关联的区域规划来源标识列表（如正常 RMS / 全音频兜底 / 间隙补盲）。
        - is_fallback: 是否源自全音频兜底或未覆盖间隙补盲分段。
          注意：region_methods 与 is_fallback 仅表示分段来源标记，不是幻觉判定，
          也不是逐采样点的确定语音分类；不得据此自动删除 token。

    功能:
        - 完整记录核心区域、填充输入区域、归属窗和原始推理结果。
    """

    chunk_id: int
    core_start_time: str
    core_end_time: str
    input_start_time: str
    input_end_time: str
    input_duration: str
    input_sample_start: int
    input_sample_end: int
    ownership_start_time: str
    ownership_end_time: str
    ownership_right_inclusive: bool
    split_mode: ChunkSplitMode
    raw_text: str
    raw_durations_present: bool
    raw_durations_count: int
    timestamp_quantization: str
    infer_ms: float
    raw_tokens: list[ChunkTokenRaw] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    region_methods: list[str] = field(default_factory=list)
    is_fallback: bool = False


@dataclass(frozen=True)
class TokenRecord:
    """
    顶层整合后的 token 时间点记录。

    参数:
        - token_id: 顶层序号（从 0 开始）。
        - chunk_id: 归属来源分段编号。
        - text: 原始 token 文本。
        - native_timestamp_raw: 分段内原始浮点秒数（非有限值保存为字符串）。
        - native_timestamp: 分段内量化后的 Fraction 秒字符串；无效为 None。
        - wav_relative_time: 相对统一 WAV 第 0 采样的 Fraction 秒字符串；无效为 None。
        - video_relative_time: 映射后的视频相对 Fraction 秒字符串；不可映射或无效为 None。
        - native_end_time: 原生结束时间；本模型缺失时固定为 None（绝不伪造）。
        - timestamp_valid: 该 token 的时间点是否合法且可用于下游。
        - is_multi_char: 是否多字符 token（绝不伪造逐字插值时间）。
        - is_empty: 是否为空 token。
        - flags: 异常或诊断标记列表。
        - source_method: 归属来源分段的区域来源标识（如 rms / full_audio / gap fallback）。
        - is_fallback_source: 该 token 是否来自全音频兜底或未覆盖间隙补盲分段。
          注意：两者仅表示分段/识别来源标记，不是幻觉判定，也不是逐采样点的确定语音分类；
          严禁仅因 is_fallback_source=True 自动删除 token。

    功能:
        - 作为供后续 silence_report / fcpxml_builder / subtitle_align 使用的标准 token 结构。
    """

    token_id: int
    chunk_id: int
    text: str
    native_timestamp_raw: float | str | None
    native_timestamp: str | None
    wav_relative_time: str | None
    video_relative_time: str | None
    native_end_time: str | None
    timestamp_valid: bool
    is_multi_char: bool
    is_empty: bool
    flags: list[str] = field(default_factory=list)
    source_method: str | None = None
    is_fallback_source: bool = False


@dataclass(frozen=True)
class TranscriptResult:
    """
    video_transcribe 模块顶层版本化输出数据结构（schema_version="1.1"）。

    参数:
        - schema_version: 数据契约版本号。
        - source: 输入媒体源元数据与文件身份指纹（SHA-256 与字节大小）。
        - engine: 单一 SenseVoice 引擎与模型信息。
        - audio: 提取后的统一 WAV 信息。
        - time_mapping: PTS 连续性检测与时间映射状态。
        - usability: 综合可用性状态（区分映射失败与 ASR 时间戳异常）。
        - text: 按归属窗整合的原始转录文本（不加标点、不润色、不改写）。
        - speech_regions: RMS 声学语音区域列表。
        - chunks: 各 ASR 输入分段完整原始记录。
        - tokens: 顶层归属后的 token 记录列表。
        - boundary_conflicts: 相邻分段归属界线冲突诊断记录。
        - dropped_overlap_tokens: 被归属窗排除的重叠区 token 诊断记录。
        - warnings: 全局警告与诊断说明列表。
        - config_snapshot: 关键运行阈值快照。
        - coverage: 非零音频输入覆盖与 ownership 审计摘要。

    功能:
        - 严格禁止 NaN/Infinity 序列化，保证 JSON 可被下游稳定解析。
    """

    schema_version: str
    source: SourceInfo
    engine: EngineInfo
    audio: AudioInfo
    time_mapping: TimeMapping
    usability: UsabilityInfo
    text: str
    speech_regions: list[SpeechRegion] = field(default_factory=list)
    chunks: list[ChunkRecord] = field(default_factory=list)
    tokens: list[TokenRecord] = field(default_factory=list)
    boundary_conflicts: list[dict[str, Any]] = field(default_factory=list)
    dropped_overlap_tokens: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    coverage: CoverageInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        """
        将转录结果转为可 JSON 序列化的标准字典。

        功能:
            - 返回浅拷贝后的标准 dict 结构。
        """
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        """
        将转录结果序列化为严格标准 JSON 字符串（allow_nan=False）。

        参数:
            - indent: 缩进空格数，默认 2。

        功能:
            - 强制禁止输出 NaN / Infinity，若数据仍含非法浮点则抛出 ValueError。
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)


# endregion

# region 素材身份快照与下游阻断校验辅助函数


def snapshot_source_file(
    video_path: str | Path,
    *,
    chunk_size: int = _HASH_CHUNK_BYTES,
) -> SourceFileSnapshot:
    """
    对原始输入视频执行单次文件句柄打开、普通文件校验与流式 SHA-256 身份快照。

    参数:
        - video_path: 输入视频文件路径。
        - chunk_size: 流式读取分块大小（字节），默认 1 MiB。

    功能:
        - 打开前后校验 (st_dev, st_ino) 防护打开瞬间符号链接切换。
        - 读取前后校验 (st_dev, st_ino, st_size, st_mtime_ns) 与累计读取字节数一致。
        - 所有文件访问、目录、权限或并发修改异常统一包装为 InputMediaError。
    """
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise InputMediaError("chunk_size 必须为大于 0 的整数。")
    try:
        resolved = Path(video_path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise InputMediaError(f"无法解析输入文件路径：{video_path}（{exc}）") from exc

    try:
        st_path = os.stat(resolved)
    except FileNotFoundError as exc:
        raise InputMediaError(f"输入文件不存在：{resolved}") from exc
    except PermissionError as exc:
        raise InputMediaError(f"无权限读取输入文件：{resolved}") from exc
    except OSError as exc:
        raise InputMediaError(f"无法访问输入文件：{resolved}（{exc}）") from exc

    if not stat.S_ISREG(st_path.st_mode):
        raise InputMediaError(f"输入路径不是普通文件：{resolved}")

    try:
        with resolved.open("rb") as fh:
            st_before = os.fstat(fh.fileno())
            if not stat.S_ISREG(st_before.st_mode):
                raise InputMediaError(f"输入路径不是普通文件：{resolved}")
            if (st_path.st_dev, st_path.st_ino) != (st_before.st_dev, st_before.st_ino):
                raise InputMediaError(f"输入文件在打开期间被替换：{resolved}")
            digest = hashlib.sha256()
            total_read = 0
            while True:
                buf = fh.read(chunk_size)
                if not buf:
                    break
                total_read += len(buf)
                digest.update(buf)
            st_after = os.fstat(fh.fileno())
    except InputMediaError:
        raise
    except PermissionError as exc:
        raise InputMediaError(f"无权限读取输入文件：{resolved}") from exc
    except OSError as exc:
        raise InputMediaError(f"读取输入文件失败：{resolved}（{exc}）") from exc

    if (st_before.st_dev, st_before.st_ino, st_before.st_size, st_before.st_mtime_ns) != (
        st_after.st_dev,
        st_after.st_ino,
        st_after.st_size,
        st_after.st_mtime_ns,
    ) or total_read != st_before.st_size:
        raise InputMediaError(f"读取期间输入文件被并发修改，已中止：{resolved}")

    return SourceFileSnapshot(
        path=resolved,
        sha256=digest.hexdigest(),
        file_size_bytes=st_before.st_size,
        st_dev=st_before.st_dev,
        st_ino=st_before.st_ino,
        st_mtime_ns=st_before.st_mtime_ns,
    )


def verify_source_snapshot_unchanged(
    snapshot: SourceFileSnapshot,
    video_path: str | Path,
) -> None:
    """
    轻量复核输入文件在处理期间是否被原地修改、替换或删除。

    参数:
        - snapshot: 处理前采集的 SourceFileSnapshot。
        - video_path: 输入视频文件路径。

    功能:
        - 仅调用 os.stat 对比 (st_dev, st_ino, st_size, st_mtime_ns)，不重读大文件。
        - 任一属性变化或文件不可访问均抛出 InputMediaError。
    """
    try:
        resolved = Path(video_path).expanduser().resolve()
        st_now = os.stat(resolved)
    except (OSError, RuntimeError) as exc:
        raise InputMediaError(f"处理期间输入文件不可访问或被移除：{video_path}（{exc}）") from exc

    if not stat.S_ISREG(st_now.st_mode) or (
        st_now.st_dev,
        st_now.st_ino,
        st_now.st_size,
        st_now.st_mtime_ns,
    ) != (snapshot.st_dev, snapshot.st_ino, snapshot.file_size_bytes, snapshot.st_mtime_ns):
        raise InputMediaError(f"处理期间输入文件发生修改或替换，拒绝生成混合版本结果：{resolved}")


def validate_source_identity_fields(source: Any) -> list[str]:
    """
    零磁盘 I/O 校验 source.source_file_sha256 与 source.file_size_bytes 字段存在性与格式。

    参数:
        - source: TranscriptResult.source 序列化后的字典。

    功能:
        - 历史 schema 1.0 缺少任一字段时返回明确说明并提示重新执行转录。
        - 拒绝大写十六进制、长度不符、非字符串 SHA-256 及 bool/负数/非整数文件大小。
    """
    if not isinstance(source, dict):
        return [
            "缺少 source 素材身份信息"
            "（历史 JSON 仍可读取/检查，但不可用于自动剪辑，请重新执行转录）"
        ]
    missing: list[str] = []
    if "source_file_sha256" not in source:
        missing.append("source_file_sha256")
    if "file_size_bytes" not in source:
        missing.append("file_size_bytes")
    if missing:
        return [
            f"缺少素材身份字段 {', '.join(missing)}"
            "（历史 schema 1.0 JSON 仍可只读读取、展示和人工检查，"
            "但不可用于自动剪辑，请重新执行转录）"
        ]

    errors: list[str] = []
    sha = source.get("source_file_sha256")
    size = source.get("file_size_bytes")
    if not isinstance(sha, str) or not _SHA256_HEX_RE.match(sha):
        errors.append(f"source_file_sha256 格式非法（须为 64 位小写十六进制字符串）：{sha!r}")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        errors.append(f"file_size_bytes 格式非法（须为非负整数且非 bool）：{size!r}")
    return errors


def verify_source_identity(
    data: TranscriptResult | dict[str, Any],
    video_path: str | Path,
    *,
    chunk_size: int = _HASH_CHUNK_BYTES,
) -> SourceFileSnapshot:
    """
    校验磁盘输入视频与转录记录中的素材身份指纹（大小快速短路 + SHA-256 全量核对）。

    参数:
        - data: TranscriptResult 对象或其反序列化字典。
        - video_path: 实际待分析的输入视频文件路径。
        - chunk_size: 流式哈希读取分块字节数，默认 1 MiB。

    功能:
        - 先执行零 I/O 字段格式校验（失败抛 TranscriptUnusableError）。
        - 通过 os.stat 比对 file_size_bytes，不符时立即短路拒绝（跳过全文件哈希）。
        - 大小一致后再流式计算 SHA-256 并检测并发修改（读失败/并发修改抛 InputMediaError；
          哈希不匹配抛 TranscriptUnusableError）。
        - 返回校验通过的 SourceFileSnapshot 供下游复用做后置并发修改复核。
    """
    payload = data.to_dict() if isinstance(data, TranscriptResult) else data
    if not isinstance(payload, dict):
        raise TranscriptUnusableError("转录结果顶层结构无效，必须为 JSON 对象。")

    id_errors = validate_source_identity_fields(payload.get("source"))
    if id_errors:
        raise TranscriptUnusableError("转录素材身份校验失败：" + "；".join(id_errors))

    src = payload["source"]
    expected_sha: str = src["source_file_sha256"]
    expected_size: int = src["file_size_bytes"]

    try:
        resolved = Path(video_path).expanduser().resolve()
        st_path = os.stat(resolved)
    except FileNotFoundError as exc:
        raise InputMediaError(f"输入文件不存在：{video_path}") from exc
    except PermissionError as exc:
        raise InputMediaError(f"无权限读取输入文件：{video_path}") from exc
    except (OSError, RuntimeError) as exc:
        raise InputMediaError(f"无法访问输入文件：{video_path}（{exc}）") from exc

    if not stat.S_ISREG(st_path.st_mode):
        raise InputMediaError(f"输入路径不是普通文件：{resolved}")

    if st_path.st_size != expected_size:
        raise TranscriptUnusableError(
            "输入视频文件大小与转录记录不一致（已快速短路跳过 SHA-256）："
            f"transcript={expected_size} 字节，actual={st_path.st_size} 字节；请重新执行转录。"
        )

    snapshot = snapshot_source_file(resolved, chunk_size=chunk_size)
    if snapshot.file_size_bytes != expected_size:
        raise TranscriptUnusableError(
            "输入视频文件大小与转录记录不一致："
            f"transcript={expected_size} 字节，actual={snapshot.file_size_bytes} 字节；"
            "请重新执行转录。"
        )
    if snapshot.sha256 != expected_sha:
        raise TranscriptUnusableError(
            "输入视频内容 SHA-256 与转录记录不一致（可能已替换或修改）："
            f"transcript={expected_sha}，actual={snapshot.sha256}；请重新执行转录。"
        )
    return snapshot


def require_mappable_transcript(data: TranscriptResult | dict[str, Any]) -> None:
    """
    校验转录结果的容器/流级时间映射是否可靠。

    参数:
        - data: TranscriptResult 对象或其反序列化字典。

    功能:
        - 若 time_mapping.mappable 不为 True，抛出 TranscriptUnusableError。
    """
    payload = data.to_dict() if isinstance(data, TranscriptResult) else data
    if not isinstance(payload, dict):
        raise TranscriptUnusableError("转录结果结构无效，必须为 JSON 对象。")
    if payload.get("schema_version") != "1.1":
        raise TranscriptUnusableError(
            "仅支持 schema_version=1.1 的转录结果进入自动剪辑，请重新执行转录。"
        )
    tm = payload.get("time_mapping") or {}
    if tm.get("mappable") is not True:
        status = tm.get("status", "unmapped_unknown")
        reason = tm.get("reason") or "未提供原因"
        raise TranscriptUnusableError(
            f"转录结果时间映射不可靠（status={status}）：{reason}；禁止直接用于自动剪辑或时间线生成。"
        )


def require_usable_transcript(data: TranscriptResult | dict[str, Any]) -> None:
    """
    综合校验转录结果是否可安全用于下游自动剪辑（身份字段 + 映射 + ASR 时间戳 + 覆盖审计）。

    参数:
        - data: TranscriptResult 对象或其反序列化字典。

    功能:
        - 零磁盘 I/O 门禁：不替代对磁盘原片的 SHA-256 核验
          （下游须同时调用 verify_source_identity）。
        - 历史 schema 1.0 缺少 source_file_sha256 / file_size_bytes 或缺少 coverage 的 JSON
          仍可读取、展示和人工检查，但会被拒绝用于自动剪辑并提示重新执行转录。
    """
    payload = data.to_dict() if isinstance(data, TranscriptResult) else data
    if not isinstance(payload, dict):
        raise TranscriptUnusableError("转录结果结构无效，必须为 JSON 对象。")
    if payload.get("schema_version") != "1.1":
        raise TranscriptUnusableError(
            "仅支持 schema_version=1.1 的转录结果进入自动剪辑，请重新执行转录。"
        )
    identity_errors = validate_source_identity_fields(payload.get("source"))
    tm = payload.get("time_mapping") or {}
    usability = payload.get("usability") or {}
    coverage = payload.get("coverage")
    tm_ok = tm.get("mappable") is True
    asr_ok = usability.get("asr_timestamps_usable") is True

    cov_error: str | None = None
    if coverage is None:
        cov_error = (
            "缺少覆盖安全审计字段 coverage（旧版 JSON 仍可读取、展示和人工检查，"
            "但不可用于自动剪辑，请重新执行转录）"
        )
    elif not isinstance(coverage, dict):
        cov_error = "音频覆盖审计字段 coverage 格式无效，请重新执行转录"
    else:
        uncov = coverage.get("uncovered_nonzero_sample_count")
        mismatch = coverage.get("ownership_mismatch_nonzero_sample_count")
        uncov_valid_zero = isinstance(uncov, int) and not isinstance(uncov, bool) and uncov == 0
        mismatch_valid_zero = (
            isinstance(mismatch, int) and not isinstance(mismatch, bool) and mismatch == 0
        )
        if not (
            coverage.get("input_coverage_complete") is True
            and coverage.get("ownership_coverage_complete") is True
            and coverage.get("nonzero_coverage_complete") is True
            and uncov_valid_zero
            and mismatch_valid_zero
        ):
            cov_error = (
                "音频覆盖审计未通过"
                f"（input_coverage_complete={coverage.get('input_coverage_complete')}，"
                f"ownership_coverage_complete={coverage.get('ownership_coverage_complete')}，"
                f"nonzero_coverage_complete={coverage.get('nonzero_coverage_complete')}，"
                f"uncovered_nonzero_sample_count={uncov}，"
                f"ownership_mismatch_nonzero_sample_count={mismatch}），"
                "请重新执行转录或排查覆盖异常"
            )

    cov_ok = cov_error is None
    id_ok = not identity_errors
    if id_ok and tm_ok and asr_ok and cov_ok and usability.get("usable_for_auto_cut") is True:
        return

    problems: list[str] = list(identity_errors)
    if not tm_ok:
        problems.append(
            f"时间映射不可靠（{tm.get('status', 'unmapped_unknown')}："
            f"{tm.get('reason') or '无明细'}）"
        )
    if not asr_ok:
        reasons = usability.get("reasons") or []
        detail = "；".join(str(r) for r in reasons) if reasons else "存在无效或异常 ASR 时间戳"
        problems.append(f"ASR 时间戳不可靠（{detail}）")
    if cov_error is not None:
        problems.append(cov_error)
    if id_ok and tm_ok and asr_ok and cov_ok and usability.get("usable_for_auto_cut") is not True:
        problems.append(f"综合状态标记不可用（status={usability.get('status')}）")

    raise TranscriptUnusableError("转录结果不可安全用于自动剪辑：" + "；".join(problems))


# endregion
