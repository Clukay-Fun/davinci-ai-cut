"""对成片作只读检查，输出可定位的候选问题。"""

from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.video_probe import probe_video
from davinci_ai_cut.video_transcribe import snapshot_source_file, verify_source_snapshot_unchanged

from .captions import caption_checks
from .frames import ReviewConfig, scan_frames, screen_checks

__all__ = ["ReviewConfig", "review_video"]


def review_video(
    video: str | Path, *, srt: str | Path | None = None, config: ReviewConfig | None = None
) -> dict:
    config = config or ReviewConfig()
    config.validate()
    cues = parse_srt(Path(srt).read_text(encoding="utf-8-sig")) if srt is not None else []
    snapshot = snapshot_source_file(video)
    meta = probe_video(snapshot.path)
    frames, analysis = scan_frames(meta)
    checks, issues = screen_checks(frames, Fraction(meta.duration), config)
    captions, samples, extra = caption_checks(
        meta, [frame.time for frame in frames], cues, config.max_vision_samples
    )
    verify_source_snapshot_unchanged(snapshot, video)
    return {
        "schema_version": "1.0",
        "source": {
            "video_path": meta.path,
            "video_stream_index": meta.video_stream_index,
            "source_file_sha256": snapshot.sha256,
            "file_size_bytes": snapshot.file_size_bytes,
            "display_width": meta.display_width,
            "display_height": meta.display_height,
            "duration": meta.duration,
            "srt_path": str(Path(srt).resolve()) if srt else None,
        },
        "config": asdict(config),
        "analysis": analysis,
        "checks": {**checks, **captions},
        "box_coordinates": "显示画面左上为原点，归一化 [左, 上, 右, 下]。",
        "caption_samples": samples,
        "issues": sorted(issues + extra, key=lambda item: Fraction(item["start"])),
        "limitation": "定位时间为成片相对秒，区间左闭右开。未发现候选问题不代表通过人工验收。",
    }
