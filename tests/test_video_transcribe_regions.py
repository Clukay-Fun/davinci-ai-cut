"""
描述: video_transcribe 语音区域检测、硬上限分段（C01）与 token 归属窗（C02）测试。
主要功能:
    - 覆盖全静音、单/多段语音、短瞬态杂音、低音量警告、45 秒以上超长连续语音
      （低能量谷底切分与受控强制切分）、极端配置校验、边界填充、相邻重叠、
      边界精确落点、跨段偏移冲突诊断、多字符跨界与真实重复口播不被误删。
"""

from __future__ import annotations

import array
import math
from fractions import Fraction

import pytest

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.video_transcribe.models import ChunkTokenRaw, TranscribeConfig
from davinci_ai_cut.video_transcribe.speech_regions import (
    FALLBACK_METHOD_FULL_AUDIO,
    assign_tokens_with_ownership,
    compute_rms_windows,
    detect_speech_regions,
    plan_chunks,
)

# region 辅助函数


def _make_audio(
    total_sec: float,
    voiced_spans: list[tuple[float, float, float]],
    sr: int = 16_000,
) -> array.array[float]:
    """按 (start_sec, end_sec, amplitude) 生成归一化正弦测试音频。"""
    n = int(round(total_sec * sr))
    buf = array.array("f", [0.0] * n)
    for start_s, end_s, amp in voiced_spans:
        a = max(0, int(round(start_s * sr)))
        b = min(n, int(round(end_s * sr)))
        for i in range(a, b):
            buf[i] = amp * math.sin(2.0 * math.pi * 440.0 * i / sr)
    return buf


def _make_raw_token(
    idx: int,
    text: str,
    wav_time: Fraction | None,
    *,
    is_multi_char: bool = False,
    flags: list[str] | None = None,
) -> ChunkTokenRaw:
    """构造测试用 ChunkTokenRaw 对象。"""
    wt_str = f"{wav_time.numerator}/{wav_time.denominator}" if wav_time is not None else None
    return ChunkTokenRaw(
        raw_index=idx,
        text=text,
        native_timestamp_raw=float(wav_time) if wav_time is not None else "NaN",
        native_timestamp=wt_str,
        native_end_time=None,
        wav_relative_time=wt_str,
        is_multi_char=is_multi_char,
        is_empty=not text.strip(),
        flags=list(flags or []),
    )


# endregion

# region 语音区域检测与 C01 超长分段测试


def test_speech_regions_silence_single_multi_low_vol_and_transient() -> None:
    """验证全静音、单段、多段（短停顿合并/长停顿断开）、低音量与短瞬态杂音诊断。"""
    cfg = TranscribeConfig()
    sr = 16_000

    # 全静音（严格全零）：不生成兜底 ASR 区域，但保留不可直接自动剪辑的安全提示
    silent = array.array("f", [0.0] * sr)
    regs, diag, warns = detect_speech_regions(silent, sr, cfg)
    assert regs == []
    assert diag["fallback_applied"] is False
    assert diag["fallback_strategy"] == "digital_silence_marked_unusable"
    assert any("全静音" in w and "不可直接自动剪辑" in w for w in warns)

    # 短停顿 100ms 合并，长停顿 300ms 断开
    multi = _make_audio(3.0, [(0.2, 0.8, 0.3), (0.9, 1.3, 0.3), (1.6, 2.2, 0.3)], sr=sr)
    regs2, _d2, _w2 = detect_speech_regions(multi, sr, cfg)
    assert len(regs2) == 2
    assert regs2[0][0] == int(0.2 * sr)
    assert regs2[0][1] == int(1.3 * sr)
    assert regs2[1][0] == int(1.6 * sr)

    # 低音量 + 短瞬态杂音诊断
    low_transient = _make_audio(2.0, [(0.5, 0.56, 0.008), (1.0, 1.06, 0.008)], sr=sr)
    regs3, _d3, warns3 = detect_speech_regions(low_transient, sr, cfg)
    assert len(regs3) == 2
    assert any("音量偏低" in w for w in warns3)
    assert any("短于 120ms" in w for w in warns3)


