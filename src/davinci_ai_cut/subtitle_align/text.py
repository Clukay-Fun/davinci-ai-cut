"""文案保留原字形与分行，仅对匹配键做归一化。"""

import re
import unicodedata
from dataclasses import dataclass

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.srt import parse_srt

_NUMBER = re.compile(
    r"[-−－负]?[0-9０-９]+(?:[,，][0-9０-９]{3})*(?:[.．][0-9０-９]+)?(?:[万亿千百]?元|[万亿%％])?"
    r"|负?[零〇一二两三四五六七八九十百千万亿]+元"
)
_DIGITS = str.maketrans("0123456789", "零一二三四五六七八九")


@dataclass(frozen=True)
class Unit:
    line: int
    text: str
    keys: tuple[str, ...]
    number: bool


@dataclass(frozen=True)
class Step:
    kind: str
    unit: Unit | None
    lo: int
    hi: int  # ASR 归一化字符半开区间；缺读时 lo == hi。


def normalized(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum()
    ).replace("〇", "零")


def _cardinal(digits: str) -> str:
    """支持常见的四位以内数值，年份、前导零等另保留逐位读法。"""
    if len(digits) > 4 or digits.startswith("0"):
        return digits.translate(_DIGITS)
    parts = []
    zero = False
    for i, c in enumerate(digits):
        if c == "0":
            zero = True
            continue
        power = len(digits) - 1 - i
        if zero:
            parts.append("零")
            zero = False
        if not (i == 0 and c == "1" and power == 1):
            parts.append(c.translate(_DIGITS))
        if power:
            parts.append(" 十百千"[power])
    return "".join(parts)


def _number_keys(raw: str) -> tuple[str, ...]:
    number = unicodedata.normalize("NFKC", raw)
    number = number.replace("负", "-")
    if number.lstrip("-−")[0].isalpha():
        return (normalized(raw),)
    negative = number.startswith(("-", "−"))
    digits, _, rest = number.lstrip("-−").replace(",", "").partition(".")
    suffix = number.lstrip("-−0123456789.,")
    whole = digits.removesuffix(suffix)
    fraction = ("点" + rest.removesuffix(suffix).translate(_DIGITS)) if rest else ""
    prefix = ("负" if negative else "") + ("百分之" if suffix == "%" else "")
    ending = fraction + suffix.removesuffix("%")
    forms = [prefix + n + ending for n in (_cardinal(whole), whole.translate(_DIGITS), whole)]
    return tuple(dict.fromkeys(forms))


def script_units(script: str, *, srt: bool = False) -> list[Unit]:
    """SRT 仅取正文，原有时间轴完全不参与匹配。"""
    script = script.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if srt or re.search(r"(?m)^\s*\d+:\d+:\d+[,.]\d+\s*-->", script):
        script = "\n".join(c.text for c in parse_srt(script))
    units = []
    for line_no, line in enumerate(script.splitlines(), 1):
        if not line.strip():
            continue
        spans = []
        for match in re.finditer(f"{_NUMBER.pattern}|.", line):
            raw = match.group()
            if not normalized(raw):
                continue
            numeric = bool(_NUMBER.fullmatch(raw))
            keys = _number_keys(raw) if numeric else (normalized(raw),)
            spans.append((match.start(), keys, numeric))
        if not spans:
            raise InputMediaError(f"文案第 {line_no} 行仅含符号，无法对齐。")
        for i, (start, keys, numeric) in enumerate(spans):
            end = spans[i + 1][0] if i + 1 < len(spans) else len(line)
            units.append(Unit(line_no, line[start if i else 0 : end], keys, numeric))
    if not units:
        raise InputMediaError("文案为空。")
    return units


def _whole_number(heard: str, start: int, end: int) -> bool:
    """不从较长数字中截取恰好与文案相同的片段，例如把十三万元配成三万元。"""
    if start and (heard[start - 1].isnumeric() or heard[start - 1] in "负两"):
        return False
    if start >= 2 and heard[start - 1] == "点" and heard[start - 2].isnumeric():
        return False
    if heard.endswith("百分之", 0, start):
        return False
    if end < len(heard) and heard[end - 1] != "元":
        if heard[end].isnumeric() or heard[end] == "两":
            return False
        if heard[end] == "点" and end + 1 < len(heard) and heard[end + 1].isnumeric():
            return False
    return True


def match_units(units: list[Unit], heard: str) -> list[Step]:
    """编辑距离全局对齐，整组数字必须完整命中，不作单字纠错。

    对应旧版 alignScript 的编辑距离，匹配成本 0、增删 2、替换 3，
    从而优先保留相同字。仅存两行分值与每格一个方向，回溯不去重。
    """
    m = len(heard)
    if len(units) * (m + 1) > 25_000_000:
        raise InputMediaError("文案与转录过长，请按段对齐（最多 2500 万个匹配单元）。")
    previous = list(range(0, 2 * (m + 1), 2))
    trace = []
    for unit in units:
        row = [previous[0] + 2]
        directions = bytearray(m + 1)
        for j in range(1, m + 1):
            score = previous[j] + 2
            if row[-1] + 2 < score:
                score = row[-1] + 2
                directions[j] = 1
            if not unit.number and previous[j - 1] + 3 <= score:
                score = previous[j - 1] + 3
                directions[j] = 2
            for index, key in enumerate(unit.keys):
                start = j - len(key)
                if start >= 0 and previous[start] <= score and heard.endswith(key, 0, j):
                    if unit.number and not _whole_number(heard, start, j):
                        continue
                    score = previous[start]
                    directions[j] = 3 + index
                    break
            row.append(score)
        trace.append(directions)
        previous = row

    result = []
    i, j = len(units), m
    while i or j:
        direction = trace[i - 1][j] if i else 1
        if direction == 1:
            result.append(Step("extra", None, j - 1, j))
            j -= 1
            continue
        unit = units[i - 1]
        size = 0
        if direction >= 3:
            size = len(unit.keys[direction - 3])
            direction = 3
        elif direction == 2:
            size = 1
        kind = {0: "missing", 2: "possible_misread", 3: "match"}[direction]
        result.append(Step(kind, unit, j - size, j))
        i -= 1
        j -= size
    return result[::-1]
