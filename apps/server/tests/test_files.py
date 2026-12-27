"""文件上传解析、DuckDB 适配、文件换版、个人文件与删除保护测试（T-16 / T-25 / T-27 / T-28）。

覆盖范围：
1. 受限子进程解析引擎：``.xlsx``、真实 BIFF8 ``.xls``（由 ``xlwt`` 构造并经 ``python-calamine`` 实测）、
   ``.csv``，包括公式缓存值、``header_rows``、长编号精度丢失 ``PRECISION_LOST``、
   多数数字少数文本 ``NUMBER_AS_TEXT``、500 MiB 解压炸弹拦截与伪装二进制拦截；
2. CSV 全规则：UTF-8 / BOM / GB18030（首次预览确认）/ UTF-16、四分隔符与引号内逗号换行、
   全部 8 种失败码（``FILE_UNREADABLE``、``ENCODING_UNKNOWN``、``DELIMITER_UNKNOWN``、
   ``HEADER_INVALID`` 无表头/空列名/重名、``ROW_WIDTH``、``QUOTE_UNCLOSED``、
   ``DATE_AMBIGUOUS``、``TYPE_CONFLICT``）、0 开头与超 18 位文本编号、千分位逗号、
   ``-`` / ``暂无`` / ``=`` 语义；
3. DuckDB 方言适配器：精确文本（大小写与尾部空格）、MD5 前 14 位键校验和与 Python 逐位一致、
   精确十进制与除零返回空值并截断 12 位、5 周期归并与 UTC 时区换算、LIKE 转义、空值排后，
   以及「下单 100 / 实付 60 / 退款 10 → 50.00」在 ``.xlsx`` / ``.xls`` / ``.csv`` 三格式上的
   完整 ``run_plan_sync`` + 独立核对验收；
4. 文件换版与自动切换：兼容自动切 F2（含列顺序、CSV 编码/分隔符/文件名变化、整数变小数、新增列）、
   列改名/删列/业务键重复/类型冲突停在 F1、管理员确认改名后自动切换、确认删列后停在旧版、退回 F1；
5. 个人文件权限隔离（他用户与管理员均 404、``/admin/personal-files`` 绝不泄露 AI 开关/结构/内容）、
   引用保护 ``FILE_IN_USE``、管理员代已停用账号解除引用留审计且不删文件、解除后删除保留版本记录。
"""

from __future__ import annotations

import hashlib
import io
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock
from uuid import UUID

import duckdb
import openpyxl
import sqlalchemy as sa
import xlwt
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from tao.accounts.models import UserAccount
from tao.aiconfig.models import ModelCall
from tao.audit.models import AuditLog, QueryExecution
from tao.boards import service as boards_service
from tao.boards.models import Board, BoardDraft, BoardVersion, VersionDataBinding
from tao.catalog import resolve as catalog_resolve
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
    SourceGrant,
)
from tao.common import limits
from tao.common.access import AccessContext
from tao.common.files import store
from tao.common.ids import decode_id, encode_id, new_uuid
from tao.common.passwords import hash_password
from tao.definitions.analysis import Analysis
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc
from tao.query import adapters as query_adapters
from tao.query import service as query_service
from tao.query.adapters.duckdb import DuckDBAdapter
from tao.query.calibers import confirm, explain
from tao.query.types import RunRequest, Target
from tao.sources.files import runner
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
)
from tao.tasks.models import Task
from tao.worker.jobs import file_parse as file_parse_job
from tests.support import RealDbTestCase

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)


@dataclass
class _FakeTaskRun:
    """单元测试直接驱动 ``file_parse.handle`` 的轻量执行句柄。"""

    task_id: UUID
    kind: str
    lease_no: int
    attempt: int
    input: dict[str, Any]
    conversation_id: UUID | None
    source_id: UUID | None

    def check(self) -> None:
        return None

    def stage(self, name: str) -> None:
        return None


def _make_user(login_name: str, role: str = "member", **fields) -> UserAccount:
    fields.setdefault("display_name", login_name)
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=DIGEST, role=role, **fields
    )


def _send(client: Client, method: str, path: str, body=None, **headers):
    return getattr(client, method)(
        API + path,
        **({"data": body} if body is not None else {}),
        content_type="application/json",
        headers={"X-Real-IP": "10.0.0.1", **headers},
    )


def _upload(
    client: Client,
    path: str,
    filename: str,
    content: bytes,
    *,
    idem_key: str,
    extra_form: dict[str, str] | None = None,
):
    data: dict[str, Any] = {
        "file": SimpleUploadedFile(filename, content, content_type="application/octet-stream")
    }
    if extra_form:
        data.update(extra_form)
    return client.post(
        API + path,
        data=data,
        headers={"X-Real-IP": "10.0.0.1", "Idempotency-Key": idem_key},
    )


def _login(login_name: str) -> Client:
    client = Client()
    resp = _send(client, "post", "/session", {"login_name": login_name, "password": PASSWORD})
    assert resp.status_code == 200, resp.content
    return client


def _run_parse_task(task_id_ref: str) -> dict[str, Any]:
    """同步执行已入队的 ``file_parse`` 任务并标记终态。"""
    tid = decode_id("task", task_id_ref)
    task = Task.objects.get(id=tid)
    run = _FakeTaskRun(
        task_id=task.id,
        kind=task.kind,
        lease_no=1,
        attempt=1,
        input=dict(task.input or {}),
        conversation_id=task.conversation_id,
        source_id=task.source_id,
    )
    res = file_parse_job.handle(run)
    Task.objects.filter(id=task.id).update(status="finished", result=res)
    return res


