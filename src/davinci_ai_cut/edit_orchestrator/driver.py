"""Durable 16-A state machine. Persist the intent before every external write."""

import math
import secrets
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from davinci_ai_cut.common.errors import DavinciAiCutError
from davinci_ai_cut.fcpxml_builder import TimelineMap

from . import bridge
from .baseline import digest, fingerprint, fingerprints, load, require, stage
from .plan import segments, validate
from .store import current, save, writer

# One variable at a time on the current, unpublished Preview. The last pass
# restores all layers. No transitions into these phases on archived jobs.
PROBES = dict(noLight="light", noTone="tone", noSoften="soften", noGrade="grade", checkOn="none")


def passes(plan):
    if "transfer" not in plan.get("intent", {}):
        return []
    kinds = {o["kind"] for o in plan.get("portrait", [])}
    if plan.get("colors"):
        kinds.add("grade")
    return (
        [step for step, kind in PROBES.items() if kind in kinds or kind == "none"] if kinds else []
    )


STEPS = (
    "bind",
    "prepare",
    "before",
    "checkpoint",
    "duplicate",
    "apply",
    "materialize",
    "after",
    *PROBES,
    "mix",
    "mixed",
    "backup",
    "restore",
    "rebind",
    "bypass",
    "restored",
    "verify",
)
RENDERS = ("before", "after", "mixed", "restored", *PROBES)
BACKUPS = ("checkpoint", "backup")


def context(folder, state):
    bundle = load(folder / "inputs.json")
    hashes = fingerprints(bundle)
    require(
        hashes == load(folder / "fingerprints.json")
        and digest([bundle, hashes]) == state["baseline"],
        "输入指纹或路径已改变，停止",
    )
    plan = load(folder / "edit-plan.json")
    require(digest(plan) == state["plan"], "计划被更改")
    tm = TimelineMap.from_dict(load(Path(bundle["timeline"])))
    if plan.get("schema_version") in ("2.3", "2.4", "2.5", "2.6", "2.7", "2.8", "2.9"):
        from .sequence import validate_sequence

        action = validate_sequence(plan, bundle, tm, state["run"], state["baseline"])
        if plan["schema_version"] == "2.9":
            from .protocol import verify_job

            verify_job(folder.parent, bundle, hashes, tm, plan)
    elif plan.get("schema_version") == "2.2":
        from davinci_ai_cut.color_grade import validate_grades

        action = validate_grades(plan, tm, state["run"], state["baseline"])
    elif plan.get("schema_version") == "2.1":
        from davinci_ai_cut.subtitle_style.captions import validate_captions

        action = validate_captions(plan, bundle, tm, state["run"], state["baseline"])
    else:
        action = validate(plan, state["run"], state["baseline"], tm)
    if action.get("headlines") and "materialize" in state["receipts"]:
        from .headline import verify_carrier

        verify_carrier(folder, action)
    if "sound_plan" in state:
        from davinci_ai_cut.audio_mix.stage import verify_assets

        verify_assets(folder, state)
    if action.get("cards"):
        from davinci_ai_cut.visual_insert.assets import stage as stage_art

        stage_art(folder, action, tm)
    require(state["project"] == "DAC_" + state["run"], "任务工程名冲突")
    for name, identity in state["artifacts"].items():
        require(
            name in (*BACKUPS, *RENDERS) and fingerprint(output(folder, name)) == identity,
            "已验证产物被替换",
        )
    return stage(folder, bundle, hashes), tm, action


def output(folder, step):
    return folder / (step + (".drp" if step in BACKUPS else ".mp4"))


def verify_drp(path, q):
    import re
    from zipfile import BadZipFile, ZipFile

    require(not path.is_symlink() and path.is_file(), "DRP 缺失或链接不安全")
    try:
        with ZipFile(path) as z:
            require(z.testzip() is None, "DRP 损坏")
            doc = z.read("project.xml")
            root = re.search(rb'^<SM_Project DbId="([^"]+)">', doc[:512], re.MULTILINE)
            require(
                root
                and root[1].decode() == q["uid"]
                and q["timeline"].encode() in doc
                and q["run"].encode() in doc
                and any(x.startswith("SeqContainer/") for x in z.namelist()),
                "DRP 与当前工程或时间线不符",
            )
    except (BadZipFile, KeyError) as exc:
        raise ValueError("DRP 无法读取") from exc


