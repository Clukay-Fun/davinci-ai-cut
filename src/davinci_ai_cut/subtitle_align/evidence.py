"""核对转录身份、覆盖审计及坐标，不重跑 ASR。"""

from dataclasses import dataclass
from fractions import Fraction

from davinci_ai_cut.common.errors import InputMediaError
from davinci_ai_cut.video_transcribe import require_usable_transcript

from .text import normalized


@dataclass(frozen=True)
class Point:
    token_id: int
    raw: str
    key: str
    time: Fraction
    fallback: bool


def _time(value: object) -> Fraction:
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError):
            pass
    raise InputMediaError(f"转录时间无效：{value!r}")


def _objects(data: object, field: str) -> list[dict]:
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise InputMediaError(f"转录 {field} 必须是对象数组。")
    return data


def read_evidence(data: dict, source: dict) -> tuple[list[Point], list[tuple[Fraction, Fraction]]]:
    for key in ("time_mapping", "usability", "audio", "source"):
        if not isinstance(data.get(key), dict):
            raise InputMediaError(f"转录缺少有效的 {key}。")
    if not isinstance(data["usability"].get("reasons", []), list):
        raise InputMediaError("转录 usability.reasons 格式错误。")
    require_usable_transcript(data)
    if data["usability"].get("time_mapping_mappable", True) is not True:
        raise InputMediaError("转录标记时间不可映射。")
    src = data["source"]
    for key in (
        "source_file_sha256",
        "file_size_bytes",
        "video_stream_index",
        "audio_stream_index",
        "video_start_time",
        "audio_start_time",
    ):
        value = src.get(key)
        if value is None or type(value) is not type(source.get(key)) or value != source[key]:
            raise InputMediaError(f"转录与时间线的素材信息不一致：{key}")
    for key in ("video_stream_index", "audio_stream_index"):
        if type(src[key]) is not int or src[key] < 0:
            raise InputMediaError(f"转录流索引无效：{key}")
    _time(src["audio_start_time"])
    offset = _time(data["time_mapping"].get("video_offset"))
    origin = _time(data["audio"].get("extracted_audio_origin"))
    if origin - _time(src["video_start_time"]) != offset:
        raise InputMediaError("转录的音频起点与视频偏移不一致。")
    duration = _time(data["audio"].get("duration"))
    points = []
    previous = Fraction(0)
    for i, token in enumerate(_objects(data.get("tokens"), "tokens")):
        raw = token.get("text")
        fallback = token.get("is_fallback_source")
        if (
            type(token.get("token_id")) is not int
            or token["token_id"] != i
            or token.get("timestamp_valid") is not True
            or not isinstance(raw, str)
            or not isinstance(fallback, bool)
        ):
            raise InputMediaError(f"转录 token {i} 的编号、时间状态、正文或来源无效。")
        time = _time(token.get("video_relative_time"))
        wav = _time(token.get("wav_relative_time"))
        if not previous <= wav <= duration or time != wav + offset:
            raise InputMediaError(f"转录 token {i} 的时间倒退、越界或映射错误。")
        previous = wav
        # 多字 token 共享同一个原生起点，不按下一 token 起点插值。
        for char in raw:
            for key in normalized(char):
                points.append(Point(i, char, key, time, fallback))

    regions = []
    for region in _objects(data.get("speech_regions"), "speech_regions"):
        method = region.get("method")
        if not isinstance(method, str) or not method.startswith("rms_"):
            continue  # 补盲区不是声学检测到的连续语音。
        a = _time(region.get("start_time"))
        b = _time(region.get("end_time"))
        if region.get("coordinate_base") != "wav_relative" or not 0 <= a < b <= duration:
            raise InputMediaError("转录 RMS 候选区间越界或时间基准错误。")
        regions.append((a + offset, b + offset))
    return points, regions


def display_end(
    points: list[Point],
    hi: int,
    regions: list[tuple[Fraction, Fraction]],
) -> tuple[Fraction, str]:
    """估计字幕消失时刻，不声称测得 token 终点。

    SenseVoice 起点网格为 60ms。优先采用末字所在近端 RMS 尾界，
    无近端声学尾界时留四个网格供阅读，后续起点只作防重叠约束。
    """
    last = points[hi - 1].time
    edge = next((b for a, b in regions if a <= last < b <= last + Fraction(360, 1000)), None)
    end = edge if edge is not None else last + Fraction(240, 1000)
    method = "rms_tail" if edge is not None else "estimated_display_hold"
    if hi < len(points) and points[hi].time < end:
        return points[hi].time, method + "+overlap_cap"
    return end, method
