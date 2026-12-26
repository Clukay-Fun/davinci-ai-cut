"""独立运行或注册 fcpxml-builder 子命令。"""

import argparse
import sys
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.command import module_main
from davinci_ai_cut.silence_report import SilenceReportUnusableError

from .report import build_fcpxml


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", type=Path, help="对应的原始视频")
    parser.add_argument("--silence-report", type=Path, required=True, help="模块 3 的停顿报告")
    parser.add_argument("--output", type=Path, required=True, help="输出 .fcpxml")
    parser.add_argument("--map-output", type=Path, help="默认同名 .timeline_map.json")
    parser.add_argument("--input-srt", type=Path, help="可选，原片时间轴上的 SRT")
    parser.add_argument("--output-srt", type=Path, help="重映射后的 SRT")
    parser.add_argument("--fps", help="与素材一致的标准帧率，如 30000/1001")
    parser.add_argument("--timeline-name", help="时间线名称")
    parser.add_argument("--overwrite", action="store_true", help="允许替换已有输出")


def run_command(args: argparse.Namespace) -> int:
    try:
        payload = build_fcpxml(
            args.video,
            args.silence_report,
            args.output,
            map_output=args.map_output,
            input_srt=args.input_srt,
            output_srt=args.output_srt,
            fps=Fraction(args.fps) if args.fps is not None else None,
            timeline_name=args.timeline_name,
            overwrite=args.overwrite,
        )
    except ZeroDivisionError as exc:
        raise ValueError("帧率分母不能为零") from exc
    except SilenceReportUnusableError as exc:
        print(f"拒绝自动剪辑：{exc}", file=sys.stderr)
        return 2
    print(f"{args.output}（保留 {len(payload['kept_segments'])} 段）")
    for warning in payload["warnings"]:
        print(f"提示：{warning}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
