"""AI 配置、唯一模型出口隔离、上下文断点与双助手 Agent 内核测试。

全部用例使用真实 PostgreSQL 测试库（``RealDbTestCase``）与无外网测试后端
（``ScriptedTestBackend`` / ``httpx2.MockTransport``），覆盖：
1. T-12：供应商与模型 CRUD、SSRF 私网拦截与白名单、AES-256-GCM 密钥不回显、If-Match 乐观锁、
   三项检测门禁、默认模型切换与禁停用、``GET /models`` 合并推理强度、``model_probe`` 后台任务；
2. T-24：《04 模型与助手 · 模型输入隔离》全部场景（用户原话保留“工资”、平台上下文/注释/报错
   零泄露、工具返回带未开放词被唯一出口拦住记 ``MODEL_INPUT_BLOCKED``、读不到授权状态拦截、
   中途收紧 ``ai_scope_epoch`` 中断并作废旧检查点、75% 上下文压缩、``model_data_level`` 的
   ``none`` / ``aggregates`` 过滤与无出处数字重写拦截、缺失 token 存 ``None`` 不伪造）；
3. T-13：业务对话贯穿全流程（多问题拆解 → 追问 ``waiting_user`` → 回答生成口径确认并唤醒 →
   独立问题继续回答 + 缺关系建待办 ``waiting_admin`` → 管理员确认关系唤醒 → 核对通过产出草稿
   与完整 ``data-*`` 事件流、模型停用 ``MODEL_UNAVAILABLE`` 断点重试、取消响应）；
4. T-15：数据源助手（管理会话）边界验证（仅看 ``ai_view``、无确认/改开放范围工具、候选关系仅
   登记待确认、``probe_relation`` 统计写管理侧且模型仅收到“已完成”、失权自动取消）。
"""

from __future__ import annotations

import json
import time
from unittest import mock
from uuid import uuid4

import httpx2
from django.test import Client, override_settings

from tao import bootstrap
from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser
from tao.agent import business as business_agent
from tao.agent import context as ctx_mod
from tao.agent import outbound
from tao.agent import source_helper as helper_agent
from tao.agent.outbound import (
    AiScopeChanged,
    CatalogFragment,
    ModelGateway,
    ModelUsage,
    OutboundRequest,
    OutboundResponse,
    ScriptedTestBackend,
    ToolCallSpec,
    ToolResultFragment,
    UserUtteranceFragment,
    fetch_models_remote,
    sanitize_query_result_for_model,
    use_test_backend,
)
from tao.aiconfig import service as aiconfig_service
from tao.aiconfig.models import ModelCall, ModelEntry, ModelProvider
from tao.aiconfig.service import RemoteModelSpec
from tao.audit.models import AuditLog
from tao.boards.models import BoardDraft, CaliberConfirmation
from tao.catalog import decisions as catalog_decisions
from tao.catalog import policy as catalog_policy
from tao.catalog import structure as catalog_structure
from tao.catalog.ai_view import load_ai_catalog
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    SourceGrant,
)
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, new_uuid
from tao.common.passwords import hash_password
from tao.conversations.models import (
    AdminRequest,
    AgentCheckpoint,
    Clarification,
    Message,
    QuestionItem,
)
from tao.definitions.analysis import ANALYSIS_SCHEMA
from tao.definitions.page import PAGE_SCHEMA
from tao.query.types import ColumnInfo, MatchStats, QueryResult
from tao.sources.models import DataSource, SourceFileContent, SourceFileVersion
from tao.sources.structure import RawField, RawStructure, RawTable
from tao.tasks import registry as task_registry
from tao.tasks.models import Task, TaskEvent
from tao.worker.jobs import agent_turn, model_probe
from tao.worker.loop import Worker
from tests.support import RealDbTestCase

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)


def _make_user(login_name: str, *, role: str = "member", **extra) -> UserAccount:
    extra.setdefault("display_name", login_name)
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=DIGEST, role=role, **extra
    )


def _send(client: Client, method: str, path: str, body=None, **headers):
    kwargs: dict = {"headers": {"X-Real-IP": "10.0.0.1", **headers}}
    if body is not None:
        kwargs["data"] = json.dumps(body, ensure_ascii=False)
        kwargs["content_type"] = "application/json"
    return getattr(client, method)(API + path, **kwargs)


def _login(client: Client, login_name: str) -> None:
    resp = _send(client, "post", "/session", {"login_name": login_name, "password": PASSWORD})
    assert resp.status_code == 200, resp.content


def _make_ready_model(
    admin: UserAccount,
    *,
    provider_name: str = "prov-main",
    model_name: str = "tao-llm-1",
    context_window: int | None = 10000,
    is_default: bool = True,
    is_enabled: bool = True,
    provider_enabled: bool = True,
    reasoning_levels: list[str] | None = None,
) -> tuple[ModelProvider, ModelEntry]:
    provider = ModelProvider.objects.create(
        name=provider_name,
        protocol="openai_compatible",
        base_url="https://api.example.com/v1",
        is_enabled=provider_enabled,
        default_effort="medium",
        created_id=admin.id,
    )
    entry = ModelEntry.objects.create(
        provider=provider,
        model_name=model_name,
        display_name=model_name,
        is_enabled=is_enabled,
        is_default=is_default,
        context_window=context_window,
        reasoning_levels=reasoning_levels if reasoning_levels is not None else ["low", "medium"],
        chat_check="passed",
        tools_check="passed",
        structured_check="passed",
    )
    return provider, entry


def _make_hr_and_sales_source(
    admin: UserAccount,
    member: UserAccount,
    *,
    name: str = "企业销售与人事库",
    ai_open_tables: tuple[str, ...] = ("employees", "orders", "payments", "refunds"),
    unopen_fields: tuple[tuple[str, str], ...] = (("employees", "salary"),),
    model_data_level: str = "none",
    scope: str = "platform",
    owner: UserAccount | None = None,
) -> tuple[DataSource, dict[str, CatalogTable], dict[tuple[str, str], CatalogField]]:
    """构建带敏感字段（员工表“工资”）与销售三表（订单、支付、退款）的测试来源。"""
    source = DataSource.objects.create(
        name=name,
        kind="postgresql" if scope == "platform" else "csv",
        scope=scope,
        owner_id=owner.id if owner is not None else None,
        status="draft",
        model_data_level=model_data_level,
        created_id=admin.id,
    )
    raw = RawStructure(
        tables=(
            RawTable(
                schema="hr",
                name="employees",
                display_name="员工",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("name", "text", "varchar(64)", nullable=False),
                    RawField("department", "text", "varchar(64)"),
                    RawField(
                        "bonus",
                        "decimal",
                        "numeric(12,2)",
                        precision=12,
                        scale=2,
                        comment="由工资汇总计算得到",
                    ),
                    RawField(
                        "salary",
                        "decimal",
                        "numeric(12,2)",
                        precision=12,
                        scale=2,
                        comment="员工月度工资",
                    ),
                ),
            ),
            RawTable(
                schema="sales",
                name="orders",
                display_name="订单",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("region", "text", "varchar(32)", nullable=False),
                    RawField("ordered_at", "datetime", "timestamptz", time_basis="business"),
                    RawField("due_amount", "decimal", "numeric(12,2)", precision=12, scale=2),
                ),
            ),
            RawTable(
                schema="sales",
                name="payments",
                display_name="支付",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("order_id", "integer", "bigint", nullable=False),
                    RawField("paid_at", "datetime", "timestamptz", time_basis="business"),
                    RawField("paid_amount", "decimal", "numeric(12,2)", precision=12, scale=2),
                ),
            ),
            RawTable(
                schema="sales",
                name="refunds",
                display_name="退款",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("payment_id", "integer", "bigint", nullable=False),
                    RawField("refunded_at", "datetime", "timestamptz", time_basis="business"),
                    RawField("refund_amount", "decimal", "numeric(12,2)", precision=12, scale=2),
                ),
            ),
        )
    )
    reg = catalog_structure.register(source.id, raw)
    if scope == "personal":
        fv = SourceFileVersion.objects.create(
            source_id=source.id,
            version_no=1,
            original_name=f"{name}.csv",
            format="csv",
            size_bytes=128,
            sha256="0" * 64,
            structure_id=reg.structure_id,
            status="ready",
            uploaded_id=owner.id if owner is not None else admin.id,
        )
        SourceFileContent.objects.create(
            file_version_id=fv.id,
            storage_key=f"test/{fv.id}.csv",
            parsed_key=f"test/{fv.id}.parquet",
        )
        DataSource.objects.filter(id=source.id).update(
            status="active", current_file_version_id=fv.id
        )
    else:
        DataSource.objects.filter(id=source.id).update(status="active")

    tables = {t.physical_name: t for t in CatalogTable.objects.filter(source_id=source.id)}
    fields = {
        (f.table.physical_name, f.physical_name): f
        for f in CatalogField.objects.select_related("table").filter(table__source_id=source.id)
    }
    display_names = {
        ("employees", "id"): "员工编号",
        ("employees", "name"): "姓名",
        ("employees", "department"): "部门",
        ("employees", "bonus"): "奖金",
        ("employees", "salary"): "工资",
        ("orders", "id"): "订单号",
        ("orders", "region"): "大区",
        ("orders", "ordered_at"): "下单时间",
        ("orders", "due_amount"): "应收金额",
        ("payments", "id"): "支付单号",
        ("payments", "order_id"): "订单号",
        ("payments", "paid_at"): "支付时间",
        ("payments", "paid_amount"): "支付金额",
        ("refunds", "id"): "退款单号",
        ("refunds", "payment_id"): "支付单号",
        ("refunds", "refunded_at"): "退款时间",
        ("refunds", "refund_amount"): "退款金额",
    }
    for key, disp in display_names.items():
        CatalogField.objects.filter(id=fields[key].id).update(display_name=disp)
    fields = {
        (f.table.physical_name, f.physical_name): f
        for f in CatalogField.objects.select_related("table").filter(table__source_id=source.id)
    }

    # 为每张表登记并确认主业务标识（id），使计划可通过核对依据校验
    for t in tables.values():
        id_field = fields[(t.physical_name, "id")]
        bk = BusinessKey.objects.create(table=t, kind="identity", origin="declared")
        BusinessKeyField.objects.create(business_key=bk, position=1, field=id_field)
        BusinessKeyConfirmation.objects.create(
            business_key=bk,
            structure_id=reg.structure_id,
            table_id=t.id,
            kind="identity",
            status="confirmed",
            basis="manual",
            evidence={"rows": 100, "unique": True, "empty_rows": 0},
            decided=admin,
        )

    unopen_set = set(unopen_fields)
    for t_name, t in tables.items():
        if t_name in ai_open_tables:
            CatalogTable.objects.filter(id=t.id).update(
                is_open=True, ai_visible=True, allow_detail=True, allow_sampling=True
            )
            for (ft_name, f_name), f in fields.items():
                if ft_name != t_name:
                    continue
                is_allowed = (ft_name, f_name) not in unopen_set
                CatalogField.objects.filter(id=f.id).update(
                    is_open=is_allowed, ai_visible=is_allowed
                )
        elif scope == "personal":
            # 个人文件对本人始终开放但默认不允许 AI 使用
            CatalogTable.objects.filter(id=t.id).update(
                is_open=True, ai_visible=False, allow_detail=True, allow_sampling=True
            )
            CatalogField.objects.filter(table_id=t.id).update(is_open=True, ai_visible=False)

    if scope == "platform":
        SourceGrant.objects.create(source_id=source.id, user_id=member.id, granted_id=admin.id)
    return DataSource.objects.get(id=source.id), tables, fields


