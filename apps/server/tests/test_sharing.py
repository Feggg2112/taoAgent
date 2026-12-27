"""只读分享后端测试：所有者管理、并发唯一、状态流转、访客鉴权、范围校验与管理员撤销。

全部用例使用真实 PostgreSQL 数据库与提交事务（``RealDbTestCase``），覆盖并发创建、
同事务失效事件、数据库防复活触发器、每访问者独立锁定以及日志/审计/幂等零泄密检查。
"""

import logging
import urllib.parse
from datetime import timedelta
from typing import Any
from unittest import mock

from asgiref.sync import sync_to_async
from django.db import DatabaseError, connection
from django.test import Client
from django.utils import timezone

from tao.accounts.models import UserAccount
from tao.audit.models import AuditLog
from tao.boards.models import Board, BoardVersion, VersionDataBinding
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    SourceGrant,
)
from tao.catalog.policy import replace_access_policy
from tao.common import access, events, limits
from tao.common.access import AccessContext, RowScope, ShareScope
from tao.common.db import atomic
from tao.common.errors import Problem
from tao.common.events import BoardArchived, SourceAccessRevoked
from tao.common.ids import decode_id, encode_id, new_uuid
from tao.common.passwords import hash_password
from tao.query import service as query_service
from tao.query.types import ColumnInfo, QueryResult
from tao.sharing import guest
from tao.sharing.models import ShareLink
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)
from tests.support import RealDbTestCase, in_threads

API = "/api/v1"
USER_PASS = "Harbor2026x"
SHARE_PASS = "SharePass2026!"
WRONG_SHARE_PASS = "WrongPass2026!"


def _make_user(login_name: str, *, role: str = "member", is_active: bool = True) -> UserAccount:
    """直接写入一个测试账号。"""
    return UserAccount.objects.create(
        login_name=login_name,
        display_name=login_name,
        password_hash=hash_password(USER_PASS),
        role=role,
        is_active=is_active,
    )


def _send(
    client: Client,
    method: str,
    path: str,
    body: Any = None,
    *,
    addr: str = "10.0.0.1",
    **headers: str,
):
    """带代理来源地址调用 API；写请求 ``body`` 为 ``None`` 时发送空正文。"""
    kwargs: dict[str, Any] = {"headers": {"X-Real-IP": addr, **headers}}
    if body is not None:
        kwargs["data"] = body
        kwargs["content_type"] = "application/json"
    elif method in ("post", "put", "patch"):
        # 避免 Django TestClient 在未传 data 时自动拼装 multipart 边界体
        kwargs["data"] = ""
        kwargs["content_type"] = "application/json"
    return getattr(client, method)(API + path, **kwargs)


def _login(client: Client, login_name: str, *, addr: str = "10.0.0.1") -> None:
    """通过登录接口建立真实会话 Cookie。"""
    resp = _send(
        client, "post", "/session", {"login_name": login_name, "password": USER_PASS}, addr=addr
    )
    assert resp.status_code == 200, resp.content


def _extract_secret(url: str) -> str:
    """从分享链接 ``#k=...`` 片段中提取密钥。"""
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.fragment)
    return qs["k"][0]


