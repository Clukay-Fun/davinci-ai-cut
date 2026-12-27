"""Detached local job, immutable version directories and bounded process recovery."""

import fcntl
import os
import secrets
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from . import bridge, driver, quality
from .baseline import canonical, digest, fingerprint, load, require
from .intake import options, prepare, reference
from .store import admission, current, private, publish, records, submit, writer


def events(root):
    private(root)
    return sorted(root.glob("event-??????.json"))


def status(root):
    journal = events(root)
    require(journal, "任务缺少初始接管记录")
    latest = load(journal[-1])
    require(
        latest["serial"] == len(journal)
        and latest["root"] == str(root)
        and latest["job"] == load(journal[0])["job"]
        and latest["config"] == digest(load(root / "job.json")),
        "任务目录、授权输入或事件序号不符",
    )
    return latest


def record(root, state, **fields):
    s = status(root)
    if state == "waiting" and s["state"] == state and all(s.get(k) == v for k, v in fields.items()):
        return
    serial = s["serial"] + 1
    entry = {k: s[k] for k in ("root", "job", "config", "started")}
    publish(
        root / f"event-{serial:06}.json",
        dict(
            **entry,
            at=datetime.now(UTC).isoformat(),
            serial=serial,
            state=state,
            pid=os.getpid(),
            **fields,
        ),
    )


def initialize(root, config):
    with admission(root) as pending:
        publish(pending / "job.json", config)
        started = datetime.now(UTC).isoformat()
        publish(
            pending / "event-000001.json",
            dict(
                serial=1,
                root=str(root),
                config=digest(config),
                job=secrets.token_hex(16),
                state="queued",
                started=started,
                at=started,
            ),
        )


