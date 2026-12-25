"""
描述: video_transcribe 音频提取、WAV 规格校验与文件安全（C06）测试。
主要功能:
    - 覆盖正常提取、多音轨显式选择、无音轨、FFmpeg 失败、损坏输入、空音频、
      中文与空格路径、临时文件清理、源文件保护（路径/符号链接/硬链接）及采样规格校验。
"""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from davinci_ai_cut.common.errors import (
    ExternalToolError,
    InputMediaError,
    OutputConflictError,
)
from davinci_ai_cut.video_probe import probe_video
from davinci_ai_cut.video_transcribe.audio import (
    atomic_write_text,
    ensure_safe_output_path,
    extract_audio_to_wav,
    inspect_and_validate_wav,
    managed_temp_wav,
    read_wav_pcm16_float32,
)

# region 辅助函数


def _require_ffmpeg() -> None:
    """检查本地 ffmpeg 与 ffprobe 是否可用。"""
    assert shutil.which("ffmpeg") is not None, "缺少 ffmpeg"
    assert shutil.which("ffprobe") is not None, "缺少 ffprobe"


def _run_ffmpeg(args: list[str]) -> None:
    """运行 ffmpeg 生成临时测试媒体。"""
    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg 执行失败：{proc.stderr}"


def _write_wav(path: Path, sr: int, ch: int, sw: int, frames: bytes) -> None:
    """写入指定规格 WAV 文件用于异常校验测试。"""
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(sw)
        wf.setframerate(sr)
        wf.writeframes(frames)


def _estimate_zero_crossing_freq(samples: list[float], sample_rate: int) -> float:
    """估算单音正弦信号频率，用于验证多音轨选流是否正确。"""
    crossings = sum(1 for i in range(1, len(samples)) if samples[i - 1] <= 0.0 < samples[i])
    duration = len(samples) / sample_rate
    return crossings / duration if duration > 0 else 0.0


# endregion

# region 音频提取与规格校验测试


def test_extract_audio_normal_and_chinese_space_path(tmp_path: Path) -> None:
    """
    验证含中文与空格路径的正常视频音频提取、规格校验及源文件不被修改。
    """
    _require_ffmpeg()
    src_dir = tmp_path / "测试 素材 目录"
    src_dir.mkdir()
    src = src_dir / "口播 样本 01.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=25:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src),
        ]
    )
    src_sha_before = hashlib.sha256(src.read_bytes()).hexdigest()
    meta = probe_video(src)
    assert meta.audio_stream_index is not None

    temp_wav_path: Path | None = None
    with managed_temp_wav() as wav:
        temp_wav_path = wav
        extract_audio_to_wav(src, meta.audio_stream_index, wav)
        sr, ch, sw, count, dur = inspect_and_validate_wav(wav)
        assert sr == 16_000
        assert ch == 1
        assert sw == 2
        assert count > 15_000
        assert float(dur) == pytest.approx(1.0, abs=0.05)
        samples, read_sr = read_wav_pcm16_float32(wav)
        assert read_sr == 16_000
        assert len(samples) == count

    assert temp_wav_path is not None and not temp_wav_path.exists()
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_sha_before


def test_extract_audio_multi_track_explicit_default(tmp_path: Path) -> None:
    """
    验证多音轨视频严格按 video_probe 返回的全局 audio_stream_index 提取（非默认首音轨）。
    """
    _require_ffmpeg()
    src = tmp_path / "multi_audio.mkv"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=25:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=300:sample_rate=48000:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:sample_rate=48000:duration=1",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-disposition:a:0",
            "0",
            "-disposition:a:1",
            "default",
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            str(src),
        ]
    )
    meta = probe_video(src)
    assert meta.audio_stream_index == 2

    with managed_temp_wav() as wav:
        extract_audio_to_wav(src, meta.audio_stream_index, wav)
        samples, sr = read_wav_pcm16_float32(wav)
        freq = _estimate_zero_crossing_freq(list(samples), sr)
        assert 950.0 <= freq <= 1050.0


def test_extract_audio_errors_and_temp_cleanup(tmp_path: Path) -> None:
    """
    验证损坏输入、无音轨与 ffmpeg 失败时抛出明确异常且临时目录被清理。
    """
    _require_ffmpeg()
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"not a valid video file")
    with pytest.raises(ExternalToolError):
        extract_audio_to_wav(corrupt, 1, tmp_path / "out.wav")

    no_audio = tmp_path / "no_audio.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=25:d=0.5",
            "-c:v",
            "libx264",
            str(no_audio),
        ]
    )
    recorded_tmp: Path | None = None
    with pytest.raises(ExternalToolError), managed_temp_wav() as wav:
        recorded_tmp = wav
        extract_audio_to_wav(no_audio, 1, wav)
    assert recorded_tmp is not None and not recorded_tmp.parent.exists()


