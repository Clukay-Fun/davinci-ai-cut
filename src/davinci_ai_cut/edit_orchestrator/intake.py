"""Admit cached V1 products or run only missing stages of a private V1 job."""

import subprocess
import sys
from pathlib import Path

from .baseline import admit, fingerprint, fingerprints, load, require
from .store import private, publish


def cli(name, *args, allow_empty=False):
    result = subprocess.run(
        [sys.executable, "-m", "davinci_ai_cut.cli", name, *map(str, args)],
        capture_output=True,
        text=True,
    )
    require(
        result.returncode == 0 or (allow_empty and result.returncode == 2),
        f"{name} 无法继续 {result.stderr[-350:]}",
    )
    return result.returncode


def snapshot(config):
    if config["inputs"]:
        return fingerprints(config["inputs"])
    assets = {}
    for name in ("video", "script"):
        p = Path(config[name])
        require(p.resolve() == p, "输入必须是规范绝对路径")
        assets[name] = fingerprint(p)
    return assets


def prepare(folder, config):
    require(snapshot(config) == config["snapshot"], "原始输入已发生变化")
    if config["inputs"]:
        bundle = config["inputs"]
    else:
        root = folder / "v1"
        root.mkdir(exist_ok=True, mode=0o700)
        private(root)
        paths = {
            k: root / v
            for k, v in dict(
                transcript="transcript.json",
                silence="silence.json",
                timeline="timeline.json",
                fcpxml="rough.fcpxml",
                srt="aligned.srt",
                alignment="alignment.json",
            ).items()
        }
        video, script = config["video"], config["script"]
        tr, si, tm, xml, srt, report = paths.values()
        if not tr.exists():
            model = ["--model-dir", config["model_dir"]] if config["model_dir"] else []
            cli("transcribe", video, *model, "--output", tr)
        if not si.exists():
            cli("silence-report", video, "--transcript", tr, "--output", si)
        if not xml.exists() and not tm.exists():
            cli(
                "fcpxml-builder", video, "--silence-report", si, "--output", xml, "--map-output", tm
            )
        if not report.exists() and not srt.exists():
            cli(
                "subtitle-align",
                video,
                "--script",
                script,
                "--transcript",
                tr,
                "--timeline-map",
                tm,
                "--output",
                srt,
                "--report",
                report,
                allow_empty=True,
            )
        bundle = dict(
            video=video,
            script=script,
            script_origin="original",
            **{k: str(v) for k, v in paths.items()},
        )
        if not srt.exists():
            bundle["srt"] = None
    hashes, tm = admit(bundle)
    require(bundle["srt"], "缺少可靠原文时间，保留差异报告，停止自动成片")
    require(snapshot(config) == config["snapshot"], "准备期间输入已改变")
    path = folder / "admitted.json"
    if not path.exists():
        publish(path, dict(bundle=bundle, hashes=hashes))
    require(load(path) == dict(bundle=bundle, hashes=hashes), "任务基线与已验数据不同")
    return bundle, tm


def options(args):
    require(args.allow_model, "须明确允许将文案、转写和少量关键帧交给 Codex CLI")
    require(
        bool(args.inputs) != bool(args.video) and bool(args.video) == bool(args.script),
        "选择已验证的 --inputs 或 --video 和 --script",
    )
    require(not args.model_dir or args.video, "缓存模式无需模型目录")
    require(0 <= args.retries <= 5 and len(args.preferences) <= 1500, "重试或风格要求超限")
    library = load(args.assets) if args.assets else dict(audio={}, images={})
    require(
        set(library) == {"images", "audio"} and all(type(v) is dict for v in library.values()),
        "本机素材库需要 images 和 audio 两张表",
    )
    import re

    require(
        all(
            re.fullmatch(r"[A-Za-z0-9_-]{1,50}", key)
            and type(v) is dict
            and v.get("role") in ("music", "effect")
            for key, v in library["audio"].items()
        ),
        "音频条目格式错误",
    )
    config = dict(
        inputs=load(args.inputs) if args.inputs else None,
        video=str(args.video.absolute()) if args.video else None,
        script=str(args.script.absolute()) if args.script else None,
        model_dir=str(args.model_dir.absolute()) if args.model_dir else None,
        previous=str(args.from_task.absolute()) if args.from_task else None,
        preferences=args.preferences,
        retries=args.retries,
        allow_model=True,
        **library,
    )
    config["snapshot"] = snapshot(config)
    return config
