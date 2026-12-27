"""Derive every caption from admitted source evidence. Never accept model prose as copy."""

import re
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from unicodedata import east_asian_width, normalize

from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.common.time_math import format_fraction, nearest_frame
from davinci_ai_cut.edit_orchestrator.baseline import canonical, digest, load, require
from davinci_ai_cut.edit_orchestrator.plan import _check, segments

STYLE = load(Path(__file__).with_name("style.schema.json"))


def _clean(text):
    return "".join(c for c in normalize("NFKC", text).casefold() if c.isalnum())


def _lines(path):
    script = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".srt" or re.search(r"(?m)^\s*\d+:\d+:\d+[,.]\d+\s*-->", script):
        script = "\n".join(c.text for c in parse_srt(script))
    return dict(enumerate(script.splitlines(), 1))


def text_width(text):
    return sum(1 if east_asian_width(c) in "WFA" else 0.62 for c in text)


def advance_width(text, size):
    # Source Han SC on the 1080x1920 Text+ canvas, measured on a rendered row.
    return text_width(text) * size * 0.56


def _onsets(cue, tokens, tm, equivalents):
    """Map a token once. Keep spoken numbers and multi-letter tokens together."""
    group = {}
    for eq in equivalents:
        ids = eq["token_ids"]
        if eq["line"] == cue["line"] and ids and set(ids) <= set(cue["token_ids"]):
            for i, token in enumerate(ids):
                group[token] = eq["script"] if not i else ""
    chars, times = "", []
    for tid in cue["token_ids"]:
        token = tokens[tid]
        p = tm.map_source_time(Fraction(token["video_relative_time"]))
        require(p.status == "kept" and p.segment_index == cue["segment_index"], "字幕证据跨剪口")
        if not token["timestamp_valid"] or token.get("is_fallback_source"):
            return []
        key = _clean(group.get(tid, token["text"]))
        chars += key
        times.extend([nearest_frame(p.timeline_time, tm.fps)] * len(key))
    raw = cue["display_text"].replace("\n", "")
    if not chars or chars != _clean(raw) or times != sorted(times):
        return []
    result = []
    offset = 0
    for char in raw:
        n = len(_clean(char))
        if offset >= len(times) and n:
            return []
        result.append(times[offset] if n else result[-1] if result else times[0])
        offset += n
    return result if offset == len(times) else []


def _review_line(cues, text, differences, gap):
    # Both script boundaries need reliable evidence in one kept segment.
    if (
        not cues
        or not text
        or len({c["segment_index"] for c in cues}) > 1
        or any(
            d["kind"]
            in ("deleted", "ambiguous_timing", "shared_onset", "out_of_bounds", "submillisecond")
            for d in differences
        )
    ):
        return None
    first, last = cues[0], cues[-1]
    if not text.startswith(first["script"]) or not text.endswith(last["script"]):
        return None
    if any(b["start_ms"] - a["end_ms"] > gap for a, b in zip(cues, cues[1:], strict=False)):
        return None
    if len(cues) == 1 and first["script"] != text:
        return None
    return first | {
        "script": text,
        "display_text": first["display_text"] if len(cues) == 1 else text,
        "timeline_end": last["timeline_end"],
        "end_ms": last["end_ms"],
    }


def _adapt(cue, fit, sample, marks, first, stop):
    """Transfer visual keys only, strictly inside this utterance's admitted frame range."""
    raw = cue["display_text"].replace("\n", "")
    if not sample or digest(raw) != sample["signature"]:
        # Different text: only reuse the estimated line capacity. Keep V1's
        # semantic breaks for longer lines and all current token timings.
        if text_width(raw) <= fit["wrap_em"]:
            cue = cue | dict(display_text=raw)
        return cue, marks
    require(len(raw) == sample["length"], "参考句字数错误")
    at = sample["line_break"]
    if at:
        require(
            not (
                re.search(r"\d[十百千万亿]*$", raw[:at])
                and re.match(r"[\d十百千万亿元%％]", raw[at:])
            ),
            "参考断行切分数值",
        )
    cue = cue | dict(display_text=raw[:at] + "\n" + raw[at:] if at else raw)
    if not marks or not sample["groups"]:
        return cue, marks
    # The source timestamps above establish eligibility, not a new transcription.
    # Like the sample, the active phrase can precede individual spoken syllables.
    result = []
    for group in sample["groups"]:
        key = first + ((stop - first) * group["progress"] + 5000) // 10000
        result.extend([min(stop - 2, key)] * (group["end"] - len(result)))
    return cue, result


