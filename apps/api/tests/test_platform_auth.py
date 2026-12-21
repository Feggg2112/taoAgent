"""多用户鉴权、停用会话失效、管理员初始化、旧配置幂等迁移与跨用户越权隔离单测。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app import config_store, db, security
from app.main import app
from app.models import AIModel, PlatformAgent


class PlatformAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db_url = f"sqlite:///{root / 'platform.db'}"
        self.storage_dir = root / "storage"
        self.cfg_dir = root / "config"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg_dir / "models.json").write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "id": "m1",
                            "name": "旧模型",
                            "baseUrl": "https://example.org/v1",
                            "model": "demo-llm",
                            "apiKey": "legacy-secret-123",
                            "keyEnv": "",
                            "timeout": 45,
                            "isDefault": True,
                        }
                    ]
                }
            ),
            "utf8",
        )
        (self.cfg_dir / "agents.json").write_text(
            json.dumps(
                {
                    "agents": [
                        {
                            "id": "a1",
                            "name": "旧默认助手",
                            "description": "legacy",
                            "systemPrompt": "hi",
                            "knowledge": ["k1"],
                            "fieldAliases": {"客户": "客户名称"},
                            "modelId": "m1",
                            "defaultPageSize": 30,
                        }
                    ]
                }
            ),
            "utf8",
        )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DATABASE_URL": self.db_url,
                    "AGENT_STUDIO_STORAGE_DIR": str(self.storage_dir),
                    "AUTH_SECRET": "unit-test-secret-key",
                    "ADMIN_USERNAME": "root_admin",
                    "ADMIN_PASSWORD": "StrongPassword!123",
                    "AGENT_STUDIO_AUTO_INIT": "0",
                },
            )
        )
        self.enterContext(patch.object(config_store, "DIRECTORY", self.cfg_dir))
        db.reset_engine()
        self.addCleanup(db.reset_engine)
        db.init_db()
        self.client = TestClient(app)

    def _register(self, username: str, password: str = "pass12345"):
        res = self.client.post(
            "/api/auth/register",
            json={"username": username, "password": password, "displayName": username},
        )
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    def _auth_header(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_all_11_tables_created(self):
        tables = set(inspect(db.get_engine()).get_table_names())
        expected = {
            "users",
            "files",
            "data_sources",
            "datasets",
            "ai_models",
            "agents",
            "dashboards",
            "dashboard_versions",
            "conversations",
            "messages",
            "dashboard_shares",
        }
        self.assertTrue(expected.issubset(tables), f"缺少表：{expected - tables}")

    def test_bootstrap_admin_and_idempotent_legacy_migration(self):
        session = db.get_session_factory()()
        try:
            admin = security.bootstrap_admin(session)
            self.assertIsNotNone(admin)
            assert admin is not None
            self.assertEqual(admin.role, "admin")

            first = security.migrate_legacy_config(session, admin.id)
            self.assertEqual(first, {"models": 1, "agents": 1})
            # 再次执行须保持幂等
            second = security.migrate_legacy_config(session, admin.id)
            self.assertEqual(second, {"models": 0, "agents": 0})

            m = session.scalar(select(AIModel).where(AIModel.name == "旧模型"))
            self.assertIsNotNone(m)
            assert m is not None
            self.assertNotIn("legacy-secret-123", m.api_key_encrypted)
            self.assertEqual(security.decrypt_secret(m.api_key_encrypted), "legacy-secret-123")

            a = session.scalar(select(PlatformAgent).where(PlatformAgent.name == "旧默认助手"))
            self.assertIsNotNone(a)
            assert a is not None
            self.assertTrue(a.is_builtin)
            self.assertIsNone(a.owner_id)
            self.assertEqual(a.model_id, m.id)
        finally:
            session.close()

        # 管理员查看模型列表时密钥必须脱敏
        login = self.client.post(
            "/api/auth/login", json={"username": "root_admin", "password": "StrongPassword!123"}
        )
        self.assertEqual(login.status_code, 200)
        models_res = self.client.get(
            "/api/admin/models", headers=self._auth_header(login.json()["token"])
        )
        self.assertEqual(models_res.status_code, 200)
        self.assertNotIn("legacy-secret-123", models_res.text)
        self.assertTrue(models_res.json()[0]["hasApiKey"])

    def test_disabled_user_session_revoked_immediately(self):
        session = db.get_session_factory()()
        try:
            security.bootstrap_admin(session)
        finally:
            session.close()

        admin_tok = self.client.post(
            "/api/auth/login", json={"username": "root_admin", "password": "StrongPassword!123"}
        ).json()["token"]
        alice = self._register("alice")
        alice_tok = alice["token"]
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self._auth_header(alice_tok)).status_code, 200
        )

        # 普通用户无权访问管理接口
        self.assertEqual(
            self.client.get("/api/admin/users", headers=self._auth_header(alice_tok)).status_code,
            403,
        )

        # 管理员停用 alice，已有会话必须立即失效
        patch_res = self.client.patch(
            f"/api/admin/users/{alice['user']['id']}",
            headers=self._auth_header(admin_tok),
            json={"isActive": False},
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self._auth_header(alice_tok)).status_code, 403
        )

    def test_theme_isolation_and_personal_agent_isolation(self):
        alice = self._register("alice")
        bob = self._register("bob")

        # 主题偏好按账号独立存储
        self.client.put(
            "/api/auth/me/theme",
            headers=self._auth_header(alice["token"]),
            json={"accent": "emerald", "appearance": "dark"},
        )
        alice_me = self.client.get("/api/auth/me", headers=self._auth_header(alice["token"])).json()
        bob_me = self.client.get("/api/auth/me", headers=self._auth_header(bob["token"])).json()
        self.assertEqual(
            (alice_me["themeAccent"], alice_me["themeAppearance"]), ("emerald", "dark")
        )
        self.assertEqual((bob_me["themeAccent"], bob_me["themeAppearance"]), ("violet", "light"))

        # 个人智能体跨用户不可见、不可修改、不可删除
        ag = self.client.post(
            "/api/platform/agents",
            headers=self._auth_header(alice["token"]),
            json={"name": "甲的私有助手"},
        )
        self.assertEqual(ag.status_code, 201)
        ag_id = ag.json()["id"]
        bob_list = self.client.get(
            "/api/platform/agents", headers=self._auth_header(bob["token"])
        ).json()
        self.assertFalse(any(item["id"] == ag_id for item in bob_list))
        self.assertEqual(
            self.client.put(
                f"/api/platform/agents/{ag_id}",
                headers=self._auth_header(bob["token"]),
                json={"name": "越权改名"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/platform/agents/{ag_id}",
                headers=self._auth_header(bob["token"]),
            ).status_code,
            404,
        )
