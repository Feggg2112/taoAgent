"""数据源接入（R-05 / T-04）后端测试：权限、CRUD、乐观锁、连接测试、结构读取与只读会话。

不设 ``TAO_SAMPLES`` 时仅运行平台库与模拟用例；设置 ``TAO_SAMPLES=pg,my``（或含 ``ms,doris``）
时自动附加真实样本库只读实测。密码始终从只读密码文件读取，绝不打印或写入日志断言。
"""

import json
import os
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import UUID, uuid4

import duckdb
import sqlalchemy as sa
from django.test import Client, SimpleTestCase, override_settings

from tao.accounts.models import UserAccount
from tao.audit.models import AuditLog
from tao.boards.models import Board, BoardVersion
from tao.catalog.models import CatalogField, CatalogTable, Relation
from tao.common.crypto import sha256_hex
from tao.common.db import execute, rows
from tao.common.errors import Problem
from tao.common.files import store
from tao.common.ids import decode_id, encode_id
from tao.common.passwords import hash_password
from tao.sharing.models import ShareLink
from tao.sources import drivers, engines, probe, service, snapshot, structure
from tao.sources.models import (
    DataSource,
    SourceConnection,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)
from tests.samples import KINDS, enabled_samples, sample_params
from tests.support import RealDbTestCase

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)
SECRET_DB_PASS = "TopSecret#DbPass2026!"


def make_user(login_name: str, role: str = "member", **fields) -> UserAccount:
    """创建一个平台测试账号。"""
    fields.setdefault("display_name", login_name)
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=DIGEST, role=role, **fields
    )


def send(client: Client, method: str, path: str, body=None, **headers):
    """向后端接口发送 JSON 请求。"""
    return getattr(client, method)(
        API + path,
        **({"data": body} if body is not None else {}),
        content_type="application/json",
        headers={"X-Real-IP": "10.0.0.1", **headers},
    )


def login_client(login_name: str) -> Client:
    """用指定账号登录并返回带会话 Cookie 的测试客户端。"""
    client = Client()
    resp = send(client, "post", "/session", {"login_name": login_name, "password": PASSWORD})
    assert resp.status_code == 200, resp.content
    return client


def db_payload(name: str = "销售主库", **overrides) -> dict:
    """构造一个合法的新建数据库平台来源请求体。"""
    conn = {
        "host": "source-gateway",
        "port": 25432,
        "database_name": "sales_lab",
        "schema_names": ["public"],
        "username": "analyst",
        "tls_mode": "disable",
        "password": SECRET_DB_PASS,
    }
    conn.update(overrides.pop("connection", {}))
    base = {
        "kind": "postgresql",
        "name": name,
        "timezone": "Asia/Shanghai",
        "max_concurrency": 4,
        "connection": conn,
    }
    base.update(overrides)
    return base


def attach_published_structure(source_id: UUID) -> StructureRevision:
    """为来源挂上一份已发布的结构快照，供启用前置条件测试使用。"""
    rev = StructureRevision.objects.create(
        source_id=source_id,
        revision_no=1,
        snapshot={"format": 1, "tables": []},
        fingerprint=str(uuid4()),
        status="published",
        published_at=rows("SELECT now() AS t")[0]["t"],
    )
    DataSource.objects.filter(id=source_id).update(current_structure_id=rev.id)
    return rev


def mark_connection_checked(
    source_id: UUID,
    *,
    read_only: bool | None = True,
    check_code: str | None = None,
    consistency: str = "transaction",
    server_version: str = "16.15",
) -> None:
    """直接写入连接测试状态，便于测试启用与替换连接清零逻辑。"""
    execute(
        """
        UPDATE source_connection
        SET server_version = %s,
            read_consistency = %s,
            is_read_only = %s,
            last_checked_at = now(),
            last_check_code = %s
        WHERE source_id = %s
        """,
        [server_version, consistency, read_only, check_code, source_id],
    )


