"""Whole-film direction is committed before requesting per-cue choices."""

from .baseline import require
from .model import ask, fields, many, number, string
from .plan import _check, segments

FONT = string("Source Han Sans SC|Source Han Serif SC")
HEX = string("#[A-Fa-f0-9]{6}")
FACE = string("Regular|Medium|Bold")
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
BRIEF = """仅做全片艺术指导。结合全部有效文案与画面，暂不逐段下指令。\
每项写简短具体的中文单行决定与依据。
只使用 Source Han Sans SC 或 Source Han Serif SC，字重 Regular、Medium、Bold，色值 #RRGGBB。
title 是独立固定主题，默认可空；若明确要求必须启用。使用一至两行原生 Text+，\
仅在透明背景上排字，不加装饰。
每行用 1–3 个有完整含义的原文连续词组 fragments（cue 为 cues.id，text 只含原字词、数字，不含标点）。
允许跨句组合简短主题，确保含义有完整依据，标题不能含有任一句完整字幕，\
也不要把任一句的连续长片段复制为标题；避免重复结尾原问句，不能把冒充者当真身份。
separator 为词组间分隔 space、dot、bar、none。每行最长约 10 字，宽度≈字数×size×0.56。
每行中心 x 从左计，y 从底计，x 两侧至少留 0.09，y 在 0.79 至 0.91，size 0.075 至 0.155。
两行中心距离至少 0.075，避免头顶。注意浅墙深字或深景浅字。无必要不要加第二行。
card_finish 为 none、type（透明文字）、panel（必要时承托）。\
全片标题可以独立存在。若两句事实需同时对照，可预留透明 type 空间，最终仍可不加卡。
有主题时不得用 panel。选择 type 时建议单行主题 y≈0.88，最低行 y−0.38×size 至少 0.81。
将每条标题与全片逐句核对，尤其注意跨词拼接后与后段转折句近义重复。
选择全片的识别线索，不抢说底部结论。title_strategy 解释怎样避开最接近的一句。
给出字幕字体、字重、颜色与强调色方案。phone 写缩小到手机宽后的具体取舍。"""


SURFACE_BRIEF = (
    BRIEF.replace(
        "仅在透明背景上排字，不加装饰。",
        "根据关键帧决定标题底色与装饰。默认透明；仅在明暗变化损害可读性时使用贴字薄衬。",
    )
    + """
surface 为底色 color、透明度参数 opacity（0 为无底，最多 0.22）及理由 reason。
无标题时 opacity 必须为 0。若需分隔不同信息，可用 separator 中的 dot 或 bar，装饰必须有阅读功能。
type 局部文字的 paper 填背景预估色，只用于对比预算。panel 仅用于背景不稳定且有独立价值的图示。"""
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

    _check(art, WITH_SURFACE if "surface" in art else DESIGN)
    surface = art.get("surface")
    require(not surface or not surface["opacity"] or art["title"], "无标题时不可加底色")
    require(not required or art["title"], "用户要求全局主题")
    require(not art["title"] or art["card_finish"] != "panel", "固定主题下只允许透明比较")
    rows = []
    for v in art["title"]:
        parts = v["fragments"]
        require(parts and all(quote(cues, p) for p in parts), "主题词需逐项引用有效原文")
        sep = {"space": " ", "dot": " · ", "bar": "｜", "none": ""}[v["separator"]]
        text = sep.join(p["text"] for p in parts)
        raw = "".join(p["text"] for p in parts)
        require(len(raw) >= 2, "标题过短")
        if not sep:
            # Fragments can be individually genuine yet create a new amount together.
            check_boundaries(parts)
        width = advance_width(text, v["size"])
        require(width / 2 + 0.085 <= min(v["x"], 1 - v["x"]), "标题估宽越界，请缩短或居中")
        require(
            all(
                abs(other["y"] - v["y"]) >= 0.32 * (other["size"] + v["size"]) + 0.008
                for other in rows
            ),
            "主题行距不足",
        )
        rows.append(dict(text=text, **{k: v[k] for k in ("font", "face", "ink", "size", "x", "y")}))
        if surface and surface["opacity"] > 0:
            require(surface["reason"].strip(), "标题底色缺少可读性依据")
            rows[-1]["backdrop"] = dict(
                color=surface["color"],
                opacity=surface["opacity"],
                width=round(width + 0.036, 6),
                height=round(0.56 * v["size"] + 0.009, 6),
            )
    combined = "".join(p["text"] for line in art["title"] for p in line["fragments"])
    for cue in cues.values():
        text = "".join(v["text"] for v in cue["layers"]).replace(" ", "")
        require(
            not combined or (text != combined and (len(text) < 4 or text not in combined)),
            "标题与整句字幕重复，请更换概括角度",
        )
    return rows


def supported(tm):
    return (tm.source["display_width"], tm.source["display_height"]) == (1080, 1920)


def direct_art(root, data, sample, required, tm, protocol="1.0"):
    require(protocol in ("1.0", "1.1"), "未知视觉协议")
    require(not required or supported(tm), "当前全局标题仅验证竖屏 1080×1920")
    if not supported(tm):
        data = data | dict(title_unavailable="当前尺寸不支持全局标题，title 必须为空")
    error = ""
    cues = {
        c["id"]: dict(review=c["review"], layers=[dict(text=c["text"].replace("\n", ""))])
        for c in data["cues"]
    }
    for attempt in range(3):
        try:
            design = ask(
                root / f"director-design-{attempt}.json",
                "ai-director",
                SURFACE_BRIEF if protocol == "1.1" else BRIEF,
                data | dict(require_title=int(required), validation_error=error),
                WITH_SURFACE if protocol == "1.1" else DESIGN,
                [sample],
            )
            require(not design["title"] or supported(tm), "当前尺寸不支持全局标题，请留空")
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
