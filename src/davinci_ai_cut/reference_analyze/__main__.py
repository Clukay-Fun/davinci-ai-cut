"""参考视频分析命令行。"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from davinci_ai_cut.common.command import module_main
from davinci_ai_cut.common.outputs import check_paths, json_text, write_outputs
from davinci_ai_cut.reference_analyze import ReferenceConfig, analyze_reference


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", type=Path, help="参考视频文件")
    parser.add_argument("--output", type=Path, required=True, help="分析报告 JSON 路径")
    parser.add_argument("--scene-threshold", type=float, default=0.3, help="场景分数阈值，默认 0.3")
    parser.add_argument("--min-cut-gap-ms", type=int, default=40, help="切点最小间距，默认 40 毫秒")
    parser.add_argument("--window-ms", type=int, default=100, help="RMS 窗口，默认 100 毫秒")
    parser.add_argument(
        "--review-report", type=Path, help="同一视频的 video_review JSON，可复用匹配字幕框"
    )
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖已有输出")


def run_command(args: argparse.Namespace) -> int:
    video = args.video.expanduser()
    output = args.output.expanduser()
    review = args.review_report.expanduser() if args.review_report else None
    inputs = [video, review] if review else [video]
    check_paths([output], inputs=inputs, overwrite=args.overwrite)
    config = ReferenceConfig(args.scene_threshold, args.min_cut_gap_ms, args.window_ms)
    report = analyze_reference(video, config, review_report=review)
    write_outputs({output: json_text(report)}, inputs=inputs, overwrite=args.overwrite)
    rhythm = report["rhythm"]
    print(
        f"检测到 {rhythm['visual_change_count']} 个视觉变化候选，"
        f"其中疑似换镜 {rhythm['suspected_shot_change_count']} 处，报告见 {output}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