class PureHelpersTests(SimpleTestCase):
    """不依赖平台库的纯逻辑检查：权限解析、驱动归类、方言与结构快照往返。"""

    def test_mysql_grant_parser(self):
        ro = [
            "GRANT USAGE ON *.* TO `analyst`@`%`",
            "GRANT SELECT, SHOW VIEW ON `sales_lab`.* TO `analyst`@`%`",
        ]
        self.assertTrue(probe._parse_mysql_grants(ro))
        self.assertFalse(
            probe._parse_mysql_grants([*ro, "GRANT INSERT ON `sales_lab`.* TO `analyst`@`%`"])
        )
        self.assertFalse(
            probe._parse_mysql_grants(["GRANT ALL PRIVILEGES ON `sales_lab`.* TO `root`@`%`"])
        )
        self.assertFalse(
            probe._parse_mysql_grants(
                ["GRANT SELECT ON `sales_lab`.* TO `analyst`@`%` WITH GRANT OPTION"]
            )
        )
        # 含未展开角色或空输出返回 None（PRIVILEGE_UNKNOWN）
        self.assertIsNone(probe._parse_mysql_grants([]))
        self.assertIsNone(probe._parse_mysql_grants(["GRANT `writer_role`@`%` TO `analyst`@`%`"]))

    def test_doris_grant_parser(self):
        cols = ["UserIdentity", "GlobalPrivs", "DatabasePrivs", "WorkloadGroupPrivs"]
        ro_rows = [("'analyst'@'%'", None, "internal.sales_lab: Select_priv", "normal: Usage_priv")]
        self.assertTrue(probe._parse_doris_grants(cols, ro_rows))

        writable_rows = [("'writer'@'%'", None, "internal.sales_lab: Select_priv, Load_priv", None)]
        self.assertFalse(probe._parse_doris_grants(cols, writable_rows))

        admin_rows = [("'root'@'%'", "Admin_priv", None, None)]
        self.assertFalse(probe._parse_doris_grants(cols, admin_rows))
        self.assertIsNone(probe._parse_doris_grants(cols, []))

    def test_compile_dialect_all_kinds(self):
        for kind in ("postgresql", "mysql", "sqlserver", "doris", "excel", "csv"):
            d = engines.compile_dialect(kind)
            self.assertIsInstance(d, sa.engine.Dialect)
        self.assertEqual(engines.compile_dialect("csv").paramstyle, "numeric_dollar")
        with self.assertRaises(ValueError):
            engines.compile_dialect("sqlite")

    def test_target_repr_hides_password(self):
        t = drivers.Target("postgresql", "db", 5432, "sales", "u", SECRET_DB_PASS)
        self.assertNotIn(SECRET_DB_PASS, repr(t))
        ci = service.ConnectionInput("db", 5432, "sales", [], "u", "disable", SECRET_DB_PASS)
        self.assertNotIn(SECRET_DB_PASS, repr(ci))

    def test_driver_query_failure_classification(self):
        class _PgErr(Exception):
            def __init__(self, sqlstate: str):
                self.sqlstate = sqlstate
                super().__init__("sensitive sql text")

        class _MyErr(Exception):
            def __init__(self, errno: int, msg: str = "secret"):
                super().__init__(errno, msg)

        self.assertEqual(drivers.query_failure("postgresql", _PgErr("57014")), "timeout")
        self.assertEqual(drivers.query_failure("postgresql", _PgErr("42703")), "structure")
        self.assertEqual(drivers.query_failure("postgresql", _PgErr("08006")), "other")
        self.assertEqual(drivers.query_failure("mysql", _MyErr(3024)), "timeout")
        self.assertEqual(drivers.query_failure("mysql", _MyErr(1317)), "timeout")
        self.assertEqual(drivers.query_failure("mysql", _MyErr(1146)), "structure")
        self.assertEqual(drivers.query_failure("sqlserver", _PgErr("HYT00")), "timeout")
        self.assertEqual(drivers.query_failure("sqlserver", _PgErr("42S02")), "structure")
        self.assertEqual(drivers.query_failure("doris", _MyErr(1105, "Execute timeout")), "timeout")
        self.assertEqual(
            drivers.query_failure("doris", _MyErr(1105, "Unknown column 'x'")), "structure"
        )

    def test_snapshot_dump_and_load_roundtrip(self):
        t_id, f_id = uuid4(), uuid4()
        raw = structure.RawStructure(
            tables=(
                structure.RawTable(
                    schema="public",
                    name="orders",
                    display_name="订单",
                    comment="订单表",
                    primary_key=("id",),
                    unique_keys=(("code",),),
                    foreign_keys=(
                        structure.RawForeignKey(("store_id",), "public", "stores", ("id",)),
                    ),
                    fields=(
                        structure.RawField(
                            name="id",
                            data_type="integer",
                            physical_type="bigint",
                            nullable=False,
                        ),
                    ),
                ),
            )
        )
        dumped = snapshot.dump(raw, table_id=lambda _: t_id, field_id=lambda _t, _f: f_id)
        self.assertEqual(dumped["format"], 1)
        self.assertEqual(dumped["tables"][0]["fields"][0]["position"], 1)
        loaded = snapshot.load(dumped)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].id, t_id)
        self.assertEqual(loaded[0].fields[0].id, f_id)
        self.assertEqual(loaded[0].raw.display_name, "订单")
        self.assertEqual(loaded[0].raw.primary_key, ("id",))