def _setup_catalog_and_board(
    owner: UserAccount,
    admin: UserAccount,
    *,
    kind: str = "postgresql",
    scope: str = "platform",
    title: str = "华东销售看板",
) -> dict[str, Any]:
    """创建包含两张表（订单表含区域列，产品表不含区域列）的完整来源、结构与看板。"""
    source = DataSource.objects.create(
        name="销售库" if kind != "excel" else "销售表.xlsx",
        kind=kind,
        scope=scope,
        owner=owner if scope == "personal" else None,
        status="draft",
        created=admin if scope == "platform" else owner,
    )
    if scope == "platform":
        SourceGrant.objects.create(source=source, user=owner, granted=admin)

    tb_orders = CatalogTable.objects.create(
        source=source,
        physical_schema="public" if kind == "postgresql" else "",
        physical_name="orders",
        display_name="订单表",
        is_open=True,
        allow_detail=True,
    )
    fd_order_id = CatalogField.objects.create(
        table=tb_orders,
        physical_name="id",
        display_name="订单号",
        position=1,
        data_type="integer",
        physical_type="bigint",
        is_nullable=False,
        is_open=True,
    )
    fd_region = CatalogField.objects.create(
        table=tb_orders,
        physical_name="region",
        display_name="销售大区",
        position=2,
        data_type="text",
        physical_type="text",
        is_nullable=False,
        is_open=True,
    )
    fd_amount = CatalogField.objects.create(
        table=tb_orders,
        physical_name="amount",
        display_name="成交额",
        position=3,
        data_type="decimal",
        physical_type="numeric",
        is_nullable=False,
        is_open=True,
    )
    fd_customer = CatalogField.objects.create(
        table=tb_orders,
        physical_name="customer_name",
        display_name="客户名称",
        position=4,
        data_type="text",
        physical_type="text",
        is_nullable=True,
        is_open=True,
    )

    tb_products = CatalogTable.objects.create(
        source=source,
        physical_schema="public" if kind == "postgresql" else "",
        physical_name="products",
        display_name="商品表",
        is_open=True,
        allow_detail=True,
    )
    fd_prod_id = CatalogField.objects.create(
        table=tb_products,
        physical_name="id",
        display_name="商品号",
        position=1,
        data_type="integer",
        physical_type="bigint",
        is_nullable=False,
        is_open=True,
    )
    fd_prod_price = CatalogField.objects.create(
        table=tb_products,
        physical_name="price",
        display_name="单价",
        position=2,
        data_type="decimal",
        physical_type="numeric",
        is_nullable=False,
        is_open=True,
    )

    tb_orders_ref = encode_id("table", tb_orders.id)
    tb_products_ref = encode_id("table", tb_products.id)
    fd_order_id_ref = encode_id("field", fd_order_id.id)
    fd_region_ref = encode_id("field", fd_region.id)
    fd_amount_ref = encode_id("field", fd_amount.id)
    fd_customer_ref = encode_id("field", fd_customer.id)
    fd_prod_id_ref = encode_id("field", fd_prod_id.id)
    fd_prod_price_ref = encode_id("field", fd_prod_price.id)

    snapshot = {
        "format": 1,
        "tables": [
            {
                "id": tb_orders_ref,
                "schema": tb_orders.physical_schema,
                "name": "orders",
                "display_name": "订单表",
                "comment": None,
                "primary_key": ["id"],
                "unique_keys": [],
                "foreign_keys": [],
                "fields": [
                    {
                        "id": fd_order_id_ref,
                        "name": "id",
                        "data_type": "integer",
                        "physical_type": "bigint",
                        "precision": None,
                        "scale": None,
                        "nullable": False,
                        "position": 1,
                        "comment": None,
                        "time_basis": None,
                    },
                    {
                        "id": fd_region_ref,
                        "name": "region",
                        "data_type": "text",
                        "physical_type": "text",
                        "precision": None,
                        "scale": None,
                        "nullable": False,
                        "position": 2,
                        "comment": None,
                        "time_basis": None,
                    },
                    {
                        "id": fd_amount_ref,
                        "name": "amount",
                        "data_type": "decimal",
                        "physical_type": "numeric",
                        "precision": 18,
                        "scale": 2,
                        "nullable": False,
                        "position": 3,
                        "comment": None,
                        "time_basis": None,
                    },
                    {
                        "id": fd_customer_ref,
                        "name": "customer_name",
                        "data_type": "text",
                        "physical_type": "text",
                        "precision": None,
                        "scale": None,
                        "nullable": True,
                        "position": 4,
                        "comment": None,
                        "time_basis": None,
                    },
                ],
            },
            {
                "id": tb_products_ref,
                "schema": tb_products.physical_schema,
                "name": "products",
                "display_name": "商品表",
                "comment": None,
                "primary_key": ["id"],
                "unique_keys": [],
                "foreign_keys": [],
                "fields": [
                    {
                        "id": fd_prod_id_ref,
                        "name": "id",
                        "data_type": "integer",
                        "physical_type": "bigint",
                        "precision": None,
                        "scale": None,
                        "nullable": False,
                        "position": 1,
                        "comment": None,
                        "time_basis": None,
                    },
                    {
                        "id": fd_prod_price_ref,
                        "name": "price",
                        "data_type": "decimal",
                        "physical_type": "numeric",
                        "precision": 18,
                        "scale": 2,
                        "nullable": False,
                        "position": 2,
                        "comment": None,
                        "time_basis": None,
                    },
                ],
            },
        ],
    }

    structure = StructureRevision.objects.create(
        source=source,
        revision_no=1,
        snapshot=snapshot,
        fingerprint="fp_v1",
        status="published",
        published=admin,
        published_at=timezone.now(),
    )
    source.current_structure = structure
    source.status = "active"
    source.save(update_fields=["current_structure", "status"])

    # 登记两张表的已确认业务标识，保证 build_tree 完整通过
    for tbl, fld in ((tb_orders, fd_order_id), (tb_products, fd_prod_id)):
        bk = BusinessKey.objects.create(table=tbl, kind="identity", origin="declared")
        BusinessKeyField.objects.create(business_key=bk, position=1, field=fld)
        BusinessKeyConfirmation.objects.create(
            business_key=bk,
            structure=structure,
            table_id=tbl.id,
            kind="identity",
            status="confirmed",
            basis="manual",
            decided=admin,
        )

    src_ref = encode_id("source", source.id)
    st_ref = encode_id("structure", structure.id)

    board = Board.objects.create(owner=owner, source=source, title=title, latest_version_no=1)

    # V1：仅汇总订单表（支持按 fd_region 过滤）
    analysis_v1 = {
        "schema": "tao.analysis/1.0",
        "timezone": "Asia/Shanghai",
        "calibers": [
            {
                "id": "cb_gmv",
                "term": "成交总额",
                "statement": "有效订单的成交额合计",
                "row": "一张订单",
                "inputs": [{"id": "in_amt", "meaning": "成交额"}],
                "value": {"input": "in_amt"},
                "aggregate": "sum",
                "confirmed": {
                    "confirmation_id": "cc_001",
                    "clarification_ids": ["cl_001"],
                    "basis": {"formula": "sum(amount)"},
                },
            }
        ],
        "plans": [
            {
                "id": "pl_summary",
                "title": "大区成交汇总",
                "mode": "aggregate",
                "calibers": [
                    {
                        "caliber_id": "cb_gmv",
                        "as": "rw_gmv",
                        "inputs": {"in_amt": {"at": "base", "field": fd_amount_ref}},
                    }
                ],
                "source": {"source_id": src_ref, "structure_id": st_ref},
                "base": {"table": tb_orders_ref, "grain": [fd_order_id_ref]},
                "dimensions": [{"id": "dm_region", "at": "base", "field": fd_region_ref}],
                "metrics": [{"id": "mt_gmv", "caliber_id": "cb_gmv"}],
                "params": [
                    {"id": "pa_region", "type": "member", "required": False},
                ],
                "filters": [
                    {
                        "id": "ft_region",
                        "at": "base",
                        "field": fd_region_ref,
                        "op": "in",
                        "param": "pa_region",
                    }
                ],
                "outputs": [
                    {
                        "id": "ou_region",
                        "from": "dm_region",
                        "role": "dimension",
                        "type": "text",
                        "label": "销售大区",
                    },
                    {
                        "id": "ou_gmv",
                        "from": "mt_gmv",
                        "role": "metric",
                        "type": "decimal",
                        "label": "成交总额",
                    },
                ],
                "totals": True,
                "limit": 100,
            }
        ],
    }
    page_v1 = {
        "schema": "tao.page/1.0",
        "pages": [
            {
                "id": "pg_main",
                "title": "总览",
                "widgets": [
                    {
                        "id": "wg_kpi_gmv",
                        "v": 1,
                        "span": 6,
                        "type": "kpi",
                        "props": {"title": "成交总额"},
                        "binding": {"plan_id": "pl_summary", "rows": "total", "value": "ou_gmv"},
                    }
                ],
            }
        ],
        "panels": [],
    }
    interaction_v1 = {"schema": "tao.interaction/1.0", "variables": [], "rules": []}

    version_v1 = BoardVersion.objects.create(
        board=board,
        version_no=1,
        source=source,
        structure=structure,
        analysis=analysis_v1,
        page=page_v1,
        interaction=interaction_v1,
        content_hash="hash_v1",
        created=owner,
    )

    # V2：新增订单明细计划（暴露客户名称字段、明细表与新组件）
    analysis_v2 = {
        **analysis_v1,
        "plans": [
            *analysis_v1["plans"],
            {
                "id": "pl_detail",
                "title": "订单明细",
                "mode": "detail",
                "source": {"source_id": src_ref, "structure_id": st_ref},
                "base": {"table": tb_orders_ref, "grain": [fd_order_id_ref]},
                "columns": [
                    {"id": "co_id", "at": "base", "field": fd_order_id_ref},
                    {"id": "co_region", "at": "base", "field": fd_region_ref},
                    {"id": "co_customer", "at": "base", "field": fd_customer_ref},
                    {"id": "co_amount", "at": "base", "field": fd_amount_ref},
                ],
                "params": [{"id": "pa_detail_region", "type": "member", "required": False}],
                "filters": [
                    {
                        "id": "ft_detail_region",
                        "at": "base",
                        "field": fd_region_ref,
                        "op": "in",
                        "param": "pa_detail_region",
                    }
                ],
                "outputs": [
                    {
                        "id": "ou_id",
                        "from": "co_id",
                        "role": "key",
                        "type": "integer",
                        "label": "订单号",
                    },
                    {
                        "id": "ou_reg",
                        "from": "co_region",
                        "role": "dimension",
                        "type": "text",
                        "label": "销售大区",
                    },
                    {
                        "id": "ou_cust",
                        "from": "co_customer",
                        "role": "dimension",
                        "type": "text",
                        "label": "客户名称",
                    },
                    {
                        "id": "ou_amt",
                        "from": "co_amount",
                        "role": "metric",
                        "type": "decimal",
                        "label": "成交额",
                    },
                ],
                "limit": 200,
            },
        ],
    }
    page_v2 = {
        "schema": "tao.page/1.0",
        "pages": [
            {
                "id": "pg_main",
                "title": "总览",
                "widgets": [
                    *page_v1["pages"][0]["widgets"],
                    {
                        "id": "wg_detail_tbl",
                        "v": 1,
                        "span": 12,
                        "type": "table",
                        "props": {"title": "订单明细表"},
                        "binding": {
                            "plan_id": "pl_detail",
                            "rows": "groups",
                            "columns": ["ou_id", "ou_reg", "ou_cust", "ou_amt"],
                        },
                    },
                ],
            }
        ],
        "panels": [],
    }
    version_v2 = BoardVersion.objects.create(
        board=board,
        version_no=2,
        source=source,
        structure=structure,
        analysis=analysis_v2,
        page=page_v2,
        interaction=interaction_v1,
        content_hash="hash_v2",
        created=owner,
    )

    # V3：包含商品表计划（不含 fd_region 列，用于验证 row_scope 无法限制时返回 422 details.widgets）
    analysis_v3 = {
        **analysis_v1,
        "calibers": [
            *analysis_v1["calibers"],
            {
                "id": "cb_price",
                "term": "商品均价",
                "statement": "全部商品单价均值",
                "inputs": [{"id": "in_price", "meaning": "单价"}],
                "value": {"input": "in_price"},
                "aggregate": "avg",
            },
        ],
        "plans": [
            *analysis_v1["plans"],
            {
                "id": "pl_products",
                "title": "商品均价统计",
                "mode": "aggregate",
                "calibers": [
                    {
                        "caliber_id": "cb_price",
                        "as": "rw_price",
                        "inputs": {"in_price": {"at": "base", "field": fd_prod_price_ref}},
                    }
                ],
                "source": {"source_id": src_ref, "structure_id": st_ref},
                "base": {"table": tb_products_ref, "grain": [fd_prod_id_ref]},
                "metrics": [{"id": "mt_price", "caliber_id": "cb_price"}],
                "outputs": [
                    {
                        "id": "ou_price",
                        "from": "mt_price",
                        "role": "metric",
                        "type": "decimal",
                        "label": "商品均价",
                    }
                ],
                "totals": True,
                "limit": 100,
            },
        ],
    }
    page_v3 = {
        "schema": "tao.page/1.0",
        "pages": [
            {
                "id": "pg_main",
                "title": "总览",
                "widgets": [
                    *page_v1["pages"][0]["widgets"],
                    {
                        "id": "wg_prod_kpi",
                        "v": 1,
                        "span": 6,
                        "type": "kpi",
                        "props": {"title": "商品均价卡"},
                        "binding": {"plan_id": "pl_products", "rows": "total", "value": "ou_price"},
                    },
                ],
            }
        ],
        "panels": [],
    }
    version_v3 = BoardVersion.objects.create(
        board=board,
        version_no=3,
        source=source,
        structure=structure,
        analysis=analysis_v3,
        page=page_v3,
        interaction=interaction_v1,
        content_hash="hash_v3",
        created=owner,
    )

    file_version = None
    binding_v1 = None
    if kind in ("excel", "csv"):
        file_version = SourceFileVersion.objects.create(
            source=source,
            version_no=1,
            original_name="sales_2026.xlsx",
            format="xlsx",
            size_bytes=1024,
            sha256="a" * 64,
            structure_id=structure.id,
            status="ready",
            uploaded=owner,
        )
        SourceFileContent.objects.create(
            file_version=file_version,
            storage_key="files/raw.xlsx",
            parsed_key="files/parsed.parquet",
        )
        source.current_file_version = file_version
        source.save(update_fields=["current_file_version"])
        binding_v1 = VersionDataBinding.objects.create(
            version=version_v1,
            source_id=source.id,
            file_version_id=file_version.id,
            structure_id=structure.id,
            state="current",
            checked_file_version=file_version,
            binding_no=1,
        )

    return {
        "source": source,
        "structure": structure,
        "board": board,
        "v1": version_v1,
        "v2": version_v2,
        "v3": version_v3,
        "tb_orders": tb_orders,
        "tb_orders_ref": tb_orders_ref,
        "fd_region": fd_region,
        "fd_region_ref": fd_region_ref,
        "fd_customer_ref": fd_customer_ref,
        "file_version": file_version,
        "binding_v1": binding_v1,
    }


