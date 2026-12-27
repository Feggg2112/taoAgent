"""资产交接后端测试：预览与 ETag、原子执行、分享保活、管理会话隔离、并发防死锁与失败回退。

全部用例基于真实 PostgreSQL 数据库与提交事务（``RealDbTestCase``），通过 HTTP 路由和
多线程并发（``in_threads``）验证《09 资产交接》的事务顺序、原生 SQL、防死锁与整体回退规则。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
from datetime import timedelta
from typing import Any
from unittest import mock
from uuid import UUID, uuid4

from django.test import Client
from django.utils import timezone

from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser
from tao.audit.models import AuditLog
from tao.boards.models import Board, BoardVersion, CaliberConfirmation, VersionDataBinding
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    SourceGrant,
)
from tao.catalog.policy import replace_access_policy
from tao.common.db import atomic, lock, rows
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id
from tao.common.passwords import hash_password
from tao.conversations.models import Clarification, Conversation, Message, QuestionItem
from tao.handover import service as handover_service
from tao.handover.models import AssetHandover
from tao.sharing.models import ShareLink
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)
from tao.tasks import lease as task_lease
from tao.tasks.models import Task
from tests.support import RealDbTestCase, in_threads

API = "/api/v1"
USER_PASS = "Harbor2026x"
SHARE_PASS = "SharePass2026!"
DIGEST = hash_password(USER_PASS)


def _make_user(
    login_name: str,
    *,
    display_name: str | None = None,
    role: str = "member",
    is_active: bool = True,
) -> UserAccount:
    """创建一个测试账号，间隔 2ms 保证 UUIDv7 顺序确定。"""
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name,
        display_name=display_name or login_name,
        password_hash=DIGEST,
        role=role,
        is_active=is_active,
    )


def _current(account: UserAccount) -> CurrentUser:
    """读取账号当前登录身份。"""
    a = UserAccount.objects.get(id=account.id)
    return CurrentUser(a.id, a.login_name, a.display_name, a.role, a.session_epoch)


def _send(
    client: Client,
    method: str,
    path: str,
    body: Any = None,
    *,
    addr: str = "10.0.0.1",
    **headers: str,
):
    """通过 HTTP 测试客户端调用 API。"""
    kwargs: dict[str, Any] = {"headers": {"X-Real-IP": addr, **headers}}
    if body is not None:
        kwargs["data"] = body
        kwargs["content_type"] = "application/json"
    elif method in ("post", "put", "patch"):
        kwargs["data"] = ""
        kwargs["content_type"] = "application/json"
    return getattr(client, method)(API + path, **kwargs)


def _login(client: Client, login_name: str, *, addr: str = "10.0.0.1") -> None:
    """通过登录接口建立会话 Cookie。"""
    resp = _send(
        client,
        "post",
        "/session",
        {"login_name": login_name, "password": USER_PASS},
        addr=addr,
    )
    assert resp.status_code == 200, resp.content


def _extract_secret(url: str) -> str:
    """从分享链接的 ``#k=...`` 片段中提取密钥。"""
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.parse_qs(parsed.fragment)["k"][0]


def _make_source(
    creator: UserAccount,
    name: str,
    *,
    scope: str = "platform",
    owner: UserAccount | None = None,
    kind: str | None = None,
    status: str = "active",
    ai_visible: bool = False,
    deleted: bool = False,
) -> dict[str, Any]:
    """创建数据源、开放表/字段、业务键和已发布结构，可选带个人文件版本与 AI 开关。"""
    actual_kind = kind or ("excel" if scope == "personal" else "postgresql")
    src = DataSource.objects.create(
        name=name,
        kind=actual_kind,
        scope=scope,
        owner=owner if scope == "personal" else None,
        status="draft",
        created=creator,
    )
    table = CatalogTable.objects.create(
        source=src,
        physical_schema="public" if actual_kind == "postgresql" else "",
        physical_name="orders",
        display_name="订单表",
        is_open=True,
        allow_detail=True,
        ai_visible=ai_visible,
        allow_sampling=scope == "personal",
    )
    fd_id = CatalogField.objects.create(
        table=table,
        physical_name="id",
        display_name="订单号",
        position=1,
        data_type="integer",
        physical_type="bigint",
        is_nullable=False,
        is_open=True,
        ai_visible=ai_visible,
    )
    fd_region = CatalogField.objects.create(
        table=table,
        physical_name="region",
        display_name="销售大区",
        position=2,
        data_type="text",
        physical_type="text",
        is_nullable=False,
        is_open=True,
        ai_visible=ai_visible,
    )
    fd_amount = CatalogField.objects.create(
        table=table,
        physical_name="amount",
        display_name="成交额",
        position=3,
        data_type="decimal",
        physical_type="numeric",
        is_nullable=False,
        is_open=True,
        ai_visible=ai_visible,
    )
    tb_ref = encode_id("table", table.id)
    fd_id_ref = encode_id("field", fd_id.id)
    fd_region_ref = encode_id("field", fd_region.id)
    fd_amount_ref = encode_id("field", fd_amount.id)
    snapshot = {
        "format": 1,
        "tables": [
            {
                "id": tb_ref,
                "schema": table.physical_schema,
                "name": "orders",
                "display_name": "订单表",
                "comment": None,
                "primary_key": ["id"],
                "unique_keys": [],
                "foreign_keys": [],
                "fields": [
                    {
                        "id": fd_id_ref,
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
                        "precision": 12,
                        "scale": 2,
                        "nullable": False,
                        "position": 3,
                        "comment": None,
                        "time_basis": None,
                    },
                ],
            }
        ],
    }
    struct = StructureRevision.objects.create(
        source=src,
        revision_no=1,
        snapshot=snapshot,
        fingerprint=f"fp_{src.id.hex[:12]}",
        status="published",
        published=creator,
        published_at=timezone.now(),
    )
    bk = BusinessKey.objects.create(table=table, kind="identity", origin="declared")
    BusinessKeyField.objects.create(business_key=bk, position=1, field=fd_id)
    BusinessKeyConfirmation.objects.create(
        business_key=bk,
        structure=struct,
        table_id=table.id,
        kind="identity",
        status="confirmed",
        basis="declared",
    )

    fv: SourceFileVersion | None = None
    if actual_kind in ("excel", "csv"):
        fv = SourceFileVersion.objects.create(
            source=src,
            version_no=1,
            original_name=f"{name}.xlsx",
            format="xlsx",
            size_bytes=1024,
            sha256="a" * 64,
            structure_id=struct.id,
            status="ready",
            uploaded=owner or creator,
        )
        SourceFileContent.objects.create(
            file_version=fv,
            storage_key=f"raw/{fv.id.hex}.xlsx",
            parsed_key=f"parsed/{fv.id.hex}.parquet",
        )

    src.current_structure = struct
    src.current_file_version = fv
    src.status = status
    src.deleted_at = timezone.now() if deleted else None
    src.save(
        update_fields=[
            "current_structure",
            "current_file_version",
            "status",
            "deleted_at",
        ]
    )
    return {
        "source": src,
        "structure": struct,
        "file_version": fv,
        "table": table,
        "fd_id": fd_id,
        "fd_region": fd_region,
        "fd_amount": fd_amount,
        "src_ref": encode_id("source", src.id),
        "st_ref": encode_id("structure", struct.id),
        "tb_ref": tb_ref,
        "fd_id_ref": fd_id_ref,
        "fd_region_ref": fd_region_ref,
        "fd_amount_ref": fd_amount_ref,
    }


