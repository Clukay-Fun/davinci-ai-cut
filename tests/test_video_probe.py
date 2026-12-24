"""
描述: video_probe 模块单元测试与真实 ffmpeg/ffprobe 集成测试。
主要功能:
    - 单元测试覆盖字段提取、avg_frame_rate 优先规则、rotation/display_width/height、
      attached_pic 过滤、PTS 排序抗 B 帧误判、--no-deep-vfr 与 --max-packets、
      各类异常与防覆盖保护。
    - 集成测试在临时目录动态生成带 B 帧固定帧率视频、竖屏旋转视频、无音频视频、
      可变帧率视频及损坏文件，不提交任何测试素材。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from davinci_ai_cut.cli import main as cli_main
from davinci_ai_cut.common.errors import (
    ExternalToolError,
    InputMediaError,
    OutputConflictError,
)
from davinci_ai_cut.video_probe import ProbeConfig, probe_video
from davinci_ai_cut.video_probe import __main__ as probe_main_module
from davinci_ai_cut.video_probe.probe import _run_ffprobe_json, write_probe_output

# region 辅助工具


def _build_base_probe_payload(
    *,
    width: int = 1920,
    height: int = 1080,
    coded_width: int | None = None,
    coded_height: int | None = None,
    pix_fmt: str | None = "yuv420p",
    avg_frame_rate: str = "30000/1001",
    r_frame_rate: str = "30000/1001",
    side_data_list: list[dict[str, Any]] | None = None,
    tags: dict[str, Any] | None = None,
    has_audio: bool = True,
    has_attached_pic: bool = False,
    has_b_frames: int = 0,
    video_index: int = 0,
    time_base: str = "1/30000",
    video_start_pts: int | None = 0,
    video_start_time: str = "0.000000",
    audio_sample_rate: str = "48000",
    audio_channels: int = 2,
    audio_start_pts: int | None = 321,
    audio_start_time: str = "0.006687",
    audio_time_base: str = "1/48000",
) -> dict[str, Any]:
    """
    构造用于单元测试的模拟 ffprobe 元数据 JSON 字典。

    功能:
        - 按需组合封面流、视频流、旋转元数据及音频流（含采样率、声道数与起始时间）。
    """
    streams: list[dict[str, Any]] = []
    if has_attached_pic:
        streams.append(
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "width": 640,
                "height": 360,
                "disposition": {"attached_pic": 1},
            }
        )
        video_index = 1

    video_stream: dict[str, Any] = {
        "index": video_index,
        "codec_type": "video",
        "codec_name": "h264",
        "width": width,
        "height": height,
        "avg_frame_rate": avg_frame_rate,
        "r_frame_rate": r_frame_rate,
        "time_base": time_base,
        "start_time": video_start_time,
        "duration_ts": 30030,
        "duration": "1.001000",
        "has_b_frames": has_b_frames,
        "disposition": {"attached_pic": 0},
    }
    if coded_width is not None:
        video_stream["coded_width"] = coded_width
    if coded_height is not None:
        video_stream["coded_height"] = coded_height
    if pix_fmt is not None:
        video_stream["pix_fmt"] = pix_fmt
    if video_start_pts is not None:
        video_stream["start_pts"] = video_start_pts
    if side_data_list is not None:
        video_stream["side_data_list"] = side_data_list
    if tags is not None:
        video_stream["tags"] = tags
    streams.append(video_stream)

    if has_audio:
        audio_stream: dict[str, Any] = {
            "index": video_index + 1,
            "codec_type": "audio",
            "codec_name": "aac",
            "sample_rate": audio_sample_rate,
            "channels": audio_channels,
            "time_base": audio_time_base,
            "start_time": audio_start_time,
        }
        if audio_start_pts is not None:
            audio_stream["start_pts"] = audio_start_pts
        streams.append(audio_stream)
    return {"streams": streams, "format": {"duration": "1.001000"}}


def _require_ffmpeg_tools() -> None:
    """
    检查集成测试所需 ffmpeg 与 ffprobe 是否存在。

    功能:
        - 若缺少本地工具则给出明确失败原因（不静默跳过）。
    """
    assert shutil.which("ffmpeg") is not None, "缺少 ffmpeg，无法运行集成测试"
    assert shutil.which("ffprobe") is not None, "缺少 ffprobe，无法运行集成测试"


def _run_ffmpeg(args: list[str]) -> None:
    """
    运行 ffmpeg 生成临时测试视频。

    参数:
        - args: ffmpeg 参数列表。

    功能:
        - 生成失败时直接抛出 AssertionError 并附带 stderr。
    """
    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg 执行失败：{proc.stderr}"


# endregion

# region 单元测试（mock ffprobe）


def test_probe_unit_avg_frame_rate_priority_and_raw_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证 frame_rate 优先取 avg_frame_rate，同时保留两个原始字符串值。

    功能:
        - avg 有效且不同于 r 时，frame_rate 等于 avg，且两者原始值完整保留。
    """
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"placeholder")

    payload = _build_base_probe_payload(
        avg_frame_rate="2997/100",
        r_frame_rate="30/1",
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: payload,
    )

    meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta.frame_rate == "2997/100"
    assert meta.avg_frame_rate == "2997/100"
    assert meta.r_frame_rate == "30/1"
    assert meta.timeline_frame_rate is None
    assert meta.timeline_frame_rate_reason is not None
    assert "无法判断" in meta.timeline_frame_rate_reason
    assert meta.video_stream_index == 0
    assert meta.audio_stream_index == 1
    assert meta.duration_source == "video_stream_duration_ts"
    assert meta.container_duration == "1001/1000"
    assert meta.scan_mode == "disabled"
    assert meta.scan_truncated is False
    assert meta.vfr_status == "unknown"
    assert meta.suspected_vfr is False
    assert meta.deep_vfr_checked is False
    assert meta.scanned_packets == 0
    assert meta.pts_interval_stats is None
    assert meta.audio_sample_rate == 48000
    assert meta.audio_channels == 2
    assert meta.video_start_time == "0/1"
    assert meta.audio_start_time == "107/16000"
    assert any("无法判断" in r for r in meta.vfr_reasons)


