"""Quote only admitted copy. Reserve the full physical duration of each still."""

import re
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import load, require
from davinci_ai_cut.edit_orchestrator.plan import _check
from davinci_ai_cut.subtitle_style.captions import advance_width, text_width

from .assets import catalog

SCHEMA = load(Path(__file__).with_name("cards.schema.json"))


def quote(cues, line):
    cue = cues.get(line["cue"])
    if not cue or cue["review"]:
        return False
    body = "".join(v["text"] for v in cue["layers"])
    text = line["text"]
    if not text.strip() or text not in body:
        return False
    start = body.index(text)
    stop = start + len(text)
    # Do not isolate part of a number, unit or a negated expression.
    for token in re.finditer(
        r"(?:不|没|无|非|未|勿).+|"
        r"[+＋−－负-]?[¥￥$]?(?:\d+(?:[.,，．]\d+)*|[零〇一二两三四五六七八九十百千万亿]+)"
        r"[十百千万亿]*(?:美元|欧元|港元|元|%|％)?",
        body,
    ):
        if (
            token.start() < stop
            and token.end() > start
            and not (start <= token.start() and token.end() <= stop)
        ):
            return False
    return True


def luminance(color):
    rgb = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    return sum(
        (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) * w
        for v, w in zip(rgb, (0.2126, 0.7152, 0.0722), strict=True)
    )


def _theme_pair(plan, cues, card, index, boxes):
    """Fit two distinct facts in the unoccupied strip between the actor and title."""
    art = plan["intent"]["art"]
    if (
        art["card_finish"] != "type"
        or card["kind"] != "compare"
        or card["first"] != card["last"]
        or any(
            op["kind"] == "underline" and op["target"] == index
            for op in plan["intent"].get("motion", ())
        )
    ):
        return None, "theme_conflict"
    prior, current = card["lines"]
    cue = cues[card["first"]]
    before = cues[prior["cue"]]
    if (
        current["cue"] != card["first"]
        or before["end"] > cue["start"]
        or before["segment"] != cue["segment"]
    ):
        return None, "comparison_sources"
    title = "".join(p["text"] for line in art["title"] for p in line["fragments"])
    if prior["text"] in title:
        return None, "redundant_copy"
    # Fusion y increases upwards. Reserve hair above every sampled face and the
    # complete subtitle band, including animated scale, before fitting the row.
    lower = max(b[3] + 0.67 * (b[3] - b[1]) for b in boxes)
    for layer in cue["layers"]:
        lower = max(lower, layer["y"] + 0.38 * layer["size"] * layer["zoom"] + 0.01)
    upper = min(line["y"] - 0.38 * line["size"] for line in art["title"])
    surface = art.get("surface", {})
    if surface.get("shape") == "band" and surface["opacity"] > 0:
        from davinci_ai_cut.edit_orchestrator.visual import BAND_HEIGHT

        upper = min(upper, surface["center_y"] - BAND_HEIGHT / 2)
    gap = 0.066
    size = min(
        0.089,
        (upper - lower - 0.024) / 0.76,
        (0.76 - gap) / sum(advance_width(line["text"], 1) for line in card["lines"]),
    )
    if size < 0.07:
        return None, "theme_space"
    # Separate Text+ nodes leave both quoted values independently editable.
    size = round(size, 6)
    y = round((lower + upper) / 2, 6)
    w0, w1 = (advance_width(line["text"], size) for line in card["lines"])
    left, right = 0.5 - (gap + w1) / 2, 0.5 + (gap + w0) / 2
    return [
        dict(prior, size=size, x=round(left, 6), y=y),
        dict(current, size=size, x=round(right, 6), y=y),
    ], None


