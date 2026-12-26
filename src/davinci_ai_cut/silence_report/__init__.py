"""
描述: silence_report 模块公共导出入口。
主要功能:
    - 导出配置、数据结构、下游准入校验及分析/写入主入口。
"""

# region 模块导出

from davinci_ai_cut.silence_report.models import (
    SCHEMA_VERSION,
    SilenceReportConfig,
    SilenceReportResult,
    SilenceReportUnusableError,
    SilenceReportUsability,
    require_usable_silence_report,
)
from davinci_ai_cut.silence_report.report import (
    analyze_pcm_samples,
    analyze_silence,
    write_silence_report_output,
)

__all__ = [
    "SCHEMA_VERSION",
    "SilenceReportConfig",
    "SilenceReportResult",
    "SilenceReportUnusableError",
    "SilenceReportUsability",
    "analyze_pcm_samples",
    "analyze_silence",
    "require_usable_silence_report",
    "write_silence_report_output",
]

# endregion