def test_compute_rms_windows_short_and_incomplete_tail() -> None:
    """
    验证 compute_rms_windows 与 detect_speech_regions 不丢弃末尾不足 20ms 的样本：
      - 空音频返回空序列且带诊断警告；
      - 1ms / 10ms / 19ms / 20ms 纯音均返回 1 个窗口并检出不越界区域；
      - 语音位于音频尾部且尾部不足 20ms 时可被检出且终点精确等于总样本数。
    """
    cfg = TranscribeConfig()
    sr = 16_000

    # 空音频
    empty = array.array("f")
    e_rms, e_win = compute_rms_windows(empty, sr, window_ms=20)
    assert e_rms == [] and e_win == 320
    e_regs, e_diag, e_warns = detect_speech_regions(empty, sr, cfg)
    assert e_regs == []
    assert e_diag["fallback_strategy"] == "empty_audio_no_region"
    assert any("为空" in w for w in e_warns)

    # 1ms / 10ms / 19ms / 20ms 纯音（使用高频率保证 1ms=16 样本也有完整多周期正弦能量）
    for dur_ms in (1, 10, 19, 20):
        n = sr * dur_ms // 1000
        tone = array.array(
            "f",
            [0.3 * math.sin(2.0 * math.pi * 2000.0 * i / sr) for i in range(n)],
        )
        rms_vals, win = compute_rms_windows(tone, sr, window_ms=20)
        assert win == 320
        assert len(rms_vals) == 1
        assert rms_vals[0] > cfg.rms_min_threshold

        regs, diag, _warns = detect_speech_regions(tone, sr, cfg)
        assert regs == [(0, n)]
        assert diag["raw_region_count"] == 1
        assert diag["fallback_applied"] is False
        chunks, sr_recs, _pw = plan_chunks(tone, sr, regs, cfg)
        assert len(chunks) == 1 and len(sr_recs) == 1
        assert chunks[0].input_start_sample == 0
        assert chunks[0].input_end_sample == n

    # 语音仅位于尾部且长度不足 20ms（500ms 静音 + 10ms / 19ms 纯音）
    for tail_ms in (10, 19):
        prefix_n = sr * 500 // 1000
        tail_n = sr * tail_ms // 1000
        buf = array.array("f", [0.0] * (prefix_n + tail_n))
        for i in range(tail_n):
            buf[prefix_n + i] = 0.3 * math.sin(2.0 * math.pi * 2000.0 * i / sr)

        rms_vals, _win = compute_rms_windows(buf, sr, window_ms=20)
        assert len(rms_vals) == 26  # 25 个完整 20ms 窗 + 1 个不完整尾窗
        assert all(v == 0.0 for v in rms_vals[:25])
        assert rms_vals[25] > cfg.rms_min_threshold

        regs, diag, _warns = detect_speech_regions(buf, sr, cfg)
        assert regs == [(prefix_n, prefix_n + tail_n)]
        assert diag["raw_region_count"] == 1
        assert diag["fallback_applied"] is False
        chunks, sr_recs, _pw = plan_chunks(buf, sr, regs, cfg)
        assert len(chunks) == 1 and len(sr_recs) == 1
        assert chunks[0].core_start_sample == prefix_n
        assert chunks[0].core_end_sample == prefix_n + tail_n
        assert chunks[0].input_end_sample == prefix_n + tail_n


def test_detect_speech_regions_low_volume_fallback_contract() -> None:
    """
    验证全段 RMS 为 0.001 / 0.003 / 0.004 的低音量输入不会静默返回空区域，
    且兜底策略在 region.method、chunk.warnings 与全局 warnings 中完整可审计。
    """
    cfg = TranscribeConfig()
    sr = 16_000

    for target_rms in (0.001, 0.003, 0.004):
        amp = target_rms * math.sqrt(2.0)
        tone = _make_audio(1.0, [(0.0, 1.0, amp)], sr=sr)
        regs, diag, warns = detect_speech_regions(tone, sr, cfg)
        assert regs == [(0, sr)]
        assert diag["rms_max"] > 0.0
        assert warns  # 兜底或低音量均须保留警告

        if target_rms < cfg.rms_min_threshold:
            assert diag["raw_region_count"] == 0
            assert diag["fallback_applied"] is True
            assert diag["fallback_strategy"] == FALLBACK_METHOD_FULL_AUDIO
            assert any("兜底策略" in w for w in warns)

        region_method = FALLBACK_METHOD_FULL_AUDIO if diag["fallback_applied"] else None
        chunks, sr_recs, _pw = plan_chunks(tone, sr, regs, cfg, region_method=region_method)
        assert len(chunks) == 1 and len(sr_recs) == 1
        assert chunks[0].core_start_sample == 0 and chunks[0].core_end_sample == sr
        if diag["fallback_applied"]:
            assert sr_recs[0].method == FALLBACK_METHOD_FULL_AUDIO
            assert any("兜底 ASR 策略" in w for w in chunks[0].warnings)

    # 超长（25s）低音量音频触发兜底后仍须遵守 hard_input_max_ms 硬上限
    long_low = _make_audio(25.0, [(0.0, 25.0, 0.001 * math.sqrt(2.0))], sr=sr)
    l_regs, l_diag, l_warns = detect_speech_regions(long_low, sr, cfg)
    assert l_regs == [(0, len(long_low))]
    assert l_diag["fallback_applied"] is True
    assert any("兜底策略" in w for w in l_warns)
    l_chunks, l_recs, _lpw = plan_chunks(
        long_low,
        sr,
        l_regs,
        cfg,
        region_method=FALLBACK_METHOD_FULL_AUDIO,
    )
    assert len(l_chunks) >= 2
    assert all(r.method == FALLBACK_METHOD_FULL_AUDIO for r in l_recs)
    hard_limit_samples = int(cfg.hard_input_max_ms * sr / 1000)
    assert all((c.input_end_sample - c.input_start_sample) <= hard_limit_samples for c in l_chunks)


