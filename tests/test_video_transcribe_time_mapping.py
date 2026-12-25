"""
描述: video_transcribe 音频 PTS 连续性检测与时间映射（C05）测试。
主要功能:
    - 覆盖零原点、正偏移、相对负偏移、真正负音频起始时间、非零容器原点、
      AAC priming（单位换算一致性校验）、非 priming 编码不误套规则、尾部时长差保守说明、
      单段/多段/空 edit list、正空洞、负重叠、倒退、多次微小间隙累计漂移、
      正负抵消中途漂移、候选阈值边界、缺失 PTS/duration/time_base、空扫描及不完整扫描。
"""

from __future__ import annotations

import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from davinci_ai_cut.common.time_math import parse_rational
from davinci_ai_cut.video_probe import ProbeConfig, probe_video
from davinci_ai_cut.video_transcribe.models import TranscribeConfig
from davinci_ai_cut.video_transcribe.time_mapping import (
    evaluate_time_mapping,
    inspect_edit_list_risk,
    map_wav_to_video_time,
    probe_audio_stream_detail,
    scan_audio_packets,
)

# region 辅助函数


def _make_packets(
    count: int,
    *,
    start_pts: int = 0,
    duration: int = 1024,
    gaps_at: dict[int, int] | None = None,
    first_side_data: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按给定 tick 序列生成模拟音频包列表。"""
    gaps = gaps_at or {}
    pkts: list[dict[str, Any]] = []
    cur = start_pts
    for idx in range(count):
        if idx > 0:
            cur += gaps.get(idx, 0)
        entry: dict[str, Any] = {"pts": cur, "duration": duration}
        if idx == 0 and first_side_data is not None:
            entry["side_data_list"] = first_side_data
        pkts.append(entry)
        cur += duration
    return pkts


def _audio_stream(
    *,
    codec: str = "pcm_s16le",
    time_base: str = "1/1000",
    sample_rate: str = "48000",
    start_pts: int | None = 0,
    start_time: str | None = "0.000000",
    duration_ts: int | None = 1000,
    duration: str | None = "1.000000",
) -> dict[str, Any]:
    """构造测试音频流字典。"""
    stream: dict[str, Any] = {
        "index": 1,
        "codec_type": "audio",
        "codec_name": codec,
        "time_base": time_base,
        "sample_rate": sample_rate,
    }
    if start_pts is not None:
        stream["start_pts"] = start_pts
    if start_time is not None:
        stream["start_time"] = start_time
    if duration_ts is not None:
        stream["duration_ts"] = duration_ts
    if duration is not None:
        stream["duration"] = duration
    return stream


# endregion

# region 线性映射与偏移场景测试


@pytest.mark.parametrize(
    ("v_start", "a_start_pts", "tb", "expected_offset", "wav_t", "expected_video_t"),
    [
        (Fraction(0, 1), 0, "1/1000", Fraction(0, 1), Fraction(1, 2), Fraction(1, 2)),
        (Fraction(0, 1), 250, "1/1000", Fraction(1, 4), Fraction(1, 2), Fraction(3, 4)),
        (Fraction(1, 5), 0, "1/1000", Fraction(-1, 5), Fraction(1, 2), Fraction(3, 10)),
        # 真正负音频起始时间且允许产出负视频相对时间（绝不截断为 0）
        (Fraction(0, 1), -200, "1/1000", Fraction(-1, 5), Fraction(1, 10), Fraction(-1, 10)),
        # 非零容器时间原点
        (Fraction(57, 5), 11540, "1/1000", Fraction(7, 50), Fraction(1, 2), Fraction(16, 25)),
    ],
)
def test_time_mapping_offsets_and_negative_allowed(
    v_start: Fraction,
    a_start_pts: int,
    tb: str,
    expected_offset: Fraction,
    wav_t: Fraction,
    expected_video_t: Fraction,
) -> None:
    """验证零原点、正偏移、相对负偏移、真正负 audio_start_time 与非零容器原点。"""
    pkts = _make_packets(10, start_pts=a_start_pts, duration=100)
    tm, origin, _tail, _note = evaluate_time_mapping(
        video_start_time=v_start,
        audio_stream=_audio_stream(time_base=tb, start_pts=a_start_pts, start_time=None),
        packets=pkts,
        wav_duration=Fraction(1, 1),
        config=TranscribeConfig(),
    )
    assert tm.mappable is True
    assert tm.status == "mapped_linear"
    assert origin == Fraction(a_start_pts, 1000)
    assert tm.video_offset == f"{expected_offset.numerator}/{expected_offset.denominator}"
    assert map_wav_to_video_time(wav_t, tm) == expected_video_t


def test_aac_priming_unit_conversion_and_tail_diff_note() -> None:
    """
    验证 AAC priming（Skip Samples 单位换算至 time_base）闭合校验通过，
    且尾部时长差不做武断归因。
    """
    # time_base=1/96000（特意与 sample_rate=48000 不同，测试单位换算！）
    # skip_samples=2112 @ 48kHz == 4224 @ 96kHz；first_pts=-3582 -> start_pts=642
    pkts = _make_packets(
        10,
        start_pts=-3582,
        duration=2048,
        first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 2112}],
    )
    tm, origin, tail_diff, tail_note = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(
            codec="aac",
            time_base="1/96000",
            sample_rate="48000",
            start_pts=642,
            start_time=None,
            duration_ts=96000,
        ),
        packets=pkts,
        wav_duration=Fraction(16080, 16000),
        config=TranscribeConfig(),
    )
    assert tm.mappable is True
    assert tm.priming_skip_samples == 2112
    assert tm.priming_consistent_with_start_pts is True
    assert origin == Fraction(642, 96000)
    assert tail_diff == Fraction(1, 200)
    assert tail_note is not None and "不凭差值小于一帧武断归因" in tail_note


def test_aac_priming_mismatch_and_non_priming_codec_isolation() -> None:
    """
    验证 priming 不闭合时保守拒映；非 priming 编码不套用 AAC Skip Samples 规则。
    """
    bad_priming_pkts = _make_packets(
        5,
        start_pts=-1024,
        duration=1024,
        first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 512}],
    )
    tm_bad, origin_bad, _td, _tn = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(
            codec="aac",
            time_base="1/48000",
            sample_rate="48000",
            start_pts=0,
            start_time=None,
        ),
        packets=bad_priming_pkts,
        wav_duration=Fraction(1, 1),
        config=TranscribeConfig(),
    )
    assert tm_bad.mappable is False
    assert tm_bad.status == "unmapped_unknown"
    assert tm_bad.priming_consistent_with_start_pts is False
    assert origin_bad is None

    # PCM 带 Skip Samples 伪字段时不得套用 AAC priming 校验规则
    pcm_pkts = _make_packets(
        5,
        start_pts=0,
        duration=100,
        first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 999}],
    )
    tm_pcm, _origin_pcm, _td2, _tn2 = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(codec="pcm_s16le", time_base="1/1000", start_pts=0),
        packets=pcm_pkts,
        wav_duration=Fraction(1, 2),
        config=TranscribeConfig(),
    )
    assert tm_pcm.mappable is True
    assert tm_pcm.priming_consistent_with_start_pts is None


# endregion

# region PTS 连续性、累计漂移与抵消测试


def test_pts_gap_overlap_regression_and_threshold_boundaries() -> None:
    """验证单次正空洞、负重叠、倒退及 5ms 候选默认阈值精确边界。"""
    cfg = TranscribeConfig(pts_gap_threshold_ms=5.0, pts_drift_threshold_ms=10.0)
    stream = _audio_stream(time_base="1/1000", start_pts=0)

    # 恰好等于 5ms：通过
    pkts_ok = _make_packets(5, duration=100, gaps_at={2: 5})
    tm_ok, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_ok,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_ok.mappable is True

    # 6ms > 5ms：拒映
    pkts_gap = _make_packets(5, duration=100, gaps_at={2: 6})
    tm_gap, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_gap,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_gap.mappable is False
    assert tm_gap.status == "unmapped_audio_pts_discontinuity"
    assert tm_gap.video_offset is None

    # -6ms 负重叠：拒映
    pkts_ov = _make_packets(5, duration=100, gaps_at={2: -6})
    tm_ov, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_ov,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_ov.mappable is False
    assert tm_ov.status == "unmapped_audio_pts_discontinuity"

    # PTS 倒退：拒映
    pkts_reg = [
        {"pts": 0, "duration": 100},
        {"pts": 100, "duration": 100},
        {"pts": 50, "duration": 100},
    ]
    tm_reg, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_reg,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_reg.mappable is False
    assert tm_reg.status == "unmapped_audio_pts_discontinuity"
    assert tm_reg.regression_count == 1


def test_cumulative_drift_and_canceling_midway_drift() -> None:
    """
    验证多次微小间隙累计超限，以及正负间隙相互抵消但中途存在明显漂移时均被拦截（C05）。
    """
    cfg = TranscribeConfig(pts_gap_threshold_ms=5.0, pts_drift_threshold_ms=10.0)
    stream = _audio_stream(time_base="1/1000", start_pts=0)

    # 累计单向漂移：每次 +2ms（低于 5ms 单次阈值），共 6 次 = +12ms > 10ms
    pkts_mono = _make_packets(8, duration=100, gaps_at={i: 2 for i in range(1, 7)})
    tm_mono, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_mono,
        wav_duration=Fraction(1, 1),
        config=cfg,
    )
    assert tm_mono.mappable is False
    assert tm_mono.status == "unmapped_audio_pts_discontinuity"
    assert tm_mono.max_abs_cumulative_drift == "3/250"
    assert tm_mono.final_net_drift == "3/250"

    # 正负抵消但中途漂移超限：+4, +4, +4（中途 +12ms）后 -4, -4, -4（最终净偏移 0）
    pkts_cancel = _make_packets(
        8,
        duration=100,
        gaps_at={1: 4, 2: 4, 3: 4, 4: -4, 5: -4, 6: -4},
    )
    tm_cancel, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_cancel,
        wav_duration=Fraction(1, 1),
        config=cfg,
    )
    assert tm_cancel.mappable is False
    assert tm_cancel.status == "unmapped_audio_pts_discontinuity"
    assert tm_cancel.final_net_drift == "0/1"
    assert tm_cancel.max_abs_cumulative_drift == "3/250"


def test_coarse_timebase_1tick_floor_rounding_vs_real_1ms_gaps() -> None:
    """
    验证 Matroska 等粗粒度 time_base=1/1000 下 duration 向下取整产生的 +1 tick 量化抖动
    （当 pts 跨度与实测 WAV 时长守恒时）不被误判；而真实 1ms×12 空洞（不守恒）仍被拦截。
    """
    cfg = TranscribeConfig(pts_gap_threshold_ms=5.0, pts_drift_threshold_ms=10.0)
    stream = _audio_stream(codec="pcm_s16le", time_base="1/1000", start_pts=0)

    # 模拟 47 包 21.333ms 音频（floor(duration)=21ms，真实 wav_duration=1.000s）
    rounding_pkts = _make_packets(
        47,
        duration=21,
        gaps_at={i: 1 for i in range(2, 47, 3)},
    )
    tm_ok, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=rounding_pkts,
        wav_duration=Fraction(1002, 1000),  # 与 pts_span=1002ms 一致
        config=cfg,
    )
    assert tm_ok.mappable is True

    # 同样是 +1 tick × 15 次，但真实解码音频不含这些空洞（wav_duration=987ms != 1002ms）-> 严格拦截
    real_gap_pkts = rounding_pkts
    tm_bad, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=real_gap_pkts,
        wav_duration=Fraction(987, 1000),
        config=cfg,
    )
    assert tm_bad.mappable is False
    assert tm_bad.status == "unmapped_audio_pts_discontinuity"


def test_missing_metadata_empty_incomplete_and_edit_list_rejection() -> None:
    """
    验证 PTS/duration/time_base 缺失、空扫描、不完整扫描、起始时间缺失及复杂 edit list 拒映。
    """
    cfg = TranscribeConfig()
    pkts = _make_packets(4, duration=100)

    # 视频起始时间缺失
    tm_v, *_ = evaluate_time_mapping(
        video_start_time=None,
        audio_stream=_audio_stream(),
        packets=pkts,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_v.mappable is False and tm_v.status == "unmapped_missing_start_time"

    # 音频起始时间缺失
    tm_a, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(start_pts=None, start_time=None),
        packets=pkts,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_a.mappable is False and tm_a.status == "unmapped_missing_start_time"

    # 无效 time_base
    tm_tb, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(time_base="0/0"),
        packets=pkts,
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_tb.mappable is False and tm_tb.status == "unmapped_unknown"

    # 空扫描
    tm_empty, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(),
        packets=[],
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_empty.mappable is False and tm_empty.status == "unmapped_audio_pts_missing"

    # PTS 缺失
    tm_miss_pts, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(),
        packets=[{"pts": 0, "duration": 100}, {"pts": None, "duration": 100}],
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_miss_pts.mappable is False and tm_miss_pts.status == "unmapped_audio_pts_missing"

    # duration 缺失
    tm_miss_dur, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(),
        packets=[{"pts": 0, "duration": 100}, {"pts": 100, "duration": None}],
        wav_duration=Fraction(1, 2),
        config=cfg,
    )
    assert tm_miss_dur.mappable is False and tm_miss_dur.status == "unmapped_audio_pts_missing"

    # 扫描未完整完成
    tm_inc, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(),
        packets=pkts,
        wav_duration=Fraction(1, 2),
        config=cfg,
        scan_complete=False,
    )
    assert tm_inc.mappable is False and tm_inc.status == "unmapped_unknown"

    # 多段或空 edit list
    tm_elst, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=_audio_stream(),
        packets=pkts,
        wav_duration=Fraction(1, 2),
        config=cfg,
        edit_list_result=("multi_segment_elst", False, "检测到 2 段 edit list"),
    )
    assert tm_elst.mappable is False and tm_elst.status == "unmapped_edit_list_unsupported"
    assert map_wav_to_video_time(Fraction(1, 4), tm_elst) is None


def test_real_edit_list_and_discontinuous_ts_integration(tmp_path: Path) -> None:
    """
    集成测试：验证真实单段 MP4 edit list 可识别放行，以及拼接 TS 的 PTS 空洞被拦截。
    """
    assert shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

    # 1. 单段 edit list MP4 + AAC
    mp4 = tmp_path / "single_elst.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=25:d=0.6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=0.6",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(mp4),
        ],
        check=True,
    )
    status, supported, _reason = inspect_edit_list_risk(mp4, 1)
    assert supported is True
    assert status.startswith("single_elst_media_time_") or status == "no_elst_detected"

    # 2. 二进制拼接 MPEG-TS 产生真实音频 PTS 空洞
    seg_a = tmp_path / "a.ts"
    seg_b = tmp_path / "b.ts"
    for target, ts_offset in ((seg_a, "0.0"), (seg_b, "1.2")):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=160x120:r=25:d=0.4",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000:duration=0.4",
                "-output_ts_offset",
                ts_offset,
                "-c:v",
                "libx264",
                "-c:a",
                "mp2",
                "-ar",
                "48000",
                str(target),
            ],
            check=True,
        )
    joined = tmp_path / "joined.ts"
    joined.write_bytes(seg_a.read_bytes() + seg_b.read_bytes())
    j_meta = probe_video(joined, config=ProbeConfig(deep_vfr=False))
    assert j_meta.audio_stream_index is not None
    j_audio_stream = probe_audio_stream_detail(joined, j_meta.audio_stream_index)
    pkts = scan_audio_packets(joined, j_meta.audio_stream_index)
    tm, *_ = evaluate_time_mapping(
        video_start_time=parse_rational(j_meta.video_start_time),
        audio_stream=j_audio_stream,
        packets=pkts,
        wav_duration=Fraction(4, 5),
        config=TranscribeConfig(),
    )
    assert tm.mappable is False
    assert tm.status == "unmapped_audio_pts_discontinuity"


# endregion
