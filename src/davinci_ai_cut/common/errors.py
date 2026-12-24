"""
描述: 项目统一异常定义模块。
主要功能:
    - 区分输入素材错误、外部工具错误与输出路径冲突错误。
"""

# region 异常定义


class DavinciAiCutError(Exception):
    """
    项目基础异常类。

    参数:
        - message: 面向命令行用户的中文错误说明。

    功能:
        - 作为所有业务异常的统一父类，供 CLI 捕获并以非零状态退出。
    """


class InputMediaError(DavinciAiCutError):
    """
    输入素材或参数错误异常。

    功能:
        - 用于文件不存在、路径为目录、无有效视频流、非法参数阈值等场景。
    """


class ExternalToolError(DavinciAiCutError):
    """
    外部命令行工具调用失败异常。

    功能:
        - 用于 ffprobe 缺失、超时、返回非零状态码或输出非法 JSON 等场景。
    """


class OutputConflictError(DavinciAiCutError):
    """
    输出文件冲突异常。

    功能:
        - 防止覆盖输入素材或未经确认覆盖已有输出文件。
    """


# endregion
