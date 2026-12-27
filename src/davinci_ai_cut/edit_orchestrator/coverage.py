"""Plan-only diagnostics against admitted source evidence. Never infer speech end times."""

import re
from collections import defaultdict
from fractions import Fraction
from itertools import groupby
from unicodedata import normalize

from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.common.time_math import nearest_frame
from davinci_ai_cut.fcpxml_builder import TimelineMap

from .baseline import canonical, require

# Conservative protected occurrences. Retain the entire surrounding assertion,
# including actor, units, signs and qualifiers, for exact comparison.
_FACT = re.compile(
    r"(?P<date>\d{2,4}[-./年]\d{1,2}(?:[-./月]\d{1,2}日?)?|[年月日号周])"
    r"|(?P<number>[+＋负−\-￥¥$]?[零〇一二三四五六七八九十百千万亿两\d]+"
    r"(?:[.．,，]\d+)*(?:多|余)?[千百亿万]*[元块%％‰]?)"
    r"|(?P<negation>不得|不要|禁止|不|无|没|非|否|未|勿|别|免于|严禁)"
    r"|(?P<condition>如果|若|除非|只有|仅|必须|方可|否则|至少|至多|超过|以上|以下)"
    r"|(?P<relation>借|贷|担保|欠|付|转账|转给|汇|给|向|由|归|属于|收|退|被|判|甲方|乙方)"
)


def _key(text):
    return "".join(c for c in normalize("NFKC", text).casefold() if c.isalnum())


def _source(script, srt):
    text = script.removeprefix("\ufeff")
    if srt or re.search(r"(?m)^\s*\d+:\d+:\d+[,.]\d+\s*-->", text):
        text = "\n".join(c.text for c in parse_srt(text))
    lines, facts = [], []
    offset = byte = 0
    for i, raw in enumerate(text.splitlines(keepends=True), 1):
        line = raw.rstrip("\r\n")
        positions = [j for j, char in enumerate(line) for _ in _key(char)]
        lines.append(dict(line=i, text=line, offset=offset, byte_offset=byte, positions=positions))
        for clause in re.finditer(r"[^。！？；!?;]+[。！？；!?;]?", line):
            for match in _FACT.finditer(line, *clause.span()):
                facts.append(
                    dict(
                        line=i,
                        span=list(match.span()),
                        context=list(clause.span()),
                        kind=match.lastgroup,
                    )
                )
        offset += len(raw)
        byte += len(raw.encode())
    return lines, facts


def _locate(line, cues):
    """Only keep locations common to the earliest and latest ordered alignments."""
    left, right = 0, len(line)
    for cue in cues:
        pos = line.find(cue["script"], left)
        if pos < 0:
            for item in cues:
                item["span"] = None
            return
        left = pos + len(cue["script"])
        cue["span"] = [pos, left]
    for cue in reversed(cues):
        right = line.rfind(cue["script"], 0, right)
        if cue["span"][0] != right:
            cue["span"] = None


def _speech_key(text):
    # Do not discard signs, decimal points and percentages during fact checks.
    return "".join(
        c for c in normalize("NFKC", text).casefold() if c.isalnum() or c in "+-−.%‰¥$"
    ).replace("〇", "零")


def _anchored(cue, words, groups):
    """Only V1 numeric groups or documented corrections can link nonidentical text."""
    ids = cue["token_ids"]
    if not ids or ids != sorted(set(ids)) or not all(i in words for i in ids):
        return False
    pieces = {i: words[i] for i in ids}
    for i in ids:
        group = groups.get(i)
        if not group:
            continue
        members = group["token_ids"]
        if (
            group["line"] != cue["line"]
            or not set(members) <= pieces.keys()
            or _speech_key("".join(words[k] for k in members)) != _speech_key(group["heard"])
        ):
            return False
        pieces.update(dict.fromkeys(members, ""))
        pieces[i] = group["script"]
    return _speech_key("".join(pieces.values())) == _speech_key(cue["script"])


