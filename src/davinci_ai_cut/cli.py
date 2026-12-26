"""统一命令行入口。错误返回 1，安全准入拒绝或仅生成诊断时返回 2。"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from davinci_ai_cut import __version__
from davinci_ai_cut.common.command import CommandParser, dispatch
from davinci_ai_cut.cover_extract import __main__ as cover
from davinci_ai_cut.edit_orchestrator import __main__ as orchestrator
from davinci_ai_cut.fcpxml_builder import __main__ as fcpxml
from davinci_ai_cut.reference_analyze import __main__ as reference
from davinci_ai_cut.silence_report import __main__ as silence_report_cli
from davinci_ai_cut.subtitle_align import __main__ as subtitle
from davinci_ai_cut.video_probe import __main__ as video_probe_cli
from davinci_ai_cut.video_review import __main__ as review
from davinci_ai_cut.video_transcribe import __main__ as video_transcribe_cli


def build_parser() -> argparse.ArgumentParser:
    """构建各模块共用的命令行入口。"""
    parser = CommandParser(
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
        parser_class=CommandParser,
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

    for name, module, help_text in (
        ("v2", orchestrator, "V2 本机精剪、独立审片与安全控制任务。"),
        ("fcpxml-builder", fcpxml, "从安全停顿报告生成原片粗剪时间线、映射及可选 SRT。"),
        ("subtitle-align", subtitle, "以原文和转录时间证据生成剪后字幕与差异报告。"),
        ("cover-extract", cover, "按清晰度和相邻帧稳定性筛选原尺寸 PNG。"),
        ("reference-analyze", reference, "分析参考视频切点、节奏、响度及可用字幕位置。"),
        ("video-review", review, "检查成片画面、静止片段及可定位的字幕和挡脸风险。"),
    ):
        command = subparsers.add_parser(name, help=help_text, description=help_text)
        module.configure_parser(command)
        command.set_defaults(handler=module.run_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return dispatch(args.handler, args)


if __name__ == "__main__":
    raise SystemExit(main())
