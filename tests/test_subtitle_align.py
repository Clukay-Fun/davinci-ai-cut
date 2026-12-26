"""文案与原片 ASR 对齐，包括旧版 align/transcribe 的分行与纠错场景。"""

import hashlib
import json
from fractions import Fraction as F
from itertools import pairwise
from pathlib import Path

import pytest

from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.common.time_math import format_fraction as fmt
from davinci_ai_cut.fcpxml_builder import TimelineMap, build_timeline_map
from davinci_ai_cut.subtitle_align import align_script
from davinci_ai_cut.subtitle_align.__main__ import main
from davinci_ai_cut.subtitle_align.text import script_units

VIDEO = b"source bytes for identity checks"


def _inputs(
    words: str | list[str],
    *,
    times: list[int] | None = None,
    cuts: tuple[tuple[int, int], ...] = (),
    offset: int = 0,
) -> tuple[dict, TimelineMap]:
    source = {
        "source_file_sha256": hashlib.sha256(VIDEO).hexdigest(),
        "file_size_bytes": len(VIDEO),
        "video_stream_index": 0,
        "audio_stream_index": 1,
        "video_start_time": "0/1",
        "audio_start_time": fmt(F(offset, 1000)),
    }
    timeline = build_timeline_map(
        F(30), F(30), [(F(a, 1000), F(b, 1000)) for a, b in cuts], source=source
    )
    starts = times if times is not None else [i * 180 for i in range(len(words))]
    return {
        "schema_version": "1.1",
        "source": source,
        "usability": {"usable_for_auto_cut": True, "asr_timestamps_usable": True},
        "time_mapping": {"mappable": True, "video_offset": fmt(F(offset, 1000))},
        "coverage": {
            "input_coverage_complete": True,
            "ownership_coverage_complete": True,
            "nonzero_coverage_complete": True,
            "uncovered_nonzero_sample_count": 0,
            "ownership_mismatch_nonzero_sample_count": 0,
        },
        "audio": {"duration": "30/1", "extracted_audio_origin": fmt(F(offset, 1000))},
        "speech_regions": [],
        "tokens": [
            {
                "token_id": i,
                "text": w,
                "timestamp_valid": True,
                "is_fallback_source": False,
                "wav_relative_time": fmt(F(t, 1000)),
                "video_relative_time": fmt(F(t + offset, 1000)),
                "native_end_time": None,
            }
            for i, (w, t) in enumerate(zip(words, starts, strict=True))
        ],
    }, timeline


def test_preserve_script_and_match_whole_amounts() -> None:
    script = "「AI」提醒，今天需要30万元！\n\n苹果、香蕉和梨\n2026年涨幅是２０.５％。"
    words = ["ai", *"提醒今天需要三十万元苹果香蕉和梨二零二六年涨幅是百分之二十点五"]
    srt, report = align_script(script, *_inputs(words))
    cues = parse_srt(srt)
    assert [c.text for c in cues] == list(filter(bool, script.splitlines()))
    assert [c["line"] for c in report["cues"]] == [1, 3, 4]
    assert all(a.end <= b.start for a, b in pairwise(cues))
    assert report["differences"] == []
    assert len(report["normalized_equivalents"]) == 3
    assert report["normalized_equivalents"][0]["heard"] == "三十万元"


@pytest.mark.parametrize("prefix", ["", "\ufeff", "1\r"])
def test_srt_only_uses_text(prefix: str) -> None:
    script = prefix + "00:05:00,200 --> 00:05:00,700\r在这里\r"
    srt, report = align_script(script, *_inputs("再这里", offset=40))
    (cue,) = parse_srt(srt)
    assert cue.text == "在这里"
    assert cue.start == F(40, 1000)
    (diff,) = report["differences"]
    assert diff["kind"] == "possible_misread" and diff["corrected_from_script"]
    assert (diff["script"], diff["heard"]) == ("在", "再")


def test_no_time_for_missing_text_and_no_global_dedup() -> None:
    script = "今天出发\n完全遗漏的句子\n明天回来\n明天回来"
    srt, report = align_script(script, *_inputs("今天出发明天回来明天回来"))
    assert [c.text for c in parse_srt(srt)] == ["今天出发", "明天回来", "明天回来"]
    (diff,) = report["differences"]
    assert diff["kind"] == "missing" and diff["line"] == 2
    assert diff["script"] == "完全遗漏的句子"
    assert diff["source_start"] is diff["timeline_start"] is None
    assert (diff["previous_token_id"], diff["next_token_id"]) == (3, 4)


