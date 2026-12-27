"""Operator-assisted DRP acceptance. Only attenuate A2 in an isolated restored copy."""

import argparse
import secrets
import time
from pathlib import Path

from davinci_ai_cut.audio_mix import stage
from davinci_ai_cut.audio_mix.check import compare
from davinci_ai_cut.edit_orchestrator import bridge, driver
from davinci_ai_cut.edit_orchestrator.baseline import fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.store import current, private, publish, writer


def completed(path):
    s = current(path)
    require(
        s["phase"] == "done"
        and s["status"] == "verified"
        and s.get("proof")
        and not s.get("job")
        and "restored" not in s["receipts"],
        "需要已完成且未使用过恢复名的任务",
    )
    step = "mixed" if "mixed" in s["receipts"] else "after"
    ctx = driver.context(path, s)
    q = driver.request_for(path, s | dict(phase=step), *ctx)
    driver.verify_drp(path / "backup.drp", q)
    for k in ("filename", "directory", "exists"):
        q.pop(k, None)
    q["step"] = "inspect"
    return s, ctx, q


def checked(q):
    r = bridge.call(q)
    if r.get("error") == "busy":
        raise bridge.Waiting("等待 Resolve 空闲")
    driver.check_receipt(q, r)
    return r


def import_copy(host, source, dest, *, visual=False):
    # The host project is only an access point to the same local project library.
    _, _, q = completed(host)
    s, _, origin = completed(source)
    if visual:
        require(
            host == source
            and origin.get("cards")
            and origin.get("moves")
            and not any(key in origin for key in ("sound", "images", "portraits", "motion")),
            "仅支持当前已完成的纯口播图卡与推近工程",
        )
    else:
        require(origin.get("sound"), "仅验证有实际分轨的混音工程")
    require(
        (q["library"], q["folder"]) == (origin["library"], origin["folder"]), "工程库位置不一致"
    )
    require(dest.resolve() == dest and not dest.exists(), "只允许未使用的独立验收目录")
    require(bridge.invoke("assess", q["project"]) == "target", "当前工程不符合预期")
    checked(q)
    dest.mkdir(mode=0o700, parents=True)
    private(dest)

    q.update(
        step="restore",
        restore=origin["restore"],
        drp=str(source / "backup.drp"),
        request=secrets.token_hex(16),
        reconcile=False,
    )
    binding = dict(
        source=str(source),
        mode="visual" if visual else "audio",
        plan=s["plan"],
        old=origin["uid"],
        copy=q["restore"],
        host=q["project"],
        archive=s["artifacts"]["backup"],
        request=q["request"],
    )
    publish(dest / "import-intent.json", binding)
    receipt = checked(q)
    publish(dest / "import.json", receipt)
    print("已导入", receipt["imported"], flush=True)


def recovered(source, dest):
    private(dest)
    s, ctx, q = completed(source)
    imported = load(dest / "import.json")
    record = load(dest / "import-intent.json")
    require(
        record["source"] == str(source)
        and record["plan"] == s["plan"]
        and record["copy"] == imported["imported"] == q["restore"]
        and record["old"] == q["uid"]
        and record["archive"] == s["artifacts"]["backup"]
        and imported["step"] == "restore"
        and imported["status"] == "ok"
        and imported["request"] == record["request"]
        and imported["folder"] == q["folder"]
        and imported["library"] == q["library"],
        "备份、导入记录或项目库发生变化",
    )
    q = driver.request_for(source, s | dict(phase="rebind"), *ctx)
    if ctx[2].get("sound"):
        require(record.get("mode", "audio") == "audio", "非混音副本")
        stage.attach(q, source, s, ctx[1], ctx[2])
        q.pop("audioIdentity")
    else:
        require(record.get("mode") == "visual" and record["host"] == s["project"], "非画面副本")
    return s, ctx, q


def bind(source, dest):
    _, _, q = recovered(source, dest)
    require(bridge.invoke("assess", q["project"]) == "target", "请分步打开另名副本")
    receipt = checked(q)
    publish(dest / "rebind.json", receipt)
    print("另名副本已回读", receipt["project"], receipt["timeline"], flush=True)


def bound(source, dest, *, quieter=False):
    s, ctx, q = recovered(source, dest)
    copy = load(dest / "rebind.json")
    driver.check_receipt(q | dict(request=copy["request"]), copy)
    q.update(
        step="inspect",
        original=q.pop("old"),
        uid=copy["project"],
        timeline=copy["timeline"],
        objects=copy["objects"],
        origin=int(copy["origin"]),
    )
    if "sound" in q:
        q["audioIdentity"] = copy["audio"]
    if "images" in q:
        q["imageIdentity"] = copy["pictures"]
    if quieter:
        require(q.get("sound"), "本任务无分轨")
        changed = load(dest / "attenuated.json")
        intent = load(dest / "gain-intent.json")
        require(intent["project"] == q["uid"] and intent["delta"] == -6, "调节意图与副本不符")
        driver.check_receipt(q | dict(step="attenuate", request=intent["request"]), changed)
        require(
            int(changed["attenuated"]) == sum(c["track"] == 2 for c in q["sound"]), "A2 数量不符"
        )
        for c in q["sound"]:
            if c["track"] == 2:
                c["gain"] -= 6
    return s, ctx, q


