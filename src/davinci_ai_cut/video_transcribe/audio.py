"""
描述: 统一基准音频提取、WAV 规格校验、PCM 采样读取与安全文件输出工具。
主要功能:
    - 使用全局 audio_stream_index 调用 ffmpeg 提取 16kHz 单声道 PCM16 WAV（shell=False）。
    - 严禁启用 aresample=async=1:first_pts=0。
    - 校验 WAV 采样率、声道数、位宽与非空采样数，使用 Fraction 计算精确时长。
    - 提供受控临时目录管理（成功或失败后均清理）。
    - 提供加强版源文件防覆盖校验（规范化路径、符号链接、hardlink/samefile）。
"""

from __future__ import annotations

import array
import os
import shutil
import struct
import subprocess
import tempfile
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.errors import (
    ExternalToolError,
    InputMediaError,
    OutputConflictError,
)

# region 常量定义

TARGET_SAMPLE_RATE = 16_000
TARGET_CHANNELS = 1
TARGET_SAMPLE_WIDTH_BYTES = 2

# endregion

# region 安全文件输出校验


def ensure_safe_output_path(
    output_path: str | Path,
    input_path: str | Path,
    overwrite: bool = False,
) -> Path:
    """
    校验输出路径安全性，杜绝覆盖输入素材或未经授权覆盖已有文件（约束 C06）。

    参数:
        - output_path: 目标输出文件路径。
        - input_path: 原始输入媒体文件路径。
        - overwrite: 是否允许覆盖已存在的非输入文件，默认 False。

    功能:
        - 规范化路径相等时拒绝（即使指定 --overwrite）。
        - 目标路径是符号链接且解析后指向源文件时拒绝（即使指定 --overwrite）。
        - 目标文件已存在且与源文件为同一文件实体（os.path.samefile，含硬链接）时拒绝
          （即使指定 --overwrite）。
        - 目标文件或悬空符号链接已存在且 overwrite=False 时拒绝。
    """
    src_raw = Path(input_path).expanduser()
    src = src_raw.resolve()
    dst_raw = Path(output_path).expanduser()
    dst = dst_raw.resolve()

    if dst == src:
        raise OutputConflictError("输出路径与输入素材指向同一路径，严禁覆盖原始素材。")

    for candidate in (dst_raw, dst):
        if candidate.exists() and src.exists():
            try:
                if os.path.samefile(src, candidate):
                    raise OutputConflictError(
                        "输出路径与输入素材指向同一文件实体（可能为硬链接或别名），"
                        "严禁覆盖原始素材。"
                    )
            except OSError:
                pass

    if (dst_raw.exists() or dst_raw.is_symlink()) and not overwrite:
        raise OutputConflictError(f"输出文件已存在：{dst_raw}（如需覆盖请显式传入 --overwrite）。")

    return dst_raw


