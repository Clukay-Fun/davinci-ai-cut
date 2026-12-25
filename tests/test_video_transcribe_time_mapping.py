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
from davinci_ai_cut.video_transcribe.audio import (
    extract_audio_to_wav,
    inspect_and_validate_wav,
    managed_temp_wav,
)
from davinci_ai_cut.video_transcribe.models import TranscribeConfig
from davinci_ai_cut.video_transcribe.time_mapping import (
    EditListEntry,
    EditListInfo,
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
    status_info = inspect_edit_list_risk(mp4, 1)
    assert status_info.supported is True
    assert (
        status_info.status.startswith("single_elst_media_time_")
        or status_info.status == "no_elst_detected"
    )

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

# region 阶段 2C.4：双段 elst 白名单、跨时间基准校验与量化漏洞回归


def _build_bmff_box(box_type: bytes, payload: bytes) -> bytes:
    """构造最小 ISO BMFF box 二进制字节串。"""
    import struct

    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


def _build_minimal_mov_bytes(
    *,
    movie_timescale: int,
    tracks_spec: list[tuple[int, bytes, int, list[tuple[int, int, int, int]]]],
) -> bytes:
    """
    构造含 mvhd + 多条 trak（tkhd/mdhd/hdlr/elst）的最小合法 ISO BMFF 字节流。

    tracks_spec 每项为 (track_id, handler_4b, media_timescale, [(sd, mt, mr_i, mr_f), ...])。
    """
    import struct

    mvhd_payload = struct.pack(">B3sIIII", 0, b"\x00\x00\x00", 0, 0, movie_timescale, 2000)
    moov_children = [_build_bmff_box(b"mvhd", mvhd_payload)]
    for tid, handler, md_ts, elst_entries in tracks_spec:
        tkhd = _build_bmff_box(b"tkhd", struct.pack(">B3sIII", 0, b"\x00\x00\x00", 0, 0, tid))
        mdhd = _build_bmff_box(
            b"mdhd",
            struct.pack(">B3sIIII", 0, b"\x00\x00\x00", 0, 0, md_ts, 48000),
        )
        hdlr = _build_bmff_box(b"hdlr", b"\x00" * 8 + handler + b"\x00" * 12)
        mdia = _build_bmff_box(b"mdia", mdhd + hdlr)
        children = tkhd + mdia
        if elst_entries:
            elst_body = struct.pack(">B3sI", 0, b"\x00\x00\x00", len(elst_entries))
            for sd, mt, mr_i, mr_f in elst_entries:
                elst_body += struct.pack(">Iihh", sd, mt, mr_i, mr_f)
            edts = _build_bmff_box(b"edts", _build_bmff_box(b"elst", elst_body))
            children += edts
        moov_children.append(_build_bmff_box(b"trak", children))
    return _build_bmff_box(b"ftyp", b"qt  \x00\x00\x00\x00") + _build_bmff_box(
        b"moov", b"".join(moov_children)
    )


def test_dual_elst_allowed_cases_different_timescales_and_multi_track(tmp_path: Path) -> None:
    """
    验证应允许映射的情形：
      - 无 elst 正常媒体；
      - 单段 elst；
      - 前导空编辑段 + 单一有效媒体段（含不同 movie/media timescale、不同偏移与 priming）；
      - 多音轨容器中准确关联选定音轨 id，不受非选中复杂轨干扰。
    """
    cfg = TranscribeConfig()

    # 1. 多音轨：track_id=2 为复杂 3 段 elst（未选中），track_id=3 为简单双段（选中）
    # movie_timescale=1000, media_timescale=48000; empty=125ms(6000 ticks@48k), valid=1000ms
    mov = tmp_path / "multi.mov"
    mov.write_bytes(
        _build_minimal_mov_bytes(
            movie_timescale=1000,
            tracks_spec=[
                (1, b"vide", 30, [(1125, 0, 1, 0)]),
                (2, b"soun", 48000, [(100, 0, 1, 0), (200, -1, 1, 0), (300, 5000, 1, 0)]),
                (3, b"soun", 48000, [(125, -1, 1, 0), (1000, 2048, 1, 0)]),
            ],
        )
    )
    selected_stream = _audio_stream(
        codec="aac",
        time_base="1/48000",
        sample_rate="48000",
        start_pts=6000,
        start_time=None,
        duration_ts=54000,
    )
    selected_stream["id"] = "0x3"
    info = inspect_edit_list_risk(mov, 2, audio_stream=selected_stream)
    assert info.supported is True
    assert info.track_id == 3
    assert info.movie_timescale == 1000 and info.media_timescale == 48000

    # 首包 pts = 6000 - 2048 = 3952；Skip Samples = 2048（不同 priming 数值验证）
    pkts = _make_packets(
        48,
        start_pts=3952,
        duration=1024,
        first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 2048}],
    )
    tm, origin, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=selected_stream,
        packets=pkts,
        wav_duration=Fraction(1005, 1000),
        config=cfg,
        edit_list_result=info,
    )
    assert tm.mappable is True
    assert tm.edit_list_status == "leading_empty_plus_single_elst_verified"
    assert tm.priming_consistent_with_start_pts is True
    assert origin == Fraction(1, 8)
    assert tm.video_offset == "1/8"

    # 2. 无 elst 正常媒体
    no_elst = tmp_path / "plain.mov"
    no_elst.write_bytes(
        _build_minimal_mov_bytes(
            movie_timescale=1000,
            tracks_spec=[(1, b"vide", 30, []), (2, b"soun", 48000, [])],
        )
    )
    plain_stream = _audio_stream(codec="pcm_s16le", time_base="1/48000", start_pts=0)
    plain_stream["id"] = "0x2"
    plain_info = inspect_edit_list_risk(no_elst, 1, audio_stream=plain_stream)
    assert plain_info.supported is True and plain_info.status == "no_elst_detected"


