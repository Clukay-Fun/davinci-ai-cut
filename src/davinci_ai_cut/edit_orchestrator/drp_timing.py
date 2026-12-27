"""Bounded read-only checks for the known Resolve DRP serialization.

Do not execute Fusion expressions or extract archived paths. These consistency
checks complement actual frame verification, which still requires a render.
"""

import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

from .baseline import require

LIMIT = 2 * 1024 * 1024
POOL = "MediaPool/Master/MpFolder.xml"
# Observed Qt map header, UTF-16 "count" key and integer value 1.
SINGLE_COMP = bytes.fromhex("00000001000000040000000a0063006f0075006e0074000000020000000001")


def _inflate(raw, order):
    expected = int.from_bytes(raw[:4], order)
    require(0 < expected <= LIMIT, "压缩块长度越界")
    stream = zlib.decompressobj()
    data = stream.decompress(raw[4:], expected + 1)
    require(stream.eof and not stream.unused_data and len(data) == expected, "压缩块损坏")
    return data


def _one(pattern, data):
    (match,) = re.findall(pattern, data)
    return match


def _media_in(encoded, *, source_in=None):
    comp = _inflate(bytes.fromhex(encoded.decode("ascii")), "big")
    require(comp.startswith(SINGLE_COMP), "不支持多合成或未知 Fusion 版本")
    header, marker, payload = comp.partition(b"Compressed = true, }\x00")
    require(marker, "未知 Fusion 压缩容器")
    tools = _inflate(payload, "little")
    require(tools.count(b"MediaIn1 = MediaIn {") == 1, "MediaIn1 不唯一")
    body, marker, _ = tools.partition(b"MediaIn1 = MediaIn {")[2].partition(b"ViewInfo =")
    require(marker and body.count(b"Inputs = {") == 1, "MediaIn1 不完整")
    values = {}
    # Resolve omits both zero-valued inputs on a composed head clip.
    # Accept only this pair, with independent zero origins in the track,
    # media properties and comp header. A single missing field is ambiguous.
    implicit_zero = (
        source_in == 0
        and b"GlobalIn" not in body
        and b"ClipTimeStart" not in body
        and re.search(rb"\bMEDIA_START_FRAME = 0,", body)
        and re.search(rb"\bGlobalRange = \{ 0, ", header)
    )
    if implicit_zero:
        values.update(GlobalIn=0, ClipTimeStart=0, implicit_zero=True)
    for key in (b"GlobalIn", b"GlobalOut", b"ClipTimeStart", b"ClipTimeEnd"):
        if key.decode() in values:
            continue
        # A linked or animated input can differ from its serialized fallback.
        require(body.count(key + b" =") == 1, "MediaIn1 时间字段不唯一")
        values[key.decode()] = int(
            _one(rb"\b" + key + rb" = Input \{ Value = (-?\d{1,10}), \}", body)
        )
    for key in (b"RenderRange", b"GlobalRange"):
        limits = _one(key + rb" = \{ (-?\d{1,10}), (-?\d{1,10}) \}", header)
        values[key.decode()] = [int(t) for t in limits]
    for key in (b"MEDIA_START_FRAME", b"MEDIA_NUM_FRAMES", b"MEDIA_MARK_IN", b"MEDIA_MARK_OUT"):
        values[key.decode()] = int(_one(rb"\b" + key + rb" = (-?\d{1,10}),", body))
    values["out_minus_clip_end"] = values["GlobalOut"] - values["ClipTimeEnd"]
    return values


def _single(element, path):
    (match,) = element.findall(path)
    return match


def _v1(sequence):
    tracks = _single(sequence, "VideoTrackVec")
    require(len(tracks) > 0, "找不到主视频轨")
    first = _single(tracks[0], "Sm2TiTrack")
    require(_single(first, "Type").text == "0", "主轨类型不支持")
    key = _single(first, "Sequence").text
    items = _single(first, "Items")
    require(0 < len(items) <= 128, "主视频轨片段数超出检查范围")
    clips = []
    for item in items:
        require(len(item) == 1, "不支持的混合轨道对象")
        clip = _single(item, "Sm2TiVideoClip")
        timing = {}
        for field in ("Start", "Duration", "In"):
            text = _single(clip, field).text
            if field == "In" and text is None:
                text = "0"
            require(text and re.fullmatch(r"[0-9]{1,10}", text), "无效的剪辑时间")
            timing[field] = int(text)
        if clip.find("CompositionTable") is not None:
            comp = _single(_single(clip, "CompositionTable"), "Sm2TiCompositionTable")
            require(_single(comp, "ActiveCompositionIdx").text == "0", "非首项合成")
            encoded = _single(comp, "CompositionBA").text
            require(encoded, "空合成")
            timing["MediaIn1"] = _media_in(encoded.encode("ascii"), source_in=timing["In"])
        require(
            len(clip.findall(".//CompositionBA")) == int("MediaIn1" in timing),
            "合成结构不受支持",
        )
        clips.append(timing)
    return key, clips


