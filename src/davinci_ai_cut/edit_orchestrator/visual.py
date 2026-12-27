"""Bind a checked reference specification before adapting the current script."""

from davinci_ai_cut.reference_style.calibration import FACE, FONT, PRINT, TITLE_IDS, check_type

from . import locked_title
from .baseline import require
from .model import ask, fields, many, number, string
from .plan import _check, segments

BAND_HEIGHT = 0.138
HEX = string("#[A-Fa-f0-9]{6}")
ROW = fields(
    fragments=many(fields(cue=number(1, 9999, "integer"), text=string(r"[\w一-鿿]{1,16}")), 3),
    separator=string("space|bar|none|dot"),
    font=FONT,
    face=FACE,
    ink=HEX,
    size=number(0.075, 0.155),
    x=number(0.18, 0.82),
    y=number(0.79, 0.91),
)
DESIGN = fields(
    theme=string(),
    audience=string(),
    genre=string(),
    direction=string(),
    palette=fields(primary=HEX, secondary=HEX, accent=HEX),
    subtitle=fields(font=FONT, face=FACE, fill=HEX),
    title_strategy=string(),
    title=many(ROW, 2),
    hierarchy=string(),
    card_strategy=string(),
    card_finish=string("none|type|panel"),
    composition=string(),
    motion=string(),
    exclusions=string(),
    phone=string(),
)
# Older plans without a surface can still be rebuilt for readback.
WITH_SURFACE = fields(
    **DESIGN["properties"], surface=fields(color=HEX, opacity=number(0, 0.22), reason=string())
)
# The model selects source-backed words and applicable elements. Typography,
# placement and color are compiled from the verified profile, never invented.
REFERENCE_BRIEF = """只把 style_profile 的已核对参数适配到当期画面与当期原文。
不自行选择另一套风格。不复用参考片的标题、事实、标识、人物、片尾口号、网页或音乐。
给出简短中文单行依据。direction 说明参考中可复用的规则，exclusions 记录不可迁移项及原因。
若 verified_whole_rows 为真，title 留空，由本机按同一原稿已核对行号确定标题，不再另选。\
否则按 title_rows 提取当期主题；为 0 时 title 必须为空。每行 1–3 个来自当期原文的
连续词组 fragments，cue 是 cues.id，text 仅含连续原字词或数字，不含标点。
不引用 review 句，不拆分数字、单位、否定或条件。每行建议 6–13 字，避免照抄整句、
提前揭示转折或与字幕重复结论。separator 为 none、space、bar 或 dot。
不要虚构身份、法律结论或夸张说法。title_strategy 解释与最相近一句的分工。
卡片只选可用的 card_options。没有本期授权图就省略样片插图，不能凭空补金额比较或改用装饰底板。
说明原生字体替代、设备比例、时长、人物位置或文案差异，不能把估计当作精确复刻。"""

QUOTE = fields(fragments=ROW["properties"]["fragments"], separator=ROW["properties"]["separator"])
ADAPTATION = fields(
    **{
        k: v
        for k, v in DESIGN["properties"].items()
        if k not in {"palette", "subtitle", "title", "card_finish"}
    },
    title=many(QUOTE, 2),
    card_finish=string("none|type|panel"),
)
REFERENCE_ART = fields(
    **DESIGN["properties"],
    profile_sha256=string(r"[a-f0-9]{64}"),
    surface=fields(
        color=HEX,
        opacity=number(0, 0.65),
        reason=string(),
        shape=string("none|band|local"),
        center_y=number(0.79, 0.91),
    ),
)
REFERENCE_ART["properties"].update(typography=PRINT, title_cues=TITLE_IDS)
# Only the local compiler can add locked copy. A locked row has no spoken cue ID.
LOCKED_ADAPTATION = fields(**(ADAPTATION["properties"] | dict(title=many(QUOTE, 0))))
LOCKED_ROW = fields(
    **(ROW["properties"] | dict(fragments=many(fields(text=string()), 1), separator=string("none")))
)
LOCK = fields(
    text=string(r"[^\x00-\x1f]{1,500}(?:\r?\n[^\x00-\x1f]{1,500})?"),
    sha256=string("[a-f0-9]{64}"),
)
LOCKED_ART = fields(
    **{k: REFERENCE_ART["properties"][k] for k in REFERENCE_ART["required"] if k != "title"},
    title=many(LOCKED_ROW, 2),
    locked_title=LOCK,
)
LOCKED_ART["properties"]["typography"] = PRINT
LOCKED_BRIEF = """依据已核对的 style_profile 把参考规范适配到当期画面。
用户已独立指定标题，locked_title 是只读数据。不引用字幕作为标题，不重写或复述标题。
title 必须为 []，由本机按样片排印。普通偏好、参考片旧标题和导演建议均不可更改文字。
只从 card_options 选择有依据的图卡形式，不使用未经授权的素材。
用简短单行中文说明适用规则、当期构图与不适用项，不创造另一套风格。"""
SEPARATORS = {"space": " ", "dot": " · ", "bar": "｜", "none": ""}