def test_dual_elst_rejected_cases(tmp_path: Path) -> None:
    """
    验证全部必须拒映的情形：
      双有效段、尾部/中途空段、3 段复杂、非 1.0 速率、轨道归属不明、容器截断、
      前导空段与 audio_start_time 不一致、media_time 与 priming 不一致、
      解码 WAV 时长明显不一致。
    """
    cfg = TranscribeConfig()

    def _check_mov_reject(
        name: str,
        tracks_spec: list[tuple[int, bytes, int, list[tuple[int, int, int, int]]]],
        stream_id: str | None = "0x2",
    ) -> EditListInfo:
        p = tmp_path / f"{name}.mov"
        p.write_bytes(_build_minimal_mov_bytes(movie_timescale=1000, tracks_spec=tracks_spec))
        st = _audio_stream(codec="aac", time_base="1/48000", start_pts=0)
        if stream_id is not None:
            st["id"] = stream_id
        info = inspect_edit_list_risk(p, 1, audio_stream=st)
        assert info.supported is False, f"{name} 应当拒映"
        return info

    # 1. 两个有效媒体段
    assert (
        _check_mov_reject(
            "two_valid",
            [(2, b"soun", 48000, [(500, 0, 1, 0), (500, 1024, 1, 0)])],
        ).status
        == "two_valid_media_segments_elst"
    )
    # 2. 尾部空编辑段
    assert (
        _check_mov_reject(
            "trailing_empty",
            [(2, b"soun", 48000, [(500, 0, 1, 0), (500, -1, 1, 0)])],
        ).status
        == "trailing_empty_edit_elst"
    )
    # 3. 3 段复杂（含中途空段）
    assert (
        _check_mov_reject(
            "three_seg",
            [(2, b"soun", 48000, [(100, -1, 1, 0), (400, 0, 1, 0), (100, -1, 1, 0)])],
        ).status
        == "multi_segment_elst"
    )
    # 4. 非正常播放速率（2.0x 或小数部分非 0）
    assert (
        _check_mov_reject(
            "rate_2x",
            [(2, b"soun", 48000, [(100, -1, 1, 0), (900, 0, 2, 0)])],
        ).status
        == "non_unit_media_rate"
    )
    assert (
        _check_mov_reject(
            "rate_frac",
            [(2, b"soun", 48000, [(100, -1, 1, 0), (900, 0, 1, 1)])],
        ).status
        == "non_unit_media_rate"
    )
    # 5. 轨道归属不明确（缺失 id / 指向 vide 轨 / 重复 track_id）
    assert (
        _check_mov_reject(
            "missing_id", [(2, b"soun", 48000, [(500, 0, 1, 0)])], stream_id=None
        ).status
        == "track_attribution_ambiguous"
    )
    assert (
        _check_mov_reject(
            "wrong_handler", [(2, b"vide", 30, [(500, 0, 1, 0)])], stream_id="0x2"
        ).status
        == "track_attribution_ambiguous"
    )
    assert (
        _check_mov_reject(
            "dup_track_id",
            [(2, b"soun", 48000, [(500, 0, 1, 0)]), (2, b"soun", 48000, [(500, 0, 1, 0)])],
        ).status
        == "track_attribution_ambiguous"
    )

    # 6. 容器截断/损坏绝不能当成“无编辑列表”
    corrupt = tmp_path / "corrupt.mov"
    corrupt.write_bytes(b"\x00\x00\x00\x20moov\x00\x00")
    st_corrupt = _audio_stream()
    st_corrupt["id"] = "0x2"
    c_info = inspect_edit_list_risk(corrupt, 1, audio_stream=st_corrupt)
    assert c_info.supported is False and c_info.status == "elst_parse_failed"

    # 7. movie_timescale 缺失/非正
    bad_info = EditListInfo(
        status="leading_empty_plus_single_elst_candidate",
        supported=True,
        movie_timescale=None,
        media_timescale=48000,
        track_id=2,
        entries=(EditListEntry(100, -1, 1, 0), EditListEntry(1000, 1024, 1, 0)),
    )
    pkts_ok = _make_packets(
        48,
        start_pts=3776,
        duration=1024,
        first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 1024}],
    )
    st_aac = _audio_stream(codec="aac", time_base="1/48000", start_pts=4800, start_time=None)
    tm_ts, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=st_aac,
        packets=pkts_ok,
        wav_duration=Fraction(1, 1),
        config=cfg,
        edit_list_result=bad_info,
    )
    assert tm_ts.mappable is False and tm_ts.status == "unmapped_edit_list_unsupported"

    # 8. 前导空段时长（100ms）与音频起始时间（200ms）不一致
    mismatch_origin = EditListInfo(
        status="leading_empty_plus_single_elst_candidate",
        supported=True,
        movie_timescale=1000,
        media_timescale=48000,
        track_id=2,
        entries=(EditListEntry(100, -1, 1, 0), EditListEntry(1000, 1024, 1, 0)),
    )
    st_200ms = _audio_stream(codec="aac", time_base="1/48000", start_pts=9600, start_time=None)
    tm_org, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=st_200ms,
        packets=_make_packets(
            48,
            start_pts=8576,
            duration=1024,
            first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 1024}],
        ),
        wav_duration=Fraction(1, 1),
        config=cfg,
        edit_list_result=mismatch_origin,
    )
    assert tm_org.mappable is False and tm_org.edit_list_status == "dual_elst_origin_mismatch"

    # 9. media_time（1024）与 Skip Samples（2112）不一致
    tm_pm, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=st_aac,
        packets=_make_packets(
            48,
            start_pts=2688,
            duration=1024,
            first_side_data=[{"side_data_type": "Skip Samples", "skip_samples": 2112}],
        ),
        wav_duration=Fraction(1, 1),
        config=cfg,
        edit_list_result=EditListInfo(
            status="leading_empty_plus_single_elst_candidate",
            supported=True,
            movie_timescale=1000,
            media_timescale=48000,
            track_id=2,
            entries=(EditListEntry(100, -1, 1, 0), EditListEntry(1000, 1024, 1, 0)),
        ),
    )
    assert tm_pm.mappable is False and tm_pm.edit_list_status == "elst_priming_mismatch"

    # 10. 解码 WAV 时长（0.800s）与有效媒体段（1.000s）明显不一致
    tm_dur, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=st_aac,
        packets=pkts_ok,
        wav_duration=Fraction(4, 5),
        config=cfg,
        edit_list_result=EditListInfo(
            status="leading_empty_plus_single_elst_candidate",
            supported=True,
            movie_timescale=1000,
            media_timescale=48000,
            track_id=2,
            entries=(EditListEntry(100, -1, 1, 0), EditListEntry(1000, 1024, 1, 0)),
        ),
    )
    assert tm_dur.mappable is False and tm_dur.edit_list_status == "decoded_wav_duration_mismatch"


