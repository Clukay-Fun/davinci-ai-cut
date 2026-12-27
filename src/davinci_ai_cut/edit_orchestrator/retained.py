"""Retained speech inventory. Reference matches can annotate, never select, the tokens."""

import re
from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from itertools import pairwise

from davinci_ai_cut.common.time_math import nearest_frame

from .baseline import require
from .coverage import _FACT, _counts, _homophone, _key, _layers_match
from .locked_title import ROLE, conflicts

SOURCE = "retained_speech.1"


def _runs(words, tm, regions, gap):
    """Bound readings by genuine onsets, nearby RMS tails and the current kept segment."""
    runs, unknown = [], []
    gap = Fraction(gap, 1000)
    offset = 0
    for i, word in enumerate(words):
        if not word["reliable"] or not _key(word["text"]) or not word["text"].isprintable():
            unknown.append(dict(reason="unusable_token", token_ids=[word["id"]]))
            offset = i + 1
            continue
        t = Fraction(word["timeline_time"])
        segment = tm.kept_segments[word["segment"]]
        following = words[i + 1] if i + 1 < len(words) else None
        same = following and following["segment"] == word["segment"]
        if same and following["reliable"]:
            next_time = Fraction(following["timeline_time"])
            require(t <= next_time, "保留口播起点逆序")
            if next_time - t <= gap and _key(following["text"]) and following["text"].isprintable():
                continue
        # Never infer an end from total video length or stretch across a long pause.
        ends = [(b, "rms_tail") for a, b in regions if a <= t < b <= t + gap]
        if same and not following["reliable"]:
            # A fallback is not an end anchor. Reject a tail that could run
            # through it into the next trustworthy word.
            ends = [e for e in ends if e[0] <= Fraction(following["timeline_time"])]
        if same and following["reliable"] and t < next_time <= t + gap:
            ends.append((next_time, "next_onset"))
        if not ends:
            invalid = i
            while invalid > offset and words[invalid - 1]["frame"] == word["frame"]:
                invalid -= 1
            unknown.append(
                dict(reason="missing_tail", token_ids=[w["id"] for w in words[invalid : i + 1]])
            )
            end, method, stop = t, "next_onset", invalid
        else:
            (end, method), stop = min(ends), i + 1
        if end > segment.timeline_end:
            end, method = segment.timeline_end, method + "+segment_cap"
        frame = min(int(segment.timeline_end * tm.fps), nearest_frame(end, tm.fps))
        group = words[offset:stop]
        if group:
            ids = [w["id"] for w in group]
            if frame <= group[-1]["frame"]:
                unknown.append(dict(reason="no_display_frame", token_ids=ids))
            else:
                runs.append(
                    dict(
                        index=len(runs) + 1,
                        segment=word["segment"],
                        token_ids=ids,
                        end=frame,
                        timeline_end=str(end),
                        method=method,
                    )
                )
        offset = i + 1
    # Detect acoustic intervals without a word even when another part of that
    # same RMS window contains well aligned speech.
    times = sorted(Fraction(w["timeline_time"]) for w in words if w["reliable"])
    for a, b in regions:
        within = times[bisect_left(times, a) : bisect_left(times, b)]
        for start, end in pairwise([a, *within, b]):
            if not within or end - start > gap:
                unknown.append(dict(reason="unanchored_audio", start=str(start), end=str(end)))
    return runs, unknown


