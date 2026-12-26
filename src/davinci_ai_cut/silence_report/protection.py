"""
描述: 整数采样半开区间运算、语音保护、fallback 簇内保守保留、换气局部证据与安全裁切生成。
主要功能:
    - 统一使用 Fraction 完成精确时间换算（round(wt * sr) 避免微秒量化截断 1 采样）。
    - 执行 E05 规则一（低能量 fallback 簇内 <= min_pause_ms 间隙保守保护，不冻结整个 chunk）。
    - 执行 E05 规则二（通用四层语义：保护分割 -> 独立停顿 > min_pause_ms
      -> 边缘余量 -> >= min_cut_ms）。
    - 执行 E06 局部证据判定（气声缓冲 + 弱气流二次复核，分离安全纯静音或挂起整个候选）。
    - 强制断言所有 suggested_cut_ranges 与保护区间、不确定区间、气声缓冲严格零重叠。
"""

from __future__ import annotations

import array
import math
from fractions import Fraction
from typing import Any

from davinci_ai_cut.common.time_math import format_fraction, parse_rational
from davinci_ai_cut.silence_report.acoustics import (
    ThresholdInfo,
    WindowFeature,
    find_sub_threshold_breath_spans,
    refine_silence_span,
)
from davinci_ai_cut.silence_report.models import SilenceReportConfig, SilenceReportUnusableError
from davinci_ai_cut.video_transcribe import ms_to_fraction, sample_index_to_fraction

# 避免直接导入 video_transcribe 私有函数；仅使用公开导出
# 说明：ms_to_fraction 与 sample_index_to_fraction 在 video_transcribe/models.py 定义

LOW_ENERGY_LABELS: tuple[str, ...] = (
    "silent_like",
    "uncertain",
    "low_energy_hiss_or_breath",
)

# region 整数采样半开区间与精确时间工具