def _share_payload(
    version: BoardVersion,
    *,
    row_scope: list[dict[str, Any]] | None = None,
    allow_detail: bool = False,
    expires_in_days: int | None = 7,
    password: str | None = None,
) -> dict[str, Any]:
    return {
        "version_id": encode_id("version", version.id),
        "row_scope": row_scope or [],
        "allow_detail": allow_detail,
        "expires_in_days": expires_in_days,
        "password": password,
        "theme": {"accent": "violet", "mode": "light"},
        "risk_acknowledged": True,
    }


class ShareCreateAndConcurrencyTests(RealDbTestCase):
    """创建、复制原链接、幂等防泄密、20 线程并发唯一与行范围校验。"""

    def setUp(self):
        self.admin = _make_user("admin01", role="admin")
        self.owner = _make_user("owner01")
        self.other = _make_user("other01")
        self.env = _setup_catalog_and_board(self.owner, self.admin)
        self.board_ref = encode_id("board", self.env["board"].id)

    def test_first_click_requires_settings_and_repeat_returns_same_link(self):
        client = Client()
        _login(client, "owner01")

        # 尚无有效链接且不传正文 → 409 SHARE_SETTINGS_REQUIRED
        empty = _send(
            client,
            "post",
            f"/boards/{self.board_ref}/share",
            None,
            **{"Idempotency-Key": "idem-empty-001"},
        )
        self.assertEqual(
            (empty.status_code, empty.json()["code"]), (409, "SHARE_SETTINGS_REQUIRED")
        )
        self.assertEqual(ShareLink.objects.count(), 0)

        # 捕获日志，确认链接密钥与密码不落日志、审计和幂等记录
        records: list[str] = []

        class _Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(str(record.__dict__))

        handler = _Capture()
        sharing_logger = logging.getLogger("tao.sharing")
        req_logger = logging.getLogger("tao.request")
        sharing_logger.addHandler(handler)
        req_logger.addHandler(handler)
        prev_level = sharing_logger.level
        sharing_logger.setLevel(logging.INFO)
        try:
            body = _share_payload(
                self.env["v1"],
                row_scope=[{"field": self.env["fd_region_ref"], "in": ["华东"]}],
                expires_in_days=7,
                password=SHARE_PASS,
            )
            created = _send(
                client,
                "post",
                f"/boards/{self.board_ref}/share",
                body,
                **{"Idempotency-Key": "idem-create-001"},
            )
        finally:
            sharing_logger.removeHandler(handler)
            req_logger.removeHandler(handler)
            sharing_logger.setLevel(prev_level)

        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created["Cache-Control"], "no-store")
        data = created.json()
        self.assertTrue(data["created"])
        self.assertTrue(data["has_password"])
        self.assertIsNotNone(data["expires_at"])
        secret = _extract_secret(data["url"])
        self.assertIn(f"/s/{data['share_id']}#k={secret}", data["url"])

        # 幂等重放：同一键+同正文返回 201 且重新解密出同一 URL，但库里幂等记录不含链接/密钥/密码
        replayed = _send(
            client,
            "post",
            f"/boards/{self.board_ref}/share",
            body,
            **{"Idempotency-Key": "idem-create-001"},
        )
        self.assertEqual(replayed.status_code, 201)
        self.assertEqual(replayed["Cache-Control"], "no-store")
        self.assertEqual(replayed.json(), data)

        # 同一键换密码 → 422 IDEMPOTENCY_MISMATCH
        mismatch = _send(
            client,
            "post",
            f"/boards/{self.board_ref}/share",
            {**body, "password": "DifferentPass99"},
            **{"Idempotency-Key": "idem-create-001"},
        )
        self.assertEqual(
            (mismatch.status_code, mismatch.json()["code"]), (422, "IDEMPOTENCY_MISMATCH")
        )

        # 再次点击分享（无正文或带新密码/新有效期）→ 200 created=False，返回原链接，新设置不生效
        copy_only = _send(
            client,
            "post",
            f"/boards/{self.board_ref}/share",
            None,
            **{"Idempotency-Key": "idem-copy-002"},
        )
        self.assertEqual(copy_only.status_code, 200)
        self.assertEqual(copy_only["Cache-Control"], "no-store")
        self.assertFalse(copy_only.json()["created"])
        self.assertEqual(copy_only.json()["url"], data["url"])

        copy_with_new = _send(
            client,
            "post",
            f"/boards/{self.board_ref}/share",
            _share_payload(self.env["v1"], expires_in_days=30, password=None),
            **{"Idempotency-Key": "idem-copy-003"},
        )
        self.assertEqual(copy_with_new.status_code, 200)
        self.assertFalse(copy_with_new.json()["created"])
        self.assertEqual(copy_with_new.json()["url"], data["url"])
        self.assertTrue(copy_with_new.json()["has_password"])
        self.assertEqual(copy_with_new.json()["expires_at"], data["expires_at"])

        # 检查日志、审计与幂等记录均不含完整链接、密钥与明文密码
        with connection.cursor() as cur:
            cur.execute("SELECT response::text, request_hash FROM idempotency_record")
            idem_dump = str(cur.fetchall())
        audit_dump = str(list(AuditLog.objects.values("action", "detail")))
        log_dump = "\n".join(records)
        for blob in (idem_dump, audit_dump, log_dump):
            self.assertNotIn(data["url"], blob)
            self.assertNotIn(secret, blob)
            self.assertNotIn(SHARE_PASS, blob)

        # GET /boards/{id}/share 带 ETag，且不含链接本身
        board_share = _send(client, "get", f"/boards/{self.board_ref}/share")
        self.assertEqual(board_share.status_code, 200)
        self.assertEqual(board_share["ETag"], '"1"')
        bs_json = board_share.json()
        self.assertEqual(bs_json["current"]["share_id"], data["share_id"])
        self.assertEqual(bs_json["current"]["row_scope"][0]["name"], "销售大区")
        self.assertIsNone(bs_json["previous"])
        self.assertNotIn(secret, board_share.content.decode())

        # 非所有者访问返回 404
        other_client = Client()
        _login(other_client, "other01")
        self.assertEqual(
            _send(other_client, "get", f"/boards/{self.board_ref}/share").status_code, 404
        )

    def test_twenty_concurrent_shares_create_only_one_link_with_same_url(self):
        # 预先建立 20 个已登录客户端，让屏障真正把 20 个分享请求对齐到同一时刻
        clients = []
        for i in range(20):
            c = Client()
            _login(c, "owner01", addr=f"10.0.1.{i}")
            clients.append(c)

        def worker(i: int):
            payload = _share_payload(
                self.env["v1"],
                expires_in_days=7 + i,
                password=f"ThreadPass{i:02d}!",
            )
            resp = _send(
                clients[i],
                "post",
                f"/boards/{self.board_ref}/share",
                payload,
                addr=f"10.0.1.{i}",
                **{"Idempotency-Key": f"idem-concurrent-{i:03d}"},
            )
            return resp.status_code, resp.json()

        results = in_threads(20, worker)
        statuses = [code for code, _ in results]
        urls = {body["url"] for _, body in results}
        share_ids = {body["share_id"] for _, body in results}

        self.assertEqual(statuses.count(201), 1, statuses)
        self.assertEqual(statuses.count(200), 19, statuses)
        self.assertEqual(len(urls), 1)
        self.assertEqual(len(share_ids), 1)
        self.assertEqual(ShareLink.objects.count(), 1)
        self.assertEqual(sum(1 for _, b in results if b["created"]), 1)

    def test_concurrent_reshare_at_expiry_creates_only_one_new_link(self):
        import hashlib

        from tao.common import crypto

        old_id = new_uuid()
        old_secret = "old-expired-secret-0001"
        sealed = crypto.seal(old_secret.encode("ascii"), aad=old_id.bytes)
        ShareLink.objects.create(
            id=old_id,
            board=self.env["board"],
            version_id=self.env["v1"].id,
            created=self.owner,
            secret_hash=hashlib.sha256(old_secret.encode("ascii")).digest(),
            secret_ciphertext=sealed.ciphertext,
            secret_nonce=sealed.nonce,
            key_version=sealed.key_version,
            row_scope=[],
            allow_detail=False,
            theme_accent="violet",
            theme_mode="light",
            expires_at=timezone.now() - timedelta(seconds=1),
        )

        clients = []
        for i in range(10):
            c = Client()
            _login(c, "owner01", addr=f"10.0.2.{i}")
            clients.append(c)

        def worker(i: int):
            resp = _send(
                clients[i],
                "post",
                f"/boards/{self.board_ref}/share",
                _share_payload(self.env["v1"], expires_in_days=7),
                addr=f"10.0.2.{i}",
                **{"Idempotency-Key": f"idem-exp-race-{i:03d}"},
            )
            return resp.status_code, resp.json()

        results = in_threads(10, worker)
        self.assertEqual([c for c, _ in results].count(201), 1)
        self.assertEqual([c for c, _ in results].count(200), 9)
        self.assertEqual(len({b["url"] for _, b in results}), 1)
        self.assertEqual(ShareLink.objects.count(), 2)
        self.assertEqual(ShareLink.objects.get(id=old_id).revoke_reason, "expired")
        self.assertEqual(ShareLink.objects.filter(revoked_at__isnull=True).count(), 1)

    def test_concurrent_share_create_and_access_revoke_never_leaves_active_share(self):
        from tao.accounts.service import CurrentUser

        owner_client = Client()
        _login(owner_client, "owner01", addr="10.0.3.1")
        admin_cu = CurrentUser(
            id=self.admin.id,
            login_name=self.admin.login_name,
            display_name=self.admin.display_name,
            role="admin",
            session_epoch=self.admin.session_epoch,
        )
        src = self.env["source"]

        def race(i: int):
            if i == 0:
                resp = _send(
                    owner_client,
                    "post",
                    f"/boards/{self.board_ref}/share",
                    _share_payload(self.env["v1"]),
                    addr="10.0.3.1",
                    **{"Idempotency-Key": "idem-race-revoke-001"},
                )
                return ("share", resp.status_code)
            replace_access_policy(
                admin_cu,
                src.id,
                user_ids=[],
                tables=[],
                expected_version=src.row_version,
                dry_run=False,
            )
            return ("revoke", 200)

        outcomes = dict(in_threads(2, race))
        self.assertEqual(outcomes["revoke"], 200)
        self.assertIn(outcomes["share"], (201, 403))
        # 无论哪一方先拿到 data_source 锁，收回之后都不允许残留有效分享
        self.assertEqual(ShareLink.objects.filter(revoked_at__isnull=True).count(), 0)
        # 立即重新授权，仍不应有任何有效分享复活
        SourceGrant.objects.create(source=src, user=self.owner, granted=self.admin)
        self.assertEqual(ShareLink.objects.filter(revoked_at__isnull=True).count(), 0)

    def test_weak_password_and_unsupported_row_scope_return_422_with_widgets(self):
        client = Client()
        _login(client, "owner01")

        # 弱密码和不足 8 位被拒绝且不回显密码
        for bad in ("short", "12345678", "password1", "aaaaaaaa"):
            resp = _send(
                client,
                "post",
                f"/boards/{self.board_ref}/share",
                _share_payload(self.env["v1"], password=bad),
                **{"Idempotency-Key": f"idem-weak-{bad}-001"},
            )
            self.assertEqual(resp.status_code, 422, bad)
            self.assertNotIn(bad, resp.content.decode())

        # V3 里的商品均价卡不具备 fd_region 列，指定按大区限制应返回 422 并列出该组件
        bad_scope = _send(
            client,
            "post",
            f"/boards/{self.board_ref}/share",
            _share_payload(
                self.env["v3"],
                row_scope=[{"field": self.env["fd_region_ref"], "in": ["华东"]}],
            ),
            **{"Idempotency-Key": "idem-scope-unsupported-001"},
        )
        self.assertEqual(bad_scope.status_code, 422, bad_scope.content)
        body = bad_scope.json()
        self.assertEqual(body["code"], "VALIDATION_FAILED")
        widgets = body["details"]["widgets"]
        self.assertEqual(len(widgets), 1)
        self.assertEqual(widgets[0]["widget_id"], "wg_prod_kpi")
        self.assertEqual(widgets[0]["title"], "商品均价卡")
        self.assertEqual(widgets[0]["page_title"], "总览")
        self.assertEqual(ShareLink.objects.count(), 0)