def test_long_continuous_speech_48s_forced_and_low_energy_splits_c01() -> None:
    """
    验证 48 秒连续语音在硬上限下被无缝切分，零样本丢失且含填充长度绝不超 hard_input_max_ms（C01）。
    """
    sr = 16_000
    cfg = TranscribeConfig(
        chunk_max_ms=20_000,
        chunk_pad_ms=300,
        hard_input_max_ms=21_000,
        split_search_ms=2_000,
    )
    hard_limit_samples = int(cfg.hard_input_max_ms * sr / 1000)

    # 场景 1：48s 平稳高能量连续语音 -> forced_split
    steady = _make_audio(48.0, [(0.0, 48.0, 0.3)], sr=sr)
    regs, _d, _w = detect_speech_regions(steady, sr, cfg)
    assert len(regs) == 1
    chunks, _sr_recs, p_warns = plan_chunks(steady, sr, regs, cfg)
    assert len(chunks) >= 3
    assert any("超长连续语音" in w for w in p_warns)
    assert any(c.split_mode == "forced_split" for c in chunks)
    # 核心区域无缝覆盖且不丢任何 1 个采样
    assert chunks[0].core_start_sample == regs[0][0]
    assert chunks[-1].core_end_sample == regs[0][1]
    for i in range(len(chunks) - 1):
        assert chunks[i].core_end_sample == chunks[i + 1].core_start_sample
        assert chunks[i].ownership_end_sample == chunks[i + 1].ownership_start_sample
        assert chunks[i].ownership_right_inclusive is False
    assert chunks[-1].ownership_right_inclusive is True
    for c in chunks:
        assert 0 <= c.input_start_sample < c.input_end_sample <= len(steady)
        assert (c.input_end_sample - c.input_start_sample) <= hard_limit_samples

    # 场景 2：48s 连续语音在 19.2s 处存在 100ms 明显低能量谷底 -> low_energy_split
    dip = _make_audio(48.0, [(0.0, 19.2, 0.3), (19.3, 48.0, 0.3)], sr=sr)
    regs2, _d2, _w2 = detect_speech_regions(dip, sr, cfg)
    assert len(regs2) == 1
    chunks2, _sr_recs2, _pw2 = plan_chunks(dip, sr, regs2, cfg)
    assert chunks2[0].split_mode == "low_energy_split"
    assert 19.15 * sr <= chunks2[0].core_end_sample <= 19.35 * sr
    for c in chunks2:
        assert (c.input_end_sample - c.input_start_sample) <= hard_limit_samples


def test_extreme_chunk_config_validation_c01() -> None:
    """验证极端冲突分段配置（如 hard_input_max_ms <= 2 * chunk_pad_ms）被明确拒绝。"""
    with pytest.raises(InputMediaError, match="剩余可用核心长度"):
        TranscribeConfig(chunk_pad_ms=500, hard_input_max_ms=1000).validate()
    with pytest.raises(InputMediaError, match="chunk_max_ms"):
        TranscribeConfig(chunk_max_ms=50).validate()
    with pytest.raises(InputMediaError, match="num_threads"):
        TranscribeConfig(num_threads=True).validate()  # type: ignore[arg-type]


# endregion

# region 约束 C02：token 时间归属窗与冲突诊断测试