def _platform_text_dump(req: OutboundRequest) -> str:
    """提取模型请求里所有平台组装内容（排除用户原话），用于严格断言零泄露。"""
    parts = [req.system_prompt]
    for tool in req.tools:
        parts.append(tool.name)
        parts.append(tool.description)
        parts.append(json.dumps(tool.parameters_json_schema, ensure_ascii=False))
    for msg in req.messages:
        if msg.is_user_verbatim:
            continue
        if msg.text:
            parts.append(msg.text)
        if msg.tool_payload is not None:
            parts.append(json.dumps(msg.tool_payload, ensure_ascii=False))
    return "\n".join(parts)


# ========================================================================
# 1. AI 配置接口、SSRF 防护、三项检测门禁与 model_probe 任务
# ========================================================================
class AiConfigAndProbeTests(RealDbTestCase):
    """覆盖 T-12：供应商/模型配置、SSRF 拦截、密钥保护、检测门禁与 model_probe 任务。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bootstrap.register_all()

    def setUp(self):
        self.admin = _make_user("ai_admin", role="admin")
        self.member = _make_user("ai_member", role="member")
        self.admin_client = Client()
        self.member_client = Client()
        _login(self.admin_client, self.admin.login_name)
        _login(self.member_client, self.member.login_name)

        prev_probe = task_registry.get("model_probe")
        task_registry.register("model_probe", model_probe.handle)
        self.addCleanup(
            lambda: task_registry.register("model_probe", prev_probe) if prev_probe else None
        )

    def test_provider_crud_secret_masking_and_if_match(self):
        # 普通成员访问管理接口返回 403
        r_forbid = _send(self.member_client, "get", "/admin/model-providers")
        self.assertEqual(r_forbid.status_code, 403)

        secret_key = "sk-super-secret-do-not-leak-9999"
        r_create = _send(
            self.admin_client,
            "post",
            "/admin/model-providers",
            {
                "name": "OpenAI 官方",
                "protocol": "openai_compatible",
                "base_url": "https://api.openai.com/v1",
                "api_key": secret_key,
                "is_enabled": True,
                "default_effort": "medium",
            },
        )
        self.assertEqual(r_create.status_code, 201, r_create.content)
        self.assertEqual(r_create.headers.get("ETag"), '"1"')
        data = r_create.json()
        self.assertTrue(data["has_key"])
        self.assertEqual(data["revision"], 1)
        self.assertNotIn(secret_key, r_create.content.decode("utf-8"))

        # 审计日志绝不含明文密钥
        for entry in AuditLog.objects.all():
            self.assertNotIn(secret_key, json.dumps(entry.detail, ensure_ascii=False))

        # 平台库加密存储且凭供应商 UUID AAD 正确解密
        prov_uuid = decode_id("provider", data["id"])
        cfg = aiconfig_service.get_provider_for_outbound(prov_uuid)
        self.assertEqual(cfg.api_key, secret_key)
        self.assertNotIn(secret_key, repr(cfg))

        # 名称重复返回 409
        r_dup = _send(
            self.admin_client,
            "post",
            "/admin/model-providers",
            {
                "name": "OpenAI 官方",
                "protocol": "openai_compatible",
                "base_url": "https://api.openai.com/v1",
            },
        )
        self.assertEqual(r_dup.status_code, 409)

        # PATCH 缺少 If-Match 返回 428，版本不符返回 412
        r_no_match = _send(
            self.admin_client,
            "patch",
            f"/admin/model-providers/{data['id']}",
            {"default_effort": "high"},
        )
        self.assertEqual(r_no_match.status_code, 428)

        r_bad_match = _send(
            self.admin_client,
            "patch",
            f"/admin/model-providers/{data['id']}",
            {"default_effort": "high"},
            **{"If-Match": '"99"'},
        )
        self.assertEqual(r_bad_match.status_code, 412)

        r_ok = _send(
            self.admin_client,
            "patch",
            f"/admin/model-providers/{data['id']}",
            {"default_effort": "high", "api_key": "sk-rotated-key-8888"},
            **{"If-Match": '"1"'},
        )
        self.assertEqual(r_ok.status_code, 200, r_ok.content)
        self.assertEqual(r_ok.headers.get("ETag"), '"2"')
        self.assertEqual(r_ok.json()["revision"], 2)
        self.assertNotIn("sk-rotated-key-8888", r_ok.content.decode("utf-8"))
        self.assertEqual(
            aiconfig_service.get_provider_for_outbound(prov_uuid).api_key,
            "sk-rotated-key-8888",
        )

    def test_ssrf_private_hosts_blocked_and_allowlist_honored(self):
        blocked_urls = [
            "http://127.0.0.1:8080/v1",
            "http://localhost:11434/v1",
            "http://10.0.0.12:8000/v1",
            "http://192.168.1.50/v1",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]:8000/v1",
            "http://ollama:11434/v1",
            "https://user:pass@api.example.com/v1",
            "ftp://api.example.com/v1",
        ]
        for idx, bad_url in enumerate(blocked_urls):
            resp = _send(
                self.admin_client,
                "post",
                "/admin/model-providers",
                {
                    "name": f"bad-{idx}",
                    "protocol": "openai_compatible",
                    "base_url": bad_url,
                },
            )
            self.assertEqual(resp.status_code, 422, f"期望拦截 {bad_url}，实际 {resp.status_code}")

        with override_settings(TAO_MODEL_PRIVATE_HOSTS=["127.0.0.1", "ollama", "10.0.0.0/8"]):
            for idx, ok_url in enumerate(
                ("http://127.0.0.1:8080/v1", "http://ollama:11434/v1", "http://10.1.2.3/v1")
            ):
                resp = _send(
                    self.admin_client,
                    "post",
                    "/admin/model-providers",
                    {
                        "name": f"priv-ok-{idx}",
                        "protocol": "openai_compatible",
                        "base_url": ok_url,
                    },
                )
                self.assertEqual(resp.status_code, 201, f"白名单应放行 {ok_url}: {resp.content}")

    def test_model_check_gates_default_switching_and_list_models(self):
        p1 = _send(
            self.admin_client,
            "post",
            "/admin/model-providers",
            {
                "name": "主供应商",
                "protocol": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "is_enabled": True,
                "default_effort": "medium",
            },
        ).json()
        m1 = _send(
            self.admin_client,
            "post",
            f"/admin/model-providers/{p1['id']}/models",
            {
                "model_name": "m-alpha",
                "display_name": "Alpha",
                "context_window": 32000,
                "reasoning_levels": ["low", "medium", "high"],
            },
        )
        self.assertEqual(m1.status_code, 201)
        m1_id = m1.json()["id"]

        # 重复添加同名模型返回 409
        m1_dup = _send(
            self.admin_client,
            "post",
            f"/admin/model-providers/{p1['id']}/models",
            {"model_name": "m-alpha"},
        )
        self.assertEqual(m1_dup.status_code, 409)

        # 未检测前不能启用（409）也不能设为默认（409）
        self.assertEqual(
            _send(
                self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_enabled": True}
            ).status_code,
            409,
        )
        self.assertEqual(
            _send(
                self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_default": True}
            ).status_code,
            409,
        )

        # 通过 tools 与 structured 但 chat 失败：可启用，但仍不能设为默认
        m1_uuid = decode_id("model", m1_id)
        aiconfig_service.record_model_checks(
            m1_uuid,
            chat="failed",
            tools="passed",
            structured="passed",
            latency_ms=50,
            error_code="E",
        )
        self.assertEqual(
            _send(
                self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_default": True}
            ).status_code,
            409,
        )
        r_en = _send(self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_enabled": True})
        self.assertEqual(r_en.status_code, 200)
        self.assertTrue(r_en.json()["is_enabled"])

        # 三项全通过后可设为默认
        aiconfig_service.record_model_checks(
            m1_uuid,
            chat="passed",
            tools="passed",
            structured="passed",
            latency_ms=42,
            error_code=None,
        )
        r_def = _send(self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_default": True})
        self.assertEqual(r_def.status_code, 200)
        self.assertTrue(r_def.json()["is_default"])

        # 不能直接停用默认模型（409），也不能直接停用默认模型所在的供应商（409）
        self.assertEqual(
            _send(
                self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_enabled": False}
            ).status_code,
            409,
        )
        self.assertEqual(
            _send(
                self.admin_client,
                "patch",
                f"/admin/model-providers/{p1['id']}",
                {"is_enabled": False},
                **{"If-Match": '"1"'},
            ).status_code,
            409,
        )

        # 添加第二个模型并设为默认，原默认自动取消
        m2 = _send(
            self.admin_client,
            "post",
            f"/admin/model-providers/{p1['id']}/models",
            {"model_name": "m-beta", "display_name": "Beta"},
        ).json()
        aiconfig_service.record_model_checks(
            decode_id("model", m2["id"]),
            chat="passed",
            tools="passed",
            structured="passed",
            latency_ms=30,
            error_code=None,
        )
        r_def2 = _send(
            self.admin_client, "patch", f"/admin/models/{m2['id']}", {"is_default": True}
        )
        self.assertEqual(r_def2.status_code, 200)
        self.assertTrue(r_def2.json()["is_default"])
        self.assertFalse(ModelEntry.objects.get(id=m1_uuid).is_default)

        # GET /models 仅返回模型和供应商均启用的模型，并合并供应商 default_effort
        listed = _send(self.member_client, "get", "/models")
        self.assertEqual(listed.status_code, 200)
        items = listed.json()["items"]
        self.assertEqual(len(items), 2)
        self.assertIsNone(listed.json()["next_cursor"])
        beta_opt = next(x for x in items if x["display_name"] == "Beta")
        self.assertTrue(beta_opt["is_default"])
        self.assertEqual(beta_opt["default_effort"], "medium")

        # 禁用非默认模型后不再出现在 GET /models
        self.assertEqual(
            _send(
                self.admin_client, "patch", f"/admin/models/{m1_id}", {"is_enabled": False}
            ).status_code,
            200,
        )
        listed2 = _send(self.member_client, "get", "/models").json()["items"]
        self.assertEqual([x["display_name"] for x in listed2], ["Beta"])

    def test_model_probe_fetch_models_and_capability_checks_worker_job(self):
        p = _send(
            self.admin_client,
            "post",
            "/admin/model-providers",
            {
                "name": "探测供应商",
                "protocol": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-probe",
                "is_enabled": False,
            },
        ).json()
        # 预先存在一个已配置展示名的模型，验证拉取不会覆盖已有配置
        existing = _send(
            self.admin_client,
            "post",
            f"/admin/model-providers/{p['id']}/models",
            {"model_name": "gpt-existing", "display_name": "自定义显示名"},
        ).json()

        backend = ScriptedTestBackend(
            remote_models=[
                RemoteModelSpec("gpt-existing", "远端覆盖名", 128000),
                RemoteModelSpec("gpt-new-1", "新模型一", 64000),
            ],
            check_behavior={"chat": "passed", "tools": "passed", "structured": "failed"},
        )

        # 1. 拉取模型列表（202 -> Worker 执行）
        r_fetch = _send(self.admin_client, "post", f"/admin/model-providers/{p['id']}/fetch-models")
        self.assertEqual(r_fetch.status_code, 202)
        fetch_tid = decode_id("task", r_fetch.json()["task_id"])

        with use_test_backend(backend):
            worker = Worker(worker_id="w-probe", verify_bootstrap=False, register_jobs=False)
            self.assertTrue(worker.run_once())

        fetch_task = Task.objects.get(id=fetch_tid)
        self.assertEqual(fetch_task.status, "finished")
        self.assertEqual(fetch_task.result["added"], 1)
        self.assertEqual(fetch_task.result["total"], 2)

        prov_row = ModelProvider.objects.get(id=decode_id("provider", p["id"]))
        self.assertIsNotNone(prov_row.models_fetched_at)
        self.assertEqual(
            ModelEntry.objects.get(id=decode_id("model", existing["id"])).display_name,
            "自定义显示名",
        )
        new_entry = ModelEntry.objects.get(provider=prov_row, model_name="gpt-new-1")
        self.assertFalse(new_entry.is_enabled)
        self.assertEqual(new_entry.context_window, 64000)

        # 2. 能力检测（未启用模型也可检测；structured 失败导致不能启用）
        new_ref = encode_id("model", new_entry.id)
        r_chk = _send(self.admin_client, "post", f"/admin/models/{new_ref}/checks")
        self.assertEqual(r_chk.status_code, 202)
        chk_tid = decode_id("task", r_chk.json()["task_id"])

        with use_test_backend(backend):
            self.assertTrue(worker.run_once())

        chk_task = Task.objects.get(id=chk_tid)
        self.assertEqual(chk_task.status, "finished")
        new_entry.refresh_from_db()
        self.assertEqual(new_entry.chat_check, "passed")
        self.assertEqual(new_entry.tools_check, "passed")
        self.assertEqual(new_entry.structured_check, "failed")
        self.assertEqual(new_entry.check_error_code, "STRUCTURED_OUTPUT_FAILED")
        self.assertIsNotNone(new_entry.checked_at)
        self.assertEqual(
            ModelCall.objects.filter(task_id=chk_tid, purpose="capability_check").count(), 3
        )
        self.assertEqual(
            _send(
                self.admin_client, "patch", f"/admin/models/{new_ref}", {"is_enabled": True}
            ).status_code,
            409,
        )

        # 3. 验证 fetch_models_remote 真实走 httpx2.MockTransport 解析 OpenAI 响应格式
        def _mock_handler(request: httpx2.Request) -> httpx2.Response:
            self.assertEqual(request.headers.get("Authorization"), "Bearer sk-probe")
            return httpx2.Response(
                200,
                json={"data": [{"id": "m-http-1", "context_window": 16384}]},
            )

        cfg = aiconfig_service.get_provider_for_outbound(prov_row.id)
        specs = fetch_models_remote(cfg, transport=httpx2.MockTransport(_mock_handler))
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0].model_name, "m-http-1")
        self.assertEqual(specs[0].context_window, 16384)


# ========================================================================
# 2. 模型输入隔离全场景（T-24）
# ========================================================================
class ModelInputIsolationTests(RealDbTestCase):
    def test_visible_provider_notes_only(self):
        from tao.agent.outbound import _public_notes

        self.assertEqual(
            _public_notes(
                "gemini",
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "正文"},
                                    {
                                        "thought": True,
                                        "text": "公开摘要",
                                        "thoughtSignature": "secret",
                                    },
                                ]
                            }
                        }
                    ]
                },
            ),
            ("公开摘要",),
        )
        self.assertEqual(
            _public_notes(
                "anthropic_messages",
                {
                    "content": [
                        {
                            "type": "thinking",
                            "thinking": "第一段。\n第二段。",
                            "signature": "secret",
                        },
                        {"type": "redacted_thinking", "data": "secret"},
                    ]
                },
            ),
            ("第一段。\n第二段。",),
        )
        self.assertEqual(
            _public_notes(
                "openai_compatible",
                {
                    "choices": [
                        {
                            "message": {
                                "reasoning_content": "secret",
                                "reasoning": "secret",
                                "reasoning_details": [
                                    {"type": "reasoning.summary", "summary": "公开说明"}
                                ],
                            }
                        }
                    ]
                },
            ),
            ("公开说明",),
        )

    """完整覆盖《04 模型与助手 · 模型输入隔离》全部场景与出口双层拦截。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bootstrap.register_all()

    def setUp(self):
        self.admin = _make_user("iso_admin", role="admin")
        self.member = _make_user("iso_member", role="member")
        self.admin_client = Client()
        self.member_client = Client()
        _login(self.admin_client, self.admin.login_name)
        _login(self.member_client, self.member.login_name)
        self.provider, self.model_entry = _make_ready_model(self.admin)
        self.source, self.tables, self.fields = _make_hr_and_sales_source(self.admin, self.member)

        prev_b = task_registry.get("business_turn")
        prev_a = task_registry.get("admin_turn")
        task_registry.register("business_turn", agent_turn.handle_business_turn)
        task_registry.register("admin_turn", agent_turn.handle_admin_turn)
        self.addCleanup(
            lambda: (
                task_registry.register("business_turn", prev_b) if prev_b else None,
                task_registry.register("admin_turn", prev_a) if prev_a else None,
            )
        )

    def test_unopen_salary_user_verbatim_preserved_and_zero_platform_leak(self):
        # 场景 1 & 2：问“工资”与问不存在的字段得到相同回答；用户原话保留“工资”，平台上下文零“工资”且含“工资”的注释被扣下
        backend = ScriptedTestBackend(
            turn_responses=[
                # 首次请求：先搜索目录“工资”
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id="tc_s1",
                            tool_name="search_catalog",
                            args={"query": "工资"},
                        ),
                    ),
                    usage=ModelUsage(input_tokens=100, cached_tokens=None, output_tokens=15),
                ),
                # 第二步回答
                OutboundResponse(
                    text="没有找到可用的数据",
                    usage=ModelUsage(input_tokens=130, cached_tokens=50, output_tokens=12),
                ),
                # 第二个会话问不存在的字段
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id="tc_s2",
                            tool_name="search_catalog",
                            args={"query": "火星编号"},
                        ),
                    ),
                    usage=ModelUsage(input_tokens=90, cached_tokens=None, output_tokens=12),
                ),
                OutboundResponse(
                    text="没有找到可用的数据",
                    usage=ModelUsage(input_tokens=120, cached_tokens=None, output_tokens=12),
                ),
            ]
        )

        # 会话 A：询问未开放字段“工资”
        r1 = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "查一下张三的工资",
            },
        )
        self.assertEqual(r1.status_code, 201)
        conv1_id = decode_id("conversation", r1.json()["conversation_id"])
        task1_id = decode_id("task", r1.json()["task_id"])

        with use_test_backend(backend):
            worker = Worker(worker_id="w-iso", verify_bootstrap=False, register_jobs=False)
            self.assertTrue(worker.run_once())

        self.assertEqual(Task.objects.get(id=task1_id).status, "finished")
        self.assertEqual(len(backend.recorded_requests), 2)

        # 核对模型收到的全部请求：用户原话保留“工资”，所有平台内容（含 bonus 注释与 tool return）零“工资”/“salary”
        for req in backend.recorded_requests:
            user_texts = [m.text for m in req.messages if m.is_user_verbatim]
            self.assertIn("查一下张三的工资", user_texts)
            platform_blob = _platform_text_dump(req)
            self.assertNotIn("工资", platform_blob)
            self.assertNotIn("salary", platform_blob.lower())
            # bonus 字段本身仍在目录里，只是“由工资汇总计算得到”的注释已被扣下
            self.assertIn("奖金", platform_blob)

        # 检查缺失 cached_tokens 存为 None（首条记录 cached_tokens=None，绝不伪造成 0）
        calls = list(ModelCall.objects.filter(task_id=task1_id).order_by("started_at"))
        self.assertEqual(len(calls), 2)
        self.assertIsNone(calls[0].cached_tokens)
        self.assertEqual(calls[1].cached_tokens, 50)

        # 会话 B：问一个根本不存在的字段，助手回答与“工资”完全一致
        r2 = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "查一下张三的火星编号",
            },
        )
        self.assertEqual(r2.status_code, 201)
        conv2_id = decode_id("conversation", r2.json()["conversation_id"])
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())

        a1 = Message.objects.filter(conversation_id=conv1_id, role="assistant").first()
        a2 = Message.objects.filter(conversation_id=conv2_id, role="assistant").first()
        t1 = [p["text"] for p in a1.parts if p.get("type") == "text"]
        t2 = [p["text"] for p in a2.parts if p.get("type") == "text"]
        self.assertEqual(t1, ["没有找到可用的数据"])
        self.assertEqual(t1, t2)

    def test_empty_ai_scope_blocks_before_calling_model(self):
        # 未配置的平台来源与刚上传的个人文件均默认无 AI 范围 -> 任务以 AI_SCOPE_EMPTY 失败，零模型调用
        personal_src, _, _ = _make_hr_and_sales_source(
            self.admin,
            self.member,
            name="个人销售表",
            ai_open_tables=(),
            scope="personal",
            owner=self.member,
        )
        backend = ScriptedTestBackend()
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", personal_src.id),
                "client_message_id": str(uuid4()),
                "text": "看看总金额",
            },
        )
        self.assertEqual(r.status_code, 201)
        tid = decode_id("task", r.json()["task_id"])

        with use_test_backend(backend):
            worker = Worker(worker_id="w-empty", verify_bootstrap=False, register_jobs=False)
            self.assertTrue(worker.run_once())

        task = Task.objects.get(id=tid)
        self.assertEqual(task.status, "failed")
        self.assertEqual(task.error_code, "AI_SCOPE_EMPTY")
        self.assertEqual(len(backend.recorded_requests), 0)
        self.assertEqual(ModelCall.objects.count(), 0)

    def test_gateway_blocks_leaked_tool_result_unregistered_fragment_and_auth_error(self):
        backend = ScriptedTestBackend()
        gw = ModelGateway(backend=backend)
        resolved = aiconfig_service.resolve_effective_model(self.model_entry.id)
        assert resolved is not None
        dummy_task = Task.objects.create(
            kind="model_probe",
            created_id=self.admin.id,
            source_id=self.source.id,
            status="running",
        )

        # 1. 工具返回携带未开放字段名“工资”或“salary” -> 拦截不发送并记 MODEL_INPUT_BLOCKED
        for bad_payload in (
            {"message": "找到工资列"},
            {"error": "column salary does not exist"},
        ):
            with self.assertRaises(Problem) as ctx:
                gw.invoke(
                    task_id=dummy_task.id,
                    model=resolved,
                    source_id=self.source.id,
                    user_id=self.member.id,
                    include_pending_relations=False,
                    system_prompt="系统提示",
                    fragments=[
                        CatalogFragment(),
                        UserUtteranceFragment("查一下张三的工资"),
                        ToolResultFragment(
                            tool_name="search_catalog",
                            tool_call_id="tc_leak",
                            payload=bad_payload,
                        ),
                    ],
                )
            self.assertEqual(ctx.exception.code, "MODEL_INPUT_BLOCKED")
        self.assertEqual(len(backend.recorded_requests), 0)
        self.assertEqual(
            ModelCall.objects.filter(
                task_id=dummy_task.id, status="blocked", error_code="MODEL_INPUT_BLOCKED"
            ).count(),
            2,
        )
        # 审计日志记拦截原因但不泄露被拦词
        blocked_audits = list(AuditLog.objects.filter(action="model.input_blocked"))
        self.assertEqual(len(blocked_audits), 2)
        for a in blocked_audits:
            self.assertNotIn("工资", json.dumps(a.detail, ensure_ascii=False))
            self.assertNotIn("salary", json.dumps(a.detail, ensure_ascii=False).lower())

        # 2. 工具返回自由文本（非 dict）或未登记片段 -> 拦截
        with self.assertRaises(Problem) as ctx:
            gw.invoke(
                task_id=dummy_task.id,
                model=resolved,
                source_id=self.source.id,
                user_id=self.member.id,
                include_pending_relations=False,
                system_prompt="系统提示",
                fragments=["raw untrusted string"],  # type: ignore[list-item]
            )
        self.assertEqual(ctx.exception.code, "MODEL_INPUT_BLOCKED")
        self.assertEqual(len(backend.recorded_requests), 0)

        # 3. 授权状态读取失败 -> 不发送并记 MODEL_INPUT_BLOCKED
        with mock.patch(
            "tao.catalog.ai_view.load_ai_catalog", side_effect=RuntimeError("db unreachable")
        ):
            with self.assertRaises(Problem) as ctx:
                gw.invoke(
                    task_id=dummy_task.id,
                    model=resolved,
                    source_id=self.source.id,
                    user_id=self.member.id,
                    include_pending_relations=False,
                    system_prompt="系统提示",
                    fragments=[UserUtteranceFragment("你好")],
                )
            self.assertEqual(ctx.exception.code, "MODEL_INPUT_BLOCKED")
        self.assertEqual(len(backend.recorded_requests), 0)

    def test_scope_tightening_invalidates_checkpoint_and_discards_inflight_reply(self):
        # 先把 salary 临时开放给 AI，模拟曾讨论过它并落断点，随后管理员收回授权（ai_scope_epoch 递增）
        emp_t = self.tables["employees"]
        salary_f = self.fields[("employees", "salary")]
        CatalogField.objects.filter(id=salary_f.id).update(is_open=True, ai_visible=True)

        # 场景 A：断点在 epoch=1 保存了旧助手回复与工具结果；收回授权到 epoch=2 后整体作废并保留用户原话
        cat_before = load_ai_catalog(self.source.id, user_id=self.member.id)
        old_epoch = cat_before.ai_scope_epoch

        # 通过 policy 收回 salary 的 AI 权限，触发 ai_scope_epoch + 1
        admin_actor = CurrentUser(
            id=self.admin.id,
            login_name=self.admin.login_name,
            display_name=self.admin.display_name,
            role="admin",
            session_epoch=self.admin.session_epoch,
        )
        open_emp_fids = [
            f.id for (tn, fn), f in self.fields.items() if tn == "employees" and fn != "salary"
        ]
        src_now = DataSource.objects.get(id=self.source.id)
        catalog_policy.replace_access_policy(
            admin_actor,
            self.source.id,
            user_ids=[self.member.id],
            tables=[
                {
                    "table_id": emp_t.id,
                    "is_open": True,
                    "allow_detail": True,
                    "allow_sampling": True,
                    "ai_visible": True,
                    "open_field_ids": open_emp_fids,
                    "ai_field_ids": open_emp_fids,
                }
            ],
            expected_version=src_now.row_version,
            ai_disclosure_acknowledged=True,
        )
        cat_after = load_ai_catalog(self.source.id, user_id=self.member.id)
        self.assertGreater(cat_after.ai_scope_epoch, old_epoch)

        salary_ref = encode_id("field", salary_f.id)
        name_ref = encode_id("field", self.fields[("employees", "name")].id)
        stale_cp = ctx_mod.CheckpointState(
            conversation_id=new_uuid(),
            task_id=new_uuid(),
            lease_no=1,
            step_no=3,
            model_messages=[
                ctx_mod.serialize_user_turn("查看工资和姓名", 1),
                ctx_mod.serialize_assistant_turn("旧助手回复：包含历史工资分析"),
                ctx_mod.serialize_tool_result("search_catalog", "tc_old", {"found": salary_ref}),
            ],
            context_refs=[salary_ref, name_ref],
            ai_scope_epoch=old_epoch,
            pending_calls=[],
            consumed_seq=1,
            grant_epoch=cat_before.grant_epoch,
            structure_id=cat_before.structure_id,
            draft_revision=1,
            context_tokens=500,
        )
        rebuilt = ctx_mod.reconcile_checkpoint(
            stale_cp,
            catalog=cat_after,
            user_messages=[ctx_mod.UserMessageRecord(seq=1, text="查看工资和姓名")],
            questions=[],
            calibers=[
                {"id": "cb_bad", "field_ref": salary_ref},
                {"id": "cb_ok", "field_ref": name_ref},
            ],
            draft_summary={
                "revision": 1,
                "plans": [
                    {"id": "pl_bad", "field_refs": [salary_ref]},
                    {"id": "pl_ok", "field_refs": [name_ref]},
                ],
                "widgets": [
                    {"id": "wg_bad", "plan_id": "pl_bad"},
                    {"id": "wg_ok", "plan_id": "pl_ok"},
                ],
            },
            context_window=10000,
        )
        self.assertTrue(rebuilt.invalidated)
        # 旧助手回复与旧工具结果已整体作废，仅剩用户原话
        self.assertEqual([m["kind"] for m in rebuilt.stored_messages], ["user"])
        self.assertEqual(rebuilt.stored_messages[0]["text"], "查看工资和姓名")
        # 引用已收回字段的口径与草稿计划/组件均被过滤
        ref_frag = rebuilt.fragments[0]
        assert isinstance(ref_frag, outbound.RefContextFragment)
        self.assertEqual([c["id"] for c in ref_frag.calibers], ["cb_ok"])
        assert ref_frag.draft_summary is not None
        self.assertEqual([p["id"] for p in ref_frag.draft_summary["plans"]], ["pl_ok"])
        self.assertEqual([w["id"] for w in ref_frag.draft_summary["widgets"]], ["wg_ok"])

        # 场景 B：模型等待返回期间 ai_scope_epoch 变更 -> 丢弃回答并抛 AiScopeChanged
        def _tighten_during_call(_req: OutboundRequest) -> OutboundResponse:
            DataSource.objects.filter(id=self.source.id).update(
                ai_scope_epoch=cat_after.ai_scope_epoch + 1
            )
            return OutboundResponse(
                text="迟到的回答",
                usage=ModelUsage(input_tokens=60, cached_tokens=None, output_tokens=10),
            )

        gw = ModelGateway(backend=ScriptedTestBackend(turn_responses=[_tighten_during_call]))
        resolved = aiconfig_service.resolve_effective_model(self.model_entry.id)
        assert resolved is not None
        t_inflight = Task.objects.create(
            kind="model_probe",
            created_id=self.admin.id,
            source_id=self.source.id,
            status="running",
        )
        with self.assertRaises(AiScopeChanged) as changed:
            gw.invoke(
                task_id=t_inflight.id,
                model=resolved,
                source_id=self.source.id,
                user_id=self.member.id,
                include_pending_relations=False,
                system_prompt="系统提示",
                fragments=[CatalogFragment(), UserUtteranceFragment("查部门人数")],
                expected_ai_scope_epoch=cat_after.ai_scope_epoch,
            )
        self.assertEqual(changed.exception.new_epoch, cat_after.ai_scope_epoch + 1)
        call_row = ModelCall.objects.get(task_id=t_inflight.id)
        self.assertEqual(call_row.status, "cancelled")
        self.assertEqual(call_row.error_code, "AI_SCOPE_CHANGED")

    def test_context_compression_over_75_percent(self):
        cat = load_ai_catalog(self.source.id, user_id=self.member.id)
        long_history = []
        user_msgs = []
        for idx in range(1, 9):
            long_history.append(ctx_mod.serialize_user_turn(f"第{idx}轮问题", idx))
            long_history.append(ctx_mod.serialize_assistant_turn(f"第{idx}轮回复"))
            user_msgs.append(ctx_mod.UserMessageRecord(seq=idx, text=f"第{idx}轮问题"))

        cp = ctx_mod.CheckpointState(
            conversation_id=new_uuid(),
            task_id=new_uuid(),
            lease_no=1,
            step_no=8,
            model_messages=long_history,
            context_refs=[],
            ai_scope_epoch=cat.ai_scope_epoch,
            pending_calls=[],
            consumed_seq=8,
            grant_epoch=cat.grant_epoch,
            structure_id=cat.structure_id,
            draft_revision=1,
            context_tokens=8000,  # > 10000 * 0.75
        )
        res = ctx_mod.reconcile_checkpoint(
            cp,
            catalog=cat,
            user_messages=user_msgs,
            questions=[],
            calibers=[],
            draft_summary=None,
            context_window=10000,
        )
        self.assertTrue(res.compressed)
        self.assertFalse(res.invalidated)
        self.assertLessEqual(len(res.stored_messages), ctx_mod.RECENT_KEEP_TURNS)

    def test_aggregate_outbound_rules_and_ungrounded_number_rewrite_guard(self):
        # 1. model_data_level == "none"：绝不外发任何数值（即使允许采样）
        cat_none = load_ai_catalog(self.source.id, user_id=self.member.id)
        order_region_ref = encode_id("field", self.fields[("orders", "region")].id)
        order_due_ref = encode_id("field", self.fields[("orders", "due_amount")].id)
        salary_ref = encode_id("field", self.fields[("employees", "salary")].id)

        out_none = sanitize_query_result_for_model(
            cat_none,
            execution_id="ex_1",
            plan_id="pl_1",
            plan_mode="aggregate",
            columns=[
                {"id": "ou_reg", "label": "大区", "type": "text"},
                {"id": "ou_sum", "label": "销售额", "type": "decimal"},
            ],
            rows_data=[["华东", "12345.67"]],
            totals=["合计", "12345.67"],
            referenced_field_ids=[order_region_ref, order_due_ref],
            group_row_counts=[10],
            total_row_count=10,
        )
        self.assertFalse(out_none["data_disclosed"])
        self.assertNotIn("12345.67", json.dumps(out_none, ensure_ascii=False))
        self.assertNotIn("groups", out_none)
        self.assertNotIn("totals", out_none)

        # 2. model_data_level == "aggregates"：明细、按业务标识分组、含未授权字段、少于 3 行的组均拦截
        DataSource.objects.filter(id=self.source.id).update(model_data_level="aggregates")
        cat_agg = load_ai_catalog(self.source.id, user_id=self.member.id)

        out_detail = sanitize_query_result_for_model(
            cat_agg,
            execution_id="ex_2",
            plan_id="pl_2",
            plan_mode="detail",
            columns=[{"id": "ou_1", "label": "订单号", "type": "integer"}],
            rows_data=[[1001]],
            totals=None,
            referenced_field_ids=[order_due_ref],
            group_row_counts=[10],
        )
        self.assertFalse(out_detail["data_disclosed"])

        out_bk = sanitize_query_result_for_model(
            cat_agg,
            execution_id="ex_3",
            plan_id="pl_3",
            plan_mode="aggregate",
            columns=[{"id": "ou_1", "label": "订单号", "type": "integer"}],
            rows_data=[[1001, "99.00"]],
            totals=None,
            referenced_field_ids=[order_due_ref],
            grouped_by_business_key=True,
            group_row_counts=[5],
        )
        self.assertFalse(out_bk["data_disclosed"])

        out_unauth_field = sanitize_query_result_for_model(
            cat_agg,
            execution_id="ex_4",
            plan_id="pl_4",
            plan_mode="aggregate",
            columns=[{"id": "ou_1", "label": "合计", "type": "decimal"}],
            rows_data=[["华东", "9999.00"]],
            totals=None,
            referenced_field_ids=[order_region_ref, salary_ref],
            group_row_counts=[10],
        )
        self.assertFalse(out_unauth_field["data_disclosed"])

        out_filtered = sanitize_query_result_for_model(
            cat_agg,
            execution_id="ex_5",
            plan_id="pl_5",
            plan_mode="aggregate",
            columns=[
                {"id": "ou_reg", "label": "大区", "type": "text"},
                {"id": "ou_sum", "label": "销售额", "type": "decimal"},
            ],
            rows_data=[["华东", "5000.00"], ["西北", "120.00"], ["华南", "3200.00"]],
            totals=["合计", "8320.00"],
            referenced_field_ids=[order_region_ref, order_due_ref],
            group_row_counts=[12, 2, 8],  # 西北仅 2 行 < 3，视为明细扣下
            total_row_count=22,
        )
        self.assertTrue(out_filtered["data_disclosed"])
        self.assertTrue(out_filtered["small_groups_omitted"])
        self.assertEqual(out_filtered["groups"], [["华东", "5000.00"], ["华南", "3200.00"]])
        self.assertEqual(out_filtered["totals"], ["合计", "8320.00"])

        # 3. 恢复为 none：验证无出处数字触发重写，连续两次仍违规改用固定安全说明
        DataSource.objects.filter(id=self.source.id).update(model_data_level="none")
        backend = ScriptedTestBackend(
            turn_responses=[
                OutboundResponse(text="本月华东销售额为 ¥99,888.50，共 120 单。"),
                OutboundResponse(text="依然写出 5000 元金额。"),
                OutboundResponse(text="第三次还是写了 88.5%。"),
            ]
        )
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "本月华东销售额多少",
            },
        )
        self.assertEqual(r.status_code, 201)
        conv_id = decode_id("conversation", r.json()["conversation_id"])
        with use_test_backend(backend):
            worker = Worker(worker_id="w-num", verify_bootstrap=False, register_jobs=False)
            self.assertTrue(worker.run_once())

        # 初始 + 2 次重写共调用模型 3 次，最终改为固定安全说明（零数字）
        self.assertEqual(len(backend.recorded_requests), 3)
        msg = Message.objects.filter(conversation_id=conv_id, role="assistant").first()
        texts = [p["text"] for p in msg.parts if p.get("type") == "text"]
        progress = [p for p in msg.parts if p["type"] == "data-process"]
        self.assertEqual([p["id"] for p in progress], ["pr_1", "pr_2", "pr_3"])
        self.assertTrue(
            all(
                p["data"]["kind"] == "progress" and p["data"]["state"] == "succeeded"
                for p in progress
            )
        )
        self.assertNotIn("99,888", json.dumps(progress))
        self.assertEqual(texts, [business_agent.FIXED_NO_DATA_FALLBACK_TEXT])
        self.assertEqual(business_agent.find_ungrounded_numbers(texts[0]), [])