class PlatformSourceApiTests(RealDbTestCase):
    """平台数据库来源 10 个路由的权限、幂等、乐观锁、维护、影响与删除测试。"""

    def setUp(self):
        self.admin = make_user("boss", "admin", display_name="周岩")
        self.member = make_user("linxia", "member", display_name="林夏")
        self.disabled = make_user("zhouning", "member", display_name="周宁", is_active=False)
        self.client = login_client("boss")
        self.member_client = login_client("linxia")

    def create_db(self, name: str = "销售主库", idem: str | None = None, **overrides):
        key = idem or f"idem-{uuid4().hex[:12]}"
        return send(
            self.client,
            "post",
            "/admin/sources",
            db_payload(name, **overrides),
            **{"Idempotency-Key": key},
        )

    def test_auth_401_and_403_across_all_ten_routes(self):
        created = self.create_db()
        self.assertEqual(created.status_code, 201, created.content)
        sid = created.json()["id"]
        anon = Client()
        cases = [
            ("get", "/admin/sources", None, {}),
            ("post", "/admin/sources", db_payload("另一库"), {"Idempotency-Key": "idem-auth-0001"}),
            ("get", f"/admin/sources/{sid}", None, {}),
            ("patch", f"/admin/sources/{sid}", {"name": "改名"}, {"If-Match": '"1"'}),
            ("delete", f"/admin/sources/{sid}", None, {}),
            (
                "put",
                f"/admin/sources/{sid}/connection",
                db_payload()["connection"],
                {"If-Match": '"1"'},
            ),
            ("post", f"/admin/sources/{sid}/connection-tests", None, {}),
            ("post", f"/admin/sources/{sid}/activate", None, {}),
            ("post", f"/admin/sources/{sid}/maintenance", None, {}),
            ("get", f"/admin/sources/{sid}/impact", None, {}),
        ]
        for method, path, body, hdrs in cases:
            self.assertEqual(send(anon, method, path, body, **hdrs).status_code, 401, path)
            self.assertEqual(
                send(self.member_client, method, path, body, **hdrs).status_code, 403, path
            )

    def test_personal_file_hidden_from_admin_source_routes(self):
        personal = DataSource.objects.create(
            name="我的台账",
            kind="csv",
            scope="personal",
            owner_id=self.admin.id,
            created_id=self.admin.id,
        )
        pid = encode_id("source", personal.id)
        listed = send(self.client, "get", "/admin/sources")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["items"], [])

        self.assertEqual(send(self.client, "get", f"/admin/sources/{pid}").status_code, 404)
        self.assertEqual(
            send(
                self.client, "patch", f"/admin/sources/{pid}", {"name": "x"}, **{"If-Match": '"1"'}
            ).status_code,
            404,
        )
        self.assertEqual(send(self.client, "delete", f"/admin/sources/{pid}").status_code, 404)
        self.assertEqual(send(self.client, "get", f"/admin/sources/{pid}/impact").status_code, 404)
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{pid}/activate").status_code, 404
        )
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{pid}/maintenance").status_code, 404
        )
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{pid}/connection-tests").status_code, 404
        )
        self.assertEqual(send(self.client, "get", "/admin/sources/bad_id").status_code, 404)

    def test_create_idempotency_secret_protection_and_duplicate_name(self):
        key = "idem-create-0001"
        first = self.create_db("经营主库", idem=key)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first["ETag"], '"1"')
        body = first.json()
        self.assertEqual(body["status"], "draft")
        self.assertEqual(body["model_data_level"], "none")
        self.assertTrue(body["connection"]["password_set"])
        self.assertEqual(body["connection"]["consistency"], "unknown")
        # 密码绝不出现在响应、审计日志和幂等表里
        self.assertNotIn(SECRET_DB_PASS, first.content.decode())
        audit_row = AuditLog.objects.get(action="source.create")
        self.assertNotIn(SECRET_DB_PASS, json.dumps(audit_row.detail, ensure_ascii=False))
        idem_rows = rows("SELECT request_hash, response FROM idempotency_record")
        self.assertEqual(len(idem_rows), 1)
        self.assertNotIn(SECRET_DB_PASS, json.dumps(idem_rows, ensure_ascii=False))

        # 密文绑定来源编号作 AAD：换到别的来源会解密失败
        sid = decode_id("source", body["id"])
        conn = SourceConnection.objects.get(source_id=sid)
        self.assertNotIn(SECRET_DB_PASS.encode(), bytes(conn.secret_ciphertext))
        self.assertEqual(drivers.unseal_password(conn), SECRET_DB_PASS)
        fake_conn = SourceConnection(
            source_id=uuid4(),
            secret_ciphertext=conn.secret_ciphertext,
            secret_nonce=conn.secret_nonce,
            key_version=conn.key_version,
        )
        with self.assertRaises(Problem) as caught:
            drivers.unseal_password(fake_conn)
        self.assertEqual(caught.exception.code, "SOURCE_UNAVAILABLE")

        # 幂等重放：相同键和正文返回同样来源，不新增记录也不多写审计
        replay = self.create_db("经营主库", idem=key)
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay.json()["id"], body["id"])
        self.assertEqual(DataSource.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="source.create").count(), 1)

        # 相同幂等键但密码不同 → 422 IDEMPOTENCY_MISMATCH
        diff_pass = self.create_db(
            "经营主库", idem=key, connection={"password": "AnotherSecret#999"}
        )
        self.assertEqual(diff_pass.status_code, 422)
        self.assertEqual(diff_pass.json()["code"], "IDEMPOTENCY_MISMATCH")

        # 不同幂等键但重名 → 409 STATE_CONFLICT
        dup = self.create_db("经营主库", idem="idem-create-0002")
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.json()["code"], "STATE_CONFLICT")

        # 平台文件来源也可以创建，且不带 connection
        file_src = send(
            self.client,
            "post",
            "/admin/sources",
            {"kind": "excel", "name": "月度台账", "timezone": "Asia/Shanghai"},
            **{"Idempotency-Key": "idem-create-file1"},
        )
        self.assertEqual(file_src.status_code, 201, file_src.content)
        self.assertIsNone(file_src.json()["connection"])
        self.assertIsNone(file_src.json()["read_consistency"])

        # 文件来源不支持连接替换和连接测试（409）
        fid = file_src.json()["id"]
        self.assertEqual(
            send(
                self.client,
                "put",
                f"/admin/sources/{fid}/connection",
                db_payload()["connection"],
                **{"If-Match": '"1"'},
            ).status_code,
            409,
        )
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{fid}/connection-tests").status_code, 409
        )

    def test_update_optimistic_lock_timeout_and_ai_scope_epoch(self):
        src_a = self.create_db("库A").json()
        self.create_db("库B")
        sid = src_a["id"]
        uuid_a = decode_id("source", sid)

        # 缺少 If-Match → 428；错误修订号 → 412
        self.assertEqual(
            send(self.client, "patch", f"/admin/sources/{sid}", {"name": "新A"}).status_code, 428
        )
        stale = send(
            self.client,
            "patch",
            f"/admin/sources/{sid}",
            {"name": "新A"},
            **{"If-Match": '"99"'},
        )
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(stale.json()["details"]["current_revision"], 1)

        # 超时超过 30 秒 → 422
        self.assertEqual(
            send(
                self.client,
                "patch",
                f"/admin/sources/{sid}",
                {"timeout_ms": 30001},
                **{"If-Match": '"1"'},
            ).status_code,
            422,
        )
        # 重名 → 409
        self.assertEqual(
            send(
                self.client,
                "patch",
                f"/admin/sources/{sid}",
                {"name": "库B"},
                **{"If-Match": '"1"'},
            ).status_code,
            409,
        )

        # 开启 aggregates 不增 ai_scope_epoch；收回时 ai_scope_epoch + 1
        up1 = send(
            self.client,
            "patch",
            f"/admin/sources/{sid}",
            {
                "name": "库A改名",
                "timezone": "UTC",
                "max_concurrency": 8,
                "timeout_ms": 20000,
                "model_data_level": "aggregates",
            },
            **{"If-Match": '"1"'},
        )
        self.assertEqual(up1.status_code, 200, up1.content)
        self.assertEqual(up1["ETag"], '"2"')
        self.assertEqual(up1.json()["timeout_ms"], 20000)
        self.assertEqual(DataSource.objects.get(id=uuid_a).ai_scope_epoch, 1)

        up2 = send(
            self.client,
            "patch",
            f"/admin/sources/{sid}",
            {"model_data_level": "none"},
            **{"If-Match": '"2"'},
        )
        self.assertEqual(up2.status_code, 200, up2.content)
        self.assertEqual(up2["ETag"], '"3"')
        self.assertEqual(DataSource.objects.get(id=uuid_a).ai_scope_epoch, 2)

    def test_replace_connection_password_retention_and_check_reset(self):
        created = self.create_db("连接替换库").json()
        sid = created["id"]
        uuid_s = decode_id("source", sid)
        mark_connection_checked(uuid_s, read_only=True, check_code=None, consistency="transaction")

        # 缺少 If-Match → 428；旧 ETag → 412
        base_conn = {
            "host": "source-gateway",
            "port": 25432,
            "database_name": "sales_lab_v2",
            "schema_names": ["public"],
            "username": "analyst",
            "tls_mode": "require",
        }
        self.assertEqual(
            send(self.client, "put", f"/admin/sources/{sid}/connection", base_conn).status_code,
            428,
        )
        self.assertEqual(
            send(
                self.client,
                "put",
                f"/admin/sources/{sid}/connection",
                base_conn,
                **{"If-Match": '"9"'},
            ).status_code,
            412,
        )

        # 主机/端口/账号未变，不传密码 → 沿用原密码，且清空测试结论
        kept = send(
            self.client,
            "put",
            f"/admin/sources/{sid}/connection",
            base_conn,
            **{"If-Match": '"1"'},
        )
        self.assertEqual(kept.status_code, 200, kept.content)
        self.assertEqual(kept["ETag"], '"2"')
        body = kept.json()
        self.assertTrue(body["password_set"])
        self.assertIsNone(body["server_version"])
        self.assertIsNone(body["read_only"])
        self.assertEqual(body["consistency"], "unknown")
        self.assertIsNone(body["checked_at"])
        self.assertIsNone(body["check_code"])
        self.assertEqual(
            drivers.unseal_password(SourceConnection.objects.get(source_id=uuid_s)), SECRET_DB_PASS
        )

        # 主机、端口或账号任一变化时不带密码 → 422
        for change in ({"host": "other-host"}, {"port": 25433}, {"username": "other_user"}):
            resp = send(
                self.client,
                "put",
                f"/admin/sources/{sid}/connection",
                {**base_conn, **change},
                **{"If-Match": '"2"'},
            )
            self.assertEqual(resp.status_code, 422, change)

        # 带新密码更换主机 → 200 且新密码生效
        new_pass = "NewSecret#2027!"
        replaced = send(
            self.client,
            "put",
            f"/admin/sources/{sid}/connection",
            {**base_conn, "host": "new-gateway", "password": new_pass},
            **{"If-Match": '"2"'},
        )
        self.assertEqual(replaced.status_code, 200, replaced.content)
        self.assertEqual(replaced["ETag"], '"3"')
        self.assertNotIn(new_pass, replaced.content.decode())
        self.assertEqual(
            drivers.unseal_password(SourceConnection.objects.get(source_id=uuid_s)), new_pass
        )

    def test_activate_preconditions_maintenance_resume_and_writable_block(self):
        created = self.create_db("流转库").json()
        sid = created["id"]
        uuid_s = decode_id("source", sid)

        # draft 不能进入维护
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{sid}/maintenance").status_code, 409
        )
        # 没有结构不能启用
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{sid}/activate").status_code, 409
        )

        attach_published_structure(uuid_s)
        # 未测试连接不能启用
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{sid}/activate").status_code, 409
        )

        # 模拟连接测试返回可写账号（直接模拟底层权限查询返回可写）→ 200 ok=False NOT_READ_ONLY，随后启用被 409 拒绝
        fake_probe_conn = mock.MagicMock()
        fake_probe_conn.__enter__.return_value = fake_probe_conn
        fake_probe_conn.exec_driver_sql.return_value.scalar.return_value = "16.15"
        fake_probe_engine = mock.Mock()
        fake_probe_engine.connect.return_value = fake_probe_conn
        with (
            mock.patch("tao.sources.drivers.make_engine", return_value=fake_probe_engine),
            mock.patch("tao.sources.probe._check_pg_readonly", return_value=(False, [])),
        ):
            tested = send(self.client, "post", f"/admin/sources/{sid}/connection-tests")
        self.assertEqual(tested.status_code, 200, tested.content)
        self.assertFalse(tested.json()["ok"])
        self.assertFalse(tested.json()["read_only"])
        self.assertEqual(tested.json()["code"], "NOT_READ_ONLY")
        self.assertEqual(
            send(self.client, "post", f"/admin/sources/{sid}/activate").status_code, 409
        )

        # 模拟测试通过（只读）→ 启用成功
        ro_res = probe.ProbeResult(
            ok=True,
            server_version="16.15",
            read_only=True,
            consistency="transaction",
            warnings=[],
        )
        with mock.patch("tao.sources.probe.probe_target", return_value=ro_res):
            tested_ok = send(self.client, "post", f"/admin/sources/{sid}/connection-tests")
        self.assertEqual(tested_ok.status_code, 200)
        self.assertTrue(tested_ok.json()["ok"])

        # 准备授权与分享，验证进入维护/恢复期间不改授权和分享
        execute(
            "INSERT INTO source_grant (source_id, user_id, granted_by) VALUES (%s, %s, %s)",
            [uuid_s, self.member.id, self.admin.id],
        )
        act1 = send(self.client, "post", f"/admin/sources/{sid}/activate")
        self.assertEqual(act1.status_code, 200, act1.content)
        self.assertEqual(act1.json()["status"], "active")
        epoch_active = DataSource.objects.get(id=uuid_s).grant_epoch

        # 重复启用幂等，不增 grant_epoch，不重复审计
        act2 = send(self.client, "post", f"/admin/sources/{sid}/activate")
        self.assertEqual(act2.status_code, 200)
        self.assertEqual(DataSource.objects.get(id=uuid_s).grant_epoch, epoch_active)
        self.assertEqual(AuditLog.objects.filter(action="source.activate").count(), 1)

        # 进入维护：grant_epoch + 1，不删授权
        m1 = send(self.client, "post", f"/admin/sources/{sid}/maintenance")
        self.assertEqual(m1.status_code, 200, m1.content)
        self.assertEqual(m1.json()["status"], "maintenance")
        self.assertEqual(DataSource.objects.get(id=uuid_s).grant_epoch, epoch_active + 1)
        # 重复进入维护幂等
        m2 = send(self.client, "post", f"/admin/sources/{sid}/maintenance")
        self.assertEqual(m2.status_code, 200)
        self.assertEqual(DataSource.objects.get(id=uuid_s).grant_epoch, epoch_active + 1)
        self.assertEqual(AuditLog.objects.filter(action="source.maintenance").count(), 1)

        # 结束维护恢复：grant_epoch 再 + 1，授权保持不变
        resumed = send(self.client, "post", f"/admin/sources/{sid}/activate")
        self.assertEqual(resumed.status_code, 200, resumed.content)
        self.assertEqual(resumed.json()["status"], "active")
        self.assertEqual(DataSource.objects.get(id=uuid_s).grant_epoch, epoch_active + 2)
        self.assertEqual(AuditLog.objects.filter(action="source.end_maintenance").count(), 1)
        self.assertEqual(
            rows(
                "SELECT count(*) AS n FROM source_grant WHERE source_id = %s AND revoked_at IS NULL",
                [uuid_s],
            )[0]["n"],
            1,
        )

    def test_detail_stats_list_pagination_impact_and_delete_protection(self):
        s1 = self.create_db("统计库1").json()
        s2 = self.create_db("统计库2").json()
        u1 = decode_id("source", s1["id"])
        rev = attach_published_structure(u1)
        mark_connection_checked(u1)
        DataSource.objects.filter(id=u1).update(status="active")

        # 增加待处理结构、开放表、AI 表、待确认关系、授权（含停用用户）和看板/分享
        StructureRevision.objects.create(
            source_id=u1,
            revision_no=2,
            snapshot={"format": 1, "tables": []},
            fingerprint=str(uuid4()),
            status="pending",
        )
        t1 = CatalogTable.objects.create(
            source_id=u1,
            physical_schema="public",
            physical_name="orders",
            display_name="订单",
            is_open=True,
            ai_visible=True,
        )
        t2 = CatalogTable.objects.create(
            source_id=u1,
            physical_schema="public",
            physical_name="stores",
            display_name="门店",
            is_open=False,
            ai_visible=False,
        )
        CatalogField.objects.create(
            table_id=t1.id,
            physical_name="id",
            display_name="订单号",
            position=1,
            data_type="integer",
            physical_type="bigint",
            is_open=True,
            ai_visible=True,
        )
        Relation.objects.create(
            source_id=u1,
            from_table_id=t1.id,
            to_table_id=t2.id,
            origin="inferred",
        )
        execute(
            "INSERT INTO source_grant (source_id, user_id, granted_by) VALUES (%s, %s, %s), (%s, %s, %s)",
            [u1, self.member.id, self.admin.id, u1, self.disabled.id, self.admin.id],
        )

        # 活跃看板 + 版本 + 分享，以及一个已归档看板 + 版本 + 分享
        b_live = Board.objects.create(owner_id=self.member.id, source_id=u1, title="活看板")
        v_live = BoardVersion.objects.create(
            board_id=b_live.id,
            version_no=1,
            source_id=u1,
            structure_id=rev.id,
            analysis={},
            page={},
            interaction={},
            content_hash="h1",
            created_id=self.member.id,
        )
        ShareLink.objects.create(
            board_id=b_live.id,
            version_id=v_live.id,
            created_id=self.member.id,
            secret_hash=os.urandom(32),
            secret_ciphertext=b"c",
            secret_nonce=b"n",
            key_version="k1",
            theme_accent="violet",
            theme_mode="light",
        )
        b_arch = Board.objects.create(owner_id=self.disabled.id, source_id=u1, title="归档看板")
        v_arch = BoardVersion.objects.create(
            board_id=b_arch.id,
            version_no=1,
            source_id=u1,
            structure_id=rev.id,
            analysis={},
            page={},
            interaction={},
            content_hash="h2",
            created_id=self.disabled.id,
        )
        ShareLink.objects.create(
            board_id=b_arch.id,
            version_id=v_arch.id,
            created_id=self.disabled.id,
            secret_hash=os.urandom(32),
            secret_ciphertext=b"c",
            secret_nonce=b"n",
            key_version="k1",
            theme_accent="violet",
            theme_mode="light",
        )
        execute("UPDATE board SET archived_at = now() WHERE id = %s", [b_arch.id])

        # 详情校验
        detail_resp = send(self.client, "get", f"/admin/sources/{s1['id']}")
        self.assertEqual(detail_resp.status_code, 200, detail_resp.content)
        self.assertEqual(detail_resp["ETag"], '"1"')
        d = detail_resp.json()
        self.assertEqual(d["open_tables"], 1)
        self.assertEqual(d["granted_users"], 2)
        self.assertTrue(d["ai_enabled"])
        self.assertEqual(d["pending_relations"], 1)
        self.assertEqual(d["current_structure"]["structure_no"], 1)
        self.assertEqual(d["pending_structure"]["structure_no"], 2)
        grants_by_login = {g["login_name"]: g for g in d["grants"]}
        self.assertEqual(grants_by_login["linxia"]["active_shares"], 1)
        self.assertTrue(grants_by_login["linxia"]["is_active"])
        self.assertFalse(grants_by_login["zhouning"]["is_active"])
        self.assertEqual(grants_by_login["zhouning"]["active_shares"], 0)

        # 列表分页
        p1 = send(self.client, "get", "/admin/sources?limit=1")
        self.assertEqual(p1.status_code, 200)
        self.assertEqual(len(p1.json()["items"]), 1)
        cur = p1.json()["next_cursor"]
        self.assertIsNotNone(cur)
        p2 = send(self.client, "get", f"/admin/sources?limit=1&cursor={cur}")
        self.assertEqual(p2.status_code, 200)
        self.assertIsNone(p2.json()["next_cursor"])
        self.assertEqual(
            {p1.json()["items"][0]["id"], p2.json()["items"][0]["id"]},
            {s1["id"], s2["id"]},
        )

        # 影响统计：含归档看板（2 看板、2 版本、1 有效分享）
        impact = send(self.client, "get", f"/admin/sources/{s1['id']}/impact")
        self.assertEqual(impact.status_code, 200)
        self.assertEqual(impact.json(), {"boards": 2, "versions": 2, "shares": 1})

        # 有看板引用不能删（即使只剩已归档看板也不允许删）
        self.assertEqual(send(self.client, "delete", f"/admin/sources/{s1['id']}").status_code, 409)
        execute("DELETE FROM share_link WHERE board_id = %s", [b_live.id])
        execute("DELETE FROM board_version WHERE board_id = %s", [b_live.id])
        execute("DELETE FROM board WHERE id = %s", [b_live.id])
        # 此时只剩已归档的 b_arch，依然返回 409
        self.assertEqual(send(self.client, "delete", f"/admin/sources/{s1['id']}").status_code, 409)

        # 无引用的 s2 可以删除，删除后 404 且同名可重建
        u2 = decode_id("source", s2["id"])
        deleted = send(self.client, "delete", f"/admin/sources/{s2['id']}")
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(SourceConnection.objects.filter(source_id=u2).exists())
        self.assertEqual(send(self.client, "get", f"/admin/sources/{s2['id']}").status_code, 404)
        recreated = self.create_db("统计库2")
        self.assertEqual(recreated.status_code, 201)