def _make_xlsx_bytes(sheets: dict[str, list[list[Any]]]) -> bytes:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        if first:
            ws = wb.active
            assert ws is not None
            ws.title = name
            first = False
        else:
            ws = wb.create_sheet(title=name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_xls_bytes(sheets: dict[str, list[list[Any]]]) -> bytes:
    """使用 xlwt 构造真实 BIFF8 ``.xls`` 二进制文件。"""
    wb = xlwt.Workbook(encoding="utf-8")
    date_style = xlwt.XFStyle()
    date_style.num_format_str = "YYYY-MM-DD"
    for name, rows in sheets.items():
        ws = wb.add_sheet(name)
        for r_idx, row in enumerate(rows):
            for c_idx, val in enumerate(row):
                if val is None or val == "":
                    continue
                if isinstance(val, datetime):
                    ws.write(r_idx, c_idx, val.strftime("%Y-%m-%d %H:%M:%S"))
                elif isinstance(val, date):
                    ws.write(r_idx, c_idx, val, date_style)
                else:
                    ws.write(r_idx, c_idx, val)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_zip_bomb_xlsx() -> bytes:
    """构造一个物理体积很小但解压声明总大小超过 500 MiB 的伪造 ``.xlsx`` 压缩包。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        # 501 MiB 全零数据经 DEFLATE 压缩后仅约 500 KiB，快速触发 500 MiB 解压上限拦截
        zf.writestr("xl/worksheets/sheet1.xml", b"0" * (501 * 1024 * 1024))
    return buf.getvalue()


def _confirm_file_keys_and_relation(
    source_id: UUID,
    actor_id: UUID,
    *,
    is_multi_sheet: bool,
) -> dict[str, Any]:
    """为「订单 + 退款」或单表 CSV 确认业务标识、引用键和关系，返回目录编号映射。"""
    source = DataSource.objects.get(id=source_id)
    assert source.current_structure_id is not None
    sid = source.current_structure_id
    CatalogTable.objects.filter(source_id=source_id).update(
        is_open=True, allow_detail=True, allow_sampling=True
    )
    CatalogField.objects.filter(table__source_id=source_id).update(is_open=True)
    tables = {t.physical_name: t for t in CatalogTable.objects.filter(source_id=source_id)}
    fields = {
        (f.table.physical_name, f.physical_name): f
        for f in CatalogField.objects.select_related("table").filter(table__source_id=source_id)
    }

    if is_multi_sheet:
        for tname, key_col in (("订单", "订单号"), ("退款", "退款单号")):
            tbl = tables[tname]
            bk = BusinessKey.objects.create(table_id=tbl.id, kind="identity", origin="manual")
            BusinessKeyField.objects.create(
                business_key_id=bk.id, field_id=fields[(tname, key_col)].id, position=1
            )
            BusinessKeyConfirmation.objects.create(
                business_key_id=bk.id,
                table_id=tbl.id,
                kind="identity",
                structure_id=sid,
                status="confirmed",
                decided_id=actor_id,
            )
        ref_bk = BusinessKey.objects.create(
            table_id=tables["退款"].id,
            kind="reference",
            target_table_id=tables["订单"].id,
            origin="manual",
        )
        BusinessKeyField.objects.create(
            business_key_id=ref_bk.id,
            field_id=fields[("退款", "原订单号")].id,
            target_field_id=fields[("订单", "订单号")].id,
            position=1,
        )
        BusinessKeyConfirmation.objects.create(
            business_key_id=ref_bk.id,
            table_id=tables["退款"].id,
            kind="reference",
            target_table_id=tables["订单"].id,
            structure_id=sid,
            status="confirmed",
            decided_id=actor_id,
            evidence={"rows": 1, "unique": True, "empty_rows": 0, "matched_rows": 1},
        )
        rel = Relation.objects.create(
            source_id=source_id,
            from_table_id=tables["退款"].id,
            to_table_id=tables["订单"].id,
            cardinality="many_to_one",
            origin="manual",
        )
        RelationKeyPair.objects.create(
            relation_id=rel.id,
            from_field_id=fields[("退款", "原订单号")].id,
            to_field_id=fields[("订单", "订单号")].id,
            position=1,
        )
        RelationConfirmation.objects.create(
            relation_id=rel.id,
            structure_id=sid,
            status="confirmed",
            decided_id=actor_id,
            evidence={
                "types_match": True,
                "target_unique": True,
                "from_rows": 1,
                "matched_rows": 1,
                "null_keys": 0,
            },
        )
        return {"tables": tables, "fields": fields, "relation": rel, "structure_id": sid}

    # 单表 CSV：data.订单号
    tbl = tables["data"]
    bk = BusinessKey.objects.create(table_id=tbl.id, kind="identity", origin="manual")
    BusinessKeyField.objects.create(
        business_key_id=bk.id, field_id=fields[("data", "订单号")].id, position=1
    )
    BusinessKeyConfirmation.objects.create(
        business_key_id=bk.id,
        table_id=tbl.id,
        kind="identity",
        structure_id=sid,
        status="confirmed",
        decided_id=actor_id,
    )
    return {"tables": tables, "fields": fields, "relation": None, "structure_id": sid}


def _build_50_yuan_analysis(
    source_id: UUID,
    meta: dict[str, Any],
    *,
    is_multi_sheet: bool,
) -> tuple[Analysis, PageDoc, Interaction]:
    """构造「下单 100 / 实付 60 / 退款 10 → 50.00」的已确认分析、页面与交互定义。"""
    src_ref = encode_id("source", source_id)
    st_ref = encode_id("structure", meta["structure_id"])
    tables = meta["tables"]
    fields = meta["fields"]

    if is_multi_sheet:
        tb_o = encode_id("table", tables["订单"].id)
        tb_r = encode_id("table", tables["退款"].id)
        fd_oid = encode_id("field", fields[("订单", "订单号")].id)
        fd_reg = encode_id("field", fields[("订单", "区域")].id)
        fd_at = encode_id("field", fields[("订单", "下单时间")].id)
        fd_st = encode_id("field", fields[("订单", "状态")].id)
        fd_paid = encode_id("field", fields[("订单", "实付金额")].id)
        fd_ref = encode_id("field", fields[("退款", "退款金额")].id)
        rl_ref = encode_id("relation", meta["relation"].id)
        rollups = [
            {
                "id": "ru_refund",
                "table": tb_r,
                "path": [rl_ref],
                "filters": [],
                "measures": [{"id": "ms_refund", "agg": "sum", "field": fd_ref}],
            }
        ]
        caliber_inputs = [
            {"id": "in_paid", "meaning": "实付金额"},
            {"id": "in_refund", "meaning": "退款金额", "when_missing": "0"},
        ]
        plan_inputs = {
            "in_paid": {"at": "base", "field": fd_paid},
            "in_refund": {"ref": "ms_refund"},
        }
    else:
        tb_o = encode_id("table", tables["data"].id)
        fd_oid = encode_id("field", fields[("data", "订单号")].id)
        fd_reg = encode_id("field", fields[("data", "区域")].id)
        fd_at = encode_id("field", fields[("data", "下单时间")].id)
        fd_st = encode_id("field", fields[("data", "状态")].id)
        fd_paid = encode_id("field", fields[("data", "实付金额")].id)
        fd_ref = encode_id("field", fields[("data", "退款金额")].id)
        rollups = []
        caliber_inputs = [
            {"id": "in_paid", "meaning": "实付金额"},
            {"id": "in_refund", "meaning": "退款金额"},
        ]
        plan_inputs = {
            "in_paid": {"at": "base", "field": fd_paid},
            "in_refund": {"at": "base", "field": fd_ref, "empty_as": "0"},
        }

    raw_analysis = {
        "schema": "tao.analysis/1.0",
        "timezone": "Asia/Shanghai",
        "calibers": [
            {
                "id": "cb_net",
                "term": "实收",
                "statement": "实收 = 实付金额 − 退款金额",
                "row": "一张订单",
                "inputs": caliber_inputs,
                "value": {"op": "sub", "args": [{"input": "in_paid"}, {"input": "in_refund"}]},
                "aggregate": "sum",
                "conditions": [{"id": "cn_valid", "meaning": "不含已取消订单"}],
                "period_by": "下单时间",
            }
        ],
        "plans": [
            {
                "id": "pl_net",
                "title": "各区实收",
                "mode": "aggregate",
                "calibers": [
                    {
                        "caliber_id": "cb_net",
                        "as": "rw_net",
                        "inputs": plan_inputs,
                        "conditions": {"cn_valid": "ft_valid"},
                        "period": "ft_month",
                    }
                ],
                "source": {"source_id": src_ref, "structure_id": st_ref},
                "base": {"table": tb_o, "grain": [fd_oid]},
                "lookups": [],
                "rollups": rollups,
                "filters": [
                    {
                        "id": "ft_valid",
                        "at": "base",
                        "field": fd_st,
                        "op": "not_in",
                        "value": ["已取消"],
                    },
                    {
                        "id": "ft_month",
                        "at": "base",
                        "field": fd_at,
                        "op": "in_window",
                        "param": "pa_month",
                    },
                ],
                "dimensions": [{"id": "dm_region", "at": "base", "field": fd_reg}],
                "metrics": [
                    {"id": "mt_net", "caliber_id": "cb_net"},
                    {"id": "mt_orders", "agg": "count_rows"},
                ],
                "params": [
                    {
                        "id": "pa_month",
                        "type": "time_window",
                        "required": True,
                        "default": {"unit": "month", "at": "2026-12", "length": 1},
                        "allow": {
                            "units": ["month"],
                            "min_offset": -36,
                            "max_offset": 0,
                            "max_length": 12,
                            "absolute": True,
                        },
                    }
                ],
                "outputs": [
                    {
                        "id": "ou_region",
                        "from": "dm_region",
                        "role": "dimension",
                        "label": "区域",
                        "type": "text",
                    },
                    {
                        "id": "ou_net",
                        "from": "mt_net",
                        "role": "metric",
                        "label": "实收",
                        "type": "decimal",
                        "digits": 2,
                    },
                    {
                        "id": "ou_orders",
                        "from": "mt_orders",
                        "role": "metric",
                        "label": "订单数",
                        "type": "integer",
                    },
                ],
                "sort": [{"by": "ou_net", "dir": "desc"}, {"by": "ou_region", "dir": "asc"}],
                "limit": 100,
                "totals": True,
            }
        ],
    }
    catalog = catalog_resolve.load(source_id, meta["structure_id"])
    analysis = Analysis.model_validate(raw_analysis)
    exp = explain(analysis, catalog)[0]
    confirmed = confirm(analysis, exp, encode_id("confirmation", new_uuid()))

    page = PageDoc.model_validate(
        {
            "schema": "tao.page/1.0",
            "pages": [
                {
                    "id": "pg_home",
                    "title": "首页",
                    "widgets": [
                        {
                            "id": "wg_tbl",
                            "type": "table",
                            "v": 1,
                            "span": 12,
                            "props": {"title": "各区实收"},
                            "binding": {
                                "plan_id": "pl_net",
                                "rows": "groups",
                                "columns": ["ou_region", "ou_net", "ou_orders"],
                            },
                        }
                    ],
                }
            ],
            "panels": [],
        }
    )
    interaction = Interaction.model_validate(
        {"schema": "tao.interaction/1.0", "variables": [], "rules": []}
    )
    return confirmed, page, interaction


def _save_board_version(
    owner: UserAccount,
    source_id: UUID,
    analysis: Analysis,
    page: PageDoc,
    interaction: Interaction,
    *,
    title: str = "实收看板",
) -> tuple[Board, BoardVersion]:
    """创建看板、写入定义并直接通过正式保存流程产生 V1 与 ``version_data_binding``。"""
    board = boards_service.create_board(owner.id, source_id, title)
    draft = BoardDraft.objects.get(board_id=board.id)
    updated = boards_service.write_draft(
        board.id,
        expected_revision=draft.revision,
        by="user",
        analysis=analysis,
        page=page,
        interaction=interaction,
    )
    blks = boards_service.blockers(board.id, owner.id)
    assert blks == [], f"blockers: {blks}"
    version = boards_service.save_version(
        board.id,
        owner.id,
        draft_revision=updated.revision,
        preview_confirmed=True,
        session_epoch=owner.session_epoch,
    )
    return board, version


class DuckDBAdapterAndParserTests(RealDbTestCase):
    """DuckDB 方言适配器与受限子进程文件解析引擎深度测试。"""

    def setUp(self):
        self.adapter_patch = mock.patch.dict(
            query_adapters._ACTIVE_ADAPTERS,
            {"excel": DuckDBAdapter(), "csv": DuckDBAdapter()},
        )
        self.adapter_patch.start()
        self.addCleanup(self.adapter_patch.stop)
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.member = _make_user("linxia", "member", display_name="林夏")

    def test_duckdb_adapter_primitives_hash_div_time_like_text(self):
        """验证 MD5 键校验和逐位一致、除零/12位截断十进制、5 周期与时区、精确文本和 LIKE 转义。"""
        adapter = DuckDBAdapter()
        dialect = adapter.dialect()
        con = duckdb.connect(
            ":memory:",
            config={
                "allow_community_extensions": False,
                "allow_unsigned_extensions": False,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
                "threads": 2,
            },
        )
        self.addCleanup(con.close)

        def run_stmt(stmt: sa.Select):
            c = stmt.compile(dialect=dialect, compile_kwargs={"render_postcompile": True})
            params = [c.params[k] for k in (c.positiontup or ())]
            return con.execute(str(c), params).fetchall()

        # 1. MD5 前 14 位转整数与 Python hashlib 逐位一致
        con.execute("CREATE TABLE keys_t (k VARCHAR)")
        samples = ["ORD-001", "华东-2026-01", "12345", "a", "a ", "A"]
        for s in samples:
            con.execute("INSERT INTO keys_t VALUES (?)", [s])
        t = sa.table("keys_t", sa.column("k", sa.UnicodeText()))
        rows = run_stmt(sa.select(t.c.k, adapter.key_hash(t.c.k, "text")).select_from(t))
        for k, h in rows:
            expected = Decimal(int(hashlib.md5(k.encode("utf-8")).hexdigest()[:14], 16))
            self.assertEqual(h, expected)

        # 2. 精确文本比较区分大小写与尾部空格
        eq_rows = run_stmt(
            sa.select(t.c.k).select_from(t).where(adapter.eq_expr(t.c.k, "a", "text"))
        )
        self.assertEqual([r[0] for r in eq_rows], ["a"])

        # 3. 精确十进制除法：除零返回 NULL，正负商截断 12 位小数
        con.execute("CREATE TABLE nums_t (id INT, a DECIMAL(38,6), b DECIMAL(38,6))")
        con.execute(
            "INSERT INTO nums_t VALUES (1, 1, 3), (2, -1, 3), (3, 1, 0), (4, 100, 7), (5, NULL, 3)"
        )
        nt = sa.table(
            "nums_t",
            sa.column("id"),
            sa.column("a", sa.Numeric(38, 6)),
            sa.column("b", sa.Numeric(38, 6)),
        )
        div_rows = dict(
            run_stmt(sa.select(nt.c.id, adapter.row_div(nt.c.a, nt.c.b)).select_from(nt))
        )
        self.assertEqual(div_rows[1], Decimal("0.333333333333"))
        self.assertEqual(div_rows[2], Decimal("-0.333333333333"))
        self.assertIsNone(div_rows[3])
        self.assertEqual(div_rows[4], Decimal("14.285714285714"))
        self.assertIsNone(div_rows[5])

        # 4. 5 周期归并（含 UTC 换算到 Asia/Shanghai 跨日）
        con.execute("CREATE TABLE ts_t (dt TIMESTAMP)")
        con.execute("INSERT INTO ts_t VALUES (TIMESTAMP '2026-12-01 18:00:00')")
        tt = sa.table("ts_t", sa.column("dt", sa.DateTime()))
        utc_field = mock.Mock(data_type="datetime", time_basis="utc")
        biz_field = mock.Mock(data_type="datetime", time_basis="business")
        buckets_utc = run_stmt(
            sa.select(
                adapter.time_bucket(tt.c.dt, "day", utc_field, "Asia/Shanghai"),
                adapter.time_bucket(tt.c.dt, "week", utc_field, "Asia/Shanghai"),
                adapter.time_bucket(tt.c.dt, "month", utc_field, "Asia/Shanghai"),
                adapter.time_bucket(tt.c.dt, "quarter", utc_field, "Asia/Shanghai"),
                adapter.time_bucket(tt.c.dt, "year", utc_field, "Asia/Shanghai"),
            ).select_from(tt)
        )[0]
        # 18:00 UTC == 次日 02:00 Asia/Shanghai
        self.assertEqual(buckets_utc, ("2026-12-02", "2026-W49", "2026-12", "2026-Q4", "2026"))
        day_biz = run_stmt(
            sa.select(adapter.time_bucket(tt.c.dt, "day", biz_field, "Asia/Shanghai")).select_from(
                tt
            )
        )[0][0]
        self.assertEqual(day_biz, "2026-12-01")

        # 5. LIKE 通配符转义与空值排后
        con.execute("CREATE TABLE lk_t (v VARCHAR)")
        con.execute("INSERT INTO lk_t VALUES ('100%好评'), ('1000好评'), ('a_b'), ('axb'), (NULL)")
        lkt = sa.table("lk_t", sa.column("v", sa.UnicodeText()))
        pct_rows = run_stmt(
            sa.select(lkt.c.v)
            .select_from(lkt)
            .where(adapter.text_search(lkt.c.v, "text", "100%", contains=True))
        )
        self.assertEqual([r[0] for r in pct_rows], ["100%好评"])
        und_rows = run_stmt(
            sa.select(lkt.c.v)
            .select_from(lkt)
            .where(adapter.text_search(lkt.c.v, "text", "a_b", contains=True))
        )
        self.assertEqual([r[0] for r in und_rows], ["a_b"])
        ordered = run_stmt(
            sa.select(lkt.c.v)
            .select_from(lkt)
            .order_by(*adapter.nulls_last_order(lkt.c.v, "text", desc=True))
        )
        self.assertIsNone(ordered[-1][0])

    def test_50_yuan_acceptance_across_xlsx_xls_and_csv(self):
        """下单 100 / 实付 60 / 退款 10 → 净收入 50.00 在 .xlsx / .xls / .csv 经 DuckDB 核对全通过。"""
        admin_client = _login("boss")

        # --- 1) .xlsx（双表：订单 + 退款）---
        xlsx_bytes = _make_xlsx_bytes(
            {
                "订单": [
                    ["订单号", "区域", "下单时间", "状态", "下单金额", "实付金额"],
                    ["ORD-001", "华东", "2026-12-05 10:00:00", "已完成", 100.00, 60.00],
                    ["ORD-002", "华东", "2026-12-06 11:00:00", "已取消", 200.00, 200.00],
                ],
                "退款": [
                    ["退款单号", "原订单号", "退款金额"],
                    ["REF-001", "ORD-001", 10.00],
                ],
            }
        )
        # --- 2) .xls（真实 BIFF8 双表：订单 + 退款）---
        xls_bytes = _make_xls_bytes(
            {
                "订单": [
                    ["订单号", "区域", "下单时间", "状态", "下单金额", "实付金额"],
                    ["ORD-001", "华东", "2026-12-05 10:00:00", "已完成", 100.00, 60.00],
                    ["ORD-002", "华东", "2026-12-06 11:00:00", "已取消", 200.00, 200.00],
                ],
                "退款": [
                    ["退款单号", "原订单号", "退款金额"],
                    ["REF-001", "ORD-001", 10.00],
                ],
            }
        )
        # --- 3) .csv（单表，含空单元格留 NULL 而非 0，且有已取消订单）---
        csv_bytes = (
            "订单号,区域,下单时间,状态,下单金额,实付金额,退款金额\n"
            "ORD-001,华东,2026-12-05 10:00:00,已完成,100.00,60.00,10.00\n"
            "ORD-002,华东,2026-12-06 11:00:00,已取消,200.00,200.00,\n"
        ).encode()

        cases = [
            ("excel", "sales.xlsx", xlsx_bytes, True, "平台ExcelXlsx"),
            ("excel", "sales.xls", xls_bytes, True, "平台ExcelXls"),
            ("csv", "sales.csv", csv_bytes, False, "平台Csv"),
        ]
        for idx, (kind, fname, raw_bytes, multi, sname) in enumerate(cases, 1):
            create_resp = _send(
                admin_client,
                "post",
                "/admin/sources",
                {"kind": kind, "name": sname},
                **{"Idempotency-Key": f"create-50yuan-{idx}-123456"},
            )
            self.assertEqual(create_resp.status_code, 201, create_resp.content)
            src_ref = create_resp.json()["id"]
            src_id = decode_id("source", src_ref)

            up_resp = _upload(
                admin_client,
                f"/admin/sources/{src_ref}/file-versions",
                fname,
                raw_bytes,
                idem_key=f"upload-50yuan-{idx}-123456",
            )
            self.assertEqual(up_resp.status_code, 202, up_resp.content)
            task_res = _run_parse_task(up_resp.json()["task_id"])
            self.assertEqual(task_res["status"], "ready", (fname, task_res))

            meta = _confirm_file_keys_and_relation(src_id, self.admin.id, is_multi_sheet=multi)
            DataSource.objects.filter(id=src_id).update(status="active")
            SourceGrant.objects.create(
                source_id=src_id, user_id=self.member.id, granted_id=self.admin.id
            )

            analysis, page, interaction = _build_50_yuan_analysis(
                src_id, meta, is_multi_sheet=multi
            )
            board, version = _save_board_version(
                self.member, src_id, analysis, page, interaction, title=f"看板-{fname}"
            )
            src_obj = DataSource.objects.get(id=src_id)
            assert src_obj.current_file_version_id is not None
            assert src_obj.current_structure_id is not None

            ctx = AccessContext(
                actor="user",
                process="web",
                user_id=self.member.id,
                session_epoch=self.member.session_epoch,
                board_id=board.id,
                version_id=version.id,
            )
            res = query_service.run_plan_sync(
                RunRequest(
                    analysis=analysis,
                    plan_id="pl_net",
                    target=Target(
                        source_id=src_id,
                        structure_id=src_obj.current_structure_id,
                        file_version_id=src_obj.current_file_version_id,
                    ),
                    purpose="render",
                    params={},
                ),
                ctx,
            )
            self.assertEqual(res.read_mode, "file")
            self.assertEqual(res.rows, [["华东", "50.00", 1]], fname)
            self.assertEqual(res.totals, [None, "50.00", 1], fname)

    def test_excel_header_rows_precision_lost_mixed_types_and_zip_bomb(self):
        """验证 Excel 表头行重配、长编号精度丢失提示、混合类型与 500 MiB 解压炸弹拦截。"""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 1. 解压超过 500 MiB 的压缩炸弹 -> FILE_UNREADABLE
            bomb_path = td_path / "bomb.xlsx"
            bomb_path.write_bytes(_make_zip_bomb_xlsx())
            bomb_res = runner.parse_file(
                raw_path=bomb_path, file_format="xlsx", output_dir=td_path / "out_bomb"
            )
            self.assertEqual(bomb_res.failure_code, "FILE_UNREADABLE")

            # 2. 伪装成 .csv 的 .xlsx -> FILE_UNREADABLE
            fake_csv = td_path / "fake.csv"
            fake_csv.write_bytes(_make_xlsx_bytes({"Sheet1": [["a", "b"], [1, 2]]}))
            fake_res = runner.parse_file(
                raw_path=fake_csv, file_format="csv", output_dir=td_path / "out_fake"
            )
            self.assertEqual(fake_res.failure_code, "FILE_UNREADABLE")

            # 3. 表头在第 3 行 + 长编号精度丢失 + 多数数字少数文本提示 + 空单元格/特殊值 + 公式保存值
            excel_bytes = _make_xlsx_bytes(
                {
                    "销售": [
                        ["2026年12月销售报表", None, None, None, None],
                        [None, None, None, None, None],
                        ["订单号", "长编号", "实付", "混合金额", "备注"],
                        ["00123", 123456789012345678, "1,234.50", "100", "-"],
                        ["00124", 123456789012345679, "", "200", "暂无"],
                        ["00125", 123456789012345680, 300, "暂无", "=SUM(A1:A2)"],
                    ]
                }
            )
            # 为公式单元格注入 Excel 保存的缓存结果 <v>50</v>，验证 calamine 直接取保存值不重算
            with zipfile.ZipFile(io.BytesIO(excel_bytes), "r") as zin:
                patched_buf = io.BytesIO()
                with zipfile.ZipFile(patched_buf, "w", zipfile.ZIP_DEFLATED) as zout:
                    for item in zin.infolist():
                        data = zin.read(item.filename)
                        if item.filename == "xl/worksheets/sheet1.xml":
                            data = data.replace(
                                b"<f>SUM(A1:A2)</f><v />",
                                b"<f>SUM(A1:A2)</f><v>50</v>",
                            )
                        zout.writestr(item, data)
                excel_bytes = patched_buf.getvalue()
            p = td_path / "hdr3.xlsx"
            p.write_bytes(excel_bytes)

            # 默认按第 1 行作表头：第 1 行后续列为空 -> HEADER_INVALID
            bad_hdr = runner.parse_file(
                raw_path=p, file_format="xlsx", output_dir=td_path / "out_hdr1"
            )
            self.assertEqual(bad_hdr.failure_code, "HEADER_INVALID")

            # 指定表头在第 3 行 -> 解析通过
            ok_res = runner.parse_file(
                raw_path=p,
                file_format="xlsx",
                output_dir=td_path / "out_hdr3",
                parse_config={"header_rows": [{"sheet": "销售", "row": 3}]},
            )
            self.assertIsNone(ok_res.failure_code, ok_res)
            self.assertEqual(ok_res.row_count, 3)
            assert ok_res.structure is not None
            fields_by_name = {f.name: f for f in ok_res.structure.tables[0].fields}
            # 0 开头编号按文本
            self.assertEqual(fields_by_name["订单号"].data_type, "text")
            # 千分位数字按 decimal，含空值
            self.assertEqual(fields_by_name["实付"].data_type, "decimal")
            self.assertEqual(ok_res.totals["销售"]["实付"], "1534.50")
            # 多数数字少数文本按文本并给 NUMBER_AS_TEXT
            self.assertEqual(fields_by_name["混合金额"].data_type, "text")
            self.assertEqual(fields_by_name["备注"].data_type, "text")

            notice_codes = {(n["code"], n["column"]): n for n in ok_res.notices}
            self.assertIn(("PRECISION_LOST", "长编号"), notice_codes)
            self.assertEqual(notice_codes[("PRECISION_LOST", "长编号")]["rows"], [4, 5, 6])
            self.assertIn(("NUMBER_AS_TEXT", "混合金额"), notice_codes)
            self.assertEqual(notice_codes[("NUMBER_AS_TEXT", "混合金额")]["rows"], [6])

            # 核对 Parquet 实际值：空单元格存 NULL，"-"/ "暂无" 保留原文，公式取保存值 "50"
            con = duckdb.connect(":memory:")
            self.addCleanup(con.close)
            rows = con.execute(
                f"SELECT 订单号, 实付, 备注 FROM read_parquet('{td_path / 'out_hdr3' / '0.parquet'}')"
            ).fetchall()
            self.assertEqual(
                rows,
                [
                    ("00123", Decimal("1234.50"), "-"),
                    ("00124", None, "暂无"),
                    ("00125", Decimal("300.00"), "50"),
                ],
            )

            # 4. CSV 等号开头只当文本、不计算，且 "-" / "暂无" 不当空值
            eq_csv = td_path / "eq.csv"
            eq_csv.write_bytes("编号,公式文本,空值列\n1,=1+1,\n2,-,暂无\n".encode())
            eq_res = runner.parse_file(
                raw_path=eq_csv, file_format="csv", output_dir=td_path / "out_eq"
            )
            self.assertIsNone(eq_res.failure_code)
            eq_rows = con.execute(
                f"SELECT 编号, 公式文本, 空值列 FROM read_parquet('{td_path / 'out_eq' / '0.parquet'}')"
            ).fetchall()
            self.assertEqual(eq_rows, [(Decimal("1"), "=1+1", None), (Decimal("2"), "-", "暂无")])


class CsvRulesAndErrorCodesTests(RealDbTestCase):
    """覆盖全部 CSV 编码、分隔符、类型规则与 8 种解析异常码。"""

    def setUp(self):
        self.adapter_patch = mock.patch.dict(
            query_adapters._ACTIVE_ADAPTERS,
            {"excel": DuckDBAdapter(), "csv": DuckDBAdapter()},
        )
        self.adapter_patch.start()
        self.addCleanup(self.adapter_patch.stop)
        self.member = _make_user("linxia", "member", display_name="林夏")
        self.client = _login("linxia")

    def _create_and_parse(
        self, filename: str, content: bytes, *, name: str | None = None
    ) -> tuple[str, str, dict[str, Any]]:
        resp = _upload(
            self.client,
            "/my/sources",
            filename,
            content,
            idem_key=f"csv-{new_uuid().hex[:16]}",
            extra_form={"name": name} if name else None,
        )
        self.assertEqual(resp.status_code, 202, resp.content)
        body = resp.json()
        res = _run_parse_task(body["task_id"])
        return body["source_id"], body["file_version_id"], res

    def test_csv_encodings_and_gb18030_preview_confirmation(self):
        """UTF-8 / BOM / UTF-16 自动就绪；GB18030 首次上传停在 needs_action 看预览确认后就绪。"""
        base_csv = '订单号,区域,金额\n001,华东,"1,200.50"\n002,华北,300\n'

        # UTF-8 with BOM
        _, _, r_bom = self._create_and_parse(
            "bom.csv", b"\xef\xbb\xbf" + base_csv.encode("utf-8"), name="BOM文件"
        )
        self.assertEqual(r_bom["status"], "ready")

        # UTF-16 with BOM
        _, _, r_u16 = self._create_and_parse("u16.csv", base_csv.encode("utf-16"), name="UTF16文件")
        self.assertEqual(r_u16["status"], "ready")

        # GB18030 首次上传 -> needs_action + encoding_guessed=True + 5 行预览
        _, fv_gb, r_gb = self._create_and_parse("gb.csv", base_csv.encode("gb18030"), name="GB文件")
        self.assertEqual(r_gb["status"], "needs_action")
        self.assertTrue(r_gb["encoding_guessed"])

        ch_resp = _send(self.client, "get", f"/my/file-versions/{fv_gb}/changes")
        self.assertEqual(ch_resp.status_code, 200, ch_resp.content)
        ch = ch_resp.json()
        self.assertEqual(ch["status"], "needs_action")
        self.assertIsNone(ch["failure_code"])
        self.assertEqual(ch["csv"]["encoding"], "gb18030")
        self.assertTrue(ch["csv"]["encoding_guessed"])
        self.assertEqual(ch["preview"][0]["columns"], ["订单号", "区域", "金额"])
        self.assertEqual(ch["preview"][0]["rows"][0][1], "华东")

        # 提交 parse-config 确认 encoding=gb18030 -> 重新解析就绪
        cfg_resp = _send(
            self.client,
            "put",
            f"/my/file-versions/{fv_gb}/parse-config",
            {"encoding": "gb18030"},
        )
        self.assertEqual(cfg_resp.status_code, 202, cfg_resp.content)
        r_after = _run_parse_task(cfg_resp.json()["task_id"])
        self.assertEqual(r_after["status"], "ready")

        # 已就绪版本不能再修改 parse-config -> 409
        again = _send(
            self.client,
            "put",
            f"/my/file-versions/{fv_gb}/parse-config",
            {"encoding": "gb18030"},
        )
        self.assertEqual(again.status_code, 409)

    def test_csv_delimiters_quoted_multiline_and_special_types(self):
        """分号/制表符/竖线分隔，引号内逗号和换行，20 位编号与 0 开头按文本，25/12/2026 自动识别。"""
        tsv = (
            "编号\t超长编号\t备注\t日期\t金额\n"
            '00123\t12345678901234567890\t"第一行\n第二行\t含制表"\t25/12/2026\t"1,234.56"\n'
            '00124\t12345678901234567891\t"普通""引号"""\t26/12/2026\t"2,000.00"\n'
        ).encode()
        src_ref, fv_ref, res = self._create_and_parse("tab.csv", tsv, name="制表符CSV")
        self.assertEqual(res["status"], "ready")

        src_id = decode_id("source", src_ref)
        fields = {f.physical_name: f for f in CatalogField.objects.filter(table__source_id=src_id)}
        self.assertEqual(fields["编号"].data_type, "text")
        self.assertEqual(fields["超长编号"].data_type, "text")
        self.assertEqual(fields["备注"].data_type, "text")
        self.assertEqual(fields["日期"].data_type, "date")
        self.assertEqual(fields["金额"].data_type, "decimal")

        ch = _send(self.client, "get", f"/my/file-versions/{fv_ref}/changes").json()
        self.assertEqual(ch["csv"]["delimiter"], "\t")
        self.assertEqual(ch["csv"]["date_order"], "dmy")
        self.assertEqual(ch["totals"][0]["now"], "3234.56")

    def test_csv_all_error_codes_and_parse_config_recovery(self):
        """逐一验证 ENCODING_UNKNOWN、DELIMITER_UNKNOWN、HEADER_INVALID、ROW_WIDTH、QUOTE_UNCLOSED、DATE_AMBIGUOUS、TYPE_CONFLICT。"""
        # 1. ENCODING_UNKNOWN（非法单字节 0x80 / 0xFF，UTF-8 和 GB18030 均解码失败）
        _, fv_enc, r_enc = self._create_and_parse(
            "bad_enc.csv", b"\x80\xff,b\n1,2\n", name="乱码编码"
        )
        self.assertEqual(r_enc["status"], "needs_action")
        self.assertEqual(r_enc["failure_code"], "ENCODING_UNKNOWN")

        # 2. DELIMITER_UNKNOWN（同时满足逗号和分号）
        ambig_delim = b"a;b,c;d\n1;2,3;4\n5;6,7;8\n"
        _, fv_del, r_del = self._create_and_parse("ambig_d.csv", ambig_delim, name="分隔符歧义")
        self.assertEqual(r_del["status"], "needs_action")
        self.assertEqual(r_del["failure_code"], "DELIMITER_UNKNOWN")
        # 指定分隔符后成功
        cfg_d = _send(
            self.client, "put", f"/my/file-versions/{fv_del}/parse-config", {"delimiter": ";"}
        )
        self.assertEqual(cfg_d.status_code, 202)
        self.assertEqual(_run_parse_task(cfg_d.json()["task_id"])["status"], "ready")

        # 3. HEADER_INVALID：纯数字/日期首行（无表头）
        _, _, r_h1 = self._create_and_parse(
            "no_hdr.csv", b"ORD1,2026-12-01,100.00\nORD2,2026-12-02,200.00\n", name="无表头"
        )
        self.assertEqual(r_h1["status"], "failed")
        self.assertEqual(r_h1["failure_code"], "HEADER_INVALID")

        # 4. HEADER_INVALID：空列名与重复列名
        _, _, r_h2 = self._create_and_parse(
            "empty_hdr.csv", "订单号,,金额\n1,华东,100\n".encode(), name="空列名"
        )
        self.assertEqual(r_h2["failure_code"], "HEADER_INVALID")
        _, _, r_h3 = self._create_and_parse(
            "dup_hdr.csv", "订单号,金额,金额\n1,100,200\n".encode(), name="重列名"
        )
        self.assertEqual(r_h3["failure_code"], "HEADER_INVALID")

        # 5. ROW_WIDTH（空行和全空行忽略，第 4 行多一列，第 6 行少一列）
        bad_width = (
            "订单号,区域,金额\n"
            "O1,华东,100\n"
            "\n"
            "O2,华北,200,多余\n"
            ",,\n"
            "O3,华南\n"
            "O4,西南,400\n"
            "O5,华东,500\n"
        ).encode()
        _, fv_rw, r_rw = self._create_and_parse("width.csv", bad_width, name="行宽异常")
        self.assertEqual(r_rw["status"], "failed")
        self.assertEqual(r_rw["failure_code"], "ROW_WIDTH")
        ch_rw = _send(self.client, "get", f"/my/file-versions/{fv_rw}/changes").json()
        self.assertEqual(ch_rw["problems"][0]["rows"], [4, 6])
        self.assertEqual(ch_rw["problems"][0]["row_count"], 2)

        # 6. QUOTE_UNCLOSED（第 3 行引号未闭合）
        bad_q = '订单号,备注,金额\nO1,正常,100\nO2,"未闭合,200\nO3,正常,300\n'.encode()
        _, fv_q, r_q = self._create_and_parse("quote.csv", bad_q, name="引号未闭合")
        self.assertEqual(r_q["status"], "failed")
        self.assertEqual(r_q["failure_code"], "QUOTE_UNCLOSED")
        ch_q = _send(self.client, "get", f"/my/file-versions/{fv_q}/changes").json()
        self.assertEqual(ch_q["problems"][0]["rows"], [3])

        # 7. DATE_AMBIGUOUS（01/02/2026）-> 指定 date_order="dmy" 后恢复
        ambig_dt = "订单号,日期,金额\nO1,01/02/2026,100\nO2,03/04/2026,200\n".encode()
        src_dt, fv_dt, r_dt = self._create_and_parse("dt.csv", ambig_dt, name="日期歧义")
        self.assertEqual(r_dt["status"], "needs_action")
        self.assertEqual(r_dt["failure_code"], "DATE_AMBIGUOUS")

        # CSV 不能提交 header_rows -> 422
        bad_cfg = _send(
            self.client,
            "put",
            f"/my/file-versions/{fv_dt}/parse-config",
            {"header_rows": [{"sheet": "data", "row": 2}]},
        )
        self.assertEqual(bad_cfg.status_code, 422)

        ok_cfg = _send(
            self.client,
            "put",
            f"/my/file-versions/{fv_dt}/parse-config",
            {"date_order": "dmy"},
        )
        self.assertEqual(ok_cfg.status_code, 202)
        self.assertEqual(_run_parse_task(ok_cfg.json()["task_id"])["status"], "ready")

        # 8. TYPE_CONFLICT（换版时在已确认的金额列混入 "暂无"）
        bad_f2 = "订单号,日期,金额\nO1,2026-12-01,100\nO2,2026-12-02,暂无\n".encode()
        up2 = _upload(
            self.client,
            f"/my/sources/{src_dt}/file-versions",
            "dt_v2.csv",
            bad_f2,
            idem_key="type-conflict-f2-123456",
        )
        self.assertEqual(up2.status_code, 202)
        fv2_ref = up2.json()["file_version_id"]
        r_tc = _run_parse_task(up2.json()["task_id"])
        self.assertEqual(r_tc["status"], "failed")
        self.assertEqual(r_tc["failure_code"], "TYPE_CONFLICT")
        ch_tc = _send(self.client, "get", f"/my/file-versions/{fv2_ref}/changes").json()
        self.assertEqual(ch_tc["problems"][0]["column"], "金额")
        self.assertEqual(ch_tc["problems"][0]["rows"], [3])
        # 来源仍停在 F1
        src_obj = DataSource.objects.get(id=decode_id("source", src_dt))
        self.assertEqual(src_obj.current_file_version_id, decode_id("file_version", fv_dt))


