"""
描述: silence_report 模块与 video_transcribe schema 1.1 素材身份契约回归测试。
主要功能:
    - 覆盖声学与边界（299/300/301ms、非对齐、过零点、低能量尾音、短瞬态、非零底噪、
      K=4 抗毛刺、全零、低信噪比、连续口播）。
    - 覆盖语音保护及裁切（保护拆分重验、180/120ms fallback 簇内缝隙、
      301ms 扣留白剩 141ms、短促“那”字、重复口播、换气局部分离与挂起、零重叠）。
    - 覆盖输入契约与素材身份（缺/无效 coverage、不可用/不可映射转录、错误音轨/采样数、
      schema 1.0、非法 SHA256/bool size、同元数据同大小不同内容替换、并发修改防护、路径冲突）。
    - 覆盖 CLI 双入口、参数校验、退出码 0/1/2、原子写入、--overwrite、
      禁止覆盖输入、无 NaN/Infinity、零建议裁切正常报告。
"""

from __future__ import annotations

import array
import json
import math
import os
import random
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from davinci_ai_cut.cli import main as cli_main
from davinci_ai_cut.common.errors import InputMediaError, OutputConflictError
from davinci_ai_cut.silence_report import (
    SCHEMA_VERSION as SILENCE_SCHEMA_VERSION,
)
from davinci_ai_cut.silence_report import (
    SilenceReportConfig,
    SilenceReportUnusableError,
    analyze_pcm_samples,
    analyze_silence,
    require_usable_silence_report,
    write_silence_report_output,
)
from davinci_ai_cut.silence_report.__main__ import main as module_main
from davinci_ai_cut.silence_report.acoustics import (
    classify_windows,
    estimate_acoustic_thresholds,
    extract_window_features,
    refine_silence_span,
)
from davinci_ai_cut.silence_report.protection import total_overlap_samples
from davinci_ai_cut.video_transcribe import (
    SCHEMA_VERSION as TRANSCRIPT_SCHEMA_VERSION,
)
from davinci_ai_cut.video_transcribe import (
    TranscriptUnusableError,
    require_usable_transcript,
    snapshot_source_file,
    validate_source_identity_fields,
    verify_source_identity,
    verify_source_snapshot_unchanged,
)

# region 合成波形与转录构造辅助


def _cos_wave(n: int, amp: float = 0.25, freq: float = 220.0, sr: int = 16_000) -> list[float]:
    return [amp * math.cos(2.0 * math.pi * freq * i / sr) for i in range(n)]


def _sin_wave(n: int, amp: float = 0.25, freq: float = 220.0, sr: int = 16_000) -> list[float]:
    return [amp * math.sin(2.0 * math.pi * freq * i / sr) for i in range(n)]


def _stub_transcript(
    n_samples: int,
    *,
    sr: int = 16_000,
    tokens: list[dict[str, Any]] | None = None,
    video_offset: str | None = "0/1",
    mappable: bool = True,
) -> dict[str, Any]:
    return {
        "schema_version": TRANSCRIPT_SCHEMA_VERSION,
        "source": {
            "path": "/dummy/video.mkv",
            "video_stream_index": 0,
            "audio_stream_index": 1,
            "video_start_time": "0/1",
            "audio_start_time": video_offset or "0/1",
            "source_file_sha256": "a" * 64,
            "file_size_bytes": 100,
        },
        "audio": {
            "sample_rate": sr,
            "channels": 1,
            "sample_width_bytes": 2,
            "sample_count": n_samples,
            "duration": f"{n_samples}/{sr}",
        },
        "time_mapping": {
            "mappable": mappable,
            "status": "mapped_linear" if mappable else "unmapped_missing_start_time",
            "video_offset": video_offset if mappable else None,
        },
        "usability": {
            "status": "usable" if mappable else "unusable_time_mapping",
            "time_mapping_mappable": mappable,
            "asr_timestamps_usable": True,
            "usable_for_auto_cut": mappable,
            "reasons": [],
        },
        "coverage": {
            "input_coverage_complete": True,
            "ownership_coverage_complete": True,
            "nonzero_coverage_complete": True,
            "uncovered_nonzero_sample_count": 0,
            "ownership_mismatch_nonzero_sample_count": 0,
        },
        "tokens": tokens or [],
    }


def _make_tok(
    tid: int,
    time_ms: int,
    text: str = "字",
    *,
    is_fallback: bool = False,
    chunk_id: int = 0,
) -> dict[str, Any]:
    return {
        "token_id": tid,
        "text": text,
        "wav_relative_time": f"{time_ms}/1000",
        "timestamp_valid": True,
        "native_end_time": None,
        "is_fallback_source": is_fallback,
        "chunk_id": chunk_id,
    }