def _write_on(count, length, fit):
    # Text+ can expose glyph k+1 after serializing a fractional k/n (e.g. 2/7).
    # Stay just inside glyph k for both the white End and the shared accent
    # boundary. Preserve exact endpoints, timestamps and pre-calibration plans.
    if fit and fit.get("write_on") == "interior" and 0 < count < length:
        return (count - 0.05) / length
    return count / length


def _rows(cue, style, focus, times, first, stop, aspect):
    rows = cue["display_text"].split("\n")
    require("".join(rows) == cue["script"].replace("\n", "") and all(rows), "字幕正文不一致")
    word = focus.get("word", "")
    if word:
        require(sum(r.count(word) for r in rows) == 1, "强调词须唯一且不可跨行")
    scale = focus.get("zoom", 1)
    # Width is only an estimate. The decoded result needs a separate margin check.
    widths = [text_width(r) + text_width(word) * (scale - 1) * (word in r) for r in rows]
    fit = style.get("cue_fit")
    spacing = style.get("spacing", 1) if fit else 1
    max_width = min(0.83, max(0.78, fit["max_width"])) if fit else 0.78
    size = min(style["size"], max_width / (0.56 * max(widths) * spacing))
    if len(rows) > 2 or size < 0.038 or any(ord(c) < 32 for r in rows for c in r):
        return []
    tracking = style.get("tracking") == "active_word"
    leading = 0.28 if tracking else 0.37
    result = []
    offset = 0
    for row_num, (row, width) in enumerate(zip(rows, widths, strict=True)):
        x = 0.5 - width * size * 0.56 * spacing / 2
        gap = size * aspect * leading * scale
        if fit and fit["line_step"]:
            gap = max(0.26 * size * aspect, fit["line_step"] / 2)
        y = style["y"] + (len(rows) - 1 - 2 * row_num) * gap
        pieces = row.partition(word) if word and word in row else (row, "", "")
        for i, piece in enumerate(pieces):
            if not piece:
                continue
            highlight = i == 1
            w = advance_width(piece, size) * spacing * (scale if highlight else 1)
            onsets = times[offset : offset + len(piece)]
            keys = {}
            for j, t in enumerate(onsets):
                keys[t] = j + 1
            points = [[frame, _write_on(count, len(piece), fit)] for frame, count in keys.items()]
            start = points[0][0] if points else first
            result.append(
                dict(
                    text=piece,
                    x=round(x + w / 2, 6),
                    y=round(y, 6),
                    size=round(size, 6),
                    zoom=scale if highlight and stop - start > 5 else 1,
                    fill=style["accent" if highlight else "fill"],
                    highlight=int(highlight),
                    start=start,
                    reveal=points if tracking or len(points) > 1 else [],
                )
            )
            offset += len(piece)
            if tracking and points:
                # Keep the white row visible. Its accent ends on the next distinct
                # token, even when one spoken group straddles the line break.
                result[-1]["active_end"] = next((t for t in times[offset:] if t > onsets[-1]), stop)
            x += w
    return result


