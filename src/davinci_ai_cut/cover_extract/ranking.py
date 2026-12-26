"""灰度缩略图的清晰度、前后帧动作量与近似重复筛选。"""

from dataclasses import dataclass
from fractions import Fraction
from statistics import median

from davinci_ai_cut.common.errors import InputMediaError


@dataclass(frozen=True)
class Candidate:
    frame: int
    time: Fraction
    pixels: bytes
    sharpness: float
    motion: float | None


def difference(left: bytes, right: bytes) -> float:
    if not left or len(left) != len(right):
        raise InputMediaError("候选灰度图的尺寸不匹配。")
    return sum(abs(x - y) for x, y in zip(left, right, strict=True)) / len(left)


def score(
    frame: int, time: Fraction, pixels: bytes, width: int, height: int, neighbors: list[bytes]
) -> Candidate:
    """计算内部像素四邻域拉普拉斯方差，以及与相邻帧的平均绝对灰度差。"""
    if min(width, height) < 3 or len(pixels) != width * height:
        raise InputMediaError("候选灰度图的尺寸无效。")
    total = squares = 0
    for y in range(1, height - 1):
        for i in range(y * width + 1, (y + 1) * width - 1):
            lap = (
                4 * pixels[i]
                - pixels[i - 1]
                - pixels[i + 1]
                - pixels[i - width]
                - pixels[i + width]
            )
            total += lap
            squares += lap * lap
    n = (width - 2) * (height - 2)
    sharpness = squares / n - (total / n) ** 2
    motion = (
        sum(difference(pixels, other) for other in neighbors) / len(neighbors)
        if neighbors
        else None
    )
    return Candidate(frame, time, pixels, sharpness, motion)


def rank(
    candidates: list[Candidate], count: int, min_gap: Fraction, max_difference: float
) -> tuple[list[Candidate], float]:
    """沿用日常封面的相对模糊门槛，优先在清晰候选中选择动作量小的帧。"""
    threshold = 0.6 * median(c.sharpness for c in candidates)
    ordered = sorted(
        candidates,
        key=lambda c: (
            c.sharpness == 0 or c.sharpness < threshold,
            c.motion if c.motion is not None else float("inf"),
            -c.sharpness,
            c.frame,
        ),
    )
    selected: list[Candidate] = []
    for candidate in ordered:
        if any(
            abs(candidate.time - other.time) < min_gap
            or difference(candidate.pixels, other.pixels) <= max_difference
            for other in selected
        ):
            continue
        selected.append(candidate)
        if len(selected) == count:
            break
    return selected, threshold