def font_for(style):
    # Verified local families only. Never request an unlicensed reference font.
    return {"handwritten": "Kaiti SC", "serif": "Source Han Serif SC"}.get(
        style, "Source Han Sans SC"
    )


def reference_layout(data, tm, required):
    params = data["style_profile"]["parameters"]
    title = params["title"]
    rows = title["rows"] if title["mode"] == "persistent" and supported(tm) else 0
    require(not required or rows, "样片未核实常驻主题或当前画幅不支持，不能自由补标题")
    require(0 <= rows <= 2, "原生主题最多支持两行")
    options = ["none"]
    card = params["cards"]
    if card["mode"] != "none" and card["anchor"] == "upper":
        options.append("type")
        if not rows:
            options.append("panel")
    return dict(title_rows=rows, card_options=options)


def compile_art(choice, data):
    from davinci_ai_cut.subtitle_style.captions import advance_width

    params = data["style_profile"]["parameters"]
    title, text = params["title"], params["subtitles"]
    spec = data["style_profile"]
    printing = spec.get("typography")
    extras = {}
    if printing:
        check_type(printing)
        extras["typography"] = printing
    if "locked_title" in data:
        _check(choice, LOCKED_ADAPTATION)
        lock = data["locked_title"]
        _check(lock, LOCK)
        lines = locked_title.layout(lock["text"], data["title_rows"], printing)
        choice = choice | dict(
            title=[dict(fragments=[dict(text=line)], separator="none") for line in lines],
            title_strategy="用户独立指定标题，按样片排印，仅布局分行",
        )
        extras["locked_title"] = lock.copy()
    elif ids := spec.get("title_cues"):
        from .baseline import digest

        lookup = {c["id"]: c["text"].replace("\n", "") for c in data["cues"] if not c["review"]}
        require(all(i in lookup for i in ids), "校准标题缺少可靠原文")
        # V1 may split one source sentence into multiple separately timed cues.
        # A matching index alone does not prove the whole verified row survived.
        signatures = {s["cue"]: s["signature"] for s in spec.get("cue_fit", {}).get("samples", [])}
        require(
            all(signatures.get(i) == digest(lookup[i]) for i in ids),
            "校准标题与参考原句不符或缺少整句证据",
        )
        choice = choice | dict(
            title=[dict(fragments=[dict(cue=i, text=lookup[i])], separator="none") for i in ids],
            title_strategy="同一原片、同一原稿，按核对的样片标题整句分行",
        )
        extras["title_cues"] = ids
    require(len(choice["title"]) == data["title_rows"], "标题行数与样片不符")
    require(choice["card_finish"] in data["card_options"], "图卡位置或形式不受样片支持")
    center = min(0.889, max(0.811, title["center_y"]))
    rows = []
    for i, line in enumerate(choice["title"]):
        caption = SEPARATORS[line["separator"]].join(p["text"] for p in line["fragments"])
        require(caption, "主题缺少当期引用")
        heading = printing["title"] if printing else {}
        gap = printing["title_gap"] if printing else 0.042
        offset = printing["title_offset"] if printing else 0
        limit = 0.91 if printing else 0.815
        size = min(
            heading.get("size", 0.1),
            limit / (advance_width(caption, 1) * heading.get("spacing", 1)),
        )
        require(size >= 0.075, "参考标题过长，请缩短当期原文引用")
        rows.append(
            dict(
                **line,
                size=round(size, 6),
                x=0.5,
                y=round(center + offset + ((len(choice["title"]) - 1) / 2 - i) * gap, 6),
                font=heading.get("font", font_for(title["font_style"])),
                face=heading.get("face", "Bold"),
                ink=title["ink"],
            )
        )
    shape = title["backdrop"] if rows else "none"
    ceiling = {"none": 0, "band": 0.65, "local": 0.22}[shape]
    font = printing["subtitle"]["font"] if printing else font_for(text["font_style"])
    weight = text["weight"]
    if weight == "unknown" or (font == "Kaiti SC" and weight == "medium"):
        weight = "regular"
    return choice | dict(
        **extras,
        profile_sha256=data["profile_sha256"],
        title=rows,
        surface=dict(
            shape=shape,
            center_y=center,
            color="#000000",
            opacity=min(ceiling, title["opacity"]),
            reason="依据样片标题背景和明度",
        ),
        palette=dict(primary=title["ink"], secondary=text["fill"], accent=text["accent"]),
        subtitle=dict(
            font=font,
            face=printing["subtitle"]["face"] if printing else weight.title(),
            fill=text["fill"],
        ),
    )


