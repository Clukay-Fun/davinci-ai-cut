"""
描述: common.time_math 精确有理数与时间换算工具测试。
主要功能:
    - 覆盖正常分数/小数解析、无效值过滤、格式化与相对偏差计算。
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from davinci_ai_cut.common.time_math import (
    format_fraction,
    match_standard_frame_rate,
    parse_positive_rational,
    parse_rational,
    relative_deviation,
)

# region 有理数解析测试


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("30000/1001", Fraction(30000, 1001)),
        ("25", Fraction(25, 1)),
        (" 60 / 2 ", Fraction(30, 1)),
        ("0.500000", Fraction(1, 2)),
        (30, Fraction(30, 1)),
        (0.25, Fraction(1, 4)),
        ("0/1", Fraction(0, 1)),
        ("-1/30", Fraction(-1, 30)),
        ("0/0", None),
        ("N/A", None),
        ("", None),
        (None, None),
        (True, None),
        ("1/2/3", None),
        ("not-a-number", None),
    ],
)
def test_parse_rational(raw: str | int | float | bool | None, expected: Fraction | None) -> None:
    """
    验证 parse_rational 对各类合法与非法输入的处理。

    功能:
        - 确认精确构造 Fraction，且无效文本或零分母返回 None。
    """
    assert parse_rational(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("30000/1001", Fraction(30000, 1001)),
        ("1/30000", Fraction(1, 30000)),
        ("0/1", None),
        ("0/0", None),
        ("-25/1", None),
        ("N/A", None),
    ],
)
def test_parse_positive_rational(raw: str, expected: Fraction | None) -> None:
    """
    验证 parse_positive_rational 仅接受严格大于零的有理数。

    功能:
        - 过滤零、负数及无效输入。
    """
    assert parse_positive_rational(raw) == expected


def test_format_fraction() -> None:
    """
    验证 format_fraction 输出约分后的标准分子/分母格式。

    功能:
        - 确认分数与整数均遵循 numerator/denominator 约定。
    """
    assert format_fraction(Fraction(30000, 1001)) == "30000/1001"
    assert format_fraction(Fraction(60, 2)) == "30/1"


def test_relative_deviation() -> None:
    """
    验证 relative_deviation 计算精确相对偏差并在非法基准值时抛错。

    功能:
        - 覆盖正常比较与 reference <= 0 异常分支。
    """
    assert relative_deviation(Fraction(29, 1), Fraction(30, 1)) == Fraction(1, 30)
    assert relative_deviation(Fraction(31, 1), Fraction(30, 1)) == Fraction(1, 30)
    with pytest.raises(ValueError, match="基准值"):
        relative_deviation(Fraction(1, 1), Fraction(0, 1))


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        (Fraction(24000, 1001), Fraction(24000, 1001)),
        (Fraction(24, 1), Fraction(24, 1)),
        (Fraction(25, 1), Fraction(25, 1)),
        (Fraction(30000, 1001), Fraction(30000, 1001)),
        (Fraction(30, 1), Fraction(30, 1)),
        (Fraction(3001, 100), Fraction(30, 1)),
        (Fraction(50, 1), Fraction(50, 1)),
        (Fraction(60000, 1001), Fraction(60000, 1001)),
        (Fraction(60, 1), Fraction(60, 1)),
        (Fraction(15, 1), None),
        (Fraction(0, 1), None),
    ],
)
def test_match_standard_frame_rate(
    candidate: Fraction,
    expected: Fraction | None,
) -> None:
    """
    验证 match_standard_frame_rate 正确区分近邻标准帧率并拒绝非标帧率。

    功能:
        - 确认 30000/1001 与 30/1 精确区分，15/1 与非正值返回 None。
    """
    assert match_standard_frame_rate(candidate) == expected


def test_match_standard_frame_rate_negative_tolerance() -> None:
    """
    验证容差为负数时抛出 ValueError。

    功能:
        - 覆盖非法容差异常路径。
    """
    with pytest.raises(ValueError, match="容差"):
        match_standard_frame_rate(Fraction(30, 1), tolerance=Fraction(-1, 1000))


# endregion