def test_coarse_quantization_canceling_and_mixed_burst_rejected() -> None:
    """
    验证第七节：
      - 连续 +1ms×12 后 -1ms×12（净漂移为 0、中途 +12ms）必须拒绝；
      - 正常均匀量化与突发 +1ms 间隙混合（总时长凑巧守恒）必须拒绝。
    """
    cfg = TranscribeConfig(pts_gap_threshold_ms=5.0, pts_drift_threshold_ms=10.0)
    stream = _audio_stream(codec="pcm_s16le", time_base="1/1000", start_pts=0)

    # 1. +1ms×12 再 -1ms×12（max_abs_gap_ticks == 1, final_net_drift == 0, 中途 +12ms）
    gaps_cancel: dict[int, int] = {i: 1 for i in range(1, 13)}
    gaps_cancel.update({i: -1 for i in range(13, 25)})
    pkts_cancel = _make_packets(26, duration=21, gaps_at=gaps_cancel)
    # 故意令 wav_duration 与 pts_span 一致，确保不是靠总跨度差拦住的
    pts_span_ms = (pkts_cancel[-1]["pts"] + pkts_cancel[-1]["duration"]) - pkts_cancel[0]["pts"]
    tm_cancel, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_cancel,
        wav_duration=Fraction(pts_span_ms, 1000),
        config=cfg,
    )
    assert tm_cancel.mappable is False
    assert tm_cancel.status == "unmapped_audio_pts_discontinuity"
    assert tm_cancel.final_net_drift == "0/1"
    assert tm_cancel.max_abs_cumulative_drift == "3/250"

    # 2. 突发混合：前 12 包连续 +1ms，后 36 包全是 0（总跨度凑巧匹配 wav_duration）
    gaps_burst = {i: 1 for i in range(1, 13)}
    pkts_burst = _make_packets(48, duration=21, gaps_at=gaps_burst)
    span_burst_ms = (pkts_burst[-1]["pts"] + pkts_burst[-1]["duration"]) - pkts_burst[0]["pts"]
    tm_burst, *_ = evaluate_time_mapping(
        video_start_time=Fraction(0, 1),
        audio_stream=stream,
        packets=pkts_burst,
        wav_duration=Fraction(span_burst_ms, 1000),
        config=cfg,
    )
    assert tm_burst.mappable is False
    assert tm_burst.status == "unmapped_audio_pts_discontinuity"