def request_for(folder, state, bundle, tm, op):
    step = state["phase"]
    receipts = state["receipts"]
    restore = state["project"] + "_restore"
    restored = step in ("rebind", "bypass", "restored")
    base = step in ("prepare", "before", "checkpoint")
    assigned = "rebind" if restored else "bind"
    project = restore if restored else state["project"]
    composite = op.get("schema_version") in ("2.3", "2.4", "2.5", "2.6", "2.7", "2.8", "2.9")
    captions = op.get("schema_version") == "2.1" or composite
    color = op.get("schema_version") == "2.2"
    control = op["operations"][0] if captions or color else op
    q = dict(
        run=state["run"],
        project=project,
        plan=state["plan"],
        operation="sequence"
        if composite
        else "caption-set"
        if captions
        else "color-set"
        if color
        else control["id"],
        revision=1,
        request=secrets.token_hex(16),
        step=step,
        restore=restore,
        base="Source",
        copy="Edit",
        active="Source" if base else "Edit",
        count=1 if base else 2,
        index=control["segment"] + 1,
        spans=segments(tm),
        rate=f"{float(tm.fps):.3f}".rstrip("0").rstrip("."),
        width=tm.source["display_width"],
        height=tm.source["display_height"],
        video=bundle["video"],
        xml=bundle["fcpxml"],
        stamp=state["run"] + "-" + state["plan"],
        saturation=1 if captions or color else control["saturation"],
        label="DAC_" + state["run"][:12],
        enabled=step not in ("bypass", "restored"),
        reconcile=state["attempt"] > 0,
        graded=step in PROBES
        or step
        in ("apply", "after", "mix", "mixed", "backup", "restore", "rebind", "bypass", "restored"),
    )
    if color and q["graded"]:
        q["colors"] = [
            dict(index=v["segment"] + 1, label=v["label"], **v["params"]) for v in op["operations"]
        ]
    if captions:
        q["enabled"] = True
        if (q["graded"] and step != "apply") or step == "materialize":
            q.update(active="Preview", count=3)
        if q["graded"] or step == "materialize":
            q["graded"] = False
            style = op["style"]
            q["style"] = {
                k: style[k]
                for k in ("font", "face", "plate", "stroke", "shadow", "revision", "y", "accent")
                if k in style
            }
            q["captions"] = [
                {k: c[k] for k in ("cue", "start", "end", "segment", "layers")}
                for c in op["operations"]
            ]
            from davinci_ai_cut.subtitle_style.captions import advance_width

            for row in q["captions"]:
                row["layers"] = [
                    layer | {"width": advance_width(layer["text"], layer["size"]) * layer["zoom"]}
                    for layer in row["layers"]
                ]
            if composite:
                from .sequence import enrich

                enrich(q, op)
                # Fusion exposes the optional shading inputs only on a later
                # call after the Text+ nodes have been activated.
                band = bool(op.get("headlines")) and "center_y" in op["headlines"][0]["lines"][
                    0
                ].get("backdrop", {})
                if op.get("headlines") and (step != "apply" or band):
                    from .headline import carrier

                    q["headline"] = dict(
                        lines=op["headlines"][0]["lines"], path=carrier(folder, op, tm)
                    )
                    # Older projects used Background alpha without premultiplication.
                    # Preserve their readback and bind new renders to the Merge control.
                    if any(line.get("backdrop") for line in q["headline"]["lines"]) and (
                        step in ("apply", "materialize")
                        or receipts["materialize"].get("surfaceMode") == "blend"
                    ):
                        q["surfaceMode"] = "blend"
                    if step == "materialize" and band and receipts["apply"].get("theme"):
                        q["draftTheme"] = receipts["apply"]["theme"]
                    if step not in ("apply", "materialize", "rebind"):
                        q["themeIdentity"] = receipts["rebind" if restored else "materialize"][
                            "theme"
                        ]
                if op.get("sound") and step in ("mix", "mixed", "backup"):
                    from davinci_ai_cut.audio_mix.stage import attach

                    attach(q, folder, state, tm, op)
                if op.get("cards"):
                    from davinci_ai_cut.visual_insert.cards import bundle_cards

                    bundle_cards(q, op, folder)
                    if "images" in q and step not in ("materialize", "rebind"):
                        q["imageIdentity"] = receipts["rebind" if restored else "materialize"][
                            "pictures"
                        ]
            q["revised"] = step in ("bypass", "restored")
    if step in PROBES:
        order = ["after", *passes(op)]
        require(step in order and state["status"] != "verified", "不允许的逐层旁路")
        previous_step = order[order.index(step) - 1]
        require(
            receipts[previous_step]["render"] == "Complete" and previous_step in state["artifacts"],
            "上一层没有成像回执",
        )
        q.update(
            visualOff=PROBES[step],
            visualFrom=PROBES.get(previous_step, "none"),
            enabled=step != "noGrade",
        )
    if state["status"] == "inflight":
        q["reconcile"] = True
    if step != "bind":
        bind = receipts.get(assigned, receipts["bind"])
        q.update(library=bind["library"], folder=bind["folder"])
        q["old" if step == "rebind" else "uid"] = bind["project"]
    if step not in ("bind", "prepare"):
        parent = receipts["prepare"]
        q["balance"] = parent["balance"]
        if step == "duplicate":
            q.update(
                parent=parent["timeline"],
                parentObjects=parent["objects"],
                parentOrigin=int(parent["origin"]),
            )
        elif step == "materialize":
            draft = receipts["apply"]
            q.update(
                parent=parent["timeline"],
                parentObjects=parent["objects"],
                parentOrigin=int(parent["origin"]),
                draft=draft["timeline"],
                draftObjects=draft["objects"],
                exportDir=tempfile.mkdtemp(dir=folder, prefix="fusion-"),
            )
        elif step != "rebind":
            key = "materialize" if captions and step != "apply" else "duplicate"
            previous = parent if base else receipts["rebind" if restored else key]
            q.update(
                timeline=previous["timeline"],
                objects=previous["objects"],
                origin=int(previous["origin"]),
                initialLabel=previous.get("label", ""),
            )
    if step in RENDERS:
        path = output(folder, step)
        require(not path.is_symlink(), "不允许渲染到链接")
        q.update(directory=str(folder), filename=step, exists=path.exists())
        if state.get("job"):
            q["job"] = state["job"]
    if step in BACKUPS or step == "restore":
        path = output(folder, "backup" if step == "restore" else step)
        if step != "restore":
            require(not path.is_symlink(), "备份路径包含链接")
            if path.exists():
                require(
                    state["status"] == "inflight" and state["event"] == "intent",
                    "备份目标已存在，禁止覆盖",
                )
                verify_drp(path, q)
                q["reuse"] = True
        q["drp"] = str(path)
    return q