def _reference(content, lookup):
    """Map only proven, ordered matches back to manuscript positions for diagnostics."""
    paired = set()
    associations = []
    boundaries = set()
    numeric = {e["token_ids"][0]: e for e in content["equivalents"] if e["token_ids"]}
    substitutions = {i for d in content["differences"] for i in d["token_ids"]}
    for cue in content["cues"]:
        ids = cue["token_ids"]
        if not cue["span"] or not cue["anchored"] or not ids:
            continue
        paired.update(ids)
        if re.search(r"[，。！？；、,.!?;]$", cue["script"]):
            boundaries.add(ids[-1])
        # A spelling substitution does not prove that the original glyph was spoken.
        at = 0
        positions = [j for j, ch in enumerate(cue["script"], cue["span"][0]) for _ in _key(ch)]
        while at < len(ids):
            k = ids[at]
            group = numeric.get(k)
            used = group["token_ids"] if group else [k]
            size = len(_key(group["script"] if group else lookup[k]["text"]))
            if substitutions.isdisjoint(used):
                associations.append(
                    dict(line=cue["line"], positions=positions[:size], token_ids=used)
                )
            positions = positions[size:]
            at += len(used)
    return paired, associations, boundaries


def _supported_spelling(d, lookup):
    """A reference-only guess is insufficient. Require a local anchor on both sides.

    A homophone may be a spelling variant. For particles or tone variants also
    require another occurrence of that two-character collocation in this take.
    Neither type of evidence resolves a factual claim or permits automatic release.
    """
    if not d.get("corrected_from_script") or len(d["token_ids"]) != 1:
        return False
    k = d["token_ids"][0]
    original, heard = d["script"], d["heard"]
    if len(original) != 1 or k - 1 not in lookup or k + 1 not in lookup:
        return False
    first, current, last = [lookup[i] for i in (k - 1, k, k + 1)]
    if not (
        first["reliable"]
        and current["reliable"]
        and last["reliable"]
        and first["segment"] == current["segment"] == last["segment"]
        and first["frame"] < current["frame"] < last["frame"]
        and current["text"] == heard
    ):
        return False
    if {original, heard} in ({"式", "是"}, {"制", "治"}, {"事", "式"}, {"计", "记"}):
        return True
    if {original, heard} not in ({"的", "了"}, {"打", "达"}, {"的", "地"}, {"的", "得"}):
        return False
    pairs = {first["text"] + original, original + last["text"]}
    return any(
        x["segment"] == y["segment"] and x["id"] + 1 == y["id"] and x["text"] + y["text"] in pairs
        for x, y in pairwise(lookup.values())
    )


def _differences(content, lookup):
    """Keep substitutions as heard. Only narrow phonetic corrections get a proposed spelling."""
    changes = []
    lines = {r["line"]: r["text"] for r in content["lines"]}
    differences = content["differences"]
    synonyms = {}
    for i, (a, b) in enumerate(pairwise(differences)):
        # V1 may report 不要 → 别 as two separate edits. Both must refer
        # to the same occurrence, not simply two negatives elsewhere.
        if (
            a["line"] == b["line"]
            and "不要" in lines.get(a["line"], "")
            and (a["script"], a["heard"], b["script"], b["heard"]) == ("不", "", "要", "别")
            and b["token_ids"] == [a.get("next_token_id")]
            and a.get("next_token_id") in lookup
        ):
            synonyms[i] = synonyms[i + 1] = b["token_ids"]
    for i, d in enumerate(differences):
        ids = [k for k in d["token_ids"] if k in lookup]
        old, heard = d["script"], d["heard"]
        before = d.get("previous_token_id")
        if i in synonyms:
            status, ids = "same_negative", synonyms[i]
        elif not ids and d["token_ids"]:
            status = "removed"
        elif not ids:
            status = "script_only"
            # A missing qualifier can reverse the meaning of otherwise matched words.
            line = lines.get(d["line"], "")
            # Whole omitted sentences do not imply a missing qualifier in
            # what was actually spoken. Ambiguous partial omissions still block.
            occurrence = line.find(old)
            whole = (
                occurrence >= 0
                and line.count(old) == 1
                and (
                    not line[:occurrence].strip() or line[:occurrence].strip()[-1] in "。！？；!?;"
                )
                and (
                    not line[occurrence + len(old) :].strip()
                    or old.rstrip().endswith(tuple("。！？；!?;"))
                )
            )
            if not whole and (_FACT.search(old) or ROLE.search(old)):
                status = "check_qualifier"
        elif not old:
            status = "repeated" if d["kind"] == "repetition" else "speech_only"
        elif (old, heard) in {("别", "要"), ("别", "不要"), ("不要", "别")} and (
            heard != "要"
            or (
                before in lookup
                and lookup[before]["text"] == "不"
                and before + 1 == ids[0]
                and lookup[before]["segment"] == lookup[ids[0]]["segment"]
            )
        ):
            status = "same_negative"
            if heard == "要":
                ids = [before, *ids]
        elif _FACT.search(old + heard) or ROLE.search(old + heard):
            status = "check_fact"
        elif _supported_spelling(d, lookup) or _homophone(
            d,
            lookup,
            dict(script=lines.get(d["line"], "")),
        ):
            status = "phonetic_candidate"
        else:
            status = "changed_reading"
        changes.append(dict(difference=i, status=status, token_ids=ids))
    return changes