def test_synth_dual_elst_pulse_decoding_integration(tmp_path: Path) -> None:
    """
    合成双脉冲真实 FFmpeg 解码验证：
      构造含“前导空编辑段(media_time=-1) + 有效媒体段(media_time>=0)”的双段 elst MOV，
      验证提取 WAV 后两个脉冲的映射结果均精确无重复叠加空段或 priming。
    """
    import math
    import struct
    import wave

    assert shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
    sr = 48_000
    total = sr * 2
    samples = [0] * total
    for t_sec in (0.4, 1.3):
        s_idx = int(t_sec * sr)
        for i in range(int(0.04 * sr)):
            samples[s_idx + i] = int(0.8 * 32767 * math.sin(2.0 * math.pi * 1000.0 * i / sr))
    pulse_wav = tmp_path / "pulse.wav"
    with wave.open(str(pulse_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{total}h", *samples))

    # 先编出带 AAC priming 的基准 MP4，再以 -itsoffset 0.150 + -c:a copy 构造双段 elst MOV
    base_mp4 = tmp_path / "base_aac.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=30:d=2.0",
            "-i",
            str(pulse_wav),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-b:a",
            "128k",
            str(base_mp4),
        ],
        check=True,
    )
    dual_mov = tmp_path / "dual_elst_priming.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=30:d=2.3",
            "-itsoffset",
            "0.150",
            "-i",
            str(base_mp4),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            str(dual_mov),
        ],
        check=True,
    )
    meta = probe_video(dual_mov, config=ProbeConfig(deep_vfr=False))
    assert meta.audio_stream_index is not None
    a_stream = probe_audio_stream_detail(dual_mov, meta.audio_stream_index)
    info = inspect_edit_list_risk(dual_mov, meta.audio_stream_index, audio_stream=a_stream)
    assert info.supported is True
    assert len(info.entries) == 2 and info.entries[0].media_time == -1
    assert info.entries[1].media_time >= 0

    pkts = scan_audio_packets(dual_mov, meta.audio_stream_index)
    with managed_temp_wav() as out_wav:
        extract_audio_to_wav(dual_mov, meta.audio_stream_index, out_wav)
        _sr, _ch, _sw, nframes, wav_dur = inspect_and_validate_wav(out_wav)
        tm, origin, *_ = evaluate_time_mapping(
            video_start_time=parse_rational(meta.video_start_time),
            audio_stream=a_stream,
            packets=pkts,
            wav_duration=wav_dur,
            config=TranscribeConfig(),
            edit_list_result=info,
        )
        assert tm.mappable is True
        assert tm.edit_list_status == "leading_empty_plus_single_elst_verified"
        assert origin == parse_rational(meta.audio_start_time)

        # 实测解码 WAV 中的双脉冲起点并映射至视频相对时间（预期：550ms 与 1450ms）
        with wave.open(str(out_wav), "rb") as wf:
            raw = wf.readframes(nframes)
        pcm = struct.unpack(f"<{nframes}h", raw)
        peak = max(abs(x) for x in pcm)
        thresh = int(peak * 0.25)
        onsets_ms: list[float] = []
        in_p = False
        last_hi = -10_000
        for idx, val in enumerate(pcm):
            if abs(val) >= thresh:
                if not in_p:
                    onsets_ms.append(idx / 16_000 * 1000.0)
                    in_p = True
                last_hi = idx
            elif in_p and idx - last_hi >= 320:
                in_p = False
        assert len(onsets_ms) == 2
        offset_ms = float(Fraction(tm.video_offset or "0/1")) * 1000.0
        mapped_ms = [round(t + offset_ms, 2) for t in onsets_ms]
        assert mapped_ms[0] == pytest.approx(550.0, abs=2.0)
        assert mapped_ms[1] == pytest.approx(1450.0, abs=2.0)


# endregion
