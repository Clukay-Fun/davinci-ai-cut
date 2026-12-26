"""
描述: silence_report 模块命令行参数解析与独立执行入口。
主要功能:
    - 提供可被统一 CLI 复用的 silence-report 子命令注册与执行函数。
    - 支持通过 `python -m davinci_ai_cut.silence_report` 独立运行。
    - 统一参数解析错误退出码为 1，退出码 2 独占代表“已输出诊断 JSON 但禁止自动剪辑”。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import NoReturn

from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.silence_report.models import SilenceReportConfig
from davinci_ai_cut.silence_report.report import (
    analyze_silence,
    write_silence_report_output,
)

# region 参数解析与退出码控制

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_UNUSABLE = 2


class SilenceReportArgumentParser(argparse.ArgumentParser):
    """
    统一参数解析错误退出码为 1 的解析器子类。

    功能:
        - 避免 argparse 默认退出码 2 与业务退出码 2 冲突。
    """

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"错误：参数无效：{message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def configure_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """
    为 ArgumentParser 注册 silence_report 参数。

    参数:
        - parser: 子命令或独立入口的参数解析器。

    功能:
        - 暴露已定案 B_balanced 默认值及必要可调阈值参数。
    """
    parser.add_argument("input", help="原始输入视频文件路径")
    parser.add_argument(
        "--transcript",
        required=True,
        help="对应 video_transcribe 输出的 transcript.json（schema 1.1）路径",
    )
    parser.add_argument(
        "--min-pause-ms",
        type=int,
        default=300,
        help="独立停顿最小候选阈值（严格 '>' 判定），单位毫秒（默认：300）",
    )
    parser.add_argument(
        "--window-ms",
        type=int,
        default=10,
        help="声学粗检非重叠窗口长度，单位毫秒（默认：10）",
    )
    parser.add_argument(
        "--keep-head-ms",
        type=int,
        default=80,
        help="内部停顿左侧保留余量，单位毫秒（默认：80）",
    )
    parser.add_argument(
        "--keep-tail-ms",
        type=int,
        default=80,
        help="内部停顿右侧保留余量，单位毫秒（默认：80）",
    )
    parser.add_argument(
        "--edge-keep-ms",
        type=int,
        default=150,
        help="素材首尾停顿靠语音侧保留余量，单位毫秒（默认：150）",
    )
    parser.add_argument(
        "--min-cut-ms",
        type=int,
        default=80,
        help="最小建议裁切时长（'>=' 判定），单位毫秒（默认：80）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="单次 ffmpeg/ffprobe 调用超时秒数（默认：60.0）",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="可选：将 silence_report JSON 写入指定文件（不传则输出到 stdout）",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="配合 --output 使用：允许覆盖已有非输入输出文件（严禁覆盖原视频与 transcript）",
    )
    return parser


def run_silence_report_command(args: argparse.Namespace) -> int:
    """
    执行 silence-report 命令并返回退出码。

    功能:
        - 0：正常生成可用报告（包括没有建议裁切区间的正常报告）。
        - 2：输入契约、身份校验、时间映射或声学可靠性不足，已输出诊断报告且禁止自动剪辑。
    """
    config = SilenceReportConfig(
        min_pause_ms=args.min_pause_ms,
        coarse_window_ms=args.window_ms,
        keep_head_ms=args.keep_head_ms,
        keep_tail_ms=args.keep_tail_ms,
        edge_keep_ms=args.edge_keep_ms,
        min_cut_ms=args.min_cut_ms,
        timeout=args.timeout,
    )
    result = analyze_silence(args.input, args.transcript, config=config)
    if args.output:
        saved = write_silence_report_output(
            result=result,
            output_path=args.output,
            input_video=args.input,
            input_transcript=args.transcript,
            overwrite=args.overwrite,
        )
        print(f"已写入停顿分析报告：{saved}", file=sys.stderr)
    else:
        print(result.to_json())

    if not result.usability.usable_for_auto_cut:
        detail = "；".join(result.usability.reasons) or result.usability.status
        print(
            f"警告：停顿分析已完成并输出诊断 JSON，但禁止用于自动剪辑"
            f"（status={result.usability.status}）：{detail}",
            file=sys.stderr,
        )
        return EXIT_UNUSABLE
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """
    silence_report 独立命令行入口函数。

    功能:
        - 退出码约定：0 正常完成、1 参数/文件/依赖/执行错误、2 诊断不可用于自动剪辑。
    """
    parser = SilenceReportArgumentParser(
        prog="python -m davinci_ai_cut.silence_report",
        description="基于 16kHz 声学分析与已审计转录结果生成停顿/换气检查与安全裁切建议报告。",
    )
    configure_parser(parser)
    args = parser.parse_args(argv)
    try:
        return run_silence_report_command(args)
    except DavinciAiCutError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ERROR


# endregion

if __name__ == "__main__":
    raise SystemExit(main())
