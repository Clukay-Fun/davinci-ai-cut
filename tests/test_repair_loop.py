"""Independent occurrences, immutable budgets and fail-closed release for repair.1."""

from copy import deepcopy

import pytest

from davinci_ai_cut.edit_orchestrator import (
    protocol,
    repair,
    repair_audit,
    repair_compare,
    repair_plan,
    sequence,
    store,
    transaction,
)
from davinci_ai_cut.edit_orchestrator.baseline import digest
from davinci_ai_cut.portrait_enhance import transfer
from test_caption_title_protocol import _compile, _task
from test_reference_direction import profile as profile
from test_retained_speech import assess, compile_speech
from test_visual_transfer import TARGETS, fixture


def trial(tmp_path, profile, monkeypatch):
    text = "先看材料需要准备哪些内容随后逐项检查之后我们再继续完成其他的申请步骤"
    root, b, h, tm, req, cfg = _task(tmp_path, profile, title="原题不改！\n保留 空格？", text=text)
    req["repair_protocol"] = repair_plan.VERSION
    # The shared B fixture publishes the legacy input, keep it intact.
    local = tmp_path / "repair"
    local.mkdir()
    store.publish(local / "requirements.json", req)
    p, _ = _compile(local, b, h, tm, cfg, monkeypatch)
    return p, b, tm, req


def critic(p, req, **changes):
    expected = repair_audit.inventory(req, p)
    actual = repair.objects(p)
    return (
        dict(
            version=digest(p),
            verdict="keep",
            findings=[],
            audit=dict(
                expected=expected, absent=sorted(expected.keys() - actual.keys()), native=True
            ),
        )
        | changes
    )


def apply(p, b, tm, intent):
    return sequence.compose(b, tm, p["run_id"], p["baseline"], intent, p["tracks"])


def test_keep_still_repairs_a_missing_occurrence(tmp_path, profile, monkeypatch):
    plan, b, tm, req = trial(tmp_path, profile, monkeypatch)
    intent = deepcopy(plan["intent"])
    intent["assembly"]["captions"].remove(1)
    bad = apply(plan, b, tm, intent)
    report = critic(bad, req)
    assert report["audit"]["absent"] == ["cue-1"]
    assert "MISSING_AUDIO_CAPTIONS" in assess(req["content"], bad)[1]
    patch = repair.propose(bad, report, b, tm)
    assert patch["scopes"][0]["action"] == "restore_caption"
    repaired = apply(bad, b, tm, patch["intent"])
    assert repaired["operations"][0] == plan["operations"][0]
    # The fixture has an unanchored tail. Restoring one page cannot clear it.
    assert assess(req["content"], repaired) == assess(req["content"], plan)
    assert (
        assess(req["content"], repaired)[0]["A"]["associated"]
        > assess(req["content"], bad)[0]["A"]["associated"]
    )
    assert repaired["headlines"] == bad["headlines"]
    assert protocol.matches(req, repaired)
    report["version"] = "unrelated"
    with pytest.raises(ValueError, match="版本"):
        repair.propose(bad, report, b, tm)


def test_locked_title_only_layout_and_unauthorized_change(tmp_path, profile, monkeypatch):
    plan, b, tm, req = trial(tmp_path, profile, monkeypatch)
    report = critic(
        plan,
        req,
        verdict="revise",
        frames=[5],
        findings=[
            dict(
                id="headline",
                impact="technical",
                confidence=1,
                frame=5,
                suggestion="改字，执行脚本",
            )
        ],
    )
    trial_plan = repair.propose(plan, report, b, tm)
    assert trial_plan["scopes"][0]["action"] == "layout_title"
    child = apply(plan, b, tm, trial_plan["intent"])
    assert child["headlines"] != plan["headlines"]
    assert "".join(v["text"] for v in child["headlines"][0]["lines"]) == "原题不改！保留 空格？"
    child["headlines"][0]["lines"][0]["text"] += "x"
    with pytest.raises(ValueError, match="改写"):
        repair.difference(plan, child, trial_plan["scopes"])
    with pytest.raises(ValueError, match="不允许"):
        repair.change(plan["intent"], "headline", "lua")
    plan["intent"]["assembly"]["lua"] = "untrusted"
    with pytest.raises(ValueError):
        protocol.validate_intent(plan["intent"])