def build_content(
    script: str,
    alignment: dict,
    transcript: dict,
    tm: TimelineMap,
    *,
    srt: bool = False,
    local: bool = False,
    speech: bool = False,
) -> dict:
    """Freeze the denominator before selecting any objects. UTF-8 offsets refer to body text."""
    lines, facts = _source(script, srt)
    tokens, cues = [], []
    grouped = defaultdict(list)
    words = {}
    corrected = [d for d in alignment["differences"] if d.get("corrected_from_script")]
    groups = {
        e["token_ids"][0]: e for e in [*alignment.get("normalized_equivalents", []), *corrected]
    }
    for t in transcript["tokens"]:
        point = tm.map_source_time(Fraction(t["video_relative_time"]))
        require(point.status != "out_of_bounds", "口播锚点超出原片")
        if point.status == "kept":
            require(t["token_id"] not in words, "口播锚点编号重复")
            words[t["token_id"]] = t["text"]
            tokens.append(
                dict(
                    id=t["token_id"],
                    segment=point.segment_index,
                    frame=nearest_frame(point.timeline_time, tm.fps),
                    reliable=t["timestamp_valid"] and not t.get("is_fallback_source", False),
                )
            )
            if local:
                tokens[-1].update(
                    text=t["text"],
                    source_time=t["video_relative_time"],
                    timeline_time=str(point.timeline_time),
                )
    for c in alignment["cues"]:
        segment = tm.kept_segments[c["segment_index"]]
        a, b = Fraction(c["timeline_start"]), Fraction(c["timeline_end"])
        require(segment.timeline_start <= a < b <= segment.timeline_end, "字幕证据越过保留段")
        cue = c | dict(
            start=nearest_frame(a, tm.fps),
            end=min(nearest_frame(b, tm.fps), int(segment.timeline_end * tm.fps)),
            anchored=_anchored(c, words, groups),
            span=None,
        )
        cues.append(cue)
        grouped[c["line"]].append(cue)
    for line in lines:
        _locate(line["text"], grouped[line["line"]])
    content = dict(
        lines=lines,
        facts=facts,
        tokens=tokens,
        cues=cues,
        fps=str(tm.fps),
        differences=alignment["differences"],
        equivalents=alignment.get("normalized_equivalents", []),
        max_gap_ms=alignment["max_gap_ms"],
    )
    if speech:
        from .quality import _speech_regions
        from .retained import freeze

        require(local, "口播清单需要保留原片与剪后坐标")
        content["speech"] = freeze(content, tm, _speech_regions(transcript, tm))
    return content


def _target(op, row, cues, gap, disputed):
    """Legacy static review can combine existing cues, never cross a segment or extend one."""
    target = next((c for c in cues if c["index"] == op["cue"]), None)
    if not target or not target["span"]:
        return None
    span, expected = target["span"], [target]
    if op.get("review") and disputed:
        if (
            target != cues[0]
            or any(not c["span"] or c["segment_index"] != op["segment"] for c in cues)
            or cues[0]["span"][0] != 0
            or cues[-1]["span"][1] != len(row["text"])
            or any(b["start_ms"] - a["end_ms"] > gap for a, b in zip(cues, cues[1:], strict=False))
        ):
            return None
        span, expected = [0, len(row["text"])], cues
    if (
        op["start"] != target["start"]
        or op["end"] != expected[-1]["end"]
        or op["segment"] != target["segment_index"]
        or op["start"] >= op["end"]
        or "".join(x["text"] for x in op["layers"]) != row["text"][slice(*span)]
    ):
        return None
    return span, expected


def _counts(total, matched, unverified=0):
    return dict(
        total=total,
        matched=matched,
        unmatched=total - matched - unverified,
        unverified=unverified,
        exempt=0,
    )