def test_probe_unit_fallback_r_frame_rate_when_avg_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证 avg_frame_rate 为 0/0 时 frame_rate 回退 r_frame_rate。

    功能:
        - 确认原始 avg_frame_rate="0/0" 仍被保留。
    """
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"placeholder")

    payload = _build_base_probe_payload(
        avg_frame_rate="0/0",
        r_frame_rate="30000/1001",
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: payload,
    )

    meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta.frame_rate == "30000/1001"
    assert meta.avg_frame_rate == "0/0"
    assert meta.r_frame_rate == "30000/1001"


def test_probe_unit_attached_pic_filter_and_rotation_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证过滤 attached_pic 封面流，并正确提取旋转角度及显示宽高。

    功能:
        - 验证 Display Matrix rotation 优先，tags.rotate 作为回退。
        - 验证包扫描传入正确的全局 stream index，而非写死 v:0。
    """
    video_file = tmp_path / "portrait.mp4"
    video_file.write_bytes(b"placeholder")

    calls: list[list[str]] = []
    meta_payload = _build_base_probe_payload(
        width=1920,
        height=1080,
        has_attached_pic=True,
        side_data_list=[{"side_data_type": "Display Matrix", "rotation": -90}],
        tags={"rotate": "180"},
    )
    packets_payload = {
        "packets": [{"pts": i * 1001, "pts_time": f"{i * 1001 / 30000:.6f}"} for i in range(6)]
    }

    def fake_ffprobe(args: list[str], timeout: float) -> dict[str, Any]:
        calls.append(args)
        if "-show_streams" in args:
            return meta_payload
        return packets_payload

    monkeypatch.setattr("davinci_ai_cut.video_probe.probe._run_ffprobe_json", fake_ffprobe)

    meta = probe_video(video_file)
    assert meta.width == 1920
    assert meta.height == 1080
    assert meta.rotation == -90
    assert meta.display_width == 1080
    assert meta.display_height == 1920
    assert meta.video_codec == "h264"
    assert meta.deep_vfr_checked is True
    assert meta.scanned_packets == 6
    assert meta.suspected_vfr is False
    # 验证未解码（不包含 -show_frames），且选对了主视频流全局索引 1
    assert "-show_frames" not in calls[1]
    assert calls[1][calls[1].index("-select_streams") + 1] == "1"
    assert "-read_intervals" not in calls[1]

    # 测试 tags.rotate 回退
    fallback_payload = _build_base_probe_payload(width=1280, height=720, tags={"rotate": "90"})
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: fallback_payload,
    )
    meta_fallback = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta_fallback.rotation == 90
    assert meta_fallback.display_width == 720
    assert meta_fallback.display_height == 1280


