"""Read-only admission of a complete, explicitly selected V1 bundle."""

import hashlib
import json
import os
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from davinci_ai_cut.fcpxml_builder import TimelineMap, build_fcpxml
from davinci_ai_cut.silence_report import require_usable_silence_report
from davinci_ai_cut.subtitle_align import align_script
from davinci_ai_cut.video_transcribe import require_usable_transcript, verify_source_identity

ROLES = ("video", "script", "transcript", "silence", "timeline", "fcpxml", "alignment", "srt")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "JSON 重复键")
    return data


def _invalid(value):
    raise ValueError(f"非法 JSON 数值 {value}")


def verified_bytes(path: Path, identity):
    require(path.is_file() and path.resolve() == path, "输入路径不安全")
    data = path.read_bytes()
    require(
        {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} == identity,
        "内容与准入指纹不符",
    )
    return data


def load(path: Path, *, identity=None):
    raw = path.read_bytes() if identity is None else verified_bytes(path, identity)
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid)


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def fingerprint(path: Path):
    require(path.is_file() and not path.is_symlink(), f"缺少文件或链接不安全 {path.name}")
    before = path.stat()
    with path.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    require(
        before.st_dev == after.st_dev
        and before.st_ino == after.st_ino
        and before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and before.st_ctime_ns == after.st_ctime_ns,
        "读取期间文件被替换",
    )
    return {"size": after.st_size, "sha256": sha}


def inputs(bundle):
    require(type(bundle) is dict and set(bundle) == {*ROLES, "script_origin"}, "V1 清单字段错误")
    require(bundle["script_origin"] in ("reference", "original"), "必须标注原文来源")
    paths = {}
    for role in ROLES:
        value = bundle[role]
        if role == "srt" and value is None:
            continue
        require(type(value) is str and Path(value).is_absolute(), f"{role} 需本机绝对路径")
        path = Path(value)
        require(path.resolve() == path and path.is_file(), f"{role} 路径非规范或包含链接")
        paths[role] = path
    return paths


def fingerprints(bundle):
    return {k: fingerprint(v) for k, v in inputs(bundle).items()}


def admit(bundle):
    p = inputs(bundle)
    before = fingerprints(bundle)
    tr, silence, mapping, alignment = (
        load(p[k]) for k in ("transcript", "silence", "timeline", "alignment")
    )
    require_usable_transcript(tr)
    require_usable_silence_report(silence)
    verify_source_identity(tr, p["video"])
    tm = TimelineMap.from_dict(mapping)
    require(silence["source"]["transcript_path"] == str(p["transcript"]), "转录来源不符")
    with TemporaryDirectory() as scratch:
        xml = Path(scratch) / "check.fcpxml"
        expected = build_fcpxml(
            p["video"], p["silence"], xml, fps=tm.fps, timeline_name=tm.timeline_name
        )
        require(canonical(expected) == canonical(mapping), "V1 停顿或映射不一致")
        require(xml.read_bytes() == p["fcpxml"].read_bytes(), "FCPXML 与原片或剪口不一致")
    text, report = align_script(
        p["script"].read_text(encoding="utf-8-sig"),
        tr,
        tm,
        srt=p["script"].suffix.lower() == ".srt",
        max_gap_ms=alignment["max_gap_ms"],
        max_line_width=alignment["max_line_width"],
    )
    report["inputs"] = [str(p[k]) for k in ("video", "script", "transcript", "timeline")]
    require(canonical(report) == canonical(alignment), "对齐报告与当前原文、转录或时间线不符")
    if text:
        require("srt" in p and p["srt"].read_bytes() == text.encode(), "剪后 SRT 不一致")
    else:
        require("srt" not in p, "无可靠字幕，不得沿用旧 SRT")
    require(before == fingerprints(bundle), "准入期间输入变化")
    return before, tm


def _stage_file(path, fill):
    # A killed worker cannot leave a partially written file at the import URI.
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent) as out:
            fill(out)
            out.flush()
            os.fsync(out.fileno())
            os.link(out.name, path)


def stage(folder, bundle, hashes):
    """Keep Resolve's source inside the task and preserve the original asset basename."""

    root = folder / "media"
    root.mkdir(mode=0o700, exist_ok=True)
    require(root.resolve() == root and root.is_dir(), "媒体目录不安全")
    source = Path(bundle["video"])
    require(source.suffix.lower() in {".mov", ".mp4", ".mkv"}, "未验证的原片格式")
    local = root / source.name
    xml = root / "timeline.fcpxml"
    with source.open("rb") as src:
        _stage_file(local, lambda out: shutil.copyfileobj(src, out, 1024 * 1024))
    require(
        not local.samefile(source) and fingerprint(local) == hashes["video"], "原片副本指纹错误"
    )
    data = Path(bundle["fcpxml"]).read_bytes()
    uri = source.as_uri().encode()
    require(data.count(uri) == 1, "原片 URI 不唯一")
    staged = data.replace(uri, local.as_uri().encode())
    _stage_file(xml, lambda out: out.write(staged))
    require(not xml.is_symlink() and xml.read_bytes() == staged, "副本 XML 不一致")
    return {**bundle, "video": str(local), "fcpxml": str(xml)}
