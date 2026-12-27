"""Edit Plan 2.9 caption pages built from the admitted V1 occurrences, never model text."""

import re
from collections import defaultdict
from fractions import Fraction
from math import ceil, floor
from pathlib import Path

from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.edit_orchestrator.baseline import digest, load, require
from davinci_ai_cut.edit_orchestrator.coverage import _FACT, build_content
from davinci_ai_cut.edit_orchestrator.locked_title import ROLE
from davinci_ai_cut.edit_orchestrator.plan import _check
from davinci_ai_cut.reference_style.cue_fit import validate_fit

from .breaks import minimum, paginate, protected_positions
from .captions import STYLE, _adapt, _clean, _onsets, _rows, text_width


def _phrase_at(text, index):
    for phrase in re.finditer(r"[^，。！？；!?;]+[，。！？；!?;]?", text):
        if phrase.start() <= index < phrase.end():
            return phrase.span()
    return 0, len(text)


def _evidence(content, words, positions):
    """Find affected phrases by occurrence, never a global text search for the same word."""
    rows = {r["line"]: r["text"] for r in content["lines"]}
    blocked, pending = defaultdict(list), set()
    bound = {tid: c for c in content["cues"] if c["span"] for tid in c["token_ids"]}
    warnings = []

    def protect(line, index):
        blocked[line].append(_phrase_at(rows[line], index))

    # A deleted or unmatched negation, amount or unit can reverse an adjacent
    # matched fragment. Retain the rest of the line outside that assertion.
    gaps = defaultdict(list)
    for line, text in rows.items():
        cursor = 0
        for a, b in [c["span"] for c in content["cues"] if c["line"] == line and c["span"]] + [
            (len(text), len(text))
        ]:
            if a > cursor:
                gaps[line].append((cursor, a))
            for protected in (_FACT, ROLE):
                for match in protected.finditer(text, cursor, a):
                    protect(line, match.start())
            cursor = b
    for pos, d in enumerate(content["differences"]):
        ids = d["token_ids"]
        line = d["line"]
        before, after = d.get("previous_token_id"), d.get("next_token_id")
        left, right = bound.get(before), bound.get(after)
        own = bound.get(ids[0]) if ids else None
        corrected = d.get("corrected_from_script") and own
        critical = any(
            _FACT.search(x)
            or (line is not None and ROLE.search(x))
            or re.search(r"[甲乙丙丁元亿万%％‰+−-]", x)
            for x in (d["script"], d["heard"])
        )
        if corrected:
            at = positions.get(ids[0], own["span"][0])
            context = rows[line][slice(*_phrase_at(rows[line], at))]
            # A substitution may touch only part of the actor (e.g. 母 in 母亲).
            # Only infer a specific switch when the heard alternative also
            # identifies an actor. An unrecognized syllable remains unverified.
            for role in ROLE.finditer(rows[line]):
                if role.start() <= at < role.end():
                    i = at - role.start()
                    other = role[0][:i] + d["heard"] + role[0][i + len(d["script"]) :]
                    critical |= bool(ROLE.fullmatch(other) and other != role[0])
            locked = protected_positions(rows[line])
            critical |= at in locked or at + 1 in locked
            # Swapping actors or changing a relative date may leave every digit
            # and verb intact. Avoid claiming an isolated ASR correction there.
            if _clean(d["script"]) not in ("的", "了", "着", "过"):
                critical |= bool(
                    re.search(r"给|向|付款|借|汇|由|归|欠|收|转账|被判|[年月日号]", context)
                )
        reason = "unmatched_script" if line else "unverified_speech"
        display = "omitted" if line else "review_audio"
        if critical and d["kind"] != "repetition":
            reason = "fact_conflict"
            if corrected:
                protect(line, at)
            elif line is not None:
                # Do not punish a following, unrelated sentence for an amount
                # wholly absent from the aligned occurrences.
                for lo, hi in gaps[line]:
                    if d["script"] in rows[line][lo:hi]:
                        protect(line, lo + rows[line][lo:hi].index(d["script"]))
            elif (
                left
                and right
                and left["line"] == right["line"]
                and left["span"][1] < right["span"][0]
            ):
                protect(left["line"], left["span"][1])
            elif right:
                protect(right["line"], right["span"][0])
            elif (
                left
                and (line is None or left["line"] == line)
                and not re.search(r"[，。！？；!?;]$", left["script"])
            ):
                protect(left["line"], left["span"][1] - 1)
        elif corrected:
            pending.update(ids)
            display, reason = "static", "unverified_speech"
            window = [words.get(i) for i in (before, *ids, after)]
            if (
                left
                and right
                and all(
                    w and w["reliable"] and w["segment"] == own["segment_index"] for w in window
                )
                and all(
                    0
                    < Fraction(y["timeline_time"]) - Fraction(x["timeline_time"])
                    <= Fraction(content["max_gap_ms"], 1000)
                    for x, y in zip(window, window[1:], strict=False)
                )
            ):
                reason = "script_correction"
        warnings.append(dict(position=pos, line=line, display=display, reason=reason, evidence=[d]))
    return blocked, pending, warnings


