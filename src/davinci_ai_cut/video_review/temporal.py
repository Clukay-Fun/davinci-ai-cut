"""三帧时域混合线索。仅识别移动区域接近前后帧等权叠加的特例。"""

from collections.abc import Iterator
from typing import BinaryIO

from davinci_ai_cut.common import ExternalToolError


def _blend(before: bytes, middle: bytes, after: bytes, width: int) -> dict:
    # 只比较前后帧有足够反差的像素。移动物体应同时存在变亮和变暗的区域。
    brighter = darker = mixed = 0
    patches = {True: set(), False: set()}
    for i, (a, b, c) in enumerate(zip(before, middle, after, strict=True)):
        delta = c - a
        if abs(delta) < 40:
            continue
        if delta > 0:
            brighter += 1
        else:
            darker += 1
        if abs(2 * b - a - c) <= abs(delta) / 4:
            mixed += 1
            patches[delta > 0].add(i)
    moving = brighter + darker
    # 排除无运动、微小噪点、全局淡变以及大幅换景。避免将普通帧差当作双影。
    if (
        moving < max(8, len(middle) * 0.01)
        or moving > len(middle) * 0.40
        or min(brighter, darker) < moving * 0.2
        or mixed < moving * 0.85
    ):
        return {}
    # 两个方向均需出现至少一块 2x2 的连续混合区域，避免缩放动画的细边缘误报。
    for pixels in patches.values():
        if not any(
            i % width and i - 1 in pixels and i - width in pixels and i - width - 1 in pixels
            for i in pixels
        ):
            return {}
    return {
        "changed_pixels": moving,
        "brighter": brighter,
        "darker": darker,
        "midpoint_ratio": mixed / moving,
        "changed_ratio": moving / len(middle),
    }


def blend_samples(raw: BinaryIO, width: int, height: int) -> Iterator[dict | None]:
    """按帧返回混合证据。首尾无邻帧时为 None，无命中时为空字典。"""
    size = width * height
    previous = current = None
    while data := raw.read(size):
        if len(data) != size:
            raise ExternalToolError("成片检查的灰度帧不完整。")
        if current is not None:
            yield _blend(previous, current, data, width) if previous is not None else None
        previous, current = current, data
    if current is not None:
        yield None
