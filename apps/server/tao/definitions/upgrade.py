"""读取三类定义时的协议升级。

升级只发生在内存里，不改库里已保存的内容，所以旧页面和旧分享随时可以回看原文。
次版本只增加可选字段，读到更高的次版本时忽略不认识的字段；主版本可以改结构，逐级升级到当前版本；
遇到更高的主版本或组件版本时拒绝打开并说明原因，不猜测。
"""

import copy
import re
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import ValidationError

from tao.common.errors import Problem
from tao.definitions.analysis import ANALYSIS_SCHEMA, Analysis
from tao.definitions.check import structure_issues
from tao.definitions.interaction import INTERACTION_SCHEMA, Interaction
from tao.definitions.page import PAGE_SCHEMA, PageDoc
from tao.definitions.schema import MODELS, DocumentKind

CURRENT: dict[DocumentKind, str] = {
    "analysis": ANALYSIS_SCHEMA,
    "page": PAGE_SCHEMA,
    "interaction": INTERACTION_SCHEMA,
}
#: 当前程序认识的组件版本
WIDGET_VERSION = 1

#: 主版本号 → 升到下一个主版本的纯函数
StepFn = Callable[[dict[str, Any]], dict[str, Any]]
Steps = Mapping[int, StepFn]
#: (主版本号, 次版本号) → 升到下一个次版本的纯函数
MinorSteps = Mapping[tuple[int, int], StepFn]
#: 现在只有 1.x，没有需要升级的旧主版本。发布 2.0 时在这里登记 ``{1: 升级函数}`` 并补一组固定样例
STEPS: dict[DocumentKind, Steps] = {"analysis": {}, "page": {}, "interaction": {}}
#: 同主版本内的小版本迁移流水线，例如 ``(1, 0) → 1.1``；未登记的次版本升级默认不改字段
MINOR_STEPS: dict[DocumentKind, MinorSteps] = {"analysis": {}, "page": {}, "interaction": {}}

_NAMES: dict[DocumentKind, str] = {
    "analysis": "分析定义",
    "page": "页面定义",
    "interaction": "交互定义",
}
_VERSION = re.compile(r"^(tao\.[a-z]+)/(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})$")


def parse_schema_version(schema: object) -> tuple[str, int, int] | None:
    """解析协议版本字符串，返回 ``(族名, 主版本, 次版本)``；格式不合法时返回 ``None``。"""
    if not isinstance(schema, str):
        return None
    matched = _VERSION.match(schema)
    if not matched:
        return None
    return matched[1], int(matched[2]), int(matched[3])


def _unsupported(kind: DocumentKind, message: str, schema: object) -> Problem:
    return Problem(
        "STATE_CONFLICT",
        message,
        details={"rule": "SCHEMA_UNSUPPORTED", "document": kind, "schema": str(schema)[:60]},
    )


def upgrade(
    kind: DocumentKind,
    raw: Mapping[str, Any],
    *,
    current: str,
    steps: Steps,
    minor_steps: MinorSteps | None = None,
) -> tuple[dict[str, Any], bool]:
    """把一份定义升到 ``current``，不修改传入的 ``raw``，对已达目标版本的输入保持幂等。

    先按主版本逐级执行 ``steps``，进入目标主版本后再按次版本逐级执行 ``minor_steps``；
    读到同主版本的更高次版本时不猜测语义，仅标记 ``newer=True`` 由读取方忽略未知可选字段。

    Returns:
        升级后的副本，以及它是否来自更高的次版本。为真时读取方要忽略不认识的字段。

    Raises:
        Problem: 版本写法不对、主版本更高，或旧得已经没有升级办法，``STATE_CONFLICT``。
    """
    name = _NAMES[kind]
    if not isinstance(raw, Mapping):
        raise _unsupported(kind, f"{name}没有可识别的版本，无法打开", None)
    parsed = parse_schema_version(raw.get("schema"))
    target = parse_schema_version(current)
    if target is None:
        raise ValueError(f"无效的目标版本：{current}")
    family, want_major, want_minor = target
    if not parsed or parsed[0] != family:
        raise _unsupported(kind, f"{name}没有可识别的版本，无法打开", raw.get("schema"))
    at_major, at_minor = parsed[1], parsed[2]
    if at_major > want_major:
        raise _unsupported(kind, f"{name}由更新的程序保存，当前程序无法打开", raw["schema"])
    newer = at_major == want_major and at_minor > want_minor
    data = copy.deepcopy(dict(raw))
    while at_major < want_major:
        if at_major not in steps:
            raise _unsupported(kind, f"{name}的版本过旧，已不再支持", raw["schema"])
        data = steps[at_major](data)
        at_major += 1
        # 主版本升级后落到新主版本的 .0，再由次版本流水线逐级推进
        at_minor = 0
    if not newer and minor_steps:
        while at_minor < want_minor:
            step = minor_steps.get((at_major, at_minor))
            if step is not None:
                data = step(data)
            at_minor += 1
    data["schema"] = current
    return data, newer


def _load(kind: DocumentKind, raw: Mapping[str, Any]) -> Any:
    data, newer = upgrade(
        kind,
        raw,
        current=CURRENT[kind],
        steps=STEPS[kind],
        minor_steps=MINOR_STEPS[kind],
    )
    if kind == "page":
        _refuse_newer_widgets(data)
    try:
        # 只有更高的次版本才忽略未知字段，当前版本里出现未知字段仍是错误
        return MODELS[kind].model_validate(data, extra="ignore" if newer else None)
    except ValidationError as error:
        issues = structure_issues(kind, data, error)
        raise Problem(
            "VALIDATION_FAILED",
            f"{_NAMES[kind]}的内容不正确",
            details={"errors": [x.to_dict() for x in issues]},
        ) from None


def _refuse_newer_widgets(data: Mapping[str, Any]) -> None:
    """组件有自己的版本号。比程序新的组件不能按旧含义渲染。"""
    for group in ("pages", "panels"):
        for holder in data.get(group) or []:
            for widget in (holder.get("widgets") or []) if isinstance(holder, dict) else []:
                version = widget.get("v") if isinstance(widget, dict) else None
                if type(version) is int and version > WIDGET_VERSION:
                    raise _unsupported(
                        "page", "页面里有更新的程序才支持的组件，当前程序无法打开", data["schema"]
                    )


def load_analysis(raw: Mapping[str, Any]) -> Analysis:
    """读取库里的分析定义，必要时在内存里升级。``raw`` 不会被修改。"""
    return _load("analysis", raw)


def load_page(raw: Mapping[str, Any]) -> PageDoc:
    """读取库里的页面定义，必要时在内存里升级。``raw`` 不会被修改。"""
    return _load("page", raw)


def load_interaction(raw: Mapping[str, Any]) -> Interaction:
    """读取库里的交互定义，必要时在内存里升级。``raw`` 不会被修改。"""
    return _load("interaction", raw)


def empty_definitions(timezone: str) -> tuple[Analysis, PageDoc, Interaction]:
    """新看板的三类空定义。空列表显式写出，存库的 JSON 与接口示例一致。

    Args:
        timezone: 来源的业务时区，“本月”等相对时间按它解析。
    """
    return (
        load_analysis(
            {"schema": ANALYSIS_SCHEMA, "timezone": timezone, "calibers": [], "plans": []}
        ),
        load_page({"schema": PAGE_SCHEMA, "pages": [], "panels": []}),
        load_interaction({"schema": INTERACTION_SCHEMA, "variables": [], "rules": []}),
    )
