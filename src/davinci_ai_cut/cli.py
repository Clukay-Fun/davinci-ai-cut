"""
描述: davinci-ai-cut 统一命令行入口。
主要功能:
    - 提供子命令路由（当前已实现：probe、transcribe、silence-report）。
    - 统一捕获业务异常与参数解析错误并以退出码 1 向 stderr 输出明确提示，
      确保退出码 2 独占代表“已完成并输出诊断 JSON，但不可用于自动剪辑”。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import NoReturn

from davinci_ai_cut import __version__
from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.silence_report import __main__ as silence_report_cli
from davinci_ai_cut.video_probe import __main__ as video_probe_cli
from davinci_ai_cut.video_transcribe import __main__ as video_transcribe_cli

# region 命令行入口


class _CliArgumentParser(argparse.ArgumentParser):
    """
    统一参数解析错误退出码为 1 的解析器子类。

    功能:
        - 避免 argparse 默认退出码 2 与业务退出码 2（诊断结果不可用于自动剪辑）冲突。
    """

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"错误：参数无效：{message}", file=sys.stderr)
        raise SystemExit(1)


def build_parser() -> argparse.ArgumentParser:
    """
    构建根命令行参数解析器。

    功能:
        - 注册全局版本信息及当前已实现模块的子命令（probe、transcribe、silence-report）。
    """
    parser = _CliArgumentParser(
        prog="davinci-ai-cut",
        description="以用户文案为准的口播粗剪命令行工具（面向 DaVinci Resolve 免费版）。",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=_CliArgumentParser,
    )

    probe_parser = subparsers.add_parser(
        "probe",
        help="探测视频时长、分辨率、旋转、显示宽高、帧率、编码、音频与疑似 VFR 状态。",
        description="探测视频元数据，默认开启数据包级深度 VFR 检测（扫描全部数据包、不解码）。",
    )
    video_probe_cli.configure_parser(probe_parser)
    probe_parser.set_defaults(handler=video_probe_cli.run_probe_command)

    transcribe_parser = subparsers.add_parser(
        "transcribe",
        help="使用本地 SenseVoice INT8 执行离线语音转录与音频 PTS 时间映射审计。",
        description="提取统一 16kHz 单声道音频、检查 PTS 连续性并输出版本化 transcript.json。",
    )
    video_transcribe_cli.configure_parser(transcribe_parser)
    transcribe_parser.set_defaults(handler=video_transcribe_cli.run_transcribe_command)

    silence_parser = subparsers.add_parser(
        "silence-report",
        help="基于声学特征与已审计转录结果生成停顿、换气与安全裁切建议报告。",
        description="结合 16kHz 声学分析与 schema 1.1 transcript.json 输出结构化停顿报告。",
    )
    silence_report_cli.configure_parser(silence_parser)
    silence_parser.set_defaults(handler=silence_report_cli.run_silence_report_command)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """
    CLI 主函数。

    参数:
        - argv: 可选参数序列，默认读取 sys.argv[1:]。

    功能:
        - 分发子命令执行，并在业务异常时输出错误到 stderr 并返回退出码 1。
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except DavinciAiCutError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


# endregion

if __name__ == "__main__":
    raise SystemExit(main())
