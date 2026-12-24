"""
描述: davinci-ai-cut 统一命令行入口。
主要功能:
    - 提供子命令路由（当前已实现：probe）。
    - 统一捕获业务异常并以非零退出码向 stderr 输出明确提示。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from davinci_ai_cut import __version__
from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.video_probe import __main__ as video_probe_cli

# region 命令行入口


def build_parser() -> argparse.ArgumentParser:
    """
    构建根命令行参数解析器。

    功能:
        - 注册全局版本信息及当前已实现模块的子命令（probe）。
    """
    parser = argparse.ArgumentParser(
        prog="davinci-ai-cut",
        description="以用户文案为准的口播粗剪命令行工具（面向 DaVinci Resolve 免费版）。",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    probe_parser = subparsers.add_parser(
        "probe",
        help="探测视频时长、分辨率、旋转、显示宽高、帧率、编码、音频与疑似 VFR 状态。",
        description="探测视频元数据，默认开启数据包级深度 VFR 检测（扫描全部数据包、不解码）。",
    )
    video_probe_cli.configure_parser(probe_parser)
    probe_parser.set_defaults(handler=video_probe_cli.run_probe_command)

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