class FileVersioningAndAutoSwitchTests(RealDbTestCase):
    """覆盖文件换版（兼容自动切 F2、列顺序/编码/分隔符变化、改名/删列/业务键破坏、退回 F1）。"""

    def setUp(self):
        self.adapter_patch = mock.patch.dict(
            query_adapters._ACTIVE_ADAPTERS,
            {"excel": DuckDBAdapter(), "csv": DuckDBAdapter()},
        )
        self.adapter_patch.start()
        self.addCleanup(self.adapter_patch.stop)
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.member = _make_user("linxia", "member", display_name="林夏")
        self.admin_client = _login("boss")

    def test_csv_compatible_updates_format_change_and_revert(self):
        """CSV 换版：换文件名/编码(GB18030)/分隔符(;)/列顺序/整数变小数/新增列均自动切换，并可退回 F1。"""
        create_resp = _send(
            self.admin_client,
            "post",
            "/admin/sources",
            {"kind": "csv", "name": "平台月度台账"},
            **{"Idempotency-Key": "create-plat-csv-123456"},
        )
        src_ref = create_resp.json()["id"]
        src_id = decode_id("source", src_ref)

        # F1：UTF-8、逗号分隔、金额全整数
        f1_bytes = (
            "订单号,区域,下单时间,状态,实付金额,退款金额\n"
            "ORD-1,华东,2026-12-01 10:00:00,已完成,60,10\n"
        ).encode()
        up1 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "nov.csv",
            f1_bytes,
            idem_key="plat-f1-12345678",
        )
        self.assertEqual(up1.status_code, 202)
        fv1_ref = up1.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up1.json()["task_id"])["status"], "ready")

        # 重复上传同内容提示 same_as_version_no=1，且测试幂等重放
        dup = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "nov_copy.csv",
            f1_bytes,
            idem_key="plat-dup-12345678",
        )
        self.assertEqual(dup.status_code, 202)
        self.assertEqual(dup.json()["same_as_version_no"], 1)
        dup_replay = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "nov_copy.csv",
            f1_bytes,
            idem_key="plat-dup-12345678",
        )
        self.assertEqual(dup_replay.json(), dup.json())

        # 用 .xlsx 更新 CSV 来源 -> 422
        wrong_fmt = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "wrong.xlsx",
            _make_xlsx_bytes({"Sheet1": [["a", "b"], [1, 2]]}),
            idem_key="plat-wrong-12345678",
        )
        self.assertEqual(wrong_fmt.status_code, 422)

        # 确认业务标识、启用并授权给林夏，保存看板版本 V1
        meta = _confirm_file_keys_and_relation(src_id, self.admin.id, is_multi_sheet=False)
        DataSource.objects.filter(id=src_id).update(status="active")
        SourceGrant.objects.create(
            source_id=src_id, user_id=self.member.id, granted_id=self.admin.id
        )
        analysis, page, interaction = _build_50_yuan_analysis(src_id, meta, is_multi_sheet=False)
        board, version = _save_board_version(self.member, src_id, analysis, page, interaction)
        binding_before = VersionDataBinding.objects.get(version_id=version.id)
        self.assertEqual(binding_before.file_version_id, decode_id("file_version", fv1_ref))
        self.assertEqual(binding_before.binding_no, 1)
        s1_id = DataSource.objects.get(id=src_id).current_structure_id

        # F3（因 dup 占了 version_no=2）：换文件名、换 GB18030、换分号分隔、调换列顺序！
        f3_bytes = (
            "退款金额;实付金额;状态;下单时间;区域;订单号\n"
            "20;100;已完成;2026-12-10 09:00:00;华东;ORD-9\n"
        ).encode("gb18030")
        up3 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "dec_export.csv",
            f3_bytes,
            idem_key="plat-f3-12345678",
        )
        self.assertEqual(up3.status_code, 202)
        fv3_ref = up3.json()["file_version_id"]
        res3 = _run_parse_task(up3.json()["task_id"])
        self.assertEqual(res3["status"], "ready")
        self.assertTrue(res3["activated"])
        self.assertEqual(res3["switched_pages"], 2)  # V1 + draft

        # 同结构复用同一个 StructureRevision，V1 自动切换到 F3 且无任何模型调用
        src_after3 = DataSource.objects.get(id=src_id)
        self.assertEqual(src_after3.current_structure_id, s1_id)
        self.assertEqual(src_after3.current_file_version_id, decode_id("file_version", fv3_ref))
        binding_after3 = VersionDataBinding.objects.get(version_id=version.id)
        self.assertEqual(binding_after3.file_version_id, decode_id("file_version", fv3_ref))
        self.assertEqual(binding_after3.binding_no, 2)
        self.assertEqual(ModelCall.objects.count(), 0)
        self.assertTrue(
            QueryExecution.objects.filter(purpose="switch_check", status="succeeded").exists()
        )

        # F4：金额从整数变为小数 + 新增「备注」列 -> 自动启用，平台新列默认不开放也不给 AI
        f4_bytes = (
            "订单号,区域,下单时间,状态,实付金额,退款金额,备注\n"
            "ORD-10,华东,2026-12-15 12:00:00,已完成,80.50,10.25,新列\n"
        ).encode()
        up4 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "dec_v4.csv",
            f4_bytes,
            idem_key="plat-f4-12345678",
        )
        fv4_ref = up4.json()["file_version_id"]
        res4 = _run_parse_task(up4.json()["task_id"])
        self.assertEqual(res4["status"], "ready")
        self.assertTrue(res4["activated"])
        remark_field = CatalogField.objects.get(table__source_id=src_id, physical_name="备注")
        self.assertFalse(remark_field.is_open)
        self.assertFalse(remark_field.ai_visible)

        # 平台文件已 ready 时 changes 不返回 preview（避免绕过本地采样开关）
        ch4 = _send(self.admin_client, "get", f"/admin/file-versions/{fv4_ref}/changes").json()
        self.assertEqual(ch4["preview"], [])
        self.assertTrue(len(ch4["totals"]) >= 1)
        self.assertTrue(len(ch4["coverage"]) >= 1)

        # 退回 F1 -> 来源与 V1 切回 F1，且留 file.revert 审计
        rev_resp = _send(self.admin_client, "post", f"/admin/file-versions/{fv1_ref}/activate", {})
        self.assertEqual(rev_resp.status_code, 200, rev_resp.content)
        self.assertTrue(rev_resp.json()["is_current"])
        self.assertEqual(
            VersionDataBinding.objects.get(version_id=version.id).file_version_id,
            decode_id("file_version", fv1_ref),
        )
        self.assertTrue(AuditLog.objects.filter(action="file.revert", source_id=src_id).exists())

    def test_incompatible_rename_missing_and_duplicate_key(self):
        """验证列改名确认后自动切换、删列后页面停在旧版、业务键重复阻止自动启用。"""
        create_resp = _send(
            self.admin_client,
            "post",
            "/admin/sources",
            {"kind": "excel", "name": "平台订单簿"},
            **{"Idempotency-Key": "create-plat-xls-123456"},
        )
        src_ref = create_resp.json()["id"]
        src_id = decode_id("source", src_ref)

        f1_xlsx = _make_xlsx_bytes(
            {
                "订单": [
                    ["订单号", "区域", "下单时间", "状态", "实付金额"],
                    ["O1", "华东", "2026-12-01 10:00:00", "已完成", 60.00],
                ],
                "退款": [
                    ["退款单号", "原订单号", "退款金额"],
                    ["R1", "O1", 10.00],
                ],
            }
        )
        up1 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f1.xlsx",
            f1_xlsx,
            idem_key="xls-f1-12345678",
        )
        fv1_ref = up1.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up1.json()["task_id"])["status"], "ready")

        meta = _confirm_file_keys_and_relation(src_id, self.admin.id, is_multi_sheet=True)
        DataSource.objects.filter(id=src_id).update(status="active")
        SourceGrant.objects.create(
            source_id=src_id, user_id=self.member.id, granted_id=self.admin.id
        )
        analysis, page, interaction = _build_50_yuan_analysis(src_id, meta, is_multi_sheet=True)
        _, version = _save_board_version(self.member, src_id, analysis, page, interaction)

        # F2：用 .xls 更新 Excel 来源，且把「退款金额」改名为「退款额」-> needs_action，来源仍用 F1
        f2_xls = _make_xls_bytes(
            {
                "订单": [
                    ["订单号", "区域", "下单时间", "状态", "实付金额"],
                    ["O1", "华东", "2026-12-02 10:00:00", "已完成", 80.00],
                ],
                "退款": [
                    ["退款单号", "原订单号", "退款额"],
                    ["R1", "O1", 15.00],
                ],
            }
        )
        up2 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f2.xls",
            f2_xls,
            idem_key="xls-f2-12345678",
        )
        self.assertEqual(up2.status_code, 202)
        fv2_ref = up2.json()["file_version_id"]
        res2 = _run_parse_task(up2.json()["task_id"])
        self.assertEqual(res2["status"], "needs_action")
        self.assertEqual(
            DataSource.objects.get(id=src_id).current_file_version_id,
            decode_id("file_version", fv1_ref),
        )

        # 平台文件在 needs_action 时返回 changes 与 5 行预览
        ch2 = _send(self.admin_client, "get", f"/admin/file-versions/{fv2_ref}/changes").json()
        self.assertEqual(ch2["status"], "needs_action")
        renamed = [c for c in ch2["changes"] if c["kind"] == "renamed"]
        self.assertEqual(len(renamed), 1)
        self.assertEqual(renamed[0]["from"], "退款金额")
        self.assertEqual(renamed[0]["candidates"], ["退款额"])
        self.assertTrue(len(ch2["preview"]) >= 1)

        # 未处理差异直接启用 -> 422
        bad_act = _send(self.admin_client, "post", f"/admin/file-versions/{fv2_ref}/activate", {})
        self.assertEqual(bad_act.status_code, 422)

        # 管理员确认改名对应 -> F2 启用，且 V1 自动切换到 F2（字段 ID 不变！）
        ok_act = _send(
            self.admin_client,
            "post",
            f"/admin/file-versions/{fv2_ref}/activate",
            {
                "mappings": [
                    {
                        "field_id": renamed[0]["field_id"],
                        "new_physical_name": "退款额",
                        "keep_ai_visible": False,
                    }
                ],
                "accept_missing": [],
            },
        )
        self.assertEqual(ok_act.status_code, 200, ok_act.content)
        self.assertTrue(ok_act.json()["is_current"])
        vdb2 = VersionDataBinding.objects.get(version_id=version.id)
        self.assertEqual(vdb2.file_version_id, decode_id("file_version", fv2_ref))
        self.assertEqual(vdb2.state, "current")

        # F3：业务键重复（订单号重复）-> needs_action，keys[0].unique=False，来源仍停在 F2
        f3_dup_key = _make_xlsx_bytes(
            {
                "订单": [
                    ["订单号", "区域", "下单时间", "状态", "实付金额"],
                    ["O1", "华东", "2026-12-03 10:00:00", "已完成", 80.00],
                    ["O1", "华北", "2026-12-03 11:00:00", "已完成", 90.00],
                ],
                "退款": [
                    ["退款单号", "原订单号", "退款额"],
                    ["R1", "O1", 15.00],
                ],
            }
        )
        up3 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f3_dup.xlsx",
            f3_dup_key,
            idem_key="xls-f3-12345678",
        )
        fv3_ref = up3.json()["file_version_id"]
        res3 = _run_parse_task(up3.json()["task_id"])
        self.assertEqual(res3["status"], "needs_action")
        ch3 = _send(self.admin_client, "get", f"/admin/file-versions/{fv3_ref}/changes").json()
        order_key_chk = next(k for k in ch3["keys"] if k["table"] == "订单")
        self.assertFalse(order_key_chk["unique"])
        self.assertEqual(
            DataSource.objects.get(id=src_id).current_file_version_id,
            decode_id("file_version", fv2_ref),
        )

        # F4：删除「退款额」列 -> 管理员确认缺失后启用 F4，V1 停在 F2（state=held）
        f4_missing = _make_xlsx_bytes(
            {
                "订单": [
                    ["订单号", "区域", "下单时间", "状态", "实付金额"],
                    ["O1", "华东", "2026-12-04 10:00:00", "已完成", 80.00],
                ],
                "退款": [
                    ["退款单号", "原订单号"],
                    ["R1", "O1"],
                ],
            }
        )
        up4 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f4_miss.xlsx",
            f4_missing,
            idem_key="xls-f4-12345678",
        )
        fv4_ref = up4.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up4.json()["task_id"])["status"], "needs_action")
        ch4 = _send(self.admin_client, "get", f"/admin/file-versions/{fv4_ref}/changes").json()
        missing_item = next(c for c in ch4["changes"] if c["kind"] == "missing")
        act4 = _send(
            self.admin_client,
            "post",
            f"/admin/file-versions/{fv4_ref}/activate",
            {"mappings": [], "accept_missing": [missing_item["field_id"]]},
        )
        self.assertEqual(act4.status_code, 200, act4.content)
        vdb4 = VersionDataBinding.objects.get(version_id=version.id)
        self.assertEqual(vdb4.file_version_id, decode_id("file_version", fv2_ref))
        self.assertEqual(vdb4.state, "held")
        self.assertTrue(any(i["code"] == "FIELD_MISSING" for i in vdb4.issues))

        # 停在旧版 F2 的页面仍能按旧结构正常取数，不改读 F4 也不报错
        held_ctx = AccessContext(
            actor="user",
            process="web",
            user_id=self.member.id,
            session_epoch=self.member.session_epoch,
            board_id=version.board_id,
            version_id=version.id,
        )
        held_res = query_service.run_plan_sync(
            RunRequest(
                analysis=analysis,
                plan_id="pl_net",
                target=Target(
                    source_id=src_id,
                    structure_id=vdb4.structure_id,
                    file_version_id=vdb4.file_version_id,
                ),
                purpose="render",
                params={},
            ),
            held_ctx,
        )
        # F2 实付 80.00 - 退款 15.00 = 65.00
        self.assertEqual(held_res.rows, [["华东", "65.00", 1]])

        # Excel 版本调用 parse-config 传 CSV 专属字段 encoding/delimiter 返回 422
        f5_bad_hdr = _make_xlsx_bytes({"订单": [[1, 2, 3], [4, 5, 6]]})
        up5 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f5_bad.xlsx",
            f5_bad_hdr,
            idem_key="xls-f5-12345678",
        )
        fv5_ref = up5.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up5.json()["task_id"])["failure_code"], "HEADER_INVALID")
        bad_cfg = _send(
            self.admin_client,
            "put",
            f"/admin/file-versions/{fv5_ref}/parse-config",
            {"encoding": "utf-8"},
        )
        self.assertEqual(bad_cfg.status_code, 422)