def _xml(z, key):
    info = z.getinfo(key)
    require(
        info.file_size <= LIMIT
        and info.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
        and not info.flag_bits & 1,
        "不支持的归档条目",
    )
    with z.open(info) as src:
        raw = src.read(LIMIT + 1)
    require(
        len(raw) == info.file_size and b"\0" not in raw and not re.search(rb"<![^-]", raw),
        "不支持的工程 XML",
    )
    # Resolve exports C++-style tags with a double colon, invalid in standard XML.
    return ET.fromstring(raw.decode("utf-8").replace("ListMgt::", "ListMgt__"))


def _timelines(z):
    names = z.namelist()
    require(len(names) <= 256 and len(set(names)) == len(names), "归档条目过多或重复")
    keys = [n for n in names if n.startswith("SeqContainer/")]
    require(0 < len(keys) <= 8 and POOL in names, "缺少受支持的工程序列")
    labels = {}
    pool = _xml(z, POOL)
    require(pool.tag == "Sm2MpFolder", "未知媒体池格式")
    for item in pool.iter("Sm2Timeline"):
        uid = _single(item, "Sequence/Sm2Sequence").get("DbId")
        label = _single(item, "Name").text
        require(uid and uid not in labels and label in ("Source", "Edit", "Preview"), "序列异常")
        labels[uid] = label
    timelines = {}
    for name in keys:
        require(re.fullmatch(r"SeqContainer/[a-fA-F0-9-]{36}\.xml", name), "非法序列路径")
        sequence = _xml(z, name)
        require(
            sequence.tag == "Sm2SequenceContainer" and sequence.get("DbId") == Path(name).stem,
            "容器身份不一致",
        )
        uid, clips = _v1(sequence)
        require(uid in labels and labels[uid] not in timelines, "时间线绑定不明确")
        timelines[labels[uid]] = clips
    require(len(timelines) == len(labels), "工程序列不完整")
    return timelines


def inspect_project(path):
    require(
        path.is_file() and path.resolve() == path and path.suffix.lower() == ".drp",
        "需本地 DRP 文件",
    )
    with path.open("rb") as f:
        raw = f.read(8 * LIMIT + 1)
    require(len(raw) <= 8 * LIMIT, "DRP 超过轻量诊断范围")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            timelines = _timelines(z)
    except (zipfile.BadZipFile, zlib.error, ET.ParseError, EOFError, NotImplementedError) as exc:
        raise ValueError("DRP 损坏或格式不受支持") from exc
    return dict(sha256=hashlib.sha256(raw).hexdigest(), timelines=timelines)


def verify_timing(path, spans):
    """Require V1's complete cut map and internally consistent serialized MediaIn clocks."""
    report = inspect_project(path)
    clips = report["timelines"].get("Preview")
    require(clips and len(clips) == len(spans), "DRP Preview 主视频轨片段数不符")
    count = cursor = 0
    for i, (clip, (start, end, src)) in enumerate(zip(clips, spans, strict=True), 1):
        require(
            start == cursor
            and end > start
            and src >= 0
            and (clip["Start"], clip["Duration"], clip["In"]) == (start, end - start, src),
            f"DRP Preview 第 {i} 段剪口或入点不符",
        )
        cursor = end
        if "MediaIn1" not in clip:
            continue
        count += 1
        v = clip["MediaIn1"]
        last = v["MEDIA_NUM_FRAMES"] - src - 1
        require(
            v["MEDIA_START_FRAME"] == v["GlobalIn"] == v["ClipTimeStart"] == -src
            and v["GlobalOut"] == v["ClipTimeEnd"] == last
            and v["GlobalRange"] == [-src, last]
            and v["RenderRange"]
            == [v["MEDIA_MARK_IN"], v["MEDIA_MARK_OUT"]]
            == [0, end - start - 1]
            and last >= end - start - 1,
            f"DRP Preview 第 {i} 段 MediaIn1 时间不一致 {v}",
        )
    require(count > 0, "DRP Preview 缺少可核验的合成")
    return dict(sha256=report["sha256"], clips=len(clips), compositions=count)