def test_probe_unit_bframe_pts_sorted_and_max_packets_trim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证 B 帧解码乱序及 max_packets 截断下不误判 VFR。

    功能:
        - 按 PTS 排序消除负间隔；截断时剔除末尾 has_b_frames 个重排空洞点。
    """
    video_file = tmp_path / "bframe.mp4"
    video_file.write_bytes(b"placeholder")

    meta_payload = _build_base_probe_payload(has_b_frames=2)
    # 模拟真实截断：请求 max_packets + 1 = 7 个包并读到 7 个（第 7 个为哨兵包），
    # 仅分析前 6 个解码顺序包（含提前出现的 6006，缺 4004 和 5005）
    truncated_packets = {
        "packets": [
            {"pts": 0},
            {"pts": 3003},
            {"pts": 1001},
            {"pts": 2002},
            {"pts": 6006},
            {"pts": 4004},
            {"pts": 5005},
        ]
    }
    captured_args: list[list[str]] = []

    def fake_ffprobe(args: list[str], timeout: float) -> dict[str, Any]:
        captured_args.append(args)
        if "-show_streams" in args:
            return meta_payload
        return truncated_packets

    monkeypatch.setattr("davinci_ai_cut.video_probe.probe._run_ffprobe_json", fake_ffprobe)

    meta = probe_video(video_file, config=ProbeConfig(max_packets=6))
    assert meta.suspected_vfr is False
    assert meta.scanned_packets == 6
    assert meta.pts_interval_stats is not None
    assert meta.pts_interval_stats.valid_pts_count == 6
    # 确认截断且 has_b_frames=2 时剔除了末尾 2 个重排点 -> 4 个 PTS -> 3 个正间隔
    assert meta.pts_interval_stats.interval_count == 3
    assert "-read_intervals" in captured_args[1]
    assert "%+#7" in captured_args[1]


@pytest.mark.parametrize(
    ("total_packets", "has_b_frames", "max_packets", "expected_scanned", "expected_intervals"),
    [
        # 总包数 < max_packets：不截断、不剔除
        (5, 2, 6, 5, 4),
        (5, 0, 6, 5, 4),
        # 总包数 == max_packets：不截断、不剔除 has_b_frames 个点
        (6, 2, 6, 6, 5),
        (6, 0, 6, 6, 5),
        # 总包数 > max_packets：确认截断，仅保留前 6 包；仅在有 B 帧时剔除末尾 2 点
        (7, 2, 6, 6, 3),
        (7, 0, 6, 6, 5),
        # 默认全量扫描：不传 -read_intervals，不截断
        (6, 2, None, 6, 5),
    ],
)
def test_probe_unit_max_packets_truncation_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    total_packets: int,
    has_b_frames: int,
    max_packets: int | None,
    expected_scanned: int,
    expected_intervals: int,
) -> None:
    """
    验证基于 max_packets + 1 哨兵包的截断判断在所有边界组合下均准确。

    功能:
        - 覆盖总包数 < / == / > max_packets、有/无 B 帧及默认全量扫描。
        - 总包数 == max_packets 时不再误判截断或剔除末尾 has_b_frames 个 PTS 点。
    """
    video_file = tmp_path / "exact_limit.mp4"
    video_file.write_bytes(b"placeholder")

    meta_payload = _build_base_probe_payload(has_b_frames=has_b_frames)
    all_packets = {"packets": [{"pts": i * 1001} for i in range(total_packets)]}
    captured_args: list[list[str]] = []

    def fake_ffprobe(args: list[str], timeout: float) -> dict[str, Any]:
        captured_args.append(args)
        return meta_payload if "-show_streams" in args else all_packets

    monkeypatch.setattr("davinci_ai_cut.video_probe.probe._run_ffprobe_json", fake_ffprobe)

    meta = probe_video(video_file, config=ProbeConfig(max_packets=max_packets))
    assert meta.scanned_packets == expected_scanned
    assert meta.pts_interval_stats is not None
    assert meta.pts_interval_stats.valid_pts_count == expected_scanned
    assert (
        meta.pts_interval_stats.analyzed_pts_count + meta.pts_interval_stats.dropped_tail_pts_count
        == meta.pts_interval_stats.valid_pts_count
    )
    assert meta.pts_interval_stats.interval_count == expected_intervals
    assert meta.vfr_status == "cfr"
    if max_packets is None:
        assert meta.scan_mode == "full"
        assert meta.scan_truncated is False
        assert "-read_intervals" not in captured_args[1]
    else:
        assert "-read_intervals" in captured_args[1]
        assert f"%+#{max_packets + 1}" in captured_args[1]
        is_trunc = total_packets > max_packets
        assert meta.scan_truncated is is_trunc
        assert meta.scan_mode == ("sampled" if is_trunc else "full")
        if is_trunc:
            assert any("仅代表已分析区间" in r for r in meta.vfr_reasons)


def test_probe_unit_d1_d2_bframe_trim_and_min_pts_on_analyzed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    回归测试（D1/D2）：截断含 B 帧时必须剔除尾部，并按实际参与统计的 PTS 数校验 min_pts_count。

    功能:
        - D1: max_packets=3/4 且 has_b_frames=2 时不得跳过剔除或误判 vfr / 输出缺乏依据帧率。
        - 剔除量上限不超过有效 PTS 总数（valid=3, has_b_frames=5 -> dropped=3, analyzed=0）。
        - D2: min_pts_count=6, valid=6, analyzed=4 时返回 unknown 且 timeline_frame_rate=None。
        - 流头 VFR 异常证据不因深度样本不足而静默丢失。
        - 重复 PTS 但 analyzed < min_pts_count 时优先返回 unknown 并附注重复时间戳。
    """
    video_file = tmp_path / "d1d2.mp4"
    video_file.write_bytes(b"placeholder")

    # 1. D1: 4 包且 has_b_frames=2，含截断空洞 6006，必须剔除 2 点 -> analyzed=2 -> unknown
    meta_bf2 = _build_base_probe_payload(has_b_frames=2)
    pkts_gap = {"packets": [{"pts": x} for x in (0, 3003, 1001, 6006, 2002)]}
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_bf2 if "-show_streams" in args else pkts_gap,
    )
    m_d1 = probe_video(video_file, config=ProbeConfig(max_packets=4))
    assert m_d1.scan_mode == "sampled"
    assert m_d1.scan_truncated is True
    assert m_d1.vfr_status == "unknown"
    assert m_d1.timeline_frame_rate is None
    assert m_d1.pts_interval_stats is not None
    assert m_d1.pts_interval_stats.valid_pts_count == 4
    assert m_d1.pts_interval_stats.dropped_tail_pts_count == 2
    assert m_d1.pts_interval_stats.analyzed_pts_count == 2
    assert any("实际参与统计的 PTS 数量为 2" in r for r in m_d1.vfr_reasons)

    # 2. 剔除量不得超过有效 PTS 总数（valid=3, has_b_frames=5）
    meta_bf5 = _build_base_probe_payload(has_b_frames=5)
    pkts_4 = {"packets": [{"pts": i * 1001} for i in range(4)]}
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_bf5 if "-show_streams" in args else pkts_4,
    )
    m_cap = probe_video(video_file, config=ProbeConfig(max_packets=3))
    assert m_cap.pts_interval_stats is not None
    assert m_cap.pts_interval_stats.valid_pts_count == 3
    assert m_cap.pts_interval_stats.dropped_tail_pts_count == 3
    assert m_cap.pts_interval_stats.analyzed_pts_count == 0
    assert m_cap.vfr_status == "unknown"
    assert m_cap.timeline_frame_rate is None

    # 3. D2: min_pts_count=6, valid=6, 剔除后 analyzed=4 < 6 -> unknown & timeline_frame_rate=None
    pkts_7 = {"packets": [{"pts": i * 1001} for i in range(7)]}
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_bf2 if "-show_streams" in args else pkts_7,
    )
    m_d2 = probe_video(video_file, config=ProbeConfig(max_packets=6, min_pts_count=6))
    assert m_d2.vfr_status == "unknown"
    assert m_d2.timeline_frame_rate is None
    assert m_d2.pts_interval_stats is not None
    assert m_d2.pts_interval_stats.valid_pts_count == 6
    assert m_d2.pts_interval_stats.dropped_tail_pts_count == 2
    assert m_d2.pts_interval_stats.analyzed_pts_count == 4
    assert any("少于最小要求 6" in r for r in m_d2.vfr_reasons)

    # 4. 流头异常证据不得因深度检测样本不足而静默丢失
    meta_bad_hdr = _build_base_probe_payload(
        has_b_frames=2,
        avg_frame_rate="20/1",
        r_frame_rate="30/1",
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_bad_hdr if "-show_streams" in args else pkts_gap,
    )
    m_hdr = probe_video(video_file, config=ProbeConfig(max_packets=4))
    assert m_hdr.vfr_status == "vfr"
    assert m_hdr.suspected_vfr is True
    assert m_hdr.timeline_frame_rate is None
    assert any("流头帧率不一致" in r for r in m_hdr.vfr_reasons)
    assert any("无法判断" in r for r in m_hdr.vfr_reasons)

    # 5. 重复 PTS 且 analyzed < min_pts_count 时优先返回 unknown 并附注重复时间戳
    meta_bf0 = _build_base_probe_payload(has_b_frames=0)
    pkts_dup = {"packets": [{"pts": 0}, {"pts": 0}, {"pts": 1001}]}
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_bf0 if "-show_streams" in args else pkts_dup,
    )
    m_dup = probe_video(video_file, config=ProbeConfig(min_pts_count=4))
    assert m_dup.vfr_status == "unknown"
    assert m_dup.timeline_frame_rate is None
    assert any("重复时间戳" in r for r in m_dup.vfr_reasons)


