"""封面抽取命令行。"""

import argparse
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.command import module_main
from davinci_ai_cut.common.time_math import parse_rational
from davinci_ai_cut.cover_extract import CoverConfig, extract_covers


def _seconds(value: str) -> Fraction:
    parsed = parse_rational(value)
    if parsed is None:
        raise argparse.ArgumentTypeError("秒数须为整数、小数或分数。")
    return parsed


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", type=Path, help="原始视频或指定视频")
    parser.add_argument("--output-dir", type=Path, required=True, help="PNG 和报告目录")
    parser.add_argument("--start", type=_seconds, default=Fraction(0), help="起点秒，含，默认 0")
    parser.add_argument("--end", type=_seconds, help="终点秒，不含，默认视频末尾")
    parser.add_argument(
        "--interval", type=_seconds, default=Fraction(1, 2), help="采样间隔秒，默认 0.5"
    )
    parser.add_argument("--count", type=int, default=5, help="最多输出几张 PNG，默认 5")
    parser.add_argument(
        "--min-gap", type=_seconds, default=Fraction(1, 2), help="候选最小时间间距秒，默认 0.5"
    )
    parser.add_argument(
        "--duplicate-threshold", type=float, default=2.0, help="近似重复的平均灰度差上限，默认 2"
    )
    parser.add_argument(
        "--similarity-threshold",
        type=float,
        default=0.97,
        help="网格相似度达到该值时判为近似重复，默认 0.97",
    )
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖已有输出")


def run_command(args: argparse.Namespace) -> int:
    config = CoverConfig(
        args.start,
        args.end,
        args.interval,
        args.count,
        args.min_gap,
        args.duplicate_threshold,
        args.similarity_threshold,
    )
    report = extract_covers(args.video, args.output_dir, config, overwrite=args.overwrite)
    path = args.output_dir.expanduser() / "cover_report.json"
    print(f"已输出 {len(report['candidates'])} 张封面，报告见 {path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
