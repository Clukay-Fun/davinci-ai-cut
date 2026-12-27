"""Admit cached V1 products or run only missing stages of a private V1 job."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from davinci_ai_cut.common.outputs import write_outputs

from .baseline import admit, fingerprint, fingerprints, load, require, verified_bytes
from .retained import SOURCE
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


def title_lock(config):
    """Keep the source path local. Neither preferences nor the model can supply this binding."""
    source = config.get("title_input")
    if config.get("direction_schema") != "reference.2":
        require(source is None, "旧协议不能绑定标题输入")
        return None
    if source == {"mode": "auto"}:
        return None
    require(
        isinstance(source, dict)
        and set(source) == {"mode", "role", "identity", "path"}
        and source["mode"] == "user"
        and source["role"] == "title"
        and config["require_title"] is True,
        "独立标题输入不完整",
    )
    path = Path(source["path"])
    body = (config["inputs"] or config)["script"]
    require(not path.samefile(body), "请分开提供标题文件和口播正文")
    raw = verified_bytes(path, source["identity"])
    text = raw.decode("utf-8-sig")
    text = text.removesuffix("\r\n") if text.endswith("\r\n") else text.removesuffix("\n")
    from .locked_title import display_text

    display_text(text)
    return dict(text=text, sha256=source["identity"]["sha256"])


def snapshot(config):
    if config["inputs"]:
        assets = fingerprints(config["inputs"])
    else:
        assets = {}
        for name in ("video", "script"):
            p = Path(config[name])
            require(p.resolve() == p, "输入必须是规范绝对路径")
            assets[name] = fingerprint(p)
    if title_lock(config):
        assets["title"] = config["title_input"]["identity"]
    return assets


def paired(command, args, first, second):
    """Recover a worker death between two exclusive V1 file publications."""
    subtitle = command == "subtitle-align"
    flag = "--report" if subtitle else "--map-output"
    outputs = (first, second)
    require(all(not p.is_symlink() for p in outputs), "V1 输出不能是链接")
    present = [p for p in outputs if p.exists()]
    if len(present) == 2:
        return
    if not present:
        cli(command, *args, "--output", first, flag, second, allow_empty=subtitle)
        return
    survivor = present[0]
    missing = second if survivor == first else first
    with TemporaryDirectory(dir=first.parent) as scratch:
        temp = Path(scratch)
        result = cli(
            command,
            *args,
            "--output",
            temp / first.name,
            flag,
            temp / second.name,
            allow_empty=subtitle,
        )
        require(
            fingerprint(survivor) == fingerprint(temp / survivor.name),
            "中断前 V1 产物与当前输入不符，保留现场",
        )
        if result == 2:
            require(
                subtitle and survivor == second and not (temp / first.name).exists(),
                "无可靠字幕，不能复用旧 SRT",
            )
            return
        write_outputs({missing: (temp / missing.name).read_bytes()}, inputs=[survivor])


def prepare(folder, config):
    require(snapshot(config) == config["snapshot"], "原始输入已发生变化")
    path = folder / "admitted.json"
    require(not path.is_symlink(), "准入记录不能是链接")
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
        # A committed admission must be verified as-is, never regenerated.
        if not path.exists():
            require(all(not p.is_symlink() for p in paths.values()), "V1 输入输出不能是链接")
            if not tr.exists():
                model = ["--model-dir", config["model_dir"]] if config["model_dir"] else []
                cli("transcribe", video, *model, "--output", tr)
            if not si.exists():
                cli("silence-report", video, "--transcript", tr, "--output", si)
            paired("fcpxml-builder", (video, "--silence-report", si), xml, tm)
            paired(
                "subtitle-align",
                (video, "--script", script, "--transcript", tr, "--timeline-map", tm),
                srt,
                report,
            )
        bundle = dict(
            video=video,
            script=script,
            script_origin=config.get("script_origin")
            or ("reference" if Path(script).suffix.lower() == ".srt" else "original"),
            **{k: str(v) for k, v in paths.items()},
        )
        if not srt.exists():
            bundle["srt"] = None
    hashes, tm = admit(bundle)
    require(
        config.get("caption_source") == SOURCE or bundle["srt"],
        "缺少可靠原文时间，保留差异报告，停止自动成片",
    )
    require(snapshot(config) == config["snapshot"], "准备期间输入已改变")
    if not path.exists():
        publish(path, dict(bundle=bundle, hashes=hashes))
    require(load(path) == dict(bundle=bundle, hashes=hashes), "任务基线与已验数据不同")
    return bundle, tm


def reference(config):
    """Only send the validated numeric and enum projection to the model."""
    binding = config.get("style_profile")
    require(binding, "需显式提供已核对的 Style Profile (--style-profile)，不会自动选取旧任务")
    from davinci_ai_cut.reference_style import load_profile

    path = Path(binding["path"])
    require(path.resolve() == path and path.is_file(), "Style Profile 路径无效或存在链接")
    return load_profile(path, identity=binding["identity"], inputs=config.get("snapshot"))


def options(args):
    require(args.allow_model, "须明确允许将文案、转写和少量关键帧交给 Codex CLI")
    profile = getattr(args, "style_profile", None)
    require(profile, "缺少已核对的 Style Profile，请指定 --style-profile")
    path = profile.absolute()
    require(path.resolve() == path and path.is_file(), "Style Profile 路径无效或存在链接")
    binding = dict(path=str(path), identity=fingerprint(path))
    reference({"style_profile": binding})
    require(
        bool(args.inputs) != bool(args.video) and bool(args.video) == bool(args.script),
        "选择已验证的 --inputs 或 --video 和 --script",
    )
    require(not args.script_origin or args.video, "缓存模式沿用清单的文案来源")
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
    title = getattr(args, "title_file", None)
    source = dict(mode="auto")
    if title:
        title = title.absolute()
        require(
            title.resolve() == title and title.is_file() and title.stat().st_size <= 4096,
            "标题路径或长度无效",
        )
        source = dict(mode="user", role="title", path=str(title), identity=fingerprint(title))
    config = dict(
        inputs=load(args.inputs) if args.inputs else None,
        video=str(args.video.absolute()) if args.video else None,
        script=str(args.script.absolute()) if args.script else None,
        script_origin=args.script_origin,
        model_dir=str(args.model_dir.absolute()) if args.model_dir else None,
        previous=str(args.from_task.absolute()) if args.from_task else None,
        preferences=args.preferences,
        require_title=bool(title or getattr(args, "require_title", False)),
        title_input=source,
        direction_schema="reference.2",
        caption_source=SOURCE,
        style_profile=binding,
        retries=args.retries,
        allow_model=True,
        **library,
    )
    config["snapshot"] = snapshot(config)
    return config
