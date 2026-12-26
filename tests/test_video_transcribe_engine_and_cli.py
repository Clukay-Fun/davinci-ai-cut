"""
描述: video_transcribe 引擎封装、输出契约（C04）、CLI 退出码与回归测试。
主要功能:
    - 使用 fake recognizer 覆盖模型单次加载复用、单字/多字符 token、空 durations、
      数量不一致、倒退、重复、越界、NaN/Infinity、模型加载/推理失败、allow_nan=False。
    - 验证 CLI 退出码约定（0 正常 / 1 参数或错误 / 2 诊断 JSON 不可用），
      验证第一版不支持纯音频及无 --probe-json 参数。
    - 提供受环境变量 DAVINCI_AI_CUT_REAL_MODEL_TEST=1 控制的真实模型可选集成测试。
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from davinci_ai_cut.cli import main as cli_main
from davinci_ai_cut.common.errors import DavinciAiCutError, InputMediaError
from davinci_ai_cut.video_transcribe import (
    SCHEMA_VERSION,
    TranscribeConfig,
    TranscriptUnusableError,
    require_mappable_transcript,
    require_usable_transcript,
    transcribe_video,
)
from davinci_ai_cut.video_transcribe import __main__ as transcribe_cli
from davinci_ai_cut.video_transcribe import transcribe as transcribe_mod
from davinci_ai_cut.video_transcribe.engine import (
    RawRecognitionResult,
    SenseVoiceEngine,
    audit_chunk_result,
    resolve_and_validate_model_dir,
)
from davinci_ai_cut.video_transcribe.speech_regions import (
    FALLBACK_METHOD_FULL_AUDIO,
    PlannedChunk,
)

# region Fake Recognizer 与辅助工具


class _FakeResult:
    """模拟 sherpa_onnx stream.result。"""

    def __init__(
        self,
        text: str,
        tokens: list[str],
        timestamps: list[float],
        durations: list[float],
    ) -> None:
        self.text = text
        self.tokens = tokens
        self.timestamps = timestamps
        self.durations = durations


class _FakeStream:
    """模拟 sherpa_onnx stream。"""

    def __init__(self) -> None:
        self.sample_rate = 0
        self.samples_len = 0
        self.result = _FakeResult("", [], [], [])

    def accept_waveform(self, sample_rate: int, samples: Any) -> None:
        self.sample_rate = sample_rate
        self.samples_len = len(samples)


class _FakeRecognizer:
    """模拟 sherpa_onnx OfflineRecognizer 并记录调用次数。"""

    def __init__(self, script: list[_FakeResult]) -> None:
        self._script = script
        self.decode_calls = 0

    def create_stream(self) -> _FakeStream:
        return _FakeStream()

    def decode_stream(self, stream: _FakeStream) -> None:
        idx = min(self.decode_calls, len(self._script) - 1)
        stream.result = self._script[idx]
        self.decode_calls += 1


def _make_fake_model_dir(base: Path) -> Path:
    """创建包含占位文件的临时模型目录（仅用于 fake recognizer 单元测试）。"""
    mdir = base / "fake-sensevoice-model"
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "model.int8.onnx").write_bytes(b"fake-onnx")
    (mdir / "tokens.txt").write_text("你\n好\n", encoding="utf-8")
    return mdir


def _gen_exact_expr_video(path: Path, *, duration: float, expr: str, sr: int = 16000) -> None:
    """用 ffmpeg aevalsrc 生成精确幅值波形的临时测试视频。"""
    assert shutil.which("ffmpeg") is not None
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=160x120:r=25:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc='{expr}':s={sr}:d={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            str(path.with_suffix(".mkv")),
        ],
        check=True,
    )


def _gen_tone_video(
    path: Path, *, duration: float = 1.0, freq: int = 440, amp: float = 0.5
) -> None:
    """用 ffmpeg 生成带音轨的临时测试视频。"""
    _gen_exact_expr_video(path, duration=duration, expr=f"{amp}*sin(2*PI*{freq}*t)")


# endregion

# region 引擎与输出契约审计测试（C04）


def test_resolve_model_dir_validation_and_env_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证模型目录缺失、空文件与环境变量回退逻辑。"""
    monkeypatch.delenv("DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR", raising=False)
    with pytest.raises(InputMediaError, match="未指定"):
        resolve_and_validate_model_dir(None)

    with pytest.raises(InputMediaError, match="不存在"):
        resolve_and_validate_model_dir(str(tmp_path / "missing"))

    empty_dir = tmp_path / "empty_model"
    empty_dir.mkdir()
    (empty_dir / "model.int8.onnx").write_bytes(b"")
    (empty_dir / "tokens.txt").write_text("x", encoding="utf-8")
    with pytest.raises(InputMediaError, match="为空"):
        resolve_and_validate_model_dir(str(empty_dir))

    valid_dir = _make_fake_model_dir(tmp_path)
    monkeypatch.setenv("DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR", str(valid_dir))
    resolved, hashes = resolve_and_validate_model_dir(None)
    assert resolved == valid_dir.resolve()
    assert "model.int8.onnx" in hashes and "tokens.txt" in hashes


