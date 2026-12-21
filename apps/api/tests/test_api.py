import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import config_store as store
from app.main import app


class ApiTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        target = Path(temp.name) / "config"
        shutil.copytree(store.DIRECTORY, target)
        (target / "models.json").write_text('{"models":[]}')
        self.enterContext(patch.object(store, "DIRECTORY", target))
        self.c = TestClient(app)
        agent = self.c.post("/api/agents", json={"name": "示例"}).json()
        self.body = dict(
            agentId=agent["id"],
            sheet="A",
            fields=[dict(name=n, type=t) for n, t in zip("xyz", ["string", "number", "date"])],
            current=dict(title="A", sheet="A", columns=[dict(field=n) for n in "xyz"]),
        )

    def ask(self, q: str):
        result = self.c.post("/api/plan", json=dict(self.body, question=q))
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_health(self):
        res = self.c.get("/api/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "ok"})

    def test_rounds(self):
        spec = self.ask("我要查询 A 表的 x、y、z 字段，x 字段作为搜索项")["spec"]
        self.assertEqual(spec["filters"], [])
        self.assertEqual(spec["searchFields"][0]["operator"], "contains")
        self.body["current"] = spec
        self.body["current"] = self.ask("y 也支持范围查询")["spec"]
        self.body["current"] = self.ask("表头改成蓝色")["spec"]
        spec = self.ask("去掉 z 字段")["spec"]
        self.assertEqual(len(spec["searchFields"]), 2)
        self.assertEqual(len(spec["columns"]), 2)
        self.assertIn("clarify", self.ask("查询不存在字段"))
        self.assertEqual(self.ask("y 大于 1000")["spec"]["filters"][0]["value"], 1000)
        self.assertEqual(self.ask("只查询 x 等于甲的数据")["spec"]["filters"][0]["value"], "甲")

    def test_saved_key(self):
        model = dict(name="demo", baseUrl="https://example.org/v1", model="example")
        response = self.c.post("/api/models", json=dict(model, apiKey="fake-secret"))
        self.assertNotIn("fake-secret", response.text)
        key = response.json()["id"]
        self.assertNotIn("fake-secret", self.c.get("/api/models").text)
        path = "/api/models/" + key + "?keepKey=true"
        self.assertTrue(self.c.put(path, json=model).json()["hasApiKey"])
        self.assertEqual(store.get("models", key)["apiKey"], "fake-secret")
        with patch("app.model_client.complete", return_value={"ok": True}) as call:
            self.assertEqual(
                self.c.post("/api/models/test?savedId=" + key, json=model).status_code, 200
            )
            self.assertEqual(call.call_args.args[0].apiKey, "fake-secret")
        self.assertEqual(
            self.c.put(path, json=dict(model, baseUrl="https://example.net")).status_code, 400
        )
        self.assertFalse(self.c.put("/api/models/" + key, json=model).json()["hasApiKey"])

    def test_provider(self):
        model = dict(name="测试", baseUrl="http://localhost:9301/v1", model="mock", isDefault=True)
        m = self.c.post("/api/models", json=model).json()
        with patch("app.model_client.complete", return_value={"ok": True}):
            self.assertIn("ms", self.c.post("/api/models/test", json=model).json())
        with patch(
            "app.model_client.complete", return_value={"patch": {"columns": [{"field": "不存在"}]}}
        ):
            self.assertIn("clarify", self.ask("测试"))
        with patch(
            "app.model_client.complete", return_value={"patch": {"style": {"theme": "dark"}}}
        ):
            self.assertEqual(self.ask("测试")["spec"]["style"]["theme"], "dark")
        self.assertTrue(self.c.delete("/api/models/" + m["id"]).json()["deleted"])