def _cuts(cue, words, groups, positions=None):
    """Exact script offsets -> token offsets. Never split a numeric group or shared onset."""
    ids = cue["token_ids"]
    raw = cue["script"]
    offsets = [i for i, ch in enumerate(raw) for _ in _clean(ch)]
    if not offsets or not cue["anchored"] or not cue["span"]:
        return {}
    cuts = {0: 0}
    i = used = 0
    while i < len(ids):
        t = words[ids[i]]
        group = groups.get(ids[i])
        n = len(group["token_ids"]) if group else 1
        if group and ids[i : i + n] != group["token_ids"]:
            return {}
        if positions is not None and used < len(offsets):
            for tid in ids[i : i + n]:
                positions[tid] = cue["span"][0] + offsets[used]
        if (
            i
            and used < len(offsets)
            and words[ids[i - 1]]["frame"] < t["frame"]
            and (not used or offsets[used] != offsets[used - 1])
        ):
            cuts[offsets[used]] = i
        used += len(_clean(group["script"] if group else t["text"]))
        i += n
    if used != len(offsets):
        return {}
    cuts[len(raw)] = len(ids)
    return cuts


def _join(cues, pending, blocked, style, fps, locks):
    """Repair a split word only across two contiguous, fully evidenced original cues."""
    i = 0
    while i < len(cues):
        c = cues[i]
        i += 1
        if i < len(cues):
            d = cues[i]
            ids = c["token_ids"] + d["token_ids"]
            line = c["line"]
            if (
                line == d["line"]
                and c["segment_index"] == d["segment_index"]
                and c["anchored"]
                and d["anchored"]
                and c["span"]
                and d["span"]
                and c["span"][1] == d["span"][0]
                and Fraction(c["timeline_end"]) == Fraction(d["timeline_start"])
                and c["token_ids"][-1] + 1 == d["token_ids"][0]
                and not pending.intersection(ids)
                and not any(a < d["span"][1] and b > c["span"][0] for a, b in blocked[line])
                and not re.search(r"[，。！？；：、,.!?;:]$", c["script"])
                and (c["span"][1] in locks[line] or len(d["script"].rstrip("，。！？；")) <= 2)
            ):
                raw = c["script"] + d["script"]
                layout = paginate(
                    raw,
                    {0: c["start"], len(raw): d["end"]},
                    style,
                    {k - c["span"][0] for k in locks[line]},
                    fps,
                )
                if layout:
                    i += 1
                    c = c | dict(
                        script=raw,
                        token_ids=ids,
                        span=[c["span"][0], d["span"][1]],
                        end=d["end"],
                        timeline_end=d["timeline_end"],
                        end_ms=d["end_ms"],
                        next_token_id=d.get("next_token_id"),
                        source_end=d.get("source_end"),
                        display_end_method=d.get("display_end_method"),
                    )
        yield c


