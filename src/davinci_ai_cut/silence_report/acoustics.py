"""
描述: 16kHz 单声道 PCM 多特征声学分析、鲁棒噪声底估计与 E01 细边界定位。
主要功能:
    - 提取非重叠声学窗口特征（RMS、ZCR、差分高频能量比、能量变化；末尾不完整窗按实际样本数计算）。
    - 基于 p15/p95 分位数鲁棒估计静音与有声阈值，识别数字静音、连续高能量语音与低信噪比。
    - 将窗口分类为 silent_like / low_energy_hiss_or_breath / voiced_candidate /
      transient_candidate / uncertain。
    - 实现 10ms 粗检 + 连续 K 采样（默认 K=4）过门限细边界定位，未命中时保守回退至粗检边界。
    - 实现候选内弱气流二次复核（含高底噪/响度放大成片门限护栏）。
"""

from __future__ import annotations

import array
import math
from dataclasses import asdict, dataclass
from typing import Any

from davinci_ai_cut.silence_report.models import SilenceReportConfig

# region 数据结构


@dataclass(frozen=True)
class WindowFeature:
    """
    单个非重叠声学窗口特征。

    参数:
        - idx: 窗口序号。
        - start_sample: 起始采样索引（含）。
        - end_sample: 结束采样索引（不含）。
        - rms / zcr / hf_diff_ratio / energy_delta / energy_rel_change: 声学特征。
        - label: 窗级分类标签。

    功能:
        - 作为后续区间聚合、气声复核及停顿候选构建的基础单元。
    """

    idx: int
    start_sample: int
    end_sample: int
    rms: float
    zcr: float
    hf_diff_ratio: float
    energy_delta: float
    energy_rel_change: float
    label: str = "uncertain"


@dataclass(frozen=True)
class ThresholdInfo:
    """
    鲁棒底噪与语音参考阈值估计摘要。

    功能:
        - 避免拍桌等极端瞬态污染阈值，并显式标识不可靠场景。
    """

    is_digital_silence: bool
    noise_floor_reliable: bool
    continuous_speech_suspected: bool
    low_snr_detected: bool
    p10_rms: float
    p15_rms: float
    p20_rms: float
    p50_rms: float
    p95_rms: float
    p99_rms: float
    max_rms: float
    silence_threshold: float
    voiced_threshold: float
    reason: str | None = None


# endregion

# region 声学特征提取与阈值估计


def _calc_slice_metrics(
    samples: array.array[float],
    start: int,
    end: int,
) -> tuple[float, float, float]:
    """
    计算采样区间 [start, end) 的 (rms, zcr, hf_diff_ratio)。

    参数:
        - samples: 归一化单声道浮点采样序列。
        - start / end: 整数半开区间端点。

    功能:
        - 无 NumPy 依赖完成时域能量、过零率与一阶差分高频比计算。
    """
    count = end - start
    if count <= 0:
        return 0.0, 0.0, 0.0
    total_sq = 0.0
    diff_sq = 0.0
    zero_crossings = 0
    prev = samples[start]
    total_sq += prev * prev
    for idx in range(start + 1, end):
        cur = samples[idx]
        total_sq += cur * cur
        delta = cur - prev
        diff_sq += delta * delta
        if (cur >= 0.0) != (prev >= 0.0):
            zero_crossings += 1
        prev = cur
    rms = math.sqrt(total_sq / count)
    if rms == 0.0:
        return 0.0, 0.0, 0.0
    zcr = zero_crossings / (count - 1) if count > 1 else 0.0
    hf_ratio = diff_sq / (total_sq + 1e-12)
    return rms, zcr, hf_ratio


