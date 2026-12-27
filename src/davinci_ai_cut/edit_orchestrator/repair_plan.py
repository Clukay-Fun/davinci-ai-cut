"""Closed construction index and deterministic local alternatives for repair.1."""

from copy import deepcopy
from fractions import Fraction
from math import ceil, floor

from davinci_ai_cut.subtitle_style.breaks import protected_positions

from .baseline import require
from .model import fields, many, number, string
from .plan import _check

VERSION = "repair.1"
PAGE = number(1, 9999, "integer")
INDEX = fields(
    captions=many(PAGE, 9999),
    portrait=many(string("portrait-[0-9]+-(?:light|tone|soften)"), 48),
    reflow=many(PAGE, 8),
    attenuate=many(string("(?:push-[0-9]+|portrait-[0-9]+-(?:light|tone|soften))"), 8),
)


def index(ops, intent):
    """Freeze what the compiler selected, never the denominator used for review."""
    return dict(
        captions=[o["cue"] for o in ops],
        portrait=[o["id"] for o in intent.get("transfer", {}).get("portrait", [])],
        reflow=[],
        attenuate=[],
    )


def validate(intent):
    assembly = intent.get("assembly")
    _check(assembly, INDEX, "assembly")
    require(all(len(v) == len(set(v)) for v in assembly.values()), "重复构建对象")
    require(set(assembly["reflow"]) <= set(assembly["captions"]), "不能重排未建字幕")


def reliable(page, tokens):
    return (
        bool(page["token_ids"])
        and not page["review"]
        and all(
            tokens[i]["reliable"]
            and not tokens[i]["listen_required"]
            and tokens[i]["segment"] == page["segment_index"]
            and page["start"] <= tokens[i]["frame"] < page["end"]
            for i in page["token_ids"]
        )
    )


def reflow(content, pages, selected):
    """Use real unit boundaries only. Keep occurrence IDs, the outer bounds and the text."""
    if not selected:
        return pages
    from davinci_ai_cut.subtitle_style.spoken import _units

    tokens = {t["id"]: t for t in content["tokens"]}
    runs = {r["index"]: r for r in content["speech"]["runs"]}
    ids = {p["index"] for p in pages}
    require(set(selected) <= ids, "重排页不存在")
    result = []
    for page in pages:
        if page["index"] not in selected:
            result.append(page)
            continue
        require(
            reliable(page, tokens) and "marks" in page and not page.get("calibrated"),
            "禁止重排待核或同源校准页",
        )
        run = runs[page["origin"]]
        units = [u for u in _units(content, run, tokens) if set(u[0]) <= set(page["token_ids"])]
        text = page["script"]
        require(
            [i for u in units for i in u[0]] == page["token_ids"]
            and "".join(u[1] for u in units) == text,
            "重排锚点或文字异常",
        )
        locks = protected_positions(text)
        candidates = []
        for pos in range(1, len(units)):
            offset = sum(len(t) for _, t, _ in units[:pos])
            frame = units[pos][2]
            if offset in locks or min(offset, len(text) - offset) < 3 or units[pos - 1][2] >= frame:
                continue
            clause = (
                units[pos - 1][0][-1] in content["speech"]["break_after"]
                or text[offset - 1] in "，。？！；、,?!;"
            )
            if (
                clause
                and min(frame - page["start"], page["end"] - frame) >= Fraction(content["fps"]) / 2
            ):
                candidates.append((abs(len(text) - 2 * offset), pos, offset))
        if not candidates:
            # No real clause boundary: keep a single page and lengthen its complete
            # display by removing the reveal, never by borrowing adjacent frames.
            result.append(page | dict(reflow_of=page["index"]))
            continue
        _, pos, offset = min(candidates)
        left = [i for u in units[:pos] for i in u[0]]
        right = page["token_ids"][len(left) :]
        anchor = tokens[right[0]]
        time = Fraction(anchor["timeline_time"])
        serial = max(ids) + page["index"]
        require(
            serial <= 9999
            and Fraction(page["timeline_start"]) < time < Fraction(page["timeline_end"]),
            "重分句范围异常",
        )
        for n, part, raw, marks in (
            (page["index"], left, text[:offset], page["marks"][:offset]),
            (serial, right, text[offset:], page["marks"][offset:]),
        ):
            row = page | dict(
                index=n,
                reflow_of=page["index"],
                script=raw,
                display_text=raw,
                token_ids=part,
                span=[part[0], part[-1] + 1],
                marks=marks,
                heard="".join(tokens[i]["text"] for i in part),
            )
            if n == page["index"]:
                row.update(
                    end=anchor["frame"],
                    end_ms=floor(time * 1000),
                    timeline_end=str(time),
                    source_end=anchor["source_time"],
                    display_end_method="next_onset",
                )
            else:
                row.update(
                    start=anchor["frame"],
                    start_ms=ceil(time * 1000),
                    timeline_start=str(time),
                    source_start=anchor["source_time"],
                )
            result.append(row)
    return result


def controls(intent):
    """Reduce a measured local strength only. No new path, key or face geometry."""
    fit = intent["transfer"]
    ids = intent.get("assembly", {}).get("attenuate", [])
    if not ids:
        return fit
    fit = deepcopy(fit)
    by_id = {o["id"]: o for o in fit["portrait"] + fit["moves"]}
    for key in ids:
        require(key in by_id, "未知局部效果")
        op = by_id[key]
        if key.startswith("portrait-"):
            require(key in intent["assembly"]["portrait"], "不能调整未建对象")
            op["mix"] = round(0.8 * op["mix"], 6)
        else:
            require(
                not any(key in p["depends_on"] for p in fit["portrait"]), "构图改变会破坏跟踪蒙版"
            )
            for p in op["keys"]:
                p[1] = round(1 + (p[1] - 1) * 0.8, 6)
            require(max(p[1] for p in op["keys"]) >= 1.035, "推拉幅度不可验证")
    return fit


def select(plan):
    a = plan["intent"]["assembly"]
    ops = plan["operations"]
    require(set(a["captions"]) <= {o["cue"] for o in ops}, "字幕清单存在未知页")
    plan["operations"] = [o for o in ops if o.get("reflow_of", o["cue"]) in a["captions"]]
    require(plan["operations"], "无可安全写入的字幕")
    if "transfer" in plan["intent"]:
        layers = plan["portrait"]
        require(set(a["portrait"]) <= {o["id"] for o in layers}, "人像清单存在未知对象")
        plan["portrait"] = [o for o in layers if o["id"] in a["portrait"]]
    else:
        require(not a["portrait"] and not a["attenuate"], "未测量人像不能补建")
