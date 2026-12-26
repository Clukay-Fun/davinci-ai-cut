"""只读成片检查 CLI。"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from davinci_ai_cut.common.command import module_main
from davinci_ai_cut.common.outputs import check_paths, json_text, write_outputs

from . import ReviewConfig, review_video


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", type=Path, help="已导出的成片路径")
    parser.add_argument("--srt", type=Path, help="成片配套 SRT，启用 macOS Vision 字幕与人脸抽查")
    parser.add_argument("--output", "-o", type=Path, required=True, help="成片检查报告 JSON")
    parser.add_argument("--min-border-ms", type=int, default=400, help="黑边最短持续毫秒")
    parser.add_argument("--min-still-ms", type=int, default=1000, help="静止最短持续毫秒")
    parser.add_argument("--border-ratio", type=float, default=0.02, help="单侧黑边最小宽高占比")
    parser.add_argument("--still-difference", type=float, default=0.08, help="相邻帧平均绝对差上限")
    parser.add_argument("--max-vision-samples", type=int, default=120, help="字幕均匀抽查条数上限")
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖已有非输入报告")


def run_command(args: argparse.Namespace) -> int:
    inputs = [args.video] + ([args.srt] if args.srt else [])
    check_paths([args.output], inputs=inputs, overwrite=args.overwrite)
    config = ReviewConfig(
        args.min_border_ms,
        args.min_still_ms,
        args.border_ratio,
        args.still_difference,
        args.max_vision_samples,
    )
    result = review_video(args.video, srt=args.srt, config=config)
    write_outputs({args.output: json_text(result)}, inputs=inputs, overwrite=args.overwrite)
    print(f"已写入 {args.output}，发现 {len(result['issues'])} 项线索。请核对检查范围。")
    if args.srt:
        checks = result["checks"]
        total = checks["subtitle_detection"]["total_cues"]
        print(
            f"字幕安全区 {checks['subtitle_safe_area']['checked_cues']}/{total}，"
            f"截断证据 {checks['subtitle_truncation']['checked_cues']}/{total}，"
            f"同帧人脸遮挡 {checks['face_overlap']['checked_cues']}/{total}。"
            "未验证的条目及原因见各项 unverified_cues。"
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
