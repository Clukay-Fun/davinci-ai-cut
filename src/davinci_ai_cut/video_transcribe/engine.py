"""
描述: 单一 SenseVoice INT8（Python sherpa-onnx==2.0.1）本地离线推理引擎封装。
主要功能:
    - 校验显式模型目录（--model-dir 优先于环境变量），绝不硬编码个人路径、绝不自动下载。
    - 计算模型必需文件 SHA256，单次运行仅加载一次 recognizer 并跨分段复用。
    - 保留原始 text / tokens / timestamps / durations 状态，不对缺失结束时间做伪造。
    - 对每段输出执行结构异常审计（数量不一致、非有限数、倒退、重复、越界、空 token、多字符）。
"""

from __future__ import annotations

import array
import hashlib
import math
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from davinci_ai_cut.common.errors import DavinciAiCutError, InputMediaError
from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.video_transcribe.models import (
    QUANTIZATION_UNIT,
    ChunkTokenRaw,
    EngineInfo,
    TranscribeConfig,
    quantize_seconds_to_fraction,
    serialize_raw_float,
)

# region 常量与模型路径校验

MODEL_DIR_ENV_VAR = "DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR"
REQUIRED_MODEL_FILES: tuple[str, ...] = ("model.int8.onnx", "tokens.txt")
_TAG_PATTERN = re.compile(r"^<\|.*\|>$")


@dataclass(frozen=True)
class RawRecognitionResult:
    """
    单个分段推理后的原始结果包装对象（便于 fake recognizer 测试注入）。

    参数:
        - text: 原始识别文本。
        - tokens: 原始 token 字符串列表。
        - timestamps: 原始浮点时间戳列表（秒）。
        - durations: 原生 durations 列表（本模型常为空）。

    功能:
        - 与 sherpa_onnx stream.result 解耦，保持接口清晰可测试。
    """

    text: str
    tokens: list[str]
    timestamps: list[float]
    durations: list[float]


def _sha256_file(path: Path) -> str:
    """
    分块计算文件 SHA256 摘要。

    参数:
        - path: 文件路径。

    功能:
        - 返回小写十六进制摘要。
    """
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_and_validate_model_dir(explicit_model_dir: str | None) -> tuple[Path, dict[str, str]]:
    """
    解析并校验本地 SenseVoice 模型目录及必需文件。

    参数:
        - explicit_model_dir: CLI 显式传入的 --model-dir；None 时读取环境变量。

    功能:
        - 禁止硬编码用户私人路径、禁止自动联网下载或覆盖模型。
        - 校验目录存在及 model.int8.onnx、tokens.txt 存在且非空，并计算 SHA256。
    """
    raw_dir = explicit_model_dir or os.environ.get(MODEL_DIR_ENV_VAR)
    if not raw_dir or not str(raw_dir).strip():
        raise InputMediaError(
            f"未指定 SenseVoice 模型目录：请传入 --model-dir 或设置环境变量 {MODEL_DIR_ENV_VAR}。"
        )
    model_dir = Path(raw_dir).expanduser().resolve()
    if not model_dir.exists():
        raise InputMediaError(f"SenseVoice 模型目录不存在：{model_dir}")
    if not model_dir.is_dir():
        raise InputMediaError(f"SenseVoice 模型路径不是目录：{model_dir}")

    hashes: dict[str, str] = {}
    for filename in REQUIRED_MODEL_FILES:
        file_path = model_dir / filename
        if not file_path.exists() or not file_path.is_file():
            raise InputMediaError(
                f"SenseVoice 模型目录缺少必需文件：{filename}（目录：{model_dir}）"
            )
        if file_path.stat().st_size == 0:
            raise InputMediaError(f"SenseVoice 模型文件为空：{filename}（目录：{model_dir}）")
        hashes[filename] = _sha256_file(file_path)

    return model_dir, hashes


# endregion

# region SenseVoice 引擎封装