def merge_intervals(intervals: list[tuple[int, int]], total: int) -> list[tuple[int, int]]:
    """
    合并并裁剪整数采样半开区间 [start, end)。

    参数:
        - intervals: 待合并区间列表。
        - total: 有效音频总采样数。

    功能:
        - 输出互不重叠、升序排列的区间列表。
    """
    valid = sorted((max(0, s), min(total, e)) for s, e in intervals if min(total, e) > max(0, s))
    merged: list[tuple[int, int]] = []
    for s, e in valid:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def subtract_intervals(
    base: tuple[int, int],
    cuts: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """
    从半开区间 base 中减去 cuts 集合。

    参数:
        - base: 原始区间 [b0, b1)。
        - cuts: 扣除区间集合。

    功能:
        - 返回剩余有序半开区间列表。
    """
    b0, b1 = base
    if b1 <= b0:
        return []
    merged = merge_intervals(cuts, b1)
    out: list[tuple[int, int]] = []
    cur = b0
    for s, e in merged:
        if e <= cur:
            continue
        if s >= b1:
            break
        if s > cur:
            out.append((cur, min(s, b1)))
        cur = max(cur, e)
    if cur < b1:
        out.append((cur, b1))
    return out


def total_overlap_samples(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> int:
    """
    精确计算两组半开区间集合的总重叠采样数。

    参数:
        - a / b: 区间集合。

    功能:
        - 支撑严格零重叠安全断言。
    """
    max_end = max((e for _, e in a + b), default=0)
    ma = merge_intervals(a, max_end)
    mb = merge_intervals(b, max_end)
    i = j = overlap = 0
    while i < len(ma) and j < len(mb):
        lo = max(ma[i][0], mb[j][0])
        hi = min(ma[i][1], mb[j][1])
        if hi > lo:
            overlap += hi - lo
        if ma[i][1] <= mb[j][1]:
            i += 1
        else:
            j += 1
    return overlap


def fraction_to_sample_index(seconds: Fraction, sample_rate: int, total_samples: int) -> int:
    """
    使用精确有理数 round(seconds * sample_rate) 将秒坐标换算为整数采样索引。

    参数:
        - seconds: Fraction 秒坐标。
        - sample_rate: 采样率（Hz）。
        - total_samples: 有效音频总采样数。

    功能:
        - 避免 int() 对微秒量化时间（如 49499999/1000000）截断 1 采样。
    """
    return max(0, min(total_samples, round(seconds * sample_rate)))


def format_sample_span(
    start_sample: int,
    end_sample: int,
    sample_rate: int,
    video_offset: Fraction | None,
) -> dict[str, Any]:
    """
    格式化采样区间及 WAV / 视频相对精确分数秒坐标。

    参数:
        - start_sample / end_sample: 半开采样端点。
        - sample_rate: 采样率（Hz）。
        - video_offset: 可靠视频偏移 Fraction 秒；不可映射时为 None（绝不伪造）。

    功能:
        - 输出整数采样起止、精确时长、WAV 时间与视频时间（或 null）。
    """
    ws = sample_index_to_fraction(start_sample, sample_rate)
    we = sample_index_to_fraction(end_sample, sample_rate)
    vs = (ws + video_offset) if video_offset is not None else None
    ve = (we + video_offset) if video_offset is not None else None
    return {
        "start_sample": start_sample,
        "end_sample": end_sample,
        "duration": format_fraction(
            sample_index_to_fraction(end_sample - start_sample, sample_rate)
        ),
        "wav_start_time": format_fraction(ws),
        "wav_end_time": format_fraction(we),
        "video_start_time": format_fraction(vs) if vs is not None else None,
        "video_end_time": format_fraction(ve) if ve is not None else None,
    }


# endregion

# region 声学区域聚合、语音保护与 fallback 簇内保守保留


def aggregate_acoustic_regions(
    features: list[WindowFeature],
    sample_rate: int,
    video_offset: Fraction | None,
) -> list[dict[str, Any]]:
    """
    将相邻同标签声学窗口聚合为连续 acoustic_regions。

    参数:
        - features: 已分类的声学窗口列表。
        - sample_rate: 采样率（Hz）。
        - video_offset: 视频相对偏移（不可靠为 None）。

    功能:
        - 输出各连续声学区域的均值/峰值特征及双时间轴坐标。
    """
    regions: list[dict[str, Any]] = []
    i = 0
    while i < len(features):
        lbl = features[i].label
        j = i + 1
        while j < len(features) and features[j].label == lbl:
            j += 1
        s = features[i].start_sample
        e = features[j - 1].end_sample
        rms_vals = [features[k].rms for k in range(i, j)]
        zcr_vals = [features[k].zcr for k in range(i, j)]
        hf_vals = [features[k].hf_diff_ratio for k in range(i, j)]
        regions.append(
            {
                "region_id": len(regions),
                "kind": lbl,
                **format_sample_span(s, e, sample_rate, video_offset),
                "rms_mean": round(sum(rms_vals) / len(rms_vals), 6),
                "rms_max": round(max(rms_vals), 6),
                "zcr_mean": round(sum(zcr_vals) / len(zcr_vals), 4),
                "hf_diff_ratio_mean": round(sum(hf_vals) / len(hf_vals), 4),
            }
        )
        i = j
    return regions


def build_speech_protection_ranges(
    transcript_data: dict[str, Any],
    features: list[WindowFeature],
    acoustic_regions: list[dict[str, Any]],
    sample_rate: int,
    total_samples: int,
    video_offset: Fraction | None,
    cfg: SilenceReportConfig,
) -> tuple[list[dict[str, Any]], list[tuple[int, int]]]:
    """
    结合 ASR token 锚点与声学持续有声段构建语音保护区间。

    参数:
        - transcript_data: 已通过准入的转录 JSON 字典。
        - features / acoustic_regions: 窗口特征与聚合声学区域。
        - sample_rate / total_samples: 采样规格。
        - video_offset: 视频相对偏移。
        - cfg: 配置对象。

    功能:
        - 绝不将下一 token 开始时间视为上一 token 真实结束时间，不伪造 native_end_time。
        - 不因 token 来源为 fallback 而丢弃或直接删除保护锚点。
        - 返回 (speech_protection_ranges, [(token_id, sample_index), ...])。
    """
    win_samples = max(1, round(sample_rate * cfg.coarse_window_ms / 1000.0))
    lead_pad = round(cfg.token_lead_pad_ms * sample_rate / 1000.0)
    trail_pad = round(cfg.token_trail_pad_ms * sample_rate / 1000.0)
    max_extend = round(cfg.max_token_trail_extend_ms * sample_rate / 1000.0)
    min_voiced_samples = round(cfg.min_voiced_acoustic_ms * sample_rate / 1000.0)

    token_pairs: list[tuple[int, int]] = []
    prot_raw: list[tuple[int, int, str, bool, list[int]]] = []
    for tok in transcript_data.get("tokens") or []:
        if tok.get("timestamp_valid") is not True or tok.get("wav_relative_time") is None:
            continue
        wt = parse_rational(tok["wav_relative_time"])
        if wt is None:
            continue
        ts = fraction_to_sample_index(wt, sample_rate, total_samples)
        tid = tok.get("token_id", len(token_pairs))
        token_pairs.append((tid, ts))
        ps = max(0, ts - lead_pad)
        pe = min(total_samples, ts + trail_pad)
        ext_limit = min(total_samples, pe + max_extend)
        win_idx = min(len(features) - 1, pe // win_samples) if features else -1
        while 0 <= win_idx < len(features):
            fw = features[win_idx]
            if fw.start_sample >= ext_limit:
                break
            if fw.label in ("voiced_candidate", "uncertain"):
                pe = max(pe, min(ext_limit, fw.end_sample))
                win_idx += 1
            else:
                break
        if pe > ps:
            prot_raw.append(
                (ps, pe, "asr_token_anchor", bool(tok.get("is_fallback_source")), [tid])
            )
    token_pairs.sort(key=lambda x: (x[1], x[0]))

    for region in acoustic_regions:
        if (
            region["kind"] == "voiced_candidate"
            and (region["end_sample"] - region["start_sample"]) >= min_voiced_samples
        ):
            prot_raw.append(
                (
                    region["start_sample"],
                    region["end_sample"],
                    "acoustic_voiced_candidate",
                    False,
                    [],
                )
            )

    prot_raw.sort(key=lambda x: (x[0], x[1]))
    merged_records: list[dict[str, Any]] = []
    for s, e, basis, has_fb, tids in prot_raw:
        if merged_records and s <= merged_records[-1]["end_sample"]:
            prev = merged_records[-1]
            prev["end_sample"] = max(prev["end_sample"], e)
            prev["has_fallback_source_token"] = prev["has_fallback_source_token"] or has_fb
            if basis not in prev["bases"]:
                prev["bases"].append(basis)
            prev["linked_token_ids"].extend(tids)
        else:
            merged_records.append(
                {
                    "protection_id": len(merged_records),
                    "bases": [basis],
                    "has_fallback_source_token": has_fb,
                    "start_sample": s,
                    "end_sample": e,
                    "linked_token_ids": list(tids),
                }
            )
    for item in merged_records:
        item["linked_token_ids"] = sorted(set(item["linked_token_ids"]))
        item.update(
            format_sample_span(item["start_sample"], item["end_sample"], sample_rate, video_offset)
        )
    return merged_records, token_pairs


def _build_fb_unc_item(
    s: int,
    e: int,
    sample_rate: int,
    video_offset: Fraction | None,
    tok_a: dict[str, Any],
    tok_b: dict[str, Any],
    dt_frac: Fraction,
    cfg: SilenceReportConfig,
) -> dict[str, Any]:
    """
    构造低能量 fallback token 簇内保守保留条目。

    功能:
        - 明确记录 token 对、chunk_id 及精确原始 token 间隔。
    """
    return {
        "kind": "fallback_low_energy_intra_gap",
        "basis": "fallback_token_pair_gap",
        "chunk_id": tok_a.get("chunk_id"),
        "linked_token_ids": [tok_a.get("token_id"), tok_b.get("token_id")],
        "token_gap_duration": format_fraction(dt_frac),
        "start_sample": s,
        "end_sample": e,
        "reason": (
            f"相邻 fallback token（{tok_a.get('token_id')}->{tok_b.get('token_id')}）"
            f"原始间隔 {float(dt_frac) * 1000:.1f}ms <= min_pause_ms={cfg.min_pause_ms}ms，"
            "且未保护间隙处于声学低能量区，保守保留不作自动裁切。"
        ),
        **format_sample_span(s, e, sample_rate, video_offset),
    }


def collect_fallback_intra_gap_uncertain(
    transcript_data: dict[str, Any],
    features: list[WindowFeature],
    total_samples: int,
    sample_rate: int,
    video_offset: Fraction | None,
    cfg: SilenceReportConfig,
    *,
    win_samples: int,
    prot_spans: list[tuple[int, int]],
) -> list[dict[str, Any]]:
    """
    E05 规则一：同一 fallback chunk 内相邻有效 fallback token 间隔 <= min_pause_ms 时，
    将两锚点间落入低能量区的未保护缝隙写入 uncertain_ranges。

    功能:
        - 不冻结整个 fallback chunk，不伪造上一 token 结束时间。
    """
    lead_pad = round(cfg.token_lead_pad_ms * sample_rate / 1000.0)
    trail_pad = round(cfg.token_trail_pad_ms * sample_rate / 1000.0)
    threshold_frac = ms_to_fraction(cfg.min_pause_ms)

    valid_tokens: list[tuple[int, Fraction, dict[str, Any]]] = []
    for tok in transcript_data.get("tokens") or []:
        if tok.get("timestamp_valid") is not True or tok.get("wav_relative_time") is None:
            continue
        wt = parse_rational(tok["wav_relative_time"])
        if wt is None:
            continue
        ts = fraction_to_sample_index(wt, sample_rate, total_samples)
        valid_tokens.append((ts, wt, tok))
    valid_tokens.sort(key=lambda x: (x[0], x[2].get("token_id", 0)))

    merged_prot = merge_intervals(prot_spans, total_samples)
    out: list[dict[str, Any]] = []
    for idx in range(len(valid_tokens) - 1):
        ts_a, wt_a, tok_a = valid_tokens[idx]
        ts_b, wt_b, tok_b = valid_tokens[idx + 1]
        if (
            tok_a.get("is_fallback_source") is not True
            or tok_b.get("is_fallback_source") is not True
        ):
            continue
        chunk_a, chunk_b = tok_a.get("chunk_id"), tok_b.get("chunk_id")
        if chunk_a is not None and chunk_b is not None and chunk_a != chunk_b:
            continue
        dt_frac = wt_b - wt_a
        if dt_frac <= 0 or dt_frac > threshold_frac:
            continue
        gap_lo = min(total_samples, ts_a + trail_pad)
        gap_hi = max(0, ts_b - lead_pad)
        if gap_hi <= gap_lo or not features:
            continue
        for u_lo, u_hi in subtract_intervals((gap_lo, gap_hi), merged_prot):
            w_start = max(0, u_lo // win_samples)
            w_end = min(len(features) - 1, (u_hi - 1) // win_samples)
            cur_s: int | None = None
            cur_e: int | None = None
            for wi in range(w_start, w_end + 1):
                fw = features[wi]
                seg_s = max(u_lo, fw.start_sample)
                seg_e = min(u_hi, fw.end_sample)
                if seg_e <= seg_s:
                    continue
                if fw.label in LOW_ENERGY_LABELS:
                    if cur_s is None:
                        cur_s, cur_e = seg_s, seg_e
                    elif seg_s <= cur_e:
                        cur_e = seg_e
                    else:
                        out.append(
                            _build_fb_unc_item(
                                cur_s, cur_e, sample_rate, video_offset, tok_a, tok_b, dt_frac, cfg
                            )
                        )
                        cur_s, cur_e = seg_s, seg_e
                elif cur_s is not None and cur_e is not None:
                    out.append(
                        _build_fb_unc_item(
                            cur_s, cur_e, sample_rate, video_offset, tok_a, tok_b, dt_frac, cfg
                        )
                    )
                    cur_s = cur_e = None
            if cur_s is not None and cur_e is not None:
                out.append(
                    _build_fb_unc_item(
                        cur_s, cur_e, sample_rate, video_offset, tok_a, tok_b, dt_frac, cfg
                    )
                )
    return out


# endregion

# region 疑似换气局部证据判定与安全裁切生成


def _build_token_proximity(
    bs: int,
    be: int,
    token_samples: list[tuple[int, int]],
    sample_rate: int,
    edge_attach_ms: int,
) -> dict[str, Any]:
    """
    计算气声子区间 [bs, be) 与最近有效 ASR token 锚点的距离与关系分类。

    功能:
        - 独立输出 token_relation，不与几何边缘位置混淆。
    """
    prev_tok = max((t for t in token_samples if t[1] <= bs), key=lambda x: x[1], default=None)
    next_tok = min((t for t in token_samples if t[1] >= be), key=lambda x: x[1], default=None)
    inside_ids = [tid for tid, ts in token_samples if bs < ts < be]
    prev_ms = round((bs - prev_tok[1]) * 1000.0 / sample_rate, 1) if prev_tok is not None else None
    next_ms = round((next_tok[1] - be) * 1000.0 / sample_rate, 1) if next_tok is not None else None
    near_prev = (prev_ms is not None) and (prev_ms <= edge_attach_ms)
    near_next = (next_ms is not None) and (next_ms <= edge_attach_ms)
    if inside_ids:
        token_rel = "token_inside"
    elif near_prev and near_next:
        token_rel = "near_both_tokens"
    elif near_prev:
        token_rel = "near_prev_token"
    elif near_next:
        token_rel = "near_next_token"
    else:
        token_rel = "far_from_tokens"
    return {
        "prev_token_id": prev_tok[0] if prev_tok is not None else None,
        "prev_token_dist_ms": prev_ms,
        "next_token_id": next_tok[0] if next_tok is not None else None,
        "next_token_dist_ms": next_ms,
        "inside_token_ids": inside_ids,
        "token_relation": token_rel,
    }


def evaluate_mixed_breath_candidate(
    cand: dict[str, Any],
    *,
    acoustic_regions: list[dict[str, Any]],
    features: list[WindowFeature],
    thr: ThresholdInfo,
    speech_protection_ranges: list[dict[str, Any]],
    other_unc_spans: list[tuple[int, int]],
    token_samples: list[tuple[int, int]],
    sample_rate: int,
    total_samples: int,
    video_offset: Fraction | None,
    cfg: SilenceReportConfig,
) -> dict[str, Any]:
    """
    对含疑似换气/宽带气声的停顿候选执行 E06 局部证据判定。

    功能:
        - 保留全部气声证据段及其缓冲余量（±60ms / 弱气流复核 ±40ms）。
        - 仅当扣除气声缓冲与保护后仍存在严格 > min_pause_ms 的连续安全纯静音子区间时，
          才对其施加标准留白生成裁切建议；否则整段挂起（suspended_ambiguous_breath）。
    """
    cs, ce = cand["start_sample"], cand["end_sample"]
    is_head, is_tail = bool(cand["is_head"]), bool(cand["is_tail"])
    guard_s = round(cfg.breath_guard_ms * sample_rate / 1000.0)
    sub_guard_s = round(cfg.sub_breath_guard_ms * sample_rate / 1000.0)
    edge_attach_s = round(cfg.breath_edge_attach_ms * sample_rate / 1000.0)
    edge_tol = round(cfg.edge_tol_ms * sample_rate / 1000.0)
    keep_head = round(cfg.keep_head_ms * sample_rate / 1000.0)
    keep_tail = round(cfg.keep_tail_ms * sample_rate / 1000.0)
    edge_keep = round(cfg.edge_keep_ms * sample_rate / 1000.0)
    min_pause_frac = ms_to_fraction(cfg.min_pause_ms)
    min_cut_frac = ms_to_fraction(cfg.min_cut_ms)
    prot_spans = [(p["start_sample"], p["end_sample"]) for p in speech_protection_ranges]

    def classify_pos(bs: int, be: int) -> tuple[str, int, int]:
        d_start = bs - cs
        d_end = ce - be
        near_start = d_start <= edge_attach_s
        near_end = d_end <= edge_attach_s
        if near_start and near_end:
            pos = "spanning"
        elif near_start:
            pos = "leading_edge"
        elif near_end:
            pos = "trailing_edge"
        else:
            pos = "interior"
        return pos, d_start, d_end

    breath_evidence: list[dict[str, Any]] = []
    guarded_spans: list[tuple[int, int]] = []
    sub_breath_note: str | None = None

    for region in acoustic_regions:
        if region["kind"] != "low_energy_hiss_or_breath":
            continue
        if region["end_sample"] <= cs or region["start_sample"] >= ce:
            continue
        bs, be = max(cs, region["start_sample"]), min(ce, region["end_sample"])
        pos, d_start, d_end = classify_pos(bs, be)
        gs, ge = max(cs, bs - guard_s), min(ce, be + guard_s)
        guarded_spans.append((gs, ge))
        tok_prox = _build_token_proximity(
            bs, be, token_samples, sample_rate, cfg.breath_edge_attach_ms
        )
        breath_evidence.append(
            {
                "source": "low_energy_hiss_or_breath",
                "region_id": region["region_id"],
                **format_sample_span(bs, be, sample_rate, video_offset),
                "guarded_start_sample": gs,
                "guarded_end_sample": ge,
                "guard_ms": cfg.breath_guard_ms,
                "rms_mean": region["rms_mean"],
                "rms_max": region["rms_max"],
                "zcr_mean": region["zcr_mean"],
                "hf_diff_ratio_mean": region["hf_diff_ratio_mean"],
                "dist_to_cand_start_ms": round(d_start * 1000.0 / sample_rate, 1),
                "dist_to_cand_end_ms": round(d_end * 1000.0 / sample_rate, 1),
                "position": pos,
                **tok_prox,
            }
        )

    if cfg.enable_sub_breath_guard and thr.noise_floor_reliable:
        sub_hits, sub_breath_note = find_sub_threshold_breath_spans(
            features, cs, ce, sample_rate, thr, cfg
        )
        for sh in sub_hits:
            bs, be = sh["start_sample"], sh["end_sample"]
            pos, d_start, d_end = classify_pos(bs, be)
            gs, ge = max(cs, bs - sub_guard_s), min(ce, be + sub_guard_s)
            guarded_spans.append((gs, ge))
            tok_prox = _build_token_proximity(
                bs, be, token_samples, sample_rate, cfg.breath_edge_attach_ms
            )
            breath_evidence.append(
                {
                    "source": "sub_threshold_elevated_hiss",
                    "region_id": None,
                    **format_sample_span(bs, be, sample_rate, video_offset),
                    "guarded_start_sample": gs,
                    "guarded_end_sample": ge,
                    "guard_ms": cfg.sub_breath_guard_ms,
                    "rms_mean": sh["rms_mean"],
                    "rms_max": sh["rms_max"],
                    "zcr_mean": sh["zcr_mean"],
                    "hf_diff_ratio_mean": sh["hf_diff_ratio_mean"],
                    "dist_to_cand_start_ms": round(d_start * 1000.0 / sample_rate, 1),
                    "dist_to_cand_end_ms": round(d_end * 1000.0 / sample_rate, 1),
                    "position": pos,
                    **tok_prox,
                }
            )

    if is_head and is_tail:
        return {
            "resolution": "suspended_ambiguous_breath",
            "local_decision_reason": "候选覆盖整段音频，禁止自动建议整段裁切。",
            "sub_breath_note": sub_breath_note,
            "breath_evidence": breath_evidence,
            "guarded_breath_spans": merge_intervals(guarded_spans, total_samples),
            "qualifying_safe_silence_subspans": [],
            "suggested_cuts": [],
        }

    merged_guarded = merge_intervals(guarded_spans, total_samples)
    forbidden_spans = merge_intervals(merged_guarded + other_unc_spans + prot_spans, total_samples)
    safe_subspans = subtract_intervals(
        (cs, ce), merge_intervals(merged_guarded + prot_spans, total_samples)
    )
    qualifying = [
        sp
        for sp in safe_subspans
        if sample_index_to_fraction(sp[1] - sp[0], sample_rate) > min_pause_frac
    ]

    suggested_cuts: list[dict[str, Any]] = []
    for ss, se in qualifying:
        sub_dur_frac = sample_index_to_fraction(se - ss, sample_rate)
        at_file_head = is_head and ss <= edge_tol
        at_file_tail = is_tail and se >= total_samples - edge_tol
        if cfg.apply_keep_margins_on_sub_silence:
            m_start = 0 if at_file_head else ss + keep_head
            if at_file_tail:
                m_end = total_samples
            elif at_file_head:
                m_end = se - edge_keep
            else:
                m_end = se - keep_tail
        else:
            m_start = 0 if at_file_head else (ss + keep_head if ss == cs else ss)
            if at_file_tail:
                m_end = total_samples
            elif at_file_head:
                m_end = se - edge_keep
            else:
                m_end = se - keep_tail if se == ce else se

        if m_end <= m_start:
            continue
        rem = subtract_intervals((m_start, m_end), forbidden_spans)
        for rs, re_ in rem:
            if sample_index_to_fraction(re_ - rs, sample_rate) < min_cut_frac:
                continue
            suggested_cuts.append(
                {
                    "source_candidate_id": cand["candidate_id"],
                    "was_split_by_protection": (ss != cs or se != ce),
                    "sub_pause_start_sample": ss,
                    "sub_pause_end_sample": se,
                    "sub_pause_duration": format_fraction(sub_dur_frac),
                    "margin_applied": {
                        "head_ms": (
                            0
                            if at_file_head
                            else (
                                cfg.keep_head_ms
                                if (cfg.apply_keep_margins_on_sub_silence or ss == cs)
                                else 0
                            )
                        ),
                        "tail_ms": (
                            0
                            if at_file_tail
                            else (
                                cfg.edge_keep_ms
                                if at_file_head
                                else (
                                    cfg.keep_tail_ms
                                    if (cfg.apply_keep_margins_on_sub_silence or se == ce)
                                    else 0
                                )
                            )
                        ),
                        "breath_guard_ms": cfg.breath_guard_ms,
                    },
                    **format_sample_span(rs, re_, sample_rate, video_offset),
                    "cut_reason": (
                        f"来自 {cand['kind']} 局部证据分离（resolution=partial_safe_silence_cut），"
                        f"安全纯静音子区间 {float(sub_dur_frac) * 1000:.1f}ms"
                        f" > {cfg.min_pause_ms}ms，已扣气声缓冲及边缘余量。"
                    ),
                }
            )

    if suggested_cuts:
        max_q_ms = max((e - s) * 1000.0 / sample_rate for s, e in qualifying)
        return {
            "resolution": "partial_safe_silence_cut",
            "local_decision_reason": (
                f"扣除气声缓冲与保护后仍存在 {len(qualifying)} 段严格 > {cfg.min_pause_ms}ms "
                f"的连续安全纯静音子区间（最长 {max_q_ms:.1f}ms），"
                "仅裁切安全纯静音部分并保留全部气声证据段。"
            ),
            "sub_breath_note": sub_breath_note,
            "breath_evidence": breath_evidence,
            "guarded_breath_spans": merged_guarded,
            "qualifying_safe_silence_subspans": [
                format_sample_span(s, e, sample_rate, video_offset) for s, e in qualifying
            ],
            "suggested_cuts": suggested_cuts,
        }

    max_s_ms = max(((e - s) * 1000.0 / sample_rate for s, e in safe_subspans), default=0.0)
    return {
        "resolution": "suspended_ambiguous_breath",
        "local_decision_reason": (
            f"扣除气声缓冲（弱气流复核={cfg.enable_sub_breath_guard}）与保护后，"
            f"无任何严格 > {cfg.min_pause_ms}ms 的连续安全纯静音子区间"
            f"（最长残留安全段 {max_s_ms:.1f}ms），整段候选保守挂起。"
        ),
        "sub_breath_note": sub_breath_note,
        "breath_evidence": breath_evidence,
        "guarded_breath_spans": merged_guarded,
        "qualifying_safe_silence_subspans": [],
        "suggested_cuts": [],
    }


def build_pause_candidates(
    samples: array.array[float],
    features: list[WindowFeature],
    thr: ThresholdInfo,
    sample_rate: int,
    total_samples: int,
    video_offset: Fraction | None,
    cfg: SilenceReportConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """
    聚合静音及含气声的停顿候选，并执行严格 '>' min_pause_ms 阈值初筛。

    功能:
        - 对纯 silent_like 候选应用 10ms 粗检 + 连续 K=4 细边界定位。
        - 返回 (pause_candidates, exact_threshold_excluded, below_threshold_excluded_count)。
    """
    win_samples = max(1, round(sample_rate * cfg.coarse_window_ms / 1000.0))
    threshold_frac = ms_to_fraction(cfg.min_pause_ms)
    edge_tol = round(cfg.edge_tol_ms * sample_rate / 1000.0)
    candidates: list[dict[str, Any]] = []
    exact_excluded: list[dict[str, Any]] = []
    below_count = 0

    k = 0
    while k < len(features):
        if features[k].label not in ("silent_like", "low_energy_hiss_or_breath"):
            k += 1
            continue
        m = k
        has_sil = False
        has_breath = False
        while m < len(features) and features[m].label in (
            "silent_like",
            "low_energy_hiss_or_breath",
        ):
            if features[m].label == "silent_like":
                has_sil = True
            else:
                has_breath = True
            m += 1
        rs = features[k].start_sample
        re_ = features[m - 1].end_sample
        if has_sil and not has_breath:
            rs, re_ = refine_silence_span(
                samples,
                rs,
                re_,
                thr.silence_threshold,
                win_samples,
                cfg.boundary_consecutive_samples,
            )
        k = m
        if re_ <= rs:
            continue
        dur_frac = sample_index_to_fraction(re_ - rs, sample_rate)
        if dur_frac == threshold_frac:
            exact_excluded.append(
                {
                    **format_sample_span(rs, re_, sample_rate, video_offset),
                    "reason": f"恰好等于 min_pause_ms={cfg.min_pause_ms}ms，严格 '>' 不入选。",
                }
            )
            continue
        if dur_frac < threshold_frac:
            below_count += 1
            continue

        is_head = rs <= edge_tol
        is_tail = re_ >= total_samples - edge_tol
        if has_sil and has_breath:
            kind, conf = "mixed_pause_and_breath", "low"
        elif has_breath:
            kind, conf = "suspected_breath", "low"
        elif is_head:
            kind, conf = "head_silence", ("high" if thr.noise_floor_reliable else "low")
        elif is_tail:
            kind, conf = "tail_silence", ("high" if thr.noise_floor_reliable else "low")
        else:
            kind, conf = "silence", ("high" if thr.noise_floor_reliable else "low")

        candidates.append(
            {
                "candidate_id": len(candidates),
                "kind": kind,
                "confidence": conf,
                "is_head": is_head,
                "is_tail": is_tail,
                "contains_suspected_breath": has_breath,
                "contains_silent_like": has_sil,
                **format_sample_span(rs, re_, sample_rate, video_offset),
            }
        )
    return candidates, exact_excluded, below_count


def generate_safe_cut_ranges(
    pause_candidates: list[dict[str, Any]],
    *,
    acoustic_regions: list[dict[str, Any]],
    features: list[WindowFeature],
    thr: ThresholdInfo,
    speech_protection_ranges: list[dict[str, Any]],
    uncertain_ranges: list[dict[str, Any]],
    token_samples: list[tuple[int, int]],
    sample_rate: int,
    total_samples: int,
    video_offset: Fraction | None,
    video_duration: Fraction | None = None,
    cfg: SilenceReportConfig,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[tuple[int, int]]]:
    """
    执行 E05 四层语义分割重验与 E06 局部证据分流，生成零重叠安全建议裁切区间。

    功能:
        - 层 1：仅以 speech_protection_ranges 分割普通候选。
        - 层 2：分割后独立停顿重新检查严格 '>' min_pause_ms。
        - 层 3：应用普通边缘保留量（严禁之后再次要求 '>' min_pause_ms）。
        - 层 3.5：扣除不确定区间（局部零重叠，不触发层 2 重验）。
        - 层 4：过滤 '<' min_cut_ms 的最终建议裁切区间。
        - 含疑似换气候选走 evaluate_mixed_breath_candidate。
        - 强制断言与保护区间、不确定区间及气声缓冲全部零重叠，且不越过有效音频范围。
    """
    threshold_frac = ms_to_fraction(cfg.min_pause_ms)
    min_cut_frac = ms_to_fraction(cfg.min_cut_ms)
    keep_head = round(cfg.keep_head_ms * sample_rate / 1000.0)
    keep_tail = round(cfg.keep_tail_ms * sample_rate / 1000.0)
    edge_keep = round(cfg.edge_keep_ms * sample_rate / 1000.0)
    edge_tol = round(cfg.edge_tol_ms * sample_rate / 1000.0)

    prot_spans = [(p["start_sample"], p["end_sample"]) for p in speech_protection_ranges]
    unc_spans = [(u["start_sample"], u["end_sample"]) for u in uncertain_ranges]
    non_breath_unc_spans = [
        (u["start_sample"], u["end_sample"])
        for u in uncertain_ranges
        if u["kind"] != "suspected_breath_or_soft_speech"
    ]
    merged_prot = merge_intervals(prot_spans, total_samples)
    merged_unc = merge_intervals(unc_spans, total_samples)
    all_guarded_breath: list[tuple[int, int]] = []

    cuts: list[dict[str, Any]] = []
    excl_by_prot: list[dict[str, Any]] = []
    excl_after_split: list[dict[str, Any]] = []
    excl_by_unc: list[dict[str, Any]] = []
    excl_by_min_cut: list[dict[str, Any]] = []
    suspended_breath: list[dict[str, Any]] = []

    for cand in pause_candidates:
        cs, ce = cand["start_sample"], cand["end_sample"]
        is_head, is_tail = cand["is_head"], cand["is_tail"]

        if cfg.enable_local_breath_evidence and cand["kind"] in (
            "mixed_pause_and_breath",
            "suspected_breath",
        ):
            ev = evaluate_mixed_breath_candidate(
                cand,
                acoustic_regions=acoustic_regions,
                features=features,
                thr=thr,
                speech_protection_ranges=speech_protection_ranges,
                other_unc_spans=non_breath_unc_spans,
                token_samples=token_samples,
                sample_rate=sample_rate,
                total_samples=total_samples,
                video_offset=video_offset,
                cfg=cfg,
            )
            cand["resolution"] = ev["resolution"]
            cand["local_decision_reason"] = ev["local_decision_reason"]
            cand["sub_breath_note"] = ev["sub_breath_note"]
            cand["breath_evidence"] = ev["breath_evidence"]
            cand["qualifying_safe_silence_subspans"] = ev["qualifying_safe_silence_subspans"]
            all_guarded_breath.extend(ev["guarded_breath_spans"])
            if ev["suggested_cuts"]:
                for sc in ev["suggested_cuts"]:
                    sc["cut_id"] = len(cuts)
                    cuts.append(sc)
            else:
                suspended_breath.append(
                    {
                        "candidate_id": cand["candidate_id"],
                        "kind": cand["kind"],
                        "resolution": ev["resolution"],
                        **format_sample_span(cs, ce, sample_rate, video_offset),
                        "reason": ev["local_decision_reason"],
                    }
                )
            continue

        if is_head and is_tail:
            excl_by_prot.append(
                {
                    "candidate_id": cand["candidate_id"],
                    **format_sample_span(cs, ce, sample_rate, video_offset),
                    "reason": "候选覆盖整段音频，禁止自动建议整段删除。",
                }
            )
            continue

        # 层 1：语音保护拆分
        sub_pauses = subtract_intervals((cs, ce), merged_prot)
        if not sub_pauses:
            excl_by_prot.append(
                {
                    "candidate_id": cand["candidate_id"],
                    **format_sample_span(cs, ce, sample_rate, video_offset),
                    "reason": "被 speech_protection_ranges 完全覆盖。",
                }
            )
            continue
        was_split = sub_pauses != [(cs, ce)]
        for ss, se in sub_pauses:
            # 层 2：拆分后的独立停顿严格 > min_pause_ms
            sub_dur_frac = sample_index_to_fraction(se - ss, sample_rate)
            if sub_dur_frac <= threshold_frac:
                hit_pids = [
                    p["protection_id"]
                    for p in speech_protection_ranges
                    if p["end_sample"] >= ss and p["start_sample"] <= se
                ]
                excl_after_split.append(
                    {
                        "candidate_id": cand["candidate_id"],
                        "original_candidate_duration": cand["duration"],
                        "exact_threshold": sub_dur_frac == threshold_frac,
                        "split_by_protection_ids": hit_pids,
                        **format_sample_span(ss, se, sample_rate, video_offset),
                        "reason": (
                            f"经 speech_protection_ranges 分割/裁剪后独立停顿为 "
                            f"{float(sub_dur_frac) * 1000:.3f}ms "
                            f"{'==' if sub_dur_frac == threshold_frac else '<'} "
                            f"min_pause_ms={cfg.min_pause_ms}ms，严格 '>' 规则退出可裁切候选。"
                        ),
                    }
                )
                continue

            # 层 3：普通边缘保留量扣除（不再二次校验 > min_pause_ms）
            sub_is_head = is_head and ss <= edge_tol
            sub_is_tail = is_tail and se >= total_samples - edge_tol
            if sub_is_head and sub_is_tail:
                excl_by_prot.append(
                    {
                        "candidate_id": cand["candidate_id"],
                        **format_sample_span(ss, se, sample_rate, video_offset),
                        "reason": "子停顿覆盖整段音频，禁止自动建议整段删除。",
                    }
                )
                continue
            if sub_is_head:
                m_start, m_end = 0, se - edge_keep
                margin_applied = {"head_ms": 0, "tail_ms": cfg.edge_keep_ms}
            elif sub_is_tail:
                m_start, m_end = ss + edge_keep, total_samples
                margin_applied = {"head_ms": cfg.edge_keep_ms, "tail_ms": 0}
            else:
                m_start, m_end = ss + keep_head, se - keep_tail
                margin_applied = {"head_ms": cfg.keep_head_ms, "tail_ms": cfg.keep_tail_ms}

            if m_end <= m_start:
                excl_by_min_cut.append(
                    {
                        "candidate_id": cand["candidate_id"],
                        "stage": "after_margin",
                        **format_sample_span(ss, se, sample_rate, video_offset),
                        "reason": "独立停顿扣除边缘保留余量后剩余长度 <= 0。",
                    }
                )
                continue

            # 层 3.5：局部避让不确定区间
            rem = subtract_intervals((m_start, m_end), merged_unc)
            if not rem:
                excl_by_unc.append(
                    {
                        "candidate_id": cand["candidate_id"],
                        **format_sample_span(m_start, m_end, sample_rate, video_offset),
                        "reason": "扣除边缘余量后被 uncertain_ranges 完全覆盖。",
                    }
                )
                continue

            # 层 4：最小建议裁切长度（>= min_cut_ms）
            for rs, re_ in rem:
                dur_f = sample_index_to_fraction(re_ - rs, sample_rate)
                if dur_f < min_cut_frac:
                    excl_by_min_cut.append(
                        {
                            "candidate_id": cand["candidate_id"],
                            "stage": (
                                "after_uncertain_subtract"
                                if len(rem) > 1 or rem != [(m_start, m_end)]
                                else "after_margin"
                            ),
                            **format_sample_span(rs, re_, sample_rate, video_offset),
                            "reason": (
                                f"扣除余量与不确定区间后剩余 {float(dur_f) * 1000:.2f}ms "
                                f"< min_cut_ms={cfg.min_cut_ms}ms。"
                            ),
                        }
                    )
                    continue
                cuts.append(
                    {
                        "cut_id": len(cuts),
                        "source_candidate_id": cand["candidate_id"],
                        "was_split_by_protection": was_split,
                        "sub_pause_start_sample": ss,
                        "sub_pause_end_sample": se,
                        "sub_pause_duration": format_fraction(sub_dur_frac),
                        "margin_applied": margin_applied,
                        **format_sample_span(rs, re_, sample_rate, video_offset),
                        "cut_reason": (
                            f"来自 {cand['kind']} 的独立停顿（{float(sub_dur_frac) * 1000:.1f}ms > "
                            f"{cfg.min_pause_ms}ms），已扣边缘余量并避开不确定区间。"
                        ),
                    }
                )

    excl_by_video_bounds: list[dict[str, Any]] = []
    clamped_by_video_bounds: list[dict[str, Any]] = []
    if video_offset is not None and video_duration is not None:
        # 方案 B：使用精确有理数向内计算有效视频范围对应的整数采样闭开边界
        lower_sample = max(0, math.ceil(-video_offset * sample_rate))
        upper_sample = min(total_samples, math.floor((video_duration - video_offset) * sample_rate))
        bounded_cuts: list[dict[str, Any]] = []
        for item in cuts:
            orig_s = item["start_sample"]
            orig_e = item["end_sample"]
            new_s = max(orig_s, lower_sample)
            new_e = min(orig_e, upper_sample)
            if new_e <= new_s:
                excl_by_video_bounds.append(
                    {
                        "candidate_id": item.get("source_candidate_id"),
                        "original_start_sample": orig_s,
                        "original_end_sample": orig_e,
                        **format_sample_span(orig_s, orig_e, sample_rate, video_offset),
                        "video_lower_sample": lower_sample,
                        "video_upper_sample": upper_sample,
                        "reason": "映射后的裁切区间完全位于有效视频时间范围之外，已移除。",
                    }
                )
                continue
            if new_s != orig_s or new_e != orig_e:
                new_dur_f = sample_index_to_fraction(new_e - new_s, sample_rate)
                clamped_by_video_bounds.append(
                    {
                        "candidate_id": item.get("source_candidate_id"),
                        "original_start_sample": orig_s,
                        "original_end_sample": orig_e,
                        "clamped_start_sample": new_s,
                        "clamped_end_sample": new_e,
                        "trimmed_head_samples": new_s - orig_s,
                        "trimmed_tail_samples": orig_e - new_e,
                        "video_lower_sample": lower_sample,
                        "video_upper_sample": upper_sample,
                    }
                )
                # 裁剪后仅重新校验 min_cut_ms，严禁重新应用 min_pause_ms
                if new_dur_f < min_cut_frac:
                    excl_by_min_cut.append(
                        {
                            "candidate_id": item.get("source_candidate_id"),
                            "stage": "after_video_bounds_clamp",
                            "original_start_sample": orig_s,
                            "original_end_sample": orig_e,
                            **format_sample_span(new_s, new_e, sample_rate, video_offset),
                            "reason": (
                                f"按有效视频范围向内裁剪后剩余 {float(new_dur_f) * 1000:.2f}ms "
                                f"< min_cut_ms={cfg.min_cut_ms}ms。"
                            ),
                        }
                    )
                    continue
                updated = {
                    **item,
                    "video_bounds_clamped": True,
                    "original_start_sample": orig_s,
                    "original_end_sample": orig_e,
                    **format_sample_span(new_s, new_e, sample_rate, video_offset),
                }
                bounded_cuts.append(updated)
            else:
                bounded_cuts.append(item)
        for new_idx, item in enumerate(bounded_cuts):
            item["cut_id"] = new_idx
        cuts = bounded_cuts

    # 生产安全检查使用显式异常，避免 python -O 移除 assert
    cut_spans = [(c["start_sample"], c["end_sample"]) for c in cuts]
    previous_end: int | None = None
    for s, e in cut_spans:
        if previous_end is not None and s < previous_end:
            raise SilenceReportUnusableError("建议裁切区间必须有序且互不重叠。")
        previous_end = e
        if not (0 <= s < e <= total_samples):
            raise SilenceReportUnusableError(f"裁切区间越界：[{s}, {e}) / {total_samples}")
        if video_offset is not None and video_duration is not None:
            vs = sample_index_to_fraction(s, sample_rate) + video_offset
            ve = sample_index_to_fraction(e, sample_rate) + video_offset
            if vs < 0 or ve > video_duration:
                raise SilenceReportUnusableError(
                    f"裁切区间映射后超出有效视频范围：[{vs}, {ve}] / [0, {video_duration}]"
                )
    if total_overlap_samples(cut_spans, prot_spans) != 0:
        raise SilenceReportUnusableError("建议裁切与保护区间存在重叠。")
    if total_overlap_samples(cut_spans, unc_spans) != 0:
        raise SilenceReportUnusableError("建议裁切与不确定区间存在重叠。")
    if total_overlap_samples(cut_spans, all_guarded_breath) != 0:
        raise SilenceReportUnusableError("建议裁切与气声缓冲存在重叠。")

    return (
        cuts,
        {
            "excluded_by_protection": excl_by_prot,
            "excluded_after_protection_split": excl_after_split,
            "excluded_by_uncertain": excl_by_unc,
            "excluded_by_video_bounds": excl_by_video_bounds,
            "clamped_by_video_bounds": clamped_by_video_bounds,
            "excluded_by_min_cut": excl_by_min_cut,
            "suspended_breath_candidates": suspended_breath,
        },
        all_guarded_breath,
    )


# endregion
