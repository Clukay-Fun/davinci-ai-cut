"""
描述: 基于 ffprobe 的视频元数据探测与疑似可变帧率（VFR）检测模块。
主要功能:
    - 读取时长、物理宽高、旋转角度、显示宽高、帧率（优先 avg_frame_rate，保留两个原始值）。
    - 检测视频/音频编码与音频存在状态，过滤内嵌封面流（attached_pic）。
    - 默认开启不解码数据包级深度 VFR 检测，按 PTS 排序后计算帧间隔偏差；支持关闭或限制扫描包数。
    - 支持输出结构化 JSON（标准输出或文件），保护输入素材不被修改或覆盖。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from davinci_ai_cut.common.errors import (
    ExternalToolError,
    InputMediaError,
    OutputConflictError,
)
from davinci_ai_cut.common.time_math import (
    format_fraction,
    parse_positive_rational,
    parse_rational,
    relative_deviation,
)

# region 数据结构定义


@dataclass(frozen=True)
class ProbeConfig:
    """
    视频探测配置参数。

    参数:
        - vfr_ratio_threshold: avg_frame_rate 与 r_frame_rate 相对偏差阈值，默认 0.01（1%）。
        - deep_vfr: 是否开启包级深度 VFR 检测（不解码），默认 True。
        - max_packets: 深度检测最大扫描数据包数量；None 表示扫描全部数据包。
        - pts_jitter_threshold: 相邻 PTS 间隔相对中位数偏差阈值，默认 0.08（8%）。
        - pts_outlier_ratio_threshold: 异常间隔占比触发阈值，默认 0.0（任一间隔超限即提示）。
        - timeout: 单次 ffprobe 调用超时时间（秒），默认 60.0。

    功能:
        - 集中管理所有可调判定阈值，避免硬编码魔法数字。
    """

    vfr_ratio_threshold: float = 0.01
    deep_vfr: bool = True
    max_packets: int | None = None
    pts_jitter_threshold: float = 0.08
    pts_outlier_ratio_threshold: float = 0.0
    timeout: float = 60.0

    def validate(self) -> None:
        """
        校验配置参数合法性。

        功能:
            - 拒绝负阈值、非正超时和小于 1 的包数上限。
        """
        if self.vfr_ratio_threshold < 0:
            raise InputMediaError("vfr_ratio_threshold 不能为负数。")
        if self.pts_jitter_threshold < 0:
            raise InputMediaError("pts_jitter_threshold 不能为负数。")
        if not 0 <= self.pts_outlier_ratio_threshold <= 1:
            raise InputMediaError("pts_outlier_ratio_threshold 必须在 0 到 1 之间。")
        if self.max_packets is not None and self.max_packets < 1:
            raise InputMediaError("max_packets 必须为大于等于 1 的整数。")
        if self.timeout <= 0:
            raise InputMediaError("timeout 必须大于 0。")


@dataclass(frozen=True)
class VideoMetadata:
    """
    视频探测结果数据结构。

    参数:
        - path: 输入视频绝对路径。
        - duration: 视频时长（秒），精确分数字符串。
        - width: 编码物理宽度（像素）。
        - height: 编码物理高度（像素）。
        - rotation: 旋转角度（度，保留 Display Matrix 或 tags.rotate 整数值；无旋转为 0）。
        - display_width: 应用旋转后的显示宽度（像素）。
        - display_height: 应用旋转后的显示高度（像素）。
        - frame_rate: 规范帧率分数字符串（优先取 avg_frame_rate，无效时回退 r_frame_rate）。
        - avg_frame_rate: ffprobe 原始 avg_frame_rate 字段值。
        - r_frame_rate: ffprobe 原始 r_frame_rate 字段值。
        - video_codec: 主视频流编码名称。
        - has_audio: 是否存在至少一条音频流。
        - audio_codec: 主音频流编码名称；无音频时为 None。
        - suspected_vfr: 是否疑似可变帧率。
        - deep_vfr_checked: 是否实际执行了数据包级深度 VFR 检测。
        - scanned_packets: 深度检测实际读取的视频数据包数量。
        - vfr_reasons: 触发疑似 VFR 的原因明细列表。

    功能:
        - 提供跨模块稳定的结构化结果与 JSON 序列化方法。
    """

    path: str
    duration: str
    width: int
    height: int
    rotation: int
    display_width: int
    display_height: int
    frame_rate: str
    avg_frame_rate: str | None
    r_frame_rate: str | None
    video_codec: str
    has_audio: bool
    audio_codec: str | None
    suspected_vfr: bool
    deep_vfr_checked: bool
    scanned_packets: int
    vfr_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """
        将探测结果转换为可 JSON 序列化的字典。

        功能:
            - 返回浅拷贝后的标准 dict 结构。
        """
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        """
        将探测结果序列化为 UTF-8 JSON 字符串。

        参数:
            - indent: JSON 缩进空格数，默认 2。

        功能:
            - 输出保留中文字符的可读 JSON。
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