def test_retake_extra_misread_and_risky_replacement() -> None:
    srt, report = align_script(
        "马上开始吧\n今天天气真好。\n不能去", *_inputs("马上马上开始吧嗯今天天汽真号都能去")
    )
    assert [c.text for c in parse_srt(srt)] == ["马上开始吧", "今天天气真好。", "能去"]
    diffs = report["differences"]
    assert [(d["kind"], d["heard"]) for d in diffs] == [
        ("repetition", "马上"),
        ("extra", "嗯"),
        ("possible_misread", "汽"),
        ("possible_misread", "号"),
        ("possible_misread", "都"),
    ]
    assert not diffs[-1]["corrected_from_script"]


@pytest.mark.parametrize(
    ("script", "heard"),
    [("需要30万元", "需要三万元"), ("需要三十万元", "需要三万元"), ("金额-30元", "金额三十元")],
)
def test_number_mismatch_never_fills_unspoken_amount(script: str, heard: str) -> None:
    srt, report = align_script(script, *_inputs(heard))
    assert [c.text for c in parse_srt(srt)] == [script[:2]]
    assert {d["kind"] for d in report["differences"]} == {"missing", "extra"}


def test_map_splits_on_cuts_never_snaps_deleted_word_or_double_offsets() -> None:
    transcript, timeline = _inputs(
        "甲乙丙丁", times=[750, 950, 1250, 1350], cuts=((1000, 1300),), offset=50
    )
    srt, report = align_script("甲乙丙丁", transcript, TimelineMap.from_dict(timeline.to_dict()))
    first, second = parse_srt(srt)
    assert (first.text, first.start, first.end) == ("甲", F(4, 5), F(1))
    assert (second.text, second.start) == ("丙丁", F(1))
    assert report["cues"][0]["display_end_method"].endswith("+overlap_cap")
    (diff,) = report["differences"]
    assert (diff["kind"], diff["heard"], diff["timeline_start"]) == ("deleted", "乙", None)


def test_cut_in_pause_or_number_has_no_cross_cut_cue() -> None:
    timings = dict(times=[600, 900, 1300, 1600], cuts=((1000, 1200),))
    srt, report = align_script("今天出发", *_inputs("今天出发", **timings))
    a, b = parse_srt(srt)
    assert a.text == "今天" and b.text == "出发" and a.end <= F(1) <= b.start
    assert report["cues"][0]["display_end_method"].endswith("+segment_cap")
    srt, report = align_script("30万元", *_inputs("三十万元", **timings))
    assert not srt and report["differences"][0]["kind"] == "interrupted_number"


def test_end_uses_rms_and_limits_fallback_without_bridging_long_pause() -> None:
    transcript, timeline = _inputs("你好世界", times=[100, 300, 2500, 2700], offset=20)
    transcript["speech_regions"] = [
        {
            "method": "rms_20ms_p95_10pct",
            "coordinate_base": "wav_relative",
            "start_time": "1/10",
            "end_time": "9/20",
        },
        {
            "method": "uncovered_nonzero_gap_fallback",
            "coordinate_base": "wav_relative",
            "start_time": "5/2",
            "end_time": "3/1",
        },
    ]
    transcript["tokens"][-1]["is_fallback_source"] = True
    srt, report = align_script("你好，世界", transcript, timeline)
    a, b = parse_srt(srt)
    assert a.text == "你好，" and a.end == F(470, 1000) and a.end < b.start
    assert b.end == F(2960, 1000)
    assert report["fallback_token_ids"] == [3]
    assert [c["display_end_method"] for c in report["cues"]] == [
        "rms_tail",
        "estimated_display_hold",
    ]


def test_single_token_multiple_lines_has_shared_onset_not_interpolation() -> None:
    srt, report = align_script("A\nI", *_inputs(["ai"]))
    (cue,) = parse_srt(srt)
    assert cue.text == "A\nI" and cue.start == 0
    assert report["differences"][0]["kind"] == "shared_onset"


@pytest.mark.parametrize("script", ["", "…", "1\n00:00:01,000 --> 00:00:00,000\n无效"])
def test_invalid_script(script: str) -> None:
    with pytest.raises(DavinciAiCutError):
        script_units(script)