def attenuate(source, dest):
    require(not (dest / "gain-intent.json").exists(), "已发起调音，禁止重复执行")
    _, _, q = bound(source, dest)
    require(q.get("sound"), "本任务无分轨")
    require(bridge.invoke("assess", q["project"]) == "target", "非目标副本")
    checked(q)
    _, _, q = bound(source, dest)
    q["step"] = "attenuate"
    publish(dest / "gain-intent.json", dict(project=q["uid"], request=q["request"], delta=-6))
    receipt = checked(q)
    require(
        int(receipt["attenuated"]) == sum(c["track"] == 2 for c in q["sound"]), "A2 回读数量错误"
    )
    publish(dest / "attenuated.json", receipt)
    _, _, q = bound(source, dest, quieter=True)
    publish(dest / "after-save.json", checked(q))
    print("保存后回读 A2", receipt["attenuated"], flush=True)


def render_copy(q, dest, name):
    require(
        q["uid"] != q["original"]
        and q["project"] == q["restore"] == "DAC_" + q["run"] + "_restore"
        and name in ("a2-minus-six", "layout-check"),
        "只能渲染恢复副本",
    )
    saved = load(dest / "after-save.json")
    driver.check_receipt(q | dict(request=saved["request"]), saved)
    require(bridge.invoke("assess", q["project"]) == "target", "非目标副本")
    checked(q)
    path = dest / (name + ".mp4")
    require(not path.exists() and not path.is_symlink(), "输出已存在")
    publish(dest / "render-intent.json", dict(project=q["uid"], name=name, plan=q["plan"]))
    for i in range(120):
        require(not path.is_symlink(), "不安全的输出路径")
        q.update(
            directory=str(dest),
            filename=name,
            exists=path.exists(),
            request=secrets.token_hex(16),
            step="restored",
        )
        publish(dest / f"request-{i:03}.json", dict(request=q["request"], job=q.get("job")))
        r = bridge.call(q)
        publish(dest / f"response-{i:03}.json", r)
        if r.get("error") == "poll_active_job" and q.get("job") and q["job"] == r.get("job"):
            time.sleep(5)
            continue
        driver.check_receipt(q, r)
        q["job"] = r["job"]
        if r["render"] == "Complete":
            break
        time.sleep(5)
    else:
        raise ValueError("渲染等待超限，保留现场")
    return path, fingerprint(path)


def render(source, dest):
    s, ctx, q = bound(source, dest, quieter=True)
    path, rendered = render_copy(q, dest, "a2-minus-six")
    result = compare(source, ctx[1], ctx[2], s["proof"]["frames"], restored=path)
    require(fingerprint(path) == rendered, "验证期间预览改变")
    bound(source, dest, quieter=True)
    evidence = dict(
        job=q["job"],
        project=q["uid"],
        original=q["original"],
        frames=s["proof"]["frames"],
        delta=-6,
        render=rendered,
        measured=result,
    )
    publish(dest / "verified.json", evidence)
    print("重渲染验证完成", evidence, flush=True)


def open_manager(q, target):
    require(q["project"] != target, "已在目标工程")
    require(bridge.invoke("assess", q["project"]) == "target", "非预期工程")
    checked(q)
    match = dict(project=q["project"], request=q["request"])
    require(bridge.invoke("manager", target, match) == "manager", "项目管理器未确认")
    print("请分步打开", target, flush=True)


def confirm_return(q, dest):
    require(bridge.invoke("assess", q["project"]) == "target", "请打开起点工程")
    receipt = checked(q)
    publish(dest / "original-return.json", receipt)
    match = dict(project=q["project"], request=q["request"])
    require(
        bridge.invoke("dismiss", q["project"], match) == "dismissed",
        "控制台状态未知",
    )
    print("起点已核验", receipt["project"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "step", choices=["import", "manager", "bind", "attenuate", "render", "return", "confirm"]
    )
    parser.add_argument("source", type=Path, help="包含 backup.drp 与 mixed.mp4 的已完成任务")
    parser.add_argument("dest", type=Path, help="单独复验目录，首次导入时必须不存在")
    parser.add_argument("--from-task", type=Path, help="导入与项目切换时用作起点的已完成任务")
    args = parser.parse_args()
    source, dest = args.source.absolute(), args.dest.absolute()
    try:
        with writer():
            if args.step in ("import", "manager", "return", "confirm"):
                require(args.from_task, "请明确给出起点 --from-task")
                host = args.from_task.absolute()
                if args.step == "import":
                    import_copy(host, source, dest)
                    return
                _, _, q = completed(host)
                _, _, copy = recovered(source, dest)
                require(load(dest / "import-intent.json")["host"] == q["project"], "起点工程不符")
                if args.step == "manager":
                    open_manager(q, copy["project"])
                elif args.step == "confirm":
                    confirm_return(q, dest)
                else:
                    _, _, copy = bound(source, dest, quieter=True)
                    require(load(dest / "verified.json")["project"] == copy["uid"], "未完成确认")
                    open_manager(copy, q["project"])
            elif args.step == "bind":
                bind(source, dest)
            elif args.step == "attenuate":
                attenuate(source, dest)
            else:
                render(source, dest)
    except (OSError, ValueError, KeyError, TypeError, bridge.Waiting) as exc:
        raise SystemExit(f"复验已中止，保留现场。{exc}") from exc


if __name__ == "__main__":
    main()
