"""
描述: 基于 Fraction 的精确有理数与时间换算工具模块。
主要功能:
    - 解析分数字符串（如 "30000/1001"）和十进制秒数字符串为精确 Fraction。
    - 提供分数序列化和相对偏差计算，避免帧率与时间戳四舍五入失真。
"""

from __future__ import annotations

from fractions import Fraction

# region 常量与标准帧率

# 面向 DaVinci Resolve 免费版常用时间线标准帧率集合（精确分数表示）
STANDARD_FRAME_RATES: tuple[Fraction, ...] = (
    Fraction(24000, 1001),
    Fraction(24, 1),
    Fraction(25, 1),
    Fraction(30000, 1001),
    Fraction(30, 1),
    Fraction(50, 1),
    Fraction(60000, 1001),
    Fraction(60, 1),
)

# endregion

# region 有理数解析与格式化


def parse_rational(raw: str | int | float | None) -> Fraction | None:
    """
    将原始数值或字符串解析为精确有理数 Fraction。

    参数:
        - raw: 形如 "30000/1001"、"29.97"、"1/30000" 的字符串，或数值类型；允许 None。

    功能:
        - 忽略空字符串、"N/A"、"0/0" 及无法解析的文本，返回 None。
        - 对分数形式直接构造 Fraction(numerator, denominator)，避免浮点精度损失。
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return Fraction(raw, 1)
    if isinstance(raw, float):
        return Fraction(str(raw))

    text = raw.strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        if "/" in text:
            parts = text.split("/")
            if len(parts) != 2:
                return None
            num = int(parts[0].strip())
            den = int(parts[1].strip())
            if den == 0:
                return None
            return Fraction(num, den)
        return Fraction(text)
    except (ValueError, ZeroDivisionError):
        return None


def parse_positive_rational(raw: str | int | float | None) -> Fraction | None:
    """
    解析严格大于零的有理数。

    参数:
        - raw: 原始字符串或数值。

    功能:
        - 复用 parse_rational，并过滤零值与负值。
    """
    value = parse_rational(raw)
    if value is None or value <= 0:
        return None
    return value


def format_fraction(value: Fraction) -> str:
    """
    将 Fraction 格式化为标准 "分子/分母" 字符串。

    参数:
        - value: 需要序列化的精确有理数。

    功能:
        - 始终输出约分后的 "numerator/denominator" 形式（整数也输出如 "25/1"），
          确保下游模块解析一致。
    """
    return f"{value.numerator}/{value.denominator}"


def nearest_frame(seconds: Fraction, fps: Fraction) -> int:
    """相对时间线起点的最近帧，半帧向上取整，仅供导入定位。"""
    return (seconds * fps + Fraction(1, 2)) // 1


def relative_deviation(value: Fraction, reference: Fraction) -> Fraction:
    """
    计算 value 相对正基准值 reference 的相对偏差。

    参数:
        - value: 待比较数值。
        - reference: 严格大于零的基准值。

    功能:
        - 返回 |value - reference| / reference 的精确 Fraction 值。
    """
    if reference <= 0:
        raise ValueError("基准值 reference 必须大于 0。")
    return abs(value - reference) / reference


def match_standard_frame_rate(
    candidate: Fraction,
    *,
    standards: tuple[Fraction, ...] = STANDARD_FRAME_RATES,
    tolerance: Fraction = Fraction(5, 1000),
) -> Fraction | None:
    """
    将候选帧率匹配到最近的标准时间线帧率。

    参数:
        - candidate: 由主导帧间隔计算得到的候选帧率（fps，严格大于 0）。
        - standards: 标准帧率分数元组，默认使用 DaVinci Resolve 免费版常用 8 档。
        - tolerance: 允许的最大相对偏差（精确 Fraction），默认 5/1000（0.5%）。

    功能:
        - 仅在候选帧率与最近标准帧率的相对偏差不超过 tolerance 时返回该标准帧率；
          否则返回 None（表示无法归类到标准帧率）。
    """
    if candidate <= 0:
        return None
    if tolerance < 0:
        raise ValueError("容差 tolerance 不能为负数。")
    if not standards:
        return None

    best_rate: Fraction | None = None
    best_dev: Fraction | None = None
    for rate in standards:
        if rate <= 0:
            continue
        dev = relative_deviation(candidate, rate)
        if best_dev is None or dev < best_dev:
            best_dev = dev
            best_rate = rate

    if best_rate is None or best_dev is None or best_dev > tolerance:
        return None
    return best_rate


# endregion
