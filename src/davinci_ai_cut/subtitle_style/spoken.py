"""Page retained utterances using only their own token onsets and acoustic bounds."""

import re
from fractions import Fraction
from math import ceil, floor

from davinci_ai_cut.edit_orchestrator.baseline import require

from .breaks import minimum, paginate, protected_positions
from .captions import text_width


def _units(content, run, tokens):
    # Numeric spelling is reusable only for exactly the same complete numeral.
    # No title, manuscript fragment or neighbouring time can supply missing speech.
    aliases = {
        e["heard"]: e["script"]
        for e in content["equivalents"]
        if re.fullmatch(r"[零〇一二两三四五六七八九十百千万亿]+", e["heard"])
        and re.fullmatch(r"\d+[万亿]?", e["script"])
    }
    spelling = {
        d["token_ids"][0]: content["differences"][d["difference"]]["script"]
        for d in content["speech"]["differences"]
        if d["status"] == "phonetic_candidate"
    }
    ids = run["token_ids"]
    raw = "".join(tokens[k]["text"] for k in ids)
    offsets = [0]
    for k in ids:
        offsets.append(offsets[-1] + len(tokens[k]["text"]))
    starts = {p: i for i, p in enumerate(offsets)}
    numbers = {}
    for m in re.finditer(r"[零〇一二两三四五六七八九十百千万亿\d]+", raw):
        if m.start() in starts and m.end() in starts and m[0] in aliases:
            numbers[starts[m.start()]] = (starts[m.end()], aliases[m[0]])
    units = []
    i = 0
    while i < len(ids):
        k = ids[i]
        j, display = numbers.get(i, (i + 1, spelling.get(k, tokens[k]["text"])))
        units.append((ids[i:j], display, tokens[k]["frame"]))
        i = j
    return units


def _split(units, style, fps, preferred, required, end):
    """Avoid both orphan syllables and two full lines when a clause break is available."""
    raw = "".join(u[1] for u in units)
    locks = protected_positions(raw)
    for m in re.finditer(
        r"怎么|为什么|如何|为了|因为|但是|所以|已经|回[来去]|[拿转送带]回[来去]|[一二三四五六七八九十百千万亿零两\d]+(?:年半|个月|多万元)|[转汇还付借贷]款|[转汇]账",
        raw,
    ):
        locks.update(range(m.start() + 1, m.end()))
    positions = [0]
    for _, text, _ in units:
        positions.append(positions[-1] + len(text))
    n = len(units)
    hard = {i for i in range(1, n) if units[i][0][0] in required}
    # Prefer a verified clause boundary to a break inside the next clause.
    hints = [0]
    for ids, text, _ in units:
        hints.append(hints[-1] + int(ids[-1] in preferred or text[-1] in "。？！；，、,.!?呢啊"))
    spacing = style.get("spacing", 1) if style.get("cue_fit") else 1
    max_width = 2 * 0.83 / (0.56 * spacing * minimum(style))
    # Minimise missing units before considering presentation. A single word
    # that cannot fit even at the floor must not suppress its entire take.
    best = {n: ((0, 0), None)}
    next_break = n
    for i in reversed(range(n)):
        a = positions[i]
        if a in locks or (i and units[i - 1][2] == units[i][2]):
            continue
        options = []
        for j in range(i + 1, n + 1):
            if j > i + 1 and j - 1 in hard:
                break
            b = positions[j]
            width = text_width(raw[a:b])
            if width > max_width:
                break
            if j not in best:
                continue
            # Try one self-contained page. No fabricated intra-token boundary.
            stop = units[j][2] if j < n else end
            anchors = {0: units[i][2], b - a: stop}
            rows = paginate(
                raw[a:b], anchors, style, {k - a for k in range(a + 1, b) if k in locks}, fps
            )
            if not rows:
                continue
            natural = j == n or units[j - 1][0][-1] in preferred
            if j < n:
                natural |= raw[b - 1] in "。？！；，、,.!?呢啊元％%"
                natural |= raw.startswith(
                    (
                        "但是",
                        "不过",
                        "那么",
                        "结果",
                        "为了",
                        "如果",
                        "不要",
                        "所以",
                        "然后",
                        "还有",
                        "关键",
                        "一个",
                        "又",
                        "把",
                        "还",
                    ),
                    b,
                )
                natural |= units[j][2] - units[j - 1][2] >= fps * Fraction(7, 20)
            cost = (
                14 + (0 if natural else 25) + 2 * max(0, width - 11) ** 2 + max(0, 5 - width) ** 2
            )
            cost += 13 * (hints[j - 1] - hints[i])
            duration = stop - units[i][2]
            if duration < fps / 2:
                cost += 18
            if j < n and raw.startswith(("就", "却", "才", "还要"), b):
                cost -= 24
            if j < n and raw.endswith(
                ("怎么", "如何", "又", "就", "把", "为了", "让", "给", "通过"), 0, b
            ):
                cost += 26
            if j < n and raw.endswith(("元", "％", "%"), 0, b) and not raw.startswith("的", b):
                cost -= 10
            if j < n and units[j][2] - units[j - 1][2] >= fps * Fraction(12, 25) and natural:
                cost -= 12
            if j < n and raw.startswith(("元", "年", "月", "的", "了", "呢", "吗", "啊", "们"), b):
                cost += 28
            missing, penalty = best[j][0]
            options.append(((missing, cost + penalty), j, rows[0][2]))
        missing, penalty = best[next_break][0]
        options.append(((missing + next_break - i, penalty), next_break, None))
        score, j, display = min(options, key=lambda option: option[0])
        best[i] = score, (j, display)
        next_break = i
    parts = []
    i = 0
    while i < n and i in best:
        j, display = best[i][1]
        parts.append((i, j, display))
        i = j
    return parts