def _legacy_links(content, plan, rows, by_id, issue):
    grouped = defaultdict(list)
    for c in content["cues"]:
        grouped[c["line"]].append(c)
    disputed = {d["line"] for d in content["differences"] if d["line"] is not None}
    uncertain = disputed | {c["line"] for c in content["cues"] if not c["anchored"]}
    if uncertain:
        issue("U", "SCRIPT_DIFFERENCES", "原稿与转录存在差异，计划关联不能消除争议")
    if any(c["span"] is None for c in content["cues"]):
        issue("U", "AMBIGUOUS_SPAN", "无法唯一绑定原文位置")
    present = defaultdict(set)
    used = set()
    previous = 0
    for op in plan["operations"]:
        c = by_id.get(op.get("cue"))
        if not c or op.get("action") != "fusion.caption" or op["start"] < previous:
            issue("H", "UNEXPECTED_CAPTION", "字幕对象未知、重复或顺序错误")
            continue
        line = c["line"]
        candidate = _target(op, rows[line], grouped[line], content["max_gap_ms"], line in disputed)
        if not candidate:
            issue("H", "CAPTION_MISMATCH", "字幕正文、保留段或显示边界与原始证据不符")
            continue
        span, expected = candidate
        previous = op["end"]
        present[line].update(range(*span))
        used.update(c["index"] for c in expected)
    matched = {tid for i in used for tid in by_id[i]["token_ids"]}
    missing = [i for i in by_id if i not in used]
    return present, matched, uncertain, set(), {}, dict(missing_cues=missing)


def _layers_match(op, page, floor):
    """Check the actual row breaks, scale and complete-display interval independently."""
    start, end = page["start"], page["end"]
    layers = op.get("layers", [])
    if not layers or any(
        not start <= layer["start"] < end or layer["size"] < floor for layer in layers
    ):
        return False
    rows = [
        "".join(layer["text"] for layer in group)
        for _, group in groupby(layers, key=lambda layer: layer["y"])
    ]
    stable = max(
        layer["reveal"][-1][0] if layer.get("reveal") else layer["start"] for layer in layers
    )
    return (
        rows == page["display_text"].split("\n")
        and start <= stable < end
        and op.get("evidence_frames") == [stable, end - 1]
        and (
            not page["review"]
            or all(
                not layer.get("reveal")
                and not layer.get("highlight")
                and "active_end" not in layer
                and layer["start"] == start
                for layer in layers
            )
        )
    )


def _page_matches(op, page, source, following, line, tokens):
    """A page ID is local to the plan. Verify its text, original occurrence and exact onsets."""
    start, end = page["start"], page["end"]
    a, b = page["span"]
    ids = page["token_ids"]
    fields = dict(
        id=f"cue-{page['index']}",
        cue=page["index"],
        origin=source["index"],
        segment=source["segment_index"],
        span=[a, b],
        span_ids=[[source["line"], a, b]],
        token_ids=ids,
        start=start,
        end=end,
        review=int(page["review"]),
    )
    if canonical(fields) != canonical({k: op.get(k) for k in fields}):
        return False
    last = source
    eligible = source["token_ids"]
    if source["span"] and b > source["span"][1]:
        # The only admissible join is two adjacent, whole, undisputed cues.
        if not (
            following
            and following["span"]
            and following["anchored"]
            and source["anchored"]
            and not page["review"]
            and following["line"] == source["line"]
            and following["segment_index"] == source["segment_index"]
            and Fraction(source["timeline_end"]) == Fraction(following["timeline_start"])
            and source["span"][1] == following["span"][0]
            and source["token_ids"][-1] + 1 == following["token_ids"][0]
            and [a, b] == [source["span"][0], following["span"][1]]
            and [start, end] == [source["start"], following["end"]]
        ):
            return False
        last = following
        eligible = eligible + last["token_ids"]
    return (
        source["span"]
        and source["span"][0] <= a < b <= last["span"][1]
        and line[a:b] == page["script"] == page["display_text"].replace("\n", "")
        and source["start"] <= start < end <= last["end"]
        and ids
        and start == tokens[ids[0]]["frame"]
        and (end == last["end"] or any(tokens[i]["frame"] == end for i in eligible))
        and ids
        == [tid for tid in eligible if tid in tokens and start <= tokens[tid]["frame"] < end]
        and all(tokens[tid]["segment"] == source["segment_index"] for tid in ids)
    )


