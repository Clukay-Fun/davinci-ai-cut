"""映射已有的原片 SRT，跨切点逐片保留原文并记录缺口。"""

from davinci_ai_cut.common.srt import Cue, format_srt, format_timestamp, parse_srt
from davinci_ai_cut.common.time_math import format_fraction as fmt

from .timeline import TimelineMap


def remap_srt(text: str, mapping: TimelineMap) -> tuple[str, dict]:
    cues = parse_srt(text)
    output, dropped, split = [], [], []
    for cue in cues:
        record = {
            "index": cue.index,
            "source_start": fmt(cue.start),
            "source_end": fmt(cue.end),
            "text": cue.text,
        }
        parts = mapping.map_source_range(cue.start, cue.end)
        if not parts:
            reason = "out_of_bounds" if cue.start >= mapping.duration else "fully_deleted"
            dropped.append(dict(record, reason=reason))
            continue
        if parts[0].partial:
            split.append(
                dict(
                    record,
                    partial=True,
                    parts=[p.to_dict(mapping.fps) for p in parts],
                    clipped_at_end=cue.end > mapping.duration,
                    deleted=[
                        [fmt(a), fmt(b)] for a, b in mapping.deleted_ranges(cue.start, cue.end)
                    ],
                )
            )
        for i, p in enumerate(parts):
            if format_timestamp(p.timeline_start) == format_timestamp(p.timeline_end):
                dropped.append(dict(record, part_index=i, reason="rounded_to_zero"))
            else:
                output.append(Cue(cue.index, p.timeline_start, p.timeline_end, cue.text))
    output.sort(key=lambda c: c.start)
    return format_srt(output), {
        "input_cue_count": len(cues),
        "output_cue_count": len(output),
        "dropped_cues": dropped,
        "split_cues": split,
        "warnings": ["跨剪点字幕逐段保留全文，请复核断句。"] if split else [],
    }
