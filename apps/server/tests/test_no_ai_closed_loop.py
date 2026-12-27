"""模型与 Worker 均关闭时的真实 PostgreSQL / MySQL 无 AI 闭环端到端自检。

仅在设置 ``TAO_SAMPLES``（如 ``TAO_SAMPLES=pg,my``）时执行；只读访问现有样本，不修改任何样本数据，
不打印任何密码。全程不启用模型、不启动 Worker，断言 ``model_call`` 恒为 0 且所有执行进程均为 ``web``。
"""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock
from uuid import uuid4

from django.test import Client

from tao import bootstrap
from tao.accounts.models import UserAccount
from tao.aiconfig.models import ModelCall
from tao.boards import service as boards_service
from tao.catalog import identify as catalog_identify
from tao.catalog import structure as catalog_structure
from tao.common.db import atomic, rows
from tao.common.ids import decode_id, encode_id
from tao.common.passwords import hash_password
from tao.query import service as query_service
from tao.query.types import Target
from tao.sources import structure as source_structure
from tests.samples import (
    BUSINESS_NOW,
    DECEMBER,
    KINDS,
    enabled_samples,
    sales_analysis,
    sales_interaction,
    sales_page,
    sample_params,
)
from tests.support import RealDbTestCase

API = "/api/v1"
PASS = "ClosedLoop2026!"

_UNIT_FIELDS = {
    ("orders", "due_cents"): ("CNY", -2),
    ("payments", "amount_cents"): ("CNY", -2),
    ("refunds", "amount_cents"): ("CNY", -2),
}
_TIME_FIELDS = {
    ("orders", "ordered_at"): "business",
    ("payments", "paid_at"): "business",
    ("refunds", "refunded_at"): "business",
}
_OPEN_TABLES = ("orders", "payments", "refunds", "stores", "customers", "cities", "regions")
_SAMPLE_REL_PAIRS = {
    "rl_payment_order": ("payments", "order_id", "orders", "id"),
    "rl_refund_payment": ("refunds", "payment_id", "payments", "id"),
    "rl_order_store": ("orders", "store_id", "stores", "id"),
    "rl_order_customer": ("orders", "customer_id", "customers", "id"),
    "rl_store_city": ("stores", "city_id", "cities", "id"),
    "rl_customer_city": ("customers", "city_id", "cities", "id"),
    "rl_city_region": ("cities", "region_id", "regions", "id"),
}


def _http(client: Client, method: str, path: str, body=None, **headers):
    extra = {"X-Real-IP": "10.99.0.1", **headers}
    kwargs = {"headers": extra}
    if body is not None:
        kwargs["data"] = json.dumps(body, ensure_ascii=False)
        kwargs["content_type"] = "application/json"
    return getattr(client, method)(API + path, **kwargs)


