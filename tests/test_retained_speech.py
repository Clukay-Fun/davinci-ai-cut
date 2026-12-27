"""Speech-first control tests using the real V1 alignment, with no media or model calls."""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path

import pytest

from davinci_ai_cut.edit_orchestrator import intake, protocol, quality, store
from davinci_ai_cut.edit_orchestrator.baseline import fingerprints
from davinci_ai_cut.edit_orchestrator.coverage import assess_content, build_content
from davinci_ai_cut.edit_orchestrator.retained import SOURCE
from davinci_ai_cut.subtitle_align import align_script
from davinci_ai_cut.subtitle_style.local import design, pages
from test_caption_title_protocol import _compile, _options
from test_local_captions import STYLE
from test_reference_direction import profile as profile
from test_subtitle_align import _inputs


def source(script, spoken, *, windows=None, **kw):
    tr, tm = _inputs(spoken, **kw)
    tr["text"] = "".join(spoken)
    tm.source.update(display_width=1080, display_height=1920)
    if windows is None:
        windows = [("0", str(Fraction(tr["tokens"][-1]["wav_relative_time"]) + Fraction(1, 5)))]
    tr["speech_regions"] = [
        dict(method="rms_20ms", coordinate_base="wav_relative", start_time=a, end_time=b)
        for a, b in windows
    ]
    srt, alignment = align_script(script, tr, tm)
    return tr, tm, srt, alignment


def compile_speech(tmp_path, script, spoken, **kw):
    tr, tm, srt, alignment = source(script, spoken, **kw)
    content = build_content(script, alignment, tr, tm, local=True, speech=True)
    bundle = {k: str(tmp_path / k) for k in ["script", "alignment", "transcript"]}
    Path(bundle["script"]).write_text(script)
    store.publish(Path(bundle["alignment"]), alignment)
    store.publish(Path(bundle["transcript"]), tr)
    p = design(bundle, tm, "run", "base", STYLE, speech=True)
    p["intent"] = dict(protocol=dict(caption_source=SOURCE))
    visible = "".join(layer["text"] for op in p["operations"] for layer in op["layers"])
    return content, p, visible


def assess(content, plan):
    issues = []
    m = assess_content(content, plan, issues)
    assert all(r["total"] == r["matched"] + r["unmatched"] + r["unverified"] for r in m.values())
    return m, {i["code"]: i["severity"] for i in issues}


def test_opening_interjections_retake_and_unspoken_script(tmp_path):
    words = "先说八十万元又退回七万元呢正式开始结果事情变了那这里面呢确实变了就说到这里"
    script = "正式开始。事情变了。确实变。说到这里。今天还有彩蛋。"
    c, p, text = compile_speech(tmp_path, script, words)
    assert text == words
    assert [k for o in p["operations"] for k in o["token_ids"]] == list(range(len(words)))
    m, errors = assess(c, p)
    assert m["A"]["associated"] == m["A"]["total"] == len(words)
    assert m["A"]["unpaired"] > 0 and m["A"]["unmatched"] == 0
    assert m["T"]["diagnostic_only"] and m["T"]["unmatched"] > 0
    assert "MISSING_TEXT" not in errors
    assert errors["UNVERIFIED_FACT"] == errors["UNVERIFIED_AUDIO"] == "U"
    dropped = p | dict(operations=p["operations"][1:])
    m, errors = assess(c, dropped)
    assert errors["MISSING_AUDIO_CAPTIONS"] == "H"
    assert set(m["A"]["unmatched_ids"]) == set(p["operations"][0]["token_ids"])


def test_plain_script_only_clause_is_outside_release_denominator(tmp_path):
    c, p, text = compile_speech(tmp_path, "明天晴天。\n欢迎大家来访。", "明天晴天")
    m, errors = assess(c, p)
    assert text == "明天晴天"
    assert m["T"]["matched"] < m["T"]["total"] and not errors