class SenseVoiceEngine:
    """
    单一 SenseVoice INT8 本地 CPU 推理引擎封装。

    参数:
        - model_dir: 已校验的本地模型目录。
        - model_hashes: 必需模型文件 SHA256 字典。
        - config: 转录配置（使用 language、num_threads，固定 provider="cpu"、use_itn=False）。
        - recognizer_factory: 可选测试注入工厂，默认创建真实 sherpa_onnx.OfflineRecognizer。

    功能:
        - 确保单次转录最多加载一次模型并复用同一个 recognizer 实例。
    """

    def __init__(
        self,
        model_dir: Path,
        model_hashes: dict[str, str],
        config: TranscribeConfig,
        recognizer_factory: Callable[[Path, TranscribeConfig], Any] | None = None,
    ) -> None:
        self.model_dir = model_dir
        self.model_hashes = model_hashes
        self.config = config
        self._recognizer_factory = recognizer_factory
        self._recognizer: Any | None = None
        self.model_loaded = False
        self.model_load_ms: float | None = None
        self.backend_version = self._detect_backend_version()

    def _detect_backend_version(self) -> str:
        """
        检测当前运行环境 sherpa_onnx 版本号。

        功能:
            - 使用自定义 fake factory 且未安装或无法读取版本时安全回退 "unknown"。
        """
        try:
            import sherpa_onnx

            return str(getattr(sherpa_onnx, "__version__", "unknown"))
        except Exception:
            return "unknown"

    def ensure_loaded(self) -> None:
        """
        按需加载一次模型；已加载时直接复用。

        功能:
            - 失败时抛出 DavinciAiCutError 并附带清晰中文提示。
        """
        if self._recognizer is not None:
            return
        t0 = time.perf_counter()
        try:
            if self._recognizer_factory is not None:
                self._recognizer = self._recognizer_factory(self.model_dir, self.config)
            else:
                import sherpa_onnx

                self.backend_version = str(getattr(sherpa_onnx, "__version__", "unknown"))
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(self.model_dir / "model.int8.onnx"),
                    tokens=str(self.model_dir / "tokens.txt"),
                    num_threads=self.config.num_threads,
                    sample_rate=16_000,
                    feature_dim=80,
                    decoding_method="greedy_search",
                    debug=False,
                    provider="cpu",
                    language=self.config.language,
                    use_itn=False,
                )
        except DavinciAiCutError:
            raise
        except Exception as exc:
            raise DavinciAiCutError(f"SenseVoice 模型加载失败：{exc}") from exc
        self.model_load_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        self.model_loaded = True

    def decode_samples(
        self,
        samples: array.array[float],
        sample_rate: int,
    ) -> tuple[RawRecognitionResult, float]:
        """
        对单个音频切片执行 CPU 推理并返回原始结果与耗时。

        参数:
            - samples: 归一化 float32 样点切片。
            - sample_rate: 采样率（Hz，应为 16000）。

        功能:
            - 复用已加载的 recognizer，不重复加载模型。
        """
        self.ensure_loaded()
        assert self._recognizer is not None
        t0 = time.perf_counter()
        try:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sample_rate, samples)
            self._recognizer.decode_stream(stream)
            res = stream.result
            raw = RawRecognitionResult(
                text=str(getattr(res, "text", "")),
                tokens=list(getattr(res, "tokens", [])),
                timestamps=list(getattr(res, "timestamps", [])),
                durations=list(getattr(res, "durations", [])),
            )
        except DavinciAiCutError:
            raise
        except Exception as exc:
            raise DavinciAiCutError(f"SenseVoice 推理失败：{exc}") from exc
        infer_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return raw, infer_ms

    def to_engine_info(self) -> EngineInfo:
        """
        导出不含个人绝对路径的引擎元数据对象。

        功能:
            - model_id 仅保留模型目录末级名称，防止泄露本机用户路径。
        """
        return EngineInfo(
            name="sensevoice",
            backend="sherpa-onnx",
            backend_version=self.backend_version,
            model_id=self.model_dir.name,
            model_files_sha256=dict(self.model_hashes),
            provider="cpu",
            language=self.config.language,
            num_threads=self.config.num_threads,
            use_itn=False,
            model_loaded=self.model_loaded,
            model_load_ms=self.model_load_ms,
        )


# endregion

# region 分段输出结构审计