def test_audit_chunk_result_handles_anomalies_and_non_finite_values_c04() -> None:
    """
    验证数量不一致、NaN/Infinity、倒退、重复、越界、空 token、多字符 token 与空 durations。
    """
    raw = RawRecognitionResult(
        text="你AB好",
        tokens=["你", " ", "AB", "好", "界", "尾"],
        timestamps=[0.1, 0.1, float("nan"), 0.05, 5.0],  # 故意少一个时间戳
        durations=[],
    )
    tokens, warns, severe = audit_chunk_result(
        raw,
        input_start_time=Fraction(1, 1),
        input_duration=Fraction(2, 1),
    )
    assert severe is True
    assert any("数量不一致" in w for w in warns)
    assert any("durations 字段为空" in w for w in warns)
    assert len(tokens) == 6
    assert all(t.native_end_time is None for t in tokens)
    assert "duplicate_timestamp" in tokens[1].flags
    assert tokens[1].is_empty is True
    assert tokens[2].is_multi_char is True
    assert tokens[2].native_timestamp_raw == "NaN"
    assert tokens[2].wav_relative_time is None
    assert "non_finite_timestamp" in tokens[2].flags
    assert "timestamp_regression" in tokens[3].flags
    assert tokens[3].wav_relative_time is None
    assert "out_of_chunk_bounds" in tokens[4].flags
    assert tokens[4].wav_relative_time is None
    assert "missing_timestamp" in tokens[5].flags
    assert tokens[5].wav_relative_time is None

    # 无穷值也必须序列化为字符串
    inf_raw = RawRecognitionResult(
        text="甲乙",
        tokens=["甲", "乙"],
        timestamps=[float("inf"), float("-inf")],
        durations=[],
    )
    inf_tokens, _w2, inf_severe = audit_chunk_result(
        inf_raw,
        input_start_time=Fraction(0, 1),
        input_duration=Fraction(1, 1),
    )
    assert inf_severe is True
    assert inf_tokens[0].native_timestamp_raw == "Infinity"
    assert inf_tokens[1].native_timestamp_raw == "-Infinity"


def test_engine_loads_once_and_wraps_errors(tmp_path: Path) -> None:
    """验证模型只加载一次，且加载/推理异常被包装为清晰业务错误。"""
    mdir = _make_fake_model_dir(tmp_path)
    cfg = TranscribeConfig(model_dir=str(mdir))
    load_count = 0

    def factory(_path: Path, _cfg: TranscribeConfig) -> _FakeRecognizer:
        nonlocal load_count
        load_count += 1
        return _FakeRecognizer([_FakeResult("你好", ["你", "好"], [0.1, 0.3], [])])

    eng = SenseVoiceEngine(mdir, {"model.int8.onnx": "a", "tokens.txt": "b"}, cfg, factory)
    import array

    eng.decode_samples(array.array("f", [0.1] * 1600), 16000)
    eng.decode_samples(array.array("f", [0.1] * 1600), 16000)
    assert load_count == 1
    assert eng.model_loaded is True
    assert eng.model_load_ms is not None

    def failing_factory(_path: Path, _cfg: TranscribeConfig) -> Any:
        raise RuntimeError("boom-load")

    bad_eng = SenseVoiceEngine(mdir, {}, cfg, failing_factory)
    with pytest.raises(DavinciAiCutError, match="模型加载失败"):
        bad_eng.ensure_loaded()

    class _FailRec:
        def create_stream(self) -> _FakeStream:
            return _FakeStream()

        def decode_stream(self, _stream: _FakeStream) -> None:
            raise RuntimeError("boom-infer")

    bad_infer = SenseVoiceEngine(mdir, {}, cfg, lambda _p, _c: _FailRec())
    with pytest.raises(DavinciAiCutError, match="推理失败"):
        bad_infer.decode_samples(array.array("f", [0.0] * 1600), 16000)