class EnginesSessionTests(RealDbTestCase):
    """会话管理、一致性判断、超限/超时归类与受限 DuckDB 文件会话测试。"""

    def setUp(self):
        self.admin = make_user("boss", "admin")

    def _make_pg_source(self, consistency_val: str = "transaction") -> DataSource:
        src = DataSource.objects.create(
            name=f"pg-{uuid4().hex[:6]}",
            kind="postgresql",
            scope="platform",
            created_id=self.admin.id,
        )
        sealed = drivers.seal_password(src.id, SECRET_DB_PASS)
        SourceConnection.objects.create(
            source_id=src.id,
            host="127.0.0.1",
            port=5432,
            database_name="sales_lab",
            schema_names=["public"],
            username="analyst",
            secret_ciphertext=sealed.ciphertext,
            secret_nonce=sealed.nonce,
            key_version=sealed.key_version,
            tls_mode="disable",
            read_consistency=consistency_val,
        )
        return src

    def test_consistency_respects_force_live_setting(self):
        pg = self._make_pg_source("transaction")
        doris = self._make_pg_source("statement")
        unknown = self._make_pg_source("unknown")
        csv_src = DataSource.objects.create(
            name="文件来源", kind="csv", scope="platform", created_id=self.admin.id
        )
        self.assertEqual(engines.consistency(pg.id), "transaction")
        self.assertEqual(engines.consistency(doris.id), "statement")
        self.assertEqual(engines.consistency(unknown.id), "live")
        self.assertEqual(engines.consistency(csv_src.id), "file")

        with override_settings(TAO_FORCE_LIVE_READ=True):
            self.assertEqual(engines.consistency(pg.id), "live")
            self.assertEqual(engines.consistency(doris.id), "live")
            self.assertEqual(engines.consistency(csv_src.id), "file")

    def test_db_session_max_rows_and_timeout_classification(self):
        src = self._make_pg_source()

        class _FakeResult:
            def __init__(self, data):
                self._data = data
                self.closed = False

            def fetchmany(self, n):
                return self._data[:n]

            def close(self):
                self.closed = True

        class _FakeTimeoutErr(Exception):
            sqlstate = "57014"

            def __str__(self):
                return "canceling statement due to statement timeout on secret_table"

        class _FakeConn:
            def __init__(self, behavior):
                self._behavior = behavior
                self.connection = SimpleNamespace(driver_connection=mock.Mock())
                self.invalidated = False
                self.closed = False

            def execution_options(self, **kw):
                return self

            def exec_driver_sql(self, sql):
                return mock.Mock(scalar=lambda: 1)

            def execute(self, stmt):
                if self._behavior == "too_many":
                    return _FakeResult([(1,), (2,), (3,), (4,)])
                if self._behavior == "timeout":
                    raise _FakeTimeoutErr()
                if self._behavior == "broken":
                    raise RuntimeError("socket reset host=secret password=xyz")
                return _FakeResult([(1,), (2,)])

            def rollback(self):
                pass

            def invalidate(self):
                self.invalidated = True

            def close(self):
                self.closed = True

        for behavior, expected_code in (
            ("too_many", "RESULT_TOO_LARGE"),
            ("timeout", "QUERY_TIMEOUT"),
            ("broken", "SOURCE_UNAVAILABLE"),
        ):
            fake_conn = _FakeConn(behavior)
            fake_engine = mock.Mock()
            fake_engine.connect.return_value = fake_conn
            with (
                mock.patch("tao.sources.engines._pooled_engine", return_value=fake_engine),
                mock.patch("sqlalchemy.event.listen"),
                mock.patch("sqlalchemy.event.remove"),
                self.assertRaises(Problem) as caught,
                engines.open_session(src.id, mode="snapshot", timeout_ms=2000) as sess,
            ):
                sess.fetch(sa.select(sa.literal(1)), max_rows=3)
            self.assertEqual(caught.exception.code, expected_code)
            self.assertNotIn("secret", caught.exception.detail)
            self.assertTrue(fake_conn.closed)

    def test_duckdb_file_session_sandbox_and_integrity(self):
        fs = store()
        raw_key = fs.new_key(".csv")
        parsed_key = fs.new_key(".parquet")
        raw_path = fs.prepare_final(raw_key)
        raw_bytes = b"id,region,amount\n1,east,100\n2,west,200\n3,east,300\n"
        raw_path.write_bytes(raw_bytes)
        parsed_path = fs.prepare_final(parsed_key)
        other_path = fs.prepare_final(fs.new_key(".parquet"))

        tmp = duckdb.connect(":memory:")
        tmp.execute(
            f"COPY (SELECT 1 AS id, '华东' AS region, 100::DECIMAL(18,2) AS amount "
            f"UNION ALL SELECT 2, '华南', 200::DECIMAL(18,2) "
            f"UNION ALL SELECT 3, '华东', 300::DECIMAL(18,2)) "
            f"TO '{parsed_path}' (FORMAT PARQUET)"
        )
        tmp.execute(f"COPY (SELECT 999 AS secret) TO '{other_path}' (FORMAT PARQUET)")
        tmp.close()

        src = DataSource.objects.create(
            name="CSV测试", kind="csv", scope="platform", created_id=self.admin.id
        )
        rev = StructureRevision.objects.create(
            source_id=src.id,
            revision_no=1,
            snapshot={
                "format": 1,
                "tables": [
                    {
                        "id": None,
                        "schema": "",
                        "name": "data",
                        "display_name": "测试",
                        "comment": None,
                        "primary_key": [],
                        "unique_keys": [],
                        "foreign_keys": [],
                        "fields": [],
                    }
                ],
            },
            fingerprint=str(uuid4()),
            status="published",
            published_at=rows("SELECT now() AS t")[0]["t"],
        )
        fv = SourceFileVersion.objects.create(
            source_id=src.id,
            version_no=1,
            original_name="sales.csv",
            format="csv",
            size_bytes=len(raw_bytes),
            sha256=sha256_hex(raw_bytes),
            structure_id=rev.id,
            status="ready",
            uploaded_id=self.admin.id,
        )
        SourceFileContent.objects.create(
            file_version_id=fv.id, storage_key=raw_key, parsed_key=parsed_key
        )

        tbl = sa.table("data", sa.column("id"), sa.column("region"), sa.column("amount"))
        with engines.open_session(
            src.id, mode="file", timeout_ms=5000, file_version_id=fv.id
        ) as sess:
            got = sess.fetch(
                sa.select(tbl.c.region, sa.func.sum(tbl.c.amount))
                .where(tbl.c.region.in_(["华东", "华南"]))
                .group_by(tbl.c.region)
                .order_by(tbl.c.region),
                max_rows=10,
            )
            self.assertEqual(len(got), 2)
            # 超过 max_rows 触发 RESULT_TOO_LARGE
            with self.assertRaises(Problem) as too_many:
                sess.fetch(sa.select(tbl.c.id), max_rows=2)
            self.assertEqual(too_many.exception.code, "RESULT_TOO_LARGE")
            # 越权读取旁边的文件必须被 DuckDB 沙箱拦截
            with self.assertRaises(Problem) as blocked:
                sess.fetch(sa.text(f"SELECT * FROM read_parquet('{other_path}')"), max_rows=10)
            self.assertEqual(blocked.exception.code, "SOURCE_UNAVAILABLE")

        # 摘要被篡改后拒绝打开会话
        Path(raw_path).write_bytes(b"tampered")
        with (
            self.assertRaises(Problem) as bad_hash,
            engines.open_session(src.id, mode="file", timeout_ms=5000, file_version_id=fv.id),
        ):
            pass
        self.assertEqual(bad_hash.exception.code, "SOURCE_UNAVAILABLE")


