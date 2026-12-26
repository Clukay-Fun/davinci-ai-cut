"""
描述: silence_report 主流程编排与安全输出写入入口。
主要功能:
    - 校验输入转录 JSON 语法、schema 1.1 素材身份（大小快速短路 + SHA-256）、覆盖与时间映射准入。
    - 复用 video_probe.probe_video 与 video_transcribe 公开音频提取接口，不修改原始素材。
    - 在输入视频与转录契约不安全时产出零裁切结构化诊断报告（供 CLI 返回退出码 2）。
    - 检测处理期间源视频并发修改/替换，严格禁止覆盖输入视频与输入转录 JSON。
"""

from __future__ import annotations

import array
import json
import os
from fractions import Fraction
from pathlib import Path
from typing import Any

from davinci_ai_cut.common.errors import InputMediaError, OutputConflictError
from davinci_ai_cut.common.time_math import format_fraction, parse_rational
from davinci_ai_cut.silence_report.acoustics import (
    ThresholdInfo,
    classify_windows,
    estimate_acoustic_thresholds,
    extract_window_features,
)
from davinci_ai_cut.silence_report.models import (
    SCHEMA_VERSION,
    SilenceReportConfig,
    SilenceReportResult,
    SilenceReportUsability,
    SilenceUsabilityStatus,
)
from davinci_ai_cut.silence_report.protection import (
    aggregate_acoustic_regions,
    build_pause_candidates,
    build_speech_protection_ranges,
    collect_fallback_intra_gap_uncertain,
    fraction_to_sample_index,
    generate_safe_cut_ranges,
    merge_intervals,
    total_overlap_samples,
)
from davinci_ai_cut.video_probe.probe import ProbeConfig, probe_video
from davinci_ai_cut.video_transcribe import (
    TranscriptUnusableError,
    require_usable_transcript,
    sample_index_to_fraction,
    verify_source_identity,
    verify_source_snapshot_unchanged,
)
from davinci_ai_cut.video_transcribe.audio import (
    atomic_write_text,
    ensure_safe_output_path,
    extract_audio_to_wav,
    inspect_and_validate_wav,
    managed_temp_wav,
    read_wav_pcm16_float32,
)

# region 诊断构建与转录读取辅助函数


def _empty_threshold_info(cfg: SilenceReportConfig, reason: str) -> ThresholdInfo:
    """
    构造跳过声学分析时的占位阈值信息。

    功能:
        - 用于契约/身份失败早退路径，保持顶层字段结构稳定。
    """
    return ThresholdInfo(
        is_digital_silence=False,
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
        reason=reason,
    )


def _build_unusable_report(
    *,
    source_meta: dict[str, Any],
    cfg: SilenceReportConfig,
    time_mapping: dict[str, Any] | None,
    status: SilenceUsabilityStatus,
    reasons: list[str],
) -> SilenceReportResult:
    """
    构建零裁切的结构化不可用诊断报告（供 CLI 返回退出码 2）。

    功能:
        - 绝不输出任何 suggested_cut_ranges 或伪造的视频时间坐标。
    """
    primary_reason = "；".join(reasons) if reasons else status
    return SilenceReportResult(
        schema_version=SCHEMA_VERSION,
        source=source_meta,
        config_snapshot=cfg.to_snapshot(),
        time_mapping=time_mapping,
        acoustic_summary=_empty_threshold_info(cfg, primary_reason).__dict__,
        acoustic_regions=[],
        speech_protection_ranges=[],
        pause_candidates=[],
        suggested_cut_ranges=[],
        uncertain_ranges=[],
        exclusions={
            "exact_threshold_excluded": [],
            "below_threshold_excluded_count": 0,
            "excluded_by_protection": [],
            "excluded_after_protection_split": [],
            "excluded_by_uncertain": [],
            "excluded_by_min_cut": [],
            "suspended_breath_candidates": [],
        },
        summary={
            "pause_candidate_count": 0,
            "exact_threshold_excluded_count": 0,
            "excluded_after_protection_split_count": 0,
            "fallback_intra_gap_guard_count": 0,
            "suspended_breath_candidate_count": 0,
            "suggested_cut_count": 0,
            "suggested_cut_duration": "0/1",
            "protected_duration": "0/1",
            "uncertain_count": 0,
            "uncertain_duration": "0/1",
            "overlap_with_protection_samples": 0,
            "overlap_with_uncertain_samples": 0,
            "overlap_with_guarded_breath_samples": 0,
        },
        usability=SilenceReportUsability(
            usable_for_auto_cut=False,
            status=status,
            reasons=reasons,
        ),
        warnings=list(reasons),
    )