# endregion

# region 外部工具调用


def _run_ffprobe_json(args: list[str], timeout: float) -> dict[str, Any]:
    """
    执行 ffprobe 命令并解析 JSON 输出。

    参数:
        - args: 传递给 ffprobe 的命令行参数列表。
        - timeout: 超时秒数。

    功能:
        - 检查 ffprobe 是否可用。
        - 在超时、非零退出码或非法 JSON 时抛出 ExternalToolError。
    """
    if shutil.which("ffprobe") is None:
        raise ExternalToolError("未在 PATH 中找到 ffprobe，请先安装 FFmpeg。")

    cmd = ["ffprobe", "-v", "error", "-print_format", "json", *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ExternalToolError(f"ffprobe 执行超时（>{timeout} 秒）。") from exc
    except OSError as exc:
        raise ExternalToolError(f"调用 ffprobe 失败：{exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"退出码 {proc.returncode}"
        raise ExternalToolError(f"ffprobe 解析失败：{detail}")

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ExternalToolError(f"ffprobe 输出不是合法 JSON：{exc}") from exc

    if not isinstance(data, dict):
        raise ExternalToolError("ffprobe 输出的 JSON 根节点不是对象。")
    return data


# endregion

# region 元数据提取辅助函数


def _select_main_video_stream(streams: list[dict[str, Any]]) -> dict[str, Any]:
    """
    从流列表中选择主视频流。

    参数:
        - streams: ffprobe 返回的 streams 列表。

    功能:
        - 过滤 disposition.attached_pic == 1 的内嵌封面流，返回第一条主视频流。
        - 若不存在有效视频流，抛出 InputMediaError。
    """
    for stream in streams:
        if stream.get("codec_type") != "video":
            continue
        disposition = stream.get("disposition") or {}
        if int(disposition.get("attached_pic") or 0) == 1:
            continue
        return stream
    raise InputMediaError("输入文件中未找到有效视频流。")


def _select_main_audio_stream(streams: list[dict[str, Any]]) -> dict[str, Any] | None:
    """
    从流列表中选择主音频流。

    参数:
        - streams: ffprobe 返回的 streams 列表。

    功能:
        - 返回第一条 codec_type == "audio" 的流；若无音频返回 None。
    """
    for stream in streams:
        if stream.get("codec_type") == "audio":
            return stream
    return None


def _extract_rotation(video_stream: dict[str, Any]) -> int:
    """
    提取主视频流的旋转角度（整数度）。

    参数:
        - video_stream: ffprobe 返回的主视频流字典。

    功能:
        - 优先读取 side_data_list 中 Display Matrix 的 rotation 字段。
        - 若缺失，回退读取 tags.rotate 字段。
        - 未检测到旋转信息时返回 0，并将 -0 归一化为 0。
    """
    side_data_list = video_stream.get("side_data_list") or []
    for item in side_data_list:
        if isinstance(item, dict) and "rotation" in item:
            raw_rot = item.get("rotation")
            if raw_rot is not None:
                try:
                    angle = int(round(float(raw_rot)))
                    return 0 if angle == 0 else angle
                except (TypeError, ValueError):
                    pass

    tags = video_stream.get("tags") or {}
    if isinstance(tags, dict) and tags.get("rotate") is not None:
        try:
            angle = int(round(float(tags["rotate"])))
            return 0 if angle == 0 else angle
        except (TypeError, ValueError):
            pass

    return 0


def _compute_display_size(width: int, height: int, rotation: int) -> tuple[int, int]:
    """
    计算应用旋转角度后的显示宽高。

    参数:
        - width: 编码物理宽度。
        - height: 编码物理高度。
        - rotation: 旋转角度（度）。

    功能:
        - 当旋转角度为 90° 的奇数倍（如 90、-90、270、-270）时交换宽高。
        - 当前版本未对非 1:1 像素宽高比（SAR）做额外缩放。
    """
    normalized = abs(rotation) % 180
    if normalized == 90:
        return height, width
    return width, height


def _extract_duration(video_stream: dict[str, Any], fmt: dict[str, Any]) -> Fraction:
    """
    提取精确视频时长（单位：秒）。

    参数:
        - video_stream: 主视频流字典。
        - fmt: 容器 format 字典。

    功能:
        - 优先使用 duration_ts * time_base 精确计算。
        - 其次使用流级 duration，最后回退到容器 format.duration。
        - 若均无法得到正数时长，抛出 InputMediaError。
    """
    time_base = parse_positive_rational(video_stream.get("time_base"))
    duration_ts = video_stream.get("duration_ts")
    if time_base is not None and isinstance(duration_ts, int) and duration_ts > 0:
        return Fraction(duration_ts, 1) * time_base

    for candidate in (video_stream.get("duration"), fmt.get("duration")):
        parsed = parse_positive_rational(candidate)
        if parsed is not None:
            return parsed

    raise InputMediaError("无法从输入文件中提取有效的视频时长。")


def _extract_frame_rates(
    video_stream: dict[str, Any],
) -> tuple[Fraction, str | None, str | None]:
    """
    提取主视频流帧率。

    参数:
        - video_stream: 主视频流字典。

    功能:
        - 原样保留 avg_frame_rate 与 r_frame_rate 两个字符串字段。
        - 规范帧率优先取有效正分数 avg_frame_rate，无效时回退 r_frame_rate。
    """
    raw_avg = video_stream.get("avg_frame_rate")
    raw_r = video_stream.get("r_frame_rate")
    avg_str = str(raw_avg) if raw_avg is not None else None
    r_str = str(raw_r) if raw_r is not None else None

    avg_frac = parse_positive_rational(avg_str)
    r_frac = parse_positive_rational(r_str)

    if avg_frac is not None:
        return avg_frac, avg_str, r_str
    if r_frac is not None:
        return r_frac, avg_str, r_str

    raise InputMediaError("主视频流缺少有效的 avg_frame_rate 和 r_frame_rate。")


# endregion

# region 深度 VFR 检测


def _extract_packet_pts_seconds(
    packets: list[dict[str, Any]],
    time_base: Fraction | None,
) -> list[Fraction]:
    """
    从数据包列表中提取精确 PTS（秒）。

    参数:
        - packets: ffprobe 返回的数据包字典列表。
        - time_base: 主视频流 time_base 分数，可为 None。

    功能:
        - 优先使用整型 pts * time_base，避免 pts_time 小数四舍五入抖动。
        - 缺失整型 pts 或 time_base 时回退解析 pts_time。
    """
    pts_values: list[Fraction] = []
    for pkt in packets:
        if not isinstance(pkt, dict):
            continue
        raw_pts = pkt.get("pts")
        if time_base is not None and isinstance(raw_pts, int) and not isinstance(raw_pts, bool):
            pts_values.append(Fraction(raw_pts, 1) * time_base)
            continue
        parsed_pts_time = parse_rational(pkt.get("pts_time"))
        if parsed_pts_time is not None:
            pts_values.append(parsed_pts_time)
    return pts_values


def _median_fraction(sorted_values: list[Fraction]) -> Fraction:
    """
    计算已升序排序有理数列表的中位数。

    参数:
        - sorted_values: 非空且已升序排序的 Fraction 列表。

    功能:
        - 奇数长度取中间元素，偶数长度取中间两元素的算术平均。
    """
    count = len(sorted_values)
    mid = count // 2
    if count % 2 == 1:
        return sorted_values[mid]
    return (sorted_values[mid - 1] + sorted_values[mid]) / 2


def _analyze_pts_intervals(
    pts_values: list[Fraction],
    has_b_frames: int,
    truncated_by_limit: bool,
    jitter_threshold: float,
    outlier_ratio_threshold: float,
) -> list[str]:
    """
    按 PTS 排序后分析帧间隔稳定性，识别疑似可变帧率。

    参数:
        - pts_values: 数据包级 PTS 列表（单位：秒，精确 Fraction）。
        - has_b_frames: 主视频流声明的 B 帧重排深度。
        - truncated_by_limit: 是否因 max_packets 限制截断了读取。
        - jitter_threshold: 相对中位数间隔的偏差阈值。
        - outlier_ratio_threshold: 异常间隔占比触发阈值。

    功能:
        - 先按 PTS 升序排序，避免 B 帧解码顺序导致负间隔误判。
        - 当因 max_packets 截断且存在 B 帧时，剔除末尾 has_b_frames 个 PTS 点以消除边界空洞。
        - 检测重复 PTS 与偏离中位数超过阈值的帧间隔。
    """
    if len(pts_values) < 3:
        return []

    ordered = sorted(pts_values)
    if truncated_by_limit and has_b_frames > 0 and len(ordered) - has_b_frames >= 3:
        ordered = ordered[:-has_b_frames]

    reasons: list[str] = []
    positive_deltas: list[Fraction] = []
    duplicate_count = 0

    for idx in range(len(ordered) - 1):
        delta = ordered[idx + 1] - ordered[idx]
        if delta == 0:
            duplicate_count += 1
        elif delta > 0:
            positive_deltas.append(delta)

    if duplicate_count > 0:
        reasons.append(f"数据包 PTS 排序后检测到 {duplicate_count} 处重复时间戳")

    if len(positive_deltas) < 2:
        return reasons

    baseline = _median_fraction(sorted(positive_deltas))
    if baseline <= 0:
        return reasons

    threshold_frac = Fraction(str(jitter_threshold))
    deviations = [relative_deviation(delta, baseline) for delta in positive_deltas]
    outlier_count = sum(1 for dev in deviations if dev > threshold_frac)
    outlier_ratio = outlier_count / len(positive_deltas)
    max_dev = max(deviations)

    if outlier_count > 0 and outlier_ratio >= outlier_ratio_threshold:
        reasons.append(
            "数据包 PTS 间隔抖动超阈值："
            f"异常 {outlier_count}/{len(positive_deltas)} "
            f"（占比 {outlier_ratio:.2%}，最大相对偏差 {float(max_dev):.2%}，"
            f"阈值 {jitter_threshold:.2%}，中位间隔 {format_fraction(baseline)} 秒）"
        )
    return reasons


def _probe_video_packets(
    input_path: Path,
    stream_index: int,
    config: ProbeConfig,
) -> list[dict[str, Any]]:
    """
    使用 ffprobe 扫描视频数据包时间戳（不解码像素帧）。

    参数:
        - input_path: 输入视频路径。
        - stream_index: 主视频流在容器中的全局 index。
        - config: 探测配置。

    功能:
        - 仅查询 packet=pts,pts_time，不调用 -show_frames 进行解码。
        - 当指定 max_packets 时通过 -read_intervals 限制读取包数。
    """
    args = [
        "-select_streams",
        str(stream_index),
        "-show_entries",
        "packet=pts,pts_time",
    ]
    if config.max_packets is not None:
        args.extend(["-read_intervals", f"%+#{config.max_packets}"])
    args.append(str(input_path))

    payload = _run_ffprobe_json(args, timeout=config.timeout)
    packets = payload.get("packets")
    if not isinstance(packets, list):
        raise ExternalToolError("ffprobe 数据包输出缺少 packets 列表。")
    return packets


# endregion

# region 核心探测与输出入口


def _detect_header_vfr(
    avg_str: str | None,
    r_str: str | None,
    ratio_threshold: float,
) -> list[str]:
    """
    基于流头帧率字段判断是否疑似可变帧率。

    参数:
        - avg_str: 原始 avg_frame_rate 字符串。
        - r_str: 原始 r_frame_rate 字符串。
        - ratio_threshold: 相对偏差阈值。

    功能:
        - 比较 r_frame_rate 与 avg_frame_rate，超过阈值时返回原因说明。
    """
    avg_frac = parse_positive_rational(avg_str)
    r_frac = parse_positive_rational(r_str)
    if avg_frac is None or r_frac is None:
        return []

    deviation = relative_deviation(avg_frac, r_frac)
    if deviation > Fraction(str(ratio_threshold)):
        return [
            "流头帧率不一致："
            f"avg_frame_rate={format_fraction(avg_frac)} 与 "
            f"r_frame_rate={format_fraction(r_frac)} 相对偏差 "
            f"{float(deviation):.2%}（阈值 {ratio_threshold:.2%}）"
        ]
    return []


def probe_video(input_path: str | Path, config: ProbeConfig | None = None) -> VideoMetadata:
    """
    探测单个视频文件的元数据与疑似 VFR 状态。

    参数:
        - input_path: 输入视频路径。
        - config: 可选探测配置；未传时使用默认配置（深度 VFR 检测开启并扫描全部数据包）。

    功能:
        - 校验路径与配置参数。
        - 读取流元数据、旋转角度、显示宽高、编码、音频存在性与帧率。
        - 结合流头帧率对比及可选数据包级 PTS 排序间隔分析生成 VideoMetadata。
    """
    cfg = config or ProbeConfig()
    cfg.validate()

    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise InputMediaError(f"输入文件不存在：{path}")
    if not path.is_file():
        raise InputMediaError(f"输入路径不是文件：{path}")

    meta_json = _run_ffprobe_json(
        ["-show_format", "-show_streams", str(path)],
        timeout=cfg.timeout,
    )
    streams = meta_json.get("streams")
    fmt = meta_json.get("format") or {}
    if not isinstance(streams, list):
        raise ExternalToolError("ffprobe 输出缺少 streams 列表。")
    if not isinstance(fmt, dict):
        raise ExternalToolError("ffprobe 输出的 format 字段格式异常。")

    video_stream = _select_main_video_stream(streams)
    audio_stream = _select_main_audio_stream(streams)

    raw_width = video_stream.get("width")
    raw_height = video_stream.get("height")
    if (
        not isinstance(raw_width, int)
        or not isinstance(raw_height, int)
        or raw_width <= 0
        or raw_height <= 0
    ):
        raise InputMediaError("主视频流缺少有效的分辨率信息。")

    video_codec = video_stream.get("codec_name")
    if not video_codec or not isinstance(video_codec, str):
        raise InputMediaError("主视频流缺少有效的编码信息。")

    rotation = _extract_rotation(video_stream)
    display_width, display_height = _compute_display_size(raw_width, raw_height, rotation)
    duration = _extract_duration(video_stream, fmt)
    frame_rate, avg_str, r_str = _extract_frame_rates(video_stream)

    has_audio = audio_stream is not None
    audio_codec = (
        str(audio_stream["codec_name"])
        if audio_stream is not None and audio_stream.get("codec_name")
        else None
    )

    vfr_reasons = _detect_header_vfr(avg_str, r_str, cfg.vfr_ratio_threshold)

    deep_vfr_checked = False
    scanned_packets = 0
    if cfg.deep_vfr:
        stream_index = video_stream.get("index")
        if not isinstance(stream_index, int):
            raise InputMediaError("主视频流缺少有效的 index 字段，无法执行深度 VFR 检测。")
        packets = _probe_video_packets(path, stream_index, cfg)
        scanned_packets = len(packets)
        deep_vfr_checked = True

        time_base = parse_positive_rational(video_stream.get("time_base"))
        pts_values = _extract_packet_pts_seconds(packets, time_base)
        has_b_frames = max(0, int(video_stream.get("has_b_frames") or 0))
        truncated = cfg.max_packets is not None and scanned_packets >= cfg.max_packets
        vfr_reasons.extend(
            _analyze_pts_intervals(
                pts_values=pts_values,
                has_b_frames=has_b_frames,
                truncated_by_limit=truncated,
                jitter_threshold=cfg.pts_jitter_threshold,
                outlier_ratio_threshold=cfg.pts_outlier_ratio_threshold,
            )
        )

    return VideoMetadata(
        path=str(path),
        duration=format_fraction(duration),
        width=raw_width,
        height=raw_height,
        rotation=rotation,
        display_width=display_width,
        display_height=display_height,
        frame_rate=format_fraction(frame_rate),
        avg_frame_rate=avg_str,
        r_frame_rate=r_str,
        video_codec=video_codec,
        has_audio=has_audio,
        audio_codec=audio_codec,
        suspected_vfr=bool(vfr_reasons),
        deep_vfr_checked=deep_vfr_checked,
        scanned_packets=scanned_packets,
        vfr_reasons=vfr_reasons,
    )


def write_probe_output(
    metadata: VideoMetadata,
    output_path: str | Path,
    input_path: str | Path,
    overwrite: bool = False,
) -> Path:
    """
    将探测结果 JSON 写入目标文件，并执行防覆盖校验。

    参数:
        - metadata: 探测结果对象。
        - output_path: 目标 JSON 文件路径。
        - input_path: 原始输入视频路径，用于禁止覆盖源素材。
        - overwrite: 目标文件已存在时是否允许覆盖，默认 False。

    功能:
        - 禁止将输出写入输入视频路径。
        - 默认拒绝覆盖已存在文件，父目录不存在时自动创建。
    """
    src = Path(input_path).expanduser().resolve()
    dst = Path(output_path).expanduser().resolve()
    if dst == src:
        raise OutputConflictError("输出路径不能与输入视频路径相同，禁止覆盖原始素材。")
    if dst.exists() and not overwrite:
        raise OutputConflictError(f"输出文件已存在：{dst}（如需覆盖请显式传入 --overwrite）。")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(metadata.to_json() + "\n", encoding="utf-8")
    return dst


# endregion