def check_boundaries(parts):
    import re

    digit = r"[\d零〇一二两三四五六七八九十百千万亿]"
    for left, right in zip(parts, parts[1:], strict=False):
        require(
            not (
                re.search(digit + "$", left["text"])
                and re.match(digit + r"|[元美欧港块年月日时分秒成倍折人次个%％]", right["text"])
            ),
            "标题拼接改变数字或单位，请保留完整原词或加入分隔",
        )


def resolve_rows(art, cues, required=False):
    from davinci_ai_cut.subtitle_style.captions import advance_width
    from davinci_ai_cut.visual_insert.cards import quote

    reference = "profile_sha256" in art
    locked = "locked_title" in art
    schema = REFERENCE_ART if reference else WITH_SURFACE if "surface" in art else DESIGN
    _check(art, LOCKED_ART if locked else schema)
    surface = art.get("surface")
    require(not surface or not surface["opacity"] or art["title"], "无标题时不可加底色")
    require(not required or art["title"], "用户要求全局主题")
    require(not art["title"] or art["card_finish"] != "panel", "固定主题下只允许透明比较")
    rows = []
    printing = art.get("typography")
    if printing:
        check_type(printing)
    if locked:
        lines = locked_title.layout(art["locked_title"]["text"], len(art["title"]), printing)
        require(
            all(
                row["fragments"] == [dict(text=line)]
                for row, line in zip(art["title"], lines, strict=True)
            ),
            "锁定标题文字或分行已改变",
        )
    ids = art.get("title_cues", [])
    if ids:
        require(
            printing and len(ids) == len(art["title"]) and ids == sorted(set(ids)),
            "参考标题编号冲突",
        )
    for v in art["title"]:
        parts = v["fragments"]
        if not locked:
            require(parts and all(quote(cues, p) for p in parts), "主题词需逐项引用有效原文")
        sep = SEPARATORS[v["separator"]]
        text = sep.join(p["text"] for p in parts)
        raw = "".join(p["text"] for p in parts)
        require(locked or len(raw) >= 2, "标题过短")
        if not sep:
            # Fragments can be individually genuine yet create a new amount together.
            check_boundaries(parts)
        if ids:
            cue = ids[len(rows)]
            require(
                len(parts) == 1
                and parts[0]["cue"] == cue
                and text == "".join(layer["text"] for layer in cues[cue]["layers"]),
                "参考标题未整句匹配",
            )
        width = advance_width(text, v["size"]) * (printing["title"]["spacing"] if printing else 1)
        require(
            width / 2 + (0.04 if printing else 0.085) <= min(v["x"], 1 - v["x"]),
            "标题估宽越界，请缩短或居中",
        )
        require(
            all(
                abs(other["y"] - v["y"])
                >= (0.16 if reference else 0.32) * (other["size"] + v["size"])
                + (0.005 if printing else 0.008)
                for other in rows
            ),
            "主题行距不足",
        )
        rows.append(dict(text=text, **{k: v[k] for k in ("font", "face", "ink", "size", "x", "y")}))
        if surface and surface["opacity"] > 0:
            require(surface["reason"].strip(), "标题底色缺少可读性依据")
            if surface.get("shape") == "band":
                require(
                    abs(v["y"] - surface["center_y"]) + 0.16 * v["size"] <= BAND_HEIGHT / 2,
                    "文字超出标题带",
                )
                if len(rows) == 1:
                    rows[0]["backdrop"] = dict(
                        width=1.0,
                        height=BAND_HEIGHT,
                        color=surface["color"],
                        opacity=surface["opacity"],
                        center_y=surface["center_y"],
                    )
                continue
            require(
                surface["opacity"] <= 0.22 and surface.get("shape", "local") == "local",
                "局部标题衬色超出范围",
            )
            rows[-1]["backdrop"] = dict(
                color=surface["color"],
                opacity=surface["opacity"],
                width=round(width + 0.036, 6),
                height=round(0.56 * v["size"] + 0.009, 6),
            )
    if locked:
        return rows  # User copy may deliberately repeat a spoken sentence.
    combined = "".join(p["text"] for line in art["title"] for p in line["fragments"])
    for key, cue in cues.items():
        if key in ids:
            continue
        text = "".join(v["text"] for v in cue["layers"]).replace(" ", "")
        require(
            not combined or (text != combined and (len(text) < 4 or text not in combined)),
            "标题与整句字幕重复，请更换概括角度",
        )
    return rows