def extract_window_features(
    samples: array.array[float],
    sample_rate: int,
    window_ms: int,
) -> list[WindowFeature]:
    """
    提取非重叠窗口声学特征（保留末尾不完整窗，按实际样本数计算）。

    参数:
        - samples: 归一化浮点采样序列。
        - sample_rate: 采样率（Hz）。
        - window_ms: 窗口时长（毫秒）。

    功能:
        - 严禁丢弃末尾不足一个窗口的样本。
    """
    win = max(1, round(sample_rate * window_ms / 1000.0))
    total = len(samples)
    if total == 0:
        return []
    out: list[WindowFeature] = []
    prev_rms = 0.0
    for idx, start in enumerate(range(0, total, win)):
        end = min(total, start + win)
        rms, zcr, hf_ratio = _calc_slice_metrics(samples, start, end)
        delta = (rms - prev_rms) if idx > 0 else 0.0
        rel = (abs(delta) / max(prev_rms, 1e-4)) if idx > 0 else 0.0
        out.append(
            WindowFeature(
                idx=idx,
                start_sample=start,
                end_sample=end,
                rms=rms,
                zcr=zcr,
                hf_diff_ratio=hf_ratio,
                energy_delta=delta,
                energy_rel_change=rel,
            )
        )
        prev_rms = rms
    return out


def _percentile(sorted_vals: list[float], q: float) -> float:
    """
    从已升序排列的列表中取指定分位值。

    参数:
        - sorted_vals: 升序数值列表。
        - q: 分位比例 [0, 1]。

    功能:
        - 与阶段 3B.1 原型保持完全一致的索引口径。
    """
    if not sorted_vals:
        return 0.0
    pos = min(len(sorted_vals) - 1, max(0, int((len(sorted_vals) - 1) * q)))
    return sorted_vals[pos]


def estimate_acoustic_thresholds(
    features: list[WindowFeature],
    cfg: SilenceReportConfig,
) -> ThresholdInfo:
    """
    基于 p15 / p95 鲁棒估计噪声底与语音参考能量阈值。

    参数:
        - features: 窗口特征列表。
        - cfg: 配置对象。

    功能:
        - 检测全零数字静音、疑似连续高能量语音与低信噪比弱信号场景。
        - 不使用 max_rms 参与动态阈值计算，防止拍桌瞬态污染。
    """
    if not features:
        return ThresholdInfo(
            is_digital_silence=True,
            noise_floor_reliable=False,
            continuous_speech_suspected=False,
            low_snr_detected=True,
            p10_rms=0.0,
            p15_rms=0.0,
            p20_rms=0.0,
            p50_rms=0.0,
            p95_rms=0.0,
            p99_rms=0.0,
            max_rms=0.0,
            silence_threshold=cfg.silence_rms_floor,
            voiced_threshold=cfg.voiced_rms_floor,
            reason="空音频，无法估计噪声底。",
        )

    vals = sorted(f.rms for f in features)
    p10 = _percentile(vals, 0.10)
    p15 = _percentile(vals, 0.15)
    p20 = _percentile(vals, 0.20)
    p50 = _percentile(vals, 0.50)
    p95 = _percentile(vals, 0.95)
    p99 = _percentile(vals, 0.99)
    max_r = vals[-1]

    if max_r == 0.0:
        return ThresholdInfo(
            is_digital_silence=True,
            noise_floor_reliable=False,
            continuous_speech_suspected=False,
            low_snr_detected=False,
            p10_rms=0.0,
            p15_rms=0.0,
            p20_rms=0.0,
            p50_rms=0.0,
            p95_rms=0.0,
            p99_rms=0.0,
            max_rms=0.0,
            silence_threshold=cfg.silence_rms_floor,
            voiced_threshold=cfg.voiced_rms_floor,
            reason="全部采样严格为零（数字静音）。",
        )

    continuous = (p15 >= p95 * 0.25) and (p15 >= 0.008)
    low_snr = (not continuous) and (p95 < max(cfg.voiced_rms_floor, p15 * 3.0))
    reliable = (not continuous) and (not low_snr)

    if reliable:
        sil_thr = max(cfg.silence_rms_floor, min(p15 * cfg.silence_noise_mult, p95 * 0.08))
        voiced_thr = max(cfg.voiced_rms_floor, p15 * 3.0, p95 * cfg.voiced_p95_ratio)
        reason = None
    elif continuous:
        sil_thr = cfg.silence_rms_floor
        voiced_thr = max(cfg.voiced_rms_floor, p95 * cfg.voiced_p95_ratio)
        reason = "疑似持续高能量语音或极短素材，p15 可能被语音污染，噪声底估计不可靠。"
    else:
        sil_thr = cfg.silence_rms_floor
        voiced_thr = max(cfg.voiced_rms_floor, p95 * cfg.voiced_p95_ratio)
        reason = "低信噪比或整体弱能量（p95 与 p15 难以分离），噪声底估计不可靠。"

    return ThresholdInfo(
        is_digital_silence=False,
        noise_floor_reliable=reliable,
        continuous_speech_suspected=continuous,
        low_snr_detected=low_snr,
        p10_rms=round(p10, 6),
        p15_rms=round(p15, 6),
        p20_rms=round(p20, 6),
        p50_rms=round(p50, 6),
        p95_rms=round(p95, 6),
        p99_rms=round(p99, 6),
        max_rms=round(max_r, 6),
        silence_threshold=round(sil_thr, 6),
        voiced_threshold=round(voiced_thr, 6),
        reason=reason,
    )


