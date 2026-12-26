"""灰度缩略图的清晰度、前后帧动作量与近似重复筛选。"""

from dataclasses import dataclass
from fractions import Fraction
from math import sqrt
from statistics import median

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.common.time_math import format_fraction


@dataclass(frozen=True)
class Candidate:
    frame: int
    time: Fraction
    pixels: bytes
    sharpness: float
    motion: float | None
    grid: tuple[float, ...]


@dataclass(frozen=True)
class Ranking:
    selected: list[Candidate]
    threshold: float
    quality: dict[int, float]
    comparisons: dict[int, list[dict]]
    discarded: list[dict]


def _grid(pixels: bytes, width: int, height: int) -> tuple[float, ...]:
    """按块取平均，长边约 32 格，弱化压缩噪声和细小纹理。"""
    step = max(1, round(max(width, height) / 32))
    values = []
    for top in range(0, height, step):
        bottom = min(height, top + step)
        for left in range(0, width, step):
            right = min(width, left + step)
            total = sum(
                sum(pixels[y * width + left : y * width + right]) for y in range(top, bottom)
            )
            values.append(total / ((bottom - top) * (right - left)))
    return tuple(values)


def visual_similarity(a: Candidate, b: Candidate) -> float:
    """1 减归一化网格均方根差。只补偿约 5% 灰阶内的全局亮度漂移。"""
    changes = [x - y for x, y in zip(a.grid, b.grid, strict=True)]
    bias = max(-12, min(12, sum(changes) / len(changes)))
    return 1 - sqrt(sum((d - bias) ** 2 for d in changes) / len(changes)) / 255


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
    return Candidate(frame, time, pixels, sharpness, motion, _grid(pixels, width, height))


def rank(
    candidates: list[Candidate],
    count: int,
    min_gap: Fraction,
    max_difference: float,
    similarity_threshold: float = 0.97,
) -> Ranking:
    """保留清晰稳定的首选，之后只在质量接近的帧间比较与已选集合的最小差异。"""
    typical = median(c.sharpness for c in candidates)
    threshold = 0.6 * typical
    clear = [c for c in candidates if c.sharpness > 0 and c.sharpness >= threshold]
    # 如果整片都缺乏细节，保留一个真实样本，并明确标注 low_detail。
    pool = clear or candidates
    first = min(
        pool,
        key=lambda c: (
            c.motion if c.motion is not None else float("inf"),
            -c.sharpness,
            c.frame,
        ),
    )
    # 清晰度达到中位数后不再额外奖励高频噪声。
    quality = {
        c.frame: min(1, c.sharpness / (typical or 1)) / (1 + (c.motion or 0)) for c in candidates
    }
    selected = [first]
    comparisons = {c.frame: [] for c in candidates}
    discarded = []
    remaining = [c for c in candidates if c is not first]
    while remaining:
        latest = selected[-1]
        eligible = []
        for c in remaining:
            details = {"frame_index": c.frame, "time": format_fraction(c.time)}
            if not c.sharpness or c.sharpness < threshold:
                discarded.append({**details, "reason": "low_detail", "sharpness": c.sharpness})
                continue
            similarity = visual_similarity(c, latest)
            mad = difference(c.pixels, latest.pixels)
            pair = {"against_rank": len(selected), "similarity": similarity, "gray_difference": mad}
            if abs(c.time - latest.time) < min_gap:
                reason = "time_gap"
            elif mad <= max_difference:
                reason = "gray_duplicate"
            elif similarity >= similarity_threshold:
                reason = "visual_duplicate"
            elif len(selected) == count:
                reason = "count_limit"
            else:
                comparisons[c.frame].append(pair)
                eligible.append(c)
                continue
            discarded.append({**details, "reason": reason, **pair})
        if not eligible:
            break
        floor = 0.9 * max(quality[c.frame] for c in eligible)
        chosen = min(
            (c for c in eligible if quality[c.frame] >= floor),
            key=lambda c: (
                max(p["similarity"] for p in comparisons[c.frame]),
                -quality[c.frame],
                c.frame,
            ),
        )
        selected.append(chosen)
        remaining = [c for c in eligible if c is not chosen]
    return Ranking(selected, threshold, quality, comparisons, discarded)