def test_empty_reference_alignment_still_drives_director(tmp_path, profile, monkeypatch):
    script, spoken = "朗读这一句", "山顶风景很美"
    tr, tm, srt, alignment = source(script, spoken)
    assert not srt and not alignment["cues"]
    root = tmp_path / "job"
    bundle = dict(script_origin="original", srt=None)
    for k, v in dict(
        video=b"source bytes for identity checks",
        script=script.encode(),
        transcript=tr,
        alignment=alignment,
        timeline={},
        silence={},
        fcpxml=b"x",
    ).items():
        f = tmp_path / k
        if isinstance(v, bytes):
            f.write_bytes(v)
        else:
            store.publish(f, v)
        bundle[k] = str(f)
    title = tmp_path / "title"
    title.write_text("春日出行，沿途风光！")
    store.publish(tmp_path / "bundle", bundle)
    cfg = _options(root, profile, "--inputs", tmp_path / "bundle", "--title-file", title)
    assert cfg["caption_source"] == SOURCE
    h = fingerprints(bundle)
    monkeypatch.setattr(intake, "admit", lambda b: (h, tm))
    root.mkdir(mode=0o700)
    assert intake.prepare(root, cfg) == (bundle, tm)
    req = quality.build_requirements("new", cfg, bundle, h, tm, intake.reference(cfg))
    store.publish(root / "requirements.json", req)
    plan, data = _compile(root, bundle, h, tm, cfg, monkeypatch)
    (root / "cut").mkdir(mode=0o700)
    assert protocol.matches(req, plan) and data["cues"][0]["text"] == spoken
    assert "".join(r["text"] for r in plan["headlines"][0]["lines"]) == title.read_text()
    assert (
        Path(protocol.sample_script(root / "cut", plan, None, create=True))
        .read_text()
        .endswith(spoken + "\n")
    )
    del plan["intent"]["protocol"]["caption_source"]
    assert not protocol.matches(req, plan)
    assert assess(req["content"], plan)[1]["CAPTION_SCHEMA"] == "H"


@pytest.mark.parametrize(
    ("reference", "spoken", "conflict"),
    [
        ("借款九万元", "借款八万元", "SPEECH_AMOUNT_CONFLICT"),
        ("甲向乙转账", "乙向甲转账", "SPEECH_RELATION_CONFLICT"),
        ("甲可以付款", "甲不可以付款", "SPEECH_NEGATION_CONFLICT"),
        ("如果同意再签字", "同意再签字", "SPEECH_FACT_DIFFERENCE"),
        ("请不要汇款", "请汇款", "SPEECH_FACT_DIFFERENCE"),
        ("甲需付款", "甲需付款付款", "UNVERIFIED_FACT"),
    ],
)
def test_critical_disagreements_are_not_silently_corrected(tmp_path, reference, spoken, conflict):
    c, p, text = compile_speech(tmp_path, reference, spoken)
    assert text == spoken
    m, errors = assess(c, p)
    assert errors[conflict] == "U"
    assert m["A"]["associated"] == len(spoken)


def test_negative_synonyms_at_a_real_cut_are_separate_and_linked(tmp_path):
    words = "请不要单独汇款"
    c, p, text = compile_speech(
        tmp_path,
        "请别单独汇款",
        words,
        times=[0, 200, 380, 1200, 1370, 1580, 1760],
        cuts=((600, 1000),),
        windows=[("0", "3/5"), ("6/5", "2")],
    )
    assert text == words
    assert any(d["status"] == "same_negative" for d in c["speech"]["differences"])
    assert c["speech"]["continuations"]
    assert all(o["end"] <= 18 or o["start"] >= 24 for o in p["operations"])
    assert all(
        len({c["tokens"][i]["segment"] for i in o["token_ids"]}) == 1 for o in p["operations"]
    )
    m, errors = assess(c, p)
    assert "SPEECH_NEGATION_CONFLICT" not in errors and "SPEECH_FACT_DIFFERENCE" not in errors
    assert errors["QUALIFIER_CONTINUATION"] == "U" and m["A"]["associated"] == len(words)


def test_deleted_take_never_comes_back(tmp_path):
    c, p, text = compile_speech(
        tmp_path,
        "继续继续",
        "继续旧稿继续",
        cuts=((400, 900),),
        times=[0, 150, 450, 610, 1020, 1200],
        windows=[("0", "2/5"), ("1", "7/5")],
    )
    assert text == "继续继续"
    assert [t["id"] for t in c["tokens"]] == [0, 1, 4, 5]
    assert assess(c, p)[0]["A"]["associated"] == 4


def test_no_acoustic_tail_and_unanchored_regions_are_blockers(tmp_path):
    c, p, text = compile_speech(tmp_path, "早上好", "早上好", windows=[("2", "3")])
    assert text == "早上"
    assert {e["reason"] for e in c["speech"]["unknown"]} == {"missing_tail", "unanchored_audio"}
    m, errors = assess(c, p)
    assert m["A"]["total"] == 3 and m["A"]["unmatched_ids"] == [2]
    assert errors["UNKNOWN_SPEECH"] == "U" and errors["MISSING_AUDIO_CAPTIONS"] == "H"