@unittest.skipUnless(enabled_samples(), "未设置 TAO_SAMPLES，跳过真实样本库测试")
class RealSampleDatabasesTests(RealDbTestCase):
    """针对真实样本库（由 ``TAO_SAMPLES`` 控制）的端到端只读实测。"""

    def setUp(self):
        self.admin = make_user("boss", "admin", display_name="周岩")
        self.client = login_client("boss")

    def test_probe_structure_and_session_on_enabled_samples(self):
        expected_consistency = {
            "pg": "transaction",
            "my": "transaction",
            "ms": "live",
            "doris": "statement",
        }
        for eng in enabled_samples():
            with self.subTest(engine=eng):
                params = sample_params(eng)
                kind = KINDS[eng]
                created = send(
                    self.client,
                    "post",
                    "/admin/sources",
                    {
                        "kind": kind,
                        "name": f"样本_{eng}",
                        "timezone": "Asia/Shanghai",
                        "max_concurrency": 4,
                        "connection": params,
                    },
                    **{"Idempotency-Key": f"idem-sample-{eng}-01"},
                )
                self.assertEqual(created.status_code, 201, created.content)
                sid_str = created.json()["id"]
                sid = decode_id("source", sid_str)

                # 1. 连接测试：只读=True、版本、一致性与警告
                tested = send(self.client, "post", f"/admin/sources/{sid_str}/connection-tests")
                self.assertEqual(tested.status_code, 200, tested.content)
                res = tested.json()
                self.assertTrue(res["ok"], res)
                self.assertTrue(res["read_only"])
                self.assertTrue(res["server_version"])
                self.assertIsNone(res["code"])
                self.assertEqual(res["consistency"], expected_consistency[eng])
                if eng == "ms":
                    self.assertTrue(res["warnings"])

                conn_row = SourceConnection.objects.get(source_id=sid)
                self.assertTrue(conn_row.is_read_only)
                self.assertIsNone(conn_row.last_check_code)
                self.assertIsNotNone(conn_row.last_checked_at)
                self.assertEqual(engines.consistency(sid), expected_consistency[eng])

                # 2. 读取系统目录结构：17 张表、77 列、主外键与类型映射
                raw = structure.read_structure(sid)
                self.assertEqual(len(raw.tables), 17)
                total_fields = sum(len(t.fields) for t in raw.tables)
                self.assertEqual(total_fields, 77)
                by_name = {t.name: t for t in raw.tables}
                orders = by_name["orders"]
                order_fields = {f.name: f for f in orders.fields}
                self.assertEqual(order_fields["id"].data_type, "integer")
                self.assertEqual(order_fields["ordered_at"].data_type, "datetime")
                self.assertEqual(order_fields["status"].data_type, "text")
                self.assertEqual(order_fields["due_cents"].data_type, "integer")

                pk_count = sum(1 for t in raw.tables if t.primary_key == ("id",))
                fk_count = sum(len(t.foreign_keys) for t in raw.tables)
                if eng == "doris":
                    # Doris DUP 键不作为声明主键，也没有强制外键
                    self.assertEqual(pk_count, 0)
                    self.assertEqual(fk_count, 0)
                else:
                    self.assertEqual(pk_count, 17)
                    self.assertEqual(fk_count, 22)

                # 3. 打开只读会话查询订单总数（141,010）与超限/缺表归类
                schema = params["schema_names"][0] if params["schema_names"] else None
                orders_tbl = sa.table("orders", sa.column("id"), schema=schema)
                read_mode = "snapshot" if eng in ("pg", "my") else "live"
                with engines.open_session(sid, mode=read_mode, timeout_ms=5000) as sess:
                    cnt_rows = sess.fetch(
                        sa.select(sa.func.count()).select_from(orders_tbl), max_rows=10
                    )
                    self.assertEqual(int(cnt_rows[0][0]), 141010)
                    with self.assertRaises(Problem) as too_many:
                        sess.fetch(sa.select(orders_tbl.c.id).limit(5), max_rows=3)
                    self.assertEqual(too_many.exception.code, "RESULT_TOO_LARGE")

                    missing_tbl = sa.table(
                        "definitely_missing_table_xyz", sa.column("id"), schema=schema
                    )
                    with self.assertRaises(Problem) as struct_err:
                        sess.fetch(sa.select(missing_tbl.c.id), max_rows=10)
                    self.assertEqual(struct_err.exception.code, "STRUCTURE_CHANGED")

                # 4. 错误密码连接测试归类为 AUTH_FAILED，且不泄露密码
                bad_target = drivers.Target(
                    kind=kind,
                    host=params["host"],
                    port=params["port"],
                    database=params["database_name"],
                    username=params["username"],
                    password="wrong-password-for-test-only",
                    tls_mode=params["tls_mode"],
                    schemas=tuple(params["schema_names"]),
                )
                bad_res = probe.probe_target(bad_target, timeout_s=5)
                self.assertFalse(bad_res.ok)
                self.assertEqual(bad_res.code, "AUTH_FAILED")
                self.assertNotIn("wrong-password-for-test-only", bad_res.detail or "")

                # 5. 自签证书开启 verify_full 时归类为 TLS_FAILED
                if eng in ("my", "ms"):
                    strict_target = drivers.Target(
                        kind=kind,
                        host=params["host"],
                        port=params["port"],
                        database=params["database_name"],
                        username=params["username"],
                        password=params["password"],
                        tls_mode="verify_full",
                        schemas=tuple(params["schema_names"]),
                    )
                    tls_res = probe.probe_target(strict_target, timeout_s=5)
                    self.assertFalse(tls_res.ok)
                    self.assertEqual(tls_res.code, "TLS_FAILED")

                # 释放该来源的复用连接池，避免测试清理残留空闲连接
                engines.invalidate_engine(sid)

    def test_real_session_timeout_and_cancel_on_pg_and_my(self):
        targets = [e for e in enabled_samples() if e in ("pg", "my")]
        if not targets:
            self.skipTest("需要 pg 或 my 样本库以验证真实超时与取消")
        heavy_my = sa.text(
            "SELECT COUNT(*) FROM items a JOIN items b ON a.qty = b.qty "
            "JOIN items c ON c.qty = a.qty WHERE a.net_cents + b.net_cents + c.net_cents < 0"
        )
        for eng in targets:
            with self.subTest(engine=eng):
                params = sample_params(eng)
                kind = KINDS[eng]
                src = DataSource.objects.create(
                    name=f"超时取消_{eng}",
                    kind=kind,
                    scope="platform",
                    created_id=self.admin.id,
                )
                sealed = drivers.seal_password(src.id, params["password"])
                SourceConnection.objects.create(
                    source_id=src.id,
                    host=params["host"],
                    port=params["port"],
                    database_name=params["database_name"],
                    schema_names=params["schema_names"],
                    username=params["username"],
                    secret_ciphertext=sealed.ciphertext,
                    secret_nonce=sealed.nonce,
                    key_version=sealed.key_version,
                    tls_mode=params["tls_mode"],
                )
                slow_sql = sa.text("SELECT pg_sleep(5)") if eng == "pg" else heavy_my
                try:
                    # 1. 短超时应归类为 QUERY_TIMEOUT
                    with (
                        self.assertRaises(Problem) as caught,
                        engines.open_session(src.id, mode="live", timeout_ms=500) as sess,
                    ):
                        sess.fetch(slow_sql, max_rows=10)
                    self.assertEqual(caught.exception.code, "QUERY_TIMEOUT")

                    # 2. 跨线程调用 cancel() 应迅速中止并返回 QUERY_TIMEOUT
                    with engines.open_session(src.id, mode="live", timeout_ms=10_000) as sess:

                        def _cancel_soon(s=sess):
                            time.sleep(0.3)
                            s.cancel()

                        t0 = time.monotonic()
                        canceller = threading.Thread(target=_cancel_soon, daemon=True)
                        canceller.start()
                        with self.assertRaises(Problem) as cancelled:
                            sess.fetch(slow_sql, max_rows=10)
                        canceller.join(5)
                        self.assertEqual(cancelled.exception.code, "QUERY_TIMEOUT")
                        self.assertLess(time.monotonic() - t0, 4.0)
                finally:
                    engines.invalidate_engine(src.id)