def freeze(content, tm, windows):
    words = content["tokens"]
    lookup = {w["id"]: w for w in words}
    # RMS windows can touch on the edited timeline despite a source deletion.
    # Never let one side supply the other's anchor or acoustic tail.
    cuts = [s.timeline_start for s in tm.kept_segments[1:]]
    regions = []
    for start, stop in windows:
        a, b = Fraction(start), Fraction(stop)
        regions.extend(pairwise([a, *(cut for cut in cuts if a < cut < b), b]))
    runs, unknown = _runs(words, tm, regions, content["max_gap_ms"])
    paired, links, boundaries = _reference(content, lookup)
    changes = _differences(content, lookup)
    changed = defaultdict(list)
    for item in changes:
        for k in item["token_ids"]:
            changed[k].append(item["status"])
    facts = []
    conflicts_found = set()
    body = "\n".join(r["text"] for r in content["lines"])
    for run in runs:
        ids = run["token_ids"]
        text = "".join(lookup[k]["text"] for k in ids)
        owners = [k for k in ids for _ in lookup[k]["text"]]
        for regex in (_FACT, ROLE):
            for m in regex.finditer(text):
                facts.append(
                    dict(
                        kind=m.lastgroup or "actor",
                        token_ids=list(dict.fromkeys(owners[m.start() : m.end()])),
                        run=run["index"],
                        verification="listen_required",
                    )
                )
        # Compare within a continuous take. Never concatenate deleted intervals.
        for code in conflicts(text, body):
            conflicts_found.add(code.replace("TITLE_", "SPEECH_", 1))
    # A negative qualifier may end at a hard cut. Link for review only, never
    # manufacture a continuous display interval or copy the prefix twice.
    continuations = []
    for left, right in pairwise(runs):
        left_ids = left["token_ids"]
        raw = "".join(lookup[k]["text"] for k in left_ids)
        m = re.search(r"(?:不要|不能|不可|不得|不应|禁止|别|不|未|无|没)$", raw)
        if m:
            count = 0
            for k in reversed(left_ids):
                count += len(lookup[k]["text"])
                if count >= len(m[0]):
                    break
            continuations.append(dict(prefix_start=k, left=left["index"], right=right["index"]))
    pending = {i for f in facts for i in f["token_ids"]}
    for w in words:
        k = w["id"]
        w.update(
            source="asr",
            reference_match=k in paired,
            changes=changed[k],
            confidence="reference_supported"
            if k in paired and not changed[k] and w["reliable"]
            else "asr_candidate",
            listen_required=not w["reliable"]
            or k in pending
            or k not in paired
            or bool(changed[k]),
        )
    return dict(
        schema=SOURCE,
        runs=runs,
        continuations=continuations,
        unknown=unknown,
        facts=facts,
        conflicts=sorted(conflicts_found),
        differences=changes,
        reference_links=links,
        break_after=sorted(boundaries),
    )