def check_receipt(q, r):
    require(all(r.get(key) == str(q[key]) for key in bridge.KEYS), "回执身份错误")
    require(r["status"] == "ok", r.get("error", "执行失败"))
    require(r.get("project") and r.get("library") and "folder" in r, "缺少工程身份")
    if "uid" in q:
        require(
            (r["project"], r["library"], r["folder"]) == (q["uid"], q["library"], q["folder"]),
            "工程已切换",
        )
    step = q["step"]
    if step == "bind":
        return
    if step == "rebind":
        require(
            r["project"] != q["old"]
            and r["library"] == q["library"]
            and r["folder"] == q["folder"],
            "未另名恢复",
        )
    require(
        r.get("timeline")
        and r.get("target")
        and r["target"] in r["objects"].split(",")
        and int(r["frames"]) == q["spans"][-1][1],
        "缺少对象或帧回读",
    )
    ids = r["objects"].split(",")
    require(
        len(ids) == 4 * len(q["spans"])
        and ids[2 * (q["index"] - 1)] == r["target"]
        and len(set(ids[::2])) == 2 * len(q["spans"])
        and len(set(ids[1::2])) == 1,
        "目标、音视频对象或媒体身份异常",
    )
    if "timeline" in q:
        require(
            (r["timeline"], r["objects"], int(r["origin"]))
            == (q["timeline"], q["objects"], q["origin"]),
            "对象已改变",
        )
    if step in ("duplicate", "materialize"):
        require(
            r["timeline"] != q["parent"] and int(r["origin"]) == q["parentOrigin"], "副本不独立"
        )
    if "colors" in q:
        from davinci_ai_cut.color_grade.grade import verify_readback

        verify_readback(q, r, ids)
    else:
        require(
            r.get("balance")
            and r.get("balance") == q.get("balance", r["balance"])
            and r.get("enabled") == str(q["enabled"]).lower()
            and math.isclose(
                float(r["saturation"]), q["saturation"] if q["graded"] else 1, abs_tol=0.0001
            ),
            "调色参数回读不符",
        )
    if "moves" in q:
        from .sequence import readback

        readback(q, r)
    if "captions" in q:
        require(
            int(r["captions"]) == len(q["captions"])
            and int(r["layers"]) == sum(len(c["layers"]) for c in q["captions"])
            and r["revised"] == str(q["revised"]).lower(),
            "字幕回读不完整",
        )
    if q["graded"] and "colors" not in q:
        require(r.get("label") == q["label"], "调色节点标签不符")
    if step in PROBES:
        require(r.get("visualOff") == q["visualOff"] == PROBES[step], "逐层旁路回读不符")
    if step in RENDERS:
        require(
            r.get("job")
            and r["job"] == q.get("job", r["job"])
            and r["render"] in ("Ready", "Rendering", "Complete"),
            "渲染作业回读不符",
        )
    if step in BACKUPS:
        require(r.get("exported") == "true", "备份未确认")
    if step == "restore":
        require(r.get("imported") == q["restore"], "恢复未确认")


