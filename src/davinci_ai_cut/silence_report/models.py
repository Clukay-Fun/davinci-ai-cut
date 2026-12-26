"""
描述: silence_report 模块数据结构、参数校验与下游可用性准入契约。
主要功能:
    - 定义独立版本化 silence_report JSON（schema_version="1.0"）数据结构。
    - 集中管理并校验阶段 3B.1/3B.2 已定案的 B_balanced 默认参数与声学/保护阈值。
    - 提供严格禁用 NaN/Infinity 的 JSON 序列化及下游阻断校验接口。
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from davinci_ai_cut.common.errors import DavinciAiCutError, InputMediaError

# region 常量与异常定义

SCHEMA_VERSION = "1.0"

SilenceUsabilityStatus = Literal[
    "usable",
    "unusable_input_contract",
    "unusable_identity_mismatch",
    "unusable_time_mapping",
    "unusable_metadata_mismatch",
    "unusable_digital_silence",
    "unusable_low_snr",
]


class SilenceReportUnusableError(DavinciAiCutError):
    """
    停顿分析报告不可安全用于下游自动剪辑的异常类。

    功能:
        - 供 fcpxml_builder 等下游模块在报告不可用时显式阻断。
    """


def _is_real_number(value: Any) -> bool:
    """
    判断值是否为有限/非有限实数（显式排除 bool）。

    参数:
        - value: 待校验值。

    功能:
        - 防止 bool 被误当作 int/float 参数。
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_strict_int(value: Any) -> bool:
    """
    判断值是否为整数（显式排除 bool）。

    参数:
        - value: 待校验值。

    功能:
        - 避免 True/False 参与采样与毫秒配置校验。
    """
    return isinstance(value, int) and not isinstance(value, bool)


# endregion

# region 配置与顶层数据结构


