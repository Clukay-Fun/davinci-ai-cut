"""
描述: 声学语音区域检测、受硬上限约束的分段规划与核心中点 token 归属策略。
主要功能:
    - 移植旧项目 Media Workspace 的 RMS 能量检测（20ms 窗、p95×10%、下限 0.004、
      min_silence_ms=200）。
    - 严格区分核心语音区域、上下文填充长度与实际输入硬上限 hard_input_max_ms（约束 C01）。
    - 对超过核心上限的超长连续语音优先在低能量谷底切分，无合适位置时受控强制切分，
      核心区域无缝衔接，绝不静默丢弃任何音频样本。
    - 基于相邻分段核心区域中点定义左闭右开归属窗（约束 C02），无损保留原始结果，
      记录重叠区被排除 token 与边界冲突诊断，绝不执行全局文本去重。
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.video_transcribe.models import (
    ChunkSplitMode,
    ChunkTokenRaw,
    SpeechRegion,
    TokenRecord,
    TranscribeConfig,
    sample_index_to_fraction,
)

# region 内部规划数据结构


@dataclass(frozen=True)
class CoreRegionSamples:
    """
    以采样索引精确表示的核心语音区域。

    参数:
        - start_sample: 起始采样索引（含）。
        - end_sample: 结束采样索引（不含）。
        - split_mode: 分段来源（natural / low_energy_split / forced_split）。

    功能:
        - 在采样级保证无缝切分与零样本丢失。
    """

    start_sample: int
    end_sample: int
    split_mode: ChunkSplitMode = "natural"


@dataclass(frozen=True)
class PlannedChunk:
    """
    单个经过硬上限裁剪与归属窗规划后的 ASR 输入分段。

    参数:
        - chunk_id: 分段编号（从 0 开始）。
        - core_start_sample: 核心语音起点采样索引。
        - core_end_sample: 核心语音终点采样索引。
        - input_start_sample: 含上下文填充的实际输入起点采样索引（含）。
        - input_end_sample: 含上下文填充的实际输入终点采样索引（不含）。
        - ownership_start_sample: 归属窗左界（含，采样索引）。
        - ownership_end_sample: 归属窗右界（非末段不含、末段含，采样索引）。
        - ownership_right_inclusive: 右界是否闭合（仅末段 True）。
        - split_mode: 该分段形成模式。
        - regions: 归入该分段的原始 RMS 声学区域采样范围列表。
        - warnings: 该分段规划阶段产生的诊断提示。

    功能:
        - 严格分离核心区域、实际填充输入区域与归属窗。
    """

    chunk_id: int
    core_start_sample: int
    core_end_sample: int
    input_start_sample: int
    input_end_sample: int
    ownership_start_sample: int
    ownership_end_sample: int
    ownership_right_inclusive: bool
    split_mode: ChunkSplitMode
    regions: list[tuple[int, int]]
    warnings: list[str]


# endregion

# region RMS 检测与超长分段规划


def compute_rms_windows(
    samples: array.array[float],
    sample_rate: int,
    window_ms: int = 20,
) -> tuple[list[float], int]:
    """
    计算非重叠固定窗口 RMS 能量序列（末尾不足一窗时按实际样本数计算，不丢弃尾段）。

    参数:
        - samples: 归一化 float32 音频样点序列。
        - sample_rate: 采样率（Hz）。
        - window_ms: 窗口时长（毫秒），默认 20。

    功能:
        - 空音频返回 ([], window_samples)。
        - 音频长度小于单个窗口时仍返回 1 个基于全部实际样本的 RMS 值。
        - 索引严格钳制在 len(samples) 内，不产生越界，也不做会稀释短尾音能量的零填充。
    """
    win = max(1, round(sample_rate * window_ms / 1000.0))
    total_samples = len(samples)
    if total_samples == 0:
        return [], win

    rms_values: list[float] = []
    for i in range(0, total_samples, win):
        end = min(i + win, total_samples)
        count = end - i
        total_sq = 0.0
        for j in range(i, end):
            val = samples[j]
            total_sq += val * val
        rms_values.append(math.sqrt(total_sq / count))
    return rms_values, win


FALLBACK_METHOD_FULL_AUDIO = "full_audio_fallback_no_rms_region"


def detect_speech_regions(
    samples: array.array[float],
    sample_rate: int,
    config: TranscribeConfig,
) -> tuple[list[tuple[int, int]], dict[str, Any], list[str]]:
    """
    检测声学语音区域（仅作 ASR 分段辅助，不替代 silence_report 完整算法）。

    参数:
        - samples: 归一化 float32 音频样点。
        - sample_rate: 采样率（Hz）。
        - config: 转录配置阈值。

    功能:
        - 基于 20ms RMS（含末尾不完整窗口）、p95×10%、下限 0.004 检测语音区域，
          静音间隙严格小于 min_silence_ms 时合并。
        - 当未检测到高于 RMS 阈值的区域时采用安全兜底策略：
          - 若存在非零信号（如低音量真实口播），生成完整音频兜底 ASR 区域 [0, total_samples)；
          - 若为空音频或严格全零静音，不触发无效推理，由下游标记为不可自动剪辑。
        - 返回 (regions_in_samples, diagnostics, warnings)。
    """
    total_samples = len(samples)
    rms_values, win = compute_rms_windows(samples, sample_rate, window_ms=config.rms_window_ms)
    win_ms = (win / sample_rate) * 1000.0
    if not rms_values:
        return (
            [],
            {
                "rms_p95": 0.0,
                "rms_max": 0.0,
                "rms_threshold": round(config.rms_min_threshold, 6),
                "window_ms": win_ms,
                "window_samples": win,
                "raw_region_count": 0,
                "merged_region_count": 0,
                "fallback_applied": False,
                "fallback_strategy": "empty_audio_no_region",
            },
            ["音频为空（0 个样本），未检测到语音区域，不得直接作为可自动剪辑结果。"],
        )

    sorted_rms = sorted(rms_values)
    p95 = sorted_rms[int((len(sorted_rms) - 1) * 0.95)]
    max_rms = sorted_rms[-1]
    threshold = max(p95 * config.rms_p95_ratio, config.rms_min_threshold)

    raw_regions: list[tuple[int, int]] = []
    start_idx = -1
    for idx, val in enumerate(rms_values):
        if val >= threshold and start_idx < 0:
            start_idx = idx
        elif val < threshold and start_idx >= 0:
            raw_regions.append((start_idx * win, min(total_samples, idx * win)))
            start_idx = -1
    if start_idx >= 0:
        raw_regions.append((start_idx * win, total_samples))

    min_silence_samples = round(config.min_silence_ms * sample_rate / 1000.0)
    merged: list[tuple[int, int]] = []
    for r_start, r_end in raw_regions:
        if merged and (r_start - merged[-1][1]) < min_silence_samples:
            merged[-1] = (merged[-1][0], r_end)
        else:
            merged.append((r_start, r_end))

    clamped = [(max(0, s), min(total_samples, e)) for s, e in merged if e > s]

    warnings: list[str] = []
    fallback_applied = False
    fallback_strategy: str | None = None
    if not clamped:
        if max_rms > 0.0:
            # 含非零信号但低于 RMS 阈值：禁止静默视作全静音，兜底送入完整音频给 ASR
            clamped = [(0, total_samples)]
            fallback_applied = True
            fallback_strategy = FALLBACK_METHOD_FULL_AUDIO
            warnings.append(
                "未检测到高于 RMS 阈值的语音区域，但音频包含非零信号"
                f"（rms_max={max_rms:.5f}，rms_p95={p95:.5f}，阈值={threshold:.5f}），"
                "已采用兜底策略：生成完整音频 ASR 区域以防漏检低音量口播。"
            )
        else:
            # 全部采样严格为零：不浪费算力执行 ASR，但明确标记禁止直接自动剪辑
            fallback_strategy = "digital_silence_marked_unusable"
            warnings.append(
                "未检测到高于 RMS 阈值的语音区域（全部采样为零，严格全静音），"
                "未生成兜底 ASR 区域；为防止空转录被静默误用，已标记为不可直接自动剪辑。"
            )
    else:
        if p95 < config.rms_min_threshold * 3.0:
            warnings.append(
                f"音频整体音量偏低（RMS p95={p95:.5f}，触发阈值={threshold:.5f}），"
                "可能存在低音量漏检风险。"
            )
        short_regions = [(s, e) for s, e in clamped if ((e - s) / sample_rate) * 1000.0 < 120.0]
        if short_regions:
            warnings.append(
                f"检测到 {len(short_regions)} 处短于 120ms 的孤立高能量段，"
                "可能为瞬态杂音或短促语气。"
            )

    diagnostics: dict[str, Any] = {
        "rms_p95": round(p95, 6),
        "rms_max": round(max_rms, 6),
        "rms_threshold": round(threshold, 6),
        "window_ms": win_ms,
        "window_samples": win,
        "raw_region_count": len(raw_regions),
        "merged_region_count": len(clamped),
        "fallback_applied": fallback_applied,
        "fallback_strategy": fallback_strategy,
    }
    return clamped, diagnostics, warnings


def _find_low_energy_split_sample(
    samples: array.array[float],
    sample_rate: int,
    seg_start: int,
    target_end: int,
    max_core_samples: int,
    config: TranscribeConfig,
) -> tuple[int, ChunkSplitMode]:
    """
    在超长连续语音的目标切分点前搜索相对低能量谷底作为切点（约束 C01）。

    参数:
        - samples: 完整 WAV 浮点样点。
        - sample_rate: 采样率（Hz）。
        - seg_start: 当前待切分片段起点采样索引。
        - target_end: 最大允许核心终点采样索引（seg_start + max_core_samples）。
        - max_core_samples: 核心最大采样数。
        - config: 转录配置。

    功能:
        - 搜索区间起点为 max(seg_start + 最小保护长度, target_end - split_search_samples)，
          终点为 target_end。
        - 以 rms_window_ms 窗口计算局部 RMS；若窗口最小 RMS 显著低于区间中位 RMS（< 60%），
          则取最低能量窗口中点作为 low_energy_split 切点。
        - 否则在 target_end 执行受控强制切分（forced_split），绝不丢弃任何采样。
    """
    win = max(1, round(sample_rate * config.rms_window_ms / 1000.0))
    search_samples = round(config.split_search_ms * sample_rate / 1000.0)
    # 至少保留核心长度的一半（或至少一窗）避免切出极碎片段
    min_piece = max(win, min(max_core_samples // 2, round(sample_rate * 0.5)))
    search_start = max(seg_start + min_piece, target_end - search_samples)

    if search_samples <= 0 or target_end - search_start < win * 2:
        return target_end, "forced_split"

    window_energies: list[tuple[float, int]] = []
    pos = search_start
    while pos + win <= target_end:
        total_sq = 0.0
        for j in range(pos, pos + win):
            val = samples[j]
            total_sq += val * val
        window_energies.append((math.sqrt(total_sq / win), pos + win // 2))
        pos += win

    if len(window_energies) < 2:
        return target_end, "forced_split"

    sorted_vals = sorted(e for e, _ in window_energies)
    median_rms = sorted_vals[len(sorted_vals) // 2]
    min_rms, min_center = min(window_energies, key=lambda item: item[0])

    # 仅在确实存在相对谷底时标记为 low_energy_split；平稳持续高能量音走 forced_split
    if median_rms > 0 and min_rms < median_rms * 0.6:
        return min_center, "low_energy_split"
    return target_end, "forced_split"


def _split_oversized_region(
    samples: array.array[float],
    sample_rate: int,
    start_sample: int,
    end_sample: int,
    max_core_samples: int,
    config: TranscribeConfig,
) -> list[CoreRegionSamples]:
    """
    将超出 max_core_samples 的单个连续语音区域无缝拆分为多段。

    参数:
        - samples: 完整 WAV 样点。
        - sample_rate: 采样率。
        - start_sample: 区域起点。
        - end_sample: 区域终点。
        - max_core_samples: 单段核心最大采样数。
        - config: 转录配置。

    功能:
        - 保证产出子段首尾无缝衔接，覆盖原区域全部 [start_sample, end_sample) 采样。
    """
    if end_sample - start_sample <= max_core_samples:
        return [CoreRegionSamples(start_sample, end_sample, "natural")]

    pieces: list[CoreRegionSamples] = []
    cursor = start_sample
    while cursor < end_sample:
        if end_sample - cursor <= max_core_samples:
            mode: ChunkSplitMode = pieces[-1].split_mode if pieces else "natural"
            pieces.append(CoreRegionSamples(cursor, end_sample, mode))
            break
        target_end = cursor + max_core_samples
        split_at, mode = _find_low_energy_split_sample(
            samples,
            sample_rate,
            cursor,
            target_end,
            max_core_samples,
            config,
        )
        # 严格兜底确保游标单调前进且不超上限
        if split_at <= cursor or split_at > target_end:
            split_at = target_end
            mode = "forced_split"
        pieces.append(CoreRegionSamples(cursor, split_at, mode))
        cursor = split_at
    return pieces


def plan_chunks(
    samples: array.array[float],
    sample_rate: int,
    regions: list[tuple[int, int]],
    config: TranscribeConfig,
    *,
    region_method: str | None = None,
) -> tuple[list[PlannedChunk], list[SpeechRegion], list[str]]:
    """
    将声学语音区域合并并受控切分为符合硬上限的分段及归属窗（约束 C01 + C02）。

    参数:
        - samples: 完整 WAV 浮点样点。
        - sample_rate: 采样率（Hz）。
        - regions: detect_speech_regions 输出的 (start_sample, end_sample) 列表。
        - config: 转录配置。
        - region_method: 可选区域来源标记；未传时按默认 RMS 方法名写入。

    功能:
        - 计算 max_core_samples = min(chunk_max_samples, hard_input_max_samples - 2 * pad_samples)。
        - 保证每个分段含填充实际长度 <= hard_input_max_samples，且零样本丢失。
        - 基于相邻分段核心区域中点建立无空洞左闭右开归属窗。
        - 返回 (planned_chunks, speech_region_records, warnings)。
    """
    if not regions:
        return [], [], []

    total_samples = len(samples)
    pad_samples = round(config.chunk_pad_ms * sample_rate / 1000.0)
    hard_input_max_samples = round(config.hard_input_max_ms * sample_rate / 1000.0)
    chunk_max_samples = round(config.chunk_max_ms * sample_rate / 1000.0)
    max_core_samples = min(chunk_max_samples, hard_input_max_samples - 2 * pad_samples)
    if max_core_samples <= 0:
        raise ValueError("计算得到的 max_core_samples 必须大于 0。")

    warnings: list[str] = []
    # 先把单个超长区域拆分为不超 max_core_samples 的子核心片段
    atomic_items: list[tuple[CoreRegionSamples, tuple[int, int]]] = []
    for r_start, r_end in regions:
        pieces = _split_oversized_region(
            samples,
            sample_rate,
            r_start,
            r_end,
            max_core_samples,
            config,
        )
        if len(pieces) > 1:
            modes = {p.split_mode for p in pieces}
            warnings.append(
                f"检测到超长连续语音区域 [{r_start / sample_rate:.2f}s, {r_end / sample_rate:.2f}s]"
                f"（超过核心上限 {max_core_samples / sample_rate:.2f}s），"
                f"已拆分为 {len(pieces)} 段（模式：{','.join(sorted(modes))}），未丢弃音频样本。"
            )
        for p in pieces:
            atomic_items.append((p, (p.start_sample, p.end_sample)))

    # 将相邻短核心片段合并至不超过 max_core_samples（与旧 chunkRegions 逻辑一致）
    grouped: list[tuple[int, int, ChunkSplitMode, list[tuple[int, int]]]] = []
    for piece, orig_span in atomic_items:
        if (
            grouped
            and piece.split_mode == "natural"
            and grouped[-1][2] == "natural"
            and (piece.end_sample - grouped[-1][0]) <= max_core_samples
        ):
            g_start, _g_end, g_mode, g_regions = grouped[-1]
            g_regions.append(orig_span)
            grouped[-1] = (g_start, piece.end_sample, g_mode, g_regions)
        else:
            grouped.append((piece.start_sample, piece.end_sample, piece.split_mode, [orig_span]))

    # 构造归属窗边界：相邻核心区间中点（无缝切分时等于切点）
    boundaries: list[int] = []
    for idx in range(len(grouped) - 1):
        prev_core_end = grouped[idx][1]
        next_core_start = grouped[idx + 1][0]
        # 整数地板除保证边界精确落在采样点且相邻段无空洞、无交叉
        mid = (prev_core_end + next_core_start) // 2
        boundaries.append(mid)

    planned: list[PlannedChunk] = []
    region_records: list[SpeechRegion] = []
    region_id = 0

    for idx, (c_start, c_end, split_mode, g_regions) in enumerate(grouped):
        in_start = max(0, c_start - pad_samples)
        in_end = min(total_samples, c_end + pad_samples)
        # 严格校验硬上限
        if in_end - in_start > hard_input_max_samples:
            raise AssertionError(
                f"分段 {idx} 实际输入采样数 {in_end - in_start} "
                f"超过硬上限 {hard_input_max_samples}。"
            )
        own_start = 0 if idx == 0 else boundaries[idx - 1]
        own_end = total_samples if idx == len(grouped) - 1 else boundaries[idx]
        right_inclusive = idx == len(grouped) - 1

        c_warnings: list[str] = []
        if region_method == FALLBACK_METHOD_FULL_AUDIO:
            c_warnings.append(
                "该分段源自未检测到高于 RMS 阈值区域后的完整音频兜底 ASR 策略，"
                "请结合实际音量与识别结果复核。"
            )
        if split_mode == "low_energy_split":
            c_warnings.append("该分段源自超长连续语音低能量谷底切分，边界存在上下文重叠。")
        elif split_mode == "forced_split":
            c_warnings.append("该分段源自超长连续语音受控强制切分，边界可能切断音节，请重点复核。")

        planned.append(
            PlannedChunk(
                chunk_id=idx,
                core_start_sample=c_start,
                core_end_sample=c_end,
                input_start_sample=in_start,
                input_end_sample=in_end,
                ownership_start_sample=own_start,
                ownership_end_sample=own_end,
                ownership_right_inclusive=right_inclusive,
                split_mode=split_mode,
                regions=g_regions,
                warnings=c_warnings,
            )
        )
        effective_method = (
            region_method
            or f"rms_{config.rms_window_ms}ms_p95_{int(config.rms_p95_ratio * 100)}pct"
        )
        for rs, re_ in g_regions:
            region_records.append(
                SpeechRegion(
                    region_id=region_id,
                    start_time=format_fraction(sample_index_to_fraction(rs, sample_rate)),
                    end_time=format_fraction(sample_index_to_fraction(re_, sample_rate)),
                    coordinate_base="wav_relative",
                    method=effective_method,
                    chunk_id=idx,
                )
            )
            region_id += 1

    return planned, region_records, warnings


# endregion

# region token 时间归属窗整合与冲突诊断（约束 C02）


def assign_tokens_with_ownership(
    planned_chunks: list[PlannedChunk],
    chunk_raw_tokens_list: list[list[ChunkTokenRaw]],
    sample_rate: int,
    *,
    video_offset: Fraction | None,
    conflict_window_ms: int,
) -> tuple[
    list[list[ChunkTokenRaw]],
    list[TokenRecord],
    str,
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[str],
]:
    """
    按核心区域中点左闭右开归属窗整合顶层 token 与文本，保留无损分段原始记录（约束 C02）。

    参数:
        - planned_chunks: 分段规划列表。
        - chunk_raw_tokens_list: 与 planned_chunks 一一对应的原始 token 列表。
        - sample_rate: 采样率（Hz）。
        - video_offset: 可靠线性偏移（extracted_audio_origin - video_start_time）；不可映射为 None。
        - conflict_window_ms: 归属界线邻域冲突诊断窗口（毫秒）。

    功能:
        - 归属窗定义：非末段 [ownership_start, ownership_end)，
          末段 [ownership_start, ownership_end]。
        - 严格禁止按文本相同执行全局去重，绝不误删真实重复口播。
        - 时间戳无效的 token 不丢弃，以 wav_relative_time=None/video_relative_time=None 保留于顶层。
        - 在边界 ±conflict_window_ms 内检查跨段同文本、多字符跨界等风险，记录 boundary_conflicts。
    """
    conflict_win_sec = Fraction(conflict_window_ms, 1000)
    updated_raw_chunks: list[list[ChunkTokenRaw]] = []
    top_tokens: list[TokenRecord] = []
    dropped_overlap: list[dict[str, Any]] = []
    boundary_conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []
    token_id = 0

    for idx, (chunk, raw_tokens) in enumerate(
        zip(planned_chunks, chunk_raw_tokens_list, strict=True)
    ):
        own_start = sample_index_to_fraction(chunk.ownership_start_sample, sample_rate)
        own_end = sample_index_to_fraction(chunk.ownership_end_sample, sample_rate)
        updated_raw: list[ChunkTokenRaw] = []

        for tok in raw_tokens:
            if tok.wav_relative_time is None:
                # 时间戳无效的 token 保留在顶层并标记无效，不静默转 0 或丢弃
                updated_raw.append(
                    ChunkTokenRaw(
                        raw_index=tok.raw_index,
                        text=tok.text,
                        native_timestamp_raw=tok.native_timestamp_raw,
                        native_timestamp=tok.native_timestamp,
                        native_end_time=None,
                        wav_relative_time=None,
                        is_multi_char=tok.is_multi_char,
                        is_empty=tok.is_empty,
                        flags=list(tok.flags),
                        ownership_kept=True,
                        ownership_reason="invalid_timestamp_retained_for_audit",
                    )
                )
                top_tokens.append(
                    TokenRecord(
                        token_id=token_id,
                        chunk_id=chunk.chunk_id,
                        text=tok.text,
                        native_timestamp_raw=tok.native_timestamp_raw,
                        native_timestamp=tok.native_timestamp,
                        wav_relative_time=None,
                        video_relative_time=None,
                        native_end_time=None,
                        timestamp_valid=False,
                        is_multi_char=tok.is_multi_char,
                        is_empty=tok.is_empty,
                        flags=list(tok.flags),
                    )
                )
                token_id += 1
                continue

            wt = Fraction(tok.wav_relative_time)
            in_left = wt >= own_start
            in_right = wt <= own_end if chunk.ownership_right_inclusive else wt < own_end
            # 检查该 token 是否触发严重时间戳异常（例如越界/非有限/倒退）
            severe_invalid = any(
                f in tok.flags
                for f in (
                    "non_finite_timestamp",
                    "missing_timestamp",
                    "out_of_chunk_bounds",
                    "timestamp_regression",
                )
            )
            if in_left and in_right:
                reason = "in_ownership_window"
                kept = True
                # 若落在左界 ±conflict_window_ms 邻域且多字符，标记可能跨界
                if idx > 0 and tok.is_multi_char and abs(wt - own_start) <= conflict_win_sec:
                    boundary_conflicts.append(
                        {
                            "boundary_after_chunk": idx - 1,
                            "boundary_time": format_fraction(own_start),
                            "kind": "multi_char_token_near_boundary",
                            "chunk_id": chunk.chunk_id,
                            "text": tok.text,
                            "wav_relative_time": tok.wav_relative_time,
                        }
                    )
                elif (
                    idx < len(planned_chunks) - 1
                    and tok.is_multi_char
                    and abs(wt - own_end) <= conflict_win_sec
                ):
                    boundary_conflicts.append(
                        {
                            "boundary_after_chunk": idx,
                            "boundary_time": format_fraction(own_end),
                            "kind": "multi_char_token_near_boundary",
                            "chunk_id": chunk.chunk_id,
                            "text": tok.text,
                            "wav_relative_time": tok.wav_relative_time,
                        }
                    )
            else:
                kept = False
                reason = (
                    "outside_ownership_window_left"
                    if not in_left
                    else "outside_ownership_window_right"
                )
                dropped_overlap.append(
                    {
                        "chunk_id": chunk.chunk_id,
                        "raw_index": tok.raw_index,
                        "text": tok.text,
                        "wav_relative_time": tok.wav_relative_time,
                        "ownership_start_time": format_fraction(own_start),
                        "ownership_end_time": format_fraction(own_end),
                        "reason": reason,
                    }
                )

            updated_raw.append(
                ChunkTokenRaw(
                    raw_index=tok.raw_index,
                    text=tok.text,
                    native_timestamp_raw=tok.native_timestamp_raw,
                    native_timestamp=tok.native_timestamp,
                    native_end_time=None,
                    wav_relative_time=tok.wav_relative_time,
                    is_multi_char=tok.is_multi_char,
                    is_empty=tok.is_empty,
                    flags=list(tok.flags),
                    ownership_kept=kept,
                    ownership_reason=reason,
                )
            )
            if kept:
                video_rel = (
                    wt + video_offset if (video_offset is not None and not severe_invalid) else None
                )
                top_tokens.append(
                    TokenRecord(
                        token_id=token_id,
                        chunk_id=chunk.chunk_id,
                        text=tok.text,
                        native_timestamp_raw=tok.native_timestamp_raw,
                        native_timestamp=tok.native_timestamp,
                        wav_relative_time=tok.wav_relative_time,
                        video_relative_time=format_fraction(video_rel)
                        if video_rel is not None
                        else None,
                        native_end_time=None,
                        timestamp_valid=not severe_invalid,
                        is_multi_char=tok.is_multi_char,
                        is_empty=tok.is_empty,
                        flags=list(tok.flags),
                    )
                )
                token_id += 1

        updated_raw_chunks.append(updated_raw)

    # 检测相邻两段归属界线附近因时间戳偏移可能引发的重复/遗漏冲突
    for idx in range(len(planned_chunks) - 1):
        b_time = sample_index_to_fraction(planned_chunks[idx].ownership_end_sample, sample_rate)
        left_near = [
            t
            for t in updated_raw_chunks[idx]
            if t.wav_relative_time is not None
            and not t.is_empty
            and abs(Fraction(t.wav_relative_time) - b_time) <= conflict_win_sec
        ]
        right_near = [
            t
            for t in updated_raw_chunks[idx + 1]
            if t.wav_relative_time is not None
            and not t.is_empty
            and abs(Fraction(t.wav_relative_time) - b_time) <= conflict_win_sec
        ]
        for lt in left_near:
            for rt in right_near:
                if lt.text.strip() == rt.text.strip() and (lt.ownership_kept == rt.ownership_kept):
                    boundary_conflicts.append(
                        {
                            "boundary_after_chunk": idx,
                            "boundary_time": format_fraction(b_time),
                            "kind": (
                                "possible_boundary_duplicate"
                                if lt.ownership_kept
                                else "possible_boundary_omission"
                            ),
                            "text": lt.text,
                            "left_chunk_time": lt.wav_relative_time,
                            "right_chunk_time": rt.wav_relative_time,
                        }
                    )

    if dropped_overlap:
        warnings.append(
            f"分段上下文重叠归属过滤排除了 {len(dropped_overlap)} 个越界重叠 token"
            "（原始记录已无损保留于各 chunk.raw_tokens）。"
        )
    if boundary_conflicts:
        warnings.append(
            f"检测到 {len(boundary_conflicts)} 处分段归属界线冲突风险（见 boundary_conflicts）；"
            "基于核心中点的时间归属策略不保证完全消除所有时间戳偏移导致的重复或遗漏。"
        )

    combined_text = "".join(t.text for t in top_tokens if not t.is_empty)
    return (
        updated_raw_chunks,
        top_tokens,
        combined_text,
        dropped_overlap,
        boundary_conflicts,
        warnings,
    )


# endregion