def test_repeated_words_preserve_occurrences_and_readability(tmp_path):
    words = "先说东边说错了其实是西边" + "请按现场指引有序离开" * 4
    c, p, text = compile_speech(tmp_path, "其实是西边请按现场指引有序离开", words)
    assert text == words and len(p["operations"]) >= 3
    assert all(
        len({layer["y"] for layer in o["layers"]}) <= 2
        and min(layer["size"] for layer in o["layers"]) >= 0.8 * STYLE["size"]
        for o in p["operations"]
    )
    assert [k for page in pages(c, STYLE)[0] for k in page["token_ids"]] == list(range(len(words)))
    for k, value in (("token_ids", p["operations"][1]["token_ids"]), ("start", 2), ("end", 400)):
        bad = deepcopy(p)
        bad["operations"][0][k] = value
        assert assess(c, bad)[1]["CAPTION_IDENTITY"] == "H"
    bad = deepcopy(p)
    bad["operations"][0]["layers"][0]["size"] = 0.039
    assert assess(c, bad)[1]["CAPTION_IDENTITY"] == "H"


@pytest.mark.parametrize(
    "script", ["明天晴天。\n交款十万元。", "明天晴天。交款十万元。", "交款十万元。明天晴天。"]
)
def test_entirely_unspoken_fact_is_diagnostic_only(tmp_path, script):
    c, p, text = compile_speech(tmp_path, script, "明天晴天")
    m, errors = assess(c, p)
    assert text == "明天晴天" and not errors
    assert m["T"]["unmatched"] and m["F"]["reference_total"] and not m["F"]["total"]


def test_reverse_negative_paraphrase_preserves_the_spoken_form(tmp_path):
    c, p, text = compile_speech(tmp_path, "请不要单独汇款", "请别单独汇款")
    assert text == "请别单独汇款"
    m, errors = assess(c, p)
    assert "SPEECH_FACT_DIFFERENCE" not in errors
    assert m["F"]["unverified"] and "UNVERIFIED_FACT" in errors


def test_unanchored_audio_across_a_cut_is_not_hidden_by_previous_words(tmp_path):
    c, p, text = compile_speech(
        tmp_path, "来看", "来看", times=[0, 180], cuts=((400, 800),), windows=[("0", "1")]
    )
    assert text == "来看"
    assert c["speech"]["runs"][0]["timeline_end"] == "2/5"
    assert c["speech"]["unknown"] == [dict(reason="unanchored_audio", start="2/5", end="3/5")]
    assert assess(c, p)[1]["UNKNOWN_SPEECH"] == "U"


def test_unbreakable_unit_does_not_erase_neighbouring_speech(tmp_path):
    start, end = "早上好", "我们开始吧"
    token = "A" * 64
    words = start + token + end
    c, p, text = compile_speech(tmp_path, start + end, words)
    assert text == start + end
    missing = list(range(len(start), len(start) + len(token)))
    assert any(
        n.get("reason") == "no_readable_layout" and n["token_ids"] == missing for n in p["review"]
    )
    assert p["operations"][0]["end"] == c["tokens"][missing[0]]["frame"]
    m, errors = assess(c, p)
    assert m["A"]["unmatched_ids"] == missing and errors["MISSING_AUDIO_CAPTIONS"] == "H"


@pytest.mark.parametrize("seen", [True, False])
def test_keep_cannot_clear_unverified_retained_speech(tmp_path, monkeypatch, seen):
    c, p, text = compile_speech(tmp_path, "天晴了", "看天晴了")
    assert text == "看天晴了"
    monkeypatch.setattr(
        quality, "inspect_render", lambda *args: dict(visible=[1] if seen else [], calibrated=False)
    )
    req = dict(
        content=c,
        fps=c["fps"],
        schema_version="1.0",
        policy=quality.POLICY,
        job="job",
        speech_regions=[["0", "4/5"]],
    )
    q = quality.evaluate(
        req, p, dict(run="run", artifacts={}), {}, dict(verdict="keep", findings=[])
    )
    assert q["decision"] == "blocked" and q["observed"]["A"]["unverified_on_screen"] == (
        0 if seen else 4
    )
    assert q["metrics"]["A"]["associated"] == 4
    assert "UNVERIFIED_AUDIO" in {i["code"] for i in q["issues"]}
