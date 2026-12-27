"""Assemble a constrained brief, then resolve model choices to local-only assets."""

from copy import deepcopy
from pathlib import Path

from davinci_ai_cut.audio_mix.plan import spec
from davinci_ai_cut.color_grade.grade import NEUTRAL, analyze
from davinci_ai_cut.color_grade.grade import SCHEMA as COLOR
from davinci_ai_cut.motion_effects.plan import SCHEMA as MOTION
from davinci_ai_cut.portrait_enhance.plan import SCHEMA as PORTRAIT
from davinci_ai_cut.smart_reframe.moves import SCHEMA as MOVES
from davinci_ai_cut.subtitle_style.captions import STYLE, design
from davinci_ai_cut.visual_insert.assets import catalog
from davinci_ai_cut.visual_insert.cards import SCHEMA as CARDS
from davinci_ai_cut.visual_insert.cards import quote

from .baseline import load, require, verified_bytes
from .intake import reference
from .model import Sample, ask, fields, many, number, string
from .plan import _check, segments

STYLE_REQUEST = deepcopy(STYLE)
STYLE_REQUEST["properties"].pop("revision")
# On 1080-wide portrait exports the em advance is roughly 0.56 * size * width.
# Reserve a legibility budget for a full line. Layout can shrink an individual long row.
STYLE_REQUEST["properties"]["size"]["minimum"] = 0.086
AUDIO_ID = string(r"[A-Za-z0-9_-]{1,50}")
GAIN = number(-38, -6)
DIRECT = fields(
    purpose=string(),
    omissions=string(),
    style=STYLE_REQUEST,
    moves=MOVES,
    grades=many(COLOR["properties"]["grades"]["items"], 256),
    portrait=PORTRAIT,
    cards=CARDS,
    motion=MOTION,
    music=many(
        fields(
            id=AUDIO_ID,
            gain_db=GAIN,
            fade_frames=number(2, 300, "integer"),
            duck_db=number(3, 15),
            reason=string(),
        ),
        1,
    ),
    effects=many(
        fields(
            id=AUDIO_ID,
            gain_db=GAIN,
            cue=number(1, 9999, "integer"),
            frames=number(3, 180, "integer"),
            reason=string(),
        ),
        32,
    ),
)
REFERENCE_DIRECT = fields(
    **{k: v for k, v in DIRECT["properties"].items() if k != "style"},
    style=fields(**{k: STYLE_REQUEST["properties"][k] for k in ("focus", "reason")}),
)
BRIEF = """把 style_profile 和已确定的 visual_design 落实到当期时间线，不另创视觉风格。
只使用本期事实、文案、人物和授权素材。不得移植参考片标题、事例、署名、标识、网页、
片尾口号或音乐。不能仿照参考片的剪口改动本期口播或时基。
按 source_frames 对应原片抽帧。cues 以剪后毫秒计，保留段编号从 0 开始。
style 只填写适配理由 reason 与 focus。字体、字号、配色、位置、轮廓和逐字规则由本机按样片确定。
仅 semantic 或 last_word 模式可有 focus，每句一个完整原词且不跨行，zoom=1。
active_word 由本机按真实时间自动追踪，focus 必须为空。争议句一律静态无强调。
若 style_profile 存在 registered，moves、grades 和 portrait 必须为空，本机按同源配准值写入。
grades 仅给有测量依据的段落，斜率、偏移、幂按 RGB 顺序。没有可靠差异不调色。
framing.movement 不是 dynamic 时 moves 为空。first、last 为同一保留段内含首尾的字幕编号。
构图动作之间不重叠，ramp 为单边帧数。无可靠证据时 portrait、motion 必须为空。
portrait 可选 light、tone、soften，soften 最多 0.28。同种效果不得重叠。
card_finish=none 时 cards 为空。未提供本期授权图必须省略图片，不拿文字卡替代。
有全片标题时仅允许 type 轻量 compare，须为有信息增量的跨句对比，first=last=当前句编号，
lines 两行依次引用同一保留段内前句与当句的简短原词，含完整金额单位和来源句号，
只在可读完时出现。不加 underline。无全片主题时可选 title、note、compare、image。
仅 image 可有 asset 且需至少 5 秒，其余用空字符串。颜色用 #RRGGBB，文字遵循样片。
动效只用参考中有依据的类型，dip 目标为左段号且 strength 不超过 0.42，outro 目标为最后一句编号
且不超过 0.55。音乐和音效只可选下发的本期已授权声音 ID。无音乐则两项都为空。
无法适配的元素在 omissions 说明具体缺口，理由须简短单行。"""


def brief_for(data):
    if "current_visual" not in data:
        return BRIEF
    return BRIEF + (
        "\n本任务已在本机逐帧完成当期视觉适配，优先遵守以下约束。"
        "moves、grades 和 portrait 三项一律返回空数组，实际参数由本机绑定。"
        "按 current_visual 中的投影和限制安排其他图层，不添加替代人像或推拉效果。"
    )