class PersonalFilesAndDeleteProtectionTests(RealDbTestCase):
    """覆盖个人文件隔离、管理员受限视图、引用保护、代停用账号解除引用与安全删除。"""

    def setUp(self):
        self.adapter_patch = mock.patch.dict(
            query_adapters._ACTIVE_ADAPTERS,
            {"excel": DuckDBAdapter(), "csv": DuckDBAdapter()},
        )
        self.adapter_patch.start()
        self.addCleanup(self.adapter_patch.stop)
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.alice = _make_user("linxia", "member", display_name="林夏")
        self.bob = _make_user("chenmo", "member", display_name="陈默")
        self.admin_client = _login("boss")
        self.alice_client = _login("linxia")
        self.bob_client = _login("chenmo")

    def test_personal_file_isolation_and_admin_restricted_view(self):
        """个人文件严格按所有者隔离；其他业务员和管理员调详情/差异均 404；管理员清单无 AI 开关与结构。"""
        csv1 = (
            "订单号,区域,下单时间,状态,实付金额,退款金额\n"
            "O1,华东,2026-12-01 10:00:00,已完成,60.00,10.00\n"
        ).encode()
        up = _upload(
            self.alice_client,
            "/my/sources",
            "alice_sales.csv",
            csv1,
            idem_key="alice-create-123456",
            extra_form={"name": "林夏销售表"},
        )
        self.assertEqual(up.status_code, 202, up.content)
        src_ref = up.json()["source_id"]
        fv_ref = up.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up.json()["task_id"])["status"], "ready")

        # 同名个人文件返回 409
        dup_name = _upload(
            self.alice_client,
            "/my/sources",
            "alice2.csv",
            csv1,
            idem_key="alice-dupname-123456",
            extra_form={"name": "林夏销售表"},
        )
        self.assertEqual(dup_name.status_code, 409)

        # 本人查看列表与详情（带 ETag），自动 active，ai_enabled=False
        list_resp = _send(self.alice_client, "get", "/my/sources")
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(len(list_resp.json()["items"]), 1)
        detail_resp = _send(self.alice_client, "get", f"/my/sources/{src_ref}")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertIn("ETag", detail_resp.headers)
        detail = detail_resp.json()
        self.assertEqual(detail["status"], "active")
        self.assertFalse(detail["ai_enabled"])
        self.assertEqual(detail["model_data_level"], "none")
        # 个人文件 changes 始终带前 5 行预览
        ch_my = _send(self.alice_client, "get", f"/my/file-versions/{fv_ref}/changes").json()
        self.assertEqual(len(ch_my["preview"]), 1)
        self.assertEqual(ch_my["preview"][0]["rows"][0][0], "O1")

        # 管理员自己上传个人文件也不出现在 /admin/sources 平台来源列表
        adm_my = _upload(
            self.admin_client,
            "/my/sources",
            "boss_own.csv",
            csv1,
            idem_key="boss-my-12345678",
        )
        self.assertEqual(adm_my.status_code, 202)
        _run_parse_task(adm_my.json()["task_id"])
        plat_list = _send(self.admin_client, "get", "/admin/sources").json()["items"]
        self.assertEqual(plat_list, [])

        # 其他业务员（陈默）访问林夏个人文件全部 404
        for method, path in (
            ("get", f"/my/sources/{src_ref}"),
            ("delete", f"/my/sources/{src_ref}"),
            ("get", f"/my/sources/{src_ref}/file-versions"),
            ("get", f"/my/file-versions/{fv_ref}/changes"),
            ("get", f"/my/file-versions/{fv_ref}/references"),
            ("delete", f"/my/file-versions/{fv_ref}"),
        ):
            r = _send(self.bob_client, method, path)
            self.assertEqual(r.status_code, 404, (method, path, r.content))

        # 管理员不能经平台接口查看林夏个人文件的详情、差异、配置或启用（全部 404）
        for method, path, body in (
            ("get", f"/admin/sources/{src_ref}", None),
            ("get", f"/admin/sources/{src_ref}/file-versions", None),
            ("get", f"/admin/file-versions/{fv_ref}/changes", None),
            ("put", f"/admin/file-versions/{fv_ref}/parse-config", {"encoding": "utf-8"}),
            ("post", f"/admin/file-versions/{fv_ref}/activate", {}),
        ):
            r = _send(self.admin_client, method, path, body)
            self.assertEqual(r.status_code, 404, (method, path, r.content))

        # GET /admin/personal-files 只返回名称、所有者(含is_active)、大小、引用数和 files[]
        pf_resp = _send(self.admin_client, "get", "/admin/personal-files")
        self.assertEqual(pf_resp.status_code, 200, pf_resp.content)
        pf_items = pf_resp.json()["items"]
        alice_item = next(x for x in pf_items if x["source_id"] == src_ref)
        self.assertEqual(
            set(alice_item.keys()),
            {"source_id", "name", "owner", "size_bytes", "reference_count", "files"},
        )
        self.assertEqual(alice_item["owner"]["is_active"], True)
        self.assertNotIn("ai_enabled", alice_item)
        self.assertNotIn("model_data_level", alice_item)
        self.assertNotIn("tables", alice_item)
        self.assertEqual(
            set(alice_item["files"][0].keys()),
            {"file_version_id", "name", "size_bytes", "reference_count"},
        )

        # PATCH /admin/personal-files/{source_id} 仅改 model_data_level
        patch_resp = _send(
            self.admin_client,
            "patch",
            f"/admin/personal-files/{src_ref}",
            {"model_data_level": "aggregates"},
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.json(), {"model_data_level": "aggregates"})
        # 收回时 ai_scope_epoch 递增
        epoch_before = DataSource.objects.get(id=decode_id("source", src_ref)).ai_scope_epoch
        revoke_resp = _send(
            self.admin_client,
            "patch",
            f"/admin/personal-files/{src_ref}",
            {"model_data_level": "none"},
        )
        self.assertEqual(revoke_resp.status_code, 200)
        self.assertEqual(
            DataSource.objects.get(id=decode_id("source", src_ref)).ai_scope_epoch,
            epoch_before + 1,
        )

    def test_references_release_for_disabled_owner_and_safe_delete(self):
        """引用保护 FILE_IN_USE、管理员仅可代已停用账号解除引用且不删文件、解除后删除保留版本记录。"""
        # 建平台 CSV 来源并上传 F1
        src_ref = _send(
            self.admin_client,
            "post",
            "/admin/sources",
            {"kind": "csv", "name": "删除保护CSV"},
            **{"Idempotency-Key": "del-prot-create-123456"},
        ).json()["id"]
        src_id = decode_id("source", src_ref)
        f1 = (
            "订单号,区域,下单时间,状态,实付金额,退款金额\n"
            "O1,华东,2026-12-01 10:00:00,已完成,60.00,10.00\n"
        ).encode()
        up1 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f1.csv",
            f1,
            idem_key="del-prot-f1-123456",
        )
        fv1_ref = up1.json()["file_version_id"]
        fv1_id = decode_id("file_version", fv1_ref)
        self.assertEqual(_run_parse_task(up1.json()["task_id"])["status"], "ready")

        meta = _confirm_file_keys_and_relation(src_id, self.admin.id, is_multi_sheet=False)
        DataSource.objects.filter(id=src_id).update(status="active")
        SourceGrant.objects.create(
            source_id=src_id, user_id=self.alice.id, granted_id=self.admin.id
        )
        SourceGrant.objects.create(source_id=src_id, user_id=self.bob.id, granted_id=self.admin.id)

        # 林夏与陈默各自保存看板版本 V1（均引用 F1），然后归档两个看板（归档不解除引用！）
        analysis, page, interaction = _build_50_yuan_analysis(src_id, meta, is_multi_sheet=False)
        board_a, _ = _save_board_version(
            self.alice, src_id, analysis, page, interaction, title="林夏归档看板"
        )
        board_b, _ = _save_board_version(
            self.bob, src_id, analysis, page, interaction, title="陈默归档看板"
        )
        boards_service.archive_board(board_a.id, self.alice.id, confirmed=True)
        boards_service.archive_board(board_b.id, self.bob.id, confirmed=True)

        # 上传 F2 并自动启用（F1 不再是当前版本，但两个归档看板仍引用 F1）
        f2 = (
            "订单号,区域,下单时间,状态,实付金额,退款金额\n"
            "O2,华东,2026-12-02 10:00:00,已完成,70.00,10.00\n"
        ).encode()
        up2 = _upload(
            self.admin_client,
            f"/admin/sources/{src_ref}/file-versions",
            "f2.csv",
            f2,
            idem_key="del-prot-f2-123456",
        )
        fv2_ref = up2.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up2.json()["task_id"])["status"], "ready")

        # 查 F1 引用：列出两个已归档看板
        refs_resp = _send(self.admin_client, "get", f"/admin/file-versions/{fv1_ref}/references")
        self.assertEqual(refs_resp.status_code, 200, refs_resp.content)
        refs_body = refs_resp.json()
        self.assertFalse(refs_body["is_current"])
        self.assertEqual(len(refs_body["references"]), 2)
        self.assertTrue(all(r["archived"] for r in refs_body["references"]))

        # 删除 F1 -> 409 FILE_IN_USE 且 details.references 逐条列出
        del_f1 = _send(self.admin_client, "delete", f"/admin/file-versions/{fv1_ref}")
        self.assertEqual(del_f1.status_code, 409)
        self.assertEqual(del_f1.json()["code"], "FILE_IN_USE")
        self.assertEqual(len(del_f1.json()["details"]["references"]), 2)

        # 删除当前版本 F2 -> 409 FILE_IN_USE
        del_f2 = _send(self.admin_client, "delete", f"/admin/file-versions/{fv2_ref}")
        self.assertEqual(del_f2.status_code, 409)
        self.assertEqual(del_f2.json()["code"], "FILE_IN_USE")

        # 林夏仍启用时，管理员代为解除 -> 409 STATE_CONFLICT，一个都不解除
        rel_active = _send(
            self.admin_client,
            "post",
            f"/admin/file-versions/{fv1_ref}/release-references",
            {"board_ids": [encode_id("board", board_a.id)], "reason": "尝试解除启用账号"},
        )
        self.assertEqual(rel_active.status_code, 409)
        self.assertEqual(rel_active.json()["code"], "STATE_CONFLICT")
        self.assertEqual(
            len(
                _send(
                    self.admin_client, "get", f"/admin/file-versions/{fv1_ref}/references"
                ).json()["references"]
            ),
            2,
        )

        # 停用林夏账号，但同时提交林夏和陈默（仍启用）的看板 -> 409，原子回滚一个都不解除
        UserAccount.objects.filter(id=self.alice.id).update(is_active=False)
        rel_mixed = _send(
            self.admin_client,
            "post",
            f"/admin/file-versions/{fv1_ref}/release-references",
            {
                "board_ids": [encode_id("board", board_a.id), encode_id("board", board_b.id)],
                "reason": "混合解除",
            },
        )
        self.assertEqual(rel_mixed.status_code, 409)
        self.assertEqual(
            len(
                _send(
                    self.admin_client, "get", f"/admin/file-versions/{fv1_ref}/references"
                ).json()["references"]
            ),
            2,
        )

        # 仅解除已停用的林夏看板引用 -> 200，留审计、不删文件、剩余陈默引用导致仍不可删除 F1
        content_before = SourceFileContent.objects.get(file_version_id=fv1_id)
        raw_path = store().final_path(content_before.storage_key)
        parsed_path = store().final_path(content_before.parsed_key)
        self.assertTrue(raw_path.is_file())
        self.assertTrue(parsed_path.is_dir())

        rel_ok = _send(
            self.admin_client,
            "post",
            f"/admin/file-versions/{fv1_ref}/release-references",
            {
                "board_ids": [encode_id("board", board_a.id)],
                "reason": "所有者账号已停用，暂无接收人",
            },
        )
        self.assertEqual(rel_ok.status_code, 200, rel_ok.content)
        self.assertEqual(len(rel_ok.json()["references"]), 1)
        self.assertEqual(rel_ok.json()["references"][0]["board_id"], encode_id("board", board_b.id))
        # 文件内容仍在，审计已记录原因
        self.assertTrue(SourceFileContent.objects.filter(file_version_id=fv1_id).exists())
        self.assertTrue(raw_path.is_file())
        audit_entry = AuditLog.objects.filter(
            action="file.release_references", target_id=fv1_id
        ).first()
        self.assertIsNotNone(audit_entry)
        assert audit_entry is not None
        self.assertEqual(audit_entry.detail["reason"], "所有者账号已停用，暂无接收人")

        # 陈默仍在引用，删除 F1 仍返回 409 FILE_IN_USE
        still_used = _send(self.admin_client, "delete", f"/admin/file-versions/{fv1_ref}")
        self.assertEqual(still_used.status_code, 409)
        self.assertEqual(still_used.json()["code"], "FILE_IN_USE")

        # 陈默主动解除归档看板的草稿与版本绑定 -> 删除 F1 成功 204
        v_b = BoardVersion.objects.get(board_id=board_b.id)
        boards_service.release_board_data(
            board_b.id, self.bob.id, version_ids=[v_b.id], include_draft=True
        )
        del_ok = _send(self.admin_client, "delete", f"/admin/file-versions/{fv1_ref}")
        self.assertEqual(del_ok.status_code, 204, del_ok.content)

        # 内容记录与磁盘文件均已删除，版本记录保留且状态为 deleted
        self.assertFalse(SourceFileContent.objects.filter(file_version_id=fv1_id).exists())
        self.assertFalse(raw_path.exists())
        self.assertFalse(parsed_path.exists())
        fv1_row = SourceFileVersion.objects.get(id=fv1_id)
        self.assertEqual(fv1_row.status, "deleted")
        self.assertIsNotNone(fv1_row.deleted_at)
        self.assertEqual(fv1_row.deleted_id, self.admin.id)
        # 历史版本列表仍能看到已删除的 F1
        vers = _send(self.admin_client, "get", f"/admin/sources/{src_ref}/file-versions").json()[
            "items"
        ]
        self.assertEqual([v["file_version_no"] for v in vers], [2, 1])
        self.assertEqual(vers[1]["status"], "deleted")
        # 历史看板版本定义依然可读（只作追溯的 board_version.file_version_id 不受影响）
        self.assertEqual(BoardVersion.objects.get(id=v_b.id).file_version_id, fv1_id)

    def test_delete_my_source_and_size_limit(self):
        """验证个人文件整源删除保护与 50 MiB 大小上限校验。"""
        # 超过 50 MiB 返回 422
        with mock.patch.object(limits, "FILE_MAX_BYTES", 64):
            big = _upload(
                self.alice_client,
                "/my/sources",
                "big.csv",
                b"a,b\n" + b"1,2\n" * 30,
                idem_key="big-file-limit-1234",
            )
            self.assertEqual(big.status_code, 422)

        # 上传个人文件 -> 建看板引用 -> DELETE /my/sources/{id} 报 409 FILE_IN_USE -> 解除后 204
        csv1 = (
            "订单号,区域,下单时间,状态,实付金额,退款金额\n"
            "O1,华东,2026-12-01 10:00:00,已完成,60.00,10.00\n"
        ).encode()
        up = _upload(
            self.alice_client,
            "/my/sources",
            "mine.csv",
            csv1,
            idem_key="mine-del-12345678",
        )
        src_ref = up.json()["source_id"]
        src_id = decode_id("source", src_ref)
        fv_id = decode_id("file_version", up.json()["file_version_id"])
        self.assertEqual(_run_parse_task(up.json()["task_id"])["status"], "ready")

        content = SourceFileContent.objects.get(file_version_id=fv_id)
        raw_p = store().final_path(content.storage_key)
        parsed_p = store().final_path(content.parsed_key)

        board = boards_service.create_board(self.alice.id, src_id, "我的临时看板")
        blocked = _send(self.alice_client, "delete", f"/my/sources/{src_ref}")
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["code"], "FILE_IN_USE")

        boards_service.release_board_data(board.id, self.alice.id, include_draft=True)
        ok = _send(self.alice_client, "delete", f"/my/sources/{src_ref}")
        self.assertEqual(ok.status_code, 204, ok.content)
        self.assertFalse(raw_p.exists())
        self.assertFalse(parsed_p.exists())
        self.assertIsNotNone(DataSource.objects.get(id=src_id).deleted_at)
        self.assertEqual(_send(self.alice_client, "get", f"/my/sources/{src_ref}").status_code, 404)

    def test_my_file_version_lifecycle_and_duplicate_order_key_unverified(self):
        """验证个人文件换版/退回/查引用/单版本删除，以及同一订单两行时业务键不自动确认。"""
        # 1. 同一订单出现两行的个人 CSV：自动识别不确认，记录为待确认疑点（doubts >= 1）
        dup_csv = ("订单号,区域,实付金额\nO1,华东,60.00\nO1,华东,40.00\n").encode()
        up_dup = _upload(
            self.alice_client,
            "/my/sources",
            "dup_orders.csv",
            dup_csv,
            idem_key="my-dup-order-1234",
            extra_form={"name": "重复订单测试"},
        )
        dup_src_ref = up_dup.json()["source_id"]
        self.assertEqual(_run_parse_task(up_dup.json()["task_id"])["status"], "ready")
        dup_detail = _send(self.alice_client, "get", f"/my/sources/{dup_src_ref}").json()
        self.assertGreaterEqual(dup_detail["doubts"], 1)
        self.assertFalse(
            BusinessKeyConfirmation.objects.filter(
                business_key__table__source_id=decode_id("source", dup_src_ref),
                status="confirmed",
            ).exists()
        )

        # 2. 正常个人文件 F1 -> F2 自动切 -> 查 F1 引用为空 -> 退回 F1 -> 删除 F2（保留版本记录）
        f1 = "订单号,区域,下单时间,状态,实付金额,退款金额\nO1,华东,2026-12-01 10:00:00,已完成,60.00,10.00\n".encode()
        up1 = _upload(
            self.alice_client,
            "/my/sources",
            "my_f1.csv",
            f1,
            idem_key="my-life-f1-1234",
            extra_form={"name": "个人换版全流程"},
        )
        src_ref = up1.json()["source_id"]
        fv1_ref = up1.json()["file_version_id"]
        src_id = decode_id("source", src_ref)
        self.assertEqual(_run_parse_task(up1.json()["task_id"])["status"], "ready")

        meta = _confirm_file_keys_and_relation(src_id, self.alice.id, is_multi_sheet=False)
        analysis, page, interaction = _build_50_yuan_analysis(src_id, meta, is_multi_sheet=False)
        _, version = _save_board_version(
            self.alice, src_id, analysis, page, interaction, title="我的个人看板"
        )

        f2 = "订单号,区域,下单时间,状态,实付金额,退款金额\nO2,华东,2026-12-05 10:00:00,已完成,90.00,10.00\n".encode()
        up2 = _upload(
            self.alice_client,
            f"/my/sources/{src_ref}/file-versions",
            "my_f2.csv",
            f2,
            idem_key="my-life-f2-1234",
        )
        fv2_ref = up2.json()["file_version_id"]
        self.assertEqual(_run_parse_task(up2.json()["task_id"])["status"], "ready")

        # F1 已无引用（兼容看板已自动切到 F2）
        refs1 = _send(self.alice_client, "get", f"/my/file-versions/{fv1_ref}/references").json()
        self.assertFalse(refs1["is_current"])
        self.assertEqual(refs1["references"], [])

        # 退回 F1 -> 看板也切回 F1，随后可以删除 F2
        rev1 = _send(self.alice_client, "post", f"/my/file-versions/{fv1_ref}/activate", {})
        self.assertEqual(rev1.status_code, 200, rev1.content)
        self.assertEqual(
            VersionDataBinding.objects.get(version_id=version.id).file_version_id,
            decode_id("file_version", fv1_ref),
        )
        del2 = _send(self.alice_client, "delete", f"/my/file-versions/{fv2_ref}")
        self.assertEqual(del2.status_code, 204, del2.content)
        vers = _send(self.alice_client, "get", f"/my/sources/{src_ref}/file-versions").json()[
            "items"
        ]
        self.assertEqual(
            [(v["file_version_no"], v["status"]) for v in vers], [(2, "deleted"), (1, "ready")]
        )
