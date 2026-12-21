"""看板多段对话会话、消息持久化与 AI/离线增量规划单测。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.models import AIModel


class ConversationsAndPlannerTest(unittest.TestCase):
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
                    "AUTH_SECRET": "conv-unit-test-secret",
                    "AGENT_STUDIO_AUTO_INIT": "0",
                },
            )
        )
        db.reset_engine()
        self.addCleanup(db.reset_engine)
        db.init_db()
        self.client = TestClient(app)

    def _register(self, username: str) -> dict[str, str]:
        resp = self.client.post(
            "/api/auth/register",
            json={"username": username, "password": "Password123!", "displayName": username},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return {"Authorization": f"Bearer {resp.json()['token']}"}

    def _create_dataset_and_dashboard(self, headers: dict[str, str]) -> tuple[str, str]:
        csv_body = "地区,客户,金额\n华东,星澜科技,1800\n华北,远景制造,960\n".encode("utf-8-sig")
        up = self.client.post(
            "/api/files",
            files={"file": ("orders.csv", csv_body, "text/csv")},
            headers=headers,
        )
        self.assertEqual(up.status_code, 201, up.text)
        ds = self.client.post(
            "/api/datasets",
            json={"name": "订单表", "fileId": up.json()["id"], "sheetName": "Sheet1"},
            headers=headers,
        )
        self.assertEqual(ds.status_code, 201, ds.text)
        ds_id = ds.json()["id"]

        dash = self.client.post(
            "/api/dashboards",
            json={
                "title": "销售空白看板",
                "schema": {
                    "protocolVersion": "1.0",
                    "title": "销售空白看板",
                    "defaultDatasetId": ds_id,
                    "fixedFilters": [],
                    "pages": [{"id": "page-1", "name": "总览", "columns": 12, "nodes": []}],
                },
            },
            headers=headers,
        )
        self.assertEqual(dash.status_code, 201, dash.text)
        return ds_id, dash.json()["id"]

    def test_conversation_crud_isolation_and_offline_incremental_plan(self):
        """验证多段会话隔离、首条消息自动标题、离线生成与增量保留布局、澄清保旧草稿。"""
        alice = self._register("alice_conv")
        bob = self._register("bob_conv")
        _, dash_id = self._create_dataset_and_dashboard(alice)

        # 新建会话
        created = self.client.post(
            f"/api/dashboards/{dash_id}/conversations",
            json={"title": "新对话"},
            headers=alice,
        )
        self.assertEqual(created.status_code, 201, created.text)
        conv_id = created.json()["id"]

        # 跨用户访问会话和列表返回 404
        self.assertEqual(
            self.client.get(f"/api/dashboards/{dash_id}/conversations", headers=bob).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/conversations/{conv_id}/messages", headers=bob).status_code,
            404,
        )

        # 首条消息自动生成初始看板并提炼会话标题
        first = self.client.post(
            f"/api/conversations/{conv_id}/messages",
            json={
                "content": "按地区生成销售经营分析看板",
                "activePageId": "page-1",
                "applyToDraft": True,
                "expectedRevision": 1,
            },
            headers=alice,
        )
        self.assertEqual(first.status_code, 200, first.text)
        body1 = first.json()
        self.assertIsNone(body1["clarify"])
        self.assertEqual(body1["revision"], 2)
        self.assertNotEqual(body1["conversation"]["title"], "新对话")
        nodes_after_1 = body1["schema"]["pages"][0]["nodes"]
        self.assertGreaterEqual(len(nodes_after_1), 5)

        # 增量修改：加粗金额列 + 切换深色商务蓝主题 + 新增客户搜索框（保留原组件）
        second = self.client.post(
            f"/api/conversations/{conv_id}/messages",
            json={
                "content": "金额列加粗，增加客户搜索框，换成深色商务蓝主题",
                "activePageId": "page-1",
                "currentSchema": body1["schema"],
                "applyToDraft": True,
                "expectedRevision": 2,
            },
            headers=alice,
        )
        self.assertEqual(second.status_code, 200, second.text)
        body2 = second.json()
        self.assertEqual(body2["revision"], 3)
        self.assertEqual(body2["themeAction"], {"appearance": "dark", "accent": "blue"})
        table_node = next(
            n for n in body2["schema"]["pages"][0]["nodes"] if n["type"] == "data-table"
        )
        amount_col = next(c for c in table_node["props"]["columns"] if c["field"] == "金额")
        self.assertTrue(amount_col["bold"])

        # 无法识别的指令返回 clarify 且保留原草稿不递增修订号
        clarify = self.client.post(
            f"/api/conversations/{conv_id}/messages",
            json={
                "content": "帮我随便看看天气",
                "activePageId": "page-1",
                "currentSchema": body2["schema"],
                "applyToDraft": True,
                "expectedRevision": 3,
            },
            headers=alice,
        )
        self.assertEqual(clarify.status_code, 200)
        self.assertIsNotNone(clarify.json()["clarify"])
        self.assertIsNone(clarify.json()["schema"])
        self.assertEqual(clarify.json()["revision"], 3)

        # 过期 expectedRevision 应用修改 -> 409 乐观锁冲突
        conflict = self.client.post(
            f"/api/conversations/{conv_id}/messages",
            json={
                "content": "新建一页",
                "activePageId": "page-1",
                "currentSchema": body2["schema"],
                "applyToDraft": True,
                "expectedRevision": 1,
            },
            headers=alice,
        )
        self.assertEqual(conflict.status_code, 409)

        # 原地重命名与删除会话
        renamed = self.client.patch(
            f"/api/conversations/{conv_id}",
            json={"title": "销售复盘会话"},
            headers=alice,
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title"], "销售复盘会话")
        self.assertEqual(
            self.client.delete(f"/api/conversations/{conv_id}", headers=alice).status_code,
            200,
        )

    def test_model_failure_does_not_fallback_to_offline(self):
        """配置默认模型但调用失败时必须返回错误，严禁静默回退离线规则。"""
        alice = self._register("alice_model_err")
        _, dash_id = self._create_dataset_and_dashboard(alice)

        # 写入一条启用的默认系统模型
        session = db.get_session_factory()()
        try:
            session.add(
                AIModel(
                    name="测试模型",
                    base_url="https://invalid.example.test/v1",
                    model_name="demo-gpt",
                    api_key_encrypted="",
                    key_env="",
                    timeout_seconds=10,
                    is_default=True,
                    is_active=True,
                )
            )
            session.commit()
        finally:
            session.close()

        conv_id = self.client.post(
            f"/api/dashboards/{dash_id}/conversations",
            json={"title": "新对话"},
            headers=alice,
        ).json()["id"]

        with patch(
            "app.dashboard_planner.model_client.complete",
            new=AsyncMock(side_effect=HTTPException(502, "模型服务不可达")),
        ):
            failed = self.client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "按地区生成销售经营分析看板", "activePageId": "page-1"},
                headers=alice,
            )
        self.assertEqual(failed.status_code, 502)

        # 消息流保留 error 记录，草稿修订号保持 1 未被覆盖
        msgs = self.client.get(f"/api/conversations/{conv_id}/messages", headers=alice).json()
        self.assertTrue(any(m["role"] == "error" for m in msgs))
        dash = self.client.get(f"/api/dashboards/{dash_id}", headers=alice).json()
        self.assertEqual(dash["revision"], 1)


if __name__ == "__main__":
    unittest.main()
