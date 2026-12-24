"""
描述: common 公共模块导出入口。
主要功能:
    - 统一导出异常类型与有理数时间换算函数。
"""

# region 公共导出

from davinci_ai_cut.common.errors import (
    DavinciAiCutError,
    ExternalToolError,
    InputMediaError,
    OutputConflictError,
)
from davinci_ai_cut.common.time_math import (
    format_fraction,
    parse_positive_rational,
    parse_rational,
    relative_deviation,
)

__all__ = [
    "DavinciAiCutError",
    "ExternalToolError",
    "InputMediaError",
    "OutputConflictError",
    "format_fraction",
    "parse_positive_rational",
    "parse_rational",
    "relative_deviation",
]

# endregion