def atomic_write_text(
    output_path: str | Path,
    content: str,
    input_path: str | Path,
    overwrite: bool = False,
) -> Path:
    """
    经安全校验后以同目录临时文件原子写入 UTF-8 文本文件。

    参数:
        - output_path: 目标文件路径。
        - content: 完整文本内容。
        - input_path: 原始输入媒体路径（防覆盖校验）。
        - overwrite: 是否允许覆盖已有非输入文件。

    功能:
        - 先调用 ensure_safe_output_path，再创建父目录并通过 os.replace 原子落盘。
        - 写盘失败时清理临时文件，不遗留半截输出。
    """
    dst = ensure_safe_output_path(output_path, input_path, overwrite=overwrite)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".dac_tmp_", suffix=".json", dir=str(dst.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        # 替换前再次复核同文件实体保护，缩小竞态窗口
        ensure_safe_output_path(dst, input_path, overwrite=overwrite)
        os.replace(tmp_path, dst)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return dst.resolve()


# endregion

# region 音频提取与读取


@contextmanager
def managed_temp_wav(prefix: str = "davinci_ai_cut_asr_") -> Iterator[Path]:
    """
    在受控临时目录中分配临时 WAV 文件路径，退出时自动清理。

    参数:
        - prefix: 临时目录名前缀。

    功能:
        - 无论成功或异常均清理临时目录与提取的 WAV 文件。
    """
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp_dir:
        yield Path(tmp_dir) / "audio_16k_mono.wav"


def extract_audio_to_wav(
    input_path: str | Path,
    audio_stream_index: int,
    output_wav: str | Path,
    timeout: float = 60.0,
) -> Path:
    """
    显式映射全局音频流索引提取 16kHz 单声道 PCM16 WAV。

    参数:
        - input_path: 输入视频路径。
        - audio_stream_index: video_probe 选择的全局音频流索引（非负整数）。
        - output_wav: 目标临时 WAV 路径。
        - timeout: ffmpeg 超时秒数。

    功能:
        - 禁用 shell=True，正确处理空格、中文与特殊字符路径。
        - 禁止覆盖输入素材，不使用 aresample=async=1:first_pts=0。
        - 检查工具可用性、退出码及输出文件存在非空。
    """
    if isinstance(audio_stream_index, bool) or audio_stream_index < 0:
        raise InputMediaError(f"非法的音频流索引：{audio_stream_index}")
    if shutil.which("ffmpeg") is None:
        raise ExternalToolError("未在 PATH 中找到 ffmpeg，请先安装 FFmpeg。")

    src = Path(input_path).expanduser().resolve()
    dst = Path(output_wav).expanduser().resolve()
    if dst == src:
        raise OutputConflictError("临时音频输出路径不能与输入视频路径相同。")
    if dst.exists() and src.exists() and os.path.samefile(src, dst):
        raise OutputConflictError("临时音频输出路径与输入视频为同一文件实体。")

    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(src),
        "-map",
        f"0:{audio_stream_index}",
        "-vn",
        "-ac",
        str(TARGET_CHANNELS),
        "-ar",
        str(TARGET_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ExternalToolError(f"ffmpeg 提取音频超时（>{timeout} 秒）。") from exc
    except OSError as exc:
        raise ExternalToolError(f"调用 ffmpeg 失败：{exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"退出码 {proc.returncode}"
        raise ExternalToolError(f"ffmpeg 提取音频失败：{detail}")

    if not dst.exists() or dst.stat().st_size == 0:
        raise InputMediaError("ffmpeg 提取音频后输出文件为空或不存在。")

    return dst


def inspect_and_validate_wav(wav_path: str | Path) -> tuple[int, int, int, int, Fraction]:
    """
    校验提取后的 WAV 文件头并返回精确音频规格与时长。

    参数:
        - wav_path: WAV 文件路径。

    功能:
        - 强制核验采样率为 16000Hz、单声道、16-bit PCM 且采样帧数 > 0。
        - 返回 (sample_rate, channels, sample_width_bytes, sample_count, duration_fraction)。
    """
    path = Path(wav_path)
    if not path.exists() or path.stat().st_size == 0:
        raise InputMediaError(f"音频文件不存在或为空：{path}")

    try:
        with wave.open(str(path), "rb") as wf:
            sample_rate = wf.getframerate()
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_count = wf.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise InputMediaError(f"音频 WAV 文件损坏或无法解析：{exc}") from exc

    if sample_rate != TARGET_SAMPLE_RATE:
        raise InputMediaError(
            f"提取音频采样率不符：期望 {TARGET_SAMPLE_RATE}Hz，实际 {sample_rate}Hz。"
        )
    if channels != TARGET_CHANNELS:
        raise InputMediaError(f"提取音频声道数不符：期望 {TARGET_CHANNELS}，实际 {channels}。")
    if sample_width != TARGET_SAMPLE_WIDTH_BYTES:
        raise InputMediaError(
            f"提取音频位宽不符：期望 {TARGET_SAMPLE_WIDTH_BYTES} 字节 PCM16，"
            f"实际 {sample_width} 字节。"
        )
    if sample_count <= 0:
        raise InputMediaError("提取音频不包含任何有效采样帧（空音频）。")

    return (
        sample_rate,
        channels,
        sample_width,
        sample_count,
        Fraction(sample_count, sample_rate),
    )


def read_wav_pcm16_float32(wav_path: str | Path) -> tuple[array.array[float], int]:
    """
    读取已校验的 16kHz 单声道 PCM16 WAV 为标准库 array('f') 归一化浮点样点。

    参数:
        - wav_path: WAV 文件路径。

    功能:
        - 无需引入 NumPy，直接按小端 int16 归一化至 [-1.0, 1.0)。
        - 校验实际读取字节长度与头文件采样帧数一致。
    """
    sample_rate, _channels, sample_width, sample_count, _dur = inspect_and_validate_wav(wav_path)
    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(sample_count)
    expected_bytes = sample_count * sample_width
    if len(raw) != expected_bytes:
        raise InputMediaError(
            f"WAV 音频数据长度异常：期望 {expected_bytes} 字节，实际读取 {len(raw)} 字节。"
        )
    int_samples = struct.unpack(f"<{sample_count}h", raw)
    float_samples = array.array("f", (sample / 32768.0 for sample in int_samples))
    return float_samples, sample_rate


# endregion