def supported(tm):
    return (tm.source["display_width"], tm.source["display_height"]) == (1080, 1920)


def direct_art(root, data, sample, required, tm, protocol="reference.1"):
    locked = "locked_title" in data
    require(not locked or protocol == "reference.2", "锁定标题需要 reference.2")
    required = required or locked
    require(not required or supported(tm), "当前全局标题仅验证竖屏 1080×1920")
    require(
        protocol in ("reference.1", "reference.2") and data.get("style_profile"),
        "需要已核对的 Style Profile",
    )
    data = data | reference_layout(data, tm, required)
    if locked:
        _check(data["locked_title"], LOCK)
        locked_title.layout(
            data["locked_title"]["text"],
            data["title_rows"],
            data["style_profile"].get("typography"),
        )
    elif data["style_profile"].get("title_cues"):
        data["verified_whole_rows"] = True
    error = ""
    cues = {
        c["id"]: dict(review=c["review"], layers=[dict(text=c["text"].replace("\n", ""))])
        for c in data["cues"]
    }
    for attempt in range(3):
        try:
            choice = ask(
                root / f"director-design-{attempt}.json",
                "ai-director",
                LOCKED_BRIEF if locked else REFERENCE_BRIEF,
                data | dict(require_title=int(required), validation_error=error),
                LOCKED_ADAPTATION if locked else ADAPTATION,
                [sample],
            )
            design = compile_art(choice, data)
            resolve_rows(design, cues, required)
            return design, attempt
        except (ValueError, KeyError, TypeError) as exc:
            if attempt == 2:
                raise
            error = str(exc) if "/" not in str(exc) and len(str(exc)) < 90 else "请重新核对视觉方案"


def apply(plan, tm, art):
    rows = resolve_rows(art, {c["cue"]: c for c in plan["operations"]})
    style = plan["style"]
    require(
        all(style[k] == v for k, v in art["subtitle"].items())
        and style["accent"] == art["palette"]["accent"],
        "字幕与全片方案不一致",
    )
    require(art["card_finish"] != "none" or not plan["intent"]["cards"], "禁止未规划图卡")
    heads = []
    if rows:
        require(supported(tm), "当前全局标题仅验证竖屏 1080×1920")
        bottom = min(v["y"] - 0.38 * v["size"] for v in rows)
        if "center_y" in rows[0].get("backdrop", {}):
            bg = rows[0]["backdrop"]
            bottom = min(bottom, bg["center_y"] - bg["height"] / 2)
        require(
            all(not b or b[3] + 0.67 * (b[3] - b[1]) < bottom for b in plan["screen"].values()),
            "主题与头顶留白冲突",
        )
        heads.append(
            dict(
                id="headline",
                action="fusion.headline",
                kind="theme",
                start=0,
                end=segments(tm)[-1][1],
                lines=rows,
                reason=art["title_strategy"],
            )
        )
    plan.update(schema_version="2.8", headlines=heads)