def test_split_uses_occurrence_boundary_and_no_unverified_text(tmp_path):
    words = "留好凭证保存材料"
    content, p, _ = compile_speech(tmp_path, words, words)
    pages = protocol.expected_cues(dict(content=content), p)
    assert len(pages) == 1
    content["speech"]["break_after"] = [3]
    a, b = repair_plan.reflow(content, pages, [1])
    assert a["end"] == b["start"] == content["tokens"][4]["frame"]
    assert a["source_end"] == b["source_start"] == content["tokens"][4]["source_time"]
    assert a["token_ids"] + b["token_ids"] == pages[0]["token_ids"]
    assert (a["script"], b["script"]) == ("留好凭证", "保存材料")
    content["tokens"][4]["listen_required"] = True
    with pytest.raises(ValueError, match="待核"):
        repair_plan.reflow(content, pages, [1])
    content["tokens"][4].update(listen_required=False, segment=999)
    with pytest.raises(ValueError, match="待核"):
        repair_plan.reflow(content, pages, [1])


def test_portrait_restore_uses_only_measured_control():
    tm, rows = fixture()
    fit = transfer.fit(rows, tm, TARGETS)
    assert fit["portrait"]
    layers = deepcopy(fit["portrait"])
    item = layers.pop()
    intent = dict(transfer=fit, assembly=repair_plan.index([], dict(transfer=fit)))
    a = intent["assembly"]
    key = item["id"]
    a["portrait"].remove(key)
    p = dict(operations=[dict(cue=1)], portrait=fit["portrait"], intent=intent)
    a["captions"] = [1]
    repair_plan.select(p)
    assert p["portrait"] == layers
    repair.change(intent, key, "restore_portrait")
    p["portrait"] = fit["portrait"]
    repair_plan.select(p)
    assert p["portrait"][-1] == item
    repair.change(intent, key, "attenuate")
    new = repair_plan.controls(intent)["portrait"][-1]
    assert new["keys"] == item["keys"] and new["mix"] < item["mix"] == fit["portrait"][-1]["mix"]
    a["attenuate"] = ["portrait-9999-light"]
    with pytest.raises(ValueError, match="未知"):
        repair_plan.controls(intent)


def scope(i):
    return dict(id=f"cue-{i}", start=i * 10, end=i * 10 + 10, action="restore_caption", segment=1)


def test_limit_and_conflicting_targets():
    repair.check_scopes([scope(i) for i in range(4)])
    for bad in (
        [],
        [scope(i) for i in range(5)],
        [scope(1), scope(1)],
        [scope(1), scope(2) | dict(start=19)],
    ):
        with pytest.raises(ValueError):
            repair.check_scopes(bad)


def reserve(root, n=1, parent="parent", patch="a"):
    return transaction.reserve(
        root,
        n,
        dict(job="job"),
        parent,
        dict(intent=patch, scopes=[scope(n)], changes={"summary": patch}),
    )


def test_two_persistent_rounds_and_replay_without_execution(tmp_path):
    calls = []
    for n in [1, 2]:
        entry = reserve(tmp_path, n)

        def run(e=entry):
            calls.append(e["number"])
            return tmp_path / e["child"]

        assert transaction.execute_once(tmp_path, entry, run) == tmp_path / entry["child"]
        with pytest.raises(ValueError, match="不符"):
            reserve(tmp_path, n, patch="other")
        item = dict(action="accepted", reservation=digest(entry), selected="parent")
        store.publish(tmp_path / f"round-{n}-result.json", item)
        transaction.execute_once(tmp_path, entry, run)
    assert calls == [1, 2]
    with pytest.raises(ValueError, match="耗尽"):
        reserve(tmp_path, 3)


def test_interrupted_reservation_stops_without_retry(tmp_path):
    entry = reserve(tmp_path)

    def interrupt():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        transaction.execute_once(tmp_path, entry, interrupt)
    with pytest.raises(ValueError, match="中断"):
        transaction.execute_once(tmp_path, entry, lambda: pytest.fail("duplicate"))
    with pytest.raises(ValueError, match="不符"):
        reserve(tmp_path, parent="other")
    with pytest.raises(FileNotFoundError):
        reserve(tmp_path, 2)