def _remap_ids(obj, mapping: dict[str, str]):
    """递归把示例定义中的短编号替换为真实目录编号。"""
    if isinstance(obj, str):
        return mapping.get(obj, obj)
    if isinstance(obj, list):
        return [_remap_ids(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: _remap_ids(v, mapping) for k, v in obj.items()}
    return obj


class NoAiClosedLoopTests(RealDbTestCase):
    """在真实 PostgreSQL 16 和 MySQL 8.4 上跑通无模型、无 Worker 的完整取数与复用闭环。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bootstrap.register_all()
        bootstrap.verify()

    def _run_for_engine(self, engine: str) -> None:
        # 0. 验证系统状态：Worker 离线、无可用模型、读页可用
        anon = Client(enforce_csrf_checks=True)
        status_resp = _http(anon, "get", "/system/status")
        self.assertEqual(status_resp.status_code, 200, status_resp.content)
        st = status_resp.json()
        self.assertFalse(st["worker"]["online"])
        self.assertFalse(st["model"]["available"])
        self.assertTrue(st["pages"]["available"])

        # 1. 创建首个管理员并登录（走完整 CSRF）
        admin_acct = UserAccount.objects.create(
            login_name=f"admin_{engine}",
            display_name="平台管理员",
            password_hash=hash_password(PASS),
            role="admin",
            registered_via="admin",
        )
        admin = Client(enforce_csrf_checks=True)
        csrf_a = _http(admin, "get", "/session").json()["csrf_token"]
        login_a = _http(
            admin,
            "post",
            "/session",
            {"login_name": admin_acct.login_name, "password": PASS},
            **{"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(login_a.status_code, 200, login_a.content)
        csrf_a = login_a.json()["csrf_token"]

        # 2. 业务员自行注册（默认无任何平台数据源）
        member = Client(enforce_csrf_checks=True)
        csrf_m = _http(member, "get", "/session").json()["csrf_token"]
        reg_m = _http(
            member,
            "post",
            "/accounts",
            {"login_name": f"linxia_{engine}", "password": PASS, "display_name": "林夏"},
            **{"X-CSRF-Token": csrf_m},
        )
        self.assertEqual(reg_m.status_code, 201, reg_m.content)
        csrf_m = reg_m.json()["csrf_token"]
        member_id = reg_m.json()["user"]["id"]
        self.assertEqual(_http(member, "get", "/sources").json()["items"], [])

        # 3. 管理员接入真实样本数据库、只读测试、读取结构、配置单位/时间、识别并确认关系
        params = sample_params(engine)
        created_src = _http(
            admin,
            "post",
            "/admin/sources",
            {
                "kind": KINDS[engine],
                "name": f"销售样本_{engine}",
                "timezone": "Asia/Shanghai",
                "max_concurrency": 4,
                "connection": params,
            },
            **{"X-CSRF-Token": csrf_a, "Idempotency-Key": f"src-{engine}-{uuid4().hex[:12]}"},
        )
        self.assertEqual(created_src.status_code, 201, created_src.content)
        src_ref = created_src.json()["id"]
        src_uuid = decode_id("source", src_ref)

        test_conn = _http(
            admin,
            "post",
            f"/admin/sources/{src_ref}/connection-tests",
            **{"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(test_conn.status_code, 200, test_conn.content)
        conn_res = test_conn.json()
        self.assertTrue(conn_res["ok"], conn_res)
        self.assertTrue(conn_res["read_only"])
        self.assertEqual(conn_res["consistency"], "transaction")

        # 读取真实 17 张表结构并登记目录（此步骤为接入初始化，不涉及模型或业务 Worker）
        raw_struct = source_structure.read_structure(src_uuid)
        self.assertEqual(len(raw_struct.tables), 17)
        reg_struct = catalog_structure.register(src_uuid, raw_struct)
        self.assertFalse(reg_struct.needs_action)

        tables_resp = _http(admin, "get", f"/admin/sources/{src_ref}/tables")
        self.assertEqual(tables_resp.status_code, 200, tables_resp.content)
        etag = tables_resp["ETag"]
        all_tables = tables_resp.json()["items"]
        table_by_phys = {t["physical_name"]: t for t in all_tables}
        field_by_phys = {
            (t["physical_name"], f["physical_name"]): f for t in all_tables for f in t["fields"]
        }

        # 配置金额单位与时间基准
        for key, (ucode, uexp) in _UNIT_FIELDS.items():
            fref = field_by_phys[key]["id"]
            r = _http(
                admin,
                "patch",
                f"/admin/fields/{fref}",
                {"unit_code": ucode, "unit_exponent": uexp},
                **{"X-CSRF-Token": csrf_a},
            )
            self.assertEqual(r.status_code, 200, r.content)
        for key, tb in _TIME_FIELDS.items():
            fref = field_by_phys[key]["id"]
            r = _http(
                admin,
                "patch",
                f"/admin/fields/{fref}",
                {"time_basis": tb},
                **{"X-CSRF-Token": csrf_a},
            )
            self.assertEqual(r.status_code, 200, r.content)

        # 识别 7 张核心表的业务标识与声明外键关系，并一键确认全部无疑点关系
        open_table_uuids = [decode_id("table", table_by_phys[n]["id"]) for n in _OPEN_TABLES]
        target = Target(source_id=src_uuid, structure_id=reg_struct.structure_id)

        def _kstats(tid, groups):
            enc_groups = [[encode_id("field", f) for f in g] for g in groups]
            res = query_service.key_stats(target, encode_id("table", tid), enc_groups)
            return {g: res[i] for i, g in enumerate(groups)}

        def _mstats(pairs):
            enc_pairs = [(encode_id("field", a), encode_id("field", b)) for a, b in pairs]
            return query_service.match_stats(target, enc_pairs, samples=0)

        catalog_identify.identify_tables(
            src_uuid,
            open_table_uuids,
            key_stats_fn=_kstats,
            match_stats_fn=_mstats,
            actor_id=admin_acct.id,
        )
        confirm_all = _http(
            admin,
            "post",
            f"/admin/sources/{src_ref}/relations/confirm-verified",
            **{"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(confirm_all.status_code, 200, confirm_all.content)
        self.assertGreaterEqual(len(confirm_all.json()["confirmed_ids"]), 7)

        # 启用数据源
        act = _http(
            admin,
            "post",
            f"/admin/sources/{src_ref}/activate",
            **{"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(act.status_code, 200, act.content)
        self.assertEqual(act.json()["status"], "active")
        etag = act["ETag"]

        # 开放 7 张核心表给业务员林夏（AI 授权全部保持关闭！）
        policy_tables = [
            {
                "table_id": table_by_phys[n]["id"],
                "is_open": True,
                "allow_detail": True,
                "allow_sampling": True,
                "ai_visible": False,
                "open_field_ids": [f["id"] for f in table_by_phys[n]["fields"]],
                "ai_field_ids": [],
            }
            for n in _OPEN_TABLES
        ]
        pol = _http(
            admin,
            "put",
            f"/admin/sources/{src_ref}/access-policy",
            {
                "user_ids": [member_id],
                "tables": policy_tables,
                "dry_run": False,
                "ai_disclosure_acknowledged": False,
            },
            **{"X-CSRF-Token": csrf_a, "If-Match": etag},
        )
        self.assertEqual(pol.status_code, 200, pol.content)
        self.assertEqual(pol.json()["unready_tables"], [])
        self.assertEqual(pol.json()["unusable_relations"], [])

        # 4. 业务员查看目录：仅看到 7 张已开放表与已确认关系，不含其余 10 张未开放表
        cat_resp = _http(member, "get", f"/sources/{src_ref}/catalog")
        self.assertEqual(cat_resp.status_code, 200, cat_resp.content)
        cat_json = cat_resp.json()
        self.assertEqual(len(cat_json["tables"]), 7)
        self.assertTrue(all(t["ready"] for t in cat_json["tables"]))

        # 组装示例定义到当前真实目录编号的映射
        id_map: dict[str, str] = {
            "src_sales": src_ref,
            "st_sales_3": encode_id("structure", reg_struct.structure_id),
        }
        short_tables = {
            "tb_orders": "orders",
            "tb_payments": "payments",
            "tb_refunds": "refunds",
            "tb_stores": "stores",
            "tb_customers": "customers",
            "tb_cities": "cities",
            "tb_regions": "regions",
        }
        for short_t, phys_t in short_tables.items():
            id_map[short_t] = table_by_phys[phys_t]["id"]
        short_fields = {
            "fd_o_id": ("orders", "id"),
            "fd_o_store": ("orders", "store_id"),
            "fd_o_customer": ("orders", "customer_id"),
            "fd_o_channel": ("orders", "channel"),
            "fd_o_at": ("orders", "ordered_at"),
            "fd_o_status": ("orders", "status"),
            "fd_o_due": ("orders", "due_cents"),
            "fd_p_id": ("payments", "id"),
            "fd_p_order": ("payments", "order_id"),
            "fd_p_at": ("payments", "paid_at"),
            "fd_p_method": ("payments", "method"),
            "fd_p_status": ("payments", "status"),
            "fd_p_amount": ("payments", "amount_cents"),
            "fd_r_id": ("refunds", "id"),
            "fd_r_item": ("refunds", "item_id"),
            "fd_r_payment": ("refunds", "payment_id"),
            "fd_r_at": ("refunds", "refunded_at"),
            "fd_r_reason": ("refunds", "reason"),
            "fd_r_amount": ("refunds", "amount_cents"),
            "fd_s_id": ("stores", "id"),
            "fd_s_city": ("stores", "city_id"),
            "fd_s_name": ("stores", "name"),
            "fd_u_id": ("customers", "id"),
            "fd_u_city": ("customers", "city_id"),
            "fd_u_tier": ("customers", "tier"),
            "fd_c_id": ("cities", "id"),
            "fd_c_region": ("cities", "region_id"),
            "fd_c_name": ("cities", "name"),
            "fd_g_id": ("regions", "id"),
            "fd_g_name": ("regions", "name"),
        }
        for short_f, pair in short_fields.items():
            id_map[short_f] = field_by_phys[pair]["id"]

        rel_by_pair: dict[tuple[str, str], str] = {}
        for rel in cat_json["relations"]:
            if len(rel["keys"]) == 1:
                k = rel["keys"][0]
                rel_by_pair[(k["from_field"], k["to_field"])] = rel["id"]
        for short_r, (ft, ff, tt, tf) in _SAMPLE_REL_PAIRS.items():
            real_r = rel_by_pair.get((field_by_phys[(ft, ff)]["id"], field_by_phys[(tt, tf)]["id"]))
            self.assertIsNotNone(real_r, f"缺少已确认关系 {short_r}")
            id_map[short_r] = real_r

        analysis_raw = _remap_ids(sales_analysis().to_json(), id_map)
        # 清除文档示例中的伪确认，走真实确认口径接口
        for cal in analysis_raw["calibers"]:
            cal.pop("confirmed", None)
        page_raw = _remap_ids(sales_page().to_json(), id_map)
        inter_raw = _remap_ids(sales_interaction().to_json(), id_map)

        # 5. 建立看板与草稿（不触发 AI，直接写入手写三类定义）
        with atomic():
            board = boards_service.create_board(
                decode_id("user", member_id), src_uuid, f"销售经营分析_{engine}"
            )
            boards_service.write_draft(
                board.id,
                expected_revision=1,
                by="user",
                analysis=sales_analysis().model_validate(analysis_raw),
                page=sales_page().model_validate(page_raw),
                interaction=sales_interaction().model_validate(inter_raw),
            )
        board_ref = encode_id("board", board.id)

        # 6. 读取草稿、确认全部口径、预览四份计划取数核对并保存正式版本 V1
        draft_resp = _http(member, "get", f"/boards/{board_ref}/draft")
        self.assertEqual(draft_resp.status_code, 200, draft_resp.content)
        draft_data = draft_resp.json()
        draft_etag = draft_resp["ETag"]
        self.assertTrue(any(b["code"] == "CALIBER_UNCONFIRMED" for b in draft_data["blockers"]))

        for exp in draft_data["explanations"]:
            if not exp["confirmed"]:
                conf = _http(
                    member,
                    "post",
                    f"/boards/{board_ref}/draft/calibers/{exp['caliber_id']}/confirm",
                    {"basis_digest": exp["basis_digest"]},
                    **{"X-CSRF-Token": csrf_m, "If-Match": draft_etag},
                )
                self.assertEqual(conf.status_code, 200, conf.content)
                draft_etag = conf["ETag"]

        draft_resp2 = _http(member, "get", f"/boards/{board_ref}/draft")
        self.assertEqual(draft_resp2.status_code, 200)
        draft_rev = draft_resp2.json()["revision"]

        # 草稿预览取数（4 份计划全部核对通过）
        for pid in ("pl_sales", "pl_trend", "pl_refund_orders", "pl_order_detail"):
            q = _http(
                member,
                "post",
                f"/boards/{board_ref}/draft/plans/{pid}/data",
                {"params": {}, "purpose": "render"},
                **{"X-CSRF-Token": csrf_m},
            )
            self.assertEqual(q.status_code, 200, f"{engine}/{pid}: {q.content}")
            self.assertEqual(q.json()["verification"], "passed")

        # 保存正式版本 V1
        ver_resp = _http(
            member,
            "post",
            f"/boards/{board_ref}/versions",
            {"draft_revision": draft_rev, "preview_confirmed": True},
            **{"X-CSRF-Token": csrf_m, "Idempotency-Key": f"save-{engine}-{uuid4().hex[:12]}"},
        )
        self.assertEqual(ver_resp.status_code, 201, ver_resp.content)
        ver_ref = ver_resp.json()["version_id"]
        self.assertEqual(ver_resp.json()["version_no"], 1)

        # 7. 无模型无 Worker 重开、刷新、筛选候选值、区域筛选联动、明细下钻翻页与依据查看
        reopen = _http(member, "get", f"/versions/{ver_ref}")
        self.assertEqual(reopen.status_code, 200, reopen.content)
        self.assertEqual(reopen.json()["version_no"], 1)

        sales_q = _http(
            member,
            "post",
            f"/versions/{ver_ref}/plans/pl_sales/data",
            {"params": {}, "purpose": "render"},
            **{"X-CSRF-Token": csrf_m},
        )
        self.assertEqual(sales_q.status_code, 200, sales_q.content)
        sales_body = sales_q.json()
        self.assertEqual(sales_body["verification"], "passed")
        self.assertEqual(sales_body["totals"], [None, "2054115.87", 2310])
        by_region = {r[0]: (r[1], r[2]) for r in sales_body["rows"]}
        for region, (amt, cnt, _chk) in DECEMBER.items():
            self.assertEqual(by_region[region], (amt, cnt))

        # 筛选候选值
        members_resp = _http(member, "get", f"/versions/{ver_ref}/plans/pl_sales/members/pa_region")
        self.assertEqual(members_resp.status_code, 200, members_resp.content)
        self.assertEqual(set(members_resp.json()["items"]), set(DECEMBER.keys()))

        # 按区域筛选（华东）
        east_q = _http(
            member,
            "post",
            f"/versions/{ver_ref}/plans/pl_sales/data",
            {"params": {"pa_region": ["华东"]}, "purpose": "render"},
            **{"X-CSRF-Token": csrf_m},
        )
        self.assertEqual(east_q.status_code, 200, east_q.content)
        self.assertEqual(east_q.json()["totals"], [None, DECEMBER["华东"][0], DECEMBER["华东"][1]])

        # 下钻明细 + 稳定游标翻页
        drill1 = _http(
            member,
            "post",
            f"/versions/{ver_ref}/plans/pl_order_detail/data",
            {"params": {"pa_region": ["华东"]}, "page": {"size": 20}, "purpose": "drill"},
            **{"X-CSRF-Token": csrf_m},
        )
        self.assertEqual(drill1.status_code, 200, drill1.content)
        d1 = drill1.json()
        self.assertEqual(len(d1["rows"]), 20)
        self.assertIsNotNone(d1["next_cursor"])

        drill2 = _http(
            member,
            "post",
            f"/versions/{ver_ref}/plans/pl_order_detail/data",
            {
                "params": {"pa_region": ["华东"]},
                "page": {"size": 20, "cursor": d1["next_cursor"]},
                "purpose": "drill",
            },
            **{"X-CSRF-Token": csrf_m},
        )
        self.assertEqual(drill2.status_code, 200, drill2.content)
        d2 = drill2.json()
        self.assertEqual(len(d2["rows"]), 20)
        self.assertTrue({r[0] for r in d1["rows"]}.isdisjoint({r[0] for r in d2["rows"]}))

        # 执行依据与看板执行审计
        exec_id = sales_body["execution_id"]
        ev_resp = _http(member, "get", f"/executions/{exec_id}")
        self.assertEqual(ev_resp.status_code, 200, ev_resp.content)
        self.assertEqual(ev_resp.json()["process"], "web")
        self.assertEqual(ev_resp.json()["verification"], "passed")
        self.assertTrue(len(ev_resp.json()["checks"]) >= 4)

        audit_list = _http(member, "get", f"/boards/{board_ref}/executions")
        self.assertEqual(audit_list.status_code, 200, audit_list.content)
        self.assertGreaterEqual(len(audit_list.json()["items"]), 7)

        # 8. 只读分享：固定行范围仅华东、禁用明细
        share_resp = _http(
            member,
            "post",
            f"/boards/{board_ref}/share",
            {
                "version_id": ver_ref,
                "row_scope": [{"field": id_map["fd_g_name"], "in": ["华东"]}],
                "allow_detail": False,
                "expires_in_days": 7,
                "password": None,
                "theme": {"accent": "violet", "mode": "light"},
                "risk_acknowledged": True,
            },
            **{"X-CSRF-Token": csrf_m, "Idempotency-Key": f"share-{engine}-{uuid4().hex[:12]}"},
        )
        self.assertEqual(share_resp.status_code, 201, share_resp.content)
        share_id = share_resp.json()["share_id"]
        secret = share_resp.json()["url"].split("#k=")[1]

        guest = Client(enforce_csrf_checks=True)
        csrf_g = _http(guest, "get", "/session").json()["csrf_token"]
        gsess = _http(
            guest,
            "post",
            f"/share/{share_id}/session",
            {"secret": secret, "password": None},
            **{"X-CSRF-Token": csrf_g},
        )
        self.assertEqual(gsess.status_code, 200, gsess.content)
        gpage = _http(guest, "get", f"/share/{share_id}/page")
        self.assertEqual(gpage.status_code, 200, gpage.content)
        gdata = _http(
            guest,
            "post",
            f"/share/{share_id}/plans/pl_sales/data",
            {"params": {}, "purpose": "render"},
            **{"X-CSRF-Token": csrf_g},
        )
        self.assertEqual(gdata.status_code, 200, gdata.content)
        self.assertEqual(gdata.json()["rows"], [["华东", DECEMBER["华东"][0], DECEMBER["华东"][1]]])

        # 分享禁止明细
        gdetail = _http(
            guest,
            "post",
            f"/share/{share_id}/plans/pl_order_detail/data",
            {"params": {}, "purpose": "drill"},
            **{"X-CSRF-Token": csrf_g},
        )
        self.assertEqual(gdetail.status_code, 403, gdetail.content)
        self.assertEqual(gdetail.json()["code"], "ACCESS_REVOKED")

        # 9. 硬断言：全程 0 次模型调用、0 个 Worker 心跳、全部执行进程均为 web
        self.assertEqual(ModelCall.objects.count(), 0)
        self.assertEqual(rows("SELECT count(*) AS n FROM worker_heartbeat")[0]["n"], 0)
        self.assertEqual(
            rows("SELECT count(*) AS n FROM query_execution WHERE process <> 'web'")[0]["n"], 0
        )

    def test_pg_and_mysql_no_ai_closed_loop(self):
        engines = [e for e in enabled_samples() if e in ("pg", "my")]
        if not engines:
            raise unittest.SkipTest("未设置 TAO_SAMPLES=pg,my，跳过真实双库无 AI 闭环实测")
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for engine in engines:
                with self.subTest(engine=engine):
                    self._run_for_engine(engine)
                    # 子测试间隔清空，保证 PG 与 MySQL 互相独立断言
                    self._fixture_teardown()