def audit_chunk_result(
    raw: RawRecognitionResult,
    *,
    input_start_time: Fraction,
    input_duration: Fraction,
) -> tuple[list[ChunkTokenRaw], list[str], bool]:
    """
    审计单个分段的原始 token 与 timestamps，保留原始值并标识异常（约束 C04）。

    参数:
        - raw: RawRecognitionResult 原始推理结果。
        - input_start_time: 该分段实际送入模型的 WAV 相对起点（含填充，Fraction 秒）。
        - input_duration: 该分段实际输入时长（Fraction 秒）。

    功能:
        - 检查：token 与 timestamp 数量不一致、非有限值（NaN/Infinity）、缺失时间戳、
          时间戳倒退、重复时间戳、越界（< 0 或 > input_duration）、空 token、多字符 token、
          原生 durations 为空。
        - 绝不伪造 native_end_time，绝不将无效时间戳转换为 0。
        - 返回 (chunk_raw_tokens, warnings, has_severe_timestamp_error)。
    """
    warnings: list[str] = []
    has_severe_error = False

    n_tokens = len(raw.tokens)
    n_ts = len(raw.timestamps)
    if n_tokens != n_ts:
        has_severe_error = True
        warnings.append(
            f"token 与 timestamp 数量不一致：tokens={n_tokens}，timestamps={n_ts}；"
            "缺失时间戳已标记为 null。"
        )

    if not raw.durations:
        warnings.append("原生 durations 字段为空，不生成伪造的 token 结束时间。")

    raw_tokens: list[ChunkTokenRaw] = []
    prev_valid_ts: Fraction | None = None

    for idx in range(n_tokens):
        tok_text = raw.tokens[idx]
        # 剔除语言/情绪/事件特殊标签不丢弃审计；若模型返回 <|...|> 则标记为 special_tag
        is_special_tag = bool(_TAG_PATTERN.match(tok_text))
        clean_text = tok_text.replace("▁", "").strip()
        is_empty = len(clean_text) == 0 and not is_special_tag
        is_multi_char = (not is_special_tag) and len(clean_text) > 1

        flags: list[str] = []
        if is_special_tag:
            flags.append("special_tag")
        if is_empty:
            flags.append("empty_token")
        if is_multi_char:
            flags.append("multi_char_token")
            warnings.append(f"检测到多字符 token[{idx}]={tok_text!r}，未伪造逐字插值时间。")
        if not raw.durations:
            flags.append("missing_native_end_time")

        if idx >= n_ts:
            flags.append("missing_timestamp")
            has_severe_error = True
            raw_tokens.append(
                ChunkTokenRaw(
                    raw_index=idx,
                    text=tok_text,
                    native_timestamp_raw=None,
                    native_timestamp=None,
                    native_end_time=None,
                    wav_relative_time=None,
                    is_multi_char=is_multi_char,
                    is_empty=is_empty or is_special_tag,
                    flags=flags,
                )
            )
            continue

        raw_val = raw.timestamps[idx]
        serialized_raw = serialize_raw_float(raw_val)
        if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
            flags.append("non_finite_timestamp")
            has_severe_error = True
            warnings.append(f"token[{idx}]={tok_text!r} 时间戳类型非法：{serialized_raw!r}。")
            q_ts = None
        elif not math.isfinite(float(raw_val)):
            flags.append("non_finite_timestamp")
            has_severe_error = True
            warnings.append(f"token[{idx}]={tok_text!r} 时间戳为非有限值：{serialized_raw!r}。")
            q_ts = None
        else:
            q_ts = quantize_seconds_to_fraction(raw_val)

        wav_rel: Fraction | None = None
        if q_ts is not None:
            if q_ts < 0 or q_ts > input_duration:
                flags.append("out_of_chunk_bounds")
                has_severe_error = True
                warnings.append(
                    f"token[{idx}]={tok_text!r} 时间戳 {format_fraction(q_ts)} 秒"
                    f"超出分段范围 [0, {format_fraction(input_duration)}]。"
                )
            if prev_valid_ts is not None:
                if q_ts < prev_valid_ts:
                    flags.append("timestamp_regression")
                    has_severe_error = True
                    warnings.append(
                        f"token[{idx}]={tok_text!r} 时间戳倒退："
                        f"{format_fraction(q_ts)} < {format_fraction(prev_valid_ts)}。"
                    )
                elif q_ts == prev_valid_ts:
                    flags.append("duplicate_timestamp")
                    warnings.append(
                        f"token[{idx}]={tok_text!r} 与前一项存在重复时间戳"
                        f" {format_fraction(q_ts)}。"
                    )
            if "out_of_chunk_bounds" not in flags and "timestamp_regression" not in flags:
                wav_rel = input_start_time + q_ts
                prev_valid_ts = q_ts
            elif "out_of_chunk_bounds" not in flags:
                # 倒退项保留 None 供下游阻断使用，同时原始值仍保存在 native_timestamp_raw
                wav_rel = None
            else:
                wav_rel = None

        raw_tokens.append(
            ChunkTokenRaw(
                raw_index=idx,
                text=tok_text,
                native_timestamp_raw=serialized_raw,
                native_timestamp=format_fraction(q_ts) if q_ts is not None else None,
                native_end_time=None,
                wav_relative_time=format_fraction(wav_rel) if wav_rel is not None else None,
                is_multi_char=is_multi_char,
                is_empty=is_empty or is_special_tag,
                flags=flags,
            )
        )

    if n_ts > n_tokens:
        warnings.append(f"存在 {n_ts - n_tokens} 个多余时间戳无对应 token。")

    return raw_tokens, warnings, has_severe_error


def get_quantization_label() -> str:
    """
    返回时间戳浮点到 Fraction 的量化精度说明标签。

    功能:
        - 明确标注属于微秒定标量化转换，而非无舍入误差转换。
    """
    return f"microsecond_quantized({QUANTIZATION_UNIT}s)"


# endregion