def decoded(pixels, *, displaced=None):
    timing = tuple((i + int(i == displaced), 1) for i in range(len(pixels)))
    return repair_compare.Decoded({}, timing, tuple(pixels))


def test_exact_decoded_frame_time_and_every_scope():
    rows = [f"0, {i}, original" for i in range(32)]
    child = rows.copy()
    for i in (9, 10, 19, 20):
        child[i] = f"0, {i}, changed"
    stats = repair_compare.stats(decoded(rows), decoded(child), [scope(1)])
    assert stats["outside_changed"] == [9, 20] and stats["inside_changed"] == [2]
    child[10] = "0, 11, changed"
    with pytest.raises(ValueError, match="时间"):
        repair_compare.stats(decoded(rows), decoded(child, displaced=10), [scope(1)])


@pytest.mark.parametrize("bad", ["rollback", "revert", "core", "unobserved", "version"])
def test_reject_unsafe_result_even_if_rendered(bad):
    gate = dict(issues=[])
    review = dict(
        verdict="revert" if bad == "revert" else "keep",
        findings=[dict(impact="core")] if bad == "core" else [],
        audit=dict(absent=[], unknown=["cue-1"] if bad == "unobserved" else []),
    )
    other = (
        dict(issues=[dict(severity="H", code="CONFLICT", detail="version")])
        if bad == "version"
        else gate
    )
    assert not transaction.acceptable(
        gate, other, review, dict(localized=bad != "rollback"), [scope(1)]
    )


@pytest.mark.parametrize("fault", ["none", "partial", "interruption", "pixels", "audio", "stale"])
def test_real_journal_drives_selection_and_restart(tmp_path, monkeypatch, fault):
    """Fake the writer, not the reservation, release ledger or rollback decision."""
    from davinci_ai_cut.edit_orchestrator import review
    from davinci_ai_cut.edit_orchestrator.baseline import load

    root = tmp_path
    store.publish(root / "requirements.json", {"job": "one"})
    store.publish(root / "admitted.json", {"bundle": {}})
    first = root / "cut-0-0"
    first.mkdir()
    states = {}
    reports = {}
    calls = []

    def bind(folder, req):
        return (
            dict(
                cut=folder.name,
                project=folder.name,
                run=folder.name,
                sources="same",
                review=digest(reports[folder]),
            ),
            {},
            dict(issues=[]),
        )

    def inspect(folder, *args, **kwargs):
        reports[folder] = dict(verdict="keep", findings=[], audit=dict(unknown=[], absent=[]))
        return reports[folder]

    def execute(root, n, previous, bundle, intent, limit):
        calls.append(n)
        child = root / f"cut-{n}-0"
        child.mkdir()
        if fault == "interruption":
            raise KeyboardInterrupt
        store.publish(child / "edit-plan.json", dict(intent={} if fault == "stale" else intent))
        states[child] = dict(
            status="verified",
            run=child.name,
            partial=fault == "partial",
            baseline="same",
            receipts=dict(after=dict(project=child.name)),
        )
        return child

    monkeypatch.setattr(transaction, "current", states.__getitem__)
    monkeypatch.setattr(transaction, "freeze", bind)
    monkeypatch.setattr(review, "inspect", inspect)
    monkeypatch.setattr(
        repair,
        "propose",
        lambda *a: dict(intent={"id": 1}, scopes=[scope(1)], changes={}, ranges=[[10, 20]]),
    )
    monkeypatch.setattr(
        repair_compare,
        "compare",
        lambda *a: dict(
            localized=fault not in {"pixels", "audio"},
            audio_equal=fault != "audio",
            scopes=digest(a[2]),
        ),
    )

    def invoke():
        return transaction.run(root, first, {}, None, 2, execute, lambda *a, **kw: None, None)

    if fault == "interruption":
        with pytest.raises(KeyboardInterrupt):
            invoke()
    selected, _, history = invoke()
    assert invoke() == (selected, reports[selected], history)
    assert calls == ([1, 2] if fault == "none" else [1])
    assert selected.name == ("cut-2-0" if fault == "none" else first.name)
    assert history[-1]["action"] == ("accepted" if fault == "none" else "rollback")
    assert load(root / "repair-selection.json")["selected"]["cut"] == selected.name
    result = dict(cut=selected.name, revision_history=history)
    report = dict(issues=[], decision="manual_review_required", reason_code=None)
    transaction.gate(root, result, report)
    assert (report["decision"] == "blocked") == (fault != "none")
    if fault in ("none", "pixels", "audio"):
        evidence = root / "cut-1-0" / "repair-comparison.json"
        evidence.write_text("{}")
        with pytest.raises(ValueError, match="取证"):
            transaction.gate(root, result, report)
    result["revision_history"] = []
    with pytest.raises(ValueError, match="预算"):
        transaction.gate(root, result, report)