def reference_style(answers, spec, art, cues):
    """Only caption emphasis can be selected per cue. All other style comes from the profile."""
    text = spec["parameters"]["subtitles"]
    focus = answers["focus"]
    emphasis = text["emphasis"]
    eligible = {cue["id"]: cue for cue in cues if not cue["review"]}
    for word in focus:
        cue = eligible.get(word["cue"])
        require(
            cue and word["zoom"] == 1 and emphasis in ("semantic", "last_word"),
            "强调词与样片或当期证据不符",
        )
        if emphasis == "last_word":
            require(cue["text"].endswith(word["word"]), "样片只强调末词")
    bounds = STYLE_REQUEST["properties"]

    def fit(name, value):
        return round(max(bounds[name]["minimum"], min(value, bounds[name]["maximum"])), 6)

    progressive = text["reveal"] == "progressive"
    style = dict(
        **answers,
        **art["subtitle"],
        accent=text["accent"],
        size=fit("size", text["glyph_height"] / 0.30),
        y=fit("y", text["center_y"]),
        plate=0,
        stroke=0.027 if text["outline"] == "dark" else 0.005,
        shadow=int(text["shadow"]),
        animated=list(eligible) if progressive else [],
    )
    if printing := spec.get("typography"):
        settings = printing["subtitle"]
        style.update(
            size=settings["size"],
            spacing=settings["spacing"],
            stroke=settings["stroke"],
            shadow=settings["shadow"],
        )
    if emphasis == "active_word" and progressive:
        if spec.get("cue_fit"):
            style["cue_fit"] = spec["cue_fit"]
        style["tracking"] = "active_word"
    return style


def spread(values, n):
    values = sorted(set(values))
    if len(values) <= n:
        return values
    return [values[round(i * (len(values) - 1) / max(1, n - 1))] for i in range(n)]


def safe_box(tm):
    from davinci_ai_cut.video_review.captions import safe_area

    return list(safe_area(tm.source["display_width"], tm.source["display_height"]))


def check_lower_margin(operations, tm):
    # Fusion coordinates grow upward. Budget half the glyph plus a shadow margin.
    # Vision on the actual export remains authoritative for measured safe-area warnings.
    aspect = tm.source["display_width"] / tm.source["display_height"]
    bottom = 1 - safe_box(tm)[3]
    for cue in operations:
        for layer in cue["layers"]:
            lower = layer["y"] - 0.4 * layer["size"] * aspect * layer["zoom"]
            require(
                lower >= bottom + 0.006, f"字幕 {cue['cue']} 预计越过下安全线，请提高 y 或缩小强调"
            )