def pages(content, style):
    inventory = content["speech"]
    tokens = {t["id"]: t for t in content["tokens"]}
    fps = Fraction(content["fps"])
    preferred = set(inventory["break_after"])
    required = {pair["prefix_start"] for pair in inventory["continuations"]}
    continued = {pair["right"] for pair in inventory["continuations"]}
    result = []
    notes = list(inventory["unknown"])
    for run in inventory["runs"]:
        units = _units(content, run, tokens)
        parts = _split(units, style, fps, preferred, required, run["end"])
        if not parts:
            notes.append(dict(reason="no_readable_layout", token_ids=run["token_ids"]))
        for a, b, display in parts:
            ids = [k for group, _, _ in units[a:b] for k in group]
            if display is None:
                notes.append(dict(reason="no_readable_layout", token_ids=ids))
                continue
            initial = tokens[ids[0]]
            follow = tokens[units[b][0][0]] if b < len(units) else None
            t0 = Fraction(initial["timeline_time"])
            t1 = Fraction(follow["timeline_time"] if follow else run["timeline_end"])
            start = initial["frame"]
            stop = follow["frame"] if follow else run["end"]
            marks = [frame for _, text, frame in units[a:b] for _ in text]
            require(
                start <= marks[-1] < stop and (not result or result[-1]["end"] <= start),
                "口播分页时间冲突",
            )
            # Pending words stay fully readable. Don't animate an entire short utterance
            # if it would finish revealing just as it disappears.
            review = (not a and run["index"] in continued) or any(
                tokens[k]["changes"] or not tokens[k]["reference_match"] for k in ids
            )
            result.append(
                dict(
                    index=len(result) + 1,
                    origin=run["index"],
                    line=run["index"],
                    span=[ids[0], ids[-1] + 1],
                    segment_index=run["segment"],
                    token_ids=ids,
                    start=start,
                    end=stop,
                    start_ms=ceil(t0 * 1000),
                    end_ms=floor(t1 * 1000),
                    source_start=initial["source_time"],
                    source_end=str(Fraction(initial["source_time"]) + t1 - t0),
                    timeline_start=str(t0),
                    timeline_end=str(t1),
                    display_end_method="next_onset" if follow else run["method"],
                    script=display.replace("\n", ""),
                    display_text=display,
                    heard="".join(tokens[k]["text"] for k in ids),
                    review=review,
                    marks=marks,
                )
            )
    return result, notes