def cards(plan, tm):
    intent = plan["intent"]
    request = intent["cards"]
    _check(request, SCHEMA, "cards")
    library = catalog(intent.get("images", {}))
    cues = {c["cue"]: c for c in plan["operations"]}
    result = []
    skipped = []
    for i, v in enumerate(request):
        c, d = cues.get(v["first"]), cues.get(v["last"])
        require(c and d and c["start"] < d["end"], "无效图卡区间")
        a, b = c["start"], d["end"]
        illustration = v["kind"] == "image"
        lines = v["lines"]
        skipped_row = dict(card=i, start=a, end=b)
        if c["segment"] != d["segment"]:
            skipped.append(skipped_row | dict(reason="cut_boundary"))
            continue
        if illustration and v["asset"] not in library:
            skipped.append(skipped_row | dict(reason="missing_image_license"))
            continue
        require(
            illustration == bool(v["asset"]) and (v["kind"] != "compare" or len(lines) == 2),
            "图卡类型与素材不匹配",
        )
        if any(not quote(cues, line) or line["cue"] > v["first"] for line in lines):
            skipped.append(skipped_row | dict(reason="unsupported_quote"))
            continue
        finish = intent.get("art", {}).get("card_finish")
        if finish and not illustration:
            spoken = [
                "".join(layer["text"] for layer in cue["layers"]).replace(" ", "")
                for cue in cues.values()
                if a < cue["end"] and b > cue["start"]
            ]
            quotes = [line["text"].replace(" ", "") for line in lines]
            # An extra text layer must bring a new relation or a prior fact.
            if (
                not v["reason"].strip()
                or len(set(quotes)) != len(quotes)
                or any(all(q in sentence for q in quotes) for sentence in spoken)
                or any(q in spoken for q in quotes)
            ):
                skipped.append(skipped_row | dict(reason="redundant_copy"))
                continue
        if illustration:
            if b - a < round(5 * tm.fps):
                skipped.append(skipped_row | dict(reason="still_handle"))
                continue
            b = a + round(5 * tm.fps)
        themed = bool(intent.get("art", {}).get("title"))
        boxes = [box for f, box in plan["screen"].items() if a <= int(f) < b]
        if not boxes or any(
            not box or (not themed and box[3] + 0.67 * (box[3] - box[1]) > 0.757) for box in boxes
        ):
            skipped.append(skipped_row | dict(reason="headroom"))
            continue
        if any(a < op["end"] and b > op["start"] for op in result):
            skipped.append(skipped_row | dict(reason="occupied"))
            continue
        widths = [text_width(line["text"]) for line in lines]
        size = min(
            0.109 if len(lines) == 1 else 0.083,
            (0.51 if illustration else 0.735) / (0.58 * max(widths)),
        )
        lo, hi = sorted((luminance(v["ink"]), luminance(v["paper"])))
        if (
            size < 0.065
            or (hi + 0.05) / (lo + 0.05) < 4.5
            or (b - a) < float(tm.fps) * max(1.1, sum(widths) / 6)
        ):
            skipped.append(skipped_row | dict(reason="readability"))
            continue
        pair = None
        if themed:
            pair, reason = _theme_pair(plan, cues, v, i, boxes)
            if reason:
                skipped.append(skipped_row | dict(reason=reason))
                continue
        result.append(
            dict(
                **({"finish": finish} if finish else {}),
                id=f"card-{i}",
                action="fusion.card",
                index=i,
                kind=v["kind"],
                segment=c["segment"],
                start=a,
                end=b,
                reason=v["reason"],
                asset=v["asset"],
                origin=library.get(v["asset"]),
                ink=v["ink"],
                paper=v["paper"],
                accent=v["accent"],
                lines=pair
                or [
                    dict(
                        **line,
                        size=round(size, 6),
                        x=0.581 if illustration else 0.51,
                        y=0.854 + (0.5 * (len(lines) - 1) - j) * 0.057,
                    )
                    for j, line in enumerate(lines)
                ],
                depends_on=[f"cue-{line['cue']}" for line in lines],
                expected="visible_overlay",
                on_failure="omit_card",
            )
        )
    images = [v["asset"] for v in result if v["asset"]]
    if "replace_image" in intent:
        key = intent["replace_image"]
        require(
            len(images) == 1
            and key in library
            and key != images[0]
            and not intent.get("test_portrait"),
            "换图复验须有单个插图及不同的授权替代素材",
        )
    return sorted(result, key=lambda v: v["start"]), skipped


def bundle_cards(q, plan, folder):
    q["cards"] = [
        {k: v[k] for k in ("finish",) if k in v}
        | {
            k: v[k]
            for k in ("index", "start", "end", "segment", "paper", "ink", "accent", "lines", "kind")
        }
        for v in plan["cards"]
    ]
    if q["step"] == "apply":
        return
    overlays = [
        dict(start=v["start"], stop=v["end"], path=str(folder / ("art-" + v["asset"] + ".png")))
        for v in plan["cards"]
        if v["asset"]
    ]
    if overlays:
        q["images"] = overlays
        if key := plan["intent"].get("replace_image"):
            q["replaceImage"] = str(folder / ("art-" + key + ".png"))
