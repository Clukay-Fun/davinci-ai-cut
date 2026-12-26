"""按有证据的原文片段生成剪后字幕，并保留未采用内容的定位信息。"""

from collections import Counter
from difflib import SequenceMatcher
from fractions import Fraction
from itertools import groupby, pairwise
from math import ceil, floor

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.srt import Cue, format_srt
from davinci_ai_cut.common.time_math import format_fraction as fmt
from davinci_ai_cut.common.time_math import nearest_frame
from davinci_ai_cut.fcpxml_builder import TimelineMap

from .evidence import Point, display_end, read_evidence
from .layout import layout, line_limit, width
from .text import Step, match_units, normalized, script_units

SCHEMA_VERSION = "1.0"


def _line(step: Step) -> int | None:
    return step.unit.line if step.unit else None


def _can_correct(
    steps: list[Step],
    i: int,
    points: list[Point],
    matches: Counter,
    segments: list[int | None],
    gap: Fraction,
) -> bool:
    """仅接受同一行内有上下文支持的孤立替换；数字、否定词变化留给人工。"""
    step = steps[i]
    key = step.unit.keys[0]
    other = points[step.lo].key
    sensitive = "不无没非否未勿"
    if any(c.isnumeric() or c in sensitive for c in (key, other)):
        return False
    neighbours = [
        steps[j] for j in (i - 1, i + 1) if 0 <= j < len(steps) and _line(steps[j]) == _line(step)
    ]
    return (
        matches[_line(step)] >= 2
        and bool(neighbours)
        and all(x.kind == "match" for x in neighbours)
        and all(
            segments[j] == segments[step.lo] and abs(points[j].time - points[step.lo].time) <= gap
            for j in (x.hi - 1 if x.hi <= step.lo else x.lo for x in neighbours)
        )
    )


def _decisions(
    steps: list[Step], points: list[Point], timeline: TimelineMap, gap: Fraction
) -> list[tuple[str, int | None]]:
    locations = [timeline.map_source_time(p.time) for p in points]
    segments = [p.segment_index for p in locations]
    matches = Counter(_line(s) for s in steps if s.kind == "match")
    lengths = Counter(_line(s) for s in steps if s.unit)
    decisions = []
    for i, step in enumerate(steps):
        kind = step.kind
        segment = None
        if kind in ("match", "possible_misread"):
            span = locations[step.lo : step.hi]
            segment = span[0].segment_index
            if any(p.status != "kept" for p in span):
                kind = next(p.status for p in span if p.status != "kept")
            elif any(p.segment_index != segment for p in span) or any(
                b.time - a.time > gap for a, b in pairwise(points[step.lo : step.hi])
            ):
                kind = "interrupted_number"
            elif kind == "possible_misread":
                if _can_correct(steps, i, points, matches, segments, gap):
                    kind = "corrected"
            elif matches[_line(step)] == 1 and lengths[_line(step)] > 3:
                kind = "insufficient_context"
        decisions.append((kind, segment))
    return decisions


def _detail(steps: list[Step], points: list[Point], timeline: TimelineMap) -> dict:
    lo, hi = steps[0].lo, steps[-1].hi
    evidence = points[lo:hi]
    source = evidence[0].time if evidence else None
    mapped = timeline.map_source_time(source).timeline_time if source is not None else None
    return {
        "line": _line(steps[0]),
        "script": "\n".join(
            "".join(s.unit.text for s in line if s.unit) for _, line in groupby(steps, _line)
        ),
        "heard": "".join(p.raw for p in evidence),
        "token_ids": list(dict.fromkeys(p.token_id for p in evidence)),
        "source_start": fmt(source) if source is not None else None,
        "timeline_start": fmt(mapped) if mapped is not None else None,
        "previous_token_id": points[lo - 1].token_id if lo else None,
        "next_token_id": points[hi].token_id if hi < len(points) else None,
    }


def _extra_runs(run: list[Step], heard: str, matched: str) -> list[tuple[str, list[Step]]]:
    """整段相邻复述，或夹有口头语的长句重录候选。只分类，绝不全局去重。"""
    a, b = run[0].lo, run[-1].hi
    extra = heard[a:b]
    if heard.endswith(extra, 0, a) or heard.startswith(extra, b):
        return [("repetition", run)]
    if len(extra) < 4:
        return [("extra", run)]
    result = []
    start = 0
    for block in SequenceMatcher(None, extra, matched, autojunk=False).get_matching_blocks():
        if block.size < 4:
            continue
        if start < block.a:
            result.append(("extra", run[start : block.a]))
        start = block.a + block.size
        result.append(("repetition", run[block.a : start]))
    if start < len(run):
        result.append(("extra", run[start:]))
    return result


