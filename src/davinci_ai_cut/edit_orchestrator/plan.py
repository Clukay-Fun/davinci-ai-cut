"""Closed 16-A Edit Plan vocabulary. Only validated data crosses the bridge."""

import math
import re
from pathlib import Path

from davinci_ai_cut.common.time_math import format_fraction

from .baseline import load, require

SCHEMA = load(Path(__file__).with_name("edit-plan.schema.json"))


def _check(value, schema, field="plan"):
    """Support the exact subset used here. Fail closed on new schema keywords."""
    allowed = {
        "$schema",
        "type",
        "additionalProperties",
        "properties",
        "required",
        "const",
        "pattern",
        "minItems",
        "maxItems",
        "items",
        "minimum",
        "maximum",
    }
    require(not set(schema) - allowed, "未经支持的 Schema 属性")
    if "const" in schema:
        require(type(value) is type(schema["const"]) and value == schema["const"], f"非法 {field}")
        return
    kind = schema["type"]
    types = {
        "object": (dict,),
        "array": (list,),
        "integer": (int,),
        "string": (str,),
        "number": (int, float),
    }
    require(type(value) in types[kind], f"类型错误 {field}")
    if kind == "object":
        require(
            schema["additionalProperties"] is False
            and set(value) == set(schema["properties"]) == set(schema["required"]),
            f"字段错误 {field}",
        )
        for key, v in value.items():
            _check(v, schema["properties"][key], key)
    elif kind == "array":
        require(schema.get("minItems", 0) <= len(value) <= schema["maxItems"], f"数量错误 {field}")
        for item in value:
            _check(item, schema["items"], field)
    elif kind == "string":
        require(re.fullmatch(schema["pattern"], value), f"格式错误 {field}")
    else:
        require(
            (type(value) is int or math.isfinite(value))
            and schema["minimum"] <= value <= schema.get("maximum", 2**53 - 1),
            f"越界 {field}",
        )


def segments(tm):
    """Whole frame grid for Resolve import. Only the final end may be fractional."""
    return [
        [int(s.timeline_start * tm.fps), int(s.timeline_end * tm.fps), int(s.source_start * tm.fps)]
        for s in tm.kept_segments
    ]


def validate(plan, run_id, baseline, tm):
    _check(plan, SCHEMA)
    require(
        plan["run_id"] == run_id
        and plan["baseline"] == baseline
        and plan["fps"] == format_fraction(tm.fps),
        "计划身份或时基错误",
    )
    op = plan["operations"][0]
    spans = segments(tm)
    i = op["segment"]
    require(
        op["action"] == "native.saturation"
        and i < len(spans)
        and [op["start"], op["end"]] == spans[i][:2]
        and op["start"] < op["end"],
        "动作或目标片段不符",
    )
    require(all(a < b for a, b, _ in spans) and len(spans) > 1, "16-A 需有效的目标与未改对照片段")
    return op


def build(run_id, baseline, tm, saturation=0.35):
    spans = segments(tm)
    i = max(range(len(spans)), key=lambda j: spans[j][1] - spans[j][0])
    start, end, _ = spans[i]
    plan = {
        "schema_version": "2.0",
        "run_id": run_id,
        "revision": 1,
        "baseline": baseline,
        "fps": format_fraction(tm.fps),
        "operations": [
            {
                "id": "verify-color",
                "action": "native.saturation",
                "segment": i,
                "start": start,
                "end": end,
                "saturation": saturation,
                "reason": "验证目标保留段的可旁路原生调色",
                "depends_on": [],
                "expected": "lower_chroma_in_target_only",
                "on_failure": "stop",
            }
        ],
    }
    validate(plan, run_id, baseline, tm)
    return plan