def _make_video_and_transcript(
    tmp_path: Path,
    *,
    audio_filter: str = "sine=frequency=440:sample_rate=16000:duration=1.0",
    name: str = "sample.mkv",
    extra_ffmpeg: list[str] | None = None,
    tokens: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    """使用 ffmpeg 动态生成带音频的临时测试视频及匹配的 schema 1.1 转录 JSON。"""
    assert shutil.which("ffmpeg") is not None, "测试环境需要可用 ffmpeg"
    video = tmp_path / name
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=160x120:r=25:d=1.5",
        "-f",
        "lavfi",
        "-i",
        audio_filter,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
        *(extra_ffmpeg or []),
        str(video),
    ]
    subprocess.run(cmd, check=True)
    snap = snapshot_source_file(video)
    wav_tmp = tmp_path / f"{name}.check.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video),
            "-map",
            "0:1",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(wav_tmp),
        ],
        check=True,
    )
    import wave

    with wave.open(str(wav_tmp), "rb") as wf:
        n_samples = wf.getnframes()
    wav_tmp.unlink()

    tr = _stub_transcript(n_samples, tokens=tokens)
    tr["source"]["path"] = str(video.resolve())
    tr["source"]["source_file_sha256"] = snap.sha256
    tr["source"]["file_size_bytes"] = snap.file_size_bytes
    tr_path = tmp_path / f"{name}.transcript.json"
    tr_path.write_text(json.dumps(tr, ensure_ascii=False, indent=2), encoding="utf-8")
    return video, tr_path, tr


# endregion

# region 声学与边界测试