def align_script(
    script: str,
    transcript: dict,
    timeline: TimelineMap,
    *,
    srt: bool = False,
    max_gap_ms: int = 800,
    max_line_width: int | None = None,
) -> tuple[str, dict]:
    """从已审计的 ASR 起点映射字幕；磁盘文件身份核验由 CLI 封装执行。"""
    if type(max_gap_ms) is not int or max_gap_ms <= 0:
        raise InputMediaError("--max-gap-ms 必须为正整数。")
    gap = Fraction(max_gap_ms, 1000)
    limit = line_limit(timeline.source, max_line_width)
    units = script_units(script, srt=srt)
    points, regions = read_evidence(transcript, timeline.source)
    heard = "".join(p.key for p in points)
    steps = match_units(units, heard)
    decisions = _decisions(steps, points, timeline, gap)
    matched = "".join(heard[s.lo : s.hi] if s.kind == "match" else " " for s in steps)
    differences, equivalents, captions, cues = [], [], [], []

    # 每个差异有原片位置或相邻 token 的定位线索；缺读本身绝无伪造的时间。
    def category(i: int) -> tuple[str, int | None]:
        return decisions[i][0], _line(steps[i])

    for (kind, _), indices in groupby(range(len(steps)), category):
        run = [steps[i] for i in indices]
        if kind == "match":
            for step in run:
                if normalized(step.unit.text) != heard[step.lo : step.hi]:
                    equivalents.append(_detail([step], points, timeline))
            continue
        if kind == "extra":
            differences.extend(
                {"kind": tag, **_detail(part, points, timeline)}
                for tag, part in _extra_runs(run, heard, matched)
            )
            continue
        differences.append(
            {
                "kind": "possible_misread" if kind == "corrected" else kind,
                "corrected_from_script": kind == "corrected",
                **_detail(run, points, timeline),
            }
        )

    def emit(group: list[Step], wrap: int | None, release: Fraction, method: str) -> None:
        lo, hi = group[0].lo, group[-1].hi
        start = points[lo].time
        # 最后一个字的显示余量可能触及剪口，仅使用含已匹配起点的片段。
        parts = timeline.map_source_range(start, release)
        detail = _detail(group, points, timeline)
        if not parts or release <= points[hi - 1].time:
            differences.append({"kind": "ambiguous_timing", **detail})
            return
        piece = parts[0]
        first_ms = ceil(piece.timeline_start * 1000)
        stop_ms = floor(piece.timeline_end * 1000)
        if first_ms >= stop_ms:
            differences.append({"kind": "submillisecond", **detail})
            return
        if _line(group[0]) != _line(group[-1]):
            differences.append({"kind": "shared_onset", **detail})
        index = len(cues) + 1
        text = detail["script"]
        if wrap is not None:
            pos = sum(len(s.unit.text) for s in group[:wrap])
            text = text[:pos] + "\n" + text[pos:]
        widths = [width(line) for line in text.splitlines()]
        cues.append(Cue(index, Fraction(first_ms, 1000), Fraction(stop_ms, 1000), text))
        captions.append(
            {
                "index": index,
                **detail,
                "display_text": text,
                "line_widths": widths,
                "layout_overflow": bool(limit and (max(widths) > limit or len(widths) > 2)),
                "segment_index": piece.segment_index,
                "last_token_onset": fmt(points[hi - 1].time),
                "source_end": fmt(piece.source_end),
                "timeline_end": fmt(piece.timeline_end),
                "display_end_method": method + ("+segment_cap" if piece.partial else ""),
                "start_ms": first_ms,
                "end_ms": stop_ms,
            }
        )

    def emit_group(group: list[Step], segment: int) -> None:
        hi = group[-1].hi
        release, method = display_end(points, hi, regions)
        end = min(release, timeline.kept_segments[segment].source_end)
        for part, wrap in layout(group, points, limit, end):
            if part[-1].hi == hi:
                emit(part, wrap, release, method)
            else:
                emit(part, wrap, points[part[-1].hi].time, "next_token_onset")

    group = []
    for i, step in enumerate(steps):
        kind, segment = decisions[i]
        accepted = kind in ("match", "corrected")
        if group and (
            not accepted
            or (
                _line(step) != _line(group[-1])
                and points[step.lo].time != points[group[-1].hi - 1].time
            )
            or segment != decisions[i - 1][1]
            or points[step.lo].time - points[group[-1].hi - 1].time > gap
        ):
            emit_group(group, decisions[i - 1][1])
            group = []
        if accepted:
            group.append(step)
    if group:
        emit_group(group, decisions[-1][1])

    fallback = sorted({p.token_id for p in points if p.fallback})
    report = {
        "schema_version": SCHEMA_VERSION,
        "source": timeline.source,
        "transcript_schema_version": transcript["schema_version"],
        "timeline_name": timeline.timeline_name,
        "edited_duration": fmt(timeline.edited_duration),
        "max_gap_ms": max_gap_ms,
        "max_line_width": limit,
        "timeline_fps": fmt(timeline.fps),
        "first_cue_frame": nearest_frame(cues[0].start, timeline.fps) if cues else None,
        "summary": {
            "script_line_count": len({u.line for u in units}),
            "token_count": len(transcript["tokens"]),
            "cue_count": len(cues),
            "layout_overflow_indices": [c["index"] for c in captions if c["layout_overflow"]],
            "difference_counts": dict(Counter(d["kind"] for d in differences)),
            "normalized_count": len(equivalents),
        },
        "differences": differences,
        "normalized_equivalents": equivalents,
        "fallback_token_ids": fallback,
        "cues": captions,
        "limitations": [
            "ASR 无法区分漏读与漏识、误读与误识。仅对有上下文支持的孤立替换按文案显示。",
            "重复口播根据相邻复述或与已匹配段连续四字以上相同标记，均需人工复核。",
            "补盲 token 保留并标记来源。字幕结束为估计显示边界，不能用作语音终点或裁切依据。",
            "同一 token 的多字共享起点。没有时间证据的文案不插值，不生成字幕。",
            "行宽为全角字估算值，实际显示须检查字体、字号与边距。首条帧号相对时间线起点，按最近帧估算。",
        ],
    }
    return format_srt(cues), report
