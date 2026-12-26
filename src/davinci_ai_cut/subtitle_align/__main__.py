"""独立和统一 CLI 共用的文案字幕入口。"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from davinci_ai_cut.common.command import module_main
from davinci_ai_cut.common.outputs import check_paths, json_text, read_json, write_outputs
from davinci_ai_cut.fcpxml_builder import TimelineMap
from davinci_ai_cut.video_transcribe import verify_source_identity, verify_source_snapshot_unchanged

from .align import align_script


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", type=Path, help="与转录、时间映射对应的原始视频")
    parser.add_argument("--script", type=Path, required=True, help="UTF-8 文案或 SRT（仅取正文）")
    parser.add_argument("--transcript", type=Path, required=True, help="schema 1.1 的转录 JSON")
    parser.add_argument("--timeline-map", type=Path, required=True, help="模块 4 时间映射 JSON")
    parser.add_argument("--output", type=Path, required=True, help="剪后 SRT 路径")
    parser.add_argument(
        "--report", type=Path, help="差异报告，默认与字幕同名并以 .alignment.json 结尾"
    )
    parser.add_argument(
        "--max-gap-ms", type=int, default=800, help="超过此起点间隔时另起字幕，默认 800ms"
    )
    parser.add_argument(
        "--max-line-width",
        type=int,
        help="每行估算全角字宽，竖屏默认 9，其他默认 0（保持原分行）。实际效果取决于字幕样式",
    )
    parser.add_argument("--overwrite", action="store_true", help="允许替换已有输出")


def run_command(args: argparse.Namespace) -> int:
    video = args.video.expanduser()
    report_path = args.report or args.output.with_suffix(".alignment.json")
    inputs = [video, args.script, args.transcript, args.timeline_map]
    check_paths([args.output, report_path], inputs=inputs, overwrite=args.overwrite)
    transcript = read_json(args.transcript)
    timeline = TimelineMap.from_dict(read_json(args.timeline_map))
    snapshot = verify_source_identity(transcript, video)
    subtitle, report = align_script(
        args.script.read_text(encoding="utf-8-sig"),
        transcript,
        timeline,
        srt=args.script.suffix.lower() == ".srt",
        max_gap_ms=args.max_gap_ms,
        max_line_width=args.max_line_width,
    )
    report["inputs"] = [str(path.resolve()) for path in inputs]
    files = {report_path: json_text(report)}
    if subtitle:
        files[args.output] = subtitle
    verify_source_snapshot_unchanged(snapshot, video)
    write_outputs(files, inputs=inputs, overwrite=args.overwrite)
    if not subtitle:
        print(f"无可靠字幕，未新建或替换 SRT。仅写入差异报告 {report_path}", file=sys.stderr)
        return 2
    print(
        f"已生成 {len(report['cues'])} 条字幕，{len(report['differences'])} 处差异，"
        f"报告 {report_path}"
    )
    print(
        f"Resolve 首条字幕左缘应在时间线起点后 {report['cues'][0]['start_ms']} ms"
        f"（{timeline.fps} fps，约 +{report['first_cue_frame']} 帧）。"
        "导入后核对位置，已对齐时无需再偏移。"
    )
    if overflow := report["summary"]["layout_overflow_indices"]:
        print(
            f"以下字幕无法在保留原文与时间证据的同时满足排版限制，请复核 {overflow}",
            file=sys.stderr,
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