def material(bundle, tm, config, hashes):
    shots = analyze(bundle, tm)
    samples = spread(
        [
            s["samples"][len(s["samples"]) // 2]["source_frame"]
            for s in shots
            if s["end"] - s["start"] >= 5
        ]
        + [
            f["source_frame"]
            for s in shots
            if s["end"] - s["start"] > tm.fps
            for f in s["samples"][1:-1]
        ],
        9,
    )
    require(samples and len(samples) * 10 < segments(tm)[-1][1], "素材过短，拒绝密集发送")
    report = load(Path(bundle["alignment"]), identity=hashes["alignment"])
    script = verified_bytes(Path(bundle["script"]), hashes["script"]).decode("utf-8-sig")
    transcript = load(Path(bundle["transcript"]), identity=hashes["transcript"])
    profile = reference(config)
    cues = report["cues"]
    extra = {}
    if config.get("direction_schema") == "reference.2":
        from davinci_ai_cut.subtitle_style.local import pages

        from .coverage import build_content
        from .intake import title_lock

        content = build_content(
            script,
            report,
            transcript,
            tm,
            srt=Path(bundle["script"]).suffix.lower() == ".srt",
            local=True,
            speech="caption_source" in config,
        )
        if "speech" in content:
            transcript = {"text": "".join(t["text"] for t in content["tokens"])}
            extra.update(
                caption_source=config["caption_source"],
                copy_role="校对参考。只按保留口播候选排版，不能补入未说出的文案。",
            )
        layout = reference_style(dict(focus=[]), profile, dict(subtitle={}), [])
        cues, _ = pages(content, layout)
        require(cues, "无可安全排版的字幕页，请检查应有清单")
        if lock := title_lock(config):
            extra["locked_title"] = lock
    else:
        disputed = {d["line"] for d in report["differences"]}
        cues = [c | dict(review=c["line"] in disputed) for c in cues]
    return dict(
        **extra,
        script_origin=bundle["script_origin"],
        copy=script,
        transcript=transcript["text"],
        fps=str(tm.fps),
        segments=segments(tm),
        safe_box=safe_box(tm),
        source_frames=samples,
        measurements=[
            dict(segment=s["segment"], mid=s["samples"][len(s["samples"]) // 2]) for s in shots
        ],
        cues=[
            dict(
                id=c["index"],
                segment=c["segment_index"],
                text=c["display_text"],
                heard=c["heard"],
                start_ms=c["start_ms"],
                end_ms=c["end_ms"],
                review=c["review"],
            )
            for c in cues
        ],
        images=list(catalog(config["images"])),
        sounds={k: v["role"] for k, v in config["audio"].items() if v.get("approved") is True},
        preferences=config["preferences"],
        style_profile=profile,
        profile_sha256=config["style_profile"]["identity"]["sha256"],
    )


def translate(answer, bundle, tm, config, art, data, *, root=None):
    _check(answer, REFERENCE_DIRECT)
    profile = data["style_profile"]
    require(art["profile_sha256"] == data["profile_sha256"], "样片适配身份不符")
    require(
        profile["parameters"]["framing"]["movement"] == "dynamic" or not answer["moves"],
        "样片未核实动态构图，禁止自行推近",
    )
    require(art["card_finish"] != "none" or not answer["cards"], "样片没有可用图卡位置")
    style = reference_style(answer["style"], profile, art, data["cues"])
    answer = answer | dict(style=style)
    _check(answer, DIRECT)
    intent = {k: answer[k] for k in ("style", "moves", "cards", "portrait", "motion")}
    intent["art"] = art
    intent["images"] = config["images"]
    grades = [g for g in answer["grades"] if any(g[k] != v for k, v in NEUTRAL.items())]
    intent["grades"] = grades
    make = design
    if config.get("direction_schema") == "reference.2":
        from functools import partial

        from davinci_ai_cut.subtitle_style.local import design as local_design

        make = partial(local_design, speech="caption_source" in config)

        from .intake import title_lock
        from .protocol import binding

        require(
            art.get("locked_title") == data.get("locked_title") == title_lock(config),
            "标题来源不符",
        )
        req = load(root / "requirements.json")
        intent["protocol"] = binding(req)
        if "visual" in req:
            require(
                not any(answer[k] for k in ("grades", "portrait", "moves")),
                "当期实测视觉参数不能重复指定",
            )
            intent["transfer"] = req["visual"]["controls"]
    ops = make(bundle, tm, "check", "check", answer["style"])["operations"]
    if "repair" in intent.get("protocol", {}):
        from .repair_plan import index

        intent["assembly"] = index(ops, intent)
    degraded = list(intent.get("transfer", {}).get("skipped", []))
    if profile.get("registered"):
        from davinci_ai_cut.reference_style.calibration import bind

        intent["portrait"] = list(intent["portrait"])
        degraded.extend(bind(intent, profile, tm, ops))
    check_lower_margin(ops, tm)
    cues = {c["cue"]: c for c in ops}
    for highlight in intent["style"]["focus"]:
        require(
            quote(cues, dict(cue=highlight["cue"], text=highlight["word"])),
            "强调词分割金额、否定或引用了待核句",
        )
    if answer["music"]:
        layer = dict(
            mode="licensed",
            music=answer["music"][0],
            effects=answer["effects"],
            library=config["audio"],
        )
        try:
            from davinci_ai_cut.audio_mix.plan import RATE, level
            from davinci_ai_cut.audio_mix.stage import source

            for row in spec(layer, ops, tm)["layers"]:
                n = round((row["end"] - row["start"]) * RATE / tm.fps)
                require(level(source(row, layer, n * 2)) > -70, "缺少可用声音")
            intent["sound"] = layer
        except (ValueError, OSError) as e:
            degraded.append(dict(module=15, reason=str(e)))
    else:
        require(not answer["effects"], "没有授权配乐的音效请求")
        degraded.append(
            dict(
                module=15, reason="no_selected_music" if config["audio"] else "no_authorized_music"
            )
        )
    return dict(intent=intent, degraded=degraded)


def source_sample(folder, bundle, tm, data):
    return Sample(
        Path(bundle["video"]),
        data["source_frames"],
        load(folder / "admitted.json")["hashes"]["video"],
        tm.source["video_stream_index"],
    )


def direct(folder, bundle, tm, config):
    admitted = load(folder / "admitted.json")
    require(admitted["bundle"] == bundle, "导演输入与准入不符")
    from .adaptation import briefing

    data = briefing(folder, material(bundle, tm, config, admitted["hashes"]))
    sample = source_sample(folder, bundle, tm, data)
    from .visual import direct_art

    art, design_attempt = direct_art(
        folder,
        data,
        sample,
        config.get("require_title", False),
        tm,
        config["direction_schema"],
    )
    data = dict(data, visual_design=art)
    error = ""
    for attempt in range(3):
        try:
            answer = ask(
                folder / f"director-{attempt}.json",
                "ai-director",
                brief_for(data),
                data | dict(validation_error=error),
                REFERENCE_DIRECT,
                [sample],
            )
            result = translate(answer, bundle, tm, config, art, data, root=folder)
            from .sequence import compose

            compose(bundle, tm, "validation", "validation", result["intent"])
            return result | dict(attempt=attempt, design_attempt=design_attempt)
        except (ValueError, KeyError, TypeError) as e:
            if attempt == 2:
                raise
            # Only pass fixed validation messages, never paths or CLI diagnostics.
            error = str(e) if "/" not in str(e) and len(str(e)) < 80 else "请严格校对字段和证据"
