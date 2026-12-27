"""reference.2 binds Edit Plan 2.9 to a local job, including its independent title."""

from fractions import Fraction

from davinci_ai_cut.common.srt import format_timestamp

from .baseline import digest, load, require
from .retained import SOURCE
from .store import publish_text


def binding(req):
    p = dict(schema="reference.2", requirements=digest(req), title_input=req["title"]["source"])
    if "speech" in req["content"]:
        p["caption_source"] = req["content"]["speech"]["schema"]
    if "repair_protocol" in req:
        p["repair"] = req["repair_protocol"]
    if "visual" in req:
        p["adaptation"] = req["visual"]["evidence"]
    return p


def validate_intent(intent):
    from .repair_plan import VERSION, validate

    require(("assembly" in intent) == ("repair" in intent.get("protocol", {})), "修订协议缺失")
    if "assembly" in intent:
        require(
            intent["protocol"]["repair"] == VERSION and "caption_source" in intent["protocol"],
            "修订版本不符",
        )
        validate(intent)
    art = intent.get("art", {})
    if "protocol" not in intent:
        require("locked_title" not in art, "旧计划不接受锁定标题")
        require("transfer" not in intent, "旧计划不接受当期适配参数")
        return False
    from re import fullmatch

    p = intent["protocol"]
    require(
        set(p) - {"caption_source", "adaptation", "repair"}
        == {"schema", "requirements", "title_input"}
        and ("caption_source" not in p or p["caption_source"] == SOURCE)
        and ("adaptation" in p) == ("transfer" in intent)
        and (
            "adaptation" not in p
            or ("caption_source" in p and fullmatch("[a-f0-9]{64}", p["adaptation"]))
        )
        and p["schema"] == "reference.2"
        and fullmatch("[a-f0-9]{64}", p["requirements"])
        and "profile_sha256" in art,
        "联合计划的参考协议无效",
    )
    source = p["title_input"]
    if source == {"mode": "auto"}:
        require("locked_title" not in art, "自动模式不得注入独立标题")
    else:
        require(
            set(source) == {"mode", "role", "identity"}
            and source["mode"] == "user"
            and source["role"] == "title"
            and art.get("locked_title", {}).get("sha256") == source["identity"]["sha256"],
            "指定标题来源不符",
        )
    return True


def matches(req, plan):
    if "source" not in req["title"]:
        return plan["schema_version"] == "2.8"
    if plan["schema_version"] != "2.9":
        return False
    intent = plan["intent"]
    art = intent["art"]
    expected = req["title"]["expected"]
    return (
        intent.get("protocol") == binding(req)
        and intent.get("transfer") == req.get("visual", {}).get("controls")
        and art["profile_sha256"] == req["profile"]["sha256"]
        and art.get("locked_title", {}).get("text") == expected
        and art.get("locked_title", {}).get("sha256")
        == req["title"]["source"].get("identity", {}).get("sha256")
        and not req["title"]["conflicts"]
    )


def verify_job(root, bundle, hashes, tm, plan):
    """Rebuild from admitted inputs even on a resume, rollback or a degraded cut."""
    from .intake import reference
    from .quality import build_requirements
    from .worker import status

    config = load(root / "job.json")
    require(config["direction_schema"] == "reference.2", "联合计划未绑定新任务")
    origin = load(root / "event-000001.json")
    require(
        origin["config"] == digest(config)
        and origin["root"] == str(root)
        and load(root / "admitted.json") == dict(bundle=bundle, hashes=hashes)
        and all(config["snapshot"][k] == hashes[k] for k in ("video", "script")),
        "任务输入与原始准入不符",
    )
    from .adaptation import prepare

    profile = reference(config)
    req = build_requirements(status(root)["job"], config, bundle, hashes, tm, profile)
    req = prepare(root, req, config, bundle, tm, profile)
    require(
        req == load(root / "requirements.json") and matches(req, plan),
        "任务、标题或应有清单与计划不符",
    )


def expected_cues(req, plan):
    if plan["schema_version"] != "2.9":
        return req["content"]["cues"]
    from davinci_ai_cut.subtitle_style.local import pages

    from .repair_plan import reflow

    return reflow(
        req["content"],
        pages(req["content"], plan["style"])[0],
        plan["intent"].get("assembly", {}).get("reflow", []),
    )


def sample_script(cut, plan, original, *, create=False):
    """Sample expected pages, not the generated objects. Keep page IDs even after splits."""
    if plan["schema_version"] != "2.9":
        return original
    req = load(cut.parent / "requirements.json")
    require(matches(req, plan), "抽检计划未绑定本次应有清单")
    path = cut / "expected-pages.srt"
    blocks = []
    for cue in expected_cues(req, plan):
        start = format_timestamp(Fraction(cue["start_ms"], 1000))
        end = format_timestamp(Fraction(cue["end_ms"], 1000))
        blocks.append(f"{cue['index']}\n{start} --> {end}\n{cue['display_text']}\n")
    text = "\n".join(blocks)
    require(text and not path.is_symlink(), "抽检页为空或路径异常")
    if create and not path.exists():
        publish_text(path, text)
    require(path.read_bytes() == text.encode(), "抽检字幕与原文分页不一致")
    return str(path)


def readback_matches(operations, rows, receipt):
    """Lua returns actual Text+ strings with byte lengths, independent of punctuation."""
    captions = "".join(
        f"{op['cue']}.{i}:{len(layer['text'].encode())}:{layer['text']}"
        for op in operations
        for i, layer in enumerate(op["layers"], 1)
    )
    title = "".join(f"{len(line['text'].encode())}:{line['text']}" for line in rows)
    return receipt.get("pageText") == captions and receipt.get("themeText", "") == title