def _homophone(change, tokens, page):
    """A V1 correction alone does not establish phonetic equivalence."""
    ids = change.get("token_ids", [])
    if not (
        change.get("corrected_from_script")
        and change["kind"] == "possible_misread"
        and len(ids) == 1
    ):
        return False
    written, heard = _key(change["script"]), _key(change["heard"])
    if (
        len(heard) != 1
        or len(written) != 1
        or not any({written, heard} == set(pair) for pair in ("在再", "做作", "像象", "查察"))
    ):
        return False
    if written in "在再":
        # 再 can change the number of actions. Only accept a clear location in the
        # original, never infer that another transfer, signature, etc. was requested.
        text = page["script"]
        if (
            written == "再"
            or text.count("在") != 1
            or not re.search("在(?:[这那哪][里儿边]|门口|路口|楼[上下]|室[内外])", text)
        ):
            return False
    previous, word, following = (
        tokens.get(i)
        for i in (change.get("previous_token_id"), ids[0], change.get("next_token_id"))
    )
    return (
        all(t and t["reliable"] for t in (previous, word, following))
        and previous["id"] + 1 == word["id"] == following["id"] - 1
        and _key(word["text"]) == heard
        and previous["segment"] == word["segment"] == following["segment"]
        and previous["frame"] < word["frame"] < following["frame"]
    )


def _page_links(content, plan, rows, by_id, issue):
    from davinci_ai_cut.subtitle_style.breaks import minimum
    from davinci_ai_cut.subtitle_style.local import pages

    # Reconstruct from the original evidence even for an OCR subset. Dropping an object
    # cannot change the boundaries, expected copy, ordinals or denominator of the others.
    expected, warnings = pages(content, plan["style"])
    floor = minimum(plan["style"])
    lookup = {p["index"]: p for p in expected}
    require(len(lookup) == len(expected), "分页编号重复")
    tokens = {t["id"]: t for t in content["tokens"]}
    corrections = {w["position"] for w in warnings if w.get("reason") == "script_correction"}
    static = {tid: p for p in expected if p["review"] for tid in p["token_ids"]}
    protected = defaultdict(set)
    fractured = defaultdict(set)
    edges = defaultdict(set)
    for page in expected:
        edges[page["line"]].update(page["span"])
    for warning in warnings:
        if warning.get("reason") == "protected_boundary":
            fractured[warning["line"]].update(range(*warning["span"]))
    for fact in content["facts"]:
        line = fact["line"]
        protected[line].update(range(*fact["context"]))
        a, b = fact["span"]
        # Even a planner that returned both halves cannot certify the whole assertion.
        if not edges[line].isdisjoint(range(a + 1, b)):
            fractured[line].update(range(a, b))
    if fractured:
        issue("U", "PROTECTED_BOUNDARY", "重要词组缺少完整且连续的页面，相关事实待核")
    uncertain = {c["line"] for c in content["cues"] if not c["anchored"]}
    disputed = set()
    for i, change in enumerate(content["differences"]):
        ids = change.get("token_ids", [])
        page = static.get(ids[0]) if len(ids) == 1 and i in corrections else None
        if page and page["line"] == change["line"]:
            # Even a homophone such as 在/再 can alter a payment assertion.
            if protected[page["line"]].isdisjoint(range(*page["span"])) and _homophone(
                change, tokens, page
            ):
                issue("W", "SCRIPT_CORRECTION", "按可靠锚点局部静态显示原文，保留纠正记录")
                continue
        else:
            uncertain.add(change["line"])
        disputed.update(ids)
    if uncertain or disputed:
        issue("U", "SCRIPT_DIFFERENCES", "存在未解释的原稿或口播差异")
    if any(not c["span"] for c in by_id.values()):
        issue("U", "AMBIGUOUS_SPAN", "无法唯一绑定原文位置")

    present = defaultdict(set)
    used, matched = set(), set()
    previous = 0
    for op in plan["operations"]:
        page = lookup.get(op.get("cue"))
        if (
            not page
            or page["index"] in used
            or op.get("action") != "fusion.caption"
            or page["start"] < previous
        ):
            issue("H", "UNEXPECTED_CAPTION", "字幕页未知、重复或顺序错误")
            continue
        cue = by_id[page["origin"]]
        line = cue["line"]
        if not _layers_match(op, page, floor) or not _page_matches(
            op, page, cue, by_id.get(cue["index"] + 1), rows[line]["text"], tokens
        ):
            issue("H", "CAPTION_MISMATCH", "分页字位、文字、锚点或保留段与原始证据不符")
            continue
        used.add(page["index"])
        matched.update(page["token_ids"])
        present[line].update(range(*page["span"]))
        previous = page["end"]
    missing = [
        i
        for i, c in by_id.items()
        if not c["span"] or not present[c["line"]].issuperset(range(*c["span"]))
    ]
    return (
        present,
        matched,
        uncertain,
        disputed,
        fractured,
        dict(missing_cues=missing, missing_pages=[k for k in lookup if k not in used]),
    )