class ShareLifecycleAndHooksTests(RealDbTestCase):
    """到期、撤销、归档、失权永久失效、维护暂停恢复、账号停用与管理员撤销。"""

    def setUp(self):
        self.admin = _make_user("admin01", role="admin")
        self.owner = _make_user("owner01")
        self.receiver = _make_user("recv01")
        self.env = _setup_catalog_and_board(self.owner, self.admin)
        self.board_ref = encode_id("board", self.env["board"].id)

    def _create_share(
        self,
        *,
        version: BoardVersion | None = None,
        password: str | None = None,
        expires_in_days: int | None = 7,
        allow_detail: bool = False,
        row_scope: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str, Client]:
        owner_client = Client()
        _login(owner_client, "owner01")
        resp = _send(
            owner_client,
            "post",
            f"/boards/{self.board_ref}/share",
            _share_payload(
                version or self.env["v1"],
                password=password,
                expires_in_days=expires_in_days,
                allow_detail=allow_detail,
                row_scope=row_scope,
            ),
            **{"Idempotency-Key": f"idem-{new_uuid().hex[:16]}"},
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.json()
        return data["share_id"], _extract_secret(data["url"]), owner_client

    def _open_guest(self, share_id: str, secret: str, password: str | None = None) -> Client:
        g = Client()
        resp = _send(
            g,
            "post",
            f"/share/{share_id}/session",
            {"secret": secret, "password": password},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return g

    def test_expiry_rejects_guest_allows_new_share_and_db_guard_forbids_revive(self):
        share_id, secret, owner_client = self._create_share(expires_in_days=7)
        guest_client = self._open_guest(share_id, secret)
        self.assertEqual(_send(guest_client, "get", f"/share/{share_id}/page").status_code, 200)

        # 直接改写 expires_at 应被 share_link_guard 触发器拒绝
        share_uuid = decode_id("share", share_id)
        with self.assertRaises(DatabaseError):
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE share_link SET expires_at = now() + interval '30 days' WHERE id = %s",
                    [share_uuid],
                )

        # 构造一条已到期但尚未落 revoked_at 的链接（插入时直接写入过去时间）
        ShareLink.objects.filter(id=share_uuid).delete()
        expired_id = new_uuid()
        expired_secret = "expired-secret-token-123456"
        import hashlib

        from tao.common import crypto

        sealed = crypto.seal(expired_secret.encode("ascii"), aad=expired_id.bytes)
        ShareLink.objects.create(
            id=expired_id,
            board=self.env["board"],
            version_id=self.env["v1"].id,
            created=self.owner,
            secret_hash=hashlib.sha256(expired_secret.encode("ascii")).digest(),
            secret_ciphertext=sealed.ciphertext,
            secret_nonce=sealed.nonce,
            key_version=sealed.key_version,
            row_scope=[],
            allow_detail=False,
            theme_accent="violet",
            theme_mode="light",
            expires_at=timezone.now() - timedelta(minutes=5),
        )
        expired_ref = encode_id("share", expired_id)

        # 访客被拒 410 SHARE_ENDED（且不泄露具体原因）
        g_resp = _send(
            Client(), "post", f"/share/{expired_ref}/session", {"secret": expired_secret}
        )
        self.assertEqual((g_resp.status_code, g_resp.json()["code"]), (410, "SHARE_ENDED"))
        self.assertNotIn("expired", g_resp.content.decode().lower())

        # 所有者查看看板分享：current 为空，previous 标明 expired
        bs = _send(owner_client, "get", f"/boards/{self.board_ref}/share").json()
        self.assertIsNone(bs["current"])
        self.assertEqual(bs["previous"]["end_reason"], "expired")

        # 所有者重新分享 → 惰性把旧链接写为 expired 并生成全新链接
        recreated = _send(
            owner_client,
            "post",
            f"/boards/{self.board_ref}/share",
            _share_payload(self.env["v1"], expires_in_days=None),
            **{"Idempotency-Key": "idem-recreate-after-expiry"},
        )
        self.assertEqual(recreated.status_code, 201)
        new_id = recreated.json()["share_id"]
        self.assertNotEqual(new_id, expired_ref)

        old_row = ShareLink.objects.get(id=expired_id)
        self.assertEqual(old_row.revoke_reason, "expired")
        self.assertEqual(old_row.revoked_at, old_row.expires_at)

        # 尝试复活已失效链接被数据库触发器拒绝
        with self.assertRaises(DatabaseError):
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE share_link SET revoked_at = NULL, revoke_reason = NULL WHERE id = %s",
                    [expired_id],
                )

    def test_revoke_archive_and_access_revoked_are_permanent(self):
        # 1) 所有者取消分享：天然幂等，返回首次时间与原因，不重复写审计
        share_id, secret, owner_client = self._create_share()
        guest_client = self._open_guest(share_id, secret)

        r1 = _send(owner_client, "post", f"/shares/{share_id}/revoke")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["end_reason"], "revoked")
        r2 = _send(owner_client, "post", f"/shares/{share_id}/revoke")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json(), r1.json())
        self.assertEqual(AuditLog.objects.filter(action="share.revoke").count(), 1)
        self.assertEqual(_send(guest_client, "get", f"/share/{share_id}/page").status_code, 410)

        # 2) 看板归档事件：同事务标记 archived；恢复看板不复活旧链接
        share_id2, secret2, _ = self._create_share()
        guest2 = self._open_guest(share_id2, secret2)
        with atomic():
            Board.objects.filter(id=self.env["board"].id).update(archived_at=timezone.now())
            events.emit(BoardArchived(board_id=self.env["board"].id))
        row2 = ShareLink.objects.get(id=decode_id("share", share_id2))
        self.assertEqual(row2.revoke_reason, "archived")
        self.assertEqual(row2.scope_revision, 2)
        # 恢复看板
        Board.objects.filter(id=self.env["board"].id).update(archived_at=None)
        self.assertEqual(_send(guest2, "get", f"/share/{share_id2}/page").status_code, 410)
        self.assertEqual(
            _send(Client(), "post", f"/share/{share_id2}/session", {"secret": secret2}).status_code,
            410,
        )

        # 3) 收回来源授权事件（经由 catalog.policy 真实收回）→ 立即重新授权仍不复活
        share_id3, secret3, _ = self._create_share()
        admin_actor = _make_user("admin02", role="admin")
        from tao.accounts.service import CurrentUser

        admin_cu = CurrentUser(
            id=admin_actor.id,
            login_name=admin_actor.login_name,
            display_name=admin_actor.display_name,
            role="admin",
            session_epoch=admin_actor.session_epoch,
        )
        src = self.env["source"]
        replace_access_policy(
            admin_cu,
            src.id,
            user_ids=[],
            tables=[],
            expected_version=src.row_version,
            dry_run=False,
        )
        row3 = ShareLink.objects.get(id=decode_id("share", share_id3))
        self.assertEqual(row3.revoke_reason, "access_lost")
        self.assertIsNotNone(row3.revoked_at)

        # 立即重新授权（期间无人访问链接），旧链接仍永久失效
        SourceGrant.objects.create(source=src, user=self.owner, granted=admin_actor)
        res = _send(Client(), "post", f"/share/{share_id3}/session", {"secret": secret3})
        self.assertEqual((res.status_code, res.json()["code"]), (410, "SHARE_ENDED"))

        # 4) 交接后按新所有者判定失权：收回原创建人授权不影响链接，收回新所有者才失效
        share_id4, secret4, _ = self._create_share()
        SourceGrant.objects.create(source=src, user=self.receiver, granted=admin_actor)
        Board.objects.filter(id=self.env["board"].id).update(owner=self.receiver)
        with atomic():
            SourceGrant.objects.filter(source=src, user=self.owner, revoked_at__isnull=True).update(
                revoked_at=timezone.now(), end_reason="revoked"
            )
            events.emit(SourceAccessRevoked(source_id=src.id, user_ids=(self.owner.id,)))
        # 新所有者仍有授权，链接仍有效
        g4 = self._open_guest(share_id4, secret4)
        self.assertEqual(_send(g4, "get", f"/share/{share_id4}/page").status_code, 200)
        # 交接后接收人可管理并复制同一条链接，原所有者收到 404
        recv_client = Client()
        _login(recv_client, "recv01")
        copied = _send(
            recv_client,
            "post",
            f"/boards/{self.board_ref}/share",
            None,
            **{"Idempotency-Key": "idem-recv-copy-001"},
        )
        self.assertEqual(copied.status_code, 200)
        self.assertEqual(copied.json()["share_id"], share_id4)

    def test_maintenance_pause_and_resume_preserves_link(self):
        share_id, secret, owner_client = self._create_share()
        guest_client = self._open_guest(share_id, secret)

        # 来源进入维护：访客收到 503 SHARE_PAUSED；所有者仍能复制链接
        DataSource.objects.filter(id=self.env["source"].id).update(status="maintenance")
        paused_page = _send(guest_client, "get", f"/share/{share_id}/page")
        self.assertEqual(
            (paused_page.status_code, paused_page.json()["code"]), (503, "SHARE_PAUSED")
        )
        paused_sess = _send(Client(), "post", f"/share/{share_id}/session", {"secret": secret})
        self.assertEqual(
            (paused_sess.status_code, paused_sess.json()["code"]), (503, "SHARE_PAUSED")
        )

        owner_copy = _send(
            owner_client,
            "post",
            f"/boards/{self.board_ref}/share",
            None,
            **{"Idempotency-Key": "idem-copy-while-paused"},
        )
        self.assertEqual(owner_copy.status_code, 200)
        self.assertEqual(owner_copy.json()["share_id"], share_id)

        listed = _send(owner_client, "get", "/shares?state=paused").json()
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(listed["items"][0]["state"], "paused")

        # 结束维护：原链接自动恢复，无需修改 share_link
        DataSource.objects.filter(id=self.env["source"].id).update(status="active")
        resumed = _send(guest_client, "get", f"/share/{share_id}/page")
        self.assertEqual(resumed.status_code, 200)

    def test_disabled_owner_keeps_guest_access_and_admin_can_revoke_only_when_disabled(self):
        share_id, secret, _ = self._create_share()
        guest_client = self._open_guest(share_id, secret)

        admin_client = Client()
        _login(admin_client, "admin01")
        owner_ref = encode_id("user", self.owner.id)

        # 所有者仍启用时，管理员列表可见（不含链接和范围），但直接撤销返回 409 STATE_CONFLICT
        admin_list = _send(admin_client, "get", f"/admin/users/{owner_ref}/shares")
        self.assertEqual(admin_list.status_code, 200)
        items = admin_list.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(
            set(items[0].keys()), {"share_id", "board_title", "created_at", "expires_at", "state"}
        )
        self.assertNotIn(secret, admin_list.content.decode())

        refused = _send(admin_client, "post", f"/admin/shares/{share_id}/revoke")
        self.assertEqual((refused.status_code, refused.json()["code"]), (409, "STATE_CONFLICT"))

        # 非管理员无权访问管理员接口
        member_client = Client()
        _login(member_client, "owner01")
        self.assertEqual(
            _send(member_client, "post", f"/admin/shares/{share_id}/revoke").status_code, 403
        )

        # 停用所有者账号：访客照常访问！
        UserAccount.objects.filter(id=self.owner.id).update(is_active=False, session_epoch=2)
        self.assertEqual(_send(guest_client, "get", f"/share/{share_id}/page").status_code, 200)

        # 停用后管理员可直接撤销，并写审计，重复撤销幂等
        revoked = _send(admin_client, "post", f"/admin/shares/{share_id}/revoke")
        self.assertEqual(revoked.status_code, 200, revoked.content)
        self.assertEqual(revoked.json()["end_reason"], "admin_revoked")
        revoked_again = _send(admin_client, "post", f"/admin/shares/{share_id}/revoke")
        self.assertEqual(revoked_again.json(), revoked.json())

        entry = AuditLog.objects.filter(action="share.admin_revoke").get()
        self.assertEqual(entry.actor_id, self.admin.id)
        self.assertEqual(entry.target_id, decode_id("share", share_id))

        # 撤销后访客立即可见 410 SHARE_ENDED
        self.assertEqual(_send(guest_client, "get", f"/share/{share_id}/page").status_code, 410)