def pages(content: dict, style: dict):
    if "speech" in content:
        from .spoken import pages as spoken_pages

        # Preserve registered, exact visual timing only after checking the entire
        # retained inventory. A single extra onset defeats whole-script reuse.
        fit = style.get("cue_fit", {})
        if (
            fit.get("samples")
            and not content["differences"]
            and not content["speech"]["continuations"]
            and all(c["anchored"] and c["span"] for c in content["cues"])
            and [k for c in content["cues"] for k in c["token_ids"]]
            == [t["id"] for t in content["tokens"]]
            and [k for r in content["speech"]["runs"] for k in r["token_ids"]]
            == [t["id"] for t in content["tokens"]]
        ):
            samples = validate_fit(fit)
            if len(samples) == len(content["cues"]) and all(
                samples.get(c["index"], {}).get("signature") == digest(c["script"])
                for c in content["cues"]
            ):
                registered, notes = _aligned_pages(content, style)
                if [k for c in registered for k in c["token_ids"]] == [
                    t["id"] for t in content["tokens"]
                ]:
                    return registered, notes
        return spoken_pages(content, style)
    return _aligned_pages(content, style)


def _aligned_pages(content, style):
    fit = style.get("cue_fit")
    samples = validate_fit(fit) if fit else {}
    original = {c["index"]: c for c in content["cues"]}
    words = {w["id"]: w for w in content["tokens"]}
    corrected = [d for d in content["differences"] if d.get("corrected_from_script")]
    groups = {e["token_ids"][0]: e for e in [*content["equivalents"], *corrected]}
    positions = {}
    cuts_by_id = {c["index"]: _cuts(c, words, groups, positions) for c in content["cues"]}
    blocked, pending, warnings = _evidence(content, words, positions)
    rows = {r["line"]: r["text"] for r in content["lines"]}
    locks = {line: protected_positions(text) for line, text in rows.items()}
    for fact in content["facts"]:
        lo, hi = fact["span"]
        locks[fact["line"]].update(range(lo + 1, hi))
    fps = Fraction(content["fps"])
    result = []
    serial = max((c["index"] for c in content["cues"]), default=0)
    joined = list(_join(content["cues"], pending, blocked, style, fps, locks))
    # An inherited boundary is just as dangerous as a new one. On failure to
    # join, withhold the affected assertion on BOTH sides before emitting pages.
    for cue in joined:
        line = cue["line"]
        for boundary in cue["span"] or ():
            if boundary not in locks[line]:
                continue
            span = _phrase_at(rows[line], boundary)
            if span not in blocked[line]:
                blocked[line].append(span)
                warnings.append(
                    dict(
                        line=line,
                        span=list(span),
                        boundary=boundary,
                        display="omitted",
                        reason="protected_boundary",
                    )
                )
    for c in joined:
        line, origin, ids = c["line"], c["index"], c["token_ids"]
        omitted = dict(line=line, origin=origin, display="omitted", span=c["span"])
        cuts = cuts_by_id[origin]
        if cuts and len(c["script"]) != max(cuts):
            cuts = _cuts(c, words, groups)
        if (
            not cuts
            or c["start"] >= c["end"]
            or any(
                not words[k]["reliable"]
                or words[k]["segment"] != c["segment_index"]
                or not c["start"] <= words[k]["frame"] < c["end"]
                for k in ids
            )
        ):
            warnings.append(omitted | dict(reason="unreliable_boundary"))
            continue
        base = c["span"][0]
        raw = c["script"]
        regions = [
            (max(0, a - base), min(len(raw), b - base))
            for a, b in blocked[line]
            if a < c["span"][1] and b > base
        ]
        frame = {k: words[ids[i]]["frame"] if i < len(ids) else c["end"] for k, i in cuts.items()}
        if frame[0] != c["start"] or list(frame.values()) != sorted(set(frame.values())):
            warnings.append(omitted | dict(reason="ambiguous_onset"))
            continue
        edges = sorted({0, len(raw), *(k for region in regions for k in region if k in cuts)})
        first = True
        for lo, hi in zip(edges, edges[1:], strict=False):
            skip = omitted | dict(span=[base + lo, base + hi])
            if any(lo < b and hi > a for a, b in regions):
                warnings.append(skip | dict(reason="fact_conflict"))
                continue
            anchors = {k - lo: t for k, t in frame.items() if lo <= k <= hi}
            layout = paginate(raw[lo:hi], anchors, style, {k - base - lo for k in locks[line]}, fps)
            if not layout:
                warnings.append(skip | dict(reason="no_readable_layout"))
            for a, b, display in layout:
                a, b = a + lo, b + lo
                selected = ids[cuts[a] : cuts[b]]
                initial, final = words[selected[0]], words[selected[-1]]
                following = words[ids[cuts[b]]] if b < len(raw) else None
                t0 = Fraction(initial["timeline_time"])
                t1 = Fraction(following["timeline_time"] if following else c["timeline_end"])
                if not first:
                    serial += 1
                page = c | dict(
                    index=origin if first else serial,
                    origin=origin,
                    line=line,
                    span=[base + a, base + b],
                    start=frame[a],
                    end=frame[b],
                    start_ms=ceil(t0 * 1000),
                    end_ms=floor(t1 * 1000),
                    display_text=display,
                    script=raw[a:b],
                    token_ids=selected,
                    heard="".join(words[k]["text"] for k in selected),
                    previous_token_id=ids[cuts[a] - 1] if a else c.get("previous_token_id"),
                    next_token_id=following["id"] if following else c.get("next_token_id"),
                    source_start=initial["source_time"],
                    source_end=following["source_time"]
                    if following
                    else str(Fraction(initial["source_time"]) + t1 - t0),
                    last_token_onset=final["source_time"],
                    timeline_start=str(t0),
                    timeline_end=str(t1),
                    review=bool(pending.intersection(selected)),
                    line_widths=[text_width(r) for r in display.splitlines()],
                    display_end_method="next_token_onset"
                    if following
                    else c.get("display_end_method"),
                    layout_overflow=False,
                )
                # Only a whole, unchanged registered occurrence can use its
                # calibrated rows. Foreign profiles have no visual groups.
                sample = samples.get(origin)
                if (
                    sample
                    and sample["groups"]
                    and not page["review"]
                    and page["span"] == original[origin]["span"]
                    and sample["signature"] == digest(page["script"])
                    and (
                        not sample["line_break"]
                        or page["span"][0] + sample["line_break"] not in locks[line]
                    )
                ):
                    adapted, _ = _adapt(page, fit, sample, [], page["start"], page["end"])
                    widths = [text_width(r) for r in adapted["display_text"].splitlines()]
                    limit = min(0.83, max(0.78, fit["max_width"]))
                    if max(widths) * minimum(style) * 0.56 * style.get("spacing", 1) <= limit:
                        page = adapted | dict(calibrated=True, line_widths=widths)
                first = False
                require(not result or result[-1]["end"] <= page["start"], "字幕页面时间冲突")
                result.append(page)
    return result, warnings


