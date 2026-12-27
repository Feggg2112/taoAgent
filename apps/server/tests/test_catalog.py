"""数据目录、结构登记与发布、三种视图隔离、开放范围与识别确认测试。"""

import ast
import json
import os
import time
from pathlib import Path
from unittest import mock
from uuid import uuid4

from django.test import Client

from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser
from tao.audit.models import AuditLog
from tao.boards.models import Board, BoardVersion
from tao.catalog import (
    admin_view,
    ai_view,
    decisions,
    identify,
    policy,
    resolve,
    snapshot,
    structure,
)
from tao.catalog.evidence import CheckPlan, Checks
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    SourceGrant,
)
from tao.common import events
from tao.common.db import atomic
from tao.common.errors import Problem
from tao.common.events import CatalogDecided, SourceAccessRevoked, SourceDataChanged
from tao.common.ids import encode_id
from tao.common.passwords import hash_password
from tao.conversations.models import AdminRequest
from tao.query import service as query_service
from tao.query.types import KeyStats, MatchStats
from tao.sharing.models import ShareLink
from tao.sources import snapshot as sources_snapshot
from tao.sources.models import DataSource, SourceFileContent, SourceFileVersion, StructureRevision
from tao.sources.structure import RawField, RawForeignKey, RawStructure, RawTable
from tao.tasks import service as tasks_service
from tao.tasks.models import Task
from tests.support import RealDbTestCase, in_threads

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)


def _make_user(login_name: str, role: str = "member", **extra) -> UserAccount:
    """创建测试账号。"""
    extra.setdefault("display_name", login_name)
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=DIGEST, role=role, **extra
    )


def _current(account: UserAccount) -> CurrentUser:
    """构造对应的当前登录用户对象。"""
    a = UserAccount.objects.get(id=account.id)
    return CurrentUser(a.id, a.login_name, a.display_name, a.role, a.session_epoch)


def _send(client: Client, method: str, path: str, body=None, **headers):
    """通过 Django 测试客户端调用 API。"""
    return getattr(client, method)(
        API + path,
        **({"data": body} if body is not None else {}),
        content_type="application/json",
        headers={"X-Real-IP": "10.0.0.1", **headers},
    )


def _login(client: Client, login_name: str):
    """登录指定账号。"""
    resp = _send(client, "post", "/session", {"login_name": login_name, "password": PASSWORD})
    assert resp.status_code == 200, resp.content
    return resp


def _make_source(
    creator: UserAccount,
    name: str,
    *,
    kind: str = "postgresql",
    scope: str = "platform",
    status: str = "draft",
) -> DataSource:
    """创建数据源行（未绑定结构）。"""
    time.sleep(0.002)
    return DataSource.objects.create(
        name=name,
        kind=kind,
        scope=scope,
        owner_id=creator.id if scope == "personal" else None,
        status=status,
        created_id=creator.id,
    )


def _sales_raw(*, schema: str = "sales") -> RawStructure:
    """标准双表销售结构（orders + payments + 敏感工资列）。"""
    return RawStructure(
        tables=(
            RawTable(
                schema=schema,
                name="orders",
                display_name="订单",
                comment="主订单表",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False, comment="主键编号"),
                    RawField(
                        "ordered_at",
                        "datetime",
                        "timestamptz",
                        nullable=False,
                        time_basis="utc",
                        comment="下单时间",
                    ),
                    RawField(
                        "amount",
                        "decimal",
                        "numeric(12,2)",
                        precision=12,
                        scale=2,
                        nullable=False,
                        comment="订单实付金额，不含 sales_salary 提成",
                    ),
                    RawField(
                        "sales_salary",
                        "decimal",
                        "numeric(12,2)",
                        precision=12,
                        scale=2,
                        nullable=True,
                        comment="业务员工资",
                    ),
                ),
            ),
            RawTable(
                schema=schema,
                name="payments",
                display_name="支付",
                comment="支付流水，关联订单表",
                primary_key=("id",),
                foreign_keys=(
                    RawForeignKey(
                        columns=("order_id",),
                        target_schema=schema,
                        target_table="orders",
                        target_columns=("id",),
                    ),
                ),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("order_id", "integer", "bigint", nullable=False, comment="关联订单"),
                    RawField(
                        "paid_amount",
                        "decimal",
                        "numeric(12,2)",
                        precision=12,
                        scale=2,
                        nullable=False,
                    ),
                ),
            ),
        )
    )


class _EventCapture:
    """在测试期间登记临时事件监听器以捕获同事务事件，退出时自动清理。"""

    def __init__(self, *kinds: type):
        self.kinds = kinds
        self.received: list[object] = []
        self._saved: dict[type, dict] = {}

    def __enter__(self):
        for kind in self.kinds:
            self._saved[kind] = dict(events._handlers[kind])
            module = sorted(events.REQUIRED[kind])[0]
            events.register(kind, module, self.received.append)
        return self

    def __exit__(self, *exc):
        for kind, orig in self._saved.items():
            events._handlers[kind] = orig