@pytest.mark.parametrize(
    ("field", "key", "bad"),
    [
        ("source", "source_file_sha256", "0" * 64),
        ("source", "video_stream_index", True),
        ("time_mapping", "mappable", False),
        ("time_mapping", "video_offset", "1/2"),
        ("coverage", "ownership_mismatch_nonzero_sample_count", 1),
        ("token", "timestamp_valid", False),
        ("token", "video_relative_time", "1/0"),
        ("token", "video_relative_time", "1/2"),
        ("token", "is_fallback_source", "false"),
    ],
)
def test_gate_rejects_inconsistent_data(field: str, key: str, bad: object) -> None:
    data, timeline = _inputs("开始")
    part = data["tokens"][0] if field == "token" else data[field]
    part[key] = bad
    with pytest.raises(DavinciAiCutError):
        align_script("开始", data, timeline)


def test_cli_identity_safety_and_no_evidence(tmp_path: Path) -> None:
    video, script, transcript, mapping, out, report = [
        tmp_path / n
        for n in ("in.mov", "script.txt", "transcript.json", "map.json", "out.srt", "report.json")
    ]
    data, timeline = _inputs("你好")
    script.write_text("你好")
    transcript.write_text(json.dumps(data))
    mapping.write_text(json.dumps(timeline.to_dict()))
    args = [
        str(video),
        "--script",
        str(script),
        "--transcript",
        str(transcript),
        "--timeline-map",
        str(mapping),
        "--report",
        str(report),
        "--output",
    ]
    video.write_bytes(b"x" * len(VIDEO))
    assert main([*args, str(out)]) == 1
    assert not out.exists() and not report.exists()
    video.write_bytes(VIDEO)
    for protected in (video, script, transcript, mapping, report):
        assert main([*args, str(protected), "--overwrite"]) == 1
    assert main([*args, str(out)]) == 0
    assert "你好" in out.read_text()
    assert json.loads(report.read_text())["summary"]["cue_count"] == 1
    assert main([*args, str(out)]) == 1
    missing = tmp_path / "missing.srt"
    script.write_text("完全不相干")
    assert main([*args, str(missing), "--overwrite"]) == 2
    assert not missing.exists() and not json.loads(report.read_text())["cues"]
    assert video.read_bytes() == VIDEO


def test_partial_omission_never_interpolated() -> None:
    srt, report = align_script("我们明天出发", *_inputs("我们出发"))
    assert [c.text for c in parse_srt(srt)] == ["我们", "出发"]
    (diff,) = report["differences"]
    assert diff["script"] == "明天" and diff["source_start"] is None


def test_retake_with_filler_is_reviewable() -> None:
    srt, report = align_script("今天出发", *_inputs("今天出发嗯今天出发"))
    assert [c.text for c in parse_srt(srt)] == ["今天出发"]
    assert [(x["kind"], x["heard"]) for x in report["differences"]] == [
        ("repetition", "今天出发"),
        ("extra", "嗯"),
    ]


def test_no_asr_and_no_coverage() -> None:
    data, timeline = _inputs("")
    srt, report = align_script("你好", data, timeline)
    assert not srt and report["differences"][0]["source_start"] is None
    del data["coverage"]
    with pytest.raises(DavinciAiCutError):
        align_script("你好", data, timeline)


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("3万元", "十三万元"),
        ("三万元", "十三万元"),
        ("30万元", "一百三十万元"),
        ("30万元", "负三十万元"),
        ("负30万元", "三十万元"),
        ("3万", "三万五千元"),
        ("5元", "一点五元"),
        ("5", "百分之五"),
    ],
)
def test_do_not_accept_substring_of_larger_amount(written, spoken):
    srt, report = align_script("需要" + written, *_inputs("需要" + spoken))
    assert [c.text for c in parse_srt(srt)] == ["需要"]
    assert any(d["script"] == written and d["kind"] == "missing" for d in report["differences"])
    assert any(d["heard"] == spoken for d in report["differences"])