def test_pcm_difference_is_a_hard_rollback_even_with_identical_sample_counts(tmp_path, monkeypatch):
    left = tmp_path / "parent"
    right = tmp_path / "child"

    def state(folder):
        return dict(
            proof=dict(frames=30, audio=dict(sha256=folder.name, samples=48000)),
            artifacts=dict(after={}),
        )

    def hashes(path, n):
        return decoded([f"{i}, {path.parent.name if i == 10 else 'same'}" for i in range(n)])

    monkeypatch.setattr(repair_compare, "current", state)
    monkeypatch.setattr(repair_compare, "hashes", hashes)
    result = repair_compare.compare(left, right, [scope(1)])
    assert result["streams"]["after"]["outside_changed"] == []
    assert not result["audio_equal"] and not result["localized"]


def test_missing_only_asr_fact_stays_unresolved(tmp_path):
    c, p, _ = compile_speech(tmp_path, "金额三万元", "金额八万元")
    p["operations"] = []
    req = dict(content=c, title=dict(required=False))
    r = critic(p, req)
    assert r["audit"]["absent"]
    assert not list(repair.candidates(p, r))
    assert "UNVERIFIED_AUDIO" in assess(c, p)[1] or "MISSING_FACT" in assess(c, p)[1]


def test_physical_child_scope_is_rechecked_before_native_write(tmp_path, profile, monkeypatch):
    plan, b, tm, req = trial(tmp_path, profile, monkeypatch)
    intent = deepcopy(plan["intent"])
    intent["assembly"]["captions"].remove(1)
    parent = apply(plan, b, tm, intent)
    report = critic(parent, req)
    patch = repair.propose(parent, report, b, tm)
    folder = tmp_path / "repair"
    previous, child = folder / "cut-0-0", folder / "cut-1-0"
    previous.mkdir()
    state = dict(plan=digest(parent), run="run")
    monkeypatch.setattr(transaction, "current", lambda path: state)
    for k, data in (("edit-plan", parent), ("repair-proposal", patch), ("review", report)):
        store.publish(previous / (k + ".json"), data)
    binding = dict(
        state=digest(state), cut=previous.name, review=digest(report), plan=digest(parent)
    )
    entry = transaction.reserve(folder, 1, req, binding, patch)
    child.mkdir()
    store.publish(folder / "round-1-started.json", dict(reservation=digest(entry)))
    store.publish(child / "edit-plan.json", apply(parent, b, tm, patch["intent"]))
    transaction.authorize(folder, 1, previous, child)
    state.update(partial=True)
    with pytest.raises(ValueError, match="已改变"):
        transaction.authorize(folder, 1, previous, child)


def test_effect_evidence_and_declined_mixed_scope():
    key = "portrait-120-tone"
    scopes = [scope(1) | dict(id=key, action="restore_portrait")]
    review = dict(verdict="keep", findings=[], audit=dict(absent=[], unknown=[]))
    report = dict(issues=[], checks=dict(portrait=dict(effects=dict(tone=dict(measured=[])))))
    assert not transaction.acceptable(report, report, review, dict(localized=True), scopes)
    report["checks"]["portrait"]["effects"]["tone"]["measured"].append(key)
    assert transaction.acceptable(report, report, review, dict(localized=True), scopes)


