"""Audit a pinned offline archive. Never resume the job or resolve historical paths."""

import argparse
import re
import secrets
import sys
from pathlib import Path

from davinci_ai_cut.edit_orchestrator import quality, store
from davinci_ai_cut.edit_orchestrator.baseline import (
    ROLES,
    digest,
    fingerprint,
    fingerprints,
    load,
    require,
    verified_bytes,
)
from davinci_ai_cut.fcpxml_builder import TimelineMap
from davinci_ai_cut.reference_style import load_profile


def _identity(row):
    return {key: row[key] for key in ("size", "sha256")}


def _inventory(root, anchor):
    """Only names enumerated on disk and authenticated by the caller may be opened."""
    manifest = root / "SHA256SUMS"
    pin = fingerprint(manifest)
    require(pin["sha256"] == anchor, "归档摘要错误")
    expected = {}
    for line in verified_bytes(manifest, pin).decode().splitlines():
        sha, sep, name = line.partition("  ")
        require(sep and name not in expected and re.fullmatch("[0-9a-f]{64}", sha), "清单异常")
        expected[name] = sha
    actual = {}
    for path in root.rglob("*"):
        require(not path.is_symlink() and path.resolve() == path, "归档含链接")
        if not path.is_dir() and path != manifest:
            actual[path.relative_to(root).as_posix()] = fingerprint(path)
    require({k: v["sha256"] for k, v in actual.items()} == expected, "归档文件集或摘要不符")
    files = load(root / "inventory.json", identity=actual["inventory.json"])["files"]
    sources = {}
    for row in files:
        name = row["archive"]
        require(actual[name] == _identity(row) and row["source"] not in sources, "来源冲突")
        sources[row["source"]] = root / name
    require(
        len(set(sources.values())) == len(files)
        and set(sources.values())
        == {root / k for k in actual if k.startswith(("inputs/", "session/"))},
        "来源清单不完整",
    )
    return actual, sources


def _inputs(root, sources, entry, config, admitted):
    roles = entry["inputs"]
    raw, hashes = admitted["bundle"], admitted["hashes"]
    require(raw["script_origin"] == config["script_origin"] == "original", "原文角色不符")
    require(set(raw) == {*ROLES, "script_origin"}, "V1 角色不完整")
    for role in ("video", "script"):
        require(
            config[role] == raw[role] == roles[role]["path"]
            and config["snapshot"][role] == hashes[role] == _identity(roles[role]),
            "任务输入与准入身份不符",
        )
    bundle = {key: str(sources[raw[key]]) if raw[key] is not None else None for key in ROLES}
    bundle["script_origin"] = "original"
    require(fingerprints(bundle) == hashes, "V1 证据不一致")

    def text(role):
        info = roles[role]
        return verified_bytes(sources[info["path"]], _identity(info))

    original, title, body = text("original"), text("title"), text("script")
    require(
        title + body == original
        and title == original.splitlines(keepends=True)[0]
        and body.strip()
        and title.strip(),
        "标题、口播与独立原稿不吻合",
    )
    style = config["style_profile"]
    require(
        style["identity"] == _identity(roles["profile"])
        and style["path"] == roles["profile"]["path"],
        "参考样片身份不符",
    )
    profile = load_profile(
        root / "session/job/style-profile.json",
        identity=style["identity"],
        inputs=config["snapshot"],
    )
    require(profile == load(root / "session/profile-projection.json"), "风格投影不一致")
    tm = TimelineMap.from_dict(load(Path(bundle["timeline"]), identity=hashes["timeline"]))
    return bundle, tm, profile, title.decode("utf-8-sig")


def _records(folder, prefix, counter, expected):
    paths = sorted(folder.glob(prefix + "[0-9]" * 6 + ".json"))
    require(paths, "缺少任务记录")
    for number, path in enumerate(paths, 1):
        state = load(path)
        require(
            path.name == f"{prefix}{number:06}.json"
            and state[counter] == number
            and all(state[k] == v for k, v in expected.items()),
            "历史任务序号或身份不符",
        )
    return state