def assess_content(content: dict, plan: dict, issues: list) -> dict:
    """Measure exact plan associations, not native readback, pixels or intelligibility."""

    def issue(severity, code, detail):
        issues.append(dict(severity=severity, code=code, detail=detail))

    if "speech" in content:
        from .retained import assess

        return assess(content, plan, issue)

    rows = {r["line"]: r for r in content["lines"]}
    by_id = {c["index"]: c for c in content["cues"]}
    parents = defaultdict(set)
    for c in content["cues"]:
        for token in c["token_ids"]:
            parents[token].add(c["index"])
    paged = plan.get("schema_version") == "2.9"
    if not paged and any("timeline_time" in t for t in content["tokens"]):
        issue("H", "CAPTION_SCHEMA", "分页任务禁止回退为旧版整行判定")
        plan = plan | {"operations": []}
    links = _page_links if paged else _legacy_links
    present, matched, uncertain, disputed, fractured, missing = links(
        content, plan, rows, by_id, issue
    )
    total = sum(len(r["positions"]) for r in rows.values())
    hit = sum(pos in present[i] for i, r in rows.items() for pos in r["positions"])
    text = _counts(total, hit) | missing
    if not total:
        issue("U", "NO_BODY", "没有可核对的原文字位")
    elif total != hit or any(missing.values()):
        issue("H", "MISSING_TEXT", "字幕未完整覆盖原文位置")

    unpaired, unverified, unmatched = [], [], []
    uncertain_positions = defaultdict(set)
    for token in content["tokens"]:
        tid = token["id"]
        ids = parents[tid]
        if not ids:
            unpaired.append(tid)
            unverified.append(tid)
            continue
        if not token["reliable"] or len(ids) != 1 or tid in disputed:
            if paged:
                # A localized correction does not invalidate an unrelated sentence on
                # the same line. Keep its entire original cue under review, not just a glyph.
                for parent in ids:
                    cue = by_id[parent]
                    if cue["span"]:
                        uncertain_positions[cue["line"]].update(range(*cue["span"]))
                    else:
                        uncertain.add(cue["line"])
            unverified.append(tid)
            continue
        c = by_id[next(iter(ids))]
        if (
            not c["anchored"]
            or token["segment"] != c["segment_index"]
            or not c["start"] <= token["frame"] < c["end"]
        ):
            unverified.append(tid)
            uncertain.add(c["line"])
        elif tid not in matched:
            unmatched.append(tid)
    count = len(content["tokens"])
    audio = _counts(count, count - len(unmatched) - len(unverified), len(unverified)) | dict(
        aligned=count - len(unpaired),
        unpaired=len(unpaired),
        unpaired_ids=unpaired,
        unmatched_ids=unmatched,
        unverified_ids=unverified,
    )
    if not count or unverified:
        issue("U", "UNVERIFIED_AUDIO", "保留口播缺少可核对的唯一发音依据")
    if unmatched:
        issue("H", "MISSING_AUDIO_CAPTIONS", "有已对齐发音锚点未被字幕覆盖")

    missing_facts, pending = [], []
    for i, fact in enumerate(content["facts"]):
        line = fact["line"]
        context = range(*fact["context"])
        if line in fractured and not fractured[line].isdisjoint(context):
            pending.append(i)
        elif not present[line].issuperset(context):
            missing_facts.append(i)
        elif line in uncertain or not uncertain_positions[line].isdisjoint(context):
            pending.append(i)
    n = len(content["facts"])
    facts = _counts(n, n - len(missing_facts) - len(pending), len(pending)) | dict(
        status="applicable" if n else "not_applicable",
        rule="body_clause_v1",
        scanned_lines=len(rows),
        unmatched_ids=missing_facts,
        unverified_ids=pending,
    )
    if missing_facts:
        issue("H", "MISSING_FACT", "受保护事实、限定或上下文未完整显示")
    if pending:
        issue("U", "UNVERIFIED_FACT", "重要事实、否定或限定关系存在未解决的口播差异")
    return dict(T=text, A=audio, F=facts)
