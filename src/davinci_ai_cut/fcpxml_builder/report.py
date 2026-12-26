"""先校验冻结模块的报告、素材及时间基准，再生成一套粗剪文件。"""

from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.outputs import check_paths, json_text, read_json, write_outputs
from davinci_ai_cut.common.time_math import STANDARD_FRAME_RATES, format_fraction
from davinci_ai_cut.silence_report import SilenceReportUnusableError, require_usable_silence_report
from davinci_ai_cut.video_probe import VideoMetadata, probe_video
from davinci_ai_cut.video_transcribe import verify_source_identity, verify_source_snapshot_unchanged

from .fcpxml import render_fcpxml, source_timecode
from .srt import remap_srt
from .timeline import build_timeline_map


def approved_cuts(report: dict) -> list[tuple[Fraction, Fraction]]:
    """复用模块 3 的完整准入，补查版本、线性映射和裁切来源，绝不重新检测停顿。"""
    try:
        require_usable_silence_report(report)
        source, tm = report["source"], report["time_mapping"]
        if (
            source["transcript_schema_version"] != "1.1"
            or tm["status"] != "mapped_linear"
            or tm["scan_complete"] is not True
            or tm["discontinuity_events"] != []
            or source["analysis_audio_sample_rate"] != 16000
            or source["analysis_audio_channels"] != 1
            or report["usability"]["status"] != "usable"
            or Fraction(tm["video_offset"])
            != Fraction(source["audio_start_time"]) - Fraction(source["video_start_time"])
        ):
            raise ValueError("转录版本或时间映射审计不一致")
        for key, total in (
            ("speech_protection_ranges", "protected_duration"),
            ("uncertain_ranges", "uncertain_duration"),
        ):
            samples = sum(r["end_sample"] - r["start_sample"] for r in report[key])
            if format_fraction(Fraction(samples, 16000)) != report["summary"][total]:
                raise ValueError(f"{key} 与累计保护时长不符")
        candidates = {p["candidate_id"]: p for p in report["pause_candidates"]}
        if len(candidates) != len(report["pause_candidates"]):
            raise ValueError("停顿候选编号重复")
        for c in report["suggested_cut_ranges"]:
            p = candidates[c["source_candidate_id"]]
            margins = c["margin_applied"]
            head, tail = margins["head_ms"], margins["tail_ms"]
            if not (
                type(head) is int
                and head >= 0
                and type(tail) is int
                and tail >= 0
                and c["start_sample"] - c["sub_pause_start_sample"] >= head * 16
                and c["sub_pause_end_sample"] - c["end_sample"] >= tail * 16
                and p["start_sample"]
                <= c["sub_pause_start_sample"]
                <= c["start_sample"]
                < c["end_sample"]
                <= c["sub_pause_end_sample"]
                <= p["end_sample"]
            ):
                raise ValueError("裁切越过来源停顿")
        return [
            (Fraction(c["video_start_time"]), Fraction(c["video_end_time"]))
            for c in report["suggested_cut_ranges"]
        ]
    except (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError) as exc:
        raise SilenceReportUnusableError(f"停顿报告准入失败（{exc}）") from exc


def check_metadata(meta: VideoMetadata, source: dict, fps: Fraction | None) -> Fraction:
    if (
        meta.vfr_status not in ("cfr", "mild_jitter")
        or meta.suspected_vfr
        or meta.scan_mode != "full"
        or meta.scan_truncated
        or not meta.deep_vfr_checked
        or meta.duration_source == "format_duration"
    ):
        raise SilenceReportUnusableError("视频帧率或视频流时长不可靠，禁止自动剪辑")
    for field in (
        "video_stream_index",
        "audio_stream_index",
        "video_start_time",
        "audio_start_time",
    ):
        actual = getattr(meta, field)
        if actual is None or type(source.get(field)) is not type(actual) or source[field] != actual:
            raise InputMediaError(f"素材 {field} 与停顿报告不匹配")
    if (
        meta.duration != source["video_duration"]
        or not meta.audio_channels
        or not meta.audio_sample_rate
    ):
        raise InputMediaError("视频时长不匹配或缺失原生音频信息")
    detected = Fraction(meta.timeline_frame_rate) if meta.timeline_frame_rate else None
    if fps is None:
        fps = detected
    if fps not in STANDARD_FRAME_RATES or (detected and fps != detected):
        raise InputMediaError("缺少可靠时间线帧率，或指定帧率非标准、与探测结果不一致")
    if not detected and meta.r_frame_rate != format_fraction(fps):
        raise InputMediaError("无法验证指定帧率与素材一致")
    return fps


def build_fcpxml(
    video: Path,
    silence_report: Path,
    output: Path,
    *,
    map_output: Path | None = None,
    input_srt: Path | None = None,
    output_srt: Path | None = None,
    fps: Fraction | None = None,
    timeline_name: str | None = None,
    overwrite: bool = False,
) -> dict:
    video = video.expanduser()
    if (input_srt is None) != (output_srt is None):
        raise InputMediaError("--input-srt 和 --output-srt 必须成对指定")
    map_output = map_output or output.with_suffix(".timeline_map.json")
    inputs = [video, silence_report] + ([input_srt] if input_srt else [])
    paths = [output, map_output] + ([output_srt] if output_srt else [])
    check_paths(paths, inputs=inputs, overwrite=overwrite)
    report = read_json(silence_report)
    cuts = approved_cuts(report)
    snapshot = verify_source_identity(report, video)
    meta = probe_video(video)
    source = report["source"].copy()
    fps = check_metadata(meta, source, fps)
    tc, tc_format = source_timecode(video, fps)
    source.update(
        video_path=str(video.resolve()),
        silence_report_path=str(silence_report.resolve()),
        source_tc_start=format_fraction(tc),
        source_tc_format=tc_format,
        display_width=meta.display_width,
        display_height=meta.display_height,
        rotation=meta.rotation,
        audio_sample_rate=meta.audio_sample_rate,
        audio_channels=meta.audio_channels,
        vfr_status=meta.vfr_status,
    )
    mapping = build_timeline_map(
        Fraction(meta.duration),
        fps,
        cuts,
        source=source,
        timeline_name=timeline_name if timeline_name is not None else f"{video.stem}_cut",
    )
    payload = mapping.to_dict()
    files = {output: render_fcpxml(mapping)}
    if input_srt and output_srt:
        files[output_srt], payload["srt_remap"] = remap_srt(
            input_srt.read_text(encoding="utf-8-sig"), mapping
        )
    files[map_output] = json_text(payload)
    verify_source_snapshot_unchanged(snapshot, video)
    write_outputs(files, inputs=inputs, overwrite=overwrite)
    return payload
