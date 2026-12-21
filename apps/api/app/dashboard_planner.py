"""多页看板 AI 与离线增量规划引擎：基于当前草稿与授权字段生成合规的 DashboardSchema 更新。

安全与行为边界：
- 仅读取当前用户有权访问的数据集元信息（列白名单与类型），不暴露他人资源；
- 模型调用失败直接抛出 HTTPException，绝不静默回退至离线模式；
- 任何模型或离线规划输出都必须经过 ``validate_dashboard_schema`` 服务端复验，
  校验失败返回澄清提示并保留原草稿。
"""

from __future__ import annotations

import copy
import json
import re
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import model_client, security
from .dashboard_protocol import (
    COMPONENT_REGISTRY,
    PROTOCOL_VERSION,
    validate_dashboard_schema,
)
from .models import AIModel, Dataset, PlatformAgent, User

SYSTEM_PROMPT = (
    "你是 Agent Studio 多页看板设计助手。请严格基于用户提供的当前 DashboardSchema 草稿、"
    "激活页 ID 与授权数据集字段列表，只做满足用户指令所需的最小增量修改，保留已有标题、"
    "其他页面与未被提及的组件顺序和列宽。\n"
    "只允许返回严格 JSON 对象，格式二选一：\n"
    '1) {"schema": <完整的 DashboardSchema v1.0 JSON>, "summary": "简短中文说明", '
    '"themeAction": {"accent": "violet|blue|emerald|amber", "appearance": "light|dark|system"} 可选}\n'
    '2) {"clarify": "无法判断需求或缺少字段时的中文澄清问题"}\n'
    "严格规则：\n"
    "- 只允许使用已注册的 12 类组件类型：heading, text, action-button, filter-bar, select-filter, "
    "search-input, segment-filter, metric-card, line-chart, bar-chart, pie-chart, data-table；\n"
    "- 严禁输出任意脚本、HTML、onClick 或未声明字段；\n"
    "- 非数值字段禁止使用 sum/avg/min/max 聚合；\n"
    "- 所有字段引用必须来自授权字段列表。"
)


def _uid(prefix: str) -> str:
    """生成合法节点标识（匹配协议 ``^[a-zA-Z0-9_-]+$``）。"""
    return f"{prefix}-{uuid4().hex[:6]}"


def _summarize_title(question: str) -> str:
    """根据首条自然语言指令提炼精炼会话标题。"""
    text = re.sub(r"\s+", " ", question.strip())
    if not text:
        return "新对话"
    return text[:22] + ("…" if len(text) > 22 else "")


def _resolve_agent_and_model(
    db: Session, user: User, agent_id: str | None
) -> tuple[PlatformAgent | None, AIModel | None]:
    """按当前用户权限解析智能体与绑定的可用模型。"""
    agent: PlatformAgent | None = None
    if agent_id:
        row = db.get(PlatformAgent, agent_id)
        if not row or not row.is_active:
            raise HTTPException(404, "找不到所选智能体")
        if not row.is_builtin and row.owner_id != user.id:
            raise HTTPException(404, "找不到所选智能体或无权使用")
        agent = row
        if agent.model_ref == "offline":
            return agent, None
        if agent.model_id:
            model = db.get(AIModel, agent.model_id)
            if not model or not model.is_active:
                raise HTTPException(502, "该智能体绑定的模型已停用或不存在，请更换智能体或模型")
            return agent, model

    # 跟随系统默认启用模型；若无默认模型则走离线规则
    default_model = db.scalar(
        select(AIModel).where(AIModel.is_default.is_(True), AIModel.is_active.is_(True))
    )
    return agent, default_model


def _dataset_fields_meta(db: Session, user: User, dataset_id: str | None) -> list[dict[str, Any]]:
    """读取当前用户有权访问的数据集字段元信息（仅返回开放白名单列）。"""
    if not dataset_id:
        return []
    row = db.get(Dataset, dataset_id)
    if not row:
        return []
    if row.source_type == "file" and row.owner_id != user.id:
        return []
    if row.source_type == "external" and not row.is_active:
        return []
    allowed = set(row.allowed_columns_json or [])
    if row.schema_json:
        return [c for c in row.schema_json if c.get("name") in allowed]
    return [{"name": name, "type": "string", "enumHint": False} for name in allowed]