def test_probe_unit_d4_stream_selection_and_indices(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    回归测试（D4）：确定性优先选择 default 流并严格输出全局 stream index。

    功能:
        - 视频排除 attached_pic 后优先第一个 default=1；多条 default 按顺序选第一条。
        - 音频优先第一个 default=1；无 default 时回退第一条有效音频流。
    """
    video_file = tmp_path / "streams.mkv"
    video_file.write_bytes(b"placeholder")

    multi_payload = {
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "width": 640,
                "height": 360,
                "disposition": {"attached_pic": 1, "default": 1},
            },
            {
                "index": 1,
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1280,
                "height": 720,
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "time_base": "1/600",
                "duration_ts": 600,
                "disposition": {"attached_pic": 0, "default": 0},
            },
            {
                "index": 2,
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "time_base": "1/600",
                "duration_ts": 600,
                "disposition": {"attached_pic": 0, "default": 1},
            },
            {
                "index": 3,
                "codec_type": "video",
                "codec_name": "prores",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "time_base": "1/600",
                "duration_ts": 600,
                "disposition": {"attached_pic": 0, "default": 1},
            },
            {
                "index": 4,
                "codec_type": "audio",
                "codec_name": "mp3",
                "sample_rate": "44100",
                "channels": 1,
                "disposition": {"default": 0},
            },
            {
                "index": 5,
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
                "disposition": {"default": 1},
            },
            {
                "index": 6,
                "codec_type": "audio",
                "codec_name": "flac",
                "sample_rate": "96000",
                "channels": 2,
                "disposition": {"default": 1},
            },
        ],
        "format": {"duration": "1.000000"},
    }
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: multi_payload,
    )
    meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta.video_stream_index == 2
    assert meta.video_codec == "hevc"
    assert meta.audio_stream_index == 5
    assert meta.audio_codec == "aac"
    assert meta.audio_sample_rate == 48000
    assert meta.audio_channels == 2

    # 无 default 标记时回退第一条有效视频/音频流
    for stream in multi_payload["streams"]:
        stream["disposition"]["default"] = 0
    meta_fb = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta_fb.video_stream_index == 1
    assert meta_fb.video_codec == "h264"
    assert meta_fb.audio_stream_index == 4
    assert meta_fb.audio_codec == "mp3"


def test_probe_unit_d5_d6_duration_sources_and_bool_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    回归测试（D5/D6）：校验 duration_source 三种来源、container_duration 与 bool/非法字符串防护。

    功能:
        - duration_ts=True 不得被误认为 1，应回退到 video_stream.duration。
        - video_stream.duration 缺失时回退 format.duration。
        - width/index 为 bool 时抛出 InputMediaError；has_b_frames/attached_pic="N/A" 安全处理。
    """
    video_file = tmp_path / "dur.mp4"
    video_file.write_bytes(b"placeholder")

    # 1. duration_ts=True 必须跳过 -> 回退 video_stream_duration
    p_stream = _build_base_probe_payload()
    p_stream["streams"][0]["duration_ts"] = True
    p_stream["streams"][0]["duration"] = "2.500000"
    p_stream["streams"][0]["has_b_frames"] = "N/A"
    p_stream["streams"][0]["disposition"]["attached_pic"] = "N/A"
    p_stream["streams"][0]["disposition"]["default"] = "N/A"
    p_stream["format"]["duration"] = "2.600000"
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: p_stream,
    )
    m_stream = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert m_stream.duration == "5/2"
    assert m_stream.duration_source == "video_stream_duration"
    assert m_stream.container_duration == "13/5"

    # 2. 流级 duration 均无效 -> 回退 format_duration
    p_fmt = _build_base_probe_payload()
    p_fmt["streams"][0].pop("duration_ts")
    p_fmt["streams"][0]["duration"] = "N/A"
    p_fmt["format"]["duration"] = "3.25"
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: p_fmt,
    )
    m_fmt = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert m_fmt.duration == "13/4"
    assert m_fmt.duration_source == "format_duration"
    assert m_fmt.container_duration == "13/4"

    # 3. width=True、video.index=True、audio.index=True 必须报错
    p_bad_w = _build_base_probe_payload(width=True)  # type: ignore[arg-type]
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: p_bad_w,
    )
    with pytest.raises(InputMediaError, match="分辨率"):
        probe_video(video_file, config=ProbeConfig(deep_vfr=False))

    p_bad_vi = _build_base_probe_payload(video_index=True)  # type: ignore[arg-type]
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: p_bad_vi,
    )
    with pytest.raises(InputMediaError, match="主视频流缺少有效的 index"):
        probe_video(video_file, config=ProbeConfig(deep_vfr=False))

    p_bad_ai = _build_base_probe_payload()
    p_bad_ai["streams"][1]["index"] = True
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: p_bad_ai,
    )
    with pytest.raises(InputMediaError, match="主音频流缺少有效的 index"):
        probe_video(video_file, config=ProbeConfig(deep_vfr=False))


def test_probe_unit_coded_size_and_pixel_format(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证 coded_width、coded_height 与 pixel_format 提取及缺失回退 None。

    功能:
        - 确认 width/height 语义保持不变，同时正确输出宏块对齐编码宽高与像素格式。
    """
    video_file = tmp_path / "coded_pix.mp4"
    video_file.write_bytes(b"placeholder")

    payload = _build_base_probe_payload(
        width=1920,
        height=1080,
        coded_width=1920,
        coded_height=1088,
        pix_fmt="yuv420p10le",
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: payload,
    )
    meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta.width == 1920
    assert meta.height == 1080
    assert meta.coded_width == 1920
    assert meta.coded_height == 1088
    assert meta.pixel_format == "yuv420p10le"

    missing_payload = _build_base_probe_payload(
        coded_width=None,
        coded_height=None,
        pix_fmt=None,
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: missing_payload,
    )
    meta_missing = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta_missing.coded_width is None
    assert meta_missing.coded_height is None
    assert meta_missing.pixel_format is None


def test_probe_unit_detects_vfr_by_header_and_pts_and_duplicates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证流头帧率偏差、PTS 间隔抖动（pts_time 回退）及重复 PTS 均可触发 VFR。

    功能:
        - 检查 suspected_vfr 与 vfr_reasons 内容。
    """
    video_file = tmp_path / "vfr.mp4"
    video_file.write_bytes(b"placeholder")

    # 1. 流头偏差触发
    header_payload = _build_base_probe_payload(avg_frame_rate="24/1", r_frame_rate="30/1")
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: header_payload,
    )
    header_meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert header_meta.vfr_status == "vfr"
    assert header_meta.suspected_vfr is True
    assert any("流头帧率不一致" in r for r in header_meta.vfr_reasons)

    # 2. 无整型 pts 时回退 pts_time，检测抖动与重复 PTS
    pts_payload = _build_base_probe_payload()
    bad_packets = {
        "packets": [
            {"pts_time": "0.000000"},
            {"pts_time": "0.033333"},
            {"pts_time": "0.033333"},
            {"pts_time": "0.066667"},
            {"pts_time": "0.166667"},
            {"pts_time": "0.200000"},
        ]
    }

    def fake_ffprobe(args: list[str], timeout: float) -> dict[str, Any]:
        return pts_payload if "-show_streams" in args else bad_packets

    monkeypatch.setattr("davinci_ai_cut.video_probe.probe._run_ffprobe_json", fake_ffprobe)
    pts_meta = probe_video(video_file)
    assert pts_meta.vfr_status == "vfr"
    assert pts_meta.suspected_vfr is True
    assert pts_meta.pts_interval_stats is not None
    assert pts_meta.pts_interval_stats.time_base is None
    assert pts_meta.pts_interval_stats.duplicate_pts_count == 1
    assert any("重复时间戳" in r for r in pts_meta.vfr_reasons)
    assert any("明显可变帧率" in r for r in pts_meta.vfr_reasons)


