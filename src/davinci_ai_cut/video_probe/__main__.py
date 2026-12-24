"""
描述: video_probe 模块命令行参数解析与独立执行入口。
主要功能:
    - 提供可被统一 CLI 复用的 probe 子命令注册与执行函数。
    - 支持通过 `python -m davinci_ai_cut.video_probe` 单独运行。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.video_probe.probe import ProbeConfig, probe_video, write_probe_output

# region CLI 参数与执行


def configure_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """
    为 ArgumentParser 注册 video_probe 参数。

    参数:
        - parser: 子命令或独立入口的参数解析器。

    功能:
        - 注册输入路径、JSON 输出路径及所有 VFR 检测阈值参数。
    """
    parser.add_argument("input", help="输入视频文件路径")
    parser.add_argument(
        "-o",
        "--output",
        help="可选：将 JSON 报告写入指定文件（不传则输出到 stdout）",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="配合 --output 使用：允许覆盖已存在的 JSON 报告文件（仍禁止覆盖输入素材）",
    )
    parser.add_argument(
        "--vfr-threshold",
        type=float,
        default=0.01,
        help="avg_frame_rate 与 r_frame_rate 相对偏差阈值（默认：0.01）",
    )
    parser.add_argument(
        "--no-deep-vfr",
        action="store_true",
        help="关闭数据包级深度 VFR 检测（默认开启，扫描全部数据包且不解码）",
    )
    parser.add_argument(
        "--max-packets",
        type=int,
        default=None,
        help="限制深度 VFR 检测扫描的数据包数量（默认不限制，扫描全部数据包）",
    )
    parser.add_argument(
        "--mild-jitter-threshold",
        type=float,
        default=0.02,
        help="轻微帧间隔抖动相对中位数偏差阈值（默认：0.02）",
    )
    parser.add_argument(
        "--severe-vfr-threshold",
        type=float,
        default=0.08,
        help="明显可变帧率相对中位数偏差阈值（默认：0.08）",
    )
    parser.add_argument(
        "--severe-outlier-ratio",
        type=float,
        default=0.0,
        help="触发明显 VFR 的异常间隔占比阈值，范围 0~1（默认：0.0）",
    )
    parser.add_argument(
        "--min-pts-count",
        type=int,
        default=3,
        help="深度检测判定所需最少有效 PTS 数量（默认：3）",
    )
    parser.add_argument(
        "--max-missing-pts-ratio",
        type=float,
        default=0.10,
        help="允许的最大 PTS 缺失比例，超出则标明无法判断（默认：0.10）",
    )
    parser.add_argument(
        "--max-distribution-bins",
        type=int,
        default=20,
        help="帧间隔分布最多输出的分箱数量（默认：20）",
    )
    parser.add_argument(
        "--timeline-fps-tolerance",
        type=float,
        default=0.005,
        help="归类标准时间线帧率允许的最大相对偏差（默认：0.005）",
    )
    parser.add_argument(
        "--dominant-interval-min-ratio",
        type=float,
        default=0.50,
        help="归类标准时间线帧率所需主导间隔最小占比（默认：0.50）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="单次 ffprobe 调用超时时间，单位秒（默认：60.0）",
    )
    return parser


def run_probe_command(args: argparse.Namespace) -> int:
    """
    执行 probe 命令并返回进程退出码。

    参数:
        - args: argparse 解析后的参数命名空间。

    功能:
        - 调用 probe_video 完成探测，输出 JSON 到 stdout 或指定文件。
    """
    config = ProbeConfig(
        vfr_ratio_threshold=args.vfr_threshold,
        deep_vfr=not args.no_deep_vfr,
        max_packets=args.max_packets,
        mild_jitter_threshold=args.mild_jitter_threshold,
        severe_vfr_threshold=args.severe_vfr_threshold,
        severe_outlier_ratio_threshold=args.severe_outlier_ratio,
        min_pts_count=args.min_pts_count,
        max_missing_pts_ratio=args.max_missing_pts_ratio,
        max_distribution_bins=args.max_distribution_bins,
        timeline_fps_tolerance=args.timeline_fps_tolerance,
        dominant_interval_min_ratio=args.dominant_interval_min_ratio,
        timeout=args.timeout,
    )
    metadata = probe_video(args.input, config=config)
    if args.output:
        saved = write_probe_output(
            metadata=metadata,
            output_path=args.output,
            input_path=args.input,
            overwrite=args.overwrite,
        )
        print(f"已写入探测报告：{saved}", file=sys.stderr)
    else:
        print(metadata.to_json())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """
    video_probe 独立命令行入口函数。

    参数:
        - argv: 可选命令行参数序列。

    功能:
        - 独立运行模块，捕获业务异常并输出清晰错误提示至 stderr。
    """
    parser = argparse.ArgumentParser(
        prog="python -m davinci_ai_cut.video_probe",
        description="探测视频元数据及疑似可变帧率（VFR）状态。",
    )
    configure_parser(parser)
    args = parser.parse_args(argv)
    try:
        return run_probe_command(args)
    except DavinciAiCutError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


# endregion

if __name__ == "__main__":
    raise SystemExit(main())