def test_portrait_wrap_keeps_script_timing_and_first_import_frame():
    script = "今天我们准备汇出30万元人民币\n明天见"
    words = "今天我们准备汇出三十万元人民币明天见"
    data, timeline = _inputs(
        words, times=[1534 + i * 180 for i in range(len(words))], offset=60, cuts=((0, 1000),)
    )
    old, _ = align_script(script, data, timeline)
    timeline.source.update(display_width=1080, display_height=1920)
    new, report = align_script(script, data, timeline)
    assert report["timeline_fps"] == "30/1"
    assert report["first_cue_frame"] == 18
    assert report["cues"][0]["start_ms"] == 594
    assert report["max_line_width"] == 9
    assert report["summary"]["layout_overflow_indices"] == []
    assert parse_srt(new)[0].text == "今天我们准备汇出\n30万元人民币"
    for before, after, record in zip(parse_srt(old), parse_srt(new), report["cues"], strict=True):
        assert (after.start, after.end) == (before.start, before.end)
        assert after.text.replace("\n", "") == before.text == record["script"]
        assert after.text == record["display_text"]
        assert max(record["line_widths"]) <= 9
    assert align_script(script, data, timeline, max_line_width=0)[0] == old
    timeline.source.update(display_width=1920, display_height=1080)
    assert align_script(script, data, timeline)[0] == old


def test_wrap_prefers_punctuation_and_native_pauses_without_breaking_words():
    srt, report = align_script(
        "你好，Codex！\n集合时请带上雨伞",
        *_inputs(
            ["你", "好", "Codex", *"集合时请带上雨伞"],
            times=[0, 120, 300, 500, 620, 740, 1100, 1220, 1340, 1460, 1580],
        ),
        max_line_width=5,
    )
    assert [c.text for c in parse_srt(srt)] == ["你好，\nCodex！", "集合时\n请带上雨伞"]
    assert report["cues"][0]["line_widths"] == [3, 3.75]


def test_long_caption_splits_on_evidence_only_and_respects_cut_and_offset():
    script = "大家好，今天一起看看春天的风景"
    words = script.replace("，", "")
    times = [0, 90, 210, 570, 700, 790, 900, 1040, 1160, 1500, 1640, 1820, 2000, 2160]
    data, timeline = _inputs(words, times=times, cuts=((1300, 1500),), offset=20)
    srt, report = align_script(script, data, timeline, max_line_width=4)
    cues = parse_srt(srt)
    assert len(cues) >= 3
    assert "".join(c.text.replace("\n", "") for c in cues) == script
    assert cues[0].text == "大家好，"
    assert cues[0].end == cues[1].start == F(590, 1000)
    assert report["cues"][0]["display_end_method"] == "next_token_onset"
    for cue, record in zip(cues, report["cues"], strict=True):
        assert (
            cue.start
            == timeline.map_source_time(F(times[record["token_ids"][0]] + 20, 1000)).timeline_time
        )
        assert len(timeline.map_timeline_range(cue.start, cue.end)) == 1
        assert len(cue.text.splitlines()) <= 2 and max(record["line_widths"]) <= 4
    assert all(a.end <= b.start for a, b in pairwise(cues))


@pytest.mark.parametrize("token", ["HelloWorld", "一个起点不可拆分"])
def test_unbreakable_caption_is_preserved_and_flagged(token):
    srt, report = align_script(token, *_inputs([token]), max_line_width=3)
    (cue,) = parse_srt(srt)
    assert cue.text == token
    assert report["summary"]["layout_overflow_indices"] == [1]


def test_multichar_token_can_wrap_but_never_creates_an_onset():
    srt, report = align_script(
        "甲乙丙丁戊己庚辛", *_inputs(["甲乙丙丁", "戊己庚辛"], times=[0, 540]), max_line_width=2
    )
    a, b = parse_srt(srt)
    assert (a.text, b.text) == ("甲乙\n丙丁", "戊己\n庚辛")
    assert a.end == b.start == F(54, 100)
    assert not report["summary"]["layout_overflow_indices"]


def test_no_new_cue_if_rounding_would_lose_last_token_at_cut():
    script = "一二三四五"
    srt, report = align_script(
        script,
        *_inputs(["一二三四", "五"], times=[700, 999], cuts=((1000, 1200),)),
        max_line_width=2,
    )
    (cue,) = parse_srt(srt)
    assert cue.text == script and cue.end == 1
    assert report["summary"]["layout_overflow_indices"] == [1]


def test_invalid_line_limit():
    with pytest.raises(DavinciAiCutError, match="max-line-width"):
        align_script("甲", *_inputs("甲"), max_line_width=-1)
