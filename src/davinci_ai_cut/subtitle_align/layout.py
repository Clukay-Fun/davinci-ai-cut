"""只在同一条已对齐的口播内排版。宽度以全角字估算，不代表字体像素。"""

from collections.abc import Iterator
from fractions import Fraction
from itertools import accumulate
from unicodedata import category, east_asian_width

from davinci_ai_cut.common.errors import InputMediaError

from .evidence import Point
from .text import Step


def line_limit(source: dict, requested: int | None) -> int:
    if requested is not None:
        if type(requested) is not int or requested < 0:
            raise InputMediaError("--max-line-width 必须为非负整数，0 表示保持原分行。")
        return requested
    w, h = source.get("display_width"), source.get("display_height")
    return 9 if type(w) is int and type(h) is int and 0 < w < h else 0


def width(text: str) -> float:
    result = 0.0
    for char in text:
        if category(char) in {"Mn", "Me", "Cf"}:
            continue
        if east_asian_width(char) in "WF" or char in "MWmw":
            result += 1
        elif char.isascii() and (char.isdigit() or char.isupper()):
            result += 0.75
        else:
            result += 0.5
    return result


def _boundary(left: Step, right: Step, points: list[Point]) -> float | None:
    """不拆拉丁单词及金额。倾向标点、词组边界和较大的原生起点间隔。"""
    a, b = left.unit.text, right.unit.text
    if a.rstrip()[-1] in "（【《「『“‘(":
        return None
    if a[-1].isascii() and a[-1].isalnum() and b[0].isascii() and b[0].isalnum():
        return None
    if a.endswith(("'", "’", "-")) and b[0].isascii() and b[0].isalpha():
        return None
    gap = points[right.lo].time - points[left.hi - 1].time
    score = min(float(gap), 0.6) * 10
    if a.rstrip()[-1] in "。！？；，、：,.!?:;":
        score += 8
    elif a[-1].isspace() or right.unit.number:
        score += 2
    elif a[-1] in "和与或把被在向往也" or b[0] in "的了着过呢吗":
        score -= 3
    return score


def layout(
    group: list[Step], points: list[Point], limit: int, end: Fraction
) -> Iterator[tuple[list[Step], int | None]]:
    """返回每条字幕的原文单元和可选换行点。共享起点的原文多行保持原样。"""
    if not limit or group[0].unit.line != group[-1].unit.line:
        yield group, None
        return
    widths = list(accumulate((width(s.unit.text) for s in group), initial=0.0))

    def wrap_at(start: int, stop: int, breaks: list[tuple[float, int]]) -> int | None:
        middle = (widths[start] + widths[stop]) / 2
        options = [
            (score - abs(widths[i] - middle), i - start)
            for score, i in breaks
            if i < stop and widths[stop] - widths[i] <= limit
        ]
        return max(options)[1] if options else None

    start = 0
    while widths[-1] - widths[start] > limit:
        breaks, splits = [], []
        for i in range(start + 1, len(group)):
            left = widths[i] - widths[start]
            if left > limit and splits:
                break
            score = _boundary(group[i - 1], group[i], points)
            if score is None:
                continue
            if left <= limit:
                breaks.append((score, i))
            # 换行不需要时间戳。另起字幕必须有独立起点，且毫秒取整后仍有显示空间。
            onset = points[group[i].lo].time
            if onset > points[group[i - 1].hi - 1].time and min(
                onset - points[group[start].lo].time, end - onset
            ) >= Fraction(2, 1000):
                splits.append((score - abs(limit - left), i))
                if left > limit:
                    break

        if (wrap := wrap_at(start, len(group), breaks)) is not None or not splits:
            yield group[start:], wrap
            return
        stop = max(splits)[1]
        wrap = wrap_at(start, stop, breaks) if widths[stop] - widths[start] > limit else None
        yield group[start:stop], wrap
        start = stop
    yield group[start:], None
