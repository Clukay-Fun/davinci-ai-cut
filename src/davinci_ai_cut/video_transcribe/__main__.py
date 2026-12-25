"""
描述: video_transcribe 模块命令行参数解析与独立执行入口。
主要功能:
    - 提供可被统一 CLI 复用的 transcribe 子命令注册与执行函数。
    - 支持通过 `python -m davinci_ai_cut.video_transcribe` 独立运行。
    - 统一参数解析错误退出码为 1，确保退出码 2 独占代表“已输出诊断 JSON 但不可用于自动剪辑”。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import NoReturn

from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.video_transcribe.models import TranscribeConfig
from davinci_ai_cut.video_transcribe.transcribe import (
    transcribe_video,
    write_transcript_output,
)

# region 参数解析与退出码控制

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_UNUSABLE = 2


class TranscribeArgumentParser(argparse.ArgumentParser):
    """
    重写 argparse.error 退出码的解析器子类。

    功能:
        - 将命令行参数语法/缺少必需参数等错误统一为退出码 1，
          避免与业务退出码 2（不可用于自动剪辑）语义冲突。
    """

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"错误：参数无效：{message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def configure_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """
    为 ArgumentParser 注册 video_transcribe 参数。

    参数:
        - parser: 子命令或独立入口的参数解析器。

    功能:
        - 保持参数精简，仅暴露必需与经验证的阈值参数（不含 --probe-json）。
    """
    parser.add_argument("input", help="输入视频文件路径（第一版仅支持含视频流的文件）")
    parser.add_argument(
        "--model-dir",
        default=None,
        help=(
            "SenseVoice INT8 模型目录路径"
            "（也可通过环境变量 DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR 指定）"
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        help="可选：将 transcript.json 写入指定文件（不传则输出到 stdout）",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="配合 --output 使用：允许覆盖已有输出文件（仍绝对禁止覆盖输入素材）",
    )
    parser.add_argument(
        "--language",
        default="zh",
        help="识别语种代码（默认：zh）",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=2,
        help="CPU 推理线程数（默认：2）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="单次 ffmpeg/ffprobe 调用超时秒数（默认：60.0）",
    )
    parser.add_argument(
        "--rms-min-threshold",
        type=float,
        default=0.004,
        help="RMS 语音区域检测绝对下限阈值（默认：0.004）",
    )
    parser.add_argument(
        "--min-silence-ms",
        type=int,
        default=200,
        help="合并相邻语音区域的最小静音间隙，单位毫秒（默认：200）",
    )
    parser.add_argument(
        "--chunk-max-ms",
        type=int,
        default=20_000,
        help="核心语音区域合并目标上限，单位毫秒（默认：20000）",
    )
    parser.add_argument(
        "--chunk-pad-ms",
        type=int,
        default=300,
        help="切片前后上下文填充长度，单位毫秒（默认：300）",
    )
    parser.add_argument(
        "--hard-input-max-ms",
        type=int,
        default=22_000,
        help="实际送入模型的音频硬上限（含上下文填充），单位毫秒（默认：22000）",
    )
    parser.add_argument(
        "--pts-gap-threshold-ms",
        type=float,
        default=5.0,
        help="单次音频包 PTS 间隙/重叠阈值，单位毫秒（默认：5.0）",
    )
    parser.add_argument(
        "--pts-drift-threshold-ms",
        type=float,
        default=10.0,
        help="音频包累计净偏移及中途最大绝对漂移阈值，单位毫秒（默认：10.0）",
    )
    parser.add_argument(
        "--max-missing-audio-pts-ratio",
        type=float,
        default=0.0,
        help="允许的音频包 PTS 缺失最大比例，范围 0~1（默认：0.0）",
    )
    return parser


def run_transcribe_command(args: argparse.Namespace) -> int:
    """
    执行 transcribe 子命令并返回业务退出码。

    参数:
        - args: 解析后的参数命名空间。

    功能:
        - 0：转录正常完成且时间映射与 ASR 时间戳均满足可用条件。
        - 2：转录已完成并写出诊断 JSON，但不可用于自动剪辑。
    """
    config = TranscribeConfig(
        model_dir=args.model_dir,
        language=args.language,
        num_threads=args.threads,
        timeout=args.timeout,
        rms_min_threshold=args.rms_min_threshold,
        min_silence_ms=args.min_silence_ms,
        chunk_max_ms=args.chunk_max_ms,
        chunk_pad_ms=args.chunk_pad_ms,
        hard_input_max_ms=args.hard_input_max_ms,
        pts_gap_threshold_ms=args.pts_gap_threshold_ms,
        pts_drift_threshold_ms=args.pts_drift_threshold_ms,
        max_missing_audio_pts_ratio=args.max_missing_audio_pts_ratio,
    )
    result = transcribe_video(args.input, config=config)
    if args.output:
        saved = write_transcript_output(
            result=result,
            output_path=args.output,
            input_path=args.input,
            overwrite=args.overwrite,
        )
        print(f"已写入转录报告：{saved}", file=sys.stderr)
    else:
        print(result.to_json())

    if not result.usability.usable_for_auto_cut:
        detail = "；".join(result.usability.reasons) or result.usability.status
        print(
            f"警告：转录已完成并输出诊断 JSON，但不可安全用于自动剪辑"
            f"（status={result.usability.status}）：{detail}",
            file=sys.stderr,
        )
        return EXIT_UNUSABLE
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """
    video_transcribe 独立命令行入口函数。

    参数:
        - argv: 可选命令行参数序列。

    功能:
        - 退出码约定：0 正常完成、1 参数/输入/模型/工具/输出错误、2 已输出诊断 JSON 但不可用。
    """
    parser = TranscribeArgumentParser(
        prog="python -m davinci_ai_cut.video_transcribe",
        description="基于本地 SenseVoice INT8（CPU）的离线口播语音转录与时间映射审计工具。",
    )
    configure_parser(parser)
    args = parser.parse_args(argv)
    try:
        return run_transcribe_command(args)
    except DavinciAiCutError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ERROR


# endregion

if __name__ == "__main__":
    raise SystemExit(main())