def assess(content, plan, issue):
    from davinci_ai_cut.subtitle_style.breaks import minimum
    from davinci_ai_cut.subtitle_style.local import pages

    speech = content["speech"]
    from .repair_plan import reflow

    expected, _ = pages(content, plan["style"])
    expected = reflow(
        content, expected, plan.get("intent", {}).get("assembly", {}).get("reflow", [])
    )
    lookup = {c["index"]: c for c in expected}
    words = {w["id"]: w for w in content["tokens"]}
    seen = set()
    floor = minimum(plan["style"])
    if (
        plan.get("schema_version") != "2.9"
        or plan.get("intent", {}).get("protocol", {}).get("caption_source") != SOURCE
    ):
        issue("H", "CAPTION_SCHEMA", "口播清单与计划来源不符")
    previous = 0
    for op in plan["operations"]:
        page = lookup.get(op.get("cue"))
        if not page:
            issue("H", "CAPTION_IDENTITY", "发现未知口播页")
            continue
        ids = page["token_ids"]
        fields = dict(
            id=f"cue-{page['index']}",
            origin=page["origin"],
            segment=page["segment_index"],
            token_ids=ids,
            start=page["start"],
            end=page["end"],
            span=page["span"],
            span_ids=[[page["line"], *page["span"]]],
            review=int(page["review"]),
        )
        if (
            not all(op.get(k) == v for k, v in fields.items())
            or not _layers_match(op, page, floor)
            or not seen.isdisjoint(ids)
            or op["start"] < previous
            or not all(
                words[k]["reliable"]
                and words[k]["segment"] == op["segment"]
                and op["start"] <= words[k]["frame"] < op["end"]
                for k in ids
            )
        ):
            issue("H", "CAPTION_IDENTITY", "口播页文本、版式、时间或出现位置不符")
            continue
        seen.update(ids)
        previous = op["end"]
    missing = sorted(words.keys() - seen)
    pending = sorted(k for k in seen if words[k]["listen_required"])
    if missing:
        issue("H", "MISSING_AUDIO_CAPTIONS", "保留口播未逐次关联完整字幕")
    if pending or not words:
        issue("U", "UNVERIFIED_AUDIO", "存在仅有转录证据或待核的保留口播")
    if speech["continuations"]:
        issue("U", "QUALIFIER_CONTINUATION", "否定限定跨保留段或长停顿，须结合原声连续复核")
    if speech["unknown"]:
        issue("U", "UNKNOWN_SPEECH", "口播时间或有声区证据不足")
    for code in speech["conflicts"]:
        issue("U", code, "疑似事实冲突，需复听原声")
    if any(d["status"] in ("check_qualifier", "check_fact") for d in speech["differences"]):
        issue("U", "SPEECH_FACT_DIFFERENCE", "事实或限定语存在差异，需复听原声")
    unpaired = [k for k, w in words.items() if not w["reference_match"]]
    audio = _counts(len(words), len(seen) - len(pending), len(pending)) | dict(
        associated=len(seen),
        unpaired=len(unpaired),
        unpaired_ids=unpaired,
        unmatched_ids=missing,
        unverified_ids=pending,
        unknown_intervals=len(speech["unknown"]),
    )
    linked = {
        (r["line"], pos)
        for r in speech["reference_links"]
        if seen.issuperset(r["token_ids"])
        for pos in r["positions"]
    }
    total = sum(len(r["positions"]) for r in content["lines"])
    text = _counts(total, len(linked)) | dict(diagnostic_only=True)
    n = len(speech["facts"])
    absent = [i for i, f in enumerate(speech["facts"]) if not seen.issuperset(f["token_ids"])]
    if absent:
        issue("H", "MISSING_FACT", "受保护口播事实缺少字幕")
    if n > len(absent):
        issue("U", "UNVERIFIED_FACT", "实际语音中的事实需要独立听审，稿件匹配不代替听审")
    facts = _counts(n, 0, n - len(absent)) | dict(
        rule="retained_facts_v1", unmatched_ids=absent, reference_total=len(content["facts"])
    )
    return dict(T=text, A=audio, F=facts)