def record_intervention(folder, action, reason):
    with writer():
        s = current(folder)
        require(action.strip() and reason.strip(), "请记录操作与原因")
        entry = dict(
            phase=s["phase"], at=datetime.now(UTC).isoformat(), action=action, reason=reason
        )
        save(folder, s, "manual", interventions=[*s["interventions"], entry])
        return s


def pending_import(q, state):
    """An acknowledged import can only be confirmed, never issued a second time."""
    receipt = state["import_receipt"]
    require(q["step"] == "prepare" and "prepare" not in state["receipts"], "导入阶段冲突")
    check_receipt(q | dict(request=receipt["request"]), receipt)
    return receipt.copy()


def advance(folder, send=bridge.call):
    from davinci_ai_cut.audio_mix.stage import InsufficientHeadroom

    with writer():
        state = current(folder)
        step = state["phase"]
        require(state["status"] != "stopped", "达到停止条件，请检查任务记录")
        response = {}
        try:
            ctx = context(folder, state)
            if step == "done":
                require(state["status"] == "verified" and state.get("proof"), "完成状态异常")
                return state
            require(step in STEPS, "未知执行阶段")
            if step == "verify":
                from .verify import verify

                if ctx[-1].get("schema_version") == "2.5":
                    from davinci_ai_cut.visual_insert.check import compare_art

                    proof = compare_art(folder, *ctx, state["preview"])
                elif ctx[-1].get("schema_version") == "2.4":
                    from davinci_ai_cut.portrait_enhance.check import compare_portrait

                    proof = compare_portrait(folder, *ctx, state["preview"])
                elif ctx[-1].get("schema_version") == "2.2":
                    from davinci_ai_cut.color_grade.check import verify_grades

                    proof = verify_grades(folder, *ctx)
                elif ctx[-1].get("schema_version") == "2.1":
                    from davinci_ai_cut.subtitle_style.evidence import inspect

                    proof = inspect(folder, *ctx)
                else:
                    proof = verify(folder, *ctx)
                context(folder, state)
                save(folder, state, "decoded", phase="done", status="verified", proof=proof)
                return state
            if (
                step == "backup"
                and ctx[-1].get("schema_version")
                in ("2.1", "2.3", "2.4", "2.5", "2.6", "2.7", "2.8", "2.9")
                and "source_picture" not in state.get("preview", {})
            ):
                if ctx[-1]["schema_version"] in ("2.3", "2.4", "2.5", "2.6", "2.7", "2.8", "2.9"):
                    from .sequence import preview
                else:
                    from davinci_ai_cut.subtitle_style.evidence import preview

                from .verify import check_baseline

                baseline = check_baseline(output(folder, "before"), ctx[0], ctx[1])
                evidence = preview(folder, ctx[1], ctx[-1])
                evidence["source_picture"] = baseline
                context(folder, state)
                save(folder, state, "checked_preview", preview=evidence)
            try:
                q = request_for(folder, state, *ctx)
            except InsufficientHeadroom as exc:
                require(
                    step == "mix" and state["status"] == "ready" and not state["attempt"],
                    "无法确认混音预检状态",
                )
                save(folder, state, "mix_preflight_rejected", status="stopped", error=str(exc))
                return state
            if step == "prepare" and "import_receipt" in state:
                response = pending_import(q, state)
            else:
                save(folder, state, "intent", status="inflight", request=q["request"], error="")
                response = send(q)
                if (
                    response.get("error") == "poll_active_job"
                    and state.get("job")
                    and state["job"] == response.get("job")
                    and step in RENDERS
                ):
                    save(folder, state, "poll", status="rendering")
                    return state
                if response.get("error") == "busy":
                    raise bridge.Waiting("Resolve 正在渲染")
                check_receipt(q, response)
            if step == "prepare":
                # The media importer can settle after SaveProject returns. Only repeat
                # the save within this same locked import, rechecking all identities.
                follow = q | dict(
                    step="confirmImport",
                    request=secrets.token_hex(16),
                    timeline=response["timeline"],
                    origin=int(response["origin"]),
                    objects=response["objects"],
                    balance=response["balance"],
                )
                save(
                    folder,
                    state,
                    "imported",
                    status="inflight",
                    import_receipt=response,
                    request=follow["request"],
                    error="",
                )
                result = send(follow)
                check_receipt(follow, result)
                response["confirmed"] = result["request"]
            if step in RENDERS and response["render"] != "Complete":
                save(folder, state, "poll", status="rendering", job=response["job"])
                return state
            artifacts = state["artifacts"].copy()
            if step in (*BACKUPS, *RENDERS):
                if step in BACKUPS:
                    verify_drp(output(folder, step), q)
                    if step == "backup" and "captions" in q:
                        from .drp_timing import verify_timing

                        timing = verify_timing(output(folder, step), q["spans"])
                        require(
                            q.get("reuse")
                            or int(response.get("syncedInputs", 0)) == timing["compositions"],
                            "存档与现场合成数量不符",
                        )
                        response["drp_timing"] = timing
                item = fingerprint(output(folder, step))
                require(item["size"] > 0, "产物为空")
                artifacts[step] = item
            next_step = STEPS[STEPS.index(step) + 1]
            if (
                step == "backup"
                and "captions" in q
                and "revision" not in q["style"]
                and not q.get("testPortrait")
                and not q.get("replaceImage")
            ):
                context(folder, state)
                save(
                    folder,
                    state,
                    "caption_delivery",
                    phase="done",
                    status="verified",
                    receipts={**state["receipts"], step: response},
                    artifacts=artifacts,
                    proof={**state["preview"], "reopen": "not_tested"},
                )
                return state
            if step == "after" or step in PROBES:
                order = ["after", *passes(ctx[-1])]
                pending = order[order.index(step) + 1 :]
                next_step = pending[0] if pending else ("mix" if ctx[-1].get("sound") else "backup")
            if step == "apply" and "captions" not in q:
                next_step = "after"
            save(
                folder,
                state,
                "confirmed",
                receipts={**state["receipts"], step: response},
                status="ready",
                phase=next_step,
                attempt=0,
                job=None,
                artifacts=artifacts,
                partial={},
            )
        except bridge.Waiting as exc:
            save(folder, state, "wait", status="waiting", error=str(exc))
        except (ValueError, OSError, KeyError, TypeError, OverflowError, DavinciAiCutError) as exc:
            n = state["attempt"] + 1
            conflict = step == "restore" and response.get("error") == "restore_conflict"
            save(
                folder,
                state,
                "failed",
                attempt=n,
                status="stopped" if conflict or step == "done" or n > state["limit"] else "retry",
                error=str(exc),
                partial=response,
            )
        return state