def _evidence(root, actual, event, admitted, profile):
    job = root / "session/job"
    name = event["cut"]
    require(
        event["state"] == "delivered" and re.fullmatch(r"cut-(?:[0-2]|safe)-[0-5]", name),
        "缺少最终版本",
    )
    cut = job / name
    plan, review, video = (load(cut / f"{k}.json") for k in ("edit-plan", "review", "video-review"))
    report, log = load(job / "delivery.json"), load(job / "execution.json")
    operation = log["operations"][name]
    raw, hashes = admitted["bundle"], admitted["hashes"]
    baseline = digest([raw, hashes])
    version = digest(plan)
    old = f"{event['root']}/{name}"
    state = _records(
        cut,
        "",
        "sequence",
        dict(
            root=old, project=event["project"], plan=version, baseline=baseline, run=plan["run_id"]
        ),
    )
    require(
        state["status"] == operation["status"] == "verified"
        and state["phase"] == operation["phase"] == "done"
        and state["project"] == operation["project"]
        and load(cut / "inputs.json") == raw
        and load(cut / "fingerprints.json") == hashes
        and plan["baseline"] == baseline
        and log["source"] == hashes
        and log["job"] == event["job"]
        and log["started"] == event["started"]
        and log["project"] == report["project"] == event["project"] == "DAC_" + plan["run_id"]
        and report["cut"] == name
        and report["script_origin"] == raw["script_origin"]
        and report["plan"] == log["version"] == review["version"] == version
        and report["review"] == review
        and report["style_profile"]
        == log["style_profile"]
        == actual["session/job/style-profile.json"]
        and review["style_profile"] == profile
        and video["checks"] == log["coverage"]
        and video["issues"] == log["issues"]
        and report["proof"] == log["verification"] == state["proof"],
        "交付、计划、执行或审片版本不一致",
    )
    receipts = state["receipts"]
    after, backup = receipts["after"], receipts["backup"]
    require(
        operation["receipts"]
        == {
            key: {k: item[k] for k in ("request", "timeline", "job", "render") if k in item}
            for key, item in receipts.items()
        },
        "原生回执与执行索引不符",
    )
    for step, item in receipts.items():
        require(
            item["step"] == step
            and item["status"] == "ok"
            and item["operation"] == "sequence"
            and item["request"]
            and item["plan"] == version
            and item["run"] == state["run"]
            and item["revision"] == str(plan["revision"])
            and item["project"] == log["identity"]
            and all(item[k] == receipts["bind"][k] for k in ("library", "folder")),
            "原生回执身份不符",
        )
    files = state["artifacts"]
    require(
        log["timeline"] == after["timeline"] == backup["timeline"]
        and after["objects"] == backup["objects"]
        and after["render"] == "Complete"
        and backup["exported"] == "true"
        and backup["drp_timing"]["sha256"] == files["backup"]["sha256"]
        and files == report["artifacts"] == log["backups"]
        and report["mixed"] == (old + "/mixed.mp4" if "mixed" in files else None)
        and report["drp"] == old + "/backup.drp"
        and report["original"] == video["source"]["video_path"] == old + "/after.mp4"
        and files["after"]["sha256"] == video["source"]["source_file_sha256"]
        and files["after"]["size"] == video["source"]["file_size_bytes"],
        "渲染、DRP 或质检身份不符",
    )
    prefix = f"session/job/{name}/"
    for role, identity in files.items():
        suffix = ".drp" if role in {"backup", "checkpoint"} else ".mp4"
        require(actual[prefix + role + suffix] == identity, "交付文件不符")
    for row in log["media"]:
        require(actual[prefix + row["relative"]] == _identity(row), "工程媒体不符")
    for row in log["model_calls"]:
        require(actual["session/job/" + row["evidence"]]["sha256"] == row["sha256"], "模型证据不符")
    return plan, state, video, review


def diagnose(archive, anchor, output):
    root, output = archive.absolute(), output.absolute()
    require(root.is_dir() and root.resolve() == root, "归档目录不安全")
    require(
        output.resolve() == output
        and not output.is_relative_to(root)
        and not any(p.exists() and p.samefile(root) for p in output.parents),
        "诊断目录不得位于归档中",
    )
    actual, sources = _inventory(root, anchor)
    session = root / "session"
    entry, verdict = load(session / "admission.json"), load(root / "verdict.json")
    job = session / "job"
    config, admitted = load(job / "job.json"), load(job / "admitted.json")
    original = verdict["job_id"]
    require(
        re.fullmatch("[a-f0-9]{32}", original)
        and sources[entry["project_dir"] + "/job.json"] == job / "job.json"
        and entry["head"] == verdict["code_head"],
        "历史任务来源不符",
    )
    event = _records(
        job,
        "event-",
        "serial",
        dict(root=entry["project_dir"], config=digest(config), job=original),
    )
    accepted = load(session / "takeover.json")["accepted"]
    require(
        accepted["state"] == "accepted"
        and accepted == load(job / f"event-{int(accepted['serial']):06}.json"),
        "历史接管回执不符",
    )
    bundle, tm, profile, title = _inputs(root, sources, entry, config, admitted)
    plan, state, video, review = _evidence(root, actual, event, admitted, profile)
    require(
        review["full_copy"]
        == verified_bytes(Path(bundle["script"]), admitted["hashes"]["script"]).decode("utf-8-sig"),
        "审片口播原稿不符",
    )
    new = secrets.token_hex(16)
    req = quality.build_requirements(
        new, config, bundle, admitted["hashes"], tm, profile, title=title
    )
    result = quality.evaluate(req, plan, state, video, review)
    record = dict(
        schema_version="1.0",
        mode="offline_diagnosis",
        publishable=False,
        job=new,
        original_job=original,
        manifest_sha256=anchor,
        original_head=entry["head"],
        requirements=digest(req),
        quality=digest(result),
        decision=result["decision"],
        issues=len(result["issues"]),
    )
    with store.admission(output) as pending:
        store.publish(pending / "requirements.json", req)
        store.publish(pending / "quality.json", result)
        store.publish(pending / "diagnosis.json", record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = diagnose(args.archive, args.manifest_sha256, args.output)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError):
        print("归档、证据或输出目录校验失败，未发布诊断。", file=sys.stderr)
        return 1
    print("仅供诊断，不可发布。任务 {job}，{decision}，问题 {issues} 项。".format(**report))
    return 2 if report["decision"] == "blocked" else 0


if __name__ == "__main__":
    sys.exit(main())
