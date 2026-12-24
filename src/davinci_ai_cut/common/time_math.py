"""
描述: 基于 Fraction 的精确有理数与时间换算工具模块。
主要功能:
    - 解析分数字符串（如 "30000/1001"）和十进制秒数字符串为精确 Fraction。
    - 提供分数序列化和相对偏差计算，避免帧率与时间戳四舍五入失真。
"""

from __future__ import annotations

from fractions import Fraction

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


# endregion