def classify_windows(
    features: list[WindowFeature],
    thr: ThresholdInfo,
    token_samples: list[int],
    sample_rate: int,
    cfg: SilenceReportConfig,
) -> list[WindowFeature]:
    """
    对窗口执行多特征声学分类并识别孤立短促瞬态。

    参数:
        - features: 原始窗口特征列表。
        - thr: 鲁棒阈值估计信息。
        - token_samples: 有效 ASR token 的采样坐标列表。
        - sample_rate: 采样率（Hz）。
        - cfg: 配置对象。

    功能:
        - 标签集合：silent_like / low_energy_hiss_or_breath / voiced_candidate /
          transient_candidate / uncertain。
    """
    prelim: list[str] = []
    for feat in features:
        if thr.is_digital_silence:
            prelim.append("silent_like")
        elif thr.low_snr_detected:
            prelim.append("uncertain")
        elif feat.rms < thr.silence_threshold:
            prelim.append("silent_like")
        elif feat.rms >= thr.voiced_threshold:
            prelim.append("voiced_candidate")
        elif (
            feat.zcr >= cfg.breath_zcr_threshold
            or feat.hf_diff_ratio >= cfg.breath_hf_ratio_threshold
        ):
            prelim.append("low_energy_hiss_or_breath")
        else:
            prelim.append("uncertain")

    near_tok_pad = round(0.120 * sample_rate)
    transient_max_samples = round(cfg.transient_max_ms * sample_rate / 1000.0)
    labels = list(prelim)
    i = 0
    while i < len(prelim):
        if prelim[i] != "voiced_candidate":
            i += 1
            continue
        j = i
        while j < len(prelim) and prelim[j] == "voiced_candidate":
            j += 1
        span_start = features[i].start_sample
        span_end = features[j - 1].end_sample
        dur_s = span_end - span_start
        has_token_near = any(
            (span_start - near_tok_pad) <= ts <= (span_end + near_tok_pad) for ts in token_samples
        )
        left_low = (i == 0) or prelim[i - 1] in ("silent_like", "low_energy_hiss_or_breath")
        right_low = (j == len(prelim)) or prelim[j] in ("silent_like", "low_energy_hiss_or_breath")
        if dur_s <= transient_max_samples and not has_token_near and left_low and right_low:
            for idx in range(i, j):
                labels[idx] = "transient_candidate"
        i = j

    return [
        WindowFeature(**{**asdict(feat), "label": lbl})
        for feat, lbl in zip(features, labels, strict=True)
    ]


# endregion

# region 细边界定位与弱气流复核