def _grant(
    src: DataSource,
    user: UserAccount,
    by: UserAccount,
    *,
    revoked: bool = False,
) -> SourceGrant:
    """为用户添加或写入已收回的平台来源授权。"""
    return SourceGrant.objects.create(
        source=src,
        user=user,
        granted=by,
        revoked_at=timezone.now() if revoked else None,
        end_reason="revoked" if revoked else None,
    )


def _board_docs(src_bundle: dict[str, Any]) -> tuple[dict, dict, dict]:
    """构造可通过分享校验的最小合法 analysis / page / interaction 文档。"""
    src_ref = src_bundle["src_ref"]
    st_ref = src_bundle["st_ref"]
    tb_ref = src_bundle["tb_ref"]
    fd_id_ref = src_bundle["fd_id_ref"]
    fd_region_ref = src_bundle["fd_region_ref"]
    fd_amount_ref = src_bundle["fd_amount_ref"]
    analysis = {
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
                "base": {"table": tb_ref, "grain": [fd_id_ref]},
                "dimensions": [{"id": "dm_region", "at": "base", "field": fd_region_ref}],
                "metrics": [{"id": "mt_gmv", "caliber_id": "cb_gmv"}],
                "params": [{"id": "pa_region", "type": "member", "required": False}],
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
    page = {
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
    interaction = {"schema": "tao.interaction/1.0", "variables": [], "rules": []}
    return analysis, page, interaction


def _make_board(
    owner: UserAccount,
    src_bundle: dict[str, Any],
    title: str,
    *,
    archived: bool = False,
    detached: bool = False,
) -> tuple[Board, BoardVersion]:
    """创建带正式版本的看板，文件来源自动建立数据绑定（可选设为 detached）。"""
    src: DataSource = src_bundle["source"]
    struct: StructureRevision = src_bundle["structure"]
    fv: SourceFileVersion | None = src_bundle["file_version"]
    analysis, page, interaction = _board_docs(src_bundle)
    board = Board.objects.create(
        owner=owner,
        source=src,
        title=title,
        latest_version_no=1,
        archived_at=timezone.now() if archived else None,
    )
    version = BoardVersion.objects.create(
        board=board,
        version_no=1,
        source=src,
        structure=struct,
        file_version=fv,
        analysis=analysis,
        page=page,
        interaction=interaction,
        content_hash=f"ch_{board.id.hex[:12]}",
        created=owner,
    )
    if fv is not None:
        VersionDataBinding.objects.create(
            version=version,
            source_id=src.id,
            file_version_id=None if detached else fv.id,
            structure_id=None if detached else struct.id,
            state="detached" if detached else "current",
            checked_file_version=fv,
            issues=[],
        )
    return board, version


def _make_share_direct(
    owner: UserAccount,
    board: Board,
    version: BoardVersion,
    *,
    revoked_reason: str | None = None,
    expired: bool = False,
) -> ShareLink:
    """直接写入一条分享记录，用于构造多种历史/边界状态。"""
    return ShareLink.objects.create(
        board=board,
        version_id=version.id,
        created=owner,
        secret_hash=os.urandom(32),
        secret_ciphertext=b"cipher",
        secret_nonce=b"123456789012",
        key_version="k1",
        theme_accent="violet",
        theme_mode="light",
        expires_at=timezone.now() - timedelta(days=1) if expired else None,
        revoked_at=timezone.now() if revoked_reason else None,
        revoke_reason=revoked_reason,
    )


def _db_snapshot() -> dict[str, Any]:
    """捕获交接涉及的全量关键表快照，用于验证失败时 100% 整体回退。"""
    return {
        "user_account": rows("SELECT * FROM user_account ORDER BY id"),
        "data_source": rows("SELECT * FROM data_source ORDER BY id"),
        "board": rows("SELECT * FROM board ORDER BY id"),
        "conversation": rows("SELECT * FROM conversation ORDER BY id"),
        "task": rows("SELECT * FROM task ORDER BY id"),
        "source_grant": rows("SELECT * FROM source_grant ORDER BY id"),
        "share_link": rows("SELECT * FROM share_link ORDER BY id"),
        "share_state": rows("SELECT * FROM share_state ORDER BY share_id"),
        "asset_handover": rows("SELECT * FROM asset_handover ORDER BY id"),
        "idempotency_record": rows("SELECT * FROM idempotency_record ORDER BY user_id, scope, key"),
    }


class HandoverPreviewAndValidationTests(RealDbTestCase):
    """预览、ETag 摘要、头校验、参数校验与 412 冲突测试。"""

    def setUp(self):
        self.admin = _make_user("boss", display_name="陈总", role="admin")
        self.lin = _make_user("linxia", display_name="林夏", is_active=False)
        self.zhou = _make_user("zhouyan", display_name="周岩", is_active=True)
        self.client = Client()
        _login(self.client, "boss")

    def _handover_url(self, user_id: UUID) -> str:
        return f"/admin/users/{encode_id('user', user_id)}/handover"

    def _handovers_url(self, user_id: UUID) -> str:
        return f"/admin/users/{encode_id('user', user_id)}/handovers"

    def test_auth_headers_and_validation_rules(self):
        src = _make_source(self.admin, "销售主库")
        _grant(src["source"], self.lin, self.admin)
        _make_board(self.lin, src, "经营看板")

        # 未登录 401，普通成员 403
        member_client = Client()
        _login(member_client, "zhouyan")
        for method, path, body in (
            (
                "post",
                self._handover_url(self.lin.id),
                {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
            ),
            ("get", self._handovers_url(self.lin.id), None),
        ):
            self.assertEqual(_send(Client(), method, path, body).status_code, 401)
            self.assertEqual(_send(member_client, method, path, body).status_code, 403)

        # dry_run 与 confirmed 必须二选一
        for bad_flags in (
            {"dry_run": False, "confirmed": False},
            {"dry_run": True, "confirmed": True},
        ):
            resp = _send(
                self.client,
                "post",
                self._handover_url(self.lin.id),
                {"to_user_id": encode_id("user", self.zhou.id), **bad_flags},
            )
            self.assertEqual(resp.status_code, 422)

        # 原账号不存在 -> 404
        ghost_id = uuid4()
        self.assertEqual(
            _send(
                self.client,
                "post",
                self._handover_url(ghost_id),
                {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
            ).status_code,
            404,
        )
        self.assertEqual(_send(self.client, "get", self._handovers_url(ghost_id)).status_code, 404)

        # 接收人无效、已停用或为原账号本人 -> 409 STATE_CONFLICT
        disabled_target = _make_user("offuser", display_name="停用人", is_active=False)
        for bad_target in (
            encode_id("user", self.lin.id),
            encode_id("user", disabled_target.id),
            encode_id("user", uuid4()),
            "us_bad",
        ):
            resp = _send(
                self.client,
                "post",
                self._handover_url(self.lin.id),
                {"to_user_id": bad_target, "dry_run": True},
            )
            self.assertEqual((resp.status_code, resp.json()["code"]), (409, "STATE_CONFLICT"))

        # 非管理员原账号勾选 with_admin -> 422
        resp = _send(
            self.client,
            "post",
            self._handover_url(self.lin.id),
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": True, "dry_run": True},
        )
        self.assertEqual((resp.status_code, resp.json()["code"]), (422, "VALIDATION_FAILED"))

        # 名下无资产 -> 409
        empty_user = _make_user("emptyone", display_name="空账号")
        resp = _send(
            self.client,
            "post",
            self._handover_url(empty_user.id),
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        self.assertEqual((resp.status_code, resp.json()["code"]), (409, "STATE_CONFLICT"))

        # 执行时缺 Idempotency-Key -> 422，缺 If-Match -> 428
        preview = _send(
            self.client,
            "post",
            self._handover_url(self.lin.id),
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        self.assertEqual(preview.status_code, 200)
        etag = preview.headers["ETag"]

        no_key = _send(
            self.client,
            "post",
            self._handover_url(self.lin.id),
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag},
        )
        self.assertEqual((no_key.status_code, no_key.json()["code"]), (422, "VALIDATION_FAILED"))

        no_match = _send(
            self.client,
            "post",
            self._handover_url(self.lin.id),
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"Idempotency-Key": "ho-key-missing-etag"},
        )
        self.assertEqual(
            (no_match.status_code, no_match.json()["code"]), (428, "PRECONDITION_REQUIRED")
        )

    def test_preview_details_and_412_on_manifest_change(self):
        # 平台来源：S1（新给周岩）、S2（周岩已有，维护中）、S3（林夏早先失权）
        s1 = _make_source(self.admin, "销售中心主库", status="active")
        s2 = _make_source(self.admin, "财务总账库", status="maintenance")
        s3 = _make_source(self.admin, "已失权库", status="active")
        s_deleted = _make_source(self.admin, "已删除平台库", status="active", deleted=True)
        _grant(s1["source"], self.lin, self.admin)
        _grant(s2["source"], self.lin, self.admin)
        _grant(s2["source"], self.zhou, self.admin)
        _grant(s3["source"], self.lin, self.admin, revoked=True)
        _grant(s_deleted["source"], self.lin, self.admin)

        # 个人文件：林夏有「台账」「报表」「独有文件」及一个软删除文件；
        # 周岩已有「台账」「报表」「报表（来自林夏）」
        f1 = _make_source(self.lin, "台账", scope="personal", owner=self.lin)
        f2 = _make_source(self.lin, "报表", scope="personal", owner=self.lin)
        _make_source(self.lin, "独有文件", scope="personal", owner=self.lin)
        _make_source(self.lin, "旧台账", scope="personal", owner=self.lin, deleted=True)
        _make_source(self.zhou, "台账", scope="personal", owner=self.zhou)
        _make_source(self.zhou, "报表", scope="personal", owner=self.zhou)
        _make_source(self.zhou, "报表（来自林夏）", scope="personal", owner=self.zhou)

        # 看板与各状态分享（ok / paused / detached / ended / no_access）
        b_ok, v_ok = _make_board(self.lin, s1, "华东销售")
        b_paused, v_paused = _make_board(self.lin, s2, "维护中看板")
        b_detached, v_detached = _make_board(self.lin, f1, "解绑看板", detached=True)
        b_archived, v_archived = _make_board(self.lin, f2, "已归档看板", archived=True)
        b_no_access, v_no_access = _make_board(self.lin, s3, "无授权看板")
        _make_share_direct(self.lin, b_ok, v_ok)
        _make_share_direct(self.lin, b_paused, v_paused)
        _make_share_direct(self.lin, b_detached, v_detached)
        _make_share_direct(self.lin, b_archived, v_archived)
        # 故意不写 revoked_at 形成 share_state='no_access'，确认预览归入 ended
        _make_share_direct(self.lin, b_no_access, v_no_access)

        # 会话：1 个业务会话 + 1 个管理会话
        Conversation.objects.create(
            kind="business", board=b_ok, source=s1["source"], owner=self.lin
        )
        Conversation.objects.create(kind="admin", board=None, source=s1["source"], owner=self.lin)

        before = _db_snapshot()
        resp = _send(
            self.client,
            "post",
            self._handover_url(self.lin.id),
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_db_snapshot(), before)
        etag = resp.headers["ETag"]
        self.assertTrue(etag.startswith('"ho_') and etag.endswith('"'), etag)

        body = resp.json()
        self.assertEqual(
            body["from"],
            {"id": encode_id("user", self.lin.id), "name": "林夏", "is_active": False},
        )
        self.assertEqual(
            body["to"],
            {"id": encode_id("user", self.zhou.id), "name": "周岩", "is_active": True},
        )
        self.assertEqual(
            body["moves"],
            {
                "boards": 5,
                "archived_boards": 1,
                "conversations": 2,
                "admin_conversations": 1,
                "personal_files": 3,
                "source_grants": 2,
            },
        )
        self.assertEqual(body["grants_added"], ["销售中心主库"])
        self.assertEqual(
            body["files_renamed"],
            [
                {"from": "台账", "to": "台账（来自林夏）"},
                {"from": "报表", "to": "报表（来自林夏）2"},
            ],
        )
        self.assertEqual(body["shares"], {"ok": 1, "paused": 1, "detached": 1, "ended": 2})
        self.assertFalse(body["admin_role_available"])
        self.assertFalse(body["admin_role_required"])
        self.assertFalse(body["admin_conversations_readable"])

        # 预览之后清单发生变化（新增一个看板），拿旧 ETag 执行必须返回 412
        _make_board(self.lin, s1, "新增看板")
        conflict = _send(
            self.client,
            "post",
            self._handover_url(self.lin.id),
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-key-stale-etag-01"},
        )
        self.assertEqual(
            (conflict.status_code, conflict.json()["code"]), (412, "REVISION_CONFLICT")
        )
        self.assertEqual(AssetHandover.objects.count(), 0)


class HandoverExecutionFullFlowTests(RealDbTestCase):
    """完整资产交接、分享逐字不变、个人文件重名与 AI 开关、管理会话隔离、唯一管理员与记录分页。"""

    def setUp(self):
        self.admin = _make_user("boss", display_name="陈总", role="admin")
        self.lin = _make_user("linxia", display_name="林夏", role="member", is_active=True)
        self.zhou = _make_user("zhouyan", display_name="周岩", role="member", is_active=True)
        self.admin_client = Client()
        _login(self.admin_client, "boss")

    def test_full_handover_preserves_shares_ai_flags_tasks_and_records(self):
        s1 = _make_source(self.admin, "销售主库", status="active")
        s2 = _make_source(self.admin, "库存备库", status="maintenance")
        s3 = _make_source(self.admin, "早先失权库", status="active")
        _grant(s1["source"], self.lin, self.admin)
        _grant(s2["source"], self.lin, self.admin)
        _grant(s2["source"], self.zhou, self.admin)
        _grant(s3["source"], self.lin, self.admin, revoked=True)

        # 个人文件：f_off 的 AI 开关关闭，f_on 的 AI 开关开启；两者均与周岩重名
        f_off = _make_source(self.lin, "台账", scope="personal", owner=self.lin, ai_visible=False)
        f_on = _make_source(self.lin, "报表", scope="personal", owner=self.lin, ai_visible=True)
        _make_source(self.zhou, "台账", scope="personal", owner=self.zhou)
        _make_source(self.zhou, "报表", scope="personal", owner=self.zhou)
        _make_source(self.zhou, "报表（来自林夏）", scope="personal", owner=self.zhou)

        b_main, v_main = _make_board(self.lin, s1, "主销售看板")
        b_paused, v_paused = _make_board(self.lin, s2, "维护看板")
        b_file_ok, v_file_ok = _make_board(self.lin, f_off, "个人台账看板")
        b_file_det, v_file_det = _make_board(self.lin, f_on, "解绑文件看板", detached=True)
        b_arch, v_arch = _make_board(self.lin, s1, "归档看板", archived=True)
        b_lost, v_lost = _make_board(self.lin, s3, "失权看板")
        b_exp, v_exp = _make_board(self.lin, s1, "到期看板")

        # 历史口径确认应保留原确认人
        caliber = CaliberConfirmation.objects.create(
            board=b_main,
            caliber_id="cb_1",
            draft_revision=1,
            plan_ids=["pl_1"],
            summary=[],
            basis={},
            confirmed=self.lin,
        )

        # 由林夏通过真实分享接口创建带密码与固定范围的链接，并让访客建立真实会话
        lin_client = Client()
        _login(lin_client, "linxia", addr="10.0.0.2")
        created_share = _send(
            lin_client,
            "post",
            f"/boards/{encode_id('board', b_main.id)}/share",
            {
                "version_id": encode_id("version", v_main.id),
                "row_scope": [{"field": s1["fd_region_ref"], "in": ["华东"]}],
                "allow_detail": False,
                "expires_in_days": 30,
                "password": SHARE_PASS,
                "theme": {"accent": "violet", "mode": "light"},
                "risk_acknowledged": True,
            },
            addr="10.0.0.2",
            **{"Idempotency-Key": "share-create-lin-01"},
        )
        self.assertEqual(created_share.status_code, 201, created_share.content)
        original_share_id = created_share.json()["share_id"]
        original_share_url = created_share.json()["url"]
        secret = _extract_secret(original_share_url)

        guest_client = Client()
        guest_login = _send(
            guest_client,
            "post",
            f"/share/{original_share_id}/session",
            {"secret": secret, "password": SHARE_PASS},
            addr="10.0.0.3",
        )
        self.assertEqual(guest_login.status_code, 200, guest_login.content)
        self.assertEqual(
            _send(
                guest_client, "get", f"/share/{original_share_id}/page", addr="10.0.0.3"
            ).status_code,
            200,
        )

        # 其余状态分享
        _make_share_direct(self.lin, b_paused, v_paused)
        _make_share_direct(self.lin, b_file_ok, v_file_ok)
        _make_share_direct(self.lin, b_file_det, v_file_det)
        _make_share_direct(self.lin, b_arch, v_arch, revoked_reason="archived")
        _make_share_direct(self.lin, b_lost, v_lost, revoked_reason="access_lost")
        _make_share_direct(self.lin, b_exp, v_exp, expired=True)

        # 业务会话与运行中/等待中任务
        conv_run = Conversation.objects.create(
            kind="business", board=b_main, source=s1["source"], owner=self.lin
        )
        conv_wait = Conversation.objects.create(
            kind="business", board=b_file_ok, source=f_off["source"], owner=self.lin
        )
        t_run = Task.objects.create(
            kind="business_turn",
            conversation=conv_run,
            source=s1["source"],
            created=self.lin,
            status="queued",
            priority=10,
        )
        claimed_old = task_lease.claim("old-worker-1")
        self.assertIsNotNone(claimed_old)
        assert claimed_old is not None
        self.assertEqual(claimed_old.task_id, t_run.id)

        t_wait = Task.objects.create(
            kind="business_turn",
            conversation=conv_wait,
            source=f_off["source"],
            created=self.lin,
            status="waiting_user",
            priority=10,
        )

        # 交接前逐条记录 share_link 与 share_state
        links_before = rows("SELECT * FROM share_link ORDER BY id")
        states_before = rows("SELECT share_id, state FROM share_state ORDER BY share_id")

        # 预览 -> 确认执行
        url = f"/admin/users/{encode_id('user', self.lin.id)}/handover"
        preview = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        etag = preview.headers["ETag"]

        done = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-full-flow-0001"},
        )
        self.assertEqual(done.status_code, 201, done.content)
        result = done.json()
        self.assertEqual(result["moves"], preview.json()["moves"])
        self.assertTrue(result["handover_id"].startswith("ho_"))

        # 1. share_link 与 share_state 逐字一致，接收人复制到同一条链接，访客会话不中断
        self.assertEqual(rows("SELECT * FROM share_link ORDER BY id"), links_before)
        self.assertEqual(
            rows("SELECT share_id, state FROM share_state ORDER BY share_id"),
            states_before,
        )
        self.assertEqual(
            _send(
                guest_client, "get", f"/share/{original_share_id}/page", addr="10.0.0.3"
            ).status_code,
            200,
        )

        zhou_client = Client()
        _login(zhou_client, "zhouyan", addr="10.0.0.4")
        copied = _send(
            zhou_client,
            "post",
            f"/boards/{encode_id('board', b_main.id)}/share",
            None,
            addr="10.0.0.4",
            **{"Idempotency-Key": "share-copy-zhou-01"},
        )
        self.assertEqual(copied.status_code, 200, copied.content)
        self.assertEqual(copied.json()["created"], False)
        self.assertEqual(copied.json()["share_id"], original_share_id)
        self.assertEqual(copied.json()["url"], original_share_url)
        self.assertEqual(copied.json()["has_password"], True)

        # 2. 原账号停用、旧会话失效、不能登录；即使重新启用也无权再管理已转出资产
        self.lin.refresh_from_db()
        self.assertFalse(self.lin.is_active)
        self.assertEqual(self.lin.session_epoch, 2)
        self.assertIsNone(_send(lin_client, "get", "/session", addr="10.0.0.2").json()["user"])
        relogin = _send(
            Client(),
            "post",
            "/session",
            {"login_name": "linxia", "password": USER_PASS},
            addr="10.0.0.5",
        )
        self.assertEqual((relogin.status_code, relogin.json()["code"]), (403, "ACCOUNT_DISABLED"))

        reenable = _send(
            self.admin_client,
            "patch",
            f"/admin/users/{encode_id('user', self.lin.id)}",
            {"is_active": True},
        )
        self.assertEqual(reenable.status_code, 200)
        self.assertFalse(reenable.json()["handover_available"])
        lin_again = Client()
        _login(lin_again, "linxia", addr="10.0.0.6")
        self.assertEqual(
            _send(
                lin_again,
                "post",
                f"/boards/{encode_id('board', b_main.id)}/share",
                None,
                addr="10.0.0.6",
                **{"Idempotency-Key": "share-lin-after-01"},
            ).status_code,
            404,
        )

        # 3. 个人文件改名与 ai_visible 保持原值（关不自动开，开保持开）
        f_off_db = DataSource.objects.get(id=f_off["source"].id)
        f_on_db = DataSource.objects.get(id=f_on["source"].id)
        self.assertEqual((f_off_db.owner_id, f_off_db.name), (self.zhou.id, "台账（来自林夏）"))
        self.assertEqual((f_on_db.owner_id, f_on_db.name), (self.zhou.id, "报表（来自林夏）2"))
        self.assertFalse(CatalogTable.objects.get(id=f_off["table"].id).ai_visible)
        self.assertFalse(CatalogField.objects.get(id=f_off["fd_amount"].id).ai_visible)
        self.assertTrue(CatalogTable.objects.get(id=f_on["table"].id).ai_visible)
        self.assertTrue(CatalogField.objects.get(id=f_on["fd_amount"].id).ai_visible)

        # 4. 平台授权转交与去重；早先收回的不转
        ho_uuid = decode_id("handover", result["handover_id"])
        self.assertEqual(
            SourceGrant.objects.filter(user=self.lin, revoked_at__isnull=True).count(), 0
        )
        self.assertEqual(
            SourceGrant.objects.filter(
                user=self.lin, end_reason="handover", handover_id=ho_uuid
            ).count(),
            2,
        )
        self.assertTrue(
            SourceGrant.objects.filter(
                user=self.zhou, source=s1["source"], revoked_at__isnull=True, handover_id=ho_uuid
            ).exists()
        )
        self.assertEqual(
            SourceGrant.objects.filter(
                user=self.zhou, source=s2["source"], revoked_at__isnull=True
            ).count(),
            1,
        )
        self.assertFalse(SourceGrant.objects.filter(user=self.zhou, source=s3["source"]).exists())

        # 5. 历史记录保持原创建/确认人；运行中任务退回排队且旧 Worker 被拒，等待中任务保持等待
        self.assertEqual(BoardVersion.objects.get(id=v_main.id).created_id, self.lin.id)
        self.assertEqual(CaliberConfirmation.objects.get(id=caliber.id).confirmed_id, self.lin.id)
        t_run.refresh_from_db()
        t_wait.refresh_from_db()
        self.assertEqual((t_run.status, t_run.lease_owner, t_run.attempt), ("queued", None, 0))
        self.assertEqual(t_wait.status, "waiting_user")
        with self.assertRaises(task_lease.TaskStopped):
            claimed_old.stage("still_running")
        with self.assertRaises(task_lease.TaskStopped):
            claimed_old.finish({"ok": True})

        # 6. 审计记录与零泄密
        logs = _send(self.admin_client, "get", "/admin/audit-logs").json()["items"]
        ho_log = next(x for x in logs if x["action"] == "account.handover")
        self.assertEqual((ho_log["action_label"], ho_log["result"]), ("资产交接", "succeeded"))
        raw_audit = json.dumps(list(AuditLog.objects.values()), default=str)
        self.assertNotIn(SHARE_PASS, raw_audit)
        self.assertNotIn(secret, raw_audit)

        # 7. 交接记录列表（转出 / 转入与对象当前名称，含删除后置空）
        out_resp = _send(
            self.admin_client, "get", f"/admin/users/{encode_id('user', self.lin.id)}/handovers"
        )
        self.assertEqual(out_resp.status_code, 200, out_resp.content)
        out_rec = out_resp.json()["items"][0]
        self.assertEqual(out_rec["direction"], "out")
        self.assertEqual(out_rec["handover_id"], result["handover_id"])
        self.assertEqual(out_rec["items"]["conversations"], 2)
        file_names = {x["name"] for x in out_rec["items"]["personal_files"]}
        self.assertEqual(file_names, {"台账（来自林夏）", "报表（来自林夏）2"})

        in_resp = _send(
            self.admin_client, "get", f"/admin/users/{encode_id('user', self.zhou.id)}/handovers"
        )
        self.assertEqual(in_resp.status_code, 200)
        self.assertEqual(in_resp.json()["items"][0]["direction"], "in")

        # 软删除转交后的个人文件，列表里该文件当前名称变为 None
        DataSource.objects.filter(id=f_off["source"].id).update(deleted_at=timezone.now())
        out_after_del = _send(
            self.admin_client, "get", f"/admin/users/{encode_id('user', self.lin.id)}/handovers"
        ).json()["items"][0]
        by_id = {x["id"]: x["name"] for x in out_after_del["items"]["personal_files"]}
        self.assertIsNone(by_id[encode_id("source", f_off["source"].id)])
        self.assertEqual(by_id[encode_id("source", f_on["source"].id)], "报表（来自林夏）2")

    def test_admin_conversations_access_isolation_and_duplicate_closing(self):
        # 额外准备一名管理员离职，确保 boss 仍保留为启用管理员
        leaving_admin = _make_user("admin_leave", display_name="赵敏", role="admin")
        s1 = _make_source(self.admin, "数据源一")
        s2 = _make_source(self.admin, "数据源二")

        # 离职管理员在 S1 和 S2 各有一条活跃管理会话；接收人（普通成员）已在 S2 有一条活跃管理会话
        c1 = Conversation.objects.create(
            kind="admin", board=None, source=s1["source"], owner=leaving_admin
        )
        c2 = Conversation.objects.create(
            kind="admin", board=None, source=s2["source"], owner=leaving_admin
        )
        c2_target = Conversation.objects.create(
            kind="admin", board=None, source=s2["source"], owner=self.zhou
        )
        msg_c2 = Message.objects.create(
            conversation=c2,
            seq=1,
            role="user",
            client_message_id=uuid4(),
            parts=[{"type": "text", "text": "核对关系"}],
        )
        q_c2 = QuestionItem.objects.create(
            conversation=c2,
            message=msg_c2,
            position=1,
            original_text="核对关系",
            status="waiting_user",
        )
        t_c1 = Task.objects.create(
            kind="admin_turn",
            conversation=c1,
            source=s1["source"],
            created=leaving_admin,
            status="running",
            lease_owner="w1",
            lease_expires_at=timezone.now() + timedelta(seconds=30),
        )
        t_c2 = Task.objects.create(
            kind="admin_turn",
            conversation=c2,
            source=s2["source"],
            created=leaving_admin,
            status="waiting_user",
        )
        clar_c2 = Clarification.objects.create(
            conversation=c2,
            task=t_c2,
            tool_call_id="call_1",
            question_ids=[q_c2.id],
            kind="choice",
            prompt="确认主键？",
            options=[{"id": "opt1", "label": "确认", "lines": []}],
            status="open",
        )

        url = f"/admin/users/{encode_id('user', leaving_admin.id)}/handover"
        preview = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": False, "dry_run": True},
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertTrue(preview.json()["admin_role_available"])
        self.assertFalse(preview.json()["admin_role_required"])
        self.assertFalse(preview.json()["admin_conversations_readable"])

        done = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": False, "confirmed": True},
            **{"If-Match": preview.headers["ETag"], "Idempotency-Key": "ho-admin-conv-001"},
        )
        self.assertEqual(done.status_code, 201, done.content)

        # 校验归属、冲突关闭与任务状态
        c1.refresh_from_db()
        c2.refresh_from_db()
        c2_target.refresh_from_db()
        t_c1.refresh_from_db()
        t_c2.refresh_from_db()
        clar_c2.refresh_from_db()
        q_c2.refresh_from_db()
        self.assertEqual(c1.owner_id, self.zhou.id)
        self.assertIsNone(c1.closed_at)
        self.assertEqual(t_c1.status, "queued")
        self.assertEqual(c2.owner_id, self.zhou.id)
        self.assertIsNotNone(c2.closed_at)
        self.assertIsNone(c2_target.closed_at)
        self.assertEqual(t_c2.status, "cancelled")
        self.assertIsNotNone(t_c2.finished_at)
        self.assertEqual(clar_c2.status, "cancelled")
        self.assertEqual(q_c2.status, "terminated")

        # 接收人目前不是管理员，读取两段管理会话均返回 404
        zhou_client = Client()
        _login(zhou_client, "zhouyan", addr="10.0.0.10")
        for conv in (c1, c2):
            resp = _send(
                zhou_client,
                "get",
                f"/conversations/{encode_id('conversation', conv.id)}/messages",
                addr="10.0.0.10",
            )
            self.assertEqual(resp.status_code, 404)

        # 提升为管理员后即可正常读取
        promote = _send(
            self.admin_client,
            "patch",
            f"/admin/users/{encode_id('user', self.zhou.id)}",
            {"role": "admin"},
        )
        self.assertEqual(promote.status_code, 200)
        for conv in (c1, c2):
            resp = _send(
                zhou_client,
                "get",
                f"/conversations/{encode_id('conversation', conv.id)}/messages",
                addr="10.0.0.10",
            )
            self.assertEqual(resp.status_code, 200, resp.content)

    def test_sole_active_admin_requires_with_admin(self):
        # 另一个已停用管理员不能抵数
        _make_user("sleeping_admin", display_name="停用管", role="admin", is_active=False)
        src = _make_source(self.admin, "平台主库")
        _grant(src["source"], self.admin, self.admin)
        _make_board(self.admin, src, "管理员看板")

        url = f"/admin/users/{encode_id('user', self.admin.id)}/handover"
        preview = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": False, "dry_run": True},
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertTrue(preview.json()["admin_role_available"])
        self.assertTrue(preview.json()["admin_role_required"])
        self.assertFalse(preview.json()["admin_conversations_readable"])
        etag = preview.headers["ETag"]

        # 不勾选 with_admin 时拒绝 409 且不做任何修改
        before = _db_snapshot()
        refused = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": False, "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-sole-admin-no"},
        )
        self.assertEqual((refused.status_code, refused.json()["code"]), (409, "STATE_CONFLICT"))
        self.assertEqual(_db_snapshot(), before)

        # 勾选 with_admin=True 后交接成功，周岩成为管理员，陈总停用且降为普通账号
        preview_admin = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": True, "dry_run": True},
        )
        self.assertTrue(preview_admin.json()["admin_conversations_readable"])
        done = _send(
            self.admin_client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "with_admin": True, "confirmed": True},
            **{"If-Match": preview_admin.headers["ETag"], "Idempotency-Key": "ho-sole-admin-yes"},
        )
        self.assertEqual(done.status_code, 201, done.content)

        self.admin.refresh_from_db()
        self.zhou.refresh_from_db()
        self.assertEqual((self.admin.role, self.admin.is_active), ("member", False))
        self.assertEqual((self.zhou.role, self.zhou.is_active), ("admin", True))

        # 原管理员会话立即失效，新管理员可直接访问管理接口
        self.assertEqual(_send(self.admin_client, "get", "/admin/users").status_code, 401)
        zhou_client = Client()
        _login(zhou_client, "zhouyan", addr="10.0.0.11")
        self.assertEqual(
            _send(zhou_client, "get", "/admin/users", addr="10.0.0.11").status_code, 200
        )

    def test_handover_list_pagination_and_cursor_binding(self):
        wang = _make_user("wangwu", display_name="王五")
        zhao = _make_user("zhaoliu", display_name="赵六")
        s1 = _make_source(self.admin, "共享库")

        # 依次执行 3 次与周岩相关的交接：林夏->周岩 (in)、周岩->王五 (out)、赵六->周岩 (in)
        _make_board(self.lin, s1, "看板一")
        _, etag1 = handover_service.preview_handover(self.lin.id, self.zhou.id)
        handover_service.execute_handover(
            self.admin.id,
            self.lin.id,
            self.zhou.id,
            with_admin=False,
            expected_etag=etag1,
            idempotency_key="ho-page-seq-0001",
        )
        time.sleep(0.01)

        _, etag2 = handover_service.preview_handover(self.zhou.id, wang.id)
        handover_service.execute_handover(
            self.admin.id,
            self.zhou.id,
            wang.id,
            with_admin=False,
            expected_etag=etag2,
            idempotency_key="ho-page-seq-0002",
        )
        # 重新启用周岩以便第三次转入
        UserAccount.objects.filter(id=self.zhou.id).update(is_active=True)
        time.sleep(0.01)

        _make_board(zhao, s1, "看板二")
        _, etag3 = handover_service.preview_handover(zhao.id, self.zhou.id)
        handover_service.execute_handover(
            self.admin.id,
            zhao.id,
            self.zhou.id,
            with_admin=False,
            expected_etag=etag3,
            idempotency_key="ho-page-seq-0003",
        )

        base = f"/admin/users/{encode_id('user', self.zhou.id)}/handovers"
        p1 = _send(self.admin_client, "get", f"{base}?limit=2")
        self.assertEqual(p1.status_code, 200, p1.content)
        body1 = p1.json()
        self.assertEqual([x["direction"] for x in body1["items"]], ["in", "out"])
        self.assertIsNotNone(body1["next_cursor"])

        p2 = _send(self.admin_client, "get", f"{base}?limit=2&cursor={body1['next_cursor']}")
        self.assertEqual(p2.status_code, 200, p2.content)
        body2 = p2.json()
        self.assertEqual([x["direction"] for x in body2["items"]], ["in"])
        self.assertIsNone(body2["next_cursor"])

        # 游标绑定用户与查看者：换账号查或篡改返回 422
        wrong_user = _send(
            self.admin_client,
            "get",
            f"/admin/users/{encode_id('user', self.lin.id)}/handovers?cursor={body1['next_cursor']}",
        )
        self.assertEqual(wrong_user.status_code, 422)
        tampered = _send(self.admin_client, "get", f"{base}?cursor=invalid_cursor")
        self.assertEqual(tampered.status_code, 422)