class ShareBindingGuestAndQueryTests(RealDbTestCase):
    """更新绑定预览与生效、访客密码与单访问者锁定、文件解除绑定与只读取数上下文。"""

    def setUp(self):
        self.admin = _make_user("admin01", role="admin")
        self.owner = _make_user("owner01")
        self.env = _setup_catalog_and_board(self.owner, self.admin)
        self.board_ref = encode_id("board", self.env["board"].id)

    def _create_share(
        self, *, version: BoardVersion | None = None, **kwargs: Any
    ) -> tuple[str, str, Client]:
        owner_client = Client()
        _login(owner_client, "owner01")
        resp = _send(
            owner_client,
            "post",
            f"/boards/{self.board_ref}/share",
            _share_payload(version or self.env["v1"], **kwargs),
            **{"Idempotency-Key": f"idem-{new_uuid().hex[:16]}"},
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.json()
        return data["share_id"], _extract_secret(data["url"]), owner_client

    def test_update_binding_preview_confirm_and_invalidates_old_guest_session(self):
        share_id, secret, owner_client = self._create_share(
            row_scope=[{"field": self.env["fd_region_ref"], "in": ["华东"]}],
            allow_detail=False,
        )
        guest_client = Client()
        self.assertEqual(
            _send(
                guest_client, "post", f"/share/{share_id}/session", {"secret": secret}
            ).status_code,
            200,
        )
        self.assertEqual(_send(guest_client, "get", f"/share/{share_id}/page").status_code, 200)

        v2_ref = encode_id("version", self.env["v2"].id)
        update_body = {
            "version_id": v2_ref,
            "row_scope": [{"field": self.env["fd_region_ref"], "in": ["华东", "华南"]}],
            "allow_detail": True,
            "dry_run": True,
            "confirmed": False,
        }

        # 缺少 If-Match → 428；修订号不符 → 412
        self.assertEqual(
            _send(owner_client, "put", f"/shares/{share_id}/binding", update_body).status_code, 428
        )
        self.assertEqual(
            _send(
                owner_client,
                "put",
                f"/shares/{share_id}/binding",
                update_body,
                **{"If-Match": '"99"'},
            ).status_code,
            412,
        )

        # dry_run 预览：返回新增字段（订单号、客户名称）、新增组件（订单明细表）和新增明细表（订单表），不写库
        preview = _send(
            owner_client,
            "put",
            f"/shares/{share_id}/binding",
            update_body,
            **{"If-Match": '"1"'},
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(preview["ETag"], '"1"')
        pdata = preview.json()
        self.assertFalse(pdata["applied"])
        self.assertEqual(pdata["revision"], 1)
        self.assertIn(
            self.env["fd_customer_ref"], [f["field_id"] for f in pdata["added"]["fields"]]
        )
        self.assertEqual([w["widget_id"] for w in pdata["added"]["widgets"]], ["wg_detail_tbl"])
        self.assertEqual(
            [t["table_id"] for t in pdata["added"]["detail_tables"]],
            [self.env["tb_orders_ref"]],
        )
        # 预览不改动旧会话，访客仍可访问 V1
        v1_page = _send(guest_client, "get", f"/share/{share_id}/page")
        self.assertEqual((v1_page.status_code, v1_page.json()["version_no"]), (200, 1))

        # confirmed 生效：修订号加一，旧访客会话立即可见 401 UNAUTHENTICATED
        applied = _send(
            owner_client,
            "put",
            f"/shares/{share_id}/binding",
            {**update_body, "dry_run": False, "confirmed": True},
            **{"If-Match": '"1"'},
        )
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(applied["ETag"], '"2"')
        self.assertTrue(applied.json()["applied"])
        self.assertEqual(applied.json()["revision"], 2)

        stale = _send(guest_client, "get", f"/share/{share_id}/page")
        self.assertEqual((stale.status_code, stale.json()["code"]), (401, "UNAUTHENTICATED"))

        # 重新提交密钥后拿到新会话，可以看到 V2
        self.assertEqual(
            _send(
                guest_client, "post", f"/share/{share_id}/session", {"secret": secret}
            ).status_code,
            200,
        )
        v2_page = _send(guest_client, "get", f"/share/{share_id}/page")
        self.assertEqual((v2_page.status_code, v2_page.json()["version_no"]), (200, 2))
        self.assertTrue(v2_page.json()["allow_detail"])

    def test_password_lock_is_per_visitor_and_cookies_are_scoped(self):
        share_id, secret, owner_client = self._create_share(password=SHARE_PASS)

        # 不存在的分享与错误密钥均返回 404
        missing_resp = _send(
            Client(), "post", f"/share/{encode_id('share', new_uuid())}/session", {"secret": secret}
        )
        wrong_secret = _send(
            Client(), "post", f"/share/{share_id}/session", {"secret": "wrong-key"}
        )
        self.assertEqual(missing_resp.status_code, 404)
        self.assertEqual(wrong_secret.status_code, 404)
        self.assertEqual(missing_resp.json()["code"], wrong_secret.json()["code"])

        # 未提交密码 → 401 SHARE_PASSWORD_REQUIRED，且响应不含看板名称
        visitor_a = Client()
        need_pw = _send(visitor_a, "post", f"/share/{share_id}/session", {"secret": secret})
        self.assertEqual(
            (need_pw.status_code, need_pw.json()["code"]), (401, "SHARE_PASSWORD_REQUIRED")
        )
        self.assertNotIn("华东销售看板", need_pw.content.decode())
        self.assertIn(guest.VISITOR_COOKIE_NAME, visitor_a.cookies)

        # 访客 A 连续输错 4 次，依次返回剩余次数 4, 3, 2, 1
        for expected_remaining in (4, 3, 2, 1):
            wrong = _send(
                visitor_a,
                "post",
                f"/share/{share_id}/session",
                {"secret": secret, "password": WRONG_SHARE_PASS},
            )
            self.assertEqual(
                (wrong.status_code, wrong.json()["code"]), (401, "SHARE_PASSWORD_WRONG")
            )
            self.assertEqual(wrong.json()["details"]["remaining_attempts"], expected_remaining)

        # 第 5 次输错 → 429 SHARE_LOCKED（带 Retry-After）
        locked = _send(
            visitor_a,
            "post",
            f"/share/{share_id}/session",
            {"secret": secret, "password": WRONG_SHARE_PASS},
        )
        self.assertEqual((locked.status_code, locked.json()["code"]), (429, "SHARE_LOCKED"))
        self.assertTrue(800 <= int(locked["Retry-After"]) <= 900)

        # 锁定期间即使输入正确密码仍被拒绝 429 SHARE_LOCKED
        still_locked = _send(
            visitor_a,
            "post",
            f"/share/{share_id}/session",
            {"secret": secret, "password": SHARE_PASS},
        )
        self.assertEqual(
            (still_locked.status_code, still_locked.json()["code"]), (429, "SHARE_LOCKED")
        )

        # 另一访问者 B 不受影响，输入正确密码正常进入
        visitor_b = Client()
        ok_b = _send(
            visitor_b,
            "post",
            f"/share/{share_id}/session",
            {"secret": secret, "password": SHARE_PASS},
        )
        self.assertEqual(ok_b.status_code, 200, ok_b.content)
        cookie = ok_b.cookies[guest.SESSION_COOKIE_NAME]
        self.assertEqual(cookie["path"], f"/api/v1/share/{share_id}")
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")

        # 访客 B 读取页面：仅含简明口径，不含计划全文、物理表名与确认过程
        page_resp = _send(visitor_b, "get", f"/share/{share_id}/page")
        self.assertEqual(page_resp.status_code, 200, page_resp.content)
        page_text = page_resp.content.decode()
        page_json = page_resp.json()
        self.assertEqual(page_json["title"], "华东销售看板")
        self.assertEqual(
            page_json["calibers"],
            [{"term": "成交总额", "statement": "有效订单的成交额合计", "plan_ids": ["pl_summary"]}],
        )
        self.assertNotIn("cc_001", page_text)
        self.assertNotIn("cl_001", page_text)
        self.assertNotIn("orders", page_text)
        self.assertNotIn("pl_summary_sql", page_text)

        # 所有者的登录会话不能直接访问访客接口
        self.assertEqual(_send(owner_client, "get", f"/share/{share_id}/page").status_code, 401)

        # 同一地址频繁领取新访客标识触发 429 RATE_LIMITED
        with mock.patch.object(limits, "SHARE_VISITOR_MAX_PER_HOUR", 2):
            for _ in range(2):
                r = _send(
                    Client(),
                    "post",
                    f"/share/{share_id}/session",
                    {"secret": secret},
                    addr="10.9.9.9",
                )
                self.assertEqual(r.status_code, 401)
            blocked = _send(
                Client(),
                "post",
                f"/share/{share_id}/session",
                {"secret": secret},
                addr="10.9.9.9",
            )
            self.assertEqual((blocked.status_code, blocked.json()["code"]), (429, "RATE_LIMITED"))

    def test_guest_query_and_members_context_detail_and_diff_sanitization(self):
        share_id, secret, _ = self._create_share(
            version=self.env["v2"],
            row_scope=[{"field": self.env["fd_region_ref"], "in": ["华东"]}],
            allow_detail=False,
        )
        g = Client()
        self.assertEqual(
            _send(g, "post", f"/share/{share_id}/session", {"secret": secret}).status_code, 200
        )

        # 未授权明细时请求明细计划（取数与候选值）均返回 403 ACCESS_REVOKED
        detail_resp = _send(g, "post", f"/share/{share_id}/plans/pl_detail/data", {})
        self.assertEqual(
            (detail_resp.status_code, detail_resp.json()["code"]), (403, "ACCESS_REVOKED")
        )
        detail_members = _send(
            g, "get", f"/share/{share_id}/plans/pl_detail/members/pa_detail_region"
        )
        self.assertEqual(
            (detail_members.status_code, detail_members.json()["code"]), (403, "ACCESS_REVOKED")
        )

        captured_ctx: list[AccessContext] = []

        async def fake_run_plan(req, ctx: AccessContext) -> QueryResult:
            # 直接触发真实注册的 check_share_access 钩子核验权限上下文
            granted = await sync_to_async(access.verify)(ctx)
            self.assertEqual(granted.owner_id, self.owner.id)
            self.assertFalse(granted.allow_detail)
            captured_ctx.append(ctx)
            return QueryResult(
                execution_id=new_uuid(),
                plan_id=req.plan_id,
                read_at="2026-12-27T12:00:00+08:00",
                read_mode="snapshot",
                rounds=1,
                window=None,
                coverage=None,
                columns=(
                    ColumnInfo("ou_region", "text", "销售大区"),
                    ColumnInfo("ou_gmv", "decimal", "成交总额"),
                ),
                rows=[["华东", "100.00"]],
                totals=[None, "100.00"],
                truncated=False,
                next_cursor=None,
                notices=({"kind": "orphan_rows", "message": "内部提示", "rows": 1},),
            )

        with mock.patch.object(query_service, "run_plan", side_effect=fake_run_plan):
            data_resp = _send(g, "post", f"/share/{share_id}/plans/pl_summary/data", {})
        self.assertEqual(data_resp.status_code, 200, data_resp.content)
        body = data_resp.json()
        self.assertEqual(body["rows"], [["华东", "100.00"]])
        self.assertEqual(body["notices"], [])  # 访客不返回预览提示
        self.assertEqual(len(captured_ctx), 1)
        ctx = captured_ctx[0]
        self.assertEqual(ctx.actor, "share")
        assert ctx.share is not None
        self.assertEqual(
            ctx.share.row_scope,
            (RowScope(field_id=self.env["fd_region"].id, values=("华东",)),),
        )

        # 核对失败时必须剥离 details.diff，不向访客泄露差异
        async def failing_run_plan(req, ctx: AccessContext):
            raise Problem(
                "VERIFICATION_FAILED",
                details={"execution_id": "ex_1", "diff": [{"group": ["华东"], "values": []}]},
            )

        with mock.patch.object(query_service, "run_plan", side_effect=failing_run_plan):
            ver_fail = _send(g, "post", f"/share/{share_id}/plans/pl_summary/data", {})
        self.assertEqual(
            (ver_fail.status_code, ver_fail.json()["code"]), (409, "VERIFICATION_FAILED")
        )
        self.assertNotIn("diff", ver_fail.json()["details"])
        self.assertEqual(ver_fail.json()["details"]["execution_id"], "ex_1")

        # 候选值路由同样传递带分享范围的 AccessContext
        with mock.patch.object(query_service, "members", return_value=["华东"]) as mock_members:
            m_resp = _send(g, "get", f"/share/{share_id}/plans/pl_summary/members/pa_region?q=华")
        self.assertEqual(m_resp.status_code, 200, m_resp.content)
        self.assertEqual(m_resp.json(), {"items": ["华东"], "truncated": False})
        _, _, _, called_ctx = mock_members.call_args.args
        self.assertEqual(called_ctx.actor, "share")
        self.assertEqual(called_ctx.share.share_id, decode_id("share", share_id))

    def test_file_source_detached_held_privacy_and_no_access_reconcile(self):
        fenv = _setup_catalog_and_board(
            self.owner, self.admin, kind="excel", scope="personal", title="个人文件看板"
        )
        fboard_ref = encode_id("board", fenv["board"].id)
        owner_client = Client()
        _login(owner_client, "owner01")

        # 解除数据绑定时不能创建分享 → 409 DATA_DETACHED
        VersionDataBinding.objects.filter(version_id=fenv["v1"].id).update(
            state="detached", file_version_id=None
        )
        blocked = _send(
            owner_client,
            "post",
            f"/boards/{fboard_ref}/share",
            _share_payload(fenv["v1"]),
            **{"Idempotency-Key": "idem-detached-001"},
        )
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (409, "DATA_DETACHED"))

        # 恢复绑定为 held（停在旧版且带不兼容原因），创建分享成功，但访客页不泄露 held 和原因
        VersionDataBinding.objects.filter(version_id=fenv["v1"].id).update(
            state="held",
            file_version_id=fenv["file_version"].id,
            issues=[{"reason": "secret_missing_column_xyz"}],
        )
        created = _send(
            owner_client,
            "post",
            f"/boards/{fboard_ref}/share",
            _share_payload(fenv["v1"]),
            **{"Idempotency-Key": "idem-held-001"},
        )
        self.assertEqual(created.status_code, 201, created.content)
        fshare_id = created.json()["share_id"]
        fsecret = _extract_secret(created.json()["url"])

        g = Client()
        self.assertEqual(
            _send(g, "post", f"/share/{fshare_id}/session", {"secret": fsecret}).status_code, 200
        )
        page_resp = _send(g, "get", f"/share/{fshare_id}/page")
        self.assertEqual(page_resp.status_code, 200, page_resp.content)
        self.assertEqual(
            set(page_resp.json()["data"].keys()), {"file_version_no", "uploaded_at", "binding_no"}
        )
        self.assertNotIn("secret_missing_column_xyz", page_resp.content.decode())
        self.assertNotIn("held", page_resp.content.decode())

        # binding_no 过期时取数返回 409 DATA_VERSION_CHANGED
        mismatch = _send(
            g, "post", f"/share/{fshare_id}/plans/pl_summary/data", {"binding_no": 999}
        )
        self.assertEqual(
            (mismatch.status_code, mismatch.json()["code"]), (409, "DATA_VERSION_CHANGED")
        )

        # 分享生效后版本被解除数据绑定 → 访客收到 409 SHARE_DETACHED，重新绑定后恢复
        VersionDataBinding.objects.filter(version_id=fenv["v1"].id).update(
            state="detached", file_version_id=None, issues=[]
        )
        det = _send(g, "get", f"/share/{fshare_id}/page")
        self.assertEqual((det.status_code, det.json()["code"]), (409, "SHARE_DETACHED"))
        VersionDataBinding.objects.filter(version_id=fenv["v1"].id).update(
            state="current", file_version_id=fenv["file_version"].id, issues=[]
        )
        self.assertEqual(_send(g, "get", f"/share/{fshare_id}/page").status_code, 200)

        # 兜底测试 no_access：不经过事件直接移交个人文件所有者，check_share_access 拒绝 410 并落库为 access_lost
        other = _make_user("other99")
        DataSource.objects.filter(id=fenv["source"].id).update(owner=other)
        fshare_uuid = decode_id("share", fshare_id)
        ctx = AccessContext(
            actor="share",
            process="web",
            share=ShareScope(
                share_id=fshare_uuid, scope_revision=1, row_scope=(), allow_detail=False
            ),
            board_id=fenv["board"].id,
            version_id=fenv["v1"].id,
        )
        with self.assertRaises(Problem) as caught:
            access.verify(ctx)
        self.assertEqual(caught.exception.code, "SHARE_ENDED")
        reconciled = ShareLink.objects.get(id=fshare_uuid)
        self.assertEqual(reconciled.revoke_reason, "access_lost")
        self.assertIsNotNone(reconciled.revoked_at)

    def test_list_shares_pagination_and_state_filter(self):
        # 构造 3 条分享（2 条已失效 + 1 条有效）验证筛选与游标翻页
        s1, _, owner_client = self._create_share()
        _send(owner_client, "post", f"/shares/{s1}/revoke")
        s2, _, _ = self._create_share()
        _send(owner_client, "post", f"/shares/{s2}/revoke")
        s3, _, _ = self._create_share()

        page1 = _send(owner_client, "get", "/shares?limit=2")
        self.assertEqual(page1.status_code, 200)
        p1 = page1.json()
        self.assertEqual([x["share_id"] for x in p1["items"]], [s3, s2])
        self.assertIsNotNone(p1["next_cursor"])

        page2 = _send(owner_client, "get", f"/shares?limit=2&cursor={p1['next_cursor']}")
        self.assertEqual(page2.status_code, 200)
        p2 = page2.json()
        self.assertEqual([x["share_id"] for x in p2["items"]], [s1])
        self.assertIsNone(p2["next_cursor"])

        # 按状态筛选
        only_ok = _send(owner_client, "get", "/shares?state=ok").json()
        self.assertEqual([x["share_id"] for x in only_ok["items"]], [s3])
        only_ended = _send(owner_client, "get", "/shares?state=ended").json()
        self.assertEqual([x["share_id"] for x in only_ended["items"]], [s2, s1])

        # 跨筛选条件复用游标 → 422
        bad_cursor = _send(owner_client, "get", f"/shares?state=ended&cursor={p1['next_cursor']}")
        self.assertEqual(bad_cursor.status_code, 422)
