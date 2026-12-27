"""Only dispatch structured requests through the bundled, reviewed Resolve entry."""

import re
import subprocess
from pathlib import Path

from .baseline import canonical, require

SWIFT = Path(__file__).with_name("resolve.swift")
KEYS = ("request", "run", "revision", "plan", "step", "operation")


class Waiting(Exception):
    """Safe to poll after the local environment changes."""


def decode(request, line):
    parts = line.strip().split("/")
    require(
        len(parts) == 4
        and parts[0] == "DAC2"
        and parts[1] == request["request"]
        and parts[3] == "END",
        "回执不完整或来自其他请求",
    )
    fields = {}
    for part in parts[2].split(";"):
        key, _, value = part.partition("=")
        require(
            re.fullmatch("[A-Za-z]+", key) and key not in fields and "=" in part, "回执字段冲突"
        )
        fields[key] = bytes.fromhex(value).decode("utf-8")
    require(all(str(request[key]) == fields.get(key) for key in KEYS), "回执身份或操作错配")
    require(fields.get("status") in ("ok", "error"), "回执无状态")
    return fields


def invoke(action, project, request=None):
    require(
        action
        in (
            "create",
            "call",
            "probe",
            "next",
            "recover",
            "launch",
            "assess",
            "reveal",
            "manager",
            "dismiss",
        ),
        "未授权的界面动作",
    )
    try:
        result = subprocess.run(
            ["/usr/bin/swift", str(SWIFT), action, project],
            input=canonical(request) if request else "",
            capture_output=True,
            text=True,
            timeout=65,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("执行超时，需对照工程现场") from exc
    if result.returncode == 2:
        reason = result.stderr.strip()
        if "receipt timeout" in reason or "creation not confirmed" in reason:
            raise ValueError(reason)
        raise Waiting(reason)
    require(result.returncode == 0, result.stderr[-350:] or "无法调用受控入口")
    return result.stdout.strip()


def call(request):
    return decode(request, invoke("call", request["project"], request))