def _pick_fields(fields: list[dict[str, Any]]) -> tuple[str, str, list[str]]:
    """从字段元信息中挑选默认维度字段、数值度量字段与展示列列表。"""
    all_names = [str(f["name"]) for f in fields if f.get("name")]
    if not all_names:
        return "地区", "金额", ["地区", "金额"]
    num_fields = [str(f["name"]) for f in fields if f.get("type") == "number"]
    dim_fields = [
        str(f["name"])
        for f in fields
        if f.get("type") in ("string", "date", "boolean") and f.get("name")
    ]
    dim = dim_fields[0] if dim_fields else all_names[0]
    num = num_fields[0] if num_fields else all_names[-1]
    return dim, num, all_names


def _find_mentioned_field(
    question: str, fields: list[dict[str, Any]], *, only_numeric: bool = False
) -> str | None:
    """从自然语言指令中匹配提及的字段名（按长度倒序优先精确命中）。"""
    candidates = [
        str(f["name"])
        for f in fields
        if f.get("name") and (not only_numeric or f.get("type") == "number")
    ]
    for name in sorted(candidates, key=len, reverse=True):
        if name in question:
            return name
    return None


def _plan_offline(
    schema: dict[str, Any],
    active_page_id: str | None,
    question: str,
    fields: list[dict[str, Any]],
) -> dict[str, Any]:
    """确定性离线多页看板增量规则引擎（保留已有布局与其他页面）。"""
    q = question.strip()
    next_schema = copy.deepcopy(schema)
    pages = next_schema.get("pages") or []
    if not pages:
        pages = [{"id": "page-1", "name": "总览", "columns": 12, "nodes": []}]
        next_schema["pages"] = pages

    page = next((p for p in pages if p.get("id") == active_page_id), pages[0])
    nodes: list[dict[str, Any]] = page.setdefault("nodes", [])
    dim, num, all_names = _pick_fields(fields)
    numeric_set = {str(f["name"]) for f in fields if f.get("type") == "number"}

    changes: list[str] = []
    theme_action: dict[str, str] | None = None

    # 1. 双维全局主题指令
    if any(k in q for k in ("深色", "暗黑", "夜间")):
        theme_action = {**(theme_action or {}), "appearance": "dark"}
        changes.append("切换为深色外观")
    elif any(k in q for k in ("浅色", "亮色", "日间")):
        theme_action = {**(theme_action or {}), "appearance": "light"}
        changes.append("切换为浅色外观")
    if "商务蓝" in q or "蓝色" in q:
        theme_action = {**(theme_action or {}), "accent": "blue"}
        changes.append("切换主题色系为商务蓝")
    elif "翡翠青" in q or "绿色" in q or "青色" in q:
        theme_action = {**(theme_action or {}), "accent": "emerald"}
        changes.append("切换主题色系为翡翠青")
    elif "琥珀橙" in q or "橙色" in q:
        theme_action = {**(theme_action or {}), "accent": "amber"}
        changes.append("切换主题色系为琥珀橙")
    elif "星云紫" in q or "紫色" in q:
        theme_action = {**(theme_action or {}), "accent": "violet"}
        changes.append("切换主题色系为星云紫")

    # 2. 修改标题
    title_match = re.search(r"标题(?:改为|改成|设为|换成)[：:\s「\"']?([^」\"'，。\n]+)", q)
    if title_match:
        new_title = title_match.group(1).strip()
        if new_title:
            next_schema["title"] = new_title
            heading = next((n for n in nodes if n.get("type") == "heading"), None)
            if heading:
                heading["props"]["text"] = new_title
            else:
                nodes.insert(
                    0,
                    {
                        "id": _uid("head"),
                        "type": "heading",
                        "title": "主标题",
                        "span": 12,
                        "props": {
                            "level": "h1",
                            "text": new_title,
                            "subtitle": "",
                            "align": "left",
                        },
                    },
                )
            changes.append(f"将看板标题更新为「{new_title}」")

    # 3. 空白画布快速生成完整分析看板
    if not nodes and any(k in q for k in ("生成", "分析", "总览", "看板", "销售", "趋势", "报表")):
        target_dim = _find_mentioned_field(q, fields) or dim
        target_num = _find_mentioned_field(q, fields, only_numeric=True) or num
        has_num = target_num in numeric_set or not fields
        nodes.extend(
            [
                {
                    "id": _uid("head"),
                    "type": "heading",
                    "title": "看板标题",
                    "span": 12,
                    "props": {
                        "level": "h1",
                        "text": next_schema.get("title") or "经营分析看板",
                        "subtitle": f"基于「{target_dim}」与「{target_num}」自动编排",
                        "align": "left",
                    },
                },
                {
                    "id": _uid("fbar"),
                    "type": "filter-bar",
                    "title": "组合筛选栏",
                    "span": 12,
                    "props": {
                        "items": [
                            {
                                "id": _uid("fi"),
                                "field": target_dim,
                                "label": target_dim,
                                "control": "select",
                                "placeholder": f"全部{target_dim}",
                            }
                        ],
                        "showQueryButton": True,
                        "showResetButton": True,
                    },
                },
                {
                    "id": _uid("kpi"),
                    "type": "metric-card",
                    "title": f"{target_num}合计" if has_num else "记录总数",
                    "span": 6,
                    "props": {
                        "op": "sum" if has_num else "count",
                        "field": target_num if has_num else None,
                        "label": f"{target_num}合计" if has_num else "记录总数",
                        "decimals": 2 if has_num else 0,
                    },
                },
                {
                    "id": _uid("kpi"),
                    "type": "metric-card",
                    "title": "有效记录数",
                    "span": 6,
                    "props": {
                        "op": "count",
                        "field": None,
                        "label": "有效记录数",
                        "decimals": 0,
                    },
                },
                {
                    "id": _uid("chart"),
                    "type": "line-chart" if "趋势" in q else "bar-chart",
                    "title": f"按{target_dim}分析",
                    "span": 12,
                    "props": {
                        "dimension": target_dim,
                        "metric": {
                            "op": "sum" if has_num else "count",
                            "field": target_num if has_num else None,
                            "label": f"{target_num}合计" if has_num else "记录数",
                        },
                        "limit": 12,
                    },
                },
                {
                    "id": _uid("tbl"),
                    "type": "data-table",
                    "title": "数据明细",
                    "span": 12,
                    "props": {
                        "columns": [{"field": c, "label": c} for c in all_names[:8]],
                        "pageSize": 20,
                    },
                },
            ]
        )
        changes.append(f"已围绕「{target_dim}」生成含筛选栏、指标卡、图表与明细表的初始看板")

    # 4. 加粗某列（优先从紧邻「加粗」的子句提取目标字段，避免复合指令误命中其他列）
    if "加粗" in q:
        table_node = next((n for n in nodes if n.get("type") == "data-table"), None)
        if table_node:
            bold_clause = re.search(r"([^，,。；;\n]*加粗[^，,。；;\n]*)", q)
            mentioned = (
                _find_mentioned_field(bold_clause.group(1), fields) if bold_clause else None
            ) or _find_mentioned_field(q, fields)
            target_col = None
            if mentioned:
                target_col = next(
                    (c for c in table_node["props"]["columns"] if c["field"] == mentioned), None
                )
            if not target_col:
                target_col = next(
                    (c for c in table_node["props"]["columns"] if c["field"] in numeric_set),
                    table_node["props"]["columns"][-1],
                )
            target_col["bold"] = True
            changes.append(f"已加粗明细表「{target_col['field']}」列")

    # 5. 增加搜索框 / 关键词搜索（同样优先从紧邻「搜索/关键词」的子句匹配字段）
    if any(k in q for k in ("搜索框", "关键词", "客户搜索", "加搜索", "增加搜索")):
        search_clause = re.search(r"([^，,。；;\n]*(?:搜索|关键词)[^，,。；;\n]*)", q)
        target_field = (
            (_find_mentioned_field(search_clause.group(1), fields) if search_clause else None)
            or _find_mentioned_field(q, fields)
            or dim
        )
        fbar = next((n for n in nodes if n.get("type") == "filter-bar"), None)
        if fbar and not any(it.get("field") == target_field for it in fbar["props"]["items"]):
            fbar["props"]["items"].append(
                {
                    "id": _uid("fi"),
                    "field": target_field,
                    "label": f"{target_field}搜索",
                    "control": "input",
                    "operator": "contains",
                    "placeholder": f"输入{target_field}关键词",
                }
            )
            changes.append(f"已在组合筛选栏追加「{target_field}」关键词搜索")
        else:
            insert_idx = 1 if nodes and nodes[0].get("type") == "heading" else 0
            nodes.insert(
                insert_idx,
                {
                    "id": _uid("search"),
                    "type": "search-input",
                    "title": f"{target_field}搜索",
                    "span": 4,
                    "props": {
                        "field": target_field,
                        "label": f"{target_field}搜索",
                        "placeholder": f"输入{target_field}关键词",
                        "operator": "contains",
                    },
                },
            )
            changes.append(f"已插入独立的「{target_field}搜索」组件")

    # 6. 新增柱状图 / 折线图 / 环形占比
    chart_type = None
    if any(k in q for k in ("柱状图", "条形图")):
        chart_type = "bar-chart"
    elif any(k in q for k in ("折线图", "趋势图")):
        chart_type = "line-chart"
    elif any(k in q for k in ("环形图", "饼图", "占比")):
        chart_type = "pie-chart"
    if chart_type and not (len(changes) == 1 and changes[0].startswith("已围绕")):
        target_dim = _find_mentioned_field(q, fields) or dim
        target_num = _find_mentioned_field(q, fields, only_numeric=True) or num
        has_num = target_num in numeric_set or not fields
        if any(k in q for k in ("改为", "换成", "切换")):
            existing_chart = next(
                (n for n in nodes if n.get("type") in ("line-chart", "bar-chart", "pie-chart")),
                None,
            )
            if existing_chart:
                existing_chart["type"] = chart_type
                if chart_type == "pie-chart":
                    existing_chart["props"] = {
                        "dimension": existing_chart["props"]["dimension"],
                        "metric": existing_chart["props"]["metric"],
                        "donut": True,
                        "limit": 8,
                    }
                elif chart_type == "bar-chart":
                    existing_chart["props"] = {
                        "dimension": existing_chart["props"]["dimension"],
                        "metric": existing_chart["props"]["metric"],
                        "sortDirection": "desc",
                        "limit": 12,
                        "horizontal": "条形" in q,
                    }
                else:
                    existing_chart["props"] = {
                        "dimension": existing_chart["props"]["dimension"],
                        "metric": existing_chart["props"]["metric"],
                        "sortDirection": "asc",
                        "limit": 12,
                        "smooth": True,
                        "area": True,
                    }
                changes.append(f"已将图表切换为「{chart_type}」")
        else:
            props_payload: dict[str, Any] = {
                "dimension": target_dim,
                "metric": {
                    "op": "sum" if has_num else "count",
                    "field": target_num if has_num else None,
                    "label": f"{target_num}合计" if has_num else "记录数",
                },
                "limit": 8 if chart_type == "pie-chart" else 12,
            }
            if chart_type == "pie-chart":
                props_payload["donut"] = True
            nodes.append(
                {
                    "id": _uid("chart"),
                    "type": chart_type,
                    "title": f"{target_dim}分布",
                    "span": 6,
                    "props": props_payload,
                }
            )
            changes.append(f"已新增按「{target_dim}」分组的图表组件")

    # 7. 新增指标卡
    if any(k in q for k in ("指标卡", "加指标", "新增指标")):
        target_num = _find_mentioned_field(q, fields, only_numeric=True)
        op = "sum" if target_num else "count"
        nodes.append(
            {
                "id": _uid("kpi"),
                "type": "metric-card",
                "title": f"{target_num}汇总" if target_num else "总记录数",
                "span": 4,
                "props": {
                    "op": op,
                    "field": target_num,
                    "label": f"{target_num}汇总" if target_num else "总记录数",
                    "decimals": 2 if target_num else 0,
                },
            }
        )
        changes.append("已新增指标卡组件")

    # 8. 新增页面
    if any(k in q for k in ("新建页", "新建一页", "新增页", "新增一页", "加一页", "加一个页")):
        existing_names = {p.get("name") for p in pages}
        idx = len(pages) + 1
        page_name = f"分析页 {idx}"
        while page_name in existing_names:
            idx += 1
            page_name = f"分析页 {idx}"
        pages.append(
            {
                "id": _uid("page"),
                "name": page_name,
                "columns": 12,
                "nodes": [
                    {
                        "id": _uid("head"),
                        "type": "heading",
                        "title": "页标题",
                        "span": 12,
                        "props": {
                            "level": "h2",
                            "text": page_name,
                            "subtitle": "新页面，可拖入组件或继续对话编排",
                            "align": "left",
                        },
                    }
                ],
            }
        )
        changes.append(f"已新增页面「{page_name}」")

    if not changes:
        field_hint = "、".join(all_names[:12]) if all_names else "请先绑定数据集"
        return {
            "clarify": (
                f"暂未识别到明确的看板修改意图，请补充具体需求（如「加粗金额列」「增加客户搜索框」"
                f"「新增按地区柱状图」「切换深色商务蓝主题」）。当前可用字段：{field_hint}"
            )
        }

    return {
        "schema": next_schema,
        "summary": "；".join(changes) + "。",
        "themeAction": theme_action,
    }


