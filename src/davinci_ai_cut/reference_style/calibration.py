"""Measured Text+ calibration, with source-bound framing and identity-specific decisions."""

from davinci_ai_cut.color_grade.grade import NEUTRAL
from davinci_ai_cut.color_grade.grade import SCHEMA as GRADES
from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.model import fields, many, number, string
from davinci_ai_cut.edit_orchestrator.plan import _check, segments

FONT = string("Kaiti SC|Weibei SC|Source Han Sans SC|Source Han Serif SC|PingFang SC")
FACE = string("Regular|Medium|Bold|Black|Semibold")
INK = fields(
    font=FONT,
    face=FACE,
    size=number(0.086, 0.127),
    spacing=number(0.90, 1.12),
    stroke=number(0.005, 0.08),
    opacity=number(0.5, 1),
    shadow=number(0.1, 5),
    shadow_alpha=number(0.1, 1),
    dx=number(-0.1, 0.1),
    dy=number(-0.1, 0.1),
)
INK["properties"]["weight_edge"] = number(0.002, 0.022)
PRINT = fields(
    title=INK, subtitle=INK, title_gap=number(0.03, 0.05), title_offset=number(-0.012, 0.012)
)
CROP = fields(scale=number(1, 1.18), x=number(-0.08, 0.08), y=number(-0.08, 0.08))
BALANCE = fields(
    **{
        k: v
        for k, v in GRADES["properties"]["grades"]["items"]["properties"].items()
        if k not in ("segment", "reason")
    }
)
SKIN = fields(light=number(0.05, 0.55), tone=number(0.05, 0.55), soften=number(0.05, 0.28))
REGISTER = fields(crop=CROP, balance=BALANCE, skin=SKIN)
TITLE_IDS = many(number(1, 9999, "integer"), 2)
CALIBRATION = fields(
    typography=PRINT,
    # Never store arbitrary copy in a title override. Reconstruct whole rows
    # only from the identical script of the registered source.
    source_sha256=string("[0-9a-f]{64}"),
    title_cues=TITLE_IDS,
    registered=REGISTER,
)


def check_crop(crop):
    _check(crop, CROP)
    require(
        max(abs(crop["x"]), abs(crop["y"])) * 2 <= crop["scale"] - 1,
        "参考构图会露出画布边缘",
    )


def check_type(spec):
    _check(spec, PRINT)
    for key in ("title", "subtitle"):
        ink = spec[key]
        allowed = {
            "Kaiti SC": ("Regular", "Bold", "Black"),
            "Weibei SC": ("Bold",),
            "Source Han Sans SC": ("Regular", "Medium", "Bold"),
            "Source Han Serif SC": ("Regular", "Medium", "Bold"),
            "PingFang SC": ("Regular", "Medium", "Semibold"),
        }
        require(ink["face"] in allowed[ink["font"]], "不支持的字族与字重组合")
    heading = spec["title"]
    if "weight_edge" in heading:
        require(heading["weight_edge"] + 0.01 < heading["stroke"], "字重补偿侵占轮廓")
    text = spec["subtitle"]
    require("weight_edge" not in text, "字幕不支持额外着墨")
    require(
        text["stroke"] <= 0.035 and text["font"] in ("Source Han Sans SC", "PingFang SC"),
        "字幕排印超限",
    )


def projection(notes, inputs):
    """Measuring another case does not authorize copying its headline or skin grade."""
    fit = notes["calibration"]
    check_type(fit["typography"])
    check_crop(fit["registered"]["crop"])
    ids = fit["title_cues"]
    require(
        not ids or (len(ids) == notes["parameters"]["title"]["rows"] and ids == sorted(set(ids))),
        "校准标题行号错误",
    )
    result = dict(typography=fit["typography"])
    if inputs.get("video", {}).get("sha256") == fit["source_sha256"]:
        result["registered"] = fit["registered"]
        if inputs.get("script") == notes["srt"] and ids:
            result["title_cues"] = ids
    return result


def bind(intent, spec, tm, ops):
    """Resolve all measured controls locally. No grade parameters come from model text."""
    from davinci_ai_cut.portrait_enhance.plan import SCHEMA as PORTRAIT

    fit = spec.get("registered")
    if not fit:
        return []
    _check(fit, REGISTER)
    check_crop(fit["crop"])
    require(
        not any(intent[k] for k in ("moves", "grades", "portrait")),
        "已配准的画面不能叠加第二套校正",
    )
    intent["crop"] = fit["crop"]
    count = len(segments(tm))
    skipped = []
    # All or nothing per correction. Truncation would change the actor's
    # appearance mid-shot as soon as the native action budget ran out.
    balance = fit["balance"] != NEUTRAL
    if balance and count > GRADES["properties"]["grades"]["maxItems"]:
        return [dict(module=m, reason="全片调色超限，不做分段校准") for m in (9, 10)]
    skin = len({o["segment"] for o in ops}) * len(fit["skin"]) <= PORTRAIT["maxItems"]
    if skin:
        intent["skin_fit"] = "zones.1"
    else:
        skipped.append(dict(module=10, reason="人像分区超过原生操作上限，整片保留背景调色"))
    for i in range(count):
        if balance:
            intent["grades"].append(
                dict(segment=i, **fit["balance"], reason="同源配准的中性背景和衣料明度")
            )
        cues = [o["cue"] for o in ops if o["segment"] == i]
        if cues and skin:
            for kind, mix in fit["skin"].items():
                intent["portrait"].append(
                    dict(
                        first=cues[0],
                        last=cues[-1],
                        effect=kind,
                        mix=mix,
                        reason="同源面部与背景分区校准，仅处理跟踪可靠区域",
                    )
                )
    return skipped


def project_screen(plan, crop):
    check_crop(crop)
    require(not plan["moves"], "固定校准与动态推拉冲突")
    for key, box in plan["screen"].items():
        if box:
            new = [
                (v - 0.5) * crop["scale"] + 0.5 + d
                for v, d in zip(box, [crop["x"], crop["y"]] * 2, strict=True)
            ]
            require(min(new) > 0.035 and max(new) < 0.965, "校准构图裁切人脸")
            plan["screen"][key] = new
    plan["crop"] = crop


def framing_filter(crop):
    """Apply the same fixed 1080x1920 centre transform to a diagnostic input only."""
    check_crop(crop)
    width, height = 1080, 1920
    w, h = round(width * crop["scale"]), round(height * crop["scale"])
    x = round((w - width) / 2 - width * crop["x"])
    y = round((h - height) / 2 + height * crop["y"])
    return f"scale={w}:{h}:flags=bicubic,crop={width}:{height}:{x}:{y}:exact=1,"


def balance_filter(params):
    """Approximate CDL in display RGB for comparison, never touch the delivered media."""
    _check(params, BALANCE)
    channels = []
    for ch, slope, offset, power in zip(
        "rgb", params["slope"], params["offset"], params["power"], strict=True
    ):
        # The source may negotiate gbrp10le while the previews use rgb24.
        # Clamping both to 255 destroys the source's motion evidence.
        channels.append(f"{ch}='maxval*pow(clip(val/maxval*{slope}+{offset},0,1),{power})'")
    return "lutrgb=" + ":".join(channels) + ","