# endregion

# region 端到端编排（Fake Recognizer）与 CLI 退出码测试


def test_transcribe_video_normal_and_silence_and_unusable_distinction(tmp_path: Path) -> None:
    """
    验证正常转录、全静音空结果以及时间映射/ASR 时间戳两类不可用状态的独立判定（C04）。
    """
    mdir = _make_fake_model_dir(tmp_path)
    cfg = TranscribeConfig(model_dir=str(mdir))

    video = tmp_path / "talk.mkv"
    _gen_tone_video(video, duration=1.0, freq=440, amp=0.5)
    video = video.with_suffix(".mkv")

    load_count = 0

    def normal_factory(_p: Path, _c: TranscribeConfig) -> _FakeRecognizer:
        nonlocal load_count
        load_count += 1
        return _FakeRecognizer([_FakeResult("你好", ["你", "好"], [0.12, 0.36], [])])

    res = transcribe_video(video, config=cfg, recognizer_factory=normal_factory)
    assert res.schema_version == SCHEMA_VERSION
    assert res.text == "你好"
    assert res.usability.status == "usable"
    assert res.usability.usable_for_auto_cut is True
    assert load_count == 1
    assert all(t.native_end_time is None for t in res.tokens)
    # 严格 allow_nan=False
    parsed = json.loads(res.to_json())
    assert parsed["engine"]["use_itn"] is False
    assert parsed["engine"]["model_id"] == mdir.name
    assert str(mdir) not in res.to_json()  # 不泄露模型目录绝对路径
    require_mappable_transcript(res)
    require_usable_transcript(res)

    # 注入 NaN 时间戳：容器映射正常，但 ASR 时间戳不可用 -> unusable_asr_timestamps
    nan_res = transcribe_video(
        video,
        config=cfg,
        recognizer_factory=lambda _p, _c: _FakeRecognizer(
            [_FakeResult("你", ["你"], [math.nan], [])]
        ),
    )
    assert nan_res.time_mapping.mappable is True
    assert nan_res.usability.status == "unusable_asr_timestamps"
    assert nan_res.usability.usable_for_auto_cut is False
    assert nan_res.tokens[0].native_timestamp_raw == "NaN"
    assert nan_res.tokens[0].wav_relative_time is None
    assert nan_res.tokens[0].video_relative_time is None
    require_mappable_transcript(nan_res)  # 仅查映射可通过
    with pytest.raises(TranscriptUnusableError, match="ASR 时间戳不可靠"):
        require_usable_transcript(nan_res)
    # JSON 仍严格符合 allow_nan=False
    assert "NaN" in json.loads(nan_res.to_json())["tokens"][0]["native_timestamp_raw"]

    # 全静音视频（严格全零）：不加载模型，且必须明确标记为不可直接自动剪辑
    silent = tmp_path / "silent.mkv"
    _gen_tone_video(silent, duration=0.8, freq=440, amp=0.0)
    silent = silent.with_suffix(".mkv")
    silent_loads = 0

    def never_called(_p: Path, _c: TranscribeConfig) -> Any:
        nonlocal silent_loads
        silent_loads += 1
        raise AssertionError("严格全零静音不应触发推理加载")

    silent_res = transcribe_video(silent, config=cfg, recognizer_factory=never_called)
    assert silent_loads == 0
    assert silent_res.engine.model_loaded is False
    assert silent_res.text == ""
    assert silent_res.tokens == []
    assert silent_res.chunks == []
    assert silent_res.usability.status == "unusable_no_speech_region"
    assert silent_res.usability.usable_for_auto_cut is False
    assert any("全静音" in w and "不可直接自动剪辑" in w for w in silent_res.warnings)
    with pytest.raises(TranscriptUnusableError, match="unusable_no_speech_region"):
        require_usable_transcript(silent_res)