def launch(root):
    previous = status(root)
    if previous["state"] in ("delivered", "stopped"):
        return previous
    fd = os.open(root / "supervisor.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return status(root)
        previous = status(root)
        if previous["state"] in ("delivered", "stopped"):
            return previous
        process = subprocess.Popen(
            [sys.executable, "-m", __spec__.name, "watch", str(root), str(fd)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            pass_fds=(fd,),
        )
    finally:
        os.close(fd)
    for _ in range(120):
        latest = status(root)
        if latest["serial"] > previous["serial"]:
            return latest
        require(process.poll() is None, "调度器未接管")
        time.sleep(0.1)
    raise ValueError("本机接管未确认，请查询任务状态")


def handle(args, root):
    if args.operation == "start":
        from davinci_ai_cut.portrait_enhance.transfer import VERSION

        from .repair_plan import VERSION as REPAIR

        initialize(root, options(args) | dict(visual_transfer=VERSION, repair_protocol=REPAIR))
    result = status(root) if args.operation == "status" else launch(root)
    print(canonical(result), flush=True)
    return int(result["state"] == "stopped") * 2


def watch(root, fd):
    record(root, "accepted", session=os.getsid(0))
    limit = load(root / "job.json")["retries"]
    while True:
        result = subprocess.run(
            [sys.executable, "-m", __spec__.name, "work", str(root), str(fd)], pass_fds=(fd,)
        )
        if status(root)["state"] in ("delivered", "stopped"):
            return
        used = sum(load(p)["state"] == "worker_interrupted" for p in events(root))
        if used >= limit:
            stop(root, RuntimeError("工作进程恢复次数耗尽"), code=result.returncode)
            return
        record(root, "worker_interrupted", code=result.returncode)
        time.sleep(3)


def predecessor(root, previous):
    if previous is None:
        return None
    parent = previous if (previous / "job.json").is_file() else previous.parent
    if parent == root or not (parent / "job.json").is_file():
        return previous
    if status(parent)["state"] not in ("delivered", "stopped"):
        raise bridge.Waiting("前任务仍有待执行的工作")
    if parent != previous:
        return previous
    # A rolled-back version may still be open in Resolve. Identify the last actual
    # execution, then require the complete terminal receipt check before switching.
    for p in reversed(events(parent)):
        event = load(p)
        if event["state"] == "execute":
            import re

            require(re.fullmatch(r"cut-(?:[0-2]|safe)-[0-5]", event["cut"]), "前任务工程不明确")
            return parent / event["cut"]
    raise bridge.Waiting("前任务无可核对的工程")


def environment(root, path, previous, s):
    from .__main__ import create

    name = s["project"]
    previous = predecessor(root, previous)
    with writer():
        view = bridge.invoke("assess", name)
        if view == "console" and s["phase"] == "prepare" and s.get("import_receipt"):
            # Resolve may hide just the editor after a focus change during import.
            # One attempt per confirmed receipt, with no GUI action on stale state.
            require(s == current(path), "工程现场记录已改变")
            q = driver.request_for(path, s, *driver.context(path, s))
            receipt = driver.pending_import(q, s)
            nonce = receipt["request"]
            if any(load(p).get("reveal_request") == nonce for p in events(root)):
                raise bridge.Waiting("等待恢复任务主窗口")
            record(root, "reveal", cut=path.name, reveal_request=nonce)
            data = dict(project=name, request=nonce, uid=q["uid"])
            if bridge.invoke("reveal", name, data) != "revealed":
                raise bridge.Waiting("恢复任务主窗口未确认")
            view = bridge.invoke("assess", name)
        if view == "report" and s.get("receipts"):
            require(bridge.invoke("recover", name) == "dismissed", "无法确认崩溃报告已关闭")
            view = "absent"
        if view == "absent":
            count = sum(
                load(p)["state"] == "launch" and load(p).get("project") == name
                for p in events(root)
            )
            require(count <= s["limit"], "Resolve 自动启动次数耗尽")
            require(bridge.invoke("launch", name) == "launched", "启动未确认")
            record(root, "launch", project=name)
            raise bridge.Waiting("等待 Resolve 就绪")
    if view == "target":
        require(
            s["phase"] != "bind"
            or any(
                not p.is_symlink()
                and (entry := load(p))["event"] == "create_intent"
                and all(entry[k] == s[k] for k in ("run", "project", "plan", "root"))
                for p in records(path)
            ),
            "从未请求创建的同名工程",
        )
        return
    if view == "manager" and s["phase"] != "bind":
        if any(
            load(p)["state"] == "launch" and load(p).get("project") == name for p in events(root)
        ):
            raise Restart("重启回到项目管理器，隔离原任务并另建工程")
        raise bridge.Waiting("等待已绑定的任务工程")
    if s["phase"] != "bind":
        raise bridge.Waiting("非目标工程或状态未知")
    if view == "other" and previous:
        prior = current(previous)
        expected = prior["project"] + ("_restore" if "restored" in prior["receipts"] else "")
        if bridge.invoke("assess", expected) != "target":
            raise bridge.Waiting("其他工程，等待安全切换")
    elif view != "manager":
        raise bridge.Waiting("等待本地项目管理器或已验证的上次任务")
    result = create(path, previous if view == "other" else None)
    if result["status"] == "waiting":
        raise bridge.Waiting(result["error"])


class Restart(Exception):
    """Confirmed application loss. Never replay onto an unknown project."""


def execute(root, version, previous, bundle, intent, limit):
    for attempt in range(limit + 1):
        path = root / f"cut-{version}-{attempt}"
        abandoned = root / f"abandoned-{version}-{attempt}.json"
        guarded = version != 0 and "assembly" in intent
        if guarded:
            require(attempt == 0 and not abandoned.exists(), "修订不可隔离重放")
        if abandoned.exists():
            continue
        if not path.exists():
            submit(bundle, path, limit, sequence=intent)
        s = current(path)
        require(
            load(path / "inputs.json") == bundle
            and load(path / "edit-plan.json")["intent"] == intent,
            "版本输入或计划与已受理请求不符",
        )
        driver.context(path, s)
        if guarded:
            from . import transaction

            transaction.authorize(root, version, previous, path)
        while s["phase"] != "done":
            if guarded:
                require(
                    not s.get("partial")
                    and s["status"] not in ("inflight", "retry")
                    and (s["status"] != "waiting" or s["phase"] == "bind"),
                    "修订写入状态未知",
                )
            require(s["status"] != "stopped", f"{path.name} {s['phase']} {s.get('error')}")
            try:
                environment(root, path, previous, s)
                record(root, "execute", cut=path.name, phase=s["phase"], project=s["project"])
                s = driver.advance(path)
                if s["status"] == "waiting":
                    require(not guarded, "修订命令未取得确定回执，停止重试")
                    raise bridge.Waiting(s["error"])
                if s["status"] == "rendering":
                    time.sleep(5)
            except Restart as exc:
                if guarded:
                    raise ValueError("修订中断，不允许重建") from exc
                publish(abandoned, dict(reason=str(exc), project=s["project"], phase=s["phase"]))
                record(root, "isolated", cut=path.name, reason=str(exc))
                break
            except (bridge.Waiting, ValueError) as exc:
                if isinstance(exc, ValueError) and str(exc) != "另一任务占用 Resolve":
                    raise
                record(root, "waiting", cut=path.name, phase=s["phase"], reason=str(exc))
                time.sleep(8)
                s = current(path)
        else:
            require(s["status"] == "verified" and s.get("proof"), "成片未验证")
            return path
    raise ValueError("应用恢复次数耗尽")


def reduce_effects(state, intent):
    """Allow a proven local mix preflight failure or a completed rejected render."""
    if driver.dry_only(state) and "sound" in intent:
        return {k: v for k, v in intent.items() if k != "sound"}
    if (
        state["phase"] != "backup"
        or state["status"] != "stopped"
        or state.get("job")
        or state.get("partial")
        or state["receipts"].get("after", {}).get("render") != "Complete"
    ):
        return None
    reason = state.get("error", "")
    out = intent.copy()
    if any(v in reason for v in ("构图", "主体缩放", "人脸与字幕", "人脸缺失")):
        out.update(moves=[], portrait=[])
    elif any(v in reason for v in ("图卡显示", "图卡画面")):
        out.update(cards=[], motion=[])
    elif any(v in reason for v in ("转场方向", "片尾明暗", "标题遮罩")):
        out.update(motion=[])
    elif any(v in reason for v in ("混音", "双预览", "分轨未生效", "附加轨", "对白电平")):
        out.pop("sound", None)
    elif "字幕或修订区间外变化过大" in reason:
        out.update(grades=[], portrait=[])
    return out if out != intent else None


def stop(root, exc, **data):
    try:
        fields = quality.failure(root, status(root)["job"], exc)
    except Exception as error:
        fields = dict(reason_code="evidence_error", error=type(error).__name__)
    record(root, "stopped", reason=str(exc)[:900], kind=type(exc).__name__, **fields, **data)


def run(root):
    if status(root)["state"] in ("stopped", "delivered"):
        return
    try:
        _run(root)
    except Exception as exc:
        stop(root, exc)
        raise


def _direct(root, bundle, tm, config, hashes):
    from .director import direct

    path = root / "selection.json"
    if not path.exists():
        selection = direct(root, bundle, tm, config)
        publish(path, selection)
    selection = load(path)
    from .director import source_sample, translate

    attempt = selection["attempt"]
    require(type(attempt) is int and 0 <= attempt < 3, "导演重试记录无效")
    trace = load(root / f"director-{attempt}.json")
    from .director import REFERENCE_DIRECT, brief_for, material
    from .model import ask
    from .visual import direct_art

    require("design_attempt" in selection, "无样片适配记录，不能复用旧导演结果")
    from .adaptation import briefing

    data = briefing(root, material(bundle, tm, config, hashes))
    sample = source_sample(root, bundle, tm, data)
    art, design_attempt = direct_art(
        root, data, sample, config["require_title"], tm, config["direction_schema"]
    )
    metadata = dict(attempt=attempt, design_attempt=design_attempt)
    expected = data | dict(visual_design=art, validation_error=trace["data"]["validation_error"])
    require(
        trace["data"] == expected and selection["design_attempt"] == design_attempt,
        "样片适配与逐段决策不符",
    )
    ask(
        root / f"director-{attempt}.json",
        "ai-director",
        brief_for(data),
        expected,
        REFERENCE_DIRECT,
        [sample],
    )
    require(
        trace["role"] == "ai-director"
        and trace["response"]["ticket"] == trace["ticket"]
        and trace["evidence"] == [sample.evidence()]
        and selection
        == translate(trace["response"]["result"], bundle, tm, config, art, data, root=root)
        | metadata,
        "导演版本冲突",
    )
    return selection, data["style_profile"]


def _run(root):
    config = load(root / "job.json")
    require(config["allow_model"] is True, "缺少模型授权")
    profile = reference(config)
    record(root, "intake")
    bundle, tm = prepare(root, config)
    admitted = load(root / "admitted.json")
    requirements = quality.build_requirements(
        status(root)["job"], config, bundle, admitted["hashes"], tm, profile
    )
    from .adaptation import prepare as adapt

    if requirements["title"].get("conflicts"):
        quality.checkpoint(root / "requirements.json", requirements)
        quality.ensure_title(root, requirements)
    requirements = adapt(root, requirements, config, bundle, tm, profile, create=True)
    quality.checkpoint(root / "requirements.json", requirements)
    record(root, "direct", requirements=digest(requirements))
    selection, selected_profile = _direct(root, bundle, tm, config, admitted["hashes"])
    previous = Path(config["previous"]) if config["previous"] else None
    try:
        first = execute(root, 0, previous, bundle, selection["intent"], config["retries"])
    except ValueError:
        candidates = sorted(root.glob("cut-0-*"))
        if not candidates:
            raise
        failed = candidates[-1]
        fallback = reduce_effects(current(failed), selection["intent"])
        if not fallback:
            raise
        original = selection["intent"]
        selection = dict(
            selection,
            intent=fallback,
            degraded=[
                *selection["degraded"],
                dict(
                    cut=failed.name,
                    reason=current(failed)["error"],
                    removed=[
                        key
                        for key in selection["intent"]
                        if key not in fallback or selection["intent"][key] != fallback[key]
                    ],
                ),
            ],
        )
        record(root, "degraded", cut=failed.name, reason=current(failed)["error"])
        if "repair_protocol" in requirements:
            from . import transaction

            first = transaction.fallback(
                root, failed, requirements, original, fallback, bundle, config["retries"], execute
            )
        else:
            first = execute(root, "safe", failed, bundle, fallback, config["retries"])
    from .review import finish

    result = finish(
        root,
        first,
        bundle,
        tm,
        selection,
        config["retries"],
        execute,
        record,
        style_profile=reference(config),
    )
    from .handoff import audit, brief_text, write_brief

    require(profile == reference(config) == selected_profile, "Style Profile 在执行期间发生变化")
    result["style_profile"] = config["style_profile"]["identity"]
    assessment = quality.release(root, result, requirements)
    result["quality"] = dict(
        report="quality.json",
        sha256=fingerprint(root / "quality.json")["sha256"],
        requirements=digest(requirements),
        warnings=len(assessment["issues"]),
    )
    audit(root, result, tm)
    text = brief_text(root, result)
    # Indexing the project and media can take time. Rebind the selected artifacts
    # and exact evidence again immediately before publishing either entry point.
    require(quality.release(root, result, requirements) == assessment, "发布前质量证据改变")
    brief = write_brief(root, result, prepared=text)
    report = root / "delivery.json"
    if not report.exists():
        publish(report, result)
    require(not report.is_symlink(), "交付记录不可为链接")
    require(load(report) == result, "交付记录与当前产物冲突")
    record(
        root,
        "delivered",
        cut=result["cut"],
        project=result["project"],
        report=str(report),
        brief=str(brief),
        quality="quality.json",
    )


if __name__ == "__main__":
    mode, folder, descriptor = sys.argv[1:]
    here = Path(folder)
    private(here)
    require(
        os.path.samestat(os.fstat(int(descriptor)), (here / "supervisor.lock").stat()), "锁不符"
    )
    fcntl.flock(int(descriptor), fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        if mode == "watch":
            watch(here, int(descriptor))
        elif mode == "work":
            run(here)
        if status(here)["state"] == "stopped":
            sys.exit(2)
    except Exception as e:
        if status(here)["state"] not in ("stopped", "delivered"):
            stop(here, e)
        sys.exit(2)
