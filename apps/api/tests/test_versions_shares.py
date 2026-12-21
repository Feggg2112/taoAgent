"""看板不可变发布版本、历史恢复、快照只读分享、密码/过期/撤销及系统数据集外分享阻断单测。"""

import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.models import Dataset, DataSource, User


class VersionsAndSharesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DATABASE_URL": f"sqlite:///{root / 'platform.db'}",
                    "AGENT_STUDIO_STORAGE_DIR": str(root / "storage"),
                    "AUTH_SECRET": "versions-shares-test-secret",
                    "AGENT_STUDIO_AUTO_INIT": "0",
                },
            )
        )
        db.reset_engine()
        self.addCleanup(db.reset_engine)
        db.init_db()
        self.client = TestClient(app)

    def _register(self, username: str) -> tuple[str, dict[str, str]]:
        resp = self.client.post(
            "/api/auth/register",
            json={"username": username, "password": "Password123!", "displayName": username},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.json()
        return body["user"]["id"], {"Authorization": f"Bearer {body['token']}"}

    def _make_file_dataset(self, headers: dict[str, str], name: str = "销售订单") -> str:
        csv_body = (
            "地区,客户,金额\n华东,星澜科技,1500\n华东,云起零售,2500\n华北,远景制造,1000\n"
        ).encode("utf-8-sig")
        up = self.client.post(
            "/api/files",
            files={"file": ("orders.csv", csv_body, "text/csv")},
            headers=headers,
        )
        self.assertEqual(up.status_code, 201, up.text)
        ds = self.client.post(
            "/api/datasets",
            json={"name": name, "fileId": up.json()["id"], "sheetName": "Sheet1"},
            headers=headers,
        )
        self.assertEqual(ds.status_code, 201, ds.text)
        return ds.json()["id"]

    def _schema_with_ds(self, ds_id: str, title: str = "季度看板", empty_second_page: bool = False):
        pages = [
            {
                "id": "p1",
                "name": "总览",
                "columns": 12,
                "nodes": [
                    {
                        "id": "n-head",
                        "type": "heading",
                        "span": 12,
                        "props": {"level": "h1", "text": title, "align": "left"},
                    },
                    {
                        "id": "n-kpi",
                        "type": "metric-card",
                        "span": 4,
                        "props": {"op": "sum", "field": "金额", "label": "总额"},
                    },
                    {
                        "id": "n-tbl",
                        "type": "data-table",
                        "span": 12,
                        "props": {
                            "columns": [{"field": "地区"}, {"field": "客户"}, {"field": "金额"}]
                        },
                    },
                ],
            }
        ]
        if empty_second_page:
            pages.append({"id": "p2", "name": "空白页", "columns": 12, "nodes": []})
        return {
            "protocolVersion": "1.0",
            "title": title,
            "defaultDatasetId": ds_id,
            "fixedFilters": [],
            "pages": pages,
        }

    def test_session_probe_zero_401_and_disabled_reason(self):
        """未登录访问 /api/auth/session 返回 200（无 401 红字），停用用户返回 disabled。"""
        guest = self.client.get("/api/auth/session")
        self.assertEqual(guest.status_code, 200)
        self.assertFalse(guest.json()["authenticated"])
        self.assertIsNone(guest.json()["reason"])

        uid, headers = self._register("sess_user")
        ok = self.client.get("/api/auth/session", headers=headers)
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["authenticated"])

        # 停用该账号后探测返回 authenticated=false + reason=disabled
        session = db.get_session_factory()()
        try:
            u = session.get(User, uid)
            u.is_active = False
            session.commit()
        finally:
            session.close()

        disabled = self.client.get("/api/auth/session", headers=headers)
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["authenticated"])
        self.assertEqual(disabled.json()["reason"], "disabled")

    def test_publish_empty_page_blocked_and_version_restore_immutable(self):
        """验证空页阻断发布、不可变版本固化主题、恢复历史版本不覆写已发布版与跨用户 404 隔离。"""
        _, alice = self._register("alice_ver")
        _, bob = self._register("bob_ver")
        ds_id = self._make_file_dataset(alice)

        # 带空页的草稿发布必须被 400 阻断
        empty_dash = self.client.post(
            "/api/dashboards",
            json={"title": "含空页", "schema": self._schema_with_ds(ds_id, "含空页", True)},
            headers=alice,
        ).json()
        blocked = self.client.post(
            f"/api/dashboards/{empty_dash['id']}/publish",
            json={"accent": "emerald", "resolvedMode": "dark"},
            headers=alice,
        )
        self.assertEqual(blocked.status_code, 400)

        # 合法草稿发布 v1（锁定 emerald / dark）
        dash = self.client.post(
            "/api/dashboards",
            json={"title": "销售 v1", "schema": self._schema_with_ds(ds_id, "销售 v1")},
            headers=alice,
        ).json()
        dash_id = dash["id"]

        pub1 = self.client.post(
            f"/api/dashboards/{dash_id}/publish",
            json={"accent": "emerald", "resolvedMode": "dark"},
            headers=alice,
        )
        self.assertEqual(pub1.status_code, 201, pub1.text)
        v1 = pub1.json()["version"]
        self.assertEqual(v1["versionNumber"], 1)
        self.assertEqual(v1["publishedAccent"], "emerald")
        self.assertEqual(v1["publishedMode"], "dark")

        # 乙越权查看/发布/恢复返回 404
        self.assertEqual(
            self.client.get(f"/api/dashboards/{dash_id}/versions", headers=bob).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/dashboards/{dash_id}/versions/{v1['id']}/restore", headers=bob
            ).status_code,
            404,
        )

        # 修改草稿后发布 v2，再恢复 v1 到草稿：revision 递增但已发布版本依然保持 v2 不被篡改
        upd = self.client.put(
            f"/api/dashboards/{dash_id}",
            json={
                "title": "销售 v2",
                "schema": self._schema_with_ds(ds_id, "销售 v2"),
                "expectedRevision": 1,
            },
            headers=alice,
        )
        self.assertEqual(upd.status_code, 200)
        pub2 = self.client.post(
            f"/api/dashboards/{dash_id}/publish",
            json={"accent": "blue", "resolvedMode": "light"},
            headers=alice,
        )
        self.assertEqual(pub2.status_code, 201)
        v2_id = pub2.json()["version"]["id"]

        restored = self.client.post(
            f"/api/dashboards/{dash_id}/versions/{v1['id']}/restore",
            headers=alice,
        )
        self.assertEqual(restored.status_code, 200, restored.text)
        r_body = restored.json()
        self.assertEqual(r_body["title"], "销售 v1")
        self.assertEqual(r_body["revision"], 3)
        self.assertEqual(r_body["publishedVersionId"], v2_id)

        # 看板状态为 published_with_draft（草稿与当前发布版 v2 不同）
        dash_after = self.client.get(f"/api/dashboards/{dash_id}", headers=alice).json()
        self.assertEqual(dash_after["publishStatus"], "published_with_draft")

    def test_system_dataset_blocked_from_anonymous_share(self):
        """包含系统外部数据集的已发布看板严禁创建匿名分享链接（返回 403）。"""
        _, alice = self._register("alice_sys_share")
        session = db.get_session_factory()()
        try:
            src = DataSource(
                name="biz_pg",
                db_type="postgresql",
                host="127.0.0.1",
                port=5432,
                database_name="biz",
                username="ro",
                is_active=True,
            )
            session.add(src)
            session.flush()
            ext_ds = Dataset(
                name="系统订单数据集",
                source_type="external",
                owner_id=None,
                data_source_id=src.id,
                table_name="orders",
                allowed_columns_json=["地区", "客户", "金额"],
                row_filters_json=[],
                schema_json=[
                    {"name": "地区", "type": "string", "enumHint": True},
                    {"name": "客户", "type": "string", "enumHint": False},
                    {"name": "金额", "type": "number", "enumHint": False},
                ],
                is_active=True,
            )
            session.add(ext_ds)
            session.commit()
            ext_ds_id = ext_ds.id
        finally:
            session.close()

        dash = self.client.post(
            "/api/dashboards",
            json={
                "title": "系统数据看板",
                "schema": self._schema_with_ds(ext_ds_id, "系统数据看板"),
            },
            headers=alice,
        ).json()
        pub = self.client.post(
            f"/api/dashboards/{dash['id']}/publish",
            json={"accent": "violet", "resolvedMode": "light"},
            headers=alice,
        )
        self.assertEqual(pub.status_code, 201)

        denied = self.client.post(
            f"/api/dashboards/{dash['id']}/shares",
            json={"expiresInDays": 7},
            headers=alice,
        )
        self.assertEqual(denied.status_code, 403)
        self.assertIn("系统数据集", denied.json()["detail"])

    def test_frozen_snapshot_share_password_expiry_and_revoke(self):
        """验证冻结快照只读查询、新草稿隔离、密码门禁/改密失效、过期与撤销立即拒绝取数。"""
        _, alice = self._register("alice_share")
        _, bob = self._register("bob_share")
        ds_id = self._make_file_dataset(alice)

        dash = self.client.post(
            "/api/dashboards",
            json={"title": "对外销售快照", "schema": self._schema_with_ds(ds_id, "对外销售快照")},
            headers=alice,
        ).json()
        dash_id = dash["id"]

        pub = self.client.post(
            f"/api/dashboards/{dash_id}/publish",
            json={"accent": "amber", "resolvedMode": "dark"},
            headers=alice,
        )
        self.assertEqual(pub.status_code, 201)

        # 创建加密只读分享
        sh_resp = self.client.post(
            f"/api/dashboards/{dash_id}/shares",
            json={"password": "s3cr3t", "expiresInDays": 7},
            headers=alice,
        )
        self.assertEqual(sh_resp.status_code, 201, sh_resp.text)
        share = sh_resp.json()
        token = share["shareToken"]
        share_id = share["id"]

        # 乙无法撤销或修改甲的分享
        self.assertEqual(
            self.client.post(f"/api/shares/{share_id}/revoke", headers=bob).status_code, 404
        )

        # 1) 未传密码会话：GET 不泄露 schema；query 返回 401
        locked = self.client.get(f"/api/public/shares/{token}")
        self.assertEqual(locked.status_code, 200)
        self.assertTrue(locked.json()["requiresPassword"])
        self.assertNotIn("schema", locked.json())
        self.assertEqual(locked.json()["publishedAccent"], "amber")
        self.assertEqual(locked.json()["publishedMode"], "dark")

        no_auth_q = self.client.post(
            f"/api/public/shares/{token}/query",
            json={"datasetId": ds_id, "columns": ["地区", "金额"]},
        )
        self.assertEqual(no_auth_q.status_code, 401)

        # 2) 错误密码返回 401；正确密码返回 shareSession
        wrong_pwd = self.client.post(
            f"/api/public/shares/{token}/verify", json={"password": "wrong"}
        )
        self.assertEqual(wrong_pwd.status_code, 401)

        ok_pwd = self.client.post(f"/api/public/shares/{token}/verify", json={"password": "s3cr3t"})
        self.assertEqual(ok_pwd.status_code, 200)
        s_headers = {"X-Share-Session": ok_pwd.json()["shareSession"]}

        # 3) 作者修改草稿标题后，访客看到的依然是已发布快照且查询结果准确
        self.client.put(
            f"/api/dashboards/{dash_id}",
            json={
                "title": "私密新草稿",
                "schema": self._schema_with_ds(ds_id, "私密新草稿"),
                "expectedRevision": 1,
            },
            headers=alice,
        )

        unlocked = self.client.get(f"/api/public/shares/{token}", headers=s_headers)
        self.assertEqual(unlocked.status_code, 200)
        self.assertFalse(unlocked.json()["requiresPassword"])
        self.assertEqual(unlocked.json()["schema"]["title"], "对外销售快照")

        # 快照聚合查询与筛选查询
        agg_q = self.client.post(
            f"/api/public/shares/{token}/query",
            json={
                "datasetId": ds_id,
                "filters": [{"field": "地区", "op": "eq", "value": "华东"}],
                "groupBy": [],
                "metrics": [{"op": "sum", "field": "金额", "label": "总额"}],
            },
            headers=s_headers,
        )
        self.assertEqual(agg_q.status_code, 200, agg_q.text)
        self.assertEqual(agg_q.json()["summary"]["totals"][0], 4000.0)
        self.assertEqual(agg_q.json()["summary"]["count"], 2)

        # 4) 作者修改密码后旧访客令牌立即失效
        self.client.patch(f"/api/shares/{share_id}", json={"password": "new_pass"}, headers=alice)
        stale_q = self.client.post(
            f"/api/public/shares/{token}/query",
            json={"datasetId": ds_id, "columns": ["地区"]},
            headers=s_headers,
        )
        self.assertEqual(stale_q.status_code, 401)

        # 5) 撤销后 GET 与 query 均返回 410
        rev = self.client.post(f"/api/shares/{share_id}/revoke", headers=alice)
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(rev.json()["status"], "revoked")
        self.assertEqual(self.client.get(f"/api/public/shares/{token}").status_code, 410)
        self.assertEqual(
            self.client.post(
                f"/api/public/shares/{token}/query",
                json={"datasetId": ds_id, "columns": ["地区"]},
            ).status_code,
            410,
        )

        # 6) 已过期分享立即返回 410
        expired_sh = self.client.post(
            f"/api/dashboards/{dash_id}/shares",
            json={"expiresAt": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()},
            headers=alice,
        ).json()
        self.assertEqual(
            self.client.get(f"/api/public/shares/{expired_sh['shareToken']}").status_code, 410
        )


if __name__ == "__main__":
    unittest.main()