def test_transcribe_video_low_volume_and_tail_audio_safety_contract(tmp_path: Path) -> None:
    """
    端到端验证低音量（RMS=0.001/0.003/0.004）与短音频/不足 20ms 尾音不会静默漏检：
      - 低音量无超阈值区域时生成完整音频兜底 ASR 区域与 chunk，并保留 warning；
      - 兜底 ASR 仍返回空转录时标记 unusable_no_speech_region，禁止静默自动剪辑；
      - 兜底 ASR 识别出有效口播时保留文本与 warning 且不伪造 token 结束时间；
      - 19ms 短纯音与 500ms 静音 + 10ms 尾音均至少形成 1 个区域与 chunk 且不越界。
    """
    mdir = _make_fake_model_dir(tmp_path)
    cfg = TranscribeConfig(model_dir=str(mdir))

    def empty_factory(_p: Path, _c: TranscribeConfig) -> _FakeRecognizer:
        return _FakeRecognizer([_FakeResult("", [], [], [])])

    for target_rms in (0.001, 0.003, 0.004):
        amp = target_rms * math.sqrt(2.0)
        video = tmp_path / f"low_rms_{str(target_rms).replace('.', '_')}.mkv"
        _gen_exact_expr_video(video, duration=0.8, expr=f"{amp}*sin(2*PI*440*t)")
        res = transcribe_video(video, config=cfg, recognizer_factory=empty_factory)
        assert len(res.speech_regions) >= 1
        assert len(res.chunks) >= 1
        assert res.engine.model_loaded is True
        assert res.warnings
        if target_rms < cfg.rms_min_threshold:
            assert res.speech_regions[0].method == FALLBACK_METHOD_FULL_AUDIO
            assert any("兜底策略" in w for w in res.warnings)
            assert any("兜底 ASR 策略" in w for w in res.chunks[0].warnings)
            assert res.usability.status == "unusable_no_speech_region"
            assert res.usability.usable_for_auto_cut is False
            with pytest.raises(TranscriptUnusableError, match="unusable_no_speech_region"):
                require_usable_transcript(res)
        elif res.speech_regions[0].method == FALLBACK_METHOD_FULL_AUDIO:
            assert res.usability.status == "unusable_no_speech_region"
            assert res.usability.usable_for_auto_cut is False
        else:
            assert any("音量偏低" in w for w in res.warnings)

    # 低音量 0.001 下兜底 ASR 识别出有效口播：文本、区域、chunk 与 warning 均完整保留
    low_voiced = tmp_path / "low_rms_0_001.mkv"
    voiced_res = transcribe_video(
        low_voiced,
        config=cfg,
        recognizer_factory=lambda _p, _c: _FakeRecognizer(
            [_FakeResult("你好", ["你", "好"], [0.12, 0.36], [])]
        ),
    )
    assert voiced_res.text == "你好"
    assert len(voiced_res.speech_regions) == 1
    assert voiced_res.speech_regions[0].method == FALLBACK_METHOD_FULL_AUDIO
    assert len(voiced_res.chunks) == 1
    assert any("兜底策略" in w for w in voiced_res.warnings)
    assert any("兜底 ASR 策略" in w for w in voiced_res.chunks[0].warnings)
    assert all(t.native_end_time is None for t in voiced_res.tokens)
    assert voiced_res.usability.usable_for_auto_cut is True

    # 19ms 短纯音端到端
    short_19ms = tmp_path / "short_19ms.mkv"
    _gen_exact_expr_video(short_19ms, duration=0.019, expr="0.3*sin(2*PI*2000*t)")
    short_res = transcribe_video(
        short_19ms,
        config=cfg,
        recognizer_factory=empty_factory,
    )
    assert len(short_res.speech_regions) >= 1
    assert len(short_res.chunks) >= 1
    assert Fraction(short_res.speech_regions[-1].end_time) <= Fraction(short_res.audio.duration)

    # 500ms 静音 + 10ms 尾音（尾部不足 20ms）端到端
    tail_10ms = tmp_path / "tail_10ms.mkv"
    _gen_exact_expr_video(
        tail_10ms,
        duration=0.51,
        expr="if(gte(t,0.5),0.3*sin(2*PI*2000*t),0)",
    )
    tail_res = transcribe_video(
        tail_10ms,
        config=cfg,
        recognizer_factory=empty_factory,
    )
    assert len(tail_res.speech_regions) == 1
    assert len(tail_res.chunks) == 1
    assert Fraction(tail_res.speech_regions[0].start_time) == Fraction(1, 2)
    assert Fraction(tail_res.speech_regions[0].end_time) <= Fraction(tail_res.audio.duration)


