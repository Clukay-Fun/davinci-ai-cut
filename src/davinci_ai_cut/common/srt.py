"""SRT 读写，内部时间均为精确秒，最终输出时取最近的毫秒。"""

import re
from dataclasses import dataclass
from fractions import Fraction
from math import floor

from .errors import InputMediaError


@dataclass(frozen=True)
class Cue:
    index: int
    start: Fraction
    end: Fraction
    text: str


def _timestamp(value: str, line: int) -> Fraction:
    match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)[,.](\d{1,3})", value)
    if not match:
        raise InputMediaError(f"SRT 第 {line} 行时间格式错误：{value}")
    h, m, s, ms = match.groups()
    return Fraction(int(h) * 3600 + int(m) * 60 + int(s)) + Fraction(int(ms.ljust(3, "0")), 1000)


def parse_srt(text: str) -> list[Cue]:
    lines = text.removeprefix("\ufeff").splitlines()
    cues = []
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        index = len(cues) + 1
        if lines[i].strip().isdecimal():
            index = int(lines[i])
            i += 1
        match = re.fullmatch(
            r"\s*(\S+?)\s*-->\s*(\S+)(?:\s+.*)?", lines[i] if i < len(lines) else ""
        )
        if not match:
            raise InputMediaError(f"SRT 第 {i + 1} 行应为时间轴")
        start, end = (_timestamp(part, i + 1) for part in match.groups())
        i += 1
        body = []
        while i < len(lines) and lines[i].strip():
            if "-->" in lines[i]:
                raise InputMediaError(f"SRT 第 {i + 1} 行前缺少空行")
            body.append(lines[i])
            i += 1
        if end <= start or not body:
            raise InputMediaError(f"SRT 第 {index} 条时长无效或正文为空")
        cues.append(Cue(index, start, end, "\n".join(body)))
    if not cues:
        raise InputMediaError("SRT 为空")
    return cues


def format_timestamp(time: Fraction) -> str:
    if time < 0:
        raise InputMediaError("字幕时间不能为负")
    seconds, ms = divmod(floor(time * 1000 + Fraction(1, 2)), 1000)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_srt(cues: list[Cue]) -> str:
    return "\n".join(
        f"{i}\n{format_timestamp(c.start)} --> {format_timestamp(c.end)}\n{c.text}\n"
        for i, c in enumerate(cues, 1)
    )