def test_ownership_window_exact_boundary_overlap_and_real_repetition_c02() -> None:
    """
    验证：
      - token 恰好位于归属边界时按左闭右开仅归右段；
      - 重叠区重复 token 被排除并保留于 chunk.raw_tokens；
      - 用户真实连续重复词（如“马上马上”）不被误删。
    """
    sr = 16_000
    cfg = TranscribeConfig(chunk_max_ms=2000, chunk_pad_ms=300, hard_input_max_ms=3000)
    # 两段语音：[0.5, 1.5] 与 [1.9, 3.0]，中点界线 = 1.7s
    audio = _make_audio(3.5, [(0.5, 1.5, 0.3), (1.9, 3.0, 0.3)], sr=sr)
    regs, _d, _w = detect_speech_regions(audio, sr, cfg)
    chunks, _sr_recs, _pw = plan_chunks(audio, sr, regs, cfg)
    assert len(chunks) == 2

    boundary = Fraction(chunks[0].ownership_end_sample, sr)
    assert boundary == Fraction(17, 10)

    raw_c0 = [
        _make_raw_token(0, "马", Fraction(6, 10)),
        _make_raw_token(1, "上", Fraction(8, 10)),
        _make_raw_token(2, "马", Fraction(10, 10)),
        _make_raw_token(3, "上", Fraction(12, 10)),
        # 边界右侧重叠区误认的 token（> 1.7s），应由 chunk 1 归属
        _make_raw_token(4, "好", Fraction(18, 10)),
    ]
    raw_c1 = [
        # 恰好落在归属界线 1.7s 上的 token -> 左闭右开应归 chunk 1
        _make_raw_token(0, "你", boundary),
        _make_raw_token(1, "好", Fraction(18, 10)),
        _make_raw_token(2, "啊", Fraction(22, 10)),
    ]

    updated, top, text, dropped, _conflicts, _warns = assign_tokens_with_ownership(
        chunks,
        [raw_c0, raw_c1],
        sr,
        video_offset=Fraction(1, 10),
        conflict_window_ms=120,
    )
    # 真实重复词“马上马上”完整保留，且重叠区“好”仅保留一次
    assert text == "马上马上你好啊"
    assert len(dropped) == 1
    assert dropped[0]["text"] == "好"
    assert dropped[0]["chunk_id"] == 0
    # 原始记录无损保留
    assert len(updated[0]) == 5 and updated[0][4].ownership_kept is False
    # 界线 1.7s 上的“你”仅归属 chunk 1，且视频时间 = 1.7 + 0.1 = 1.8
    ni_tok = next(t for t in top if t.text == "你")
    assert ni_tok.chunk_id == 1
    assert ni_tok.wav_relative_time == "17/10"
    assert ni_tok.video_relative_time == "9/5"


def test_ownership_boundary_shift_and_multi_char_conflicts_c02() -> None:
    """
    验证相邻分段同一 token 时间戳偏移引发的重复/遗漏风险及多字符跨界均记录冲突诊断（C02）。
    """
    sr = 16_000
    cfg = TranscribeConfig(chunk_max_ms=2000, chunk_pad_ms=300, hard_input_max_ms=3000)
    audio = _make_audio(3.5, [(0.5, 1.5, 0.3), (1.9, 3.0, 0.3)], sr=sr)
    regs, _d, _w = detect_speech_regions(audio, sr, cfg)
    chunks, _sr_recs, _pw = plan_chunks(audio, sr, regs, cfg)
    assert len(chunks) == 2

    # 同一 token "这" 在左段偏移为 1.66s（被保留），右段偏移为 1.74s（也被保留）-> 重复风险诊断
    # 左段多字符 token "我们" 位于界线附近 -> 多字符跨界诊断
    raw_c0 = [
        _make_raw_token(0, "我们", Fraction(162, 100), is_multi_char=True),
        _make_raw_token(1, "这", Fraction(166, 100)),
    ]
    raw_c1 = [
        _make_raw_token(0, "这", Fraction(174, 100)),
        _make_raw_token(1, "个", Fraction(200, 100)),
    ]

    _updated, _top, _text, _dropped, conflicts, warns = assign_tokens_with_ownership(
        chunks,
        [raw_c0, raw_c1],
        sr,
        video_offset=Fraction(0, 1),
        conflict_window_ms=120,
    )
    kinds = {c["kind"] for c in conflicts}
    assert "possible_boundary_duplicate" in kinds
    assert "multi_char_token_near_boundary" in kinds
    assert any("不保证完全消除" in w for w in warns)


# endregion