def _load_transcript_json(transcript_path: str | Path) -> tuple[Path, dict[str, Any]]:
    """
    只读加载并验证转录 JSON 基础语法与顶层结构。

    参数:
        - transcript_path: 转录 JSON 文件路径。

    功能:
        - 文件不存在/不可读/非 JSON 对象时抛出 InputMediaError（退出码 1）。
    """
    try:
        resolved = Path(transcript_path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise InputMediaError(f"无法解析转录文件路径：{transcript_path}（{exc}）") from exc
    if not resolved.exists():
        raise InputMediaError(f"转录 JSON 文件不存在：{resolved}")
    if not resolved.is_file():
        raise InputMediaError(f"转录路径不是普通文件：{resolved}")
    try:
        raw_text = resolved.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputMediaError(f"无法读取或解析转录 JSON：{resolved}（{exc}）") from exc
    if not isinstance(data, dict):
        raise InputMediaError(f"转录 JSON 顶层必须是对象：{resolved}")
    return resolved, data


def _classify_transcript_error(message: str) -> SilenceUsabilityStatus:
    """
    将 TranscriptUnusableError 错误文本归类为机器可读状态标识。

    功能:
        - 区分身份不匹配、时间映射失败与其他契约失败。
    """
    if "SHA-256" in message or "文件大小" in message or "身份" in message:
        return "unusable_identity_mismatch"
    if "时间映射" in message:
        return "unusable_time_mapping"
    return "unusable_input_contract"


def _check_metadata_consistency(
    transcript_data: dict[str, Any],
    *,
    video_stream_index: int | None,
    audio_stream_index: int | None,
    video_start_time: str | None,
    audio_start_time: str | None,
    audio_sample_rate: int,
    audio_sample_count: int,
    audio_duration: Fraction,
) -> list[str]:
    """
    核对实时探测与音频提取结果同转录记录中声明的流/采样元数据是否一致。

    功能:
        - 拦截错误音轨索引、采样率/采样数/时长不符与流起始时间变化。
    """
    reasons: list[str] = []
    src = transcript_data.get("source") or {}
    aud = transcript_data.get("audio") or {}
    if src.get("video_stream_index") != video_stream_index:
        reasons.append(
            f"video_stream_index 不一致：transcript={src.get('video_stream_index')}，"
            f"actual={video_stream_index}"
        )
    if src.get("audio_stream_index") != audio_stream_index:
        reasons.append(
            f"audio_stream_index 不一致：transcript={src.get('audio_stream_index')}，"
            f"actual={audio_stream_index}"
        )
    if parse_rational(src.get("video_start_time")) != parse_rational(video_start_time):
        reasons.append(
            f"video_start_time 不一致：transcript={src.get('video_start_time')}，"
            f"actual={video_start_time}"
        )
    if parse_rational(src.get("audio_start_time")) != parse_rational(audio_start_time):
        reasons.append(
            f"audio_start_time 不一致：transcript={src.get('audio_start_time')}，"
            f"actual={audio_start_time}"
        )
    if aud.get("sample_rate") != audio_sample_rate:
        reasons.append(
            f"audio_sample_rate 不一致：transcript={aud.get('sample_rate')}，"
            f"actual={audio_sample_rate}"
        )
    if aud.get("sample_count") != audio_sample_count:
        reasons.append(
            f"audio_sample_count 不一致：transcript={aud.get('sample_count')}，"
            f"actual={audio_sample_count}"
        )
    if parse_rational(aud.get("duration")) != audio_duration:
        reasons.append(
            f"audio_duration 不一致：transcript={aud.get('duration')}，"
            f"actual={format_fraction(audio_duration)}"
        )
    return reasons


# endregion

# region 核心分析与主入口


def analyze_pcm_samples(
    samples: array.array[float],
    sample_rate: int,
    transcript_data: dict[str, Any],
    cfg: SilenceReportConfig,
    *,
    source_meta: dict[str, Any],
) -> SilenceReportResult:
    """
    基于内存 16kHz 单声道 PCM 采样序列与已通过准入的转录字典生成停顿分析报告。

    参数:
        - samples: 归一化单声道浮点采样序列。
        - sample_rate: 采样率（Hz）。
        - transcript_data: 已通过准入与身份验证的转录 JSON 字典。
        - cfg: 停顿分析配置。
        - source_meta: 输出 source 字段元数据。

    功能:
        - 便于单元测试直接注入合成波形验证全部声学、边界、保护与分割逻辑。
        - 不修改输入采样或转录字典。
    """
    cfg.validate()
    total_samples = len(samples)
    win_samples = max(1, round(sample_rate * cfg.coarse_window_ms / 1000.0))

    raw_feats = extract_window_features(samples, sample_rate, cfg.coarse_window_ms)
    thr = estimate_acoustic_thresholds(raw_feats, cfg)

    token_sample_indices: list[int] = []
    for tok in transcript_data.get("tokens") or []:
        if tok.get("timestamp_valid") is True and tok.get("wav_relative_time") is not None:
            wt = parse_rational(tok["wav_relative_time"])
            if wt is not None:
                token_sample_indices.append(
                    fraction_to_sample_index(wt, sample_rate, total_samples)
                )

    feats = classify_windows(raw_feats, thr, token_sample_indices, sample_rate, cfg)

    tm = transcript_data.get("time_mapping") or {}
    video_offset = (
        parse_rational(tm.get("video_offset"))
        if tm.get("mappable") is True and tm.get("video_offset") is not None
        else None
    )

    acoustic_regions = aggregate_acoustic_regions(feats, sample_rate, video_offset)
    speech_protection_ranges, token_pairs = build_speech_protection_ranges(
        transcript_data,
        feats,
        acoustic_regions,
        sample_rate,
        total_samples,
        video_offset,
        cfg,
    )
    prot_spans = [(p["start_sample"], p["end_sample"]) for p in speech_protection_ranges]

    unc_raw: list[dict[str, Any]] = []
    for region in acoustic_regions:
        s, e = region["start_sample"], region["end_sample"]
        if region["kind"] == "low_energy_hiss_or_breath":
            unc_raw.append(
                {
                    "kind": "suspected_breath_or_soft_speech",
                    "start_sample": s,
                    "end_sample": e,
                    "reason": "低能量宽带气声特征，可能为换气或清辅音/轻声口播，保守保留。",
                }
            )
        elif region["kind"] == "transient_candidate":
            unc_raw.append(
                {
                    "kind": "short_transient",
                    "start_sample": s,
                    "end_sample": e,
                    "reason": "孤立短促高能量瞬态，不无条件并入可删静音。",
                }
            )
        elif region["kind"] == "uncertain":
            unc_kind = "low_snr_region" if thr.low_snr_detected else "ambiguous_low_energy"
            unc_raw.append(
                {
                    "kind": unc_kind,
                    "start_sample": s,
                    "end_sample": e,
                    "reason": thr.reason or "能量处于静音与有声阈值之间且特征模糊，保守保留。",
                }
            )

    fb_intra_items: list[dict[str, Any]] = []
    if cfg.enable_fallback_intra_gap_guard:
        fb_intra_items = collect_fallback_intra_gap_uncertain(
            transcript_data,
            feats,
            total_samples,
            sample_rate,
            video_offset,
            cfg,
            win_samples=win_samples,
            prot_spans=prot_spans,
        )
        unc_raw.extend(fb_intra_items)

    unc_raw.sort(key=lambda x: (x["start_sample"], x["end_sample"]))
    uncertain_ranges: list[dict[str, Any]] = []
    for rec in unc_raw:
        if (
            uncertain_ranges
            and rec["kind"] != "fallback_low_energy_intra_gap"
            and rec["start_sample"] <= uncertain_ranges[-1]["end_sample"]
            and rec["kind"] == uncertain_ranges[-1]["kind"]
        ):
            uncertain_ranges[-1]["end_sample"] = max(
                uncertain_ranges[-1]["end_sample"], rec["end_sample"]
            )
        else:
            entry = dict(rec)
            entry["uncertain_id"] = len(uncertain_ranges)
            uncertain_ranges.append(entry)
    for item in uncertain_ranges:
        item.update(
            {
                "duration": format_fraction(
                    sample_index_to_fraction(item["end_sample"] - item["start_sample"], sample_rate)
                ),
                "wav_start_time": format_fraction(
                    sample_index_to_fraction(item["start_sample"], sample_rate)
                ),
                "wav_end_time": format_fraction(
                    sample_index_to_fraction(item["end_sample"], sample_rate)
                ),
                "video_start_time": (
                    format_fraction(
                        sample_index_to_fraction(item["start_sample"], sample_rate) + video_offset
                    )
                    if video_offset is not None
                    else None
                ),
                "video_end_time": (
                    format_fraction(
                        sample_index_to_fraction(item["end_sample"], sample_rate) + video_offset
                    )
                    if video_offset is not None
                    else None
                ),
            }
        )

    pause_candidates, exact_excluded, below_count = build_pause_candidates(
        samples, feats, thr, sample_rate, total_samples, video_offset, cfg
    )

    cuts, split_exclusions, guarded_breath = generate_safe_cut_ranges(
        pause_candidates,
        acoustic_regions=acoustic_regions,
        features=feats,
        thr=thr,
        speech_protection_ranges=speech_protection_ranges,
        uncertain_ranges=uncertain_ranges,
        token_samples=token_pairs,
        sample_rate=sample_rate,
        total_samples=total_samples,
        video_offset=video_offset,
        video_duration=parse_rational(source_meta.get("video_duration")),
        cfg=cfg,
    )

    cut_spans = [(c["start_sample"], c["end_sample"]) for c in cuts]
    unc_spans = [(u["start_sample"], u["end_sample"]) for u in uncertain_ranges]
    overlap_prot = total_overlap_samples(cut_spans, prot_spans)
    overlap_unc = total_overlap_samples(cut_spans, unc_spans)
    overlap_gb = total_overlap_samples(cut_spans, guarded_breath)

    total_cut_samples = sum(e - s for s, e in cut_spans)
    total_prot_samples = sum(e - s for s, e in merge_intervals(prot_spans, total_samples))
    total_unc_samples = sum(e - s for s, e in merge_intervals(unc_spans, total_samples))

    warnings: list[str] = []
    if thr.reason:
        warnings.append(thr.reason)
    if fb_intra_items:
        warnings.append(
            f"检测到低能量 fallback 簇内短间隙，已保守保留 {len(fb_intra_items)} 段"
            "至 uncertain_ranges。"
        )
    if any(c["contains_suspected_breath"] for c in pause_candidates):
        warnings.append(
            "检测到疑似换气/宽带气声候选，已按局部证据规则保留全部气声证据段及缓冲余量。"
        )
    if split_exclusions["clamped_by_video_bounds"]:
        warnings.append(
            f"已将 {len(split_exclusions['clamped_by_video_bounds'])} 段超出有效视频范围"
            "的建议裁切按精确 Fraction 向内裁剪至整数采样边界。"
        )
    if split_exclusions["excluded_by_video_bounds"]:
        warnings.append(
            f"已移除 {len(split_exclusions['excluded_by_video_bounds'])} 段完全位于"
            "有效视频范围之外的建议裁切。"
        )

    usable = not thr.is_digital_silence and not thr.low_snr_detected
    status: SilenceUsabilityStatus = (
        "unusable_digital_silence"
        if thr.is_digital_silence
        else ("unusable_low_snr" if thr.low_snr_detected else "usable")
    )
    if not usable:
        cuts = []
        total_cut_samples = 0

    return SilenceReportResult(
        schema_version=SCHEMA_VERSION,
        source=source_meta,
        config_snapshot=cfg.to_snapshot(),
        time_mapping=tm if tm else None,
        acoustic_summary=thr.__dict__,
        acoustic_regions=acoustic_regions,
        speech_protection_ranges=speech_protection_ranges,
        pause_candidates=pause_candidates,
        suggested_cut_ranges=cuts,
        uncertain_ranges=uncertain_ranges,
        exclusions={
            "exact_threshold_excluded": exact_excluded,
            "below_threshold_excluded_count": below_count,
            **split_exclusions,
        },
        summary={
            "pause_candidate_count": len(pause_candidates),
            "exact_threshold_excluded_count": len(exact_excluded),
            "excluded_after_protection_split_count": len(
                split_exclusions["excluded_after_protection_split"]
            ),
            "fallback_intra_gap_guard_count": len(fb_intra_items),
            "suspended_breath_candidate_count": len(
                split_exclusions["suspended_breath_candidates"]
            ),
            "suggested_cut_count": len(cuts),
            "suggested_cut_duration": format_fraction(
                sample_index_to_fraction(total_cut_samples, sample_rate)
            ),
            "protected_duration": format_fraction(
                sample_index_to_fraction(total_prot_samples, sample_rate)
            ),
            "uncertain_count": len(uncertain_ranges),
            "uncertain_duration": format_fraction(
                sample_index_to_fraction(total_unc_samples, sample_rate)
            ),
            "overlap_with_protection_samples": overlap_prot,
            "overlap_with_uncertain_samples": overlap_unc,
            "overlap_with_guarded_breath_samples": overlap_gb,
        },
        usability=SilenceReportUsability(
            usable_for_auto_cut=usable,
            status=status,
            reasons=[thr.reason] if (not usable and thr.reason) else [],
        ),
        warnings=warnings,
    )


def analyze_silence(
    video_path: str | Path,
    transcript_path: str | Path,
    config: SilenceReportConfig | None = None,
) -> SilenceReportResult:
    """
    执行单个视频文件的停顿及换气检测，生成结构化 silence_report。

    参数:
        - video_path: 原始输入视频文件路径。
        - transcript_path: 对应 video_transcribe 输出的 transcript.json 路径。
        - config: 可选分析配置；未传时使用定案 B_balanced 默认参数。

    功能:
        - 不修改原始视频与转录文件，仅使用 16kHz 单声道分析 WAV 完成声学检测。
        - 对身份校验、契约校验、元数据不一致或声学不可靠场景返回 usable_for_auto_cut=False
          的结构化诊断报告（CLI 退出码 2），绝不输出伪造视频时间或建议裁切区间。
    """
    cfg = config or SilenceReportConfig()
    cfg.validate()

    try:
        resolved_video = Path(video_path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise InputMediaError(f"无法解析输入视频路径：{video_path}（{exc}）") from exc
    if not resolved_video.exists():
        raise InputMediaError(f"输入视频文件不存在：{resolved_video}")
    if not resolved_video.is_file():
        raise InputMediaError(f"输入视频路径不是普通文件：{resolved_video}")

    resolved_tr, transcript_data = _load_transcript_json(transcript_path)
    base_source_meta: dict[str, Any] = {
        "video_path": str(resolved_video),
        "transcript_path": str(resolved_tr),
        "transcript_schema_version": transcript_data.get("schema_version"),
    }
    raw_tm = (
        transcript_data.get("time_mapping")
        if isinstance(transcript_data.get("time_mapping"), dict)
        else None
    )

    # 1. 零 I/O 转录准入检查（含 schema 1.1 身份字段格式、coverage、time_mapping、asr_timestamps）
    try:
        require_usable_transcript(transcript_data)
    except TranscriptUnusableError as exc:
        msg = str(exc)
        return _build_unusable_report(
            source_meta=base_source_meta,
            cfg=cfg,
            time_mapping=raw_tm,
            status=_classify_transcript_error(msg),
            reasons=[msg],
        )

    # 2. 磁盘原片身份验证（文件大小快速短路 + 流式 SHA-256）
    try:
        snapshot = verify_source_identity(transcript_data, resolved_video)
    except TranscriptUnusableError as exc:
        return _build_unusable_report(
            source_meta=base_source_meta,
            cfg=cfg,
            time_mapping=raw_tm,
            status="unusable_identity_mismatch",
            reasons=[str(exc)],
        )

    # 3. 实时探测视频元数据与提取 16kHz 分析音频（复用公开接口）
    meta = probe_video(resolved_video, config=ProbeConfig(deep_vfr=False, timeout=cfg.timeout))
    if not meta.has_audio or meta.audio_stream_index is None:
        raise InputMediaError("输入视频不包含可用音频流，无法执行停顿分析。")

    with managed_temp_wav(prefix="davinci_ai_cut_silence_") as tmp_wav:
        extract_audio_to_wav(
            input_path=resolved_video,
            audio_stream_index=meta.audio_stream_index,
            output_wav=tmp_wav,
            timeout=cfg.timeout,
        )
        sr, ch, _sw, sample_count, wav_duration = inspect_and_validate_wav(tmp_wav)
        samples, _ = read_wav_pcm16_float32(tmp_wav)

    # 4. 读取完成后轻量复核源视频未被并发修改或替换
    verify_source_snapshot_unchanged(snapshot, resolved_video)

    # 5. 元数据闭合校验（流索引、起始时间、采样率、采样数、时长）
    meta_errors = _check_metadata_consistency(
        transcript_data,
        video_stream_index=meta.video_stream_index,
        audio_stream_index=meta.audio_stream_index,
        video_start_time=meta.video_start_time,
        audio_start_time=meta.audio_start_time,
        audio_sample_rate=sr,
        audio_sample_count=sample_count,
        audio_duration=wav_duration,
    )
    source_meta = {
        **base_source_meta,
        "source_file_sha256": snapshot.sha256,
        "file_size_bytes": snapshot.file_size_bytes,
        "video_stream_index": meta.video_stream_index,
        "audio_stream_index": meta.audio_stream_index,
        "video_start_time": meta.video_start_time,
        "video_duration": meta.duration,
        "audio_start_time": meta.audio_start_time,
        "analysis_audio_sample_rate": sr,
        "analysis_audio_channels": ch,
        "analysis_audio_sample_count": sample_count,
        "analysis_audio_duration": format_fraction(wav_duration),
    }
    if meta_errors:
        return _build_unusable_report(
            source_meta=source_meta,
            cfg=cfg,
            time_mapping=raw_tm,
            status="unusable_metadata_mismatch",
            reasons=meta_errors,
        )

    result = analyze_pcm_samples(
        samples,
        sr,
        transcript_data,
        cfg,
        source_meta=source_meta,
    )
    # 声学分析完成后、返回最终报告前再次复核源文件身份。
    verify_source_snapshot_unchanged(snapshot, resolved_video)
    return result


def write_silence_report_output(
    result: SilenceReportResult,
    output_path: str | Path,
    input_video: str | Path,
    input_transcript: str | Path,
    overwrite: bool = False,
) -> Path:
    """
    安全原子写入 silence_report JSON，同时禁止覆盖原始视频与输入 transcript.json。

    参数:
        - result: 停顿分析报告对象。
        - output_path: 目标输出路径。
        - input_video: 输入视频路径。
        - input_transcript: 输入转录 JSON 路径。
        - overwrite: 是否允许覆盖已有非输入文件。

    功能:
        - 规范化路径、符号链接及 hardlink/samefile 双重防覆盖校验后原子写盘。
    """
    # 先校验不可覆盖输入转录 JSON（即使指定 --overwrite 也拒绝）
    src_tr_raw = Path(input_transcript).expanduser()
    src_tr = src_tr_raw.resolve()
    dst_raw = Path(output_path).expanduser()
    dst = dst_raw.resolve()
    if dst == src_tr:
        raise OutputConflictError("输出路径与输入转录 JSON 相同，严禁覆盖输入文件。")
    for cand in (dst_raw, dst):
        if cand.exists() and src_tr.exists():
            try:
                if os.path.samefile(src_tr, cand):
                    raise OutputConflictError(
                        "输出路径与输入转录 JSON 指向同一文件实体，严禁覆盖输入文件。"
                    )
            except OSError:
                pass
    ensure_safe_output_path(output_path, input_video, overwrite=overwrite)
    return atomic_write_text(
        output_path=output_path,
        content=result.to_json() + "\n",
        input_path=input_video,
        overwrite=overwrite,
    )


# endregion
