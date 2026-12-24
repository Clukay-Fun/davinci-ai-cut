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
    avg_frame_rate: str = "30000/1001",
    r_frame_rate: str = "30000/1001",
    side_data_list: list[dict[str, Any]] | None = None,
    tags: dict[str, Any] | None = None,
    has_audio: bool = True,
    has_attached_pic: bool = False,
    has_b_frames: int = 0,
    video_index: int = 0,
) -> dict[str, Any]:
    """
    构造用于单元测试的模拟 ffprobe 元数据 JSON 字典。

    功能:
        - 按需组合封面流、视频流、旋转元数据及音频流。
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
        "time_base": "1/30000",
        "duration_ts": 30030,
        "duration": "1.001000",
        "has_b_frames": has_b_frames,
        "disposition": {"attached_pic": 0},
    }
    if side_data_list is not None:
        video_stream["side_data_list"] = side_data_list
    if tags is not None:
        video_stream["tags"] = tags
    streams.append(video_stream)

    if has_audio:
        streams.append(
            {
                "index": video_index + 1,
                "codec_type": "audio",
                "codec_name": "aac",
            }
        )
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
    assert meta.suspected_vfr is False
    assert meta.deep_vfr_checked is False
    assert meta.scanned_packets == 0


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
    # 模拟解码顺序截断：包含提前出现的 6006，缺少 4004 和 5005
    truncated_packets = {
        "packets": [
            {"pts": 0},
            {"pts": 3003},
            {"pts": 1001},
            {"pts": 2002},
            {"pts": 6006},
            {"pts": 4004},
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
    assert "-read_intervals" in captured_args[1]
    assert "%+#6" in captured_args[1]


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
    assert pts_meta.suspected_vfr is True
    assert any("重复时间戳" in r for r in pts_meta.vfr_reasons)
    assert any("PTS 间隔抖动" in r for r in pts_meta.vfr_reasons)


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
    assert meta.rotation == 0
    assert meta.display_width == 320
    assert meta.display_height == 180
    assert meta.frame_rate == "30000/1001"
    assert meta.avg_frame_rate == "30000/1001"
    assert meta.r_frame_rate == "30000/1001"
    assert meta.video_codec == "h264"
    assert meta.has_audio is True
    assert meta.audio_codec == "aac"
    assert meta.deep_vfr_checked is True
    assert meta.scanned_packets >= 25
    assert meta.suspected_vfr is False
    assert meta.vfr_reasons == []

    # 限制数据包数量（触发 B 帧截断边界）仍不误判
    limited = probe_video(sample, config=ProbeConfig(max_packets=6))
    assert limited.deep_vfr_checked is True
    assert limited.scanned_packets == 6
    assert limited.suspected_vfr is False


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
