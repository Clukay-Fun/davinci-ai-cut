"""
描述: video_transcribe 模块主流程编排与输出写入入口。
主要功能:
    - 直接复用 video_probe.probe_video 获取实时元数据（第一版不提供 --probe-json，约束 C03）。
    - 校验视频文件包含有效音频流（纯音频明确报错，不伪造视频坐标）。
    - 在受控临时目录提取 16kHz 单声道 PCM16 WAV，执行 PTS 连续性与时间映射审计（约束 C05）。
    - 执行声学语音区域检测、硬上限分段规划（约束 C01）、单次模型加载推理与归属整合（约束 C02）。
    - 综合评估时间映射与 ASR 时间戳两类风险，产出 usability 状态（约束 C04）。
    - 使用加强防覆盖保护原子写入 transcript.json（约束 C06）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from typing import Any

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.time_math import format_fraction, parse_rational
from davinci_ai_cut.video_probe.probe import ProbeConfig, probe_video
from davinci_ai_cut.video_transcribe.audio import (
    atomic_write_text,
    extract_audio_to_wav,
    inspect_and_validate_wav,
    managed_temp_wav,
    read_wav_pcm16_float32,
)
from davinci_ai_cut.video_transcribe.engine import (
    SenseVoiceEngine,
    audit_chunk_result,
    get_quantization_label,
    resolve_and_validate_model_dir,
)
from davinci_ai_cut.video_transcribe.models import (
    SCHEMA_VERSION,
    AudioInfo,
    ChunkRecord,
    ChunkTokenRaw,
    SourceInfo,
    TranscribeConfig,
    TranscriptResult,
    UsabilityInfo,
    UsabilityStatus,
    format_optional_fraction,
    sample_index_to_fraction,
    snapshot_source_file,
    verify_source_snapshot_unchanged,
)
from davinci_ai_cut.video_transcribe.speech_regions import (
    assign_tokens_with_ownership,
    audit_coverage_and_ownership,
    detect_speech_regions,
    plan_chunks_with_gap_fallback,
)
from davinci_ai_cut.video_transcribe.time_mapping import (
    evaluate_time_mapping,
    inspect_edit_list_risk,
    probe_audio_stream_detail,
    scan_audio_packets,
)

# region 主流程编排


def _compute_usability(
    tm_mappable: bool,
    tm_reason: str | None,
    has_severe_asr_error: bool,
    asr_error_reasons: list[str],
    *,
    no_speech_region: bool = False,
    no_speech_reason: str | None = None,
    incomplete_coverage: bool = False,
    incomplete_coverage_reason: str | None = None,
) -> UsabilityInfo:
    """
    综合容器时间映射、ASR 时间戳、语音区域兜底与覆盖审计结论，生成 UsabilityInfo（C03/C04）。

    参数:
        - tm_mappable: 时间映射是否可靠。
        - tm_reason: 时间映射不可靠原因。
        - has_severe_asr_error: 是否存在影响自动剪辑的严重 ASR 时间戳异常。
        - asr_error_reasons: ASR 异常原因列表。
        - no_speech_region: 是否因无可用语音区域且无有效兜底转录而不可直接自动剪辑。
        - no_speech_reason: 无可用语音区域原因说明。
        - incomplete_coverage: 是否存在未覆盖非零采样或 ownership 与输入不一致。
        - incomplete_coverage_reason: 覆盖审计失败原因说明。

    功能:
        - 明确区分六类状态：usable / unusable_time_mapping / unusable_asr_timestamps /
          unusable_no_speech_region / unusable_incomplete_coverage / unusable_both。
        - usable_for_auto_cut=True 仅表示满足当前技术准入，不保证文本准确或无底噪幻觉。
    """
    asr_ok = not has_severe_asr_error
    reasons: list[str] = []
    if not tm_mappable:
        reasons.append(f"时间映射不可用：{tm_reason or '未知原因'}")
    if not asr_ok:
        reasons.extend(asr_error_reasons)
    if no_speech_region:
        reasons.append(no_speech_reason or "未检测到有效语音区域，禁止直接自动剪辑。")
    if incomplete_coverage:
        reasons.append(
            incomplete_coverage_reason or "非零音频输入覆盖或 ownership 审计未通过，禁止自动剪辑。"
        )

    status: UsabilityStatus
    if not tm_mappable and not asr_ok:
        status = "unusable_both"
    elif not tm_mappable:
        status = "unusable_time_mapping"
    elif not asr_ok:
        status = "unusable_asr_timestamps"
    elif incomplete_coverage:
        status = "unusable_incomplete_coverage"
    elif no_speech_region:
        status = "unusable_no_speech_region"
    else:
        status = "usable"

    return UsabilityInfo(
        status=status,
        time_mapping_mappable=tm_mappable,
        asr_timestamps_usable=asr_ok,
        usable_for_auto_cut=(
            tm_mappable and asr_ok and not no_speech_region and not incomplete_coverage
        ),
        reasons=reasons,
    )


def transcribe_video(
    input_path: str | Path,
    config: TranscribeConfig | None = None,
    *,
    recognizer_factory: Callable[[Path, TranscribeConfig], Any] | None = None,
) -> TranscriptResult:
    """
    执行单个视频文件的离线语音转录与时间映射审计。

    参数:
        - input_path: 输入视频文件路径（必须包含有效视频流与音频流；不支持纯音频）。
        - config: 可选运行配置；未传时使用默认配置。
        - recognizer_factory: 仅测试注入用工厂函数，生产调用保持 None。

    功能:
        - 不修改原始视频，不覆盖现有输出文件，不自动下载模型。
        - 返回完整 TranscriptResult（含不可映射/时间戳异常诊断状态）。
    """
    cfg = config or TranscribeConfig()
    cfg.validate()

    try:
        path = Path(input_path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise InputMediaError(f"无法解析输入文件路径：{input_path}（{exc}）") from exc
    if not path.exists():
        raise InputMediaError(f"输入文件不存在：{path}")
    if not path.is_file():
        raise InputMediaError(f"输入路径不是文件：{path}")

    # 校验模型目录必须先于耗时哈希与提取（避免缺少模型时白读大文件）
    model_dir, model_hashes = resolve_and_validate_model_dir(cfg.model_dir)
    # 阶段 3C 素材身份快照：处理前采集 SHA-256 与字节大小，并在读取完成后复核并发修改
    source_snapshot = snapshot_source_file(path)

    # 约束 C03：直接调用 video_probe 实时探测，不复用外部过期 JSON
    # 转写阶段仅需流索引与起始时间，关闭视频包级深度 VFR 扫描以降低不必要开销
    meta = probe_video(path, config=ProbeConfig(deep_vfr=False, timeout=cfg.timeout))
    if not meta.has_audio or meta.audio_stream_index is None:
        raise InputMediaError("输入视频不包含可用音频流，无法执行语音转录。")

    video_start_frac = parse_rational(meta.video_start_time)
    audio_stream_detail = probe_audio_stream_detail(
        path,
        meta.audio_stream_index,
        timeout=cfg.timeout,
    )
    edit_list_result = inspect_edit_list_risk(
        path,
        meta.audio_stream_index,
        timeout=cfg.timeout,
        audio_stream=audio_stream_detail,
    )
    packets = scan_audio_packets(
        path,
        meta.audio_stream_index,
        timeout=cfg.timeout,
    )

    global_warnings: list[str] = []
    engine = SenseVoiceEngine(
        model_dir=model_dir,
        model_hashes=model_hashes,
        config=cfg,
        recognizer_factory=recognizer_factory,
    )

    with managed_temp_wav() as tmp_wav:
        extract_audio_to_wav(
            input_path=path,
            audio_stream_index=meta.audio_stream_index,
            output_wav=tmp_wav,
            timeout=cfg.timeout,
        )
        sr, ch, sw, sample_count, wav_duration = inspect_and_validate_wav(tmp_wav)
        samples, _ = read_wav_pcm16_float32(tmp_wav)

    # 所有源视频读取阶段结束后，轻量复核源文件未被修改或替换
    verify_source_snapshot_unchanged(source_snapshot, path)

    time_mapping, extracted_origin, tail_diff, tail_note = evaluate_time_mapping(
        video_start_time=video_start_frac,
        audio_stream=audio_stream_detail,
        packets=packets,
        wav_duration=wav_duration,
        config=cfg,
        edit_list_result=edit_list_result,
        scan_complete=True,
    )
    if not time_mapping.mappable and time_mapping.reason:
        global_warnings.append(f"时间映射不可用：{time_mapping.reason}")
    if tail_note:
        global_warnings.append(tail_note)

    raw_regions, rms_diag, region_warnings = detect_speech_regions(samples, sr, cfg)
    global_warnings.extend(region_warnings)

    fallback_applied = bool(rms_diag.get("fallback_applied"))
    planned_chunks, speech_region_records, plan_warnings = plan_chunks_with_gap_fallback(
        samples,
        sr,
        raw_regions,
        cfg,
        full_audio_fallback_applied=fallback_applied,
    )
    global_warnings.extend(plan_warnings)

    chunk_records: list[ChunkRecord] = []
    raw_tokens_per_chunk: list[list[ChunkTokenRaw]] = []
    chunk_infer_ms_list: list[float] = []
    chunk_raw_texts: list[str] = []
    chunk_dur_present: list[bool] = []
    chunk_dur_counts: list[int] = []
    chunk_warnings_all: list[list[str]] = []
    has_severe_asr_error = False
    asr_error_reasons: list[str] = []

    if planned_chunks:
        # 单次运行只加载一次模型，跨全部分段复用
        engine.ensure_loaded()
        for pchunk in planned_chunks:
            slice_samples = samples[pchunk.input_start_sample : pchunk.input_end_sample]
            input_start_frac = sample_index_to_fraction(pchunk.input_start_sample, sr)
            input_dur_frac = sample_index_to_fraction(
                pchunk.input_end_sample - pchunk.input_start_sample,
                sr,
            )
            raw_res, infer_ms = engine.decode_samples(slice_samples, sr)
            c_raw_tokens, c_audit_warnings, c_severe = audit_chunk_result(
                raw_res,
                input_start_time=input_start_frac,
                input_duration=input_dur_frac,
            )
            if c_severe:
                has_severe_asr_error = True
                asr_error_reasons.append(f"分段 {pchunk.chunk_id} 存在严重 ASR 时间戳异常")
            merged_chunk_warnings = [*pchunk.warnings, *c_audit_warnings]
            raw_tokens_per_chunk.append(c_raw_tokens)
            chunk_infer_ms_list.append(infer_ms)
            chunk_raw_texts.append(raw_res.text)
            chunk_dur_present.append(bool(raw_res.durations))
            chunk_dur_counts.append(len(raw_res.durations))
            chunk_warnings_all.append(merged_chunk_warnings)

    video_offset_frac: Fraction | None = (
        Fraction(time_mapping.video_offset)
        if time_mapping.mappable and time_mapping.video_offset is not None
        else None
    )

    if planned_chunks:
        (
            updated_raw_tokens,
            top_tokens,
            combined_text,
            dropped_overlap,
            boundary_conflicts,
            ownership_warnings,
        ) = assign_tokens_with_ownership(
            planned_chunks,
            raw_tokens_per_chunk,
            sr,
            video_offset=video_offset_frac,
            conflict_window_ms=cfg.boundary_conflict_window_ms,
        )
        global_warnings.extend(ownership_warnings)

        for idx, pchunk in enumerate(planned_chunks):
            chunk_records.append(
                ChunkRecord(
                    chunk_id=pchunk.chunk_id,
                    core_start_time=format_fraction(
                        sample_index_to_fraction(pchunk.core_start_sample, sr)
                    ),
                    core_end_time=format_fraction(
                        sample_index_to_fraction(pchunk.core_end_sample, sr)
                    ),
                    input_start_time=format_fraction(
                        sample_index_to_fraction(pchunk.input_start_sample, sr)
                    ),
                    input_end_time=format_fraction(
                        sample_index_to_fraction(pchunk.input_end_sample, sr)
                    ),
                    input_duration=format_fraction(
                        sample_index_to_fraction(
                            pchunk.input_end_sample - pchunk.input_start_sample,
                            sr,
                        )
                    ),
                    input_sample_start=pchunk.input_start_sample,
                    input_sample_end=pchunk.input_end_sample,
                    ownership_start_time=format_fraction(
                        sample_index_to_fraction(pchunk.ownership_start_sample, sr)
                    ),
                    ownership_end_time=format_fraction(
                        sample_index_to_fraction(pchunk.ownership_end_sample, sr)
                    ),
                    ownership_right_inclusive=pchunk.ownership_right_inclusive,
                    split_mode=pchunk.split_mode,
                    raw_text=chunk_raw_texts[idx],
                    raw_durations_present=chunk_dur_present[idx],
                    raw_durations_count=chunk_dur_counts[idx],
                    timestamp_quantization=get_quantization_label(),
                    infer_ms=chunk_infer_ms_list[idx],
                    raw_tokens=updated_raw_tokens[idx],
                    warnings=chunk_warnings_all[idx],
                    region_methods=list(pchunk.region_methods),
                    is_fallback=pchunk.is_fallback,
                )
            )
    else:
        top_tokens = []
        combined_text = ""
        dropped_overlap = []
        boundary_conflicts = []

    fallback_token_count = sum(1 for t in top_tokens if t.is_fallback_source)
    coverage_info, coverage_warnings = audit_coverage_and_ownership(
        samples,
        sr,
        planned_chunks,
        hard_input_max_ms=cfg.hard_input_max_ms,
        rms_diagnostics=rms_diag,
        full_audio_fallback_used=fallback_applied,
        fallback_token_count=fallback_token_count,
    )
    global_warnings.extend(coverage_warnings)

    incomplete_coverage = not coverage_info.nonzero_coverage_complete
    incomplete_coverage_reason: str | None = None
    if incomplete_coverage:
        incomplete_coverage_reason = (
            "非零音频覆盖或 ownership 一致性审计未通过"
            f"（uncovered_nonzero={coverage_info.uncovered_nonzero_sample_count}，"
            f"ownership_mismatch={coverage_info.ownership_mismatch_nonzero_sample_count}）。"
        )

    no_speech_region = False
    no_speech_reason: str | None = None
    if not planned_chunks:
        no_speech_region = True
        no_speech_reason = (
            "未检测到可用语音区域且未生成兜底 ASR 区域（空音频或严格全零静音），"
            "禁止直接作为可自动剪辑结果。"
        )
    elif fallback_applied and not combined_text.strip() and not top_tokens:
        no_speech_region = True
        no_speech_reason = (
            "未检测到高于 RMS 阈值的语音区域，已执行完整音频兜底 ASR 推理但仍返回空转录；"
            "为避免低音量漏检结果被静默误用，标记为不可直接自动剪辑。"
        )
        global_warnings.append(no_speech_reason)

    usability = _compute_usability(
        tm_mappable=time_mapping.mappable,
        tm_reason=time_mapping.reason,
        has_severe_asr_error=has_severe_asr_error,
        asr_error_reasons=asr_error_reasons,
        no_speech_region=no_speech_region,
        no_speech_reason=no_speech_reason,
        incomplete_coverage=incomplete_coverage,
        incomplete_coverage_reason=incomplete_coverage_reason,
    )

    config_snapshot = {k: v for k, v in asdict(cfg).items() if k != "model_dir"}

    # 最终输出前再次复核，覆盖声学分析和 ASR 期间的普通并发修改/替换。
    verify_source_snapshot_unchanged(source_snapshot, path)
    return TranscriptResult(
        schema_version=SCHEMA_VERSION,
        source=SourceInfo(
            path=str(path),
            video_stream_index=meta.video_stream_index,
            audio_stream_index=meta.audio_stream_index,
            video_codec=meta.video_codec,
            audio_codec=meta.audio_codec,
            video_start_time=meta.video_start_time,
            audio_start_time=meta.audio_start_time,
            audio_sample_rate=meta.audio_sample_rate,
            audio_channels=meta.audio_channels,
            source_file_sha256=source_snapshot.sha256,
            file_size_bytes=source_snapshot.file_size_bytes,
        ),
        engine=engine.to_engine_info(),
        audio=AudioInfo(
            sample_rate=sr,
            channels=ch,
            sample_width_bytes=sw,
            sample_count=sample_count,
            duration=format_fraction(wav_duration),
            extracted_audio_origin=format_optional_fraction(extracted_origin),
            tail_duration_diff=format_optional_fraction(tail_diff),
            tail_duration_diff_note=tail_note,
        ),
        time_mapping=time_mapping,
        usability=usability,
        text=combined_text,
        speech_regions=speech_region_records,
        chunks=chunk_records,
        tokens=top_tokens,
        boundary_conflicts=boundary_conflicts,
        dropped_overlap_tokens=dropped_overlap,
        warnings=global_warnings,
        config_snapshot=config_snapshot,
        coverage=coverage_info,
    )


def write_transcript_output(
    result: TranscriptResult,
    output_path: str | Path,
    input_path: str | Path,
    overwrite: bool = False,
) -> Path:
    """
    安全原子写入 transcript.json（严格防覆盖输入素材与未经授权文件，约束 C06）。

    参数:
        - result: 转录结果对象。
        - output_path: 目标 JSON 文件路径。
        - input_path: 原始输入视频路径。
        - overwrite: 目标已存在时是否允许覆盖（仍绝对禁止覆盖输入素材）。

    功能:
        - 使用 allow_nan=False 序列化并经原子替换落盘。
    """
    return atomic_write_text(
        output_path=output_path,
        content=result.to_json() + "\n",
        input_path=input_path,
        overwrite=overwrite,
    )


# endregion