def test_t06_t07_silence_and_weak_noise_coverage_contract(tmp_path: Path) -> None:
    """
    T06（全零静音）与 T07（微弱非零底噪）端到端契约验证：
      - T06：不加载模型、不创建补盲分段、coverage.nonzero_coverage_complete=True、
        usability.status=unusable_no_speech_region、usable_for_auto_cut=False。
      - T07：触发全音频兜底且保留原始幻觉 token 时，token 与 coverage 结构化标识来源可机读。
    """
    mdir = _make_fake_model_dir(tmp_path)
    cfg = TranscribeConfig(model_dir=str(mdir))

    # T06：全零静音
    silent = tmp_path / "t06_silent.mkv"
    _gen_exact_expr_video(silent, duration=0.8, expr="0")
    s_res = transcribe_video(
        silent,
        config=cfg,
        recognizer_factory=lambda _p, _c: (_ for _ in ()).throw(AssertionError("不应加载")),
    )
    assert s_res.engine.model_loaded is False
    assert s_res.coverage is not None
    assert s_res.coverage.nonzero_sample_count == 0
    assert s_res.coverage.gap_fallback_chunk_count == 0
    assert s_res.coverage.nonzero_coverage_complete is True
    assert s_res.usability.status == "unusable_no_speech_region"
    assert s_res.usability.usable_for_auto_cut is False

    # T07：微弱非零底噪（RMS ≈ 0.001）模拟产生 1 个单字幻觉 token
    noise = tmp_path / "t07_noise.mkv"
    amp = 0.001 * math.sqrt(2.0)
    _gen_exact_expr_video(noise, duration=0.8, expr=f"{amp}*sin(2*PI*440*t)")
    n_res = transcribe_video(
        noise,
        config=cfg,
        recognizer_factory=lambda _p, _c: _FakeRecognizer([_FakeResult("呃", ["呃"], [0.18], [])]),
    )
    assert n_res.text == "呃"
    assert n_res.chunks[0].is_fallback is True
    assert n_res.chunks[0].region_methods == [FALLBACK_METHOD_FULL_AUDIO]
    assert n_res.tokens[0].is_fallback_source is True
    assert n_res.tokens[0].source_method == FALLBACK_METHOD_FULL_AUDIO
    assert n_res.coverage is not None
    assert n_res.coverage.full_audio_fallback_used is True
    assert n_res.coverage.fallback_token_count == 1
    assert n_res.coverage.has_fallback_source_tokens is True
    assert n_res.coverage.rms_diagnostics["rms_max"] > 0.0
    assert n_res.coverage.nonzero_coverage_complete is True