class HandoverIdempotencyAndConcurrencyTests(RealDbTestCase):
    """幂等重放、换键报错与多线程并发互斥、防死锁测试。"""

    def setUp(self):
        self.admin = _make_user("boss", display_name="陈总", role="admin")
        self.admin2 = _make_user("boss2", display_name="李副总", role="admin")
        self.lin = _make_user("linxia", display_name="林夏")
        self.zhou = _make_user("zhouyan", display_name="周岩")
        self.wang = _make_user("wangwu", display_name="王五")
        self.client = Client()
        _login(self.client, "boss")

    def test_idempotency_replay_mismatch_and_new_key_reports_last_recipient(self):
        src = _make_source(self.admin, "销售主库")
        _grant(src["source"], self.lin, self.admin)
        _make_board(self.lin, src, "业绩看板")

        url = f"/admin/users/{encode_id('user', self.lin.id)}/handover"
        preview = _send(
            self.client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        etag = preview.headers["ETag"]

        first = _send(
            self.client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-idem-key-0001"},
        )
        self.assertEqual(first.status_code, 201, first.content)

        # 同键同内容重放（带旧 ETag！）：先查幂等再比对 If-Match，必须返回 200 且不重复写入
        replay = _send(
            self.client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-idem-key-0001"},
        )
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(AssetHandover.objects.count(), 1)
        self.assertEqual(
            SourceGrant.objects.filter(user=self.zhou, revoked_at__isnull=True).count(), 1
        )

        # 同键换接收人 -> 422 IDEMPOTENCY_MISMATCH
        mismatch = _send(
            self.client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.wang.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-idem-key-0001"},
        )
        self.assertEqual(
            (mismatch.status_code, mismatch.json()["code"]), (422, "IDEMPOTENCY_MISMATCH")
        )

        # 换新键再交接 -> 409 STATE_CONFLICT，并说明上次转给了谁
        again = _send(
            self.client,
            "post",
            url,
            {"to_user_id": encode_id("user", self.wang.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-idem-key-0002"},
        )
        self.assertEqual((again.status_code, again.json()["code"]), (409, "STATE_CONFLICT"))
        self.assertIn("周岩", again.json()["detail"])
        self.assertEqual(again.json()["details"]["last_to_user_name"], "周岩")

    def test_concurrent_same_idempotency_key_executes_once(self):
        """同一幂等键并发提交：只执行一次（201），另一个重放返回 200 且结果完全一致。"""
        src = _make_source(self.admin, "销售主库")
        _grant(src["source"], self.lin, self.admin)
        _make_board(self.lin, src, "重复点击看板")
        _, etag = handover_service.preview_handover(self.lin.id, self.zhou.id)

        def run(_i: int):
            return handover_service.execute_handover(
                self.admin.id,
                self.lin.id,
                self.zhou.id,
                with_admin=False,
                expected_etag=etag,
                idempotency_key="ho-same-key-race1",
            )

        results = in_threads(2, run)
        statuses = sorted(status for status, _ in results)
        self.assertEqual(statuses, [200, 201], results)
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(AssetHandover.objects.count(), 1)
        self.assertEqual(
            SourceGrant.objects.filter(
                source=src["source"], user=self.zhou, revoked_at__isnull=True
            ).count(),
            1,
        )

    def test_concurrent_two_admins_same_source_different_targets(self):
        src = _make_source(self.admin, "销售主库")
        _grant(src["source"], self.lin, self.admin)
        _make_board(self.lin, src, "并发看板")

        _, etag_zhou = handover_service.preview_handover(self.lin.id, self.zhou.id)
        _, etag_wang = handover_service.preview_handover(self.lin.id, self.wang.id)
        jobs = [
            (self.admin.id, self.zhou.id, etag_zhou, "ho-race-target-01"),
            (self.admin2.id, self.wang.id, etag_wang, "ho-race-target-02"),
        ]

        def run(i: int):
            actor_id, target_id, etag, key = jobs[i]
            try:
                status, body = handover_service.execute_handover(
                    actor_id,
                    self.lin.id,
                    target_id,
                    with_admin=False,
                    expected_etag=etag,
                    idempotency_key=key,
                )
                return ("ok", status, body["handover_id"])
            except Problem as exc:
                return ("err", exc.code, exc.detail)

        results = in_threads(2, run)
        ok_items = [r for r in results if r[0] == "ok"]
        err_items = [r for r in results if r[0] == "err"]
        self.assertEqual(len(ok_items), 1, results)
        self.assertEqual(len(err_items), 1, results)
        self.assertEqual(err_items[0][1], "STATE_CONFLICT")
        self.assertEqual(AssetHandover.objects.count(), 1)
        winner = AssetHandover.objects.get().to_user.display_name
        self.assertIn(winner, err_items[0][2])

    def test_concurrent_mutual_handover_between_two_admins_no_deadlock(self):
        """甲转乙、乙转甲由两名管理员同时发起，验证 lock_accounts 早于 idempotency.claim 不死锁。"""
        _make_user("boss3", display_name="留守管", role="admin")
        s1 = _make_source(self.admin, "库一")
        s2 = _make_source(self.admin, "库二")
        _grant(s1["source"], self.admin, self.admin)
        _grant(s2["source"], self.admin2, self.admin)
        _make_board(self.admin, s1, "甲的看板")
        _make_board(self.admin2, s2, "乙的看板")

        _, etag_ab = handover_service.preview_handover(self.admin.id, self.admin2.id)
        _, etag_ba = handover_service.preview_handover(self.admin2.id, self.admin.id)
        jobs = [
            (self.admin.id, self.admin.id, self.admin2.id, etag_ab, "ho-mutual-ab-001"),
            (self.admin2.id, self.admin2.id, self.admin.id, etag_ba, "ho-mutual-ba-001"),
        ]

        def run(i: int):
            actor_id, from_id, to_id, etag, key = jobs[i]
            try:
                status, _ = handover_service.execute_handover(
                    actor_id,
                    from_id,
                    to_id,
                    with_admin=False,
                    expected_etag=etag,
                    idempotency_key=key,
                )
                return ("ok", status)
            except Problem as exc:
                return ("err", exc.code)

        results = in_threads(2, run)
        self.assertEqual(sum(1 for r in results if r[0] == "ok"), 1, results)
        err_codes = [r[1] for r in results if r[0] == "err"]
        self.assertEqual(len(err_codes), 1, results)
        self.assertIn(err_codes[0], ("STATE_CONFLICT", "FORBIDDEN"))
        self.assertEqual(AssetHandover.objects.count(), 1)

    def test_concurrent_revoke_grant_and_handover_serialized(self):
        """收回授权与资产交接并发竞争同一来源行：无死锁，且不出现状态撕裂。"""
        src = _make_source(self.admin, "竞争主库")
        _grant(src["source"], self.lin, self.admin)
        board, version = _make_board(self.lin, src, "竞争看板")
        share = _make_share_direct(self.lin, board, version)
        # 给林夏再留一个个人文件，确认先收回授权后交接拿旧 ETag 会报 412
        _make_source(self.lin, "个人底稿", scope="personal", owner=self.lin)

        source_version = DataSource.objects.get(id=src["source"].id).row_version
        _, etag = handover_service.preview_handover(self.lin.id, self.zhou.id)
        table_cfg = [
            {
                "table_id": src["table"].id,
                "is_open": True,
                "allow_detail": True,
                "allow_sampling": False,
                "ai_visible": False,
                "open_field_ids": [src["fd_id"].id, src["fd_region"].id, src["fd_amount"].id],
                "ai_field_ids": [],
            }
        ]

        def run(i: int):
            if i == 0:
                try:
                    replace_access_policy(
                        _current(self.admin2),
                        src["source"].id,
                        user_ids=[],
                        tables=table_cfg,
                        expected_version=source_version,
                    )
                    return ("revoke", "ok")
                except Problem as exc:
                    return ("revoke", exc.code)
            try:
                handover_service.execute_handover(
                    self.admin.id,
                    self.lin.id,
                    self.zhou.id,
                    with_admin=False,
                    expected_etag=etag,
                    idempotency_key="ho-vs-revoke-001",
                )
                return ("handover", "ok")
            except Problem as exc:
                return ("handover", exc.code)

        outcomes = dict(in_threads(2, run))
        self.assertEqual(list(outcomes.values()).count("ok"), 1, outcomes)
        share_row = ShareLink.objects.get(id=share.id)
        state = rows("SELECT state FROM share_state WHERE share_id = %s", [share.id])[0]["state"]

        if outcomes["revoke"] == "ok":
            self.assertEqual(outcomes["handover"], "REVISION_CONFLICT")
            self.assertEqual(share_row.revoke_reason, "access_lost")
            self.assertEqual(state, "ended")
            self.assertFalse(
                SourceGrant.objects.filter(
                    source=src["source"], user=self.zhou, revoked_at__isnull=True
                ).exists()
            )
        else:
            self.assertEqual(outcomes["handover"], "ok")
            self.assertEqual(outcomes["revoke"], "REVISION_CONFLICT")
            self.assertIsNone(share_row.revoked_at)
            self.assertEqual(state, "ok")
            self.assertTrue(
                SourceGrant.objects.filter(
                    source=src["source"], user=self.zhou, revoked_at__isnull=True
                ).exists()
            )


class HandoverRollbackAndRecoveryTests(RealDbTestCase):
    """中途故障、提交前核对失败与锁超时整体回退、独立失败审计及同幂等键重试测试。"""

    def setUp(self):
        self.admin = _make_user("boss", display_name="陈总", role="admin")
        self.lin = _make_user("linxia", display_name="林夏")
        self.zhou = _make_user("zhouyan", display_name="周岩")
        self.client = Client()
        _login(self.client, "boss")

        self.src = _make_source(self.admin, "销售主库")
        _grant(self.src["source"], self.lin, self.admin)
        self.pf = _make_source(self.lin, "台账", scope="personal", owner=self.lin)
        _make_source(self.zhou, "台账", scope="personal", owner=self.zhou)
        self.board, self.version = _make_board(self.lin, self.src, "回退测试看板")
        self.share = _make_share_direct(self.lin, self.board, self.version)
        self.conv = Conversation.objects.create(
            kind="business", board=self.board, source=self.src["source"], owner=self.lin
        )

    def _url(self) -> str:
        return f"/admin/users/{encode_id('user', self.lin.id)}/handover"

    def test_pre_commit_check_failure_rolls_back_and_same_key_retries(self):
        preview = _send(
            self.client,
            "post",
            self._url(),
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        etag = preview.headers["ETag"]
        before = _db_snapshot()

        fake_check = {
            "boards": 0,
            "conversations": 0,
            "files": 0,
            "grants": 0,
            "changed_shares": 1,
        }
        with mock.patch.object(handover_service, "_verify_before_commit", return_value=fake_check):
            failed = _send(
                self.client,
                "post",
                self._url(),
                {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
                **{"If-Match": etag, "Idempotency-Key": "ho-retry-check-01"},
            )
        self.assertEqual((failed.status_code, failed.json()["code"]), (503, "HANDOVER_FAILED"))
        self.assertEqual(_db_snapshot(), before)

        fail_log = AuditLog.objects.get(action="account.handover_failed")
        self.assertEqual(fail_log.target_id, self.lin.id)
        self.assertEqual(fail_log.detail["reason"], "提交前核对未通过")

        # 用同一个幂等键直接重试成功
        retried = _send(
            self.client,
            "post",
            self._url(),
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-retry-check-01"},
        )
        self.assertEqual(retried.status_code, 201, retried.content)
        self.assertEqual(AssetHandover.objects.count(), 1)
        self.assertEqual(Board.objects.get(id=self.board.id).owner_id, self.zhou.id)

    def test_mid_transaction_error_rolls_back_and_same_key_retries(self):
        preview = _send(
            self.client,
            "post",
            self._url(),
            {"to_user_id": encode_id("user", self.zhou.id), "dry_run": True},
        )
        etag = preview.headers["ETag"]
        before = _db_snapshot()

        with mock.patch.object(
            handover_service,
            "_end_source_grants",
            side_effect=RuntimeError("simulated_internal_crash"),
        ):
            failed = _send(
                self.client,
                "post",
                self._url(),
                {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
                **{"If-Match": etag, "Idempotency-Key": "ho-retry-crash-01"},
            )
        self.assertEqual((failed.status_code, failed.json()["code"]), (503, "HANDOVER_FAILED"))
        self.assertNotIn("simulated_internal_crash", failed.content.decode())
        self.assertEqual(_db_snapshot(), before)

        fail_log = AuditLog.objects.get(action="account.handover_failed")
        self.assertNotIn("simulated_internal_crash", json.dumps(fail_log.detail))

        # 用同一个幂等键重试成功
        retried = _send(
            self.client,
            "post",
            self._url(),
            {"to_user_id": encode_id("user", self.zhou.id), "confirmed": True},
            **{"If-Match": etag, "Idempotency-Key": "ho-retry-crash-01"},
        )
        self.assertEqual(retried.status_code, 201, retried.content)
        self.assertEqual(AssetHandover.objects.count(), 1)

    def test_lock_timeout_rolls_back_records_audit_and_same_key_retries(self):
        _, etag = handover_service.preview_handover(self.lin.id, self.zhou.id)
        before = _db_snapshot()

        locked = threading.Event()
        release = threading.Event()

        def run(i: int):
            if i == 0:
                with atomic():
                    lock(UserAccount, self.lin.id)
                    locked.set()
                    release.wait(10)
                return "released"
            locked.wait(10)
            try:
                with mock.patch.object(handover_service, "LOCK_TIMEOUT_MS", 200):
                    handover_service.execute_handover(
                        self.admin.id,
                        self.lin.id,
                        self.zhou.id,
                        with_admin=False,
                        expected_etag=etag,
                        idempotency_key="ho-retry-lock-001",
                    )
                return "unexpected_ok"
            except Problem as exc:
                return exc.code
            finally:
                release.set()

        results = in_threads(2, run)
        self.assertEqual(results, ["released", "HANDOVER_FAILED"])
        self.assertEqual(_db_snapshot(), before)

        fail_log = AuditLog.objects.get(action="account.handover_failed")
        self.assertEqual(fail_log.detail["reason"], "等待锁定超时")

        # 锁释放后，用同一个幂等键重试成功
        status, body = handover_service.execute_handover(
            self.admin.id,
            self.lin.id,
            self.zhou.id,
            with_admin=False,
            expected_etag=etag,
            idempotency_key="ho-retry-lock-001",
        )
        self.assertEqual(status, 201)
        self.assertTrue(body["handover_id"].startswith("ho_"))
        self.assertEqual(AssetHandover.objects.count(), 1)