def dry_only(state):
    return (
        state["phase"] == "mix"
        and state.get("event") == "mix_preflight_rejected"
        and state["status"] == "stopped"
        and "sound_plan" not in state
        and not state.get("job")
        and not state.get("partial")
        and not {"mix", "mixed"} & state["receipts"].keys()
        and {"checkpoint", "after"} <= state["artifacts"].keys()
        and state["receipts"]["after"]["render"] == "Complete"
    )


def authorize_switch(folder, send=bridge.call):
    """Under the writer lock recheck an idle, terminal task before creating its successor."""
    old = current(folder)
    # A failed decode after a complete render is also a safe terminal state
    # for a new isolated attempt. Do not resume, mark as verified or reuse it.
    rejected = (
        old["phase"] == "backup"
        and old["status"] == "stopped"
        and old.get("error")
        and "after" in old.get("artifacts", {})
        and "checkpoint" in old["artifacts"]
        and old.get("receipts", {}).get("after", {}).get("render") == "Complete"
        and not old.get("partial")
        and not old.get("job")
    )
    require(
        rejected
        or dry_only(old)
        or (old["phase"] == "done" and old["status"] == "verified" and old.get("proof")),
        "前任务尚未完成",
    )
    last = (
        "restored"
        if "restored" in old["receipts"]
        else "mixed"
        if "mixed" in old["receipts"]
        else "after"
    )
    q = request_for(folder, old | {"phase": last}, *context(folder, old))
    q["step"] = "inspect"
    for key in ("filename", "directory", "exists", "job"):
        q.pop(key, None)
    r = send(q)
    if r.get("error") == "busy":
        raise bridge.Waiting("前任务仍在渲染")
    check_receipt(q, r)
    return {"project": q["project"], "request": q["request"]}