def test_extract_audio_invalid_stream_index_and_missing_ffmpeg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证非法流索引与缺失 ffmpeg 的错误处理。"""
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    with pytest.raises(InputMediaError):
        extract_audio_to_wav(src, -1, tmp_path / "o.wav")
    with pytest.raises(InputMediaError):
        extract_audio_to_wav(src, True, tmp_path / "o.wav")  # type: ignore[arg-type]

    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(ExternalToolError, match="ffmpeg"):
        extract_audio_to_wav(src, 0, tmp_path / "o.wav")


def test_inspect_wav_rejects_bad_specs_and_empty_audio(tmp_path: Path) -> None:
    """验证空音频、错误采样率/声道/位宽及损坏 WAV 被严格拒绝。"""
    empty_wav = tmp_path / "empty.wav"
    _write_wav(empty_wav, 16_000, 1, 2, b"")
    with pytest.raises(InputMediaError, match="空音频"):
        inspect_and_validate_wav(empty_wav)

    bad_sr = tmp_path / "bad_sr.wav"
    _write_wav(bad_sr, 48_000, 1, 2, struct.pack("<h", 0))
    with pytest.raises(InputMediaError, match="采样率"):
        inspect_and_validate_wav(bad_sr)

    bad_ch = tmp_path / "bad_ch.wav"
    _write_wav(bad_ch, 16_000, 2, 2, struct.pack("<hh", 0, 0))
    with pytest.raises(InputMediaError, match="声道数"):
        inspect_and_validate_wav(bad_ch)

    bad_width = tmp_path / "bad_width.wav"
    _write_wav(bad_width, 16_000, 1, 1, b"\x80")
    with pytest.raises(InputMediaError, match="位宽"):
        inspect_and_validate_wav(bad_width)

    bad_data = tmp_path / "broken.wav"
    bad_data.write_bytes(b"RIFFbad")
    with pytest.raises(InputMediaError, match="损坏"):
        inspect_and_validate_wav(bad_data)

    # 校验正常非空采样准确计算 Fraction 时长与浮点数范围
    good = tmp_path / "good.wav"
    pcm = struct.pack(
        "<160h",
        *[int(round(0.5 * 32767 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(160)],
    )
    _write_wav(good, 16_000, 1, 2, pcm)
    _sr, _ch, _sw, count, dur = inspect_and_validate_wav(good)
    assert count == 160
    assert str(dur) == "1/100"


# endregion

# region 约束 C06：文件安全与防覆盖测试


def test_output_safety_blocks_source_symlink_hardlink_even_with_overwrite(tmp_path: Path) -> None:
    """
    验证即使开启 --overwrite，也绝对禁止覆盖源文件、符号链接或硬链接实体（约束 C06）。
    """
    src = tmp_path / "source.mp4"
    src.write_bytes(b"original-media-bytes")

    # 1. 同路径（含相对/规范化差异）
    with pytest.raises(OutputConflictError):
        ensure_safe_output_path(tmp_path / "." / "source.mp4", src, overwrite=True)

    # 2. 符号链接指向源文件
    symlink_dst = tmp_path / "link_to_src.json"
    symlink_dst.symlink_to(src)
    with pytest.raises(OutputConflictError):
        ensure_safe_output_path(symlink_dst, src, overwrite=True)

    # 3. 硬链接指向源文件（同一 inode）
    hardlink_dst = tmp_path / "hardlink_to_src.json"
    os.link(src, hardlink_dst)
    with pytest.raises(OutputConflictError):
        ensure_safe_output_path(hardlink_dst, src, overwrite=True)

    # 4. 普通已有文件默认拒绝覆盖，开启 overwrite 后原子替换
    other = tmp_path / "report.json"
    other.write_text('{"old": true}', encoding="utf-8")
    with pytest.raises(OutputConflictError):
        atomic_write_text(other, '{"new": true}', src, overwrite=False)
    saved = atomic_write_text(other, '{"new": true}', src, overwrite=True)
    assert saved.read_text(encoding="utf-8") == '{"new": true}'

    # 源文件始终未受任何影响
    assert src.read_bytes() == b"original-media-bytes"


def test_output_safety_rejects_dangling_symlink_without_overwrite(tmp_path: Path) -> None:
    """验证无 --overwrite 时拒绝覆盖已有悬空符号链接。"""
    src = tmp_path / "source.mp4"
    src.write_bytes(b"media")
    dangling = tmp_path / "dangling.json"
    dangling.symlink_to(tmp_path / "not_exist.json")
    with pytest.raises(OutputConflictError):
        ensure_safe_output_path(dangling, src, overwrite=False)


# endregion