class StructureRegisterPublishTests(RealDbTestCase):
    """结构登记、指纹复用、差异检测、发布沿用与新旧结构并存。"""

    def setUp(self):
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.lin = _make_user("linxia", "member", display_name="林夏")

    def test_initial_register_platform_vs_personal_and_fingerprint_reuse(self):
        # 1. 平台来源默认全关
        src = _make_source(self.admin, "销售主库", kind="postgresql", scope="platform")
        with _EventCapture(SourceDataChanged) as cap:
            reg1 = structure.register(src.id, _sales_raw())
        self.assertTrue(reg1.is_new)
        self.assertFalse(reg1.needs_action)
        self.assertEqual(len(cap.received), 1)
        src.refresh_from_db()
        self.assertEqual(src.current_structure_id, reg1.structure_id)

        tables = list(CatalogTable.objects.filter(source_id=src.id))
        self.assertEqual(len(tables), 2)
        self.assertTrue(
            all(
                not (t.is_open or t.allow_detail or t.allow_sampling or t.ai_visible)
                for t in tables
            )
        )
        self.assertTrue(
            all(
                not (f.is_open or f.ai_visible)
                for f in CatalogField.objects.filter(table__source_id=src.id)
            )
        )

        # 2. 列顺序与注释变化不算结构变更，复用原 StructureRevision
        reordered = RawStructure(
            tables=(
                RawTable(
                    schema="sales",
                    name="orders",
                    comment="注释改了",
                    primary_key=("id",),
                    fields=(
                        RawField("sales_salary", "decimal", "numeric(12,2)", precision=12, scale=2),
                        RawField(
                            "amount",
                            "decimal",
                            "numeric(12,2)",
                            precision=12,
                            scale=2,
                            nullable=False,
                        ),
                        RawField(
                            "ordered_at",
                            "datetime",
                            "timestamptz",
                            nullable=False,
                            time_basis="utc",
                        ),
                        RawField("id", "integer", "bigint", nullable=False),
                    ),
                ),
                _sales_raw().tables[1],
            )
        )
        reg_same = structure.register(src.id, reordered)
        self.assertFalse(reg_same.is_new)
        self.assertFalse(reg_same.needs_action)
        self.assertEqual(reg_same.structure_id, reg1.structure_id)
        self.assertEqual(StructureRevision.objects.filter(source_id=src.id).count(), 1)

        # 3. 个人 CSV 来源：表/字段/明细/采样自动对本人开放，但 ai_visible 仍默认关闭
        csv_src = _make_source(self.lin, "十二月台账", kind="csv", scope="personal")
        csv_raw = RawStructure(
            tables=(
                RawTable(
                    schema="",
                    name="data",
                    display_name="dec_sales.csv",
                    fields=(
                        RawField("订单号", "text", "text", nullable=False),
                        RawField("金额", "decimal", "decimal(12,2)", precision=12, scale=2),
                    ),
                ),
            )
        )
        reg_csv = structure.register(csv_src.id, csv_raw)
        self.assertTrue(reg_csv.is_new)
        t_csv = CatalogTable.objects.get(source_id=csv_src.id)
        self.assertEqual((t_csv.physical_name, t_csv.display_name), ("data", "dec_sales.csv"))
        self.assertTrue(t_csv.is_open and t_csv.allow_detail and t_csv.allow_sampling)
        self.assertFalse(t_csv.ai_visible)
        for f in CatalogField.objects.filter(table=t_csv):
            self.assertTrue(f.is_open)
            self.assertFalse(f.ai_visible)

        # 个人来源新增列也自动对本人开放，但 ai_visible 仍为 False
        csv_v2 = RawStructure(
            tables=(
                RawTable(
                    schema="",
                    name="data",
                    display_name="dec_sales.csv",
                    fields=(
                        RawField("订单号", "text", "text", nullable=False),
                        RawField("金额", "decimal", "decimal(12,2)", precision=12, scale=2),
                        RawField("备注", "text", "text"),
                    ),
                ),
            )
        )
        reg_csv2 = structure.register(csv_src.id, csv_v2)
        self.assertTrue(reg_csv2.is_new)
        self.assertFalse(reg_csv2.needs_action)
        self.assertEqual(
            reg_csv2.changes, [{"kind": "added", "table": "dec_sales.csv", "name": "备注"}]
        )
        note_col = CatalogField.objects.get(table=t_csv, physical_name="备注")
        self.assertTrue(note_col.is_open)
        self.assertFalse(note_col.ai_visible)

    def test_breaking_changes_publish_mapping_carry_over_and_coexistence(self):
        src = _make_source(self.admin, "交易库", kind="mysql", scope="platform")
        raw1 = _sales_raw(schema="")
        reg1 = structure.register(src.id, raw1)
        rev1_id = reg1.structure_id

        t_orders = CatalogTable.objects.get(source_id=src.id, physical_name="orders")
        t_payments = CatalogTable.objects.get(source_id=src.id, physical_name="payments")
        f_order_id = CatalogField.objects.get(table=t_orders, physical_name="id")
        f_amount = CatalogField.objects.get(table=t_orders, physical_name="amount")
        f_salary = CatalogField.objects.get(table=t_orders, physical_name="sales_salary")
        f_pay_id = CatalogField.objects.get(table=t_payments, physical_name="id")
        f_pay_oid = CatalogField.objects.get(table=t_payments, physical_name="order_id")

        # 开放 amount 并允许 AI，确认 orders 业务标识和 payments -> orders 关系
        CatalogTable.objects.filter(id=t_orders.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(id=f_amount.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(id=f_salary.id).update(is_open=True, ai_visible=True)
        bk_orders = BusinessKey.objects.create(table=t_orders, kind="identity", origin="declared")
        from tao.catalog.models import BusinessKeyField, RelationKeyPair

        BusinessKeyField.objects.create(business_key=bk_orders, position=1, field=f_order_id)
        BusinessKeyConfirmation.objects.create(
            business_key=bk_orders,
            structure_id=rev1_id,
            table_id=t_orders.id,
            kind="identity",
            status="confirmed",
            basis="declared",
            evidence={"rows": 100, "unique": True, "empty_rows": 0, "matched_rows": None},
        )
        rel = Relation.objects.create(
            source=src,
            from_table=t_payments,
            to_table=t_orders,
            cardinality="many_to_one",
            origin="declared",
        )
        RelationKeyPair.objects.create(
            relation=rel, position=1, from_field=f_pay_oid, to_field=f_order_id
        )
        RelationConfirmation.objects.create(
            relation=rel,
            structure_id=rev1_id,
            status="confirmed",
            basis="manual",
            evidence={
                "types_match": True,
                "target_unique": True,
                "from_rows": 200,
                "matched_rows": 200,
                "null_keys": 0,
            },
            decided=self.admin,
        )

        # v2：amount 改名为 net_amount（同 decimal），sales_salary 删除，payments.paid_amount 变型为 text，新增 channel
        raw2 = RawStructure(
            tables=(
                RawTable(
                    schema="",
                    name="orders",
                    primary_key=("id",),
                    fields=(
                        RawField("id", "integer", "bigint", nullable=False),
                        RawField(
                            "ordered_at", "datetime", "datetime", nullable=False, time_basis="utc"
                        ),
                        RawField(
                            "net_amount",
                            "decimal",
                            "decimal(12,2)",
                            precision=12,
                            scale=2,
                            nullable=False,
                        ),
                        RawField("channel", "text", "varchar(32)"),
                    ),
                ),
                RawTable(
                    schema="",
                    name="payments",
                    primary_key=("id",),
                    fields=(
                        RawField("id", "integer", "bigint", nullable=False),
                        RawField("order_id", "integer", "bigint", nullable=False),
                        RawField("paid_amount", "text", "varchar(32)", nullable=False),
                    ),
                ),
            )
        )
        reg2 = structure.register(src.id, raw2)
        self.assertTrue(reg2.is_new)
        self.assertTrue(reg2.needs_action)
        kinds = {c["kind"] for c in reg2.changes}
        self.assertEqual(kinds, {"renamed", "type_changed", "added"})
        # amount 与 sales_salary 均为 decimal，都会把 net_amount 列为改名候选
        renamed_fids = {c["field_id"] for c in reg2.changes if c["kind"] == "renamed"}
        self.assertEqual(
            renamed_fids,
            {encode_id("field", f_amount.id), encode_id("field", f_salary.id)},
        )
        # 未发布前目录和当前结构均未改变
        src.refresh_from_db()
        self.assertEqual(src.current_structure_id, rev1_id)

        # 未处理全部差异时 publish 返回 422
        with self.assertRaises(Problem) as caught, atomic():
            structure.publish(
                src.id,
                reg2.structure_id,
                mappings=[],
                accept_missing=[],
                actor_id=self.admin.id,
            )
        self.assertEqual(caught.exception.code, "VALIDATION_FAILED")

        # 验证 plan_checks 计划出未变动的业务标识与关系
        plan: CheckPlan = structure.plan_checks(
            src.id,
            reg2.structure_id,
            mappings=[
                {"field_id": encode_id("field", f_amount.id), "new_physical_name": "net_amount"}
            ],
        )
        self.assertEqual(len(plan.keys), 1)
        self.assertEqual(len(plan.matches), 1)

        # 构造检查结果：业务标识通过，关系匹配率骤降超过 5 个百分点（不沿用）
        checks = Checks(
            keys={
                encode_id("business_key", bk_orders.id): KeyStats(
                    rows=120, distinct=120, null_rows=0
                )
            },
            matches={
                encode_id("relation", rel.id): MatchStats(
                    from_rows=200, matched_rows=150, null_keys=0, target_unique=True
                )
            },
        )
        with _EventCapture(SourceDataChanged) as cap, atomic():
            structure.publish(
                src.id,
                reg2.structure_id,
                mappings=[
                    {
                        "field_id": encode_id("field", f_amount.id),
                        "new_physical_name": "net_amount",
                        # 省略 keep_ai_visible，默认为 False
                    }
                ],
                accept_missing=[encode_id("field", f_salary.id)],
                actor_id=self.admin.id,
                checks=checks,
            )
        self.assertEqual(len(cap.received), 1)
        self.assertEqual(cap.received[0], SourceDataChanged(src.id, "structure_published"))

        # 校验目录变更结果
        src.refresh_from_db()
        self.assertEqual(src.current_structure_id, reg2.structure_id)
        self.assertEqual(
            src.ai_scope_epoch, 2
        )  # amount 与缺失的 sales_salary 失去 AI 可见，epoch 加一
        f_amount.refresh_from_db()
        self.assertEqual(f_amount.physical_name, "net_amount")
        self.assertTrue(f_amount.is_open)
        self.assertFalse(f_amount.ai_visible)
        f_salary.refresh_from_db()
        self.assertTrue(f_salary.is_missing)
        self.assertTrue(f_salary.is_open)  # 保留 is_open 供旧结构读取
        f_channel = CatalogField.objects.get(table=t_orders, physical_name="channel")
        self.assertFalse(f_channel.is_open)
        self.assertFalse(f_channel.ai_visible)

        # 新旧结构并存：resolve.load 各自按对应快照还原当时列名与结论
        cat_v1 = resolve.load(src.id, rev1_id)
        cat_v2 = resolve.load(src.id, reg2.structure_id)
        amt_ref = encode_id("field", f_amount.id)
        self.assertEqual(cat_v1.field(amt_ref).physical_name, "amount")
        self.assertEqual(cat_v2.field(amt_ref).physical_name, "net_amount")
        self.assertIsNotNone(cat_v1.field(encode_id("field", f_salary.id)))
        self.assertIsNone(cat_v2.field(encode_id("field", f_salary.id)))
        # orders 业务标识自动沿用（basis='carried_over', decided_by=None）
        v2_bk_conf = BusinessKeyConfirmation.objects.get(
            business_key=bk_orders, structure_id=reg2.structure_id
        )
        self.assertEqual(
            (v2_bk_conf.status, v2_bk_conf.basis, v2_bk_conf.decided_id),
            ("confirmed", "carried_over", None),
        )
        # 关系在 v1 仍为 confirmed，在 v2 因匹配率骤降未沿用而回到 pending 且带 LOW_MATCH 疑点
        self.assertEqual(cat_v1.relations[encode_id("relation", rel.id)].decision, "confirmed")
        self.assertEqual(cat_v2.relations[encode_id("relation", rel.id)].decision, "pending")
        rel_list = admin_view.list_relations(src.id, scope="platform")
        self.assertIn("LOW_MATCH", rel_list[0]["doubts"])
        self.assertIsNotNone(f_pay_id)

        # 重复 publish 返回 409
        with self.assertRaises(Problem) as caught, atomic():
            structure.publish(
                src.id,
                reg2.structure_id,
                mappings=[],
                accept_missing=[],
                actor_id=self.admin.id,
            )
        self.assertEqual(caught.exception.code, "STATE_CONFLICT")

    def test_snapshot_from_json_compatible_with_sources_snapshot_dump(self):
        raw = _sales_raw(schema="")
        dumped = sources_snapshot.dump(
            raw, table_id=lambda _: uuid4(), field_id=lambda _t, _f: uuid4()
        )
        parsed = snapshot.from_json(dumped)
        self.assertEqual(len(parsed.tables), 2)
        self.assertEqual(parsed.tables[0].fields[0].position, 1)

    def test_rename_keep_ai_visible_dropped_table_and_column_changed_doubt(self):
        src = _make_source(self.admin, "演进库", kind="mysql", scope="platform")
        reg1 = structure.register(
            src.id,
            RawStructure(
                tables=(
                    RawTable(
                        "",
                        "items",
                        fields=(
                            RawField("sku", "text", "varchar(32)", nullable=False),
                            RawField("label", "text", "varchar(64)"),
                        ),
                    ),
                    RawTable(
                        "",
                        "obsolete",
                        fields=(RawField("x", "integer", "int"),),
                    ),
                )
            ),
        )
        t_items = CatalogTable.objects.get(source=src, physical_name="items")
        t_obs = CatalogTable.objects.get(source=src, physical_name="obsolete")
        f_sku = CatalogField.objects.get(table=t_items, physical_name="sku")
        f_obs_x = CatalogField.objects.get(table=t_obs, physical_name="x")
        CatalogTable.objects.filter(id=t_items.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(id=f_sku.id).update(is_open=True, ai_visible=True)

        from tao.catalog.models import BusinessKeyField

        bk = BusinessKey.objects.create(table=t_items, kind="identity", origin="manual")
        BusinessKeyField.objects.create(business_key=bk, position=1, field=f_sku)
        BusinessKeyConfirmation.objects.create(
            business_key=bk,
            structure_id=reg1.structure_id,
            table_id=t_items.id,
            kind="identity",
            status="confirmed",
            basis="manual",
            decided=self.admin,
        )

        # sku 改名为 sku_code，整张 obsolete 表消失
        reg2 = structure.register(
            src.id,
            RawStructure(
                tables=(
                    RawTable(
                        "",
                        "items",
                        fields=(
                            RawField("sku_code", "text", "varchar(32)", nullable=False),
                            RawField("label", "text", "varchar(64)"),
                        ),
                    ),
                )
            ),
        )
        self.assertTrue(reg2.needs_action)
        with atomic():
            structure.publish(
                src.id,
                reg2.structure_id,
                mappings=[
                    {
                        "field_id": encode_id("field", f_sku.id),
                        "new_physical_name": "sku_code",
                        "keep_ai_visible": True,
                    }
                ],
                accept_missing=[encode_id("field", f_obs_x.id)],
                actor_id=self.admin.id,
            )
        f_sku.refresh_from_db()
        t_obs.refresh_from_db()
        self.assertEqual((f_sku.physical_name, f_sku.ai_visible), ("sku_code", True))
        self.assertTrue(t_obs.is_missing)
        # 键列改名后，业务标识不再自动沿用，回到 pending 且带 COLUMN_CHANGED 疑点
        bks = admin_view.list_business_keys(t_items.id, scope="platform")
        self.assertEqual(bks[0]["status"], "pending")
        self.assertIn("COLUMN_CHANGED", bks[0]["doubts"])


class ViewsIsolationTests(RealDbTestCase):
    """业务视图、管理视图与 AI 视图隔离测试。"""

    def setUp(self):
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.lin = _make_user("linxia", "member", display_name="林夏")
        self.zhou = _make_user("zhouning", "member", display_name="周宁")
        self.admin_client = Client()
        self.lin_client = Client()
        _login(self.admin_client, "boss")
        _login(self.lin_client, "linxia")

        # 平台来源（PostgreSQL，带模式名）
        self.pg = _make_source(self.admin, "销售中心主库", kind="postgresql", status="draft")
        self.rev = structure.register(self.pg.id, _sales_raw(schema="sales"))
        DataSource.objects.filter(id=self.pg.id).update(status="active")

        self.t_orders = CatalogTable.objects.get(source_id=self.pg.id, physical_name="orders")
        self.t_payments = CatalogTable.objects.get(source_id=self.pg.id, physical_name="payments")
        self.f_oid = CatalogField.objects.get(table=self.t_orders, physical_name="id")
        self.f_oat = CatalogField.objects.get(table=self.t_orders, physical_name="ordered_at")
        self.f_amt = CatalogField.objects.get(table=self.t_orders, physical_name="amount")
        self.f_sal = CatalogField.objects.get(table=self.t_orders, physical_name="sales_salary")
        self.f_pid = CatalogField.objects.get(table=self.t_payments, physical_name="id")
        self.f_poid = CatalogField.objects.get(table=self.t_payments, physical_name="order_id")
        self.f_pamt = CatalogField.objects.get(table=self.t_payments, physical_name="paid_amount")

        # 确认 orders 主标识与 payments -> orders 关系
        from tao.catalog.models import BusinessKeyField, RelationKeyPair

        bk = BusinessKey.objects.create(table=self.t_orders, kind="identity", origin="declared")
        BusinessKeyField.objects.create(business_key=bk, position=1, field=self.f_oid)
        BusinessKeyConfirmation.objects.create(
            business_key=bk,
            structure_id=self.rev.structure_id,
            table_id=self.t_orders.id,
            kind="identity",
            status="confirmed",
            basis="declared",
        )
        self.rel = Relation.objects.create(
            source=self.pg,
            from_table=self.t_payments,
            to_table=self.t_orders,
            cardinality="many_to_one",
            origin="declared",
        )
        RelationKeyPair.objects.create(
            relation=self.rel, position=1, from_field=self.f_poid, to_field=self.f_oid
        )
        RelationConfirmation.objects.create(
            relation=self.rel,
            structure_id=self.rev.structure_id,
            status="confirmed",
            basis="manual",
            decided=self.admin,
        )

    def test_ai_view_imports_no_forbidden_modules(self):
        """静态检查 ai_view.py 不导入任何 models/resolve/其他视图或 sources。"""
        path = Path(ai_view.__file__)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        forbidden_prefixes = (
            "tao.catalog.",
            "tao.sources",
            "tao.query",
            "tao.tasks",
            "tao.sharing",
            "tao.conversations",
            "sqlalchemy",
            "duckdb",
        )
        for mod in imported:
            for bad in forbidden_prefixes:
                self.assertFalse(mod.startswith(bad), f"ai_view 禁止导入 {mod}")

    def test_business_view_strict_grants_fk_hiding_and_search(self):
        # 1. 未授权时业务员和管理员都看不到平台来源（管理员不放宽）
        self.assertEqual(_send(self.lin_client, "get", "/sources").json()["items"], [])
        self.assertEqual(_send(self.admin_client, "get", "/sources").json()["items"], [])
        self.assertEqual(
            _send(
                self.admin_client, "get", f"/sources/{encode_id('source', self.pg.id)}/catalog"
            ).status_code,
            404,
        )

        # 2. 仅授权 linxia，并仅开放 orders（不含 sales_salary）和 payments（不含 order_id）
        SourceGrant.objects.create(source=self.pg, user=self.lin, granted=self.admin)
        CatalogTable.objects.filter(id=self.t_orders.id).update(
            is_open=True, allow_detail=True, ai_visible=True
        )
        CatalogField.objects.filter(id__in=[self.f_oid.id, self.f_oat.id, self.f_amt.id]).update(
            is_open=True, ai_visible=True
        )
        CatalogTable.objects.filter(id=self.t_payments.id).update(is_open=True)
        CatalogField.objects.filter(id__in=[self.f_pid.id, self.f_pamt.id]).update(is_open=True)

        # 新增一个 draft 平台来源（即使授权也不出现在 /sources）和一个个人 CSV 来源
        draft_src = _make_source(self.admin, "配置中库", status="draft")
        structure.register(draft_src.id, _sales_raw())
        SourceGrant.objects.create(source=draft_src, user=self.lin, granted=self.admin)

        my_csv = _make_source(self.lin, "我的台账", kind="csv", scope="personal", status="draft")
        fv = SourceFileVersion.objects.create(
            source=my_csv,
            version_no=1,
            original_name="sales.csv",
            format="csv",
            size_bytes=100,
            sha256="a" * 64,
            uploaded=self.lin,
        )
        SourceFileContent.objects.create(file_version=fv, storage_key="k/sales.csv")
        reg_csv = structure.register(
            my_csv.id,
            RawStructure(
                tables=(
                    RawTable(
                        schema="",
                        name="data",
                        display_name="sales.csv",
                        fields=(RawField("单号", "text", "text", nullable=False),),
                    ),
                )
            ),
            file_version_id=fv.id,
        )
        DataSource.objects.filter(id=my_csv.id).update(
            status="active",
            current_file_version_id=fv.id,
            current_structure_id=reg_csv.structure_id,
        )

        # GET /sources：可见已授权 active 平台来源 + 本人就绪个人文件，不含 draft
        listed = _send(self.lin_client, "get", "/sources").json()
        self.assertEqual({x["name"] for x in listed["items"]}, {"销售中心主库", "我的台账"})
        pg_item = next(x for x in listed["items"] if x["name"] == "销售中心主库")
        self.assertTrue(pg_item["ai_enabled"])

        # 2. 确认返回的字段清单不含未开放的 sales_salary，且因 payments.order_id 未开放，关系不返回
        cat = _send(
            self.lin_client, "get", f"/sources/{encode_id('source', self.pg.id)}/catalog"
        ).json()
        self.assertEqual(len(cat["tables"]), 2)
        orders_view = next(t for t in cat["tables"] if t["physical_name"] == "orders")
        payments_view = next(t for t in cat["tables"] if t["physical_name"] == "payments")
        self.assertEqual(orders_view["physical_schema"], "sales")
        self.assertTrue(orders_view["ready"])
        self.assertFalse(payments_view["ready"])
        self.assertEqual(
            [f["physical_name"] for f in orders_view["fields"]],
            ["id", "ordered_at", "amount"],
        )
        self.assertEqual(cat["relations"], [])

        # 搜索仅存在于未开放字段上的词（“业务员工资”），绝不匹配也不泄露
        searched = _send(
            self.lin_client,
            "get",
            f"/sources/{encode_id('source', self.pg.id)}/catalog?q=业务员工资",
        ).json()
        self.assertEqual(searched["tables"], [])

        # 维护中来源仍出现在 /sources 且可查看目录结构；/sources 分页游标与用户绑定
        DataSource.objects.filter(id=self.pg.id).update(status="maintenance")
        p1 = _send(self.lin_client, "get", "/sources?limit=1").json()
        self.assertEqual(len(p1["items"]), 1)
        self.assertIsNotNone(p1["next_cursor"])
        p2 = _send(self.lin_client, "get", f"/sources?limit=1&cursor={p1['next_cursor']}").json()
        self.assertEqual(len(p2["items"]), 1)
        self.assertIsNone(p2["next_cursor"])
        # 其他用户拿 linxia 的游标返回 422
        self.assertEqual(
            _send(
                self.admin_client, "get", f"/sources?limit=1&cursor={p1['next_cursor']}"
            ).status_code,
            422,
        )
        self.assertEqual(
            _send(
                self.lin_client, "get", f"/sources/{encode_id('source', self.pg.id)}/catalog"
            ).status_code,
            200,
        )
        DataSource.objects.filter(id=self.pg.id).update(status="active")

        # 开放 payments.order_id 后，关系可见且外键标记为 foreign；若关闭 orders，外键标记变为 None
        CatalogField.objects.filter(id=self.f_poid.id).update(is_open=True)
        cat2 = _send(
            self.lin_client, "get", f"/sources/{encode_id('source', self.pg.id)}/catalog"
        ).json()
        self.assertEqual(len(cat2["relations"]), 1)
        p_view = next(t for t in cat2["tables"] if t["physical_name"] == "payments")
        poid_view = next(f for f in p_view["fields"] if f["physical_name"] == "order_id")
        self.assertEqual(poid_view["key"], "foreign")

        CatalogTable.objects.filter(id=self.t_orders.id).update(is_open=False, ai_visible=False)
        cat3 = _send(
            self.lin_client, "get", f"/sources/{encode_id('source', self.pg.id)}/catalog"
        ).json()
        p_view3 = next(t for t in cat3["tables"] if t["physical_name"] == "payments")
        poid_view3 = next(f for f in p_view3["fields"] if f["physical_name"] == "order_id")
        self.assertIsNone(poid_view3["key"])
        self.assertEqual(cat3["relations"], [])

        # CSV 个人文件的 physical_name 恒为 None，key 恒为 None，带 file_version_no=1
        csv_cat = _send(
            self.lin_client, "get", f"/sources/{encode_id('source', my_csv.id)}/catalog"
        ).json()
        self.assertEqual(csv_cat["source"]["file_version_no"], 1)
        self.assertIsNone(csv_cat["tables"][0]["physical_name"])
        self.assertIsNone(csv_cat["tables"][0]["physical_schema"])
        self.assertIsNone(csv_cat["tables"][0]["fields"][0]["key"])

    def test_ai_view_whitelist_and_comment_disclosure(self):
        # 开放 orders 与 amount/id，关闭 sales_salary；amount 的注释提及了未授权的 sales_salary
        CatalogTable.objects.filter(id=self.t_orders.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(id__in=[self.f_oid.id, self.f_amt.id]).update(
            is_open=True, ai_visible=True
        )
        # 也开启 payments 但不开放 order_id 给 AI（但对业务开放）
        CatalogTable.objects.filter(id=self.t_payments.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(id=self.f_pid.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(id=self.f_poid.id).update(is_open=True, ai_visible=False)

        cat = ai_view.load_ai_catalog(self.pg.id, include_pending_relations=False)
        self.assertEqual(len(cat.tables), 2)
        orders_ai = next(t for t in cat.tables if t.physical_name == "orders")
        field_names = [f.physical_name for f in orders_ai.fields]
        self.assertEqual(field_names, ["id", "amount"])
        # amount 注释因提及未授权列名 sales_salary 被整条扣下，且原因不泄露 sales_salary
        amt_ai = next(f for f in orders_ai.fields if f.physical_name == "amount")
        self.assertIsNone(amt_ai.comment)
        self.assertEqual(len(cat.held_back), 1)
        self.assertEqual(cat.held_back[0].field, "amount")
        self.assertNotIn("sales_salary", cat.held_back[0].reason)
        # 关系中 from_field(order_id) 未对 AI 开放，因此 from_name 为 None，而 to_field(id) 允许 AI 所以 to_name='id'
        self.assertEqual(len(cat.relations), 1)
        self.assertIsNone(cat.relations[0].pairs[0].from_name)
        self.assertEqual(cat.relations[0].pairs[0].to_name, "id")

        # 业务助手不看未确认关系；数据源助手（include_pending_relations=True）能看候选但不看已拒绝
        from tao.catalog.models import RelationKeyPair

        pending_rel = Relation.objects.create(
            source=self.pg,
            from_table=self.t_payments,
            to_table=self.t_orders,
            cardinality="many_to_one",
            origin="inferred",
        )
        RelationKeyPair.objects.create(
            relation=pending_rel, position=1, from_field=self.f_pid, to_field=self.f_oid
        )
        biz_ai = ai_view.load_ai_catalog(self.pg.id, include_pending_relations=False)
        adm_ai = ai_view.load_ai_catalog(self.pg.id, include_pending_relations=True)
        self.assertEqual(len(biz_ai.relations), 1)
        self.assertEqual(len(adm_ai.relations), 2)

        # 未授权用户调用带 user_id 的 load_ai_catalog 返回 404
        with self.assertRaises(Problem) as caught:
            ai_view.load_ai_catalog(self.pg.id, user_id=self.zhou.id)
        self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_admin_tables_patch_validation_and_requests(self):
        # 1. GET /admin/sources/{id}/tables 返回全量（含未开放列）并带 ETag
        res = _send(
            self.admin_client, "get", f"/admin/sources/{encode_id('source', self.pg.id)}/tables"
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["ETag"], '"1"')
        self.assertEqual(len(res.json()["items"]), 2)
        self.assertIn("sales_salary", res.content.decode())
        # 业务员调用返回 403
        self.assertEqual(
            _send(
                self.lin_client, "get", f"/admin/sources/{encode_id('source', self.pg.id)}/tables"
            ).status_code,
            403,
        )

        # 2. PATCH 表说明：区分省略与显式 null 清空
        t_path = f"/admin/tables/{encode_id('table', self.t_orders.id)}"
        p1 = _send(
            self.admin_client, "patch", t_path, {"name": "销售订单", "row_meaning": "一张订单"}
        )
        self.assertEqual(p1.status_code, 200)
        self.assertEqual((p1.json()["name"], p1.json()["row_meaning"]), ("销售订单", "一张订单"))
        # 只传 name 时 row_meaning 不被清空
        p2 = _send(self.admin_client, "patch", t_path, {"name": "主订单"})
        self.assertEqual((p2.json()["name"], p2.json()["row_meaning"]), ("主订单", "一张订单"))
        # 显式传 row_meaning: null 清空
        p3 = _send(self.admin_client, "patch", t_path, {"row_meaning": None})
        self.assertIsNone(p3.json()["row_meaning"])
        # name 传 null 返回 422
        self.assertEqual(_send(self.admin_client, "patch", t_path, {"name": None}).status_code, 422)

        # 3. PATCH 字段说明与类型校验
        f_dt = f"/admin/fields/{encode_id('field', self.f_oat.id)}"
        f_num = f"/admin/fields/{encode_id('field', self.f_amt.id)}"
        # 日期时间列允许设 time_basis，拒绝 unit_code
        self.assertEqual(
            _send(self.admin_client, "patch", f_dt, {"time_basis": "business"}).status_code, 200
        )
        self.assertEqual(
            _send(self.admin_client, "patch", f_dt, {"unit_code": "CNY"}).status_code, 422
        )
        # 数字列允许设 unit_code / unit_exponent，拒绝 time_basis
        ok_num = _send(
            self.admin_client,
            "patch",
            f_num,
            {"name": "实付额", "unit_code": "CNY", "unit_exponent": -2},
        )
        self.assertEqual(ok_num.status_code, 200)
        self.assertEqual((ok_num.json()["unit_code"], ok_num.json()["unit_exponent"]), ("CNY", -2))
        self.assertEqual(
            _send(self.admin_client, "patch", f_num, {"time_basis": "utc"}).status_code, 422
        )
        # 显式 null 清空单位
        clr = _send(self.admin_client, "patch", f_num, {"unit_code": None, "unit_exponent": None})
        self.assertEqual((clr.json()["unit_code"], clr.json()["unit_exponent"]), (None, None))

        # 4. GET /admin/requests：只查平台来源，不含提问人，早的在前，支持翻页
        personal = _make_source(self.lin, "私人文件", kind="csv", scope="personal")
        structure.register(
            personal.id,
            RawStructure(tables=(RawTable("", "data", fields=(RawField("a", "text", "text"),)),)),
        )
        t_pers = CatalogTable.objects.get(source=personal)
        tk1 = Task.objects.create(kind="introspect", source=self.pg, created=self.lin)
        tk2 = Task.objects.create(kind="introspect", source=personal, created=self.lin)
        AdminRequest.objects.create(
            kind="business_key",
            source=self.pg,
            task=tk1,
            question_ids=[uuid4()],
            table=self.t_payments,
            reason="支付表缺少业务标识",
            requested=self.lin,
            status="open",
        )
        time.sleep(0.01)
        AdminRequest.objects.create(
            kind="relation",
            source=self.pg,
            task=tk1,
            question_ids=[uuid4()],
            from_table=self.t_payments,
            to_table=self.t_orders,
            reason="缺少订单与支付关系",
            requested=self.lin,
            status="open",
        )
        # 个人来源待办不得出现在管理员列表
        AdminRequest.objects.create(
            kind="business_key",
            source=personal,
            task=tk2,
            question_ids=[uuid4()],
            table=t_pers,
            reason="个人待办",
            requested=self.lin,
            status="open",
        )

        page1 = _send(self.admin_client, "get", "/admin/requests?status=open&limit=1").json()
        self.assertEqual(len(page1["items"]), 1)
        self.assertEqual(page1["items"][0]["kind"], "business_key")
        self.assertNotIn("requested_by", page1["items"][0])
        self.assertNotIn("linxia", json.dumps(page1))
        page2 = _send(
            self.admin_client,
            "get",
            f"/admin/requests?status=open&limit=1&cursor={page1['next_cursor']}",
        ).json()
        self.assertEqual(len(page2["items"]), 1)
        self.assertEqual(page2["items"][0]["kind"], "relation")
        self.assertIsNone(page2["next_cursor"])


class AccessPolicyTests(RealDbTestCase):
    """开放范围预览、AI 扩大确认、收回授权联动事件、并发乐观锁与个人文件范围。"""

    def setUp(self):
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.lin = _make_user("linxia", "member", display_name="林夏")
        self.disabled = _make_user("offuser", "member", display_name="已停用", is_active=False)
        self.admin_client = Client()
        self.lin_client = Client()
        _login(self.admin_client, "boss")
        _login(self.lin_client, "linxia")

        self.src = _make_source(self.admin, "销售主库", kind="postgresql", status="draft")
        self.rev = structure.register(self.src.id, _sales_raw(schema="sales"))
        DataSource.objects.filter(id=self.src.id).update(status="active")

        self.t_orders = CatalogTable.objects.get(source=self.src, physical_name="orders")
        self.t_payments = CatalogTable.objects.get(source=self.src, physical_name="payments")
        self.f_oid = CatalogField.objects.get(table=self.t_orders, physical_name="id")
        self.f_amt = CatalogField.objects.get(table=self.t_orders, physical_name="amount")
        self.f_sal = CatalogField.objects.get(table=self.t_orders, physical_name="sales_salary")
        self.f_pid = CatalogField.objects.get(table=self.t_payments, physical_name="id")
        self.f_poid = CatalogField.objects.get(table=self.t_payments, physical_name="order_id")

        from tao.catalog.models import BusinessKeyField, RelationKeyPair

        # 仅确认 orders 业务标识（payments 未就绪），确认一条关系
        bk = BusinessKey.objects.create(table=self.t_orders, kind="identity", origin="declared")
        BusinessKeyField.objects.create(business_key=bk, position=1, field=self.f_oid)
        BusinessKeyConfirmation.objects.create(
            business_key=bk,
            structure_id=self.rev.structure_id,
            table_id=self.t_orders.id,
            kind="identity",
            status="confirmed",
            basis="declared",
        )
        self.rel = Relation.objects.create(
            source=self.src,
            from_table=self.t_payments,
            to_table=self.t_orders,
            cardinality="many_to_one",
            origin="declared",
        )
        RelationKeyPair.objects.create(
            relation=self.rel, position=1, from_field=self.f_poid, to_field=self.f_oid
        )
        RelationConfirmation.objects.create(
            relation=self.rel,
            structure_id=self.rev.structure_id,
            status="confirmed",
            basis="manual",
            decided=self.admin,
        )

    def _policy_url(self) -> str:
        return f"/admin/sources/{encode_id('source', self.src.id)}/access-policy"

    def test_preconditions_validation_dry_run_commit_revoke_and_shrink(self):
        # 缺少 If-Match 返回 428
        base_body = {"user_ids": [], "tables": [], "dry_run": True}
        self.assertEqual(
            _send(self.admin_client, "put", self._policy_url(), base_body).status_code, 428
        )
        # 错误修订号返回 412
        self.assertEqual(
            _send(
                self.admin_client, "put", self._policy_url(), base_body, **{"If-Match": '"99"'}
            ).status_code,
            412,
        )
        # ai_field_ids 不是 open_field_ids 子集返回 422
        bad_subset = {
            "user_ids": [],
            "tables": [
                {
                    "table_id": encode_id("table", self.t_orders.id),
                    "is_open": True,
                    "allow_detail": True,
                    "allow_sampling": False,
                    "ai_visible": True,
                    "open_field_ids": [encode_id("field", self.f_oid.id)],
                    "ai_field_ids": [encode_id("field", self.f_amt.id)],
                }
            ],
            "dry_run": False,
            "ai_disclosure_acknowledged": True,
        }
        self.assertEqual(
            _send(
                self.admin_client, "put", self._policy_url(), bad_subset, **{"If-Match": '"1"'}
            ).status_code,
            422,
        )

        # 未确认 AI 扩大时正式提交返回 422
        expand_body = {
            "user_ids": [encode_id("user", self.lin.id)],
            "tables": [
                {
                    "table_id": encode_id("table", self.t_orders.id),
                    "is_open": True,
                    "allow_detail": True,
                    "allow_sampling": True,
                    "ai_visible": True,
                    "open_field_ids": [
                        encode_id("field", self.f_oid.id),
                        encode_id("field", self.f_amt.id),
                    ],
                    "ai_field_ids": [
                        encode_id("field", self.f_oid.id),
                        encode_id("field", self.f_amt.id),
                    ],
                },
                {
                    "table_id": encode_id("table", self.t_payments.id),
                    "is_open": True,
                    "allow_detail": False,
                    "allow_sampling": True,
                    "ai_visible": False,
                    "open_field_ids": [encode_id("field", self.f_pid.id)],  # 故意不开放 order_id
                    "ai_field_ids": [],
                },
            ],
            "dry_run": True,
            "ai_disclosure_acknowledged": False,
        }
        # 1. dry_run 预览：返回 will_send 与扣下的注释 held_back，不修改库
        preview = _send(
            self.admin_client, "put", self._policy_url(), expand_body, **{"If-Match": '"1"'}
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        pj = preview.json()
        self.assertEqual(len(pj["will_send"]), 1)
        self.assertEqual(len(pj["held_back"]), 1)
        self.assertEqual(pj["held_back"][0]["field"], "amount")
        self.assertNotIn("sales_salary", json.dumps(pj))
        self.assertEqual(pj["revoked_users"], [])
        self.src.refresh_from_db()
        self.assertEqual(self.src.row_version, 1)

        # 2. 正式提交但 ai_disclosure_acknowledged=False -> 422
        unack = {**expand_body, "dry_run": False}
        self.assertEqual(
            _send(
                self.admin_client, "put", self._policy_url(), unack, **{"If-Match": '"1"'}
            ).status_code,
            422,
        )

        # 3. 正式提交且带新停用账号 -> 409 STATE_CONFLICT
        with_disabled = {
            **expand_body,
            "user_ids": [encode_id("user", self.lin.id), encode_id("user", self.disabled.id)],
            "dry_run": False,
            "ai_disclosure_acknowledged": True,
        }
        res_dis = _send(
            self.admin_client, "put", self._policy_url(), with_disabled, **{"If-Match": '"1"'}
        )
        self.assertEqual((res_dis.status_code, res_dis.json()["code"]), (409, "STATE_CONFLICT"))

        # 4. 正常正式提交：返回 unready_tables (payments) 和 unusable_relations (缺 order_id)，ETag 变为 "2"
        commit_body = {**expand_body, "dry_run": False, "ai_disclosure_acknowledged": True}
        with _EventCapture(SourceAccessRevoked, SourceDataChanged) as cap:
            applied = _send(
                self.admin_client, "put", self._policy_url(), commit_body, **{"If-Match": '"1"'}
            )
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(applied["ETag"], '"2"')
        aj = applied.json()
        self.assertEqual(len(aj["unready_tables"]), 1)
        self.assertEqual(
            aj["unready_tables"][0]["table_id"], encode_id("table", self.t_payments.id)
        )
        self.assertEqual(len(aj["unusable_relations"]), 1)
        self.assertEqual(
            aj["unusable_relations"][0]["closed_field_ids"], [encode_id("field", self.f_poid.id)]
        )
        self.assertEqual(cap.received, [SourceDataChanged(self.src.id, "access_policy_updated")])
        self.src.refresh_from_db()
        self.assertEqual(
            (self.src.row_version, self.src.grant_epoch, self.src.ai_scope_epoch), (2, 2, 1)
        )

        # 5. 给 linxia 建一个有效分享链接，然后预览并收回授权 + 收紧 AI 范围
        board = Board.objects.create(owner=self.lin, source=self.src, title="销售看板")
        ver = BoardVersion.objects.create(
            board=board,
            version_no=1,
            source=self.src,
            structure_id=self.rev.structure_id,
            analysis={},
            page={},
            interaction={},
            content_hash="h1",
            created=self.lin,
        )
        ShareLink.objects.create(
            board_id=board.id,
            version_id=ver.id,
            created_id=self.lin.id,
            secret_hash=os.urandom(32),
            secret_ciphertext=b"c",
            secret_nonce=b"n",
            key_version="k1",
            theme_accent="violet",
            theme_mode="light",
        )
        revoke_body = {"user_ids": [], "tables": [], "dry_run": True}
        prev2 = _send(
            self.admin_client, "put", self._policy_url(), revoke_body, **{"If-Match": '"2"'}
        )
        self.assertEqual(
            prev2.json()["revoked_users"],
            [{"user_id": encode_id("user", self.lin.id), "shares_ending": 1}],
        )

        # 正式收回授权且收紧 AI 范围：触发 SourceAccessRevoked + SourceDataChanged，ai_scope_epoch 加一
        with _EventCapture(SourceAccessRevoked, SourceDataChanged) as cap:
            done = _send(
                self.admin_client,
                "put",
                self._policy_url(),
                {**revoke_body, "dry_run": False},
                **{"If-Match": '"2"'},
            )
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done["ETag"], '"3"')
        self.assertEqual(
            cap.received,
            [
                SourceAccessRevoked(self.src.id, (self.lin.id,)),
                SourceDataChanged(self.src.id, "access_policy_updated"),
            ],
        )
        self.src.refresh_from_db()
        self.assertEqual(self.src.ai_scope_epoch, 2)
        grant_row = SourceGrant.objects.get(source=self.src, user=self.lin)
        self.assertIsNotNone(grant_row.revoked_at)
        self.assertEqual(grant_row.end_reason, "revoked")

    def test_concurrent_access_policy_returns_one_412(self):
        actor = _current(self.admin)

        def submit(_i):
            try:
                policy.replace_access_policy(
                    actor,
                    self.src.id,
                    user_ids=[self.lin.id],
                    tables=[],
                    expected_version=1,
                    dry_run=False,
                )
                return "ok"
            except Problem as exc:
                return exc.code

        results = in_threads(2, submit)
        self.assertEqual(sorted(results), ["REVISION_CONFLICT", "ok"])

    def test_personal_access_policy_and_isolation(self):
        my_src = _make_source(self.lin, "我的表格", kind="excel", scope="personal", status="draft")
        url = f"/my/sources/{encode_id('source', my_src.id)}/access-policy"
        # 尚无结构时返回 409
        r_no_struct = _send(
            self.lin_client,
            "put",
            url,
            {"tables": [], "dry_run": False},
            **{"If-Match": '"1"'},
        )
        self.assertEqual(r_no_struct.status_code, 409)

        structure.register(
            my_src.id,
            RawStructure(
                tables=(
                    RawTable(
                        schema="",
                        name="Sheet1",
                        fields=(
                            RawField("编号", "text", "text", nullable=False),
                            RawField("实付", "decimal", "decimal(12,2)", comment="不含工资"),
                            RawField("工资", "decimal", "decimal(12,2)"),
                        ),
                    ),
                )
            ),
        )
        t_sheet = CatalogTable.objects.get(source=my_src)
        f_no = CatalogField.objects.get(table=t_sheet, physical_name="编号")
        f_pay = CatalogField.objects.get(table=t_sheet, physical_name="实付")

        # 管理员不能改他人个人文件的 AI 范围，返回 404
        self.assertEqual(
            _send(
                self.admin_client,
                "put",
                url,
                {"tables": [], "dry_run": True},
                **{"If-Match": '"1"'},
            ).status_code,
            404,
        )

        # 本人预览：revoked_users 恒为空，且扣下提及“工资”的注释
        body = {
            "tables": [
                {
                    "table_id": encode_id("table", t_sheet.id),
                    "ai_visible": True,
                    "ai_field_ids": [encode_id("field", f_no.id), encode_id("field", f_pay.id)],
                }
            ],
            "dry_run": True,
            "ai_disclosure_acknowledged": False,
        }
        prev = _send(self.lin_client, "put", url, body, **{"If-Match": '"1"'})
        self.assertEqual(prev.status_code, 200, prev.content)
        self.assertEqual(prev.json()["revoked_users"], [])
        self.assertEqual(prev.json()["held_back"][0]["field"], "实付")

        # 确认提交后表/字段/明细/采样仍对本人保持开放
        ok = _send(
            self.lin_client,
            "put",
            url,
            {**body, "dry_run": False, "ai_disclosure_acknowledged": True},
            **{"If-Match": '"1"'},
        )
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok["ETag"], '"2"')
        t_sheet.refresh_from_db()
        self.assertTrue(
            t_sheet.is_open
            and t_sheet.allow_detail
            and t_sheet.allow_sampling
            and t_sheet.ai_visible
        )


class IdentifyAndDecisionsTests(RealDbTestCase):
    """识别疑点规则、手动补录、受限验证、确认/暂不确认/拒绝/一键确认与个人文件边界。"""

    def setUp(self):
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.lin = _make_user("linxia", "member", display_name="林夏")
        self.zhou = _make_user("zhouning", "member", display_name="周宁")
        self.admin_client = Client()
        self.lin_client = Client()
        self.zhou_client = Client()
        _login(self.admin_client, "boss")
        _login(self.lin_client, "linxia")
        _login(self.zhou_client, "zhouning")

        self.src = _make_source(self.admin, "业务主库", kind="mysql", status="draft")
        raw = RawStructure(
            tables=(
                RawTable(
                    schema="",
                    name="orders",
                    display_name="订单",
                    primary_key=("id",),
                    fields=(
                        RawField("id", "integer", "bigint", nullable=False),
                        RawField("store_id", "integer", "bigint", nullable=False),
                    ),
                ),
                RawTable(
                    schema="",
                    name="payments",
                    display_name="支付",
                    primary_key=("id",),
                    foreign_keys=(RawForeignKey(("order_id",), "", "orders", ("id",)),),
                    fields=(
                        RawField("id", "integer", "bigint", nullable=False),
                        RawField("order_id", "integer", "bigint", nullable=False),
                    ),
                ),
                RawTable(
                    schema="",
                    name="stores",
                    display_name="门店",
                    fields=(
                        RawField("store_id", "integer", "bigint", nullable=False),
                        RawField("store_code", "text", "varchar(32)", nullable=False),
                    ),
                ),
            )
        )
        self.rev = structure.register(self.src.id, raw)
        self.t_orders = CatalogTable.objects.get(source=self.src, physical_name="orders")
        self.t_payments = CatalogTable.objects.get(source=self.src, physical_name="payments")
        self.t_stores = CatalogTable.objects.get(source=self.src, physical_name="stores")
        self.f_oid = CatalogField.objects.get(table=self.t_orders, physical_name="id")
        self.f_ostore = CatalogField.objects.get(table=self.t_orders, physical_name="store_id")
        self.f_pid = CatalogField.objects.get(table=self.t_payments, physical_name="id")
        self.f_poid = CatalogField.objects.get(table=self.t_payments, physical_name="order_id")
        self.f_sid = CatalogField.objects.get(table=self.t_stores, physical_name="store_id")
        self.f_scode = CatalogField.objects.get(table=self.t_stores, physical_name="store_code")

    def test_identify_rules_confirm_verified_and_reject_not_reproposed(self):
        # orders/payments 声明了主键与外键；stores 没有声明主键（有两个推测候选）且未开采样
        def fake_key_stats(tid, groups):
            out = {}
            for g in groups:
                if tid == self.t_orders.id and g == (self.f_ostore.id,):
                    out[g] = KeyStats(rows=100, distinct=10, null_rows=0)
                elif tid == self.t_payments.id and g == (self.f_poid.id,):
                    out[g] = KeyStats(rows=150, distinct=100, null_rows=0)
                else:
                    out[g] = KeyStats(rows=100, distinct=100, null_rows=0)
            return out

        def fake_match_stats(pairs):
            return MatchStats(from_rows=100, matched_rows=100, null_keys=0, target_unique=True)

        res = identify.identify_tables(
            self.src.id,
            [self.t_orders.id, self.t_payments.id, self.t_stores.id],
            key_stats_fn=fake_key_stats,
            match_stats_fn=fake_match_stats,
            actor_id=self.admin.id,
        )
        # 声明并核实无误的 orders.id、payments.id（identity）与 payments.order_id→orders.id（reference）自动确认
        self.assertEqual(len(res.confirmed_key_ids), 3)
        orders_bks = _send(
            self.admin_client,
            "get",
            f"/admin/tables/{encode_id('table', self.t_orders.id)}/business-keys",
        ).json()["items"]
        self.assertEqual(
            (orders_bks[0]["status"], orders_bks[0]["basis"]), ("confirmed", "declared")
        )

        # stores 两个推测键均为 pending 且带 INFERRED + MULTIPLE_CANDIDATES
        stores_bks = _send(
            self.admin_client,
            "get",
            f"/admin/tables/{encode_id('table', self.t_stores.id)}/business-keys",
        ).json()["items"]
        self.assertEqual(len(stores_bks), 2)
        for item in stores_bks:
            self.assertEqual(item["status"], "pending")
            self.assertIn("INFERRED", item["doubts"])
            self.assertIn("MULTIPLE_CANDIDATES", item["doubts"])

        # 关系均从 pending 开始：声明外键（payments -> orders）无疑点；推测关系（orders -> stores）无采样标 NOT_SAMPLED
        rels = _send(
            self.admin_client,
            "get",
            f"/admin/sources/{encode_id('source', self.src.id)}/relations",
        ).json()["items"]
        self.assertEqual(len(rels), 2)
        declared_rel = next(r for r in rels if r["origin"] == "declared")
        inferred_rel = next(r for r in rels if r["origin"] == "inferred")
        self.assertEqual((declared_rel["status"], declared_rel["doubts"]), ("pending", []))
        self.assertEqual(inferred_rel["status"], "pending")
        self.assertIn("NOT_SAMPLED", inferred_rel["doubts"])

        # 暂不确认推测关系，然后一键确认无疑点：只确认声明外键，不动 deferred
        with _EventCapture(CatalogDecided) as cap:
            deferred = _send(
                self.admin_client,
                "post",
                f"/admin/relations/{inferred_rel['id']}/defer",
                {"note": "稍后核对"},
            )
        self.assertEqual(deferred.status_code, 200)
        self.assertEqual(
            (deferred.json()["status"], deferred.json()["note"]), ("deferred", "稍后核对")
        )
        self.assertEqual(cap.received[0].decision, "deferred")

        with _EventCapture(CatalogDecided) as cap:
            batch = _send(
                self.admin_client,
                "post",
                f"/admin/sources/{encode_id('source', self.src.id)}/relations/confirm-verified",
            )
        self.assertEqual(batch.status_code, 200)
        self.assertEqual(batch.json(), {"confirmed_ids": [declared_rel["id"]], "remaining": 0})
        self.assertEqual(len(cap.received), 1)
        self.assertEqual(cap.received[0].decision, "confirmed")

        # 已确认的关系再次确认返回 409；暂不确认的关系可以继续拒绝
        self.assertEqual(
            _send(
                self.admin_client, "post", f"/admin/relations/{declared_rel['id']}/confirm"
            ).status_code,
            409,
        )
        rej = _send(
            self.admin_client,
            "post",
            f"/admin/relations/{inferred_rel['id']}/reject",
            {"note": "不是同一门店"},
        )
        self.assertEqual(rej.status_code, 200)
        self.assertEqual(rej.json()["status"], "rejected")
        # 已拒绝的关系再次操作返回 409
        self.assertEqual(
            _send(
                self.admin_client, "post", f"/admin/relations/{inferred_rel['id']}/confirm"
            ).status_code,
            409,
        )

        # 重跑识别：被拒绝的关系不再被重新提出
        res_again = identify.identify_tables(
            self.src.id,
            [self.t_orders.id, self.t_payments.id, self.t_stores.id],
            key_stats_fn=fake_key_stats,
            match_stats_fn=fake_match_stats,
        )
        self.assertEqual(Relation.objects.filter(source=self.src).count(), 2)
        self.assertNotIn(
            inferred_rel["id"], [encode_id("relation", x) for x in res_again.relation_ids]
        )

    def test_identify_route_enqueue_and_conflict(self):
        fake_task = Task.objects.create(
            kind="introspect",
            source=self.src,
            created=self.admin,
            status="queued",
            input={"action": "identify"},
        )
        url = f"/admin/sources/{encode_id('source', self.src.id)}/identify"
        # 已有活动识别任务时返回 409
        r_dup = _send(
            self.admin_client, "post", url, {"table_ids": [encode_id("table", self.t_orders.id)]}
        )
        self.assertEqual(r_dup.status_code, 409)

        # 结束旧任务后重新入队返回 202
        Task.objects.filter(id=fake_task.id).update(status="finished")
        new_task = Task(id=uuid4(), kind="introspect", source=self.src, created=self.admin)
        with mock.patch.object(tasks_service, "enqueue", return_value=new_task) as enq:
            r_ok = _send(
                self.admin_client,
                "post",
                url,
                {"table_ids": [encode_id("table", self.t_orders.id)]},
            )
        self.assertEqual(r_ok.status_code, 202, r_ok.content)
        self.assertEqual(r_ok.json(), {"task_id": encode_id("task", new_task.id)})
        enq.assert_called_once()

    def test_async_create_key_create_relation_and_probe(self):
        # 1. 手动补录业务标识 + 确认 + 重复返回 409
        bk_url = f"/admin/tables/{encode_id('table', self.t_stores.id)}/business-keys"
        body = {"kind": "identity", "columns": [{"field_id": encode_id("field", self.f_sid.id)}]}
        with mock.patch.object(
            query_service,
            "key_stats",
            return_value=[KeyStats(rows=50, distinct=50, null_rows=0)],
        ):
            created = _send(self.admin_client, "post", bk_url, body)
        self.assertEqual(created.status_code, 201, created.content)
        bk_id = created.json()["id"]
        self.assertEqual(created.json()["status"], "pending")
        self.assertTrue(created.json()["evidence"]["unique"])

        # 重复列补录返回 409
        with mock.patch.object(
            query_service,
            "key_stats",
            return_value=[KeyStats(rows=50, distinct=50, null_rows=0)],
        ):
            self.assertEqual(_send(self.admin_client, "post", bk_url, body).status_code, 409)

        # 确认业务标识触发 CatalogDecided
        with _EventCapture(CatalogDecided) as cap:
            confirmed = _send(self.admin_client, "post", f"/admin/business-keys/{bk_id}/confirm")
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["status"], "confirmed")
        self.assertEqual(confirmed.json()["decided_by"], "周岩")
        self.assertEqual(cap.received[0].object_kind, "business_key")

        # 2. 手动新建关系：两侧均不唯一拒绝 422
        rel_url = f"/admin/sources/{encode_id('source', self.src.id)}/relations"
        rel_body = {
            "from_table": encode_id("table", self.t_orders.id),
            "to_table": encode_id("table", self.t_stores.id),
            "keys": [
                {
                    "from_field": encode_id("field", self.f_ostore.id),
                    "to_field": encode_id("field", self.f_sid.id),
                }
            ],
        }
        with mock.patch.object(
            query_service,
            "key_stats",
            side_effect=[
                [KeyStats(rows=100, distinct=20, null_rows=0)],
                [KeyStats(rows=50, distinct=20, null_rows=0)],
            ],
        ):
            m2m = _send(self.admin_client, "post", rel_url, rel_body)
        self.assertEqual(m2m.status_code, 422)

        # 正常新建关系（many_to_one）
        with mock.patch.object(
            query_service,
            "key_stats",
            side_effect=[
                [KeyStats(rows=100, distinct=20, null_rows=0)],
                [KeyStats(rows=50, distinct=50, null_rows=0)],
            ],
        ):
            made_rel = _send(self.admin_client, "post", rel_url, rel_body)
        self.assertEqual(made_rel.status_code, 201, made_rel.content)
        rel_id = made_rel.json()["id"]
        self.assertEqual(made_rel.json()["cardinality"], "many_to_one")

        # 3. probe_relation：未开采样返回 403 SAMPLING_NOT_ALLOWED
        probe_url = f"/admin/relations/{rel_id}/probe"
        blocked = _send(self.admin_client, "post", probe_url)
        self.assertEqual(
            (blocked.status_code, blocked.json()["code"]), (403, "SAMPLING_NOT_ALLOWED")
        )

        # 开启两端采样后验证：返回 samples（含 alias "from"），且绝不持久化到 Relation.evidence 或 AuditLog
        CatalogTable.objects.filter(id__in=[self.t_orders.id, self.t_stores.id]).update(
            allow_sampling=True
        )
        with mock.patch.object(
            query_service,
            "match_stats",
            return_value=MatchStats(
                from_rows=100,
                matched_rows=98,
                null_keys=0,
                target_unique=True,
                samples=(("S001", "S001"), ("S002", "S002")),
            ),
        ):
            probed = _send(self.admin_client, "post", probe_url)
        self.assertEqual(probed.status_code, 200, probed.content)
        self.assertEqual(
            probed.json()["samples"],
            [{"from": "S001", "to": "S001"}, {"from": "S002", "to": "S002"}],
        )
        # 确认示例键未落库
        rel_obj = Relation.objects.get(source=self.src)
        self.assertNotIn("S001", json.dumps(rel_obj.evidence))
        self.assertNotIn(
            "S001", json.dumps(list(AuditLog.objects.values_list("detail", flat=True)))
        )

    def test_personal_file_business_keys_relations_and_cross_user_isolation(self):
        my_src = _make_source(
            self.lin, "个人工作簿", kind="excel", scope="personal", status="draft"
        )
        structure.register(
            my_src.id,
            RawStructure(
                tables=(
                    RawTable(
                        "", "订单", fields=(RawField("订单号", "text", "text", nullable=False),)
                    ),
                    RawTable(
                        "",
                        "明细",
                        fields=(
                            RawField("明细号", "text", "text", nullable=False),
                            RawField("订单号", "text", "text", nullable=False),
                        ),
                    ),
                )
            ),
        )
        t_ord = CatalogTable.objects.get(source=my_src, physical_name="订单")
        t_det = CatalogTable.objects.get(source=my_src, physical_name="明细")
        f_ord_no = CatalogField.objects.get(table=t_ord, physical_name="订单号")
        f_det_ord = CatalogField.objects.get(table=t_det, physical_name="订单号")

        # 1. 本人可以补录并确认业务标识和关系
        with mock.patch.object(
            query_service,
            "key_stats",
            return_value=[KeyStats(rows=20, distinct=20, null_rows=0)],
        ):
            bk_res = _send(
                self.lin_client,
                "post",
                f"/my/tables/{encode_id('table', t_ord.id)}/business-keys",
                {"kind": "identity", "columns": [{"field_id": encode_id("field", f_ord_no.id)}]},
            )
        self.assertEqual(bk_res.status_code, 201, bk_res.content)
        bk_id = bk_res.json()["id"]

        # 他人（zhouning）与管理员（boss）都看不到也不能操作 linxia 的个人文件（一律 404）
        for intruder in (self.zhou_client, self.admin_client):
            self.assertEqual(
                _send(
                    intruder, "get", f"/my/tables/{encode_id('table', t_ord.id)}/business-keys"
                ).status_code,
                404,
            )
            self.assertEqual(
                _send(intruder, "post", f"/my/business-keys/{bk_id}/confirm").status_code, 404
            )
        # 管理员把个人文件 ID 传给 /admin 接口同样返回 404
        self.assertEqual(
            _send(
                self.admin_client,
                "get",
                f"/admin/sources/{encode_id('source', my_src.id)}/tables",
            ).status_code,
            404,
        )
        self.assertEqual(
            _send(
                self.admin_client,
                "post",
                f"/admin/business-keys/{bk_id}/confirm",
            ).status_code,
            404,
        )

        # 本人确认业务标识与关系成功
        self.assertEqual(
            _send(self.lin_client, "post", f"/my/business-keys/{bk_id}/confirm").status_code, 200
        )
        with (
            mock.patch.object(
                query_service,
                "key_stats",
                side_effect=[
                    [KeyStats(rows=40, distinct=20, null_rows=0)],
                    [KeyStats(rows=20, distinct=20, null_rows=0)],
                ],
            ),
            mock.patch.object(
                query_service,
                "match_stats",
                return_value=MatchStats(
                    from_rows=40, matched_rows=40, null_keys=0, target_unique=True
                ),
            ),
        ):
            rel_res = _send(
                self.lin_client,
                "post",
                f"/my/sources/{encode_id('source', my_src.id)}/relations",
                {
                    "from_table": encode_id("table", t_det.id),
                    "to_table": encode_id("table", t_ord.id),
                    "keys": [
                        {
                            "from_field": encode_id("field", f_det_ord.id),
                            "to_field": encode_id("field", f_ord_no.id),
                        }
                    ],
                },
            )
        self.assertEqual(rel_res.status_code, 201, rel_res.content)
        rel_id = rel_res.json()["id"]
        self.assertEqual(
            _send(self.lin_client, "post", f"/my/relations/{rel_id}/confirm").status_code, 200
        )
        # 管理员不能用 /admin 接口确认或查看个人文件关系
        self.assertEqual(
            _send(
                self.admin_client,
                "get",
                f"/admin/sources/{encode_id('source', my_src.id)}/relations",
            ).status_code,
            404,
        )
        self.assertEqual(
            _send(self.zhou_client, "post", f"/my/relations/{rel_id}/reject").status_code, 404
        )
        # 检查所有个人表关系可见
        my_rels = _send(
            self.lin_client, "get", f"/my/sources/{encode_id('source', my_src.id)}/relations"
        )
        self.assertEqual(my_rels.status_code, 200)
        self.assertEqual(my_rels.json()["items"][0]["status"], "confirmed")
        # decisions 层也不允许对个人文件执行 defer
        with self.assertRaises(Problem) as caught:
            decisions.decide_relation(
                _current(self.lin),
                Relation.objects.get(source=my_src).id,
                scope="personal",
                decision="deferred",
            )
        self.assertEqual(caught.exception.code, "FORBIDDEN")

    def test_reference_key_relation_auto_flip_one_to_one_and_replaces(self):
        # 1. reference 类型业务标识校验与登记
        bk_url = f"/admin/tables/{encode_id('table', self.t_payments.id)}/business-keys"
        # identity 不能带 target_table_id -> 422
        bad_id = _send(
            self.admin_client,
            "post",
            bk_url,
            {
                "kind": "identity",
                "target_table_id": encode_id("table", self.t_orders.id),
                "columns": [{"field_id": encode_id("field", self.f_poid.id)}],
            },
        )
        self.assertEqual(bad_id.status_code, 422)
        # reference 必须带 target_table_id 与 target_field_id -> 422
        bad_ref = _send(
            self.admin_client,
            "post",
            bk_url,
            {
                "kind": "reference",
                "target_table_id": encode_id("table", self.t_orders.id),
                "columns": [{"field_id": encode_id("field", self.f_poid.id)}],
            },
        )
        self.assertEqual(bad_ref.status_code, 422)
        # 合法 reference 补录
        with mock.patch.object(
            query_service,
            "match_stats",
            return_value=MatchStats(
                from_rows=100, matched_rows=100, null_keys=0, target_unique=True
            ),
        ):
            ok_ref = _send(
                self.admin_client,
                "post",
                bk_url,
                {
                    "kind": "reference",
                    "target_table_id": encode_id("table", self.t_orders.id),
                    "columns": [
                        {
                            "field_id": encode_id("field", self.f_poid.id),
                            "target_field_id": encode_id("field", self.f_oid.id),
                        }
                    ],
                },
            )
        self.assertEqual(ok_ref.status_code, 201, ok_ref.content)
        self.assertEqual(ok_ref.json()["kind"], "reference")

        # 2. 新建关系：仅 from 侧唯一时自动翻转方向，且支持 replaces_id 与 one_to_one
        rel_url = f"/admin/sources/{encode_id('source', self.src.id)}/relations"
        with mock.patch.object(
            query_service,
            "key_stats",
            side_effect=[
                [KeyStats(rows=50, distinct=50, null_rows=0)],  # stores.store_id 唯一
                [KeyStats(rows=100, distinct=20, null_rows=0)],  # orders.store_id 不唯一
            ],
        ):
            flipped = _send(
                self.admin_client,
                "post",
                rel_url,
                {
                    "from_table": encode_id("table", self.t_stores.id),
                    "to_table": encode_id("table", self.t_orders.id),
                    "keys": [
                        {
                            "from_field": encode_id("field", self.f_sid.id),
                            "to_field": encode_id("field", self.f_ostore.id),
                        }
                    ],
                },
            )
        self.assertEqual(flipped.status_code, 201, flipped.content)
        fj = flipped.json()
        # 翻转后：多侧 orders -> 一侧 stores
        self.assertEqual(fj["from_table"], encode_id("table", self.t_orders.id))
        self.assertEqual(fj["to_table"], encode_id("table", self.t_stores.id))
        self.assertEqual(fj["cardinality"], "many_to_one")

        # 两侧都唯一 -> one_to_one，并指向 replaces_id
        with mock.patch.object(
            query_service,
            "key_stats",
            side_effect=[
                [KeyStats(rows=50, distinct=50, null_rows=0)],
                [KeyStats(rows=50, distinct=50, null_rows=0)],
            ],
        ):
            replaced = _send(
                self.admin_client,
                "post",
                rel_url,
                {
                    "from_table": encode_id("table", self.t_payments.id),
                    "to_table": encode_id("table", self.t_orders.id),
                    "keys": [
                        {
                            "from_field": encode_id("field", self.f_pid.id),
                            "to_field": encode_id("field", self.f_oid.id),
                        }
                    ],
                    "replaces_id": fj["id"],
                },
            )
        self.assertEqual(replaced.status_code, 201, replaced.content)
        self.assertEqual(replaced.json()["cardinality"], "one_to_one")
        self.assertEqual(replaced.json()["replaces_id"], fj["id"])

        # 保留已授权的停用账号在 access-policy 名单中允许提交成功
        SourceGrant.objects.create(source=self.src, user=self.zhou, granted=self.admin)
        UserAccount.objects.filter(id=self.zhou.id).update(is_active=False)
        keep_dis = _send(
            self.admin_client,
            "put",
            f"/admin/sources/{encode_id('source', self.src.id)}/access-policy",
            {"user_ids": [encode_id("user", self.zhou.id)], "tables": [], "dry_run": False},
            **{"If-Match": '"1"'},
        )
        self.assertEqual(keep_dis.status_code, 200, keep_dis.content)
