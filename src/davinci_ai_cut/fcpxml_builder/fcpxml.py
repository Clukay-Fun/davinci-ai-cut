"""FCPXML 1.10，单一原始媒体，保留容器内的音视频同步。"""

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.errors import ExternalToolError, InputMediaError

from .timeline import TimelineMap


def parse_timecode(label: str, fps: Fraction) -> Fraction:
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d):([0-5]\d)([:;])(\d\d)", label)
    if not match:
        raise InputMediaError(f"不支持的源时间码：{label}")
    hours, minutes, seconds, sep, frame = match.groups()
    nominal = round(fps)
    total_minutes = int(hours) * 60 + int(minutes)
    frames = (total_minutes * 60 + int(seconds)) * nominal + int(frame)
    if int(frame) >= nominal:
        raise InputMediaError(f"源时间码帧号越界：{label}")
    if sep == ";":
        if fps not in (Fraction(30000, 1001), Fraction(60000, 1001)):
            raise InputMediaError("源丢帧时间码与帧率不兼容")
        skip = nominal // 15
        if total_minutes % 10 and int(seconds) == 0 and int(frame) < skip:
            raise InputMediaError(f"无效的丢帧时间码：{label}")
        frames -= skip * (total_minutes - total_minutes // 10)
    return frames / fps


def source_timecode(video: Path, fps: Fraction) -> tuple[Fraction, str]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_tag_string,codec_type:stream_tags=timecode:format_tags=timecode",
        "-of",
        "json",
        str(video.resolve()),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, check=True, timeout=60)
        data = json.loads(result.stdout)
        streams = data["streams"]
        labels = {
            item["tags"]["timecode"].strip()
            for item in [*streams, data.get("format", {})]
            if item.get("tags", {}).get("timecode")
        }
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise ExternalToolError(f"探测源时间码失败（{exc}）") from exc
    # asset-clip 整体引用容器，不能假定 Resolve 选择与转录相同的轨道。
    kinds = [s.get("codec_type") for s in streams]
    if kinds.count("audio") != 1 or kinds.count("video") != 1:
        raise InputMediaError("复杂多轨或缺少音视频轨，无法保证原始素材选流一致")
    if len(labels) == 1:
        label = labels.pop()
        return parse_timecode(label, fps), "DF" if ";" in label else "NDF"
    if labels or any(s.get("codec_tag_string") == "tmcd" for s in streams):
        raise InputMediaError("存在冲突或不可解析的源时间码")
    return Fraction(0), "NDF"


def _seconds(value: Fraction) -> str:
    if not 0 <= value.numerator < 2**63 or value.denominator >= 2**32:
        raise InputMediaError("时间超出 FCPXML 有理数范围")
    return f"{value}s"


def render_fcpxml(mapping: TimelineMap) -> str:
    info = mapping.source
    media = Path(info["video_path"]).resolve()
    tc = Fraction(info["source_tc_start"])
    root = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(
        resources,
        "format",
        id="r1",
        frameDuration=_seconds(1 / mapping.fps),
        width=str(info["display_width"]),
        height=str(info["display_height"]),
    )
    asset = ET.SubElement(
        resources,
        "asset",
        id="r2",
        name=media.name,
        start=_seconds(tc),
        duration=_seconds(mapping.duration),
        format="r1",
        hasVideo="1",
        hasAudio="1",
        audioSources="1",
        audioChannels=str(info["audio_channels"]),
        audioRate=str(info["audio_sample_rate"]),
    )
    ET.SubElement(asset, "media-rep", kind="original-media", src=media.as_uri())
    event = ET.SubElement(ET.SubElement(root, "library"), "event", name="davinci-ai-cut")
    project = ET.SubElement(event, "project", name=mapping.timeline_name)
    sequence = ET.SubElement(
        project,
        "sequence",
        format="r1",
        duration=_seconds(mapping.edited_duration),
        tcStart="0s",
        tcFormat="NDF",
    )
    if info["audio_channels"] in (1, 2):
        sequence.set("audioLayout", "mono" if info["audio_channels"] == 1 else "stereo")
    rate = info["audio_sample_rate"]
    if rate in (32000, 44100, 48000, 88200, 96000, 176400, 192000):
        sequence.set("audioRate", f"{rate / 1000:g}k")
    spine = ET.SubElement(sequence, "spine")
    for seg in mapping.kept_segments:
        if not 0 <= seg.source_start < seg.source_end <= mapping.duration:
            raise InputMediaError("媒体引用越界")
        ET.SubElement(
            spine,
            "asset-clip",
            ref="r2",
            name=media.name,
            format="r1",
            offset=_seconds(seg.timeline_start),
            start=_seconds(tc + seg.source_start),
            duration=_seconds(seg.source_end - seg.source_start),
            tcFormat=info["source_tc_format"],
        )
    ET.indent(root)
    xml = ET.tostring(root, encoding="unicode")
    try:
        ET.fromstring(xml)
    except ET.ParseError as exc:
        raise InputMediaError(f"素材或时间线名称含非法 XML 字符（{exc}）") from exc
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + xml + "\n"
