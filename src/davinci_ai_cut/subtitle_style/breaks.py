"""Readability on a fixed reference scale. Width is an estimate, not pixel evidence."""

import re

from .captions import text_width

# Do not divide quantities, words written in Latin script, negation or quotation pairs.
_PROTECTED = re.compile(
    r"[A-Za-z][A-Za-z0-9_]*|"
    r"[+＋负−\-￥¥$]?[零〇一二三四五六七八九十百千万亿两\d]+"
    r"(?:[.．,，:/-]\d+)*(?:多|余)?[千百亿万]*"
    r"(?:人民币|美元|美金|港元|港币|英镑|欧元|日元|韩元|澳元|加元|新台币|[元块%％‰年月日号半]*)"
    r"|(?:不能|禁止|不得|没有|不要|不|没|无|未|别)"
    r"(?:(?:向|给)[\u3400-\u9fff]{1,6}?(?:转账|付款|汇款|借款|支付)|[\u3400-\u9fff]{1,2})"
)
_PUNCT = "，。！？；、：,.!?;:"


def minimum(style):
    return max(0.086, round(0.8 * style["size"], 6))


def protected_positions(text):
    """Offsets inside a word, quantity with unit, or negation and its predicate."""
    return {k for m in _PROTECTED.finditer(text) for k in range(m.start() + 1, m.end())}


def _break_cost(text, pos):
    if pos == len(text):
        return 0
    if text[pos - 1] in _PUNCT or text[pos - 1].isspace():
        return 0
    return 1 if text[pos - 1] in "的了着过和或" else 2


def paginate(text, anchors, style, locks, fps):
    """Fewest fitting pages first. Break pages only at genuine successive token onsets.

    anchors maps a code-point offset to its frame, including the exclusive right edge.
    A line break needs no timing evidence, but respects protected word boundaries.
    """
    fit = style.get("cue_fit") or {}
    spacing = style.get("spacing", 1) if fit else 1
    width = min(0.83, max(0.78, fit.get("max_width", 0.78)))
    floor = minimum(style)
    if style["size"] < floor or not text or any(ord(c) < 32 for c in text):
        return []
    capacity = width / (0.56 * spacing * floor)
    target = min(capacity, fit.get("wrap_em") or width / (0.56 * spacing * style["size"]))
    blocked = protected_positions(text)
    # Never merge through a cut just because the source phrase straddles it.
    # Locks constrain new internal breaks, not mandatory original boundaries.
    blocked.update(k for k in locks if 0 < k < len(text))
    blocked.update(
        k for k in range(1, len(text)) if text[k] in _PUNCT + "）】》”" or text[k - 1] in "（【《“"
    )
    widths = [0]
    for ch in text:
        widths.append(widths[-1] + text_width(ch))

    def rows(a, b):
        length = widths[b] - widths[a]
        if length <= target:
            return text[a:b]
        candidates = []
        for k in range(a + 1, b):
            before, after = widths[k] - widths[a], widths[b] - widths[k]
            if k in blocked or max(before, after) > capacity or not min(before, after):
                continue
            score = (min(before, after) < 1.5, _break_cost(text, k), abs(before - after))
            candidates.append((score, k))
        if candidates:
            k = min(candidates)[1]
            return text[a:k] + "\n" + text[k:b]
        if length <= capacity:
            return text[a:b]
        return None

    # Only inspect a bounded two-row window at each onset. No interpolation.
    best = {len(text): ((0, 0), None)}
    for a in sorted(anchors, reverse=True):
        if a == len(text) or a in blocked:
            continue
        options = []
        for b in range(a + 1, len(text) + 1):
            if widths[b] - widths[a] > 2 * capacity:
                break
            if b not in best or anchors[b] <= anchors[a]:
                continue
            display = rows(a, b)
            if not display:
                continue
            count, penalty = best[b][0]
            penalty += _break_cost(text, b) + 4 * (widths[b] - widths[a] < 2)
            penalty += 5 * (5 * (anchors[b] - anchors[a]) < fps)
            options.append(((count + 1, penalty), (b, display)))
        if options:
            best[a] = min(options)
    if 0 not in best:
        return []
    result = []
    a = 0
    while a < len(text):
        b, display = best[a][1]
        result.append((a, b, display))
        a = b
    return result