# ========================================================================
# 3. 业务对话贯穿全流程（多问题 → 追问 → 独立推进 + 缺关系待办 → 确认唤醒 → 出草稿）
# ========================================================================
class BusinessConversationFlowTests(RealDbTestCase):
    """覆盖 T-13 业务对话端到端流转、模型停用恢复与任务取消。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bootstrap.register_all()

    def setUp(self):
        self.admin = _make_user("biz_admin", role="admin")
        self.member = _make_user("biz_member", role="member")
        self.admin_client = Client()
        self.member_client = Client()
        _login(self.admin_client, self.admin.login_name)
        _login(self.member_client, self.member.login_name)
        self.provider, self.model_entry = _make_ready_model(self.admin)
        self.source, self.tables, self.fields = _make_hr_and_sales_source(self.admin, self.member)

        prev_b = task_registry.get("business_turn")
        task_registry.register("business_turn", agent_turn.handle_business_turn)
        self.addCleanup(lambda: task_registry.register("business_turn", prev_b) if prev_b else None)

    def _orders_plan_payload(self, *, plan_id: str, title: str, cal_id: str | None = None) -> dict:
        orders_t = encode_id("table", self.tables["orders"].id)
        id_f = encode_id("field", self.fields[("orders", "id")].id)
        region_f = encode_id("field", self.fields[("orders", "region")].id)
        due_f = encode_id("field", self.fields[("orders", "due_amount")].id)
        plan: dict = {
            "id": plan_id,
            "title": title,
            "mode": "aggregate",
            "question_ids": [],
            "calibers": [],
            "source": {
                "source_id": encode_id("source", self.source.id),
                "structure_id": encode_id("structure", self.source.current_structure_id),
            },
            "base": {"table": orders_t, "grain": [id_f]},
            "lookups": [],
            "rollups": [],
            "filters": [],
            "dimensions": [{"id": "dm_reg", "at": "base", "field": region_f}],
            "metrics": [{"id": "mt_cnt", "agg": "count_rows"}],
            "columns": [],
            "params": [],
            "outputs": [
                {
                    "id": "ou_reg",
                    "from": "dm_reg",
                    "role": "dimension",
                    "type": "text",
                    "label": "大区",
                },
                {
                    "id": "ou_cnt",
                    "from": "mt_cnt",
                    "role": "metric",
                    "type": "integer",
                    "label": "订单数",
                },
            ],
            "totals": True,
            "sort": [{"by": "ou_reg", "dir": "asc"}],
            "limit": 100,
        }
        calibers: list[dict] = []
        if cal_id:
            calibers.append(
                {
                    "id": cal_id,
                    "term": "下单金额",
                    "statement": "订单表应收金额之和",
                    "inputs": [{"id": "in_due", "meaning": "应收金额"}],
                    "value": {"input": "in_due"},
                    "aggregate": "sum",
                }
            )
            plan["calibers"] = [
                {
                    "caliber_id": cal_id,
                    "as": "rw_due",
                    "inputs": {"in_due": {"at": "base", "field": due_f}},
                }
            ]
            plan["metrics"] = [{"id": "mt_due", "caliber_id": cal_id}]
            plan["outputs"] = [
                {
                    "id": "ou_reg",
                    "from": "dm_reg",
                    "role": "dimension",
                    "type": "text",
                    "label": "大区",
                },
                {
                    "id": "ou_due",
                    "from": "mt_due",
                    "role": "metric",
                    "type": "decimal",
                    "label": "销售额",
                },
            ]
        return {
            "schema": ANALYSIS_SCHEMA,
            "timezone": "Asia/Shanghai",
            "calibers": calibers,
            "plans": [plan],
        }

    def test_full_multi_question_clarify_wait_admin_resume_and_draft_flow(self):
        # 登记一条待确认的 refunds → payments 候选关系，用于第 5 步管理员确认唤醒
        refunds_t = self.tables["refunds"]
        payments_t = self.tables["payments"]
        admin_actor = CurrentUser(
            id=self.admin.id,
            login_name=self.admin.login_name,
            display_name=self.admin.display_name,
            role="admin",
            session_epoch=self.admin.session_epoch,
        )
        rel_detail = catalog_decisions.create_relation(
            admin_actor,
            self.source.id,
            scope="platform",
            from_table_id=refunds_t.id,
            to_table_id=payments_t.id,
            pairs=[(self.fields[("refunds", "payment_id")].id, self.fields[("payments", "id")].id)],
            from_unique=False,
            to_unique=True,
        )
        rel_uuid = decode_id("relation", rel_detail["id"])

        # Step 1：用户首发两问消息
        first_resp = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "本月各区销售额是多少，上上月退订单多少",
            },
        )
        self.assertEqual(first_resp.status_code, 201)
        board_id = decode_id("board", first_resp.json()["board_id"])
        conv_id = decode_id("conversation", first_resp.json()["conversation_id"])
        task_id = decode_id("task", first_resp.json()["task_id"])

        cal_analysis = self._orders_plan_payload(
            plan_id="pl_sales", title="各区销售额", cal_id="cb_sales"
        )
        refund_analysis = self._orders_plan_payload(plan_id="pl_refunds", title="上上月退订单")

        def _turn1_step2(req: OutboundRequest) -> OutboundResponse:
            # 从上一步 update_questions 返回中读取服务端生成的问题编号
            q_ids = [
                q["id"]
                for m in req.messages
                if m.tool_name == "update_questions" and m.tool_payload
                for q in m.tool_payload.get("questions", [])
            ]
            return OutboundResponse(
                text="收到两个问题，请先确认销售额的计算口径。",
                tool_calls=(
                    ToolCallSpec(
                        tool_call_id="tc_ask_1",
                        tool_name="ask_user",
                        args={
                            "kind": "choice",
                            "prompt": "销售额按哪种口径？",
                            "question_ids": [q_ids[0]],
                            "options": [
                                {
                                    "id": "op_gross",
                                    "label": "下单金额，不扣退款",
                                    "caliber_spec": {
                                        "caliber_id": "cb_sales",
                                        "analysis": cal_analysis,
                                    },
                                }
                            ],
                            "free_text": True,
                        },
                    ),
                ),
                usage=ModelUsage(input_tokens=200, cached_tokens=40, output_tokens=35),
            )

        backend = ScriptedTestBackend(
            turn_responses=[
                # Turn 1 Step 1：拆解两个问题并保留各自时间范围与共用条件
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id="tc_q_1",
                            tool_name="update_questions",
                            args={
                                "items": [
                                    {
                                        "text": "本月各区销售额",
                                        "window": "2026-12",
                                        "conditions": {"scope": "全大区"},
                                        "status": "active",
                                    },
                                    {
                                        "text": "上上月退订单",
                                        "window": "2026-10",
                                        "conditions": {"scope": "全大区"},
                                        "status": "active",
                                    },
                                ]
                            },
                        ),
                    ),
                    usage=ModelUsage(input_tokens=180, cached_tokens=None, output_tokens=40),
                ),
                # Turn 1 Step 2：仅对 qs_1 发起口径追问（附服务端生成的计算说明）
                _turn1_step2,
                # Turn 1 Step 3：说明进入等待（由于 qs_2 暂未处理完，或直接收尾暂停）
                OutboundResponse(
                    text="请先确认销售额口径，确认后我会继续完成两项分析。",
                    usage=ModelUsage(input_tokens=240, cached_tokens=60, output_tokens=20),
                ),
            ]
        )

        worker = Worker(worker_id="w-biz", verify_bootstrap=False, register_jobs=False)
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())

        # 验证 Turn 1 结果：任务停在 waiting_user，生成了 2 个问题与 1 个带服务端计算说明的追问
        task = Task.objects.get(id=task_id)
        self.assertEqual(task.status, "waiting_user")
        qs = list(QuestionItem.objects.filter(conversation_id=conv_id).order_by("position"))
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0].status, "waiting_user")
        self.assertEqual(qs[0].conditions["window"], "2026-12")
        self.assertEqual(qs[1].conditions["window"], "2026-10")

        clar = Clarification.objects.get(conversation_id=conv_id, status="open")
        clar_opts = clar.options["options"]
        self.assertEqual(clar_opts[0]["caliber_id"], "cb_sales")
        self.assertTrue(clar_opts[0]["basis"])
        self.assertTrue(clar_opts[0]["lines"])

        msg1 = (
            Message.objects.filter(conversation_id=conv_id, role="assistant").order_by("seq").last()
        )
        assert msg1 is not None
        events1 = list(TaskEvent.objects.filter(message_id=msg1.id).order_by("seq"))
        event_types1 = [e.chunk["type"] for e in events1]
        self.assertIn("start", event_types1)
        self.assertIn("data-questions", event_types1)
        self.assertIn("data-clarification", event_types1)
        self.assertIn("data-usage", event_types1)
        self.assertEqual(event_types1[-1], "finish")

        # Step 2：用户点选口径选项，服务端自动写 CaliberConfirmation 并唤醒任务
        ans_resp = _send(
            self.member_client,
            "post",
            f"/clarifications/{encode_id('clarification', clar.id)}/answer",
            {"client_message_id": str(uuid4()), "option_id": "op_gross", "text": None},
        )
        self.assertEqual(ans_resp.status_code, 200, ans_resp.content)
        self.assertEqual(
            CaliberConfirmation.objects.filter(board_id=board_id, caliber_id="cb_sales").count(), 1
        )
        self.assertEqual(Task.objects.get(id=task_id).status, "queued")

        # Step 3：Turn 2 — qs_2 缺退款→支付关系登记待办（仅阻塞 qs_2），独立问题 qs_1 继续执行并核对通过
        q1_ref = encode_id("question", qs[0].id)
        q2_ref = encode_id("question", qs[1].id)
        fake_exec_1 = new_uuid()
        fake_res_1 = QueryResult(
            execution_id=fake_exec_1,
            plan_id="pl_sales",
            read_at="2026-12-26T12:00:00Z",
            read_mode="snapshot",
            rounds=1,
            window={"from": "2026-12-01", "to": "2027-01-01"},
            coverage={"state": "partial", "latest": "2026-12-20"},
            columns=(
                ColumnInfo("ou_reg", "text", "大区"),
                ColumnInfo("ou_due", "decimal", "销售额"),
            ),
            rows=[["华东", "8800.00"], ["华南", "6200.00"]],
            totals=["合计", "15000.00"],
            truncated=False,
            next_cursor=None,
        )

        backend.push_turn_response(
            OutboundResponse(
                tool_calls=(
                    ToolCallSpec(
                        tool_call_id="tc_rel_1",
                        tool_name="request_relation",
                        args={
                            "kind": "relation",
                            "question_ids": [q2_ref],
                            "from_table_id": encode_id("table", refunds_t.id),
                            "to_table_id": encode_id("table", payments_t.id),
                            "reason": "退款与支付之间的表关系尚未确认",
                        },
                    ),
                    ToolCallSpec(
                        tool_call_id="tc_plan_1",
                        tool_name="submit_plan",
                        args={
                            "analysis": cal_analysis,
                            "plan_id": "pl_sales",
                            "question_ids": [q1_ref],
                        },
                    ),
                ),
                usage=ModelUsage(input_tokens=300, cached_tokens=100, output_tokens=50),
            )
        )
        backend.push_turn_response(
            OutboundResponse(
                text="已完成本月各区销售额核对，上上月退订单需等待管理员确认退款与支付关系后继续。",
                usage=ModelUsage(input_tokens=350, cached_tokens=120, output_tokens=30),
            )
        )

        with (
            use_test_backend(backend),
            mock.patch("tao.query.service.run_plan_sync", return_value=fake_res_1),
        ):
            self.assertTrue(worker.run_once())

        # 验证：任务停在 waiting_admin，qs_1 已核验待展示，qs_2 等待管理员，待办已生成，且开启了新的助手消息 ID
        self.assertEqual(Task.objects.get(id=task_id).status, "waiting_admin")
        self.assertEqual(QuestionItem.objects.get(id=qs[0].id).status, "active")
        self.assertEqual(QuestionItem.objects.get(id=qs[1].id).status, "waiting_admin")
        req_row = AdminRequest.objects.get(task_id=task_id, status="open")
        self.assertGreater(req_row.ticket_no, 0)

        msg2 = (
            Message.objects.filter(conversation_id=conv_id, role="assistant").order_by("seq").last()
        )
        assert msg2 is not None
        self.assertNotEqual(msg2.id, msg1.id)  # 每次续写必须换新消息 ID
        events2 = [
            e.chunk["type"] for e in TaskEvent.objects.filter(message_id=msg2.id).order_by("seq")
        ]
        self.assertIn("data-admin-request", events2)
        self.assertIn("data-verification", events2)
        self.assertIn("data-result", events2)

        # Step 4：管理员确认关系，CatalogDecided 钩子自动关闭待办并唤醒任务
        catalog_decisions.decide_relation(
            admin_actor, rel_uuid, scope="platform", decision="confirmed"
        )
        self.assertEqual(AdminRequest.objects.get(id=req_row.id).status, "resolved")
        self.assertEqual(Task.objects.get(id=task_id).status, "queued")

        # Step 5：Turn 3 — 唤醒后执行 qs_2 计划并通过 edit_page 更新草稿
        fake_exec_2 = new_uuid()
        fake_res_2 = QueryResult(
            execution_id=fake_exec_2,
            plan_id="pl_refunds",
            read_at="2026-12-26T12:05:00Z",
            read_mode="snapshot",
            rounds=1,
            window={"from": "2026-10-01", "to": "2026-11-01"},
            coverage={"state": "full", "latest": "2026-12-26"},
            columns=(
                ColumnInfo("ou_reg", "text", "大区"),
                ColumnInfo("ou_cnt", "integer", "订单数"),
            ),
            rows=[["华东", 12]],
            totals=["合计", 12],
            truncated=False,
            next_cursor=None,
        )
        merged_analysis = {
            "schema": ANALYSIS_SCHEMA,
            "timezone": "Asia/Shanghai",
            "calibers": cal_analysis["calibers"],
            "plans": [cal_analysis["plans"][0], refund_analysis["plans"][0]],
        }
        new_page = {
            "schema": PAGE_SCHEMA,
            "pages": [
                {
                    "id": "pg_main",
                    "title": "销售与退单分析",
                    "widgets": [
                        {
                            "id": "wg_sales_kpi",
                            "v": 1,
                            "span": 6,
                            "type": "kpi",
                            "props": {"title": "本月销售额"},
                            "binding": {
                                "plan_id": "pl_sales",
                                "rows": "total",
                                "value": "ou_due",
                            },
                        },
                        {
                            "id": "wg_refund_bar",
                            "v": 1,
                            "span": 6,
                            "type": "chart",
                            "props": {"title": "上上月退订单", "variant": "bar"},
                            "binding": {
                                "plan_id": "pl_refunds",
                                "rows": "groups",
                                "category": "ou_reg",
                                "values": ["ou_cnt"],
                            },
                        },
                    ],
                }
            ],
            "panels": [],
        }

        backend.push_turn_response(
            OutboundResponse(
                tool_calls=(
                    ToolCallSpec(
                        tool_call_id="tc_plan_2",
                        tool_name="submit_plan",
                        args={
                            "analysis": refund_analysis,
                            "plan_id": "pl_refunds",
                            "question_ids": [q2_ref],
                        },
                    ),
                    ToolCallSpec(
                        tool_call_id="tc_edit_1",
                        tool_name="edit_page",
                        args={
                            "analysis": merged_analysis,
                            "page": new_page,
                        },
                    ),
                ),
                usage=ModelUsage(input_tokens=420, cached_tokens=150, output_tokens=80),
            )
        )
        backend.push_turn_response(
            OutboundResponse(
                text="两项问题均已核对通过并生成看板草稿，请在页面查看完整图表与明细。",
                usage=ModelUsage(input_tokens=460, cached_tokens=180, output_tokens=25),
            )
        )

        with (
            use_test_backend(backend),
            mock.patch("tao.query.service.run_plan_sync", return_value=fake_res_2),
        ):
            self.assertTrue(worker.run_once())

        # 终态校验
        self.assertEqual(Task.objects.get(id=task_id).status, "finished")
        self.assertEqual(QuestionItem.objects.get(id=qs[0].id).status, "answered")
        self.assertEqual(QuestionItem.objects.get(id=qs[1].id).status, "answered")

        draft = BoardDraft.objects.get(board_id=board_id)
        self.assertEqual(draft.revision, 2)
        self.assertEqual(draft.updated_by_kind, "agent")

        msg3 = (
            Message.objects.filter(conversation_id=conv_id, role="assistant").order_by("seq").last()
        )
        assert msg3 is not None
        self.assertNotIn(msg3.id, {msg1.id, msg2.id})
        events3 = list(TaskEvent.objects.filter(message_id=msg3.id).order_by("seq"))
        draft_events = [e.chunk for e in events3 if e.chunk["type"] == "data-draft"]
        self.assertEqual(len(draft_events), 1)
        self.assertEqual(draft_events[0]["data"]["revision"], 2)
        self.assertEqual(
            set(draft_events[0]["data"]["widget_ids"]), {"wg_sales_kpi", "wg_refund_bar"}
        )
        self.assertTrue(AgentCheckpoint.objects.filter(conversation_id=conv_id).exists())

    def test_model_disabled_mid_conversation_preserves_checkpoint_and_allows_retry(self):
        # 停用所有可用模型：任务失败并报 MODEL_UNAVAILABLE，换选/启用新模型后可重试成功
        ModelEntry.objects.filter(id=self.model_entry.id).update(is_default=False, is_enabled=False)
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "帮我看下订单分布",
            },
        )
        self.assertEqual(r.status_code, 201)
        tid = decode_id("task", r.json()["task_id"])

        backend = ScriptedTestBackend(
            turn_responses=[OutboundResponse(text="已收到你的分析请求。")]
        )
        worker = Worker(worker_id="w-unavail", verify_bootstrap=False, register_jobs=False)
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())

        t = Task.objects.get(id=tid)
        self.assertEqual(t.status, "failed")
        self.assertEqual(t.error_code, "MODEL_UNAVAILABLE")

        # 重新启用模型并点重试
        ModelEntry.objects.filter(id=self.model_entry.id).update(is_enabled=True, is_default=True)
        r_retry = _send(self.member_client, "post", f"/tasks/{encode_id('task', tid)}/retry")
        self.assertEqual(r_retry.status_code, 202)

        with use_test_backend(backend):
            self.assertTrue(worker.run_once())
        self.assertEqual(Task.objects.get(id=tid).status, "finished")

    def test_batch_caliber_confirmation_and_layout_recovery(self):
        """并列指标一次确认，错误布局只返回契约路径，改用核验计划后落图。"""
        analysis = self._orders_plan_payload(plan_id="pl_sales", title="分区统计", cal_id="cb_due")
        plan = analysis["plans"][0]
        analysis["calibers"].append(
            {
                **analysis["calibers"][0],
                "id": "cb_avg",
                "term": "平均应收",
                "aggregate": "avg",
                "statement": "平均应收金额",
            }
        )
        plan["calibers"].append({**plan["calibers"][0], "caliber_id": "cb_avg", "as": "rw_avg"})
        plan["metrics"].append({"id": "mt_avg", "caliber_id": "cb_avg"})
        plan["outputs"].append(
            {**plan["outputs"][1], "id": "ou_avg", "from": "mt_avg", "label": "平均应收"}
        )
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "分区汇总及平均应收",
            },
        )
        board = decode_id("board", r.json()["board_id"])
        conv = decode_id("conversation", r.json()["conversation_id"])

        def turn(name, args, text=None):
            return OutboundResponse(
                text=text,
                public_notes=("检查布局。",) if text else ("Bearer ", "private_key", "金额 8888 元"),
                tool_calls=(ToolCallSpec(tool_call_id=str(uuid4()), tool_name=name, args=args),),
            )

        backend = ScriptedTestBackend(
            turn_responses=[
                turn(
                    "ask_user",
                    {
                        "kind": "choice",
                        "prompt": r"请核对\n计算方式",
                        "question_ids": [],
                        "shared_analysis": analysis,
                        "options": [
                            {"id": c["id"], "caliber_id": c["id"], "label": c["term"]}
                            for c in analysis["calibers"]
                        ],
                    },
                ),
                OutboundResponse(text="请核对。"),
            ]
        )
        worker = Worker(worker_id="w-batch", verify_bootstrap=False, register_jobs=False)
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())
        clar = Clarification.objects.get(conversation_id=conv, status="open")
        self.assertIn("\n", clar.prompt)
        self.assertEqual(clar.options["options"][0]["id"], "op_confirm_all")
        self.assertFalse(CaliberConfirmation.objects.filter(board_id=board).exists())
        answer = _send(
            self.member_client,
            "post",
            f"/clarifications/{encode_id('clarification', clar.id)}/answer",
            {"client_message_id": str(uuid4()), "option_id": "op_confirm_all", "text": None},
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(CaliberConfirmation.objects.filter(board_id=board).count(), 2)
        history = _send(
            self.member_client, "get", f"/conversations/{r.json()['conversation_id']}/messages"
        )
        self.assertEqual(
            [
                p["data"]["status"]
                for m in history.json()["items"]
                for p in m["parts"]
                if p["type"] == "data-clarification"
            ],
            ["answered"],
        )
        for response in [
            turn("submit_plan", {"plan_id": "pl_sales", "analysis": analysis}),
            turn("edit_page", {"page": {"private_key": "private_value"}}, "开始排版。"),
            turn("edit_page", {"auto_layout": True}, "重新排版。"),
            OutboundResponse(text="已生成。"),
        ]:
            backend.push_turn_response(response)
        result = mock.Mock(
            execution_id=new_uuid(),
            columns=tuple(ColumnInfo(o["id"], o["type"], o["label"]) for o in plan["outputs"]),
            rows=[["甲", "16", "8"]],
            totals=["合计", "16", "8"],
        )
        with (
            use_test_backend(backend),
            mock.patch("tao.query.service.run_plan_sync", return_value=result) as run,
        ):
            self.assertTrue(worker.run_once())
        edits = [
            m.tool_payload
            for m in backend.recorded_requests[-1].messages
            if m.tool_name == "edit_page"
        ]
        message = (
            Message.objects.filter(conversation_id=conv, role="assistant").order_by("seq").last()
        )
        processes = [p for p in message.parts if p["type"] == "data-process"]
        self.assertEqual(
            [p["data"]["kind"] for p in processes],
            ["progress", "tool", "progress", "tool", "progress", "tool", "progress"],
        )
        self.assertEqual(
            [p["data"]["state"] for p in processes[1::2]], ["succeeded", "failed", "succeeded"]
        )
        self.assertNotIn("private", json.dumps(processes))
        events = [
            e.chunk
            for e in TaskEvent.objects.filter(message_id=message.id).order_by("seq")
            if e.chunk["type"] == "data-process"
        ]
        self.assertEqual(events[1::2], processes)
        self.assertEqual([e["id"] for e in events[::2]], [p["id"] for p in processes])
        self.assertTrue(all(e["data"]["state"] == "running" for e in events[::2]))
        history = _send(
            self.member_client, "get", f"/conversations/{r.json()['conversation_id']}/messages"
        )
        parts = history.json()["items"][-1]["parts"]
        self.assertTrue(
            all(not p["data"].get("debug") for p in parts if p["type"] == "data-process")
        )
        self.assertNotIn("notes", processes[0]["data"])
        self.assertEqual(processes[2]["data"]["notes"], ["检查布局。"])
        self.assertIn("工具 edit_page", processes[3]["data"]["debug"])
        self.assertIn("错误 VALIDATION_FAILED", processes[3]["data"]["debug"])
        self.assertIn("auto_layout=True", processes[5]["data"]["debug"])
        from tao.conversations.service import public_chunk

        with self.settings(ROOT_URLCONF="tao.local_urls", TAO_ENV="development"):
            self.assertNotIn("debug", public_chunk(events[7])["data"])
        with self.settings(ROOT_URLCONF="tao.local_urls", TAO_ENV="local"):
            self.assertEqual(public_chunk(events[7]), processes[3])
        expected = [
            "pr_1",
            "pr_2",
            "pr_3",
            "开始排版。",
            "pr_4",
            "pr_5",
            "重新排版。",
            "pr_6",
            "pr_7",
            "已生成。",
        ]
        self.assertEqual(
            [p.get("text", p.get("id")) for p in parts if p["type"] in ("text", "data-process")],
            expected,
        )
        chunks = TaskEvent.objects.filter(message_id=message.id).order_by("seq")
        self.assertEqual(
            [
                e.chunk.get("delta", e.chunk["id"])
                for e in chunks
                if e.chunk["type"] == "text-delta"
                or (e.chunk["type"] == "data-process" and e.chunk["data"]["state"] == "running")
            ],
            expected,
        )
        # 旧消息没有标题且不依赖画布，按执行与输出二元组回查受限元数据。
        result_parts = [p for p in message.parts if p["type"] == "data-result"]
        self.assertEqual([p["data"].pop("label") for p in result_parts], ["销售额", "平均应收"])
        Message.objects.filter(id=message.id).update(parts=message.parts)

        def history_labels():
            response = _send(
                self.member_client, "get", f"/conversations/{r.json()['conversation_id']}/messages"
            )
            return [
                p["data"].get("label")
                for p in response.json()["items"][-1]["parts"]
                if p["type"] == "data-result"
            ]

        self.assertEqual(history_labels(), ["销售额", "平均应收"])
        DataSource.objects.filter(id=self.source.id).update(
            ai_scope_epoch=self.source.ai_scope_epoch + 1
        )
        self.assertEqual(history_labels(), [None, None])
        self.assertEqual(edits[0]["path"], "page.schema")
        self.assertNotIn("private", json.dumps(edits[0]))
        self.assertTrue(edits[1]["ok"])
        run.assert_called_once()
        draft = BoardDraft.objects.get(board_id=board)
        self.assertEqual(
            draft.page["pages"][0]["widgets"][0]["binding"]["values"], ["ou_due", "ou_avg"]
        )

    def test_order_plan_contract_correction_and_duplicate_guard(self):
        """同轮先提交错误结构，再纠正编号和定义，只有有效计划进入查询。"""
        analysis = self._orders_plan_payload(plan_id="pl_orders", title="订单数量")
        plan = analysis["plans"][0]
        catalog = load_ai_catalog(self.source.id, user_id=self.member.id)
        description = business_agent._handle_describe_tables(
            catalog, {"table_ids": [plan["base"]["table"]]}
        )
        self.assertEqual(description["source"], plan["source"])
        self.assertEqual(description["tables"][0]["grain"], plan["base"]["grain"])
        schema = next(
            t for t in business_agent.BUSINESS_TOOLS if t.name == "submit_plan"
        ).parameters_json_schema
        self.assertIn("plans", schema["properties"]["analysis"]["required"])
        self.assertIn("from", schema["$defs"]["Output"]["properties"])
        bad = {
            **analysis,
            "plans": [{**plan, "base": {"unknown_private_key": "private"}, "limit": 50000}],
        }
        submissions = [bad, bad, {**analysis, "plans": [{**plan, "id": "pl_other"}]}, analysis]
        backend = ScriptedTestBackend(
            turn_responses=[
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id=f"tc_{n}",
                            tool_name="submit_plan",
                            args={"analysis": value, "plan_id": "pl_orders"},
                        ),
                    )
                )
                for n, value in enumerate(submissions)
            ]
            + [OutboundResponse(text="核对完成。")]
        )
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": catalog.source_ref,
                "client_message_id": str(uuid4()),
                "text": "统计各区订单数量",
            },
        )
        self.assertEqual(r.status_code, 201)
        worker = Worker(worker_id="w-correction", verify_bootstrap=False, register_jobs=False)
        result = mock.Mock(
            execution_id=new_uuid(),
            columns=(
                ColumnInfo("ou_reg", "text", "大区"),
                ColumnInfo("ou_cnt", "integer", "订单数"),
            ),
            rows=[["华东", 8]],
            totals=["合计", 8],
        )
        with (
            use_test_backend(backend),
            mock.patch("tao.query.service.run_plan_sync", return_value=result) as run,
        ):
            self.assertTrue(worker.run_once())
        replies = [
            [m.tool_payload for m in req.messages if m.tool_name == "submit_plan"][-1]
            for req in backend.recorded_requests[1:]
        ]
        self.assertEqual(len(replies), 4)
        self.assertIn(
            {"stage": "schema", "path": "analysis.plans.0.base.grain", "rule": "missing"},
            replies[0]["diagnostics"],
        )
        self.assertNotIn("unknown_private_key", json.dumps(replies[0]))
        self.assertNotIn("private", json.dumps(replies[0]))
        self.assertTrue(replies[1]["duplicate"])
        self.assertEqual(replies[2]["diagnostics"][0]["stage"], "lookup")
        self.assertTrue(replies[3]["verified"])
        run.assert_called_once()
        draft = BoardDraft.objects.get(board_id=decode_id("board", r.json()["board_id"]))
        widgets = draft.page["pages"][0]["widgets"]
        self.assertEqual([w["type"] for w in widgets], ["chart", "table"])
        self.assertEqual(widgets[1]["binding"]["columns"], ["ou_reg", "ou_cnt"])
        self.assertTrue(draft.analysis["plans"][0]["totals"])

    def test_invalid_plan_execution_is_redacted_and_bounded(self):
        """只转发可信的执行规则，超过本轮失败上限后不再执行。"""
        plan = self._orders_plan_payload(plan_id="pl_err", title="订单数量")
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "统计各区订单数量",
            },
        )
        self.assertEqual(r.status_code, 201)
        backend = ScriptedTestBackend(
            turn_responses=[
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id=f"tc_{n}",
                            tool_name="submit_plan",
                            args={
                                "analysis": {
                                    **plan,
                                    "plans": [{**plan["plans"][0], "limit": n + 1}],
                                },
                                "plan_id": "pl_err",
                            },
                        ),
                    )
                )
                for n in range(4)
            ]
            + [OutboundResponse(text="未获得核验结果。")]
        )
        worker = Worker(worker_id="w-limit", verify_bootstrap=False, register_jobs=False)
        error = Problem(
            "PLAN_INVALID",
            "salary",
            details={"rule": "ENGINE_UNSUPPORTED", "execution_id": "salary", "path": "salary"},
        )
        with (
            use_test_backend(backend),
            mock.patch("tao.query.service.run_plan_sync", side_effect=error) as run,
        ):
            self.assertTrue(worker.run_once())
        replies = [
            m.tool_payload
            for m in backend.recorded_requests[-1].messages
            if m.tool_name == "submit_plan"
        ]
        self.assertEqual(run.call_count, business_agent.MAX_PLAN_RETRIES)
        self.assertEqual(
            replies[0]["diagnostics"],
            [{"stage": "execution", "path": "analysis.plans.0", "rule": "ENGINE_UNSUPPORTED"}],
        )
        self.assertNotIn("salary", json.dumps(replies))
        self.assertFalse(replies[-2]["retryable"])
        self.assertEqual(replies[-1]["error_code"], "PLAN_RETRY_LIMIT")

    def test_source_db_raw_error_never_leaks_column_name_to_model(self):
        # 源库底层报错携带未开放字段名 "salary"/"工资" 时，模型仅收到安全错误代码 SOURCE_UNAVAILABLE
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "统计各区订单数量",
            },
        )
        self.assertEqual(r.status_code, 201)
        tid = decode_id("task", r.json()["task_id"])
        orders_plan = self._orders_plan_payload(plan_id="pl_err", title="订单数量")

        backend = ScriptedTestBackend(
            turn_responses=[
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id="tc_err_plan",
                            tool_name="submit_plan",
                            args={"analysis": orders_plan, "plan_id": "pl_err"},
                        ),
                    ),
                    usage=ModelUsage(input_tokens=150, cached_tokens=None, output_tokens=30),
                ),
                OutboundResponse(
                    text="数据源暂时无法读取，请稍后重试。",
                    usage=ModelUsage(input_tokens=190, cached_tokens=None, output_tokens=15),
                ),
            ]
        )
        worker = Worker(worker_id="w-dberr", verify_bootstrap=False, register_jobs=False)
        with (
            use_test_backend(backend),
            mock.patch(
                "tao.query.service.run_plan_sync",
                side_effect=RuntimeError('column "salary" (工资) permission denied in query'),
            ),
        ):
            self.assertTrue(worker.run_once())

        self.assertEqual(Task.objects.get(id=tid).status, "finished")
        self.assertEqual(len(backend.recorded_requests), 2)
        second_req = backend.recorded_requests[1]
        tool_returns = [m.tool_payload for m in second_req.messages if m.tool_name == "submit_plan"]
        self.assertEqual(
            tool_returns,
            [{"verified": False, "plan_id": "pl_err", "error_code": "SOURCE_UNAVAILABLE"}],
        )
        blob = _platform_text_dump(second_req)
        self.assertNotIn("salary", blob.lower())
        self.assertNotIn("工资", blob)

    def test_mid_turn_ai_scope_change_rebuilds_context_and_continues(self):
        # 第一次模型调用期间收紧 ai_scope_epoch -> 唯一出口丢弃旧答复，业务助手自动重建上下文并完成回答
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "看一下订单表里有哪些字段",
            },
        )
        self.assertEqual(r.status_code, 201)
        tid = decode_id("task", r.json()["task_id"])
        conv_id = decode_id("conversation", r.json()["conversation_id"])
        old_epoch = DataSource.objects.get(id=self.source.id).ai_scope_epoch

        def _tighten_once(_req: OutboundRequest) -> OutboundResponse:
            DataSource.objects.filter(id=self.source.id).update(ai_scope_epoch=old_epoch + 1)
            return OutboundResponse(text="基于旧授权范围的作废回复")

        backend = ScriptedTestBackend(
            turn_responses=[
                _tighten_once,
                OutboundResponse(
                    text="已按最新授权范围为你整理订单表可用字段。",
                    usage=ModelUsage(input_tokens=160, cached_tokens=None, output_tokens=20),
                ),
            ]
        )
        worker = Worker(worker_id="w-scope", verify_bootstrap=False, register_jobs=False)
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())

        self.assertEqual(Task.objects.get(id=tid).status, "finished")
        self.assertEqual(len(backend.recorded_requests), 2)
        cp = AgentCheckpoint.objects.get(conversation_id=conv_id)
        self.assertEqual(cp.ai_scope_epoch, old_epoch + 1)
        msg = Message.objects.filter(conversation_id=conv_id, role="assistant").last()
        assert msg is not None
        texts = [p["text"] for p in msg.parts if p.get("type") == "text"]
        self.assertEqual(texts, ["已按最新授权范围为你整理订单表可用字段。"])

    def test_cancel_during_business_turn_stops_and_marks_cancelled(self):
        # 任务执行期间收到取消请求 -> TaskStopped 中断，任务落 cancelled，问题终止，不写草稿
        r = _send(
            self.member_client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", self.source.id),
                "client_message_id": str(uuid4()),
                "text": "分析本月订单趋势",
            },
        )
        self.assertEqual(r.status_code, 201)
        board_id = decode_id("board", r.json()["board_id"])
        conv_id = decode_id("conversation", r.json()["conversation_id"])
        tid = decode_id("task", r.json()["task_id"])

        def _trigger_cancel_mid_call(_req: OutboundRequest) -> OutboundResponse:
            # 模拟用户在模型调用期间点击“停止”
            Task.objects.filter(id=tid).update(
                cancel_requested_at=Task.objects.get(id=tid).created_at
            )
            return OutboundResponse(
                tool_calls=(
                    ToolCallSpec(
                        tool_call_id="tc_after_cancel",
                        tool_name="update_questions",
                        args={"items": [{"text": "本月订单趋势", "status": "active"}]},
                    ),
                )
            )

        backend = ScriptedTestBackend(turn_responses=[_trigger_cancel_mid_call])
        worker = Worker(worker_id="w-cancel", verify_bootstrap=False, register_jobs=False)
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())

        self.assertEqual(Task.objects.get(id=tid).status, "cancelled")
        self.assertEqual(BoardDraft.objects.get(board_id=board_id).revision, 1)
        # 取消后迟到的工具调用没有写入问题清单
        self.assertEqual(QuestionItem.objects.filter(conversation_id=conv_id).count(), 0)
        msg = Message.objects.filter(conversation_id=conv_id, role="assistant").last()
        assert msg is not None
        self.assertEqual(msg.status, "aborted")
        self.assertEqual(
            [p["data"]["state"] for p in msg.parts if p["type"] == "data-process"], ["stopped"]
        )


# ========================================================================
# 4. 数据源助手（T-15）：严格 ai_view、无确认工具、probe_relation 不泄统计
# ========================================================================
class SourceHelperTests(RealDbTestCase):
    """覆盖 T-15 数据源助手工具边界、候选登记、受限验证脱敏与管理员失权取消。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bootstrap.register_all()

    def setUp(self):
        self.admin = _make_user("sh_admin", role="admin")
        self.member = _make_user("sh_member", role="member")
        self.admin_client = Client()
        _login(self.admin_client, self.admin.login_name)
        self.provider, self.model_entry = _make_ready_model(self.admin)
        self.source, self.tables, self.fields = _make_hr_and_sales_source(self.admin, self.member)

        prev_a = task_registry.get("admin_turn")
        task_registry.register("admin_turn", agent_turn.handle_admin_turn)
        self.addCleanup(lambda: task_registry.register("admin_turn", prev_a) if prev_a else None)

    def test_source_helper_has_no_confirm_or_policy_tools(self):
        # 严禁存在任何确认关系、确认业务标识、改开放范围或执行 SQL 的工具
        self.assertEqual(
            helper_agent.SOURCE_HELPER_TOOL_NAMES,
            frozenset(
                {
                    "inspect_structure",
                    "explain_field",
                    "propose_relations",
                    "probe_relation",
                    "draft_correction",
                }
            ),
        )
        for forbidden in (
            "confirm_relation",
            "approve_relation",
            "confirm_business_key",
            "update_access_policy",
            "run_sql",
            "read_connection",
        ):
            self.assertNotIn(forbidden, helper_agent.SOURCE_HELPER_TOOL_NAMES)

    def test_source_helper_proposes_candidate_and_probes_without_leaking_stats(self):
        # 管理员打开数据源助手会话并发送消息
        conv_resp = _send(
            self.admin_client,
            "get",
            f"/admin/sources/{encode_id('source', self.source.id)}/conversation",
        )
        self.assertEqual(conv_resp.status_code, 200)
        conv_ref = conv_resp.json()["id"]
        conv_id = decode_id("conversation", conv_ref)

        msg_resp = _send(
            self.admin_client,
            "post",
            f"/conversations/{conv_ref}/messages",
            {
                "client_message_id": str(uuid4()),
                "text": "请帮我提出支付与订单的候选关系并做受限验证，另外解释一下工资字段",
            },
        )
        self.assertEqual(msg_resp.status_code, 202)
        task_id = decode_id("task", msg_resp.json()["task_id"])

        payments_t = encode_id("table", self.tables["payments"].id)
        orders_t = encode_id("table", self.tables["orders"].id)
        pay_order_f = encode_id("field", self.fields[("payments", "order_id")].id)
        ord_id_f = encode_id("field", self.fields[("orders", "id")].id)
        emp_t = encode_id("table", self.tables["employees"].id)
        salary_f = encode_id("field", self.fields[("employees", "salary")].id)

        def _step2_probe(req: OutboundRequest) -> OutboundResponse:
            # 确认 explain_field 对未授权的工资字段返回统一“没有找到可用的数据”
            explain_payloads = [
                m.tool_payload
                for m in req.messages
                if m.tool_name == "explain_field" and m.tool_payload
            ]
            self.assertEqual(explain_payloads, [{"message": "没有找到可用的数据"}])
            # 取出 propose_relations 登记出的候选编号，调用 probe_relation
            prop_payload = next(
                m.tool_payload for m in req.messages if m.tool_name == "propose_relations"
            )
            assert prop_payload is not None
            cand_id = prop_payload["candidate_ids"][0]
            return OutboundResponse(
                tool_calls=(
                    ToolCallSpec(
                        tool_call_id="tc_probe_rel",
                        tool_name="probe_relation",
                        args={"relation_id": cand_id},
                    ),
                ),
                usage=ModelUsage(input_tokens=200, cached_tokens=None, output_tokens=25),
            )

        backend = ScriptedTestBackend(
            turn_responses=[
                # Step 1：同时尝试 explain_field(salary) 与 propose_relations(payments → orders)
                OutboundResponse(
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id="tc_exp_sal",
                            tool_name="explain_field",
                            args={"table_id": emp_t, "field_id": salary_f},
                        ),
                        ToolCallSpec(
                            tool_call_id="tc_prop_1",
                            tool_name="propose_relations",
                            args={
                                "candidates": [
                                    {
                                        "from_table_id": payments_t,
                                        "to_table_id": orders_t,
                                        "pairs": [
                                            {"from_field_id": pay_order_f, "to_field_id": ord_id_f}
                                        ],
                                    }
                                ]
                            },
                        ),
                    ),
                    usage=ModelUsage(input_tokens=160, cached_tokens=None, output_tokens=40),
                ),
                # Step 2：调用 probe_relation
                _step2_probe,
                # Step 3：结束回复
                OutboundResponse(
                    text="已登记支付到订单的候选关系并完成受限验证，请在管理界面核对后确认；其余未找到可用字段。",
                    usage=ModelUsage(input_tokens=230, cached_tokens=50, output_tokens=30),
                ),
            ]
        )

        fake_match = MatchStats(
            from_rows=500,
            matched_rows=487,
            null_keys=3,
            target_unique=True,
            samples=(("ORD-SECRET-1", "ORD-SECRET-1"),),
        )
        worker = Worker(worker_id="w-sh", verify_bootstrap=False, register_jobs=False)
        with (
            use_test_backend(backend),
            mock.patch("tao.query.service.match_stats", return_value=fake_match),
        ):
            self.assertTrue(worker.run_once())

        self.assertEqual(Task.objects.get(id=task_id).status, "finished")

        # 1. 候选关系已登记但绝未被自动确认
        rel = Relation.objects.get(
            source_id=self.source.id,
            from_table_id=self.tables["payments"].id,
            to_table_id=self.tables["orders"].id,
        )
        self.assertFalse(RelationConfirmation.objects.filter(relation_id=rel.id).exists())
        # 管理侧 evidence 已写入统计计数（但不存示例键）
        self.assertEqual(rel.evidence.get("from_rows"), 500)
        self.assertEqual(rel.evidence.get("matched_rows"), 487)
        self.assertNotIn("ORD-SECRET-1", json.dumps(rel.evidence, ensure_ascii=False))

        # 2. 检查发给模型的最后一次请求：probe_relation 只返回 {"status": "已完成"}，零统计数值和示例键泄露
        last_req = backend.recorded_requests[-1]
        probe_returns = [
            m.tool_payload for m in last_req.messages if m.tool_name == "probe_relation"
        ]
        self.assertEqual(probe_returns, [{"status": "已完成"}])
        platform_blob = _platform_text_dump(last_req)
        self.assertNotIn("487", platform_blob)
        self.assertNotIn("ORD-SECRET-1", platform_blob)
        self.assertNotIn("工资", platform_blob)
        self.assertNotIn("salary", platform_blob.lower())

        # 3. 管理员失去管理员身份后，后续管理任务自动取消
        UserAccount.objects.filter(id=self.admin.id).update(role="member")
        t_lost = Task.objects.create(
            kind="admin_turn",
            conversation_id=conv_id,
            source_id=self.source.id,
            created_id=self.admin.id,
            status="queued",
            priority=10,
        )
        with use_test_backend(backend):
            self.assertTrue(worker.run_once())
        self.assertEqual(Task.objects.get(id=t_lost.id).status, "cancelled")