def layout(tm, report, tokens, lines, style):
    _check(style, STYLE, "style")
    if style["font"] == "PingFang SC":
        require(style["face"] != "Bold", "苹方字重不可用")
    else:
        require(style["face"] != "Semibold", "字重与字族不匹配")
    fit = style.get("cue_fit")
    if fit:
        from davinci_ai_cut.reference_style.cue_fit import validate_fit

        require(style.get("tracking") == "active_word", "参考跟读模式缺失")
        samples = validate_fit(fit)
    require(len(set(style["animated"])) == len(style["animated"]), "逐字指令重复")
    focus = {f["cue"]: f for f in style["focus"]}
    require(len(focus) == len(style["focus"]), "强调指令重复")
    require(not (style.get("tracking") and focus), "跟读强调与固定强调不可重叠")
    grouped = defaultdict(list)
    issues = defaultdict(list)
    for d in report["differences"]:
        issues[d["line"]].append(d)
    for c in report["cues"]:
        grouped[c["line"]].append(c)
    known = {c["index"] for c in report["cues"]}
    require((set(style["animated"]) | set(focus)) <= known, "引用未知字幕")
    spans = segments(tm)
    result = []
    warnings = []
    aspect = tm.source["display_width"] / tm.source["display_height"]
    for line in sorted(set(grouped) | {k for k in issues if k is not None}):
        cues = grouped[line]
        disputed = bool(issues[line])
        if disputed:
            complete = _review_line(cues, lines.get(line), issues[line], report["max_gap_ms"])
            warnings.append(
                dict(line=line, display="static" if complete else "omitted", evidence=issues[line])
            )
            if not complete:
                continue
            cues = [complete]
        for c in cues:
            index = c["index"]
            seg = c["segment_index"]
            start, end, _ = spans[seg]
            first = nearest_frame(Fraction(c["timeline_start"]), tm.fps)
            stop = min(end, nearest_frame(Fraction(c["timeline_end"]), tm.fps))
            require(start <= first and stop <= end, "字幕越过片段")
            if first >= stop:
                warnings.append(dict(line=line, display="omitted", reason="no_whole_frame"))
                continue
            require(not result or result[-1]["end"] <= first, "字幕时间冲突")
            marks = []
            if not disputed and index in style["animated"]:
                marks = _onsets(c, tokens, tm, report["normalized_equivalents"])
                if not marks or marks[0] != first or marks[-1] >= stop - 1:
                    warnings.append(dict(line=line, display="static", reason="onset_evidence"))
                    marks = []
            accent = {} if disputed else focus.get(index, {})
            if fit and not disputed:
                c, marks = _adapt(c, fit, samples.get(index), marks, first, stop)
            layers = _rows(c, style, accent, marks, first, stop, aspect)
            if not layers:
                warnings.append(dict(line=line, display="omitted", reason="layout_needs_review"))
                continue
            result.append(
                dict(
                    id=f"cue-{index}",
                    action="fusion.caption",
                    cue=index,
                    segment=seg,
                    start=first,
                    end=stop,
                    layers=layers,
                    review=int(disputed),
                    reason=style["reason"],
                    depends_on=[],
                    expected="visible_in_range",
                    on_failure="stop",
                )
            )
    if issues[None]:
        warnings.append(dict(line=None, display="review_audio", evidence=issues[None]))
    return result, warnings


def design(bundle, tm, run, baseline, style):
    report = load(Path(bundle["alignment"]))
    tokens = {t["token_id"]: t for t in load(Path(bundle["transcript"]))["tokens"]}
    lines = _lines(Path(bundle["script"]))
    ops, warnings = layout(tm, report, tokens, lines, style)
    require(ops, "无可靠字幕可写，保留差异报告供复核")
    if "revision" in style:
        selected = [o for o in ops if o["cue"] == style["revision"]["cue"] and not o["review"]]
        require(
            len(selected) == 1
            and any(
                layer["highlight"] and layer["fill"] != style["revision"]["fill"]
                for layer in selected[0]["layers"]
            ),
            "复验须选择可调整的强调词及不同颜色",
        )
    return dict(
        schema_version="2.1",
        revision=1,
        run_id=run,
        baseline=baseline,
        fps=format_fraction(tm.fps),
        style=style,
        operations=ops,
        review=warnings,
    )


def validate_captions(plan, bundle, tm, run, baseline):
    expected = design(bundle, tm, run, baseline, plan["style"])
    require(canonical(plan) == canonical(expected), "字幕计划与时间或原文不一致")
    return plan
