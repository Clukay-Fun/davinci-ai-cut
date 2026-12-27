"""Local tasks. Only an explicitly authorized start can initiate model turns."""

import argparse
import json
import time
from pathlib import Path

from davinci_ai_cut.common.command import module_main

from . import bridge
from .baseline import load, require


def configure_parser(parser):
    commands = parser.add_subparsers(dest="operation", required=True)
    auto = commands.add_parser("start", help="接管本机导演、执行与审片任务")
    auto.add_argument("--inputs", type=Path, help="已校验的 V1 清单")
    auto.add_argument("--video", type=Path)
    auto.add_argument("--script", type=Path, help="拍摄原文")
    auto.add_argument(
        "--script-origin",
        choices=("original", "reference"),
        help="文案来源，SRT 默认参考稿，其他文本默认拍摄原文",
    )
    auto.add_argument("--model-dir", type=Path)
    auto.add_argument("--assets", type=Path, help="本机授权素材库 JSON")
    auto.add_argument("--require-title", action="store_true", help="要求固定主题，无法取证时停止")
    auto.add_argument("--preferences", default="", help="仅填写可交给导演的风格要求")
    auto.add_argument("--from-task", type=Path)
    auto.add_argument("--retries", type=int, default=2)
    auto.add_argument(
        "--allow-model",
        action="store_true",
        required=True,
        help="允许向 Codex CLI 提供文案、转写和少量关键帧",
    )
    start = commands.add_parser("submit", help="核验 V1 输入并持久化安全控制任务")
    start.add_argument("--inputs", type=Path, required=True)
    start.add_argument("--saturation", type=float, default=0.35)
    start.add_argument("--sequence", type=Path, help="按联合计划构图并排版字幕")
    start.add_argument("--grade", type=Path, help="按模块 09 计划调色并重开旁路")
    start.add_argument("--captions", type=Path, help="用模块 12 样式生成原生字幕和重开对照")
    start.add_argument("--retries", type=int, default=2)
    analyze = commands.add_parser("analyze-color", help="逐段测量亮度与通道，输出本机 JSON")
    analyze.add_argument("--inputs", type=Path, required=True)
    review = commands.add_parser("review", help="只读历史交付，生成独立审阅页")
    review.add_argument("--output", type=Path, required=True)
    review.add_argument("--comparison", type=Path, help="已验证的另名工程修改副本目录")
    review.add_argument(
        "--candidate",
        type=Path,
        action="append",
        default=[],
        help="同原片同剪口的独立交付目录，可重复",
    )
    commands.add_parser("status", help="查看本机进度")
    new = commands.add_parser("create", help="从本地管理器或已验证的前一任务创建独立工程")
    new.add_argument("--from-task", type=Path, help="已交付且仍在前台的任务目录")
    note = commands.add_parser("note", help="附加人工操作记录")
    note.add_argument("--action", required=True)
    note.add_argument("--reason", required=True)
    resume = commands.add_parser("resume", help="核对现场并继续，遇到环境冲突则等待")
    resume.add_argument("--once", action="store_true")
    for sub in commands.choices.values():
        if sub is not analyze:
            sub.add_argument("directory", type=Path)


def display(s):
    summary = {
        k: s[k] for k in ("run", "project", "phase", "status", "attempt", "limit", "interventions")
    }
    if s.get("error"):
        summary["error"] = s["error"]
    if s["phase"] == "rebind":
        summary["open_restored"] = s["project"] + "_restore"
    if s.get("proof"):
        summary["proof"] = s["proof"]
    print(json.dumps(summary, ensure_ascii=False), flush=True)


def create(folder, previous=None):
    from .driver import context
    from .store import current, save, writer

    with writer():
        s = current(folder)
        require(s["phase"] == "bind" and s["status"] != "stopped", "仅全新任务可创建工程")
        context(folder, s)
        save(folder, s, "create_intent")
        try:
            if previous is not None:
                from .driver import authorize_switch

                match = authorize_switch(previous.absolute())
                save(folder, s, "verified_previous", previous=match)
                result = bridge.invoke("next", s["project"], match)
            else:
                result = bridge.invoke("create", s["project"])
            require(result == "created", "工程创建未确认")
        except bridge.Waiting as exc:
            save(folder, s, "wait", status="waiting", error=str(exc))
            return s
        save(folder, s, "created", status="ready", error="")
        return s


def run_command(args: argparse.Namespace):
    from .driver import advance, record_intervention
    from .store import current, submit

    try:
        if args.operation == "analyze-color":
            from davinci_ai_cut.color_grade import analyze

            from .baseline import admit

            bundle = load(args.inputs)
            _, tm = admit(bundle)
            print(json.dumps(analyze(bundle, tm)))
            return 0
        folder = args.directory.absolute()
        if args.operation == "review":
            from davinci_ai_cut.review_center import generate

            print(
                json.dumps(
                    generate(
                        folder, args.output, comparison=args.comparison, candidates=args.candidate
                    ),
                    ensure_ascii=False,
                )
            )
            return 0
        if args.operation == "start" or (
            args.operation in ("status", "resume") and (folder / "job.json").is_file()
        ):
            from .worker import handle

            return handle(args, folder)
        match args.operation:
            case "submit":
                state = submit(
                    load(args.inputs),
                    folder,
                    args.retries,
                    args.saturation,
                    sequence=load(args.sequence) if args.sequence else None,
                    grade=load(args.grade) if args.grade else None,
                    captions=load(args.captions) if args.captions else None,
                )
            case "create":
                state = create(folder, args.from_task)
            case "note":
                state = record_intervention(folder, args.action, args.reason)
            case "status":
                state = current(folder)
            case "resume":
                while True:
                    state = advance(folder)
                    if args.once or state["status"] not in ("ready", "retry", "rendering"):
                        break
                    display(state)
                    if state["status"] == "rendering":
                        time.sleep(5)
        display(state)
        if args.operation != "status" and state["status"] in ("stopped", "waiting", "retry"):
            return 2
        return 0
    except (KeyError, TypeError, IndexError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError(f"任务或输入契约无效 {exc}") from exc


def main(argv=None):
    return module_main(configure_parser, run_command, argv)


if __name__ == "__main__":
    raise SystemExit(main())