def test_t09_coverage_audit_failure_and_legacy_compat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    T09：注入遗漏非零采样的异常规划结果，验证：
      - unusable_incomplete_coverage、usable_for_auto_cut=False；
      - require_usable_transcript 抛出 TranscriptUnusableError；
      - CLI 写出诊断 JSON 并返回退出码 2。
    同时验证不含 coverage 的旧版 JSON 仍向后兼容通过 require_usable_transcript。
    """
    mdir = _make_fake_model_dir(tmp_path)
    video = tmp_path / "t09_gap.mkv"
    _gen_tone_video(video, duration=1.0, freq=440, amp=0.3)

    def _broken_planner(
        _samples: Any,
        _sr: int,
        _regs: Any,
        _cfg: TranscribeConfig,
        *,
        full_audio_fallback_applied: bool = False,
    ) -> tuple[list[PlannedChunk], list[Any], list[str]]:
        del full_audio_fallback_applied
        # 故意只覆盖前半段 [0, 8000)，漏掉后半段 [8000, 16000) 的非零采样
        return (
            [
                PlannedChunk(
                    chunk_id=0,
                    core_start_sample=0,
                    core_end_sample=8000,
                    input_start_sample=0,
                    input_end_sample=8000,
                    ownership_start_sample=0,
                    ownership_end_sample=16000,
                    ownership_right_inclusive=True,
                    split_mode="natural",
                    regions=[(0, 8000)],
                    warnings=[],
                    region_methods=("rms_20ms_p95_10pct",),
                )
            ],
            [],
            [],
        )

    monkeypatch.setattr(transcribe_mod, "plan_chunks_with_gap_fallback", _broken_planner)

    res = transcribe_video(
        video,
        config=TranscribeConfig(model_dir=str(mdir)),
        recognizer_factory=lambda _p, _c: _FakeRecognizer([_FakeResult("你", ["你"], [0.1], [])]),
    )
    assert res.coverage is not None
    assert res.coverage.uncovered_nonzero_sample_count > 0
    assert res.coverage.ownership_mismatch_nonzero_sample_count > 0
    assert res.coverage.nonzero_coverage_complete is False
    assert res.usability.status == "unusable_incomplete_coverage"
    assert res.usability.usable_for_auto_cut is False
    with pytest.raises(TranscriptUnusableError, match="音频覆盖审计未通过"):
        require_usable_transcript(res)

    out_json = tmp_path / "t09_diag.json"
    orig_tv = transcribe_video
    monkeypatch.setattr(
        transcribe_cli,
        "transcribe_video",
        lambda p, config=None: orig_tv(
            p,
            config=config,
            recognizer_factory=lambda _p, _c: _FakeRecognizer(
                [_FakeResult("你", ["你"], [0.1], [])]
            ),
        ),
    )
    code = cli_main(["transcribe", str(video), "--model-dir", str(mdir), "--output", str(out_json)])
    assert code == 2
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["coverage"]["nonzero_coverage_complete"] is False
    assert payload["usability"]["status"] == "unusable_incomplete_coverage"

    # F01 + 阶段 3C：旧版缺少身份字段或缺少 coverage 时，必须拒绝自动剪辑准入
    valid_source: dict[str, Any] = {
        "source_file_sha256": "a" * 64,
        "file_size_bytes": 1234,
    }
    base_legacy: dict[str, Any] = {
        "schema_version": "1.1",
        "source": valid_source,
        "time_mapping": {"mappable": True},
        "usability": {
            "status": "usable",
            "time_mapping_mappable": True,
            "asr_timestamps_usable": True,
            "usable_for_auto_cut": True,
        },
    }
    with pytest.raises(TranscriptUnusableError, match="重新执行转录"):
        require_usable_transcript(base_legacy)

    with pytest.raises(TranscriptUnusableError, match="重新执行转录"):
        require_usable_transcript({**base_legacy, "coverage": None})

    with pytest.raises(TranscriptUnusableError, match="格式无效"):
        require_usable_transcript({**base_legacy, "coverage": "invalid"})

    # 即使 nonzero_coverage_complete=True，只要子标记或采样计数不闭合也必须拒绝
    for bad_cov in (
        {"nonzero_coverage_complete": True},
        {
            "input_coverage_complete": True,
            "ownership_coverage_complete": False,
            "nonzero_coverage_complete": True,
            "uncovered_nonzero_sample_count": 0,
            "ownership_mismatch_nonzero_sample_count": 0,
        },
        {
            "input_coverage_complete": True,
            "ownership_coverage_complete": True,
            "nonzero_coverage_complete": True,
            "uncovered_nonzero_sample_count": 1,
            "ownership_mismatch_nonzero_sample_count": 0,
        },
        {
            "input_coverage_complete": True,
            "ownership_coverage_complete": True,
            "nonzero_coverage_complete": True,
            "uncovered_nonzero_sample_count": 0,
            "ownership_mismatch_nonzero_sample_count": False,
        },
    ):
        with pytest.raises(TranscriptUnusableError, match="音频覆盖审计未通过"):
            require_usable_transcript({**base_legacy, "coverage": bad_cov})

    # 完整合规 coverage 应正常通过；但缺失身份字段的旧版 schema 1.0 必须拒绝
    valid_cov = {
        "input_coverage_complete": True,
        "ownership_coverage_complete": True,
        "nonzero_coverage_complete": True,
        "uncovered_nonzero_sample_count": 0,
        "ownership_mismatch_nonzero_sample_count": 0,
    }
    require_usable_transcript({**base_legacy, "coverage": valid_cov})
    with pytest.raises(TranscriptUnusableError, match="schema_version"):
        require_usable_transcript(
            {
                "time_mapping": base_legacy["time_mapping"],
                "usability": base_legacy["usability"],
                "coverage": valid_cov,
            }
        )
    with pytest.raises(TranscriptUnusableError, match="schema_version"):
        require_usable_transcript(
            {
                "source": {"path": "legacy.mp4"},
                "time_mapping": base_legacy["time_mapping"],
                "usability": base_legacy["usability"],
                "coverage": valid_cov,
            }
        )


def test_cli_exit_codes_pure_audio_and_no_probe_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    验证：
      - --help 与模块独立 --help 返回 0；
      - 缺少/非法参数（含已移除的 --probe-json）退出码统一为 1（不与业务 2 冲突）；
      - 纯音频输入退出码为 1；
      - 不可用诊断结果写出 JSON 并返回退出码 2。
    """
    with pytest.raises(SystemExit) as help_exc:
        cli_main(["transcribe", "--help"])
    assert help_exc.value.code == 0

    with pytest.raises(SystemExit) as mod_help_exc:
        transcribe_cli.main(["--help"])
    assert mod_help_exc.value.code == 0

    # 未知参数 --probe-json（约束 C03）必须返回退出码 1 而非 argparse 默认 2
    with pytest.raises(SystemExit) as bad_arg_exc:
        cli_main(["transcribe", "a.mp4", "--probe-json", "x.json"])
    assert bad_arg_exc.value.code == 1

    # 纯音频输入返回退出码 1
    assert shutil.which("ffmpeg") is not None
    pure_wav = tmp_path / "only_audio.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=16000:duration=0.5",
            "-c:a",
            "pcm_s16le",
            str(pure_wav),
        ],
        check=True,
    )
    mdir = _make_fake_model_dir(tmp_path)
    code_audio = cli_main(["transcribe", str(pure_wav), "--model-dir", str(mdir)])
    assert code_audio == 1
    assert "未找到有效视频流" in capsys.readouterr().err

    # 模拟不可用结果 -> 写出诊断 JSON 并返回退出码 2
    video = tmp_path / "u.mkv"
    _gen_tone_video(video, duration=0.8, freq=440, amp=0.5)
    video = video.with_suffix(".mkv")
    out_json = tmp_path / "diag.json"

    orig_transcribe = transcribe_video

    def _patched_transcribe(input_path: str | Path, config: TranscribeConfig | None = None) -> Any:
        return orig_transcribe(
            input_path,
            config=config,
            recognizer_factory=lambda _p, _c: _FakeRecognizer(
                [_FakeResult("你", ["你"], [float("inf")], [])]
            ),
        )

    monkeypatch.setattr(transcribe_cli, "transcribe_video", _patched_transcribe)
    code_unusable = cli_main(
        ["transcribe", str(video), "--model-dir", str(mdir), "--output", str(out_json)]
    )
    assert code_unusable == 2
    assert out_json.exists()
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["usability"]["usable_for_auto_cut"] is False
    assert data["tokens"][0]["native_timestamp_raw"] == "Infinity"


