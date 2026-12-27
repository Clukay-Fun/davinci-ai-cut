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
BRIEF = """自行导演一版以当期内容为依据的竖屏精剪。结合本期镜头、逐句实际朗读、停顿、
明暗与信息层次，说明主要意图与省略依据。提供可调整的视觉参数，力度适中。
第一格开始按 source_frames 对应原片。下发的 cues 以剪后毫秒计，段号从 0 开始。
style 的字体从 Source Han Sans SC、Source Han Serif SC 中选，字重 Regular、Bold、Medium。
size 以 Fusion 为准，单个汉字估宽为 0.56 × size × 1080 像素，请从 0.086 至 0.127 间选。
y 为从下向上的中心比例。按下发的 safe_box（左上原点）留足双行、强调及阴影余量，\
竖屏建议 0.28–0.31。focus 每句最多一个完整原词且不跨行，不拆数字、否定或单位。
animated 为需逐字显示的句子编号数组。争议句一律静态无强调。色值写 #RRGGBB。
grades 仅给需要调整的段落，斜率、偏移、幂均按 RGB 顺序。图层和动作可空。
first、last 为同一保留段内含首尾的字幕编号。构图动作之间不重叠，ramp 为单边帧数。
portrait 可按判断选 light、tone、soften，soften 最多 0.28。同种效果不得重叠。
cards 可选 title、note、compare（两行）、image（至少 5 秒）。每行引用已经出现或当句
的文案原词，写来源句号。仅 image 可有 asset，其余用空字符串。避免简单重复整条字幕。
motion 中 underline 目标为图卡列表下标，dip 目标为左段号且 strength 不超过 0.42，
outro 目标为最后一句编号且不超过 0.55。音乐、音效只选下发的可用 ID，无音乐则两项均为空。
按 visual_design 执行，字幕 font、face、fill 以及 palette.accent 原样采用。固定主题由独立轨执行，\
card_finish=none 时不加卡。固定标题允许配 type 轻量横排对照，绝不要求添加。\
仅当此前一句与当前一句有值得同时理解的不同事实，且可在同一保留段内读完时，才考虑使用。
此时仅用 compare，first=last=当前句编号，lines 按先后分别引用前句和当句的简短原词，\
保留完整金额单位，避免复制整句。ink 须与实际画面对比，paper 为背景估色，不绘制底板。\
理由明确说明信息增量。不附加 underline。若无增益或显拥挤就在 omissions 说明舍弃。\
不要引用不存在的段号或编号。每条理由须简短单行。"""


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
    disputed = {d["line"] for d in report["differences"]}
    return dict(
        script_origin=bundle["script_origin"],
        copy=verified_bytes(Path(bundle["script"]), hashes["script"]).decode("utf-8-sig"),
        transcript=load(Path(bundle["transcript"]), identity=hashes["transcript"])["text"],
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
                review=c["line"] in disputed,
            )
            for c in report["cues"]
        ],
        images=list(catalog(config["images"])),
        sounds={k: v["role"] for k, v in config["audio"].items() if v.get("approved") is True},
        preferences=config["preferences"],
    )


def translate(answer, bundle, tm, config, art=None):
    _check(answer, DIRECT)
    intent = {k: answer[k] for k in ("style", "moves", "cards", "portrait", "motion")}
    if art is not None:
        intent["art"] = art
    intent["images"] = config["images"]
    grades = [g for g in answer["grades"] if any(g[k] != v for k, v in NEUTRAL.items())]
    intent["grades"] = grades
    ops = design(bundle, tm, "check", "check", answer["style"])["operations"]
    check_lower_margin(ops, tm)
    cues = {c["cue"]: c for c in ops}
    for highlight in intent["style"]["focus"]:
        require(
            quote(cues, dict(cue=highlight["cue"], text=highlight["word"])),
            "强调词分割金额、否定或引用了待核句",
        )
    degraded = []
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
    data = material(bundle, tm, config, admitted["hashes"])
    sample = source_sample(folder, bundle, tm, data)
    from .visual import direct_art

    art, design_attempt = direct_art(
        folder,
        data,
        sample,
        config.get("require_title", False),
        tm,
        config.get("direction_schema", "1.0"),
    )
    data = dict(data, visual_design=art)
    error = ""
    for attempt in range(3):
        try:
            answer = ask(
                folder / f"director-{attempt}.json",
                "ai-director",
                BRIEF,
                data | dict(validation_error=error),
                DIRECT,
                [sample],
            )
            result = translate(answer, bundle, tm, config, art)
            from .sequence import compose

            compose(bundle, tm, "validation", "validation", result["intent"])
            return result | dict(attempt=attempt, design_attempt=design_attempt)
        except (ValueError, KeyError, TypeError) as e:
            if attempt == 2:
                raise
            # Only pass fixed validation messages, never paths or CLI diagnostics.
            error = str(e) if "/" not in str(e) and len(str(e)) < 80 else "请严格校对字段和证据"