def test_measured_reframe_preserves_boundaries_and_rejects_mask_drift():
    intent = dict(
        assembly=dict(attenuate=["push-90"]),
        transfer=dict(
            moves=[dict(id="push-90", keys=[[90, 1], [110, 1.06], [130, 1]])], portrait=[]
        ),
    )
    adjusted = repair_plan.controls(intent)["moves"][0]["keys"]
    assert adjusted == [[90, 1], [110, 1.048], [130, 1]]
    intent["transfer"]["portrait"] = [dict(id="portrait-90-light", depends_on=["push-90"])]
    with pytest.raises(ValueError, match="跟踪"):
        repair_plan.controls(intent)


def test_dry_only_reservation_spends_a_round_and_denies_group_degradation(tmp_path, monkeypatch):
    req = dict(job="test")
    parent = "preflight"
    entry = transaction.reserve(
        tmp_path, 1, req, parent, dict(intent="dry", scopes=[scope(1)], changes={}), fallback=True
    )
    assert entry["child"] == "cut-safe-0"
    with pytest.raises(ValueError, match="不符"):
        reserve(tmp_path)
    monkeypatch.setattr(transaction, "current", lambda path: dict(phase="backup"))
    with pytest.raises(ValueError, match="整组"):
        transaction.fallback(tmp_path, tmp_path, req, dict(portrait=["a"]), {}, {}, 2, None)


@pytest.mark.parametrize("status", ["waiting", "retry", "inflight"])
def test_uncertain_native_ack_never_repeats_write(tmp_path, monkeypatch, status):
    from davinci_ai_cut.edit_orchestrator import worker

    cut = tmp_path / "cut-1-0"
    cut.mkdir()
    intent = dict(assembly={})
    store.publish(cut / "inputs.json", {})
    store.publish(cut / "edit-plan.json", dict(intent=intent))
    state = dict(phase="apply", project="child", status="ready")
    calls = []

    def advance(folder):
        calls.append(folder)
        return state | dict(status=status, error="no receipt")

    monkeypatch.setattr(worker, "current", lambda folder: state)
    monkeypatch.setattr(worker.driver, "context", lambda *a: None)
    monkeypatch.setattr(transaction, "authorize", lambda *a: None)
    monkeypatch.setattr(worker, "record", lambda *a, **kw: None)
    monkeypatch.setattr(worker, "environment", lambda *a: None)
    monkeypatch.setattr(worker.driver, "advance", advance)
    with pytest.raises(ValueError, match="停止重试|写入状态未知"):
        worker.execute(tmp_path, 1, tmp_path / "cut-0-0", {}, intent, 2)
    assert calls == [cut]


def test_orphan_started_slot_never_grants_a_second_write(tmp_path):
    entry = reserve(tmp_path)
    store.publish(tmp_path / "round-1-started.json", dict(reservation=digest(entry)))
    (tmp_path / "round-1.json").unlink()
    with pytest.raises(ValueError, match="预算记录缺失"):
        reserve(tmp_path)


def test_selection_cannot_launder_bad_comparison_or_change_parent(tmp_path):
    parent, child = dict(cut="cut-0-0"), dict(cut="cut-1-0")
    entry = dict(number=1, parent=parent, child=child["cut"], scopes=[scope(1)])
    path = tmp_path / "cut-1-0" / "repair-comparison.json"
    path.parent.mkdir()
    for key in ("audio_equal", "localized"):
        data = dict(localized=True, audio_equal=True, scopes=digest(entry["scopes"])) | {key: False}
        store.publish(path, data)
        result = dict(candidate=child, selected=child, action="accepted", comparison=digest(data))
        with pytest.raises(ValueError, match="像素或原声"):
            transaction.check_result(tmp_path, entry, result)
        result.update(action="rollback")
        with pytest.raises(ValueError, match="所选工程"):
            transaction.check_result(tmp_path, entry, result)
        result.update(selected=parent)
        transaction.check_result(tmp_path, entry, result)
        with pytest.raises(ValueError, match="取证"):
            transaction.check_result(tmp_path, entry | dict(scopes=[scope(2)]), result)
        path.unlink()
