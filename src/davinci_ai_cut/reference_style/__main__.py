"""Build a local style profile from one reference and its V1 evidence."""

import argparse
import json
from pathlib import Path

from davinci_ai_cut.common.command import module_main
from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.store import publish_text

from . import analyze


def configure_parser(parser):
    parser.description = "本机合并参考成片测量、V1 报告与人工标注，不会上传素材或覆盖输出。"
    parser.add_argument("--video", type=Path, required=True, help="参考成片")
    parser.add_argument("--srt", type=Path, required=True, help="同版字幕")
    parser.add_argument("--reference-report", type=Path, required=True, help="V1 模块 7 分析")
    parser.add_argument("--review-report", type=Path, required=True, help="V1 模块 8 同片字幕抽查")
    parser.add_argument("--annotations", type=Path, required=True, help="九类参考标注 JSON")
    parser.add_argument("--output", type=Path, required=True, help="新建风格规范 JSON")


def run_command(args: argparse.Namespace) -> int:
    out = args.output.expanduser().absolute()
    require(
        out.suffix == ".json" and not out.exists() and not out.is_symlink(),
        "需提供尚未使用的 JSON 路径",
    )
    inputs = [args.video, args.srt, args.reference_report, args.review_report, args.annotations]
    try:
        report = analyze(*(p.expanduser() for p in inputs))
    except (KeyError, TypeError, IndexError, ZeroDivisionError) as exc:
        raise ValueError("参考报告字段或时间格式错误") from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    publish_text(out, json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    print(f"已写入 {out}。测量见 measurements，观察及适配建议见 annotations。")
    return 0


def main(argv=None):
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