@dataclass(frozen=True)
class SilenceReportConfig:
    """
    silence_report 运行配置（默认值与阶段 3B.1/3B.2 已验收 B_balanced 原型一致）。

    参数:
        - min_pause_ms: 独立停顿最小候选阈值（严格 '>' 判定），默认 300。
        - coarse_window_ms: 粗检非重叠声学窗口长度（ms），默认 10。
        - boundary_consecutive_samples: 细边界定位连续超门限采样数 K，默认 4。
        - keep_head_ms: 内部停顿左侧保留余量（ms），默认 80。
        - keep_tail_ms: 内部停顿右侧保留余量（ms），默认 80。
        - edge_keep_ms: 素材首尾停顿靠语音侧保留余量（ms），默认 150。
        - min_cut_ms: 最小建议裁切时长（ms，'>=' 判定），默认 80。
        - timeout: 单次外部工具（ffmpeg/ffprobe）超时秒数，默认 60.0。
        - 其余参数对应 3B.1 prototype.py 的鲁棒底噪、气声复核及保护扩展阈值。

    功能:
        - 在 validate() 中拦截 bool、非有限值、负数及逻辑倒挂配置。
    """

    min_pause_ms: int = 300
    coarse_window_ms: int = 10
    boundary_consecutive_samples: int = 4
    keep_head_ms: int = 80
    keep_tail_ms: int = 80
    edge_keep_ms: int = 150
    min_cut_ms: int = 80
    timeout: float = 60.0
    edge_tol_ms: int = 20
    silence_rms_floor: float = 0.0025
    silence_noise_mult: float = 1.8
    voiced_rms_floor: float = 0.004
    voiced_p95_ratio: float = 0.10
    breath_zcr_threshold: float = 0.12
    breath_hf_ratio_threshold: float = 0.45
    transient_max_ms: int = 60
    token_lead_pad_ms: int = 60
    token_trail_pad_ms: int = 120
    max_token_trail_extend_ms: int = 240
    min_voiced_acoustic_ms: int = 40
    enable_fallback_intra_gap_guard: bool = True
    enable_split_subpause_recheck: bool = True
    enable_local_breath_evidence: bool = True
    breath_guard_ms: int = 60
    breath_edge_attach_ms: int = 120
    enable_sub_breath_guard: bool = True
    sub_breath_min_ms: int = 20
    sub_breath_noise_mult: float = 2.5
    sub_breath_rms_floor: float = 0.0008
    sub_breath_zcr_threshold: float = 0.20
    sub_breath_hf_threshold: float = 0.50
    sub_breath_guard_ms: int = 40
    apply_keep_margins_on_sub_silence: bool = True

    def validate(self) -> None:
        """
        校验全部参数类型与合法范围。

        功能:
            - 对非法值抛出 InputMediaError（CLI 退出码 1）。
        """
        if not _is_strict_int(self.min_pause_ms) or self.min_pause_ms < 1:
            raise InputMediaError("min_pause_ms 必须为大于等于 1 的整数。")
        if not _is_strict_int(self.coarse_window_ms) or self.coarse_window_ms < 1:
            raise InputMediaError("coarse_window_ms 必须为大于等于 1 的整数。")
        if (
            not _is_strict_int(self.boundary_consecutive_samples)
            or self.boundary_consecutive_samples < 1
        ):
            raise InputMediaError("boundary_consecutive_samples 必须为大于等于 1 的整数。")
        for name in (
            "keep_head_ms",
            "keep_tail_ms",
            "edge_keep_ms",
            "min_cut_ms",
            "edge_tol_ms",
            "transient_max_ms",
            "token_lead_pad_ms",
            "token_trail_pad_ms",
            "max_token_trail_extend_ms",
            "min_voiced_acoustic_ms",
            "breath_guard_ms",
            "breath_edge_attach_ms",
            "sub_breath_min_ms",
            "sub_breath_guard_ms",
        ):
            val = getattr(self, name)
            if not _is_strict_int(val) or val < 0:
                raise InputMediaError(f"{name} 必须为大于等于 0 的整数。")
        if (
            not _is_real_number(self.timeout)
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise InputMediaError("timeout 必须为大于 0 的有限数字。")
        for name in (
            "silence_rms_floor",
            "silence_noise_mult",
            "voiced_rms_floor",
            "sub_breath_noise_mult",
            "sub_breath_rms_floor",
        ):
            val = getattr(self, name)
            if not _is_real_number(val) or not math.isfinite(val) or val <= 0:
                raise InputMediaError(f"{name} 必须为大于 0 的有限数字。")
        for name in (
            "voiced_p95_ratio",
            "breath_zcr_threshold",
            "sub_breath_zcr_threshold",
        ):
            val = getattr(self, name)
            if not _is_real_number(val) or not math.isfinite(val) or not 0 < val <= 1:
                raise InputMediaError(f"{name} 必须在 (0, 1] 范围内。")
        for name in ("breath_hf_ratio_threshold", "sub_breath_hf_threshold"):
            val = getattr(self, name)
            if not _is_real_number(val) or not math.isfinite(val) or val <= 0:
                raise InputMediaError(f"{name} 必须为大于 0 的有限数字。")

    def to_snapshot(self) -> dict[str, Any]:
        """
        导出配置快照字典。

        功能:
            - 写入输出 JSON 的 config_snapshot 字段供复现审计。
        """
        return asdict(self)


@dataclass(frozen=True)
class SilenceReportUsability:
    """
    停顿报告可用性结论。

    参数:
        - usable_for_auto_cut: 是否允许下游自动剪辑模块消费建议裁切区间。
        - status: 结构化状态标识。
        - reasons: 不可用时的中文原因列表。

    功能:
        - 明确隔离技术不可用与正常“零建议裁切”报告。
    """

    usable_for_auto_cut: bool
    status: SilenceUsabilityStatus
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SilenceReportResult:
    """
    silence_report 模块顶层版本化输出数据结构（schema_version="1.0"）。

    功能:
        - 严格区分声学区域、停顿候选、语音保护、不确定区域、排除审计与最终建议裁切。
        - 序列化强制 allow_nan=False，禁止输出 NaN / Infinity。
    """

    schema_version: str
    source: dict[str, Any]
    config_snapshot: dict[str, Any]
    time_mapping: dict[str, Any] | None
    acoustic_summary: dict[str, Any]
    acoustic_regions: list[dict[str, Any]]
    speech_protection_ranges: list[dict[str, Any]]
    pause_candidates: list[dict[str, Any]]
    suggested_cut_ranges: list[dict[str, Any]]
    uncertain_ranges: list[dict[str, Any]]
    exclusions: dict[str, Any]
    summary: dict[str, Any]
    usability: SilenceReportUsability
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """
        将报告转为标准 JSON 兼容字典。

        功能:
            - 供下游 Python 调用方与 JSON 序列化共用。
        """
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        """
        以 allow_nan=False 序列化为严格标准 JSON 字符串。

        参数:
            - indent: 缩进空格数，默认 2。

        功能:
            - 若存在 NaN/Infinity 立即抛出 ValueError。
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)


# endregion

# region 下游安全准入接口


def require_usable_silence_report(data: SilenceReportResult | dict[str, Any]) -> None:
    """
    校验 silence_report 输出是否可安全用于下游自动剪辑（如 fcpxml_builder）。

    参数:
        - data: SilenceReportResult 对象或其反序列化字典。

    功能:
        - 校验 usability.usable_for_auto_cut、time_mapping.mappable 及零重叠审计摘要。
        - 不满足时抛出 SilenceReportUnusableError。
    """
    payload = data.to_dict() if isinstance(data, SilenceReportResult) else data
    if not isinstance(payload, dict):
        raise SilenceReportUnusableError("停顿报告结构无效，必须为 JSON 对象。")

    usability = payload.get("usability") or {}
    tm = payload.get("time_mapping") or {}
    summary = payload.get("summary") or {}

    problems: list[str] = []
    if usability.get("usable_for_auto_cut") is not True:
        reasons = usability.get("reasons") or []
        detail = "；".join(str(r) for r in reasons) if reasons else str(usability.get("status"))
        problems.append(f"报告不可用于自动剪辑（{detail}）")
    if tm.get("mappable") is not True:
        problems.append("time_mapping.mappable 不为 true，禁止下游自动剪辑。")

    for key in (
        "overlap_with_protection_samples",
        "overlap_with_uncertain_samples",
        "overlap_with_guarded_breath_samples",
    ):
        val = summary.get(key)
        if not (_is_strict_int(val) and val == 0):
            problems.append(f"重叠审计未通过：{key}={val!r}（必须为整数 0）。")

    if problems:
        raise SilenceReportUnusableError("停顿报告准入失败：" + "；".join(problems))


# endregion