def test_probe_unit_mild_jitter_19_20_21_ticks_and_severe_contrast(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证 1/600 时间基下 19/20/21 格轻微抖动与 20/40 格明显 VFR 的区分。

    功能:
        - 确认 19/20/21 格归为 mild_jitter（suspected_vfr=False）、输出准确分布并归类为 30/1。
        - 确认 20/40 格混杂归为 vfr（suspected_vfr=True）。
    """
    video_file = tmp_path / "jitter.mp4"
    video_file.write_bytes(b"placeholder")

    meta_payload = _build_base_probe_payload(
        avg_frame_rate="30/1",
        r_frame_rate="30/1",
        time_base="1/600",
    )
    deltas = [20, 20, 20, 19, 20, 21, 20, 20, 19, 20, 21, 20]
    pts_values = [0]
    for step in deltas:
        pts_values.append(pts_values[-1] + step)
    packets_mild = {"packets": [{"pts": val} for val in pts_values]}

    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_payload if "-show_streams" in args else packets_mild,
    )

    mild_meta = probe_video(video_file)
    assert mild_meta.vfr_status == "mild_jitter"
    assert mild_meta.suspected_vfr is False
    assert mild_meta.timeline_frame_rate == "30/1"
    assert mild_meta.timeline_frame_rate_reason is None
    assert any("轻微帧间隔抖动" in r for r in mild_meta.vfr_reasons)

    stats = mild_meta.pts_interval_stats
    assert stats is not None
    assert stats.time_base == "1/600"
    assert stats.valid_pts_count == 13
    assert stats.missing_pts_count == 0
    assert stats.interval_count == 12
    assert stats.min_interval == "19/600"
    assert stats.median_interval == "1/30"
    assert stats.max_interval == "7/200"
    assert stats.max_deviation_ratio == "1/20"
    assert stats.mild_outlier_count == 4
    assert stats.severe_outlier_count == 0
    assert stats.unique_interval_count == 3
    assert stats.distribution_truncated is False
    assert [(b.ticks, b.interval, b.count, b.ratio) for b in stats.distribution] == [
        (19, "19/600", 2, "1/6"),
        (20, "1/30", 8, "2/3"),
        (21, "7/200", 2, "1/6"),
    ]

    # 对照：20 与 40 格（偏差 100%）必须归为明显 VFR
    severe_deltas = [20, 20, 40, 20, 40, 20, 20]
    severe_pts = [0]
    for step in severe_deltas:
        severe_pts.append(severe_pts[-1] + step)
    packets_severe = {"packets": [{"pts": val} for val in severe_pts]}
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_payload if "-show_streams" in args else packets_severe,
    )
    severe_meta = probe_video(video_file)
    assert severe_meta.vfr_status == "vfr"
    assert severe_meta.suspected_vfr is True
    assert severe_meta.pts_interval_stats is not None
    assert severe_meta.pts_interval_stats.severe_outlier_count == 2


def test_probe_unit_pts_unknown_and_timeline_fps_null_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证 PTS 缺失/过少标明 unknown，以及无主导或非标帧率时 timeline_frame_rate 为 None。

    功能:
        - 覆盖 0 包、PTS 缺失超限、有效 PTS < 3、流头异常优先于 unknown、非标与混帧场景。
    """
    video_file = tmp_path / "unknown.mp4"
    video_file.write_bytes(b"placeholder")

    meta_payload = _build_base_probe_payload(
        avg_frame_rate="30/1",
        r_frame_rate="30/1",
        time_base="1/600",
    )

    # 1. 仅 2 个有效 PTS
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: (
            meta_payload if "-show_streams" in args else {"packets": [{"pts": 0}, {"pts": 20}]}
        ),
    )
    few_meta = probe_video(video_file)
    assert few_meta.vfr_status == "unknown"
    assert few_meta.suspected_vfr is False
    assert few_meta.timeline_frame_rate is None
    assert few_meta.timeline_frame_rate_reason is not None
    assert "无法判断" in few_meta.timeline_frame_rate_reason
    assert any("无法判断" in r for r in few_meta.vfr_reasons)

    # 2. PTS 缺失比例超过默认 10%
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: (
            meta_payload
            if "-show_streams" in args
            else {"packets": [{"pts": 0}, {"pts": 20}, {"pts": 40}, {}, {}]}
        ),
    )
    miss_meta = probe_video(video_file)
    assert miss_meta.vfr_status == "unknown"
    assert miss_meta.timeline_frame_rate is None
    assert miss_meta.timeline_frame_rate_reason is not None
    assert "PTS 缺失" in miss_meta.timeline_frame_rate_reason
    assert miss_meta.pts_interval_stats is not None
    assert miss_meta.pts_interval_stats.missing_pts_count == 2
    assert any("PTS 缺失" in r for r in miss_meta.vfr_reasons)

    # 3. 0 个数据包
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: meta_payload if "-show_streams" in args else {"packets": []},
    )
    empty_meta = probe_video(video_file)
    assert empty_meta.vfr_status == "unknown"
    assert empty_meta.timeline_frame_rate is None
    assert empty_meta.timeline_frame_rate_reason is not None
    assert "未读取到任何视频数据包" in empty_meta.timeline_frame_rate_reason
    assert any("未读取到任何视频数据包" in r for r in empty_meta.vfr_reasons)

    # 4. 流头已明显不一致且 PTS 不足时仍保留 vfr
    bad_header = _build_base_probe_payload(avg_frame_rate="20/1", r_frame_rate="30/1")
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: bad_header if "-show_streams" in args else {"packets": [{"pts": 0}]},
    )
    header_win = probe_video(video_file)
    assert header_win.vfr_status == "vfr"
    assert header_win.suspected_vfr is True
    assert any("流头帧率不一致" in r for r in header_win.vfr_reasons)
    assert any("无法判断" in r for r in header_win.vfr_reasons)

    # 5. 非标固定帧率 15fps -> cfr 但 timeline_frame_rate 为 None
    fps15_payload = _build_base_probe_payload(
        avg_frame_rate="15/1",
        r_frame_rate="15/1",
        time_base="1/600",
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: (
            fps15_payload
            if "-show_streams" in args
            else {"packets": [{"pts": i * 40} for i in range(6)]}
        ),
    )
    fps15_meta = probe_video(video_file)
    assert fps15_meta.vfr_status == "cfr"
    assert fps15_meta.timeline_frame_rate is None
    assert fps15_meta.timeline_frame_rate_reason is not None
    assert "偏离所有标准时间线帧率" in fps15_meta.timeline_frame_rate_reason

    # 6. 3 种间隔各占 1/3（无主导间隔）且验证分布截断
    tri_pts = [0, 20, 40, 70, 100, 160, 220]
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: (
            meta_payload
            if "-show_streams" in args
            else {"packets": [{"pts": val} for val in tri_pts]}
        ),
    )
    tri_meta = probe_video(video_file, config=ProbeConfig(max_distribution_bins=2))
    assert tri_meta.timeline_frame_rate is None
    assert tri_meta.timeline_frame_rate_reason is not None
    assert "占比" in tri_meta.timeline_frame_rate_reason
    assert tri_meta.pts_interval_stats is not None
    assert tri_meta.pts_interval_stats.unique_interval_count == 3
    assert tri_meta.pts_interval_stats.distribution_truncated is True
    assert len(tri_meta.pts_interval_stats.distribution) == 2