async def plan_dashboard_change(
    db: Session,
    user: User,
    *,
    schema: dict[str, Any],
    active_page_id: str | None,
    question: str,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """执行多页看板增量规划并在返回前强制经服务端协议与权限复验。"""
    agent, ai_model = _resolve_agent_and_model(db, user, agent_id)
    fields = _dataset_fields_meta(db, user, schema.get("defaultDatasetId"))

    if ai_model is not None:
        api_key = ""
        if ai_model.api_key_encrypted:
            try:
                api_key = security.decrypt_secret(ai_model.api_key_encrypted)
            except ValueError as exc:
                raise HTTPException(502, "模型密钥解密失败，请联系管理员重新保存模型密钥") from exc
        model_proxy = SimpleNamespace(
            baseUrl=ai_model.base_url,
            model=ai_model.model_name,
            apiKey=api_key,
            keyEnv=ai_model.key_env,
            timeout=ai_model.timeout_seconds,
        )
        context = {
            "protocolVersion": PROTOCOL_VERSION,
            "activePageId": active_page_id,
            "question": question,
            "fields": fields,
            "registeredComponents": [c["type"] for c in COMPONENT_REGISTRY],
            "currentSchema": schema,
            "agent": {
                "name": agent.name if agent else "",
                "systemPrompt": agent.system_prompt if agent else "",
                "knowledge": agent.knowledge_json if agent else [],
                "fieldAliases": agent.field_aliases_json if agent else {},
            },
        }
        # 模型模式异常直接抛 HTTPException，绝不静默回退至离线规则
        raw_reply = await model_client.complete(
            model_proxy,
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
        )
    else:
        raw_reply = _plan_offline(schema, active_page_id, question, fields)

    if raw_reply.get("clarify"):
        return {
            "clarify": str(raw_reply["clarify"]),
            "schema": None,
            "summary": "",
            "themeAction": None,
        }

    candidate = raw_reply.get("schema")
    if not isinstance(candidate, dict):
        return {
            "clarify": "未生成有效的页面协议更新，已保留原草稿，请换一种说法再试。",
            "schema": None,
            "summary": "",
            "themeAction": None,
        }

    parsed, validation = validate_dashboard_schema(candidate, db=db, user=user)
    if not validation.valid or parsed is None:
        reasons = "；".join(issue.message for issue in validation.issues[:3])
        return {
            "clarify": f"生成的页面未通过安全与协议复验（{reasons}），已保留原草稿。",
            "schema": None,
            "summary": "",
            "themeAction": None,
        }

    theme_action = raw_reply.get("themeAction")
    if not isinstance(theme_action, dict):
        theme_action = None

    return {
        "clarify": None,
        "schema": parsed.model_dump(),
        "summary": str(raw_reply.get("summary") or "已按指令更新看板草稿。"),
        "themeAction": theme_action,
    }


def make_conversation_title(question: str) -> str:
    """导出会话标题提炼方法供路由层复用。"""
    return _summarize_title(question)