@pytest.mark.parametrize("align_ms", [1000, 1005, 1013])
@pytest.mark.parametrize(
    ("pause_ms", "expect_in", "expect_exact_excl"),
    [(299, False, 0), (300, False, 1), (301, True, 0)],
)
def test_strict_pause_threshold_and_non_aligned_boundaries(
    align_ms: int,
    pause_ms: int,
    expect_in: bool,
    expect_exact_excl: int,
) -> None:
    """验证 299/300/301ms 在窗口对齐与非对齐场景下的精确判定。"""
    sr = 16_000
    sig = array.array(
        "f",
        _cos_wave(sr * align_ms // 1000) + [0.0] * (sr * pause_ms // 1000) + _cos_wave(sr),
    )
    cfg = SilenceReportConfig()
    rep = analyze_pcm_samples(sig, sr, _stub_transcript(len(sig)), cfg, source_meta={})
    assert (len(rep.pause_candidates) > 0) is expect_in
    assert rep.summary["exact_threshold_excluded_count"] == expect_exact_excl


def test_zero_crossing_low_energy_tail_spike_and_noise_floor() -> None:
    """验证过零点、低能量尾音、边界尖峰 K=4 抗毛刺及非零噪声底稳定性。"""
    sr = 16_000
    # 过零点反例
    sig_zc = array.array(
        "f", _sin_wave(16_080, 0.25, 1000) + [0.0] * 4_800 + _sin_wave(16_000, 0.25, 1000)
    )
    rs, re_ = refine_silence_span(sig_zc, 16_000, 20_960, 0.0025, 160, 4)
    assert abs((re_ - rs) - 4_800) <= 2

    # 低能量尾音：0.1 衰减至 0.004，K=4 相对门限截点误差为 0
    decay_n = 1_600
    alpha = math.log(0.1 / 0.004) / (decay_n - 1)
    decay = [
        0.1 * math.exp(-alpha * i) * math.cos(2 * math.pi * 220 * i / sr) for i in range(decay_n)
    ]
    sig_tail = array.array("f", _cos_wave(16_000) + decay + [0.0] * 16_000 + _cos_wave(16_000))
    rs_t, _ = refine_silence_span(sig_tail, 17_600, 33_600, 0.0025, 160, 4)
    assert rs_t == 17_600

    # 3 点尖峰被 K=4 过滤，5 点连续活动则被保留
    gap3 = [0.0] * 4_800
    gap3[80:83] = [0.01, 0.01, 0.01]
    sig_sp3 = array.array("f", _cos_wave(16_080) + gap3 + _cos_wave(16_000))
    rs_3, _ = refine_silence_span(sig_sp3, 16_160, 20_880, 0.0025, 160, 4)
    assert rs_3 == 16_080

    gap5 = [0.0] * 4_800
    gap5[80:85] = [0.01] * 5
    sig_sp5 = array.array("f", _cos_wave(16_080) + gap5 + _cos_wave(16_000))
    rs_5, _ = refine_silence_span(sig_sp5, 16_160, 20_880, 0.0025, 160, 4)
    assert rs_5 == 16_080 + 85

    # 非零噪声底（sigma=0.0015，301ms 10 种子）下 K=4 无误判
    cfg = SilenceReportConfig()
    wrong = 0
    for seed in range(10):
        rng = random.Random(2000 + seed)
        sig_n = array.array(
            "f",
            _cos_wave(9_680) + [rng.gauss(0.0, 0.0015) for _ in range(4_816)] + _cos_wave(9_680),
        )
        raw = extract_window_features(sig_n, sr, 10)
        thr = estimate_acoustic_thresholds(raw, cfg)
        feats = classify_windows(raw, thr, [], sr, cfg)
        sil = next(f for f in feats if f.label == "silent_like")
        end_idx = max(f.end_sample for f in feats if f.label == "silent_like")
        ns, ne = refine_silence_span(
            sig_n, sil.start_sample, end_idx, thr.silence_threshold, 160, 4
        )
        if not (Fraction(ne - ns, sr) > Fraction(300, 1000)):
            wrong += 1
    assert wrong == 0


def test_transient_digital_silence_low_snr_and_continuous_speech() -> None:
    """验证拍桌瞬态隔离、全零数字静音、低信噪比及连续高能量语音均不产生误裁。"""
    sr = 16_000
    cfg = SilenceReportConfig()

    # 30ms 拍桌强瞬态（幅值 0.95）不污染 p95 阈值且不进建议裁切
    sig_tr = array.array(
        "f",
        _cos_wave(sr, 0.20)
        + [0.0] * 8_000
        + _cos_wave(480, 0.95, 1000)
        + [0.0] * 8_000
        + _cos_wave(sr, 0.20),
    )
    rep_tr = analyze_pcm_samples(sig_tr, sr, _stub_transcript(len(sig_tr)), cfg, source_meta={})
    cuts = [(c["start_sample"], c["end_sample"]) for c in rep_tr.suggested_cut_ranges]
    assert total_overlap_samples(cuts, [(24_000, 24_480)]) == 0
    assert any(u["kind"] == "short_transient" for u in rep_tr.uncertain_ranges)

    # 全零数字静音
    zero = array.array("f", [0.0] * (2 * sr))
    rep_z = analyze_pcm_samples(zero, sr, _stub_transcript(len(zero)), cfg, source_meta={})
    assert rep_z.usability.usable_for_auto_cut is False
    assert rep_z.usability.status == "unusable_digital_silence"
    assert rep_z.suggested_cut_ranges == []

    # 低信噪比弱底噪
    rng = random.Random(7)
    low_snr = array.array("f", [rng.gauss(0.0, 0.0025) for _ in range(3 * sr)])
    rep_l = analyze_pcm_samples(low_snr, sr, _stub_transcript(len(low_snr)), cfg, source_meta={})
    assert rep_l.usability.usable_for_auto_cut is False
    assert rep_l.usability.status == "unusable_low_snr"
    assert rep_l.suggested_cut_ranges == []

    # 连续高能量语音：无建议裁切且仍为可用状态（退出码 0 场景）
    cont = array.array("f", _cos_wave(4 * sr, 0.25))
    rep_c = analyze_pcm_samples(cont, sr, _stub_transcript(len(cont)), cfg, source_meta={})
    assert rep_c.usability.usable_for_auto_cut is True
    assert rep_c.acoustic_summary["continuous_speech_suspected"] is True
    assert rep_c.suggested_cut_ranges == []


# endregion

# region 语音保护、分割重验与疑似换气测试


def test_split_recheck_margin_separation_and_301ms_gives_141ms() -> None:
    """
    验证通用四层语义：
      - 语音保护拆分后独立停顿 <=300ms 必须退出；
      - 301ms 独立停顿扣 80+80 后 141ms 仍保留（不二次要求 >300ms）。
    """
    sr = 16_000
    cfg = SilenceReportConfig()

    # 500ms 静音中插入非 fallback 短促 token，两侧均 <=300ms
    sig_500 = array.array("f", _cos_wave(sr) + [0.0] * 8_000 + _cos_wave(sr))
    rep_500 = analyze_pcm_samples(
        sig_500,
        sr,
        _stub_transcript(len(sig_500), tokens=[_make_tok(0, 1250, "那")]),
        cfg,
        source_meta={},
    )
    assert rep_500.suggested_cut_ranges == []
    assert len(rep_500.exclusions["excluded_after_protection_split"]) == 2
    assert rep_500.summary["overlap_with_protection_samples"] == 0

    # 610ms 静音中插入非 fallback token 于 1361ms：左侧独立停顿恰为 301ms
    sig_610 = array.array("f", _cos_wave(sr) + [0.0] * round(0.61 * sr) + _cos_wave(sr))
    rep_610 = analyze_pcm_samples(
        sig_610,
        sr,
        _stub_transcript(len(sig_610), tokens=[_make_tok(0, 1361, "那")]),
        cfg,
        source_meta={},
    )
    assert len(rep_610.suggested_cut_ranges) == 1
    cut = rep_610.suggested_cut_ranges[0]
    assert cut["end_sample"] - cut["start_sample"] == round(0.141 * sr)
    assert cut["sub_pause_duration"] == "301/1000"
    assert rep_610.summary["overlap_with_protection_samples"] == 0


def test_fallback_intra_gap_180ms_120ms_and_repeat_speech_protected() -> None:
    """验证 fallback 簇内 180ms/120ms 缝隙不误裁，且重复口播不被删。"""
    sr = 16_000
    cfg = SilenceReportConfig()
    # 模拟整句落入 silent_like 的低能量 fallback 簇：
    # tok0=1100, tok1=1400（原始间隔 300ms -> 未保护间隙 120ms），
    # tok1=1400, tok2=1760（原始间隔 360ms -> 未保护间隙 180ms）
    tokens = [
        _make_tok(0, 1100, "重复", is_fallback=True, chunk_id=1),
        _make_tok(1, 1400, "重复", is_fallback=True, chunk_id=1),
        _make_tok(2, 1760, "词", is_fallback=True, chunk_id=1),
    ]
    sig = array.array("f", _cos_wave(sr) + [0.0] * round(1.0 * sr) + _cos_wave(sr))
    rep = analyze_pcm_samples(
        sig, sr, _stub_transcript(len(sig), tokens=tokens), cfg, source_meta={}
    )
    assert rep.suggested_cut_ranges == []
    assert rep.summary["fallback_intra_gap_guard_count"] == 1
    assert any(u["kind"] == "fallback_low_energy_intra_gap" for u in rep.uncertain_ranges)
    assert rep.summary["overlap_with_protection_samples"] == 0
    assert rep.summary["overlap_with_uncertain_samples"] == 0

    # 相邻 fallback token 间隔 > 300ms（如 600ms）时真实较长停顿仍允许安全裁切
    tok_wide = [
        _make_tok(0, 1100, "甲", is_fallback=True, chunk_id=1),
        _make_tok(1, 1700, "乙", is_fallback=True, chunk_id=1),
    ]
    sig_w = array.array("f", _cos_wave(sr) + [0.0] * round(0.8 * sr) + _cos_wave(sr))
    rep_w = analyze_pcm_samples(
        sig_w, sr, _stub_transcript(len(sig_w), tokens=tok_wide), cfg, source_meta={}
    )
    assert rep_w.summary["fallback_intra_gap_guard_count"] == 0
    assert len(rep_w.suggested_cut_ranges) == 1
    assert rep_w.summary["overlap_with_protection_samples"] == 0


def test_breath_local_evidence_partial_cut_and_suspend() -> None:
    """验证疑似换气：存在 >300ms 安全纯静音则局部放行，否则整段保守挂起。"""
    sr = 16_000
    cfg = SilenceReportConfig()
    rng = random.Random(99)
    hiss_30ms = [rng.uniform(-0.0045, 0.0045) for _ in range(round(0.03 * sr))]

    # 场景 1：0.50s 纯静音 + 30ms 尾端宽带气声 -> 可分离 >300ms 安全纯静音
    sig_sep = array.array("f", _cos_wave(sr) + [0.0] * round(0.50 * sr) + hiss_30ms + _cos_wave(sr))
    rep_sep = analyze_pcm_samples(sig_sep, sr, _stub_transcript(len(sig_sep)), cfg, source_meta={})
    mixed_sep = [c for c in rep_sep.pause_candidates if c["kind"] == "mixed_pause_and_breath"]
    assert mixed_sep and mixed_sep[0]["resolution"] == "partial_safe_silence_cut"
    assert len(rep_sep.suggested_cut_ranges) == 1
    assert rep_sep.summary["overlap_with_guarded_breath_samples"] == 0

    # 场景 2：0.18s 纯静音 + 30ms 宽带气声 + 0.18s 纯静音 -> 两侧均 <=300ms，整段挂起
    sig_sus = array.array(
        "f",
        _cos_wave(sr)
        + [0.0] * round(0.18 * sr)
        + hiss_30ms
        + [0.0] * round(0.18 * sr)
        + _cos_wave(sr),
    )
    rep_sus = analyze_pcm_samples(sig_sus, sr, _stub_transcript(len(sig_sus)), cfg, source_meta={})
    mixed_sus = [c for c in rep_sus.pause_candidates if c["kind"] == "mixed_pause_and_breath"]
    assert mixed_sus and mixed_sus[0]["resolution"] == "suspended_ambiguous_breath"
    assert rep_sus.suggested_cut_ranges == []
    assert rep_sus.summary["suspended_breath_candidate_count"] == 1


# endregion

# region 输入契约、schema 1.1 身份验证与 CLI 测试


def test_source_identity_contract_and_tamper_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """覆盖 schema 1.0、非法 SHA256、bool size、快速短路、等长替换与并发修改。"""
    video, tr_path, tr = _make_video_and_transcript(
        tmp_path,
        extra_ffmpeg=["-metadata", "comment=AAAAAAAAAAAAAAAA"],
    )
    # 合法通过
    snap = verify_source_identity(tr, video)
    assert snap.sha256 == tr["source"]["source_file_sha256"]

    # schema 1.0 缺少身份字段 -> 拒绝
    old_tr = {k: v for k, v in tr.items()}
    old_tr["source"] = {"path": str(video)}
    old_tr["schema_version"] = "1.0"
    with pytest.raises(TranscriptUnusableError, match="重新执行转录"):
        require_usable_transcript(old_tr)

    # 非法 SHA256 与 bool file_size_bytes
    for bad_sha in (None, "", "A" * 64, "g" * 64, "a" * 63):
        assert validate_source_identity_fields(
            {"source_file_sha256": bad_sha, "file_size_bytes": 10}
        )
    for bad_size in (None, True, False, -1, 1.5, "10"):
        assert validate_source_identity_fields(
            {"source_file_sha256": "a" * 64, "file_size_bytes": bad_size}
        )

    # 文件大小不一致 -> 快速短路跳过 SHA-256
    big_video = tmp_path / "big.mkv"
    raw = video.read_bytes()
    big_video.write_bytes(raw + b"\x00")
    called = False

    def _boom(*_a: Any, **_kw: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("size 不符时不应计算 SHA-256")

    monkeypatch.setattr("davinci_ai_cut.video_transcribe.models.snapshot_source_file", _boom)
    with pytest.raises(TranscriptUnusableError, match="快速短路"):
        verify_source_identity(tr, big_video)
    assert called is False
    monkeypatch.undo()

    # 反例：同大小、同元数据、不同内容（等长字节替换）必须拒绝
    tampered = tmp_path / "tampered.mkv"
    assert raw.count(b"AAAAAAAAAAAAAAAA") == 1
    tampered.write_bytes(raw.replace(b"AAAAAAAAAAAAAAAA", b"BBBBBBBBBBBBBBBB", 1))
    assert tampered.stat().st_size == video.stat().st_size
    with pytest.raises(TranscriptUnusableError, match="SHA-256 与转录记录不一致"):
        verify_source_identity(tr, tampered)

    # 并发修改防护
    os.utime(video, ns=(snap.st_mtime_ns + 1000, snap.st_mtime_ns + 1000))
    with pytest.raises(InputMediaError, match="修改或替换"):
        verify_source_snapshot_unchanged(snap, video)


def test_cli_entrypoints_exit_codes_atomic_write_and_overwrite_guards(tmp_path: Path) -> None:
    """验证两种 CLI 入口、--help、参数校验、退出码 0/1/2、原子写入、--overwrite 及禁止覆盖输入。"""
    # --help
    with pytest.raises(SystemExit) as e1:
        cli_main(["silence-report", "--help"])
    assert e1.value.code == 0
    with pytest.raises(SystemExit) as e2:
        module_main(["--help"])
    assert e2.value.code == 0

    # 参数解析错误统一为退出码 1
    with pytest.raises(SystemExit) as e_bad:
        cli_main(["silence-report"])
    assert e_bad.value.code == 1

    # 正常连续音频（零建议裁切 -> 仍为退出码 0！）
    video, tr_path, tr = _make_video_and_transcript(tmp_path)
    out_json = tmp_path / "out_silence.json"
    code_ok = cli_main(
        ["silence-report", str(video), "--transcript", str(tr_path), "--output", str(out_json)]
    )
    assert code_ok == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["schema_version"] == SILENCE_SCHEMA_VERSION
    assert payload["usability"]["usable_for_auto_cut"] is True
    require_usable_silence_report(payload)
    # 严格禁止 NaN/Infinity
    json.dumps(payload, allow_nan=False)

    # 已存在且无 --overwrite -> 退出码 1
    assert (
        cli_main(
            ["silence-report", str(video), "--transcript", str(tr_path), "--output", str(out_json)]
        )
        == 1
    )
    # 带 --overwrite 可通过模块独立入口覆盖非输入输出文件
    assert (
        module_main(
            [
                str(video),
                "--transcript",
                str(tr_path),
                "--output",
                str(out_json),
                "--overwrite",
            ]
        )
        == 0
    )
    # 严禁覆盖输入视频或输入 transcript.json（即使带 --overwrite）
    rep_obj = analyze_silence(video, tr_path)
    with pytest.raises(OutputConflictError):
        write_silence_report_output(rep_obj, video, video, tr_path, overwrite=True)
    with pytest.raises(OutputConflictError):
        write_silence_report_output(rep_obj, tr_path, video, tr_path, overwrite=True)

    # 非法业务参数（如 min_pause_ms <= 0）-> 退出码 1
    assert (
        cli_main(
            [
                "silence-report",
                str(video),
                "--transcript",
                str(tr_path),
                "--min-pause-ms",
                "0",
            ]
        )
        == 1
    )

    # 退出码 2 场景：缺 coverage / 不可映射 / 错误音轨索引 / 采样数不匹配 / 无效报告准入阻断
    cases_exit2: list[dict[str, Any]] = []
    c_no_cov = {k: v for k, v in tr.items() if k != "coverage"}
    cases_exit2.append(c_no_cov)
    c_unmap = json.loads(json.dumps(tr))
    c_unmap["time_mapping"]["mappable"] = False
    c_unmap["usability"]["usable_for_auto_cut"] = False
    cases_exit2.append(c_unmap)
    c_bad_idx = json.loads(json.dumps(tr))
    c_bad_idx["source"]["audio_stream_index"] = 9
    cases_exit2.append(c_bad_idx)
    c_bad_n = json.loads(json.dumps(tr))
    c_bad_n["audio"]["sample_count"] += 1
    cases_exit2.append(c_bad_n)

    for idx, bad_tr in enumerate(cases_exit2):
        bp = tmp_path / f"bad_tr_{idx}.json"
        bo = tmp_path / f"bad_out_{idx}.json"
        bp.write_text(json.dumps(bad_tr), encoding="utf-8")
        rc = cli_main(["silence-report", str(video), "--transcript", str(bp), "--output", str(bo)])
        assert rc == 2, f"case {idx} 期望退出码 2，实际 {rc}"
        bad_payload = json.loads(bo.read_text(encoding="utf-8"))
        assert bad_payload["usability"]["usable_for_auto_cut"] is False
        assert bad_payload["suggested_cut_ranges"] == []
        with pytest.raises(SilenceReportUnusableError):
            require_usable_silence_report(bad_payload)


def test_video_bounds_clamp_cases() -> None:
    """
    验证方案 B 精确视频边界向内裁剪：
      - 正音频偏移尾部轻微超出；
      - 负音频偏移头部超出；
      - 视频边界不对齐整数音频采样点（ceil/floor 向内）；
      - 裁剪后低于 min_cut_ms（及 >= min_cut_ms 且 < min_pause_ms 时不重判 min_pause_ms）；
      - 完全位于视频范围之外的区间；
      - 无需裁剪的正常区间。
    """
    from davinci_ai_cut.silence_report.protection import generate_safe_cut_ranges

    sr = 16_000
    cfg = SilenceReportConfig(min_pause_ms=300, min_cut_ms=80, keep_head_ms=0, keep_tail_ms=0)

    def _run_case(
        total: int,
        cuts_raw: list[tuple[int, int]],
        voff: Fraction,
        vdur: Fraction,
        *,
        edge_keep_ms: int = 0,
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        c_cfg = SilenceReportConfig(
            min_pause_ms=300,
            min_cut_ms=80,
            keep_head_ms=0,
            keep_tail_ms=0,
            edge_keep_ms=edge_keep_ms,
        )
        cands = [
            {
                "candidate_id": i,
                "kind": "silence",
                "confidence": "high",
                "is_head": False,
                "is_tail": False,
                "contains_suspected_breath": False,
                "contains_silent_like": True,
                "start_sample": s,
                "end_sample": e,
                "duration": f"{e - s}/{sr}",
            }
            for i, (s, e) in enumerate(cuts_raw)
        ]
        out, excl, _gb = generate_safe_cut_ranges(
            cands,
            acoustic_regions=[],
            features=[],
            thr=estimate_acoustic_thresholds([], c_cfg),
            speech_protection_ranges=[],
            uncertain_ranges=[],
            token_samples=[],
            sample_rate=sr,
            total_samples=total,
            video_offset=voff,
            video_duration=vdur,
            cfg=c_cfg,
        )
        return out, excl

    # 1. 正音频偏移 + 尾部轻微超出 + 非整数采样边界（floor 向内）
    # offset=1091/48000s, vdur=1.0s => upper = floor((1 - 1091/48000)*16000) = 15636
    out1, ex1 = _run_case(16_000, [(10_000, 16_000)], Fraction(1091, 48_000), Fraction(1, 1))
    assert len(out1) == 1
    assert (out1[0]["start_sample"], out1[0]["end_sample"]) == (10_000, 15_636)
    assert Fraction(out1[0]["video_end_time"]) <= Fraction(1, 1)
    assert out1[0]["video_bounds_clamped"] is True
    assert len(ex1["clamped_by_video_bounds"]) == 1

    # 2. 负音频偏移 + 头部超出 + 非整数采样边界（ceil 向内）
    # offset=-1001/48000s => -offset*16000 = 1001/3 => lower = ceil(333.666) = 334
    out2, ex2 = _run_case(16_000, [(0, 6_000)], Fraction(-1001, 48_000), Fraction(1, 1))
    assert len(out2) == 1
    assert (out2[0]["start_sample"], out2[0]["end_sample"]) == (334, 6_000)
    assert Fraction(out2[0]["video_start_time"]) >= 0
    assert out2[0]["start_sample"] >= 0 and out2[0]["end_sample"] <= 6_000
    assert len(ex2["clamped_by_video_bounds"]) == 1

    # 3. 裁剪后剩余 50ms < min_cut_ms(80ms) -> 移除；剩余 120ms (<300ms 但 >=80ms) -> 保留
    out3, ex3 = _run_case(16_000, [(10_000, 16_000)], Fraction(0, 1), Fraction(10_800, 16_000))
    assert out3 == []
    assert any(x.get("stage") == "after_video_bounds_clamp" for x in ex3["excluded_by_min_cut"])
    out3b, _ = _run_case(16_000, [(10_000, 16_000)], Fraction(0, 1), Fraction(11_920, 16_000))
    assert len(out3b) == 1 and out3b[0]["end_sample"] - out3b[0]["start_sample"] == 1_920

    # 4. 完全位于视频范围之外的区间 -> 移除
    out4, ex4 = _run_case(16_000, [(10_000, 16_000)], Fraction(0, 1), Fraction(1, 2))
    assert out4 == []
    assert len(ex4["excluded_by_video_bounds"]) == 1

    # 5. 无需裁剪的正常区间 -> 原样保留，无诊断记录
    out5, ex5 = _run_case(16_000, [(2_000, 8_000)], Fraction(0, 1), Fraction(1, 1))
    assert len(out5) == 1
    assert (out5[0]["start_sample"], out5[0]["end_sample"]) == (2_000, 8_000)
    assert ex5["clamped_by_video_bounds"] == [] and ex5["excluded_by_video_bounds"] == []
    assert cfg.min_cut_ms == 80


def test_safety_gates_reject_unknown_schema_and_illegal_cut_ranges() -> None:
    """R3D-001/R3D-003：未知 schema 与非法建议区间不得绕过自动剪辑门禁。"""
    report = {
        "schema_version": "9.9",
        "source": {"analysis_audio_sample_count": 1000},
        "time_mapping": {"mappable": True},
        "usability": {"status": "usable", "usable_for_auto_cut": True, "reasons": []},
        "summary": {
            "overlap_with_protection_samples": 0,
            "overlap_with_uncertain_samples": 0,
            "overlap_with_guarded_breath_samples": 0,
        },
        "suggested_cut_ranges": [{"start_sample": -1, "end_sample": 999999}],
        "speech_protection_ranges": [],
        "uncertain_ranges": [],
    }
    with pytest.raises(SilenceReportUnusableError):
        require_usable_silence_report(report)

    transcript = {
        "schema_version": "9.9",
        "source": {
            "source_file_sha256": "a" * 64,
            "file_size_bytes": 1,
        },
        "time_mapping": {"mappable": True},
        "usability": {
            "asr_timestamps_usable": True,
            "usable_for_auto_cut": True,
            "status": "usable",
        },
        "coverage": {
            "input_coverage_complete": True,
            "ownership_coverage_complete": True,
            "nonzero_coverage_complete": True,
            "uncovered_nonzero_sample_count": 0,
            "ownership_mismatch_nonzero_sample_count": 0,
        },
    }
    with pytest.raises(TranscriptUnusableError, match="schema_version"):
        require_usable_transcript(transcript)


def test_analyze_silence_runs_final_snapshot_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3D-002：最终源文件快照复核必须严格发生在声学分析完成之后。"""
    from davinci_ai_cut.silence_report import report as report_mod

    video, tr_path, _ = _make_video_and_transcript(tmp_path)
    calls = 0
    events: list[str] = []
    orig_analyze_pcm = report_mod.analyze_pcm_samples

    def _wrapped_analyze_pcm(*args: Any, **kwargs: Any) -> Any:
        events.append("analyze_start")
        result = orig_analyze_pcm(*args, **kwargs)
        events.append("analyze_end")
        return result

    def _fail_on_final(_snapshot: Any, _path: Any) -> None:
        nonlocal calls
        calls += 1
        events.append(f"recheck_{calls}")
        if calls == 2:
            raise InputMediaError("模拟最终快照复核发现源文件已修改")

    monkeypatch.setattr(report_mod, "analyze_pcm_samples", _wrapped_analyze_pcm)
    monkeypatch.setattr(report_mod, "verify_source_snapshot_unchanged", _fail_on_final)
    with pytest.raises(InputMediaError, match="最终快照复核"):
        analyze_silence(video, tr_path)
    assert calls == 2
    assert events == ["recheck_1", "analyze_start", "analyze_end", "recheck_2"]


def _make_minimal_usable_report_dict(
    *,
    video_offset: Any = "0/1",
    video_duration: Any = "1/1",
    cut_range: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造可通过严格准入校验的最小停顿报告字典。"""
    cuts = [cut_range] if cut_range is not None else []
    candidates = (
        [{"candidate_id": 1, "start_sample": 0, "end_sample": 16_000}]
        if cut_range is not None
        else []
    )
    total_cut_samples = sum(c["end_sample"] - c["start_sample"] for c in cuts)
    total_cut_dur = Fraction(total_cut_samples, 16_000)
    return {
        "schema_version": "1.0",
        "source": {
            "source_file_sha256": "a" * 64,
            "file_size_bytes": 1024,
            "analysis_audio_sample_rate": 16_000,
            "analysis_audio_sample_count": 16_000,
            "video_duration": video_duration,
        },
        "time_mapping": {
            "mappable": True,
            "video_offset": video_offset,
        },
        "usability": {
            "status": "usable",
            "usable_for_auto_cut": True,
            "reasons": [],
        },
        "config_snapshot": {"min_cut_ms": 80},
        "pause_candidates": candidates,
        "suggested_cut_ranges": cuts,
        "speech_protection_ranges": [],
        "uncertain_ranges": [],
        "summary": {
            "suggested_cut_count": len(cuts),
            "suggested_cut_duration": f"{total_cut_dur.numerator}/{total_cut_dur.denominator}",
            "overlap_with_protection_samples": 0,
            "overlap_with_uncertain_samples": 0,
            "overlap_with_guarded_breath_samples": 0,
        },
    }


@pytest.mark.parametrize(
    ("bad_offset", "match"),
    [
        ("__MISSING__", "video_offset"),
        (None, "video_offset"),
        ("bad", "video_offset"),
        ("1/0", "video_offset"),
        (0, "video_offset"),
        (True, "video_offset"),
    ],
)
def test_require_usable_silence_report_rejects_invalid_video_offset(
    bad_offset: Any, match: str
) -> None:
    """video_offset 缺失、null、非字符串或非法时必须拒绝自动剪辑准入。"""
    payload = _make_minimal_usable_report_dict(video_offset=bad_offset)
    if bad_offset == "__MISSING__":
        del payload["time_mapping"]["video_offset"]
    with pytest.raises(SilenceReportUnusableError, match=match):
        require_usable_silence_report(payload)


@pytest.mark.parametrize(
    ("bad_duration", "match"),
    [
        ("__MISSING__", "video_duration"),
        (None, "video_duration"),
        ("bad", "video_duration"),
        ("1/0", "video_duration"),
        (1, "video_duration"),
        ("0/1", "video_duration"),
        ("-1/2", "video_duration"),
    ],
)
def test_require_usable_silence_report_rejects_invalid_video_duration(
    bad_duration: Any, match: str
) -> None:
    """video_duration 缺失、null、非法或非正数时必须拒绝自动剪辑准入。"""
    payload = _make_minimal_usable_report_dict(video_duration=bad_duration)
    if bad_duration == "__MISSING__":
        del payload["source"]["video_duration"]
    with pytest.raises(SilenceReportUnusableError, match=match):
        require_usable_silence_report(payload)


def test_require_usable_silence_report_allows_zero_and_negative_offsets() -> None:
    """合法的零偏移与负偏移（裁切映射落在有效视频范围内）必须允许通过。"""
    zero_cut = {
        "source_candidate_id": 1,
        "start_sample": 0,
        "end_sample": 3_200,
        "duration": "1/5",
        "wav_start_time": "0/1",
        "wav_end_time": "1/5",
        "video_start_time": "0/1",
        "video_end_time": "1/5",
    }
    require_usable_silence_report(
        _make_minimal_usable_report_dict(
            video_offset="0/1", video_duration="1/1", cut_range=zero_cut
        )
    )

    # offset = -1/16000s, start_sample=1 => video_start_time=0/1, end_sample=3201 => 1/5
    neg_cut = {
        "source_candidate_id": 1,
        "start_sample": 1,
        "end_sample": 3_201,
        "duration": "1/5",
        "wav_start_time": "1/16000",
        "wav_end_time": "3201/16000",
        "video_start_time": "0/1",
        "video_end_time": "1/5",
    }
    require_usable_silence_report(
        _make_minimal_usable_report_dict(
            video_offset="-1/16000", video_duration="1/1", cut_range=neg_cut
        )
    )