def test_probe_unit_audio_fields_and_negative_start_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证音频采样率、声道数及负起始时间精确解析。

    功能:
        - 验证有音频与无音频两种情况下字段输出准确。
    """
    video_file = tmp_path / "audio_meta.mp4"
    video_file.write_bytes(b"placeholder")

    neg_payload = _build_base_probe_payload(
        video_start_pts=-1001,
        audio_start_pts=None,
        audio_start_time="0.0125",
        audio_sample_rate="44100",
        audio_channels=1,
    )
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: neg_payload,
    )
    meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta.video_start_time == "-1001/30000"
    assert meta.audio_sample_rate == 44100
    assert meta.audio_channels == 1
    assert meta.audio_start_time == "1/80"

    no_audio_payload = _build_base_probe_payload(has_audio=False)
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: no_audio_payload,
    )
    meta_no_audio = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    assert meta_no_audio.audio_sample_rate is None
    assert meta_no_audio.audio_channels is None
    assert meta_no_audio.audio_start_time is None


def test_probe_unit_error_cases_and_overwrite_protection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    验证参数校验、缺失文件、无视频流、ffprobe 异常与输出防覆盖保护。

    功能:
        - 确认所有异常场景均抛出明确领域异常。
    """
    missing = tmp_path / "missing.mp4"
    with pytest.raises(InputMediaError, match="不存在"):
        probe_video(missing)

    with pytest.raises(InputMediaError, match="不是文件"):
        probe_video(tmp_path)

    video_file = tmp_path / "ok.mp4"
    video_file.write_bytes(b"placeholder")

    with pytest.raises(InputMediaError, match="max_packets"):
        probe_video(video_file, config=ProbeConfig(max_packets=0))
    with pytest.raises(InputMediaError, match="timeout"):
        probe_video(video_file, config=ProbeConfig(timeout=0))
    with pytest.raises(InputMediaError, match="vfr_ratio_threshold"):
        probe_video(video_file, config=ProbeConfig(vfr_ratio_threshold=-0.1))
    with pytest.raises(InputMediaError, match="severe_vfr_threshold"):
        probe_video(
            video_file,
            config=ProbeConfig(mild_jitter_threshold=0.1, severe_vfr_threshold=0.05),
        )
    with pytest.raises(InputMediaError, match="min_pts_count"):
        probe_video(video_file, config=ProbeConfig(min_pts_count=2))
    with pytest.raises(InputMediaError, match="max_missing_pts_ratio"):
        probe_video(video_file, config=ProbeConfig(max_missing_pts_ratio=1.2))
    with pytest.raises(InputMediaError, match="max_distribution_bins"):
        probe_video(video_file, config=ProbeConfig(max_distribution_bins=0))
    with pytest.raises(InputMediaError, match="dominant_interval_min_ratio"):
        probe_video(video_file, config=ProbeConfig(dominant_interval_min_ratio=0.0))

    # 无视频流
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: {"streams": [{"codec_type": "audio", "codec_name": "aac"}]},
    )
    with pytest.raises(InputMediaError, match="未找到有效视频流"):
        probe_video(video_file)

    # 帧率均无效
    bad_fps_payload = _build_base_probe_payload(avg_frame_rate="0/0", r_frame_rate="0/0")
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: bad_fps_payload,
    )
    with pytest.raises(InputMediaError, match="avg_frame_rate 和 r_frame_rate"):
        probe_video(video_file, config=ProbeConfig(deep_vfr=False))

    # 拒绝输出覆盖输入或已有文件
    valid_payload = _build_base_probe_payload()
    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe._run_ffprobe_json",
        lambda args, timeout: valid_payload,
    )
    meta = probe_video(video_file, config=ProbeConfig(deep_vfr=False))
    with pytest.raises(OutputConflictError, match="禁止覆盖原始素材"):
        write_probe_output(meta, output_path=video_file, input_path=video_file, overwrite=True)

    out_json = tmp_path / "report.json"
    written = write_probe_output(meta, output_path=out_json, input_path=video_file)
    assert json.loads(written.read_text(encoding="utf-8"))["video_codec"] == "h264"
    with pytest.raises(OutputConflictError, match="已存在"):
        write_probe_output(meta, output_path=out_json, input_path=video_file, overwrite=False)
    write_probe_output(meta, output_path=out_json, input_path=video_file, overwrite=True)