def test_transcribe_video_final_snapshot_recheck_rejects_asr_time_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3D-002：ASR 完成后源文件变化必须被最终快照复核拒绝。"""
    video = tmp_path / "snapshot_final_check.mkv"
    _gen_tone_video(video, duration=0.8, freq=440, amp=0.5)
    model_dir = _make_fake_model_dir(tmp_path)
    calls = 0

    def _fail_on_final(_snapshot: Any, _path: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise InputMediaError("模拟 ASR 期间源文件修改，最终快照复核失败")

    monkeypatch.setattr(transcribe_mod, "verify_source_snapshot_unchanged", _fail_on_final)
    with pytest.raises(InputMediaError, match="最终快照复核"):
        transcribe_video(
            video,
            config=TranscribeConfig(model_dir=str(model_dir)),
            recognizer_factory=lambda _p, _c: _FakeRecognizer(
                [_FakeResult("你", ["你"], [0.1], [])]
            ),
        )
    assert calls == 2


@pytest.mark.skipif(
    os.environ.get("DAVINCI_AI_CUT_REAL_MODEL_TEST") != "1",
    reason="显式真实模型集成测试默认关闭（需设置 DAVINCI_AI_CUT_REAL_MODEL_TEST=1）",
)
def test_real_model_smoke_optional() -> None:
    """可选真实模型端到端冒烟验证（仅显式启用时执行）。"""
    model_dir = os.environ.get("DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR")
    sample_video = os.environ.get("DAVINCI_AI_CUT_REAL_VIDEO_PATH")
    assert model_dir and sample_video
    res = transcribe_video(sample_video, config=TranscribeConfig(model_dir=model_dir))
    assert res.schema_version == SCHEMA_VERSION
    assert res.engine.model_loaded is True or res.text == ""
    assert all(t.native_end_time is None for t in res.tokens)


# endregion
