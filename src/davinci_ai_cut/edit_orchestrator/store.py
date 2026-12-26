"""Append-only task checkpoints. Publish a complete record or nothing."""

import fcntl
import os
import secrets
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from .baseline import admit, canonical, digest, load, require
from .plan import build


def publish(path, obj):
    with NamedTemporaryFile(dir=path.parent) as f:
        f.write((canonical(obj) + "\n").encode())
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private(folder):
    require(
        folder.resolve() == folder
        and folder.is_dir()
        and folder.owner() == Path.home().owner()
        and not folder.stat().st_mode & 0o077,
        "任务目录须为本人独占且无链接",
    )


@contextmanager
def writer():
    # One writer across output roots. Locks are released even on process death.
    root = Path.home() / "Library" / "Application Support" / "DaVinci AI Cut"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(root)
    with os.fdopen(
        os.open(root / "resolve.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b"
    ) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("另一任务占用 Resolve") from exc
        yield


def save(folder, state, event, **data):
    private(folder)
    number = state["sequence"] + 1
    updated = {
        **state,
        "sequence": number,
        "event": event,
        "at": datetime.now(UTC).isoformat(),
        **data,
    }
    publish(folder / f"{number:06}.json", updated)
    state.update(updated)


def current(folder):
    private(folder)
    states = sorted(folder.glob("[0-9][0-9][0-9][0-9][0-9][0-9].json"))
    require(bool(states) and not states[-1].is_symlink(), "缺少可信任务记录")
    require(states[0].name == "000001.json" and not states[0].is_symlink(), "初始记录异常")
    initial, state = load(states[0]), load(states[-1])
    require(
        all(initial[k] == state[k] for k in ("run", "project", "limit", "baseline", "plan", "root"))
        and states[-1].stem == f"{len(states):06}",
        "任务身份或序号改变",
    )
    require(state["sequence"] == len(states) and state["root"] == str(folder), "任务序列或目录改变")
    return state


def submit(bundle, folder, limit=2, saturation=0.35, *, captions=None, grade=None, sequence=None):
    require(folder.absolute() == folder.resolve(), "任务路径不得包含链接")
    folder = folder.absolute()
    require(type(limit) is int and 0 <= limit <= 10, "重试上限须为 0–10")
    hashes, tm = admit(bundle)
    baseline = digest([bundle, hashes])

    def make_plan(run):
        if sequence is not None:
            from .sequence import compose

            require(grade is None and captions is None and saturation == 0.35, "联合计划冲突")
            return compose(bundle, tm, run, baseline, sequence)
        if grade is not None:
            from davinci_ai_cut.color_grade import plan_grades

            require(captions is None and saturation == 0.35, "单项验证模式冲突")
            return plan_grades(bundle, tm, run, baseline, grade)
        if captions is None:
            return build(run, baseline, tm, saturation)
        from davinci_ai_cut.subtitle_style import design

        require(saturation == 0.35, "字幕任务与 16-A 试色不能混用")
        return design(bundle, tm, run, baseline, captions)

    if folder.exists():
        old = current(folder)
        require(
            old["baseline"] == baseline
            and old["limit"] == limit
            and old["plan"] == digest(make_plan(old["run"])),
            "请求冲突，禁止复用历史目录",
        )
        require(digest(load(folder / "edit-plan.json")) == old["plan"], "计划被替换")
        return old
    run = secrets.token_hex(16)
    plan = make_plan(run)
    folder.mkdir(mode=0o700, parents=True)
    private(folder)
    publish(folder / "inputs.json", bundle)
    publish(folder / "fingerprints.json", hashes)
    publish(folder / "edit-plan.json", plan)
    state = {
        "sequence": 0,
        "run": run,
        "baseline": baseline,
        "root": str(folder),
        "project": "DAC_" + run,
        "plan": digest(plan),
        "phase": "bind",
        "status": "ready",
        "attempt": 0,
        "limit": limit,
        "receipts": {},
        "artifacts": {},
        "interventions": [],
    }
    save(folder, state, "accepted")
    return state