def design(bundle, tm, run, baseline, style, *, speech=False, reflow_ids=()):
    _check(style, STYLE, "style")
    require("revision" not in style, "字幕局部计划不接收单项复验指令")
    require(
        style["face"] != ("Bold" if style["font"] == "PingFang SC" else "Semibold"),
        "字重与字族不匹配",
    )
    samples = {}
    if style.get("cue_fit"):
        require(style.get("tracking") == "active_word", "参考跟读模式缺失")
        samples = validate_fit(style["cue_fit"])
    body = Path(bundle["script"])
    transcript = load(Path(bundle["transcript"]))
    report = load(Path(bundle["alignment"]))
    content = build_content(
        body.read_bytes().decode("utf-8-sig"),
        report,
        transcript,
        tm,
        srt=body.suffix.lower() == ".srt",
        local=True,
        speech=speech,
    )
    tokens = {t["token_id"]: t for t in transcript["tokens"]}
    visible, warnings = pages(content, style)
    if reflow_ids:
        from davinci_ai_cut.edit_orchestrator.repair_plan import reflow

        visible = reflow(content, visible, reflow_ids)
    eligible = {c["index"] for c in visible if not c["review"]}
    animated = set(style["animated"])
    focus = {f["cue"]: f for f in style["focus"]}
    require(
        len(animated) == len(style["animated"])
        and len(focus) == len(style["focus"])
        and not (style.get("tracking") and focus)
        and (animated | focus.keys()) <= eligible,
        "未知、重复或争议字幕的动画指令",
    )
    ops = []
    aspect = tm.source["display_width"] / tm.source["display_height"]
    for page in visible:
        index = page["index"]
        first, stop = page["start"], page["end"]
        a, b = Fraction(page["source_start"]), Fraction(page["source_end"])
        parts = tm.map_source_range(a, b)
        require(
            len(parts) == 1
            and not tm.deleted_ranges(a, b)
            and parts[0].segment_index == page["segment_index"]
            and parts[0].timeline_start == Fraction(page["timeline_start"])
            and parts[0].timeline_end == Fraction(page["timeline_end"]),
            "字幕分页越过剪口",
        )
        marks = []
        if index in animated and "reflow_of" not in page:
            marks = (
                page["marks"]
                if "marks" in page
                else _onsets(page, tokens, tm, content["equivalents"])
            )
            if (
                not marks
                or marks[0] != first
                or marks[-1] >= stop - 1
                or ("marks" in page and stop - marks[-1] < tm.fps / 5)
            ):
                warnings.append(
                    dict(line=page["line"], cue=index, display="static", reason="onset_evidence")
                )
                marks = []
            elif page.get("calibrated"):
                # Visual grouping follows the original relative progress only
                # after validating this page's real token anchors above.
                page, marks = _adapt(page, style["cue_fit"], samples[index], marks, first, stop)
        layers = _rows(page, style, focus.get(index, {}), marks, first, stop, aspect)
        require(
            layers and min(r["size"] for r in layers) >= minimum(style),
            "字幕字号或排版低于可读下限",
        )
        full = max(r["reveal"][-1][0] if r["reveal"] else r["start"] for r in layers)
        require(full < stop, "字幕没有完整显示帧")
        ops.append(
            dict(
                id=f"cue-{index}",
                **({"reflow_of": page["reflow_of"]} if "reflow_of" in page else {}),
                action="fusion.caption",
                cue=index,
                segment=page["segment_index"],
                origin=page["origin"],
                span=page["span"],
                span_ids=[[page["line"], *page["span"]]],
                evidence_frames=[full, stop - 1],
                token_ids=page["token_ids"],
                start=first,
                end=stop,
                layers=layers,
                review=int(page["review"]),
                reason=style["reason"],
                depends_on=[],
                expected="visible_in_range",
                on_failure="stop",
            )
        )
    if not ops:
        issue = next((w for w in warnings if w["reason"] == "protected_boundary"), None)
        if issue:
            raise ValueError(
                f"无可靠字幕可写，受保护短语无法安全合页，第 {issue['line']} 行"
                f"原文字位 {issue['span']}，断点 {issue['boundary']}"
            )
        raise ValueError("无可靠字幕可写，保留差异报告供复核")
    return dict(
        schema_version="2.9",
        revision=1,
        run_id=run,
        baseline=baseline,
        fps=format_fraction(tm.fps),
        style=style,
        operations=ops,
        review=warnings,
    )