def test_run_ffprobe_json_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    验证 _run_ffprobe_json 对工具缺失、超时、非零退出码及非法 JSON 的处理。

    功能:
        - 确认统一抛出 ExternalToolError。
    """
    monkeypatch.setattr("davinci_ai_cut.video_probe.probe.shutil.which", lambda _: None)
    with pytest.raises(ExternalToolError, match="未在 PATH 中找到 ffprobe"):
        _run_ffprobe_json(["a.mp4"], timeout=5.0)

    monkeypatch.setattr("davinci_ai_cut.video_probe.probe.shutil.which", lambda _: "/bin/ffprobe")

    def raise_timeout(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="ffprobe", timeout=1)

    monkeypatch.setattr("davinci_ai_cut.video_probe.probe.subprocess.run", raise_timeout)
    with pytest.raises(ExternalToolError, match="超时"):
        _run_ffprobe_json(["a.mp4"], timeout=1.0)

    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=["ffprobe"], returncode=1, stdout="", stderr="Invalid data"
        ),
    )
    with pytest.raises(ExternalToolError, match="Invalid data"):
        _run_ffprobe_json(["a.mp4"], timeout=5.0)

    monkeypatch.setattr(
        "davinci_ai_cut.video_probe.probe.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=["ffprobe"], returncode=0, stdout="{bad-json", stderr=""
        ),
    )
    with pytest.raises(ExternalToolError, match="不是合法 JSON"):
        _run_ffprobe_json(["a.mp4"], timeout=5.0)


# endregion

# region 集成测试（真实 ffmpeg / ffprobe）


def test_probe_integration_bframe_cfr_with_audio(tmp_path: Path) -> None:
    """
    集成测试：带 B 帧的固定帧率 H.264 + AAC 视频不被误判为 VFR。

    功能:
        - 默认全包扫描检测所有数据包（不解码），验证精确分数帧率与音频信息。
        - 同时验证 --max-packets 截断保护与 --no-deep-vfr 关闭开关。
    """
    _require_ffmpeg_tools()
    sample = tmp_path / "bframe_cfr.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=30000/1001:duration=1.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-bf",
            "2",
            "-c:a",
            "aac",
            "-shortest",
            str(sample),
        ]
    )

    meta = probe_video(sample)
    assert meta.width == 320
    assert meta.height == 180
    assert meta.coded_width is not None and meta.coded_width >= 320
    assert meta.coded_height is not None and meta.coded_height >= 180
    assert meta.pixel_format == "yuv420p"
    assert meta.rotation == 0
    assert meta.display_width == 320
    assert meta.display_height == 180
    assert meta.frame_rate == "30000/1001"
    assert meta.timeline_frame_rate == "30000/1001"
    assert meta.timeline_frame_rate_reason is None
    assert meta.avg_frame_rate == "30000/1001"
    assert meta.r_frame_rate == "30000/1001"
    assert meta.video_codec == "h264"
    assert meta.has_audio is True
    assert meta.audio_codec == "aac"
    assert meta.audio_sample_rate == 48000
    assert meta.audio_channels == 1
    assert meta.vfr_status == "cfr"
    assert meta.deep_vfr_checked is True
    assert meta.scanned_packets >= 25
    assert meta.suspected_vfr is False
    assert meta.pts_interval_stats is not None
    assert meta.pts_interval_stats.distribution[0].interval == "1001/30000"
    assert meta.vfr_reasons == []

    # 限制数据包数量（触发 B 帧截断边界）仍不误判
    limited = probe_video(sample, config=ProbeConfig(max_packets=6))
    assert limited.deep_vfr_checked is True
    assert limited.scanned_packets == 6
    assert limited.suspected_vfr is False


@pytest.mark.parametrize("bf_value", [2, 0])
def test_probe_integration_max_packets_truncation_boundaries(
    tmp_path: Path,
    bf_value: int,
) -> None:
    """
    集成测试：在真实 ffmpeg/ffprobe 生成的有/无 B 帧视频上验证 --max-packets 边界。

    功能:
        - 验证默认全量扫描、总包数 < max_packets、总包数 == max_packets 均不截断不剔除。
        - 验证总包数 > max_packets 时真正触发截断，且仅在存在 B 帧时剔除末尾重排点。
    """
    _require_ffmpeg_tools()
    sample = tmp_path / f"boundary_bf{bf_value}.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=30000/1001:duration=0.3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-bf",
            str(bf_value),
            str(sample),
        ]
    )

    # 默认全量扫描得到真实总包数与间隔数
    full_meta = probe_video(sample)
    total = full_meta.scanned_packets
    assert total >= 8
    assert full_meta.pts_interval_stats is not None
    assert full_meta.pts_interval_stats.interval_count == total - 1
    assert full_meta.vfr_status == "cfr"

    # 总包数 < max_packets：不截断
    gt_meta = probe_video(sample, config=ProbeConfig(max_packets=total + 1))
    assert gt_meta.scanned_packets == total
    assert gt_meta.pts_interval_stats is not None
    assert gt_meta.pts_interval_stats.interval_count == total - 1
    assert gt_meta.vfr_status == "cfr"

    # 总包数 == max_packets：不截断，即使有 B 帧也不剔除末尾重排点
    eq_meta = probe_video(sample, config=ProbeConfig(max_packets=total))
    assert eq_meta.scanned_packets == total
    assert eq_meta.pts_interval_stats is not None
    assert eq_meta.pts_interval_stats.interval_count == total - 1
    assert eq_meta.vfr_status == "cfr"

    # 总包数 > max_packets：确认截断，仅分析前 total - 1 包；有 B 帧时剔除末尾重排点
    lt_meta = probe_video(sample, config=ProbeConfig(max_packets=total - 1))
    assert lt_meta.scanned_packets == total - 1
    assert lt_meta.pts_interval_stats is not None
    expected_lt_intervals = (total - 1) - bf_value - 1 if bf_value > 0 else (total - 1) - 1
    assert lt_meta.pts_interval_stats.interval_count == expected_lt_intervals
    assert lt_meta.vfr_status == "cfr"


@pytest.mark.parametrize(
    ("encoder", "extra_args", "name"),
    [
        ("libx264", ["-x264-params", "bframes=4:b-adapt=0:b-pyramid=normal"], "h264_bf4"),
        (
            "libx265",
            ["-x265-params", "log-level=none:bframes=4:b-adapt=0:b-pyramid=1"],
            "hevc_bf4",
        ),
    ],
)
def test_probe_integration_multilevel_bframe_cut_boundaries(
    tmp_path: Path,
    encoder: str,
    extra_args: list[str],
    name: str,
) -> None:
    """
    集成测试：多级/金字塔 B 帧（libx264 / libx265）在不同 max_packets 截断边界下的行为。

    功能:
        - 编码器不可用时直接失败（pytest.fail），不得静默跳过。
        - 验证 cut=3/4（剔除后剩余不足 3 点）返回 unknown 且 timeline_frame_rate=None。
        - 验证 cut>=5 与全量扫描准确返回 cfr 和 30000/1001，且恒满足 analyzed + dropped == valid。
    """
    _require_ffmpeg_tools()
    enc_proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        check=False,
    )
    if encoder not in enc_proc.stdout:
        pytest.fail(f"本机 ffmpeg 缺少编码器 {encoder}，无法完成多级 B 帧回归测试。")

    sample = tmp_path / f"{name}.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=30000/1001:duration=1.0",
            "-c:v",
            encoder,
            "-pix_fmt",
            "yuv420p",
            *extra_args,
            str(sample),
        ]
    )

    for cut in (3, 4):
        meta = probe_video(sample, config=ProbeConfig(max_packets=cut))
        assert meta.scan_mode == "sampled"
        assert meta.scan_truncated is True
        assert meta.vfr_status == "unknown"
        assert meta.timeline_frame_rate is None
        assert meta.pts_interval_stats is not None
        stats = meta.pts_interval_stats
        assert stats.dropped_tail_pts_count == 2
        assert stats.analyzed_pts_count + stats.dropped_tail_pts_count == stats.valid_pts_count

    for cut in (5, 6, 10):
        meta = probe_video(sample, config=ProbeConfig(max_packets=cut))
        assert meta.scan_mode == "sampled"
        assert meta.scan_truncated is True
        assert meta.vfr_status == "cfr"
        assert meta.timeline_frame_rate == "30000/1001"
        assert meta.pts_interval_stats is not None
        stats = meta.pts_interval_stats
        assert stats.analyzed_pts_count + stats.dropped_tail_pts_count == stats.valid_pts_count

    full = probe_video(sample)
    assert full.scan_mode == "full"
    assert full.scan_truncated is False
    assert full.vfr_status == "cfr"
    assert full.timeline_frame_rate == "30000/1001"
    assert full.pts_interval_stats is not None
    assert full.pts_interval_stats.dropped_tail_pts_count == 0


def test_probe_integration_multitrack_default_audio_selection(tmp_path: Path) -> None:
    """
    集成测试：多音轨 MKV 视频确定性优先选中 default 音轨并输出全局 stream index。

    功能:
        - 轨 1（a:0）为非 default 44100Hz 单声道，轨 2（a:1）为 default 48000Hz 立体声。
        - 确认 audio_stream_index == 2、audio_sample_rate == 48000、audio_channels == 2。
    """
    _require_ffmpeg_tools()
    sample = tmp_path / "multitrack.mkv"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=size=160x90:rate=25:duration=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:sample_rate=48000:duration=0.5",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map",
            "2:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a:0",
            "aac",
            "-ac:a:0",
            "1",
            "-c:a:1",
            "aac",
            "-ac:a:1",
            "2",
            "-disposition:a:0",
            "0",
            "-disposition:a:1",
            "default",
            str(sample),
        ]
    )

    meta = probe_video(sample)
    assert meta.video_stream_index == 0
    assert meta.audio_stream_index == 2
    assert meta.audio_sample_rate == 48000
    assert meta.audio_channels == 2
    assert meta.vfr_status == "cfr"
    assert meta.timeline_frame_rate == "25/1"


def test_probe_integration_portrait_rotation_and_no_audio(tmp_path: Path) -> None:
    """
    集成测试：无音频竖屏旋转元数据素材（Display Matrix -90°）。

    功能:
        - 验证物理宽高保持编码值，rotation 为 -90，显示宽高正确交换。
    """
    _require_ffmpeg_tools()
    base = tmp_path / "base.mp4"
    rotated = tmp_path / "portrait_rotated.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=25:duration=0.6",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(base),
        ]
    )
    _run_ffmpeg(
        [
            "-display_rotation:v:0",
            "-90",
            "-i",
            str(base),
            "-c",
            "copy",
            str(rotated),
        ]
    )

    meta = probe_video(rotated)
    assert meta.width == 320
    assert meta.height == 180
    assert meta.rotation == -90
    assert meta.display_width == 180
    assert meta.display_height == 320
    assert meta.has_audio is False
    assert meta.audio_codec is None
    assert meta.audio_sample_rate is None
    assert meta.audio_channels is None
    assert meta.audio_start_time is None
    assert meta.timeline_frame_rate == "25/1"
    assert meta.timeline_frame_rate_reason is None
    assert meta.vfr_status == "cfr"
    assert meta.suspected_vfr is False


def test_probe_integration_detects_real_vfr_video(tmp_path: Path) -> None:
    """
    集成测试：构造帧间隔明显变化的可变帧率视频，验证深度 VFR 检测生效。

    功能:
        - 使用 setpts 生成变时间间隔的 MKV 文件并确认 suspected_vfr 为 True。
    """
    _require_ffmpeg_tools()
    vfr_file = tmp_path / "vfr_sample.mkv"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=30:duration=1.0",
            "-vf",
            "setpts='if(lt(N,15), N/(30*TB), (15/(30*TB)) + (N-15)/(10*TB))'",
            "-fps_mode",
            "passthrough",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(vfr_file),
        ]
    )

    meta = probe_video(vfr_file)
    assert meta.deep_vfr_checked is True
    assert meta.scanned_packets == 30
    assert meta.vfr_status == "vfr"
    assert meta.suspected_vfr is True
    assert meta.vfr_reasons


def test_probe_integration_cli_and_module_and_corrupted_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    集成测试：验证 CLI 子命令 probe、独立模块入口及损坏文件错误退出。

    功能:
        - 检查 --no-deep-vfr 与 JSON 文件输出；确认损坏文件返回退出码 1。
    """
    _require_ffmpeg_tools()
    sample = tmp_path / "cli_sample.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=size=160x90:rate=25:duration=0.4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(sample),
        ]
    )

    # 统一 CLI 子命令 probe + 关闭深度检测
    code = cli_main(["probe", str(sample), "--no-deep-vfr"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["deep_vfr_checked"] is False
    assert payload["scanned_packets"] == 0
    assert payload["frame_rate"] == "25/1"
    assert payload["timeline_frame_rate"] is None
    assert payload["timeline_frame_rate_reason"] is not None
    assert "无法判断" in payload["timeline_frame_rate_reason"]
    assert payload["vfr_status"] == "unknown"
    assert payload["pts_interval_stats"] is None

    # 独立模块运行并写入文件
    report = tmp_path / "out" / "probe.json"
    code_mod = probe_main_module.main([str(sample), "--output", str(report)])
    captured_mod = capsys.readouterr()
    assert code_mod == 0
    assert "已写入探测报告" in captured_mod.err
    assert json.loads(report.read_text(encoding="utf-8"))["deep_vfr_checked"] is True

    # 损坏文件
    corrupted = tmp_path / "corrupted.mp4"
    corrupted.write_text("not a valid video file", encoding="utf-8")
    code_bad = cli_main(["probe", str(corrupted)])
    captured_bad = capsys.readouterr()
    assert code_bad == 1
    assert "错误：" in captured_bad.err


# endregion