def refine_silence_span(
    samples: array.array[float],
    start_sample: int,
    end_sample: int,
    silence_threshold: float,
    coarse_win_samples: int,
    consecutive_samples: int = 4,
) -> tuple[int, int]:
    """
    在粗检静音候选两端搜索带内，基于连续 K 个超门限采样定位活动边沿（E01 定案方案）。

    参数:
        - samples: 归一化单声道浮点采样序列。
        - start_sample / end_sample: 粗检静音半开区间 [start, end)。
        - silence_threshold: 过门限幅值阈值。
        - coarse_win_samples: 粗检窗口采样数（定义单端搜索半径）。
        - consecutive_samples: 判定边沿所需的连续超门限采样数 K，默认 4。

    功能:
        - 未命中连续 K 采样时保守回退至粗检边界 start_sample / end_sample，
          绝不向外扩张吞入已被粗检判为非静音的相邻窗口。
        - 注意：真实口播音频上本函数定位的是声学估计边界，不宣称逐采样语音真值准确率。
    """
    total = len(samples)
    if end_sample <= start_sample or total == 0:
        return start_sample, end_sample

    k = max(1, int(consecutive_samples))
    win = max(1, int(coarse_win_samples))

    new_start = start_sample
    if start_sample > 0:
        lo = max(0, start_sample - win)
        hi = min(end_sample, start_sample + win)
        run = 0
        found: int | None = None
        for idx in range(hi - 1, lo - 1, -1):
            if abs(samples[idx]) >= silence_threshold:
                run += 1
                if run >= k:
                    found = idx + k
                    break
            else:
                run = 0
        if found is not None:
            new_start = found

    new_end = end_sample
    if end_sample < total:
        lo = max(new_start, end_sample - win)
        hi = min(total, end_sample + win)
        run = 0
        found = None
        for idx in range(lo, hi):
            if abs(samples[idx]) >= silence_threshold:
                run += 1
                if run >= k:
                    found = idx - k + 1
                    break
            else:
                run = 0
        if found is not None:
            new_end = found

    if new_end < new_start:
        return start_sample, end_sample
    return new_start, new_end


def find_sub_threshold_breath_spans(
    features: list[WindowFeature],
    start_sample: int,
    end_sample: int,
    sample_rate: int,
    thr: ThresholdInfo,
    cfg: SilenceReportConfig,
) -> tuple[list[dict[str, Any]], str | None]:
    """
    在候选区间内的 silent_like 窗口中检索高于底噪且呈宽带气声特征的微弱气流微区。

    参数:
        - features: 声学窗口特征列表。
        - start_sample / end_sample: 候选半开采样区间。
        - sample_rate: 采样率（Hz）。
        - thr: 鲁棒底噪与阈值摘要。
        - cfg: 配置对象。

    功能:
        - 若 amp_thr >= thr.silence_threshold（如高底噪或响度放大成片），自动跳过并返回说明。
    """
    amp_thr = max(cfg.sub_breath_rms_floor, thr.p15_rms * cfg.sub_breath_noise_mult)
    if amp_thr >= thr.silence_threshold:
        return [], (
            f"sub_breath 门限 {amp_thr:.6f} >= silence_threshold {thr.silence_threshold:.6f}"
            "（可能为高底噪或响度放大成片），跳过弱气流二次复核。"
        )
    min_samples = round(cfg.sub_breath_min_ms * sample_rate / 1000.0)
    cand_feats = [
        f for f in features if f.end_sample > start_sample and f.start_sample < end_sample
    ]
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(cand_feats):
        feat = cand_feats[i]
        hit = (
            feat.label == "silent_like"
            and feat.rms >= amp_thr
            and (
                feat.zcr >= cfg.sub_breath_zcr_threshold
                or feat.hf_diff_ratio >= cfg.sub_breath_hf_threshold
            )
        )
        if not hit:
            i += 1
            continue
        j = i + 1
        while j < len(cand_feats):
            fj = cand_feats[j]
            if (
                fj.label == "silent_like"
                and fj.rms >= amp_thr
                and (
                    fj.zcr >= cfg.sub_breath_zcr_threshold
                    or fj.hf_diff_ratio >= cfg.sub_breath_hf_threshold
                )
            ):
                j += 1
            else:
                break
        rs = max(start_sample, cand_feats[i].start_sample)
        re_ = min(end_sample, cand_feats[j - 1].end_sample)
        if (re_ - rs) >= min_samples:
            seg = cand_feats[i:j]
            out.append(
                {
                    "start_sample": rs,
                    "end_sample": re_,
                    "rms_mean": round(sum(x.rms for x in seg) / len(seg), 6),
                    "rms_max": round(max(x.rms for x in seg), 6),
                    "zcr_mean": round(sum(x.zcr for x in seg) / len(seg), 4),
                    "hf_diff_ratio_mean": round(sum(x.hf_diff_ratio for x in seg) / len(seg), 4),
                }
            )
        i = j
    return out, None


# endregion
