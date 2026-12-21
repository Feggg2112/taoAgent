"""多页看板页面协议（v1.0）结构校验、语义复验、权限白名单与草稿 CRUD 乐观锁单测。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import db
from app.dashboard_protocol import COMPONENT_REGISTRY, validate_dashboard_schema
from app.main import app


def _sample_full_schema(dataset_id: str | None = None) -> dict:
    """构造覆盖全部 12 类平权组件与多页结构的合法协议样本。"""
    return {
        "protocolVersion": "1.0",
        "title": "年度销售经营看板",
        "defaultDatasetId": dataset_id,
        "fixedFilters": [{"field": "地区", "op": "ne", "value": "测试区"}],
        "pages": [
            {
                "id": "overview",
                "name": "销售总览",
                "columns": 12,
                "nodes": [
                    {
                        "id": "n-head",
                        "type": "heading",
                        "title": "标题",
                        "span": 9,
                        "props": {
                            "level": "h1",
                            "text": "2026 销售看板",
                            "subtitle": "全量汇总口径",
                            "align": "left",
                        },
                    },
                    {
                        "id": "n-btn",
                        "type": "action-button",
                        "span": 3,
                        "props": {
                            "label": "看明细页",
                            "variant": "outline",
                            "action": "switchPage",
                            "targetPageId": "detail",
                        },
                    },
                    {
                        "id": "n-fbar",
                        "type": "filter-bar",
                        "span": 12,
                        "props": {
                            "items": [
                                {
                                    "id": "fb-1",
                                    "field": "地区",
                                    "label": "地区",
                                    "control": "select",
                                }
                            ]
                        },
                    },
                    {
                        "id": "n-kpi",
                        "type": "metric-card",
                        "span": 4,
                        "interactions": {"listenTo": ["n-fbar"]},
                        "props": {"op": "sum", "field": "金额", "label": "销售额", "decimals": 2},
                    },
                    {
                        "id": "n-line",
                        "type": "line-chart",
                        "span": 8,
                        "props": {
                            "dimension": "地区",
                            "metric": {"op": "sum", "field": "金额", "label": "销售额"},
                        },
                    },
                    {
                        "id": "n-pie",
                        "type": "pie-chart",
                        "span": 4,
                        "props": {
                            "dimension": "地区",
                            "metric": {"op": "count", "field": None, "label": "订单数"},
                        },
                    },
                    {
                        "id": "n-bar",
                        "type": "bar-chart",
                        "span": 8,
                        "props": {
                            "dimension": "地区",
                            "metric": {"op": "avg", "field": "金额", "label": "均价"},
                        },
                    },
                    {
                        "id": "n-table",
                        "type": "data-table",
                        "span": 12,
                        "props": {
                            "columns": [
                                {"field": "地区", "label": "地区"},
                                {
                                    "field": "金额",
                                    "label": "金额",
                                    "align": "right",
                                    "thousands": True,
                                    "currency": "¥",
                                    "bold": True,
                                },
                            ],
                            "pageSize": 20,
                            "defaultSort": [{"field": "金额", "direction": "desc"}],
                        },
                    },
                ],
            },
            {
                "id": "detail",
                "name": "独立筛选页",
                "columns": 12,
                "nodes": [
                    {
                        "id": "n-text",
                        "type": "text",
                        "span": 12,
                        "props": {"content": "独立筛选组件演示", "tone": "muted"},
                    },
                    {
                        "id": "n-sel",
                        "type": "select-filter",
                        "span": 4,
                        "props": {"field": "地区", "label": "地区"},
                    },
                    {
                        "id": "n-search",
                        "type": "search-input",
                        "span": 4,
                        "props": {"field": "客户", "label": "客户", "operator": "contains"},
                    },
                    {
                        "id": "n-seg",
                        "type": "segment-filter",
                        "span": 4,
                        "props": {"field": "地区", "label": "区域", "options": ["华东", "华北"]},
                    },
                ],
            },
        ],
    }


class DashboardProtocolTest(unittest.TestCase):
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
                    "AUTH_SECRET": "dashboard-protocol-test-secret",
                    "AGENT_STUDIO_AUTO_INIT": "0",
                },
            )
        )
        db.reset_engine()
        self.addCleanup(db.reset_engine)
        db.init_db()
        self.client = TestClient(app)

    def _register_and_headers(self, username: str) -> dict[str, str]:
        resp = self.client.post(
            "/api/auth/register",
            json={"username": username, "password": "Password123!", "displayName": username},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        token = resp.json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def _upload_and_create_dataset(self, headers: dict[str, str], name: str) -> str:
        csv_body = "地区,客户,金额\n华东,星澜科技,1200.5\n华北,远景制造,880\n".encode("utf-8-sig")
        up = self.client.post(
            "/api/files",
            files={"file": ("sales.csv", csv_body, "text/csv")},
            headers=headers,
        )
        self.assertEqual(up.status_code, 201, up.text)
        file_id = up.json()["id"]
        ds = self.client.post(
            "/api/datasets",
            json={"name": name, "fileId": file_id, "sheetName": "Sheet1"},
            headers=headers,
        )
        self.assertEqual(ds.status_code, 201, ds.text)
        return ds.json()["id"]

    def test_protocol_endpoint_and_all_12_widgets_valid(self):
        """协议元数据端点返回 12 类组件注册表，且完整 12 类多页协议校验通过。"""
        meta = self.client.get("/api/dashboards/protocol")
        self.assertEqual(meta.status_code, 200)
        body = meta.json()
        self.assertEqual(body["protocolVersion"], "1.0")
        self.assertEqual(body["gridColumns"], 12)
        self.assertEqual(len(body["components"]), 12)
        self.assertEqual(len(COMPONENT_REGISTRY), 12)
        self.assertIn("jsonSchema", body)

        parsed, res = validate_dashboard_schema(_sample_full_schema())
        self.assertTrue(res.valid, res.issues)
        self.assertIsNotNone(parsed)
        self.assertEqual(res.emptyPageIds, [])

    def test_reject_unknown_component_and_script_injection_fields(self):
        """未知组件类型与未声明脚本字段必须被严格拦截。"""
        bad_widget = _sample_full_schema()
        bad_widget["pages"][0]["nodes"].append(
            {
                "id": "evil-1",
                "type": "raw-html-script",
                "span": 12,
                "props": {"html": "<script>alert(1)</script>"},
            }
        )
        _, res = validate_dashboard_schema(bad_widget)
        self.assertFalse(res.valid)
        self.assertTrue(any(i.code == "UNKNOWN_COMPONENT_TYPE" for i in res.issues))

        bad_extra = _sample_full_schema()
        bad_extra["pages"][0]["nodes"][0]["onClick"] = "fetch('https://evil.test')"
        _, res2 = validate_dashboard_schema(bad_extra)
        self.assertFalse(res2.valid)
        self.assertTrue(any(i.code == "FORBIDDEN_FIELD" for i in res2.issues))

    def test_semantic_validation_duplicates_and_refs(self):
        """校验重名页面、重复节点 ID、无效切页目标与非筛选器联动引用。"""
        bad = _sample_full_schema()
        bad["pages"][1]["name"] = bad["pages"][0]["name"]
        bad["pages"][1]["nodes"][0]["id"] = "n-head"
        bad["pages"][0]["nodes"][1]["props"]["targetPageId"] = "non-existent-page"
        bad["pages"][0]["nodes"][3]["interactions"] = {"listenTo": ["n-head"]}

        _, res = validate_dashboard_schema(bad)
        self.assertFalse(res.valid)
        codes = {i.code for i in res.issues}
        self.assertIn("DUPLICATE_PAGE_NAME", codes)
        self.assertIn("DUPLICATE_NODE_ID", codes)
        self.assertIn("INVALID_TARGET_PAGE", codes)
        self.assertIn("INVALID_FILTER_REF", codes)

    def test_dataset_permission_whitelist_and_non_numeric_aggregation(self):
        """验证数据集跨用户权限、开放列白名单与文本列禁止数值聚合。"""
        alice_headers = self._register_and_headers("alice_proto")
        bob_headers = self._register_and_headers("bob_proto")
        alice_ds = self._upload_and_create_dataset(alice_headers, "Alice 销售表")

        # 本人合法协议校验通过
        ok_resp = self.client.post(
            "/api/dashboards/validate",
            json={"schema": _sample_full_schema(alice_ds)},
            headers=alice_headers,
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertTrue(ok_resp.json()["valid"], ok_resp.json())

        # 乙越权引用甲的个人数据集被拦截
        bob_resp = self.client.post(
            "/api/dashboards/validate",
            json={"schema": _sample_full_schema(alice_ds)},
            headers=bob_headers,
        )
        self.assertEqual(bob_resp.status_code, 200)
        self.assertFalse(bob_resp.json()["valid"])
        self.assertTrue(any(i["code"] == "DATASET_INACCESSIBLE" for i in bob_resp.json()["issues"]))

        # 对文本列「客户」做 sum 聚合 + 引用未开放字段「隐藏成本」均被拦截
        bad_fields = _sample_full_schema(alice_ds)
        bad_fields["pages"][0]["nodes"][3]["props"]["field"] = "客户"
        bad_fields["pages"][0]["nodes"][7]["props"]["columns"].append({"field": "隐藏成本"})
        check = self.client.post(
            "/api/dashboards/validate",
            json={"schema": bad_fields},
            headers=alice_headers,
        )
        self.assertEqual(check.status_code, 200)
        codes = {i["code"] for i in check.json()["issues"]}
        self.assertIn("NON_NUMERIC_AGGREGATION", codes)
        self.assertIn("FIELD_NOT_ALLOWED", codes)

    def test_dashboard_crud_isolation_and_optimistic_lock_conflict(self):
        """验证看板草稿新建、跨用户 404 隔离、非法协议拒绝落库及乐观锁 409 冲突保护。"""
        alice_headers = self._register_and_headers("alice_dash")
        bob_headers = self._register_and_headers("bob_dash")
        alice_ds = self._upload_and_create_dataset(alice_headers, "Alice 订单")

        # 新建看板草稿
        created = self.client.post(
            "/api/dashboards",
            json={"title": "销售经营看板", "schema": _sample_full_schema(alice_ds)},
            headers=alice_headers,
        )
        self.assertEqual(created.status_code, 201, created.text)
        dash = created.json()
        self.assertEqual(dash["revision"], 1)
        self.assertEqual(dash["publishStatus"], "unpublished")
        dash_id = dash["id"]

        # 乙不能读取、更新或删除甲的看板
        self.assertEqual(
            self.client.get(f"/api/dashboards/{dash_id}", headers=bob_headers).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(f"/api/dashboards/{dash_id}", headers=bob_headers).status_code,
            404,
        )

        # 携带正确 expectedRevision=1 更新成功，修订号递增为 2
        updated = self.client.put(
            f"/api/dashboards/{dash_id}",
            json={"title": "销售经营看板 v2", "expectedRevision": 1},
            headers=alice_headers,
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["revision"], 2)

        # 模拟另一窗口持有过期 expectedRevision=1 保存 -> 409 冲突且不静默覆盖
        conflict = self.client.put(
            f"/api/dashboards/{dash_id}",
            json={"title": "过期窗口覆盖", "expectedRevision": 1},
            headers=alice_headers,
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["detail"]["currentRevision"], 2)

        # 提交非法协议更新 -> 422 拦截且保留原修订号 2
        invalid_schema = _sample_full_schema(alice_ds)
        invalid_schema["pages"][0]["nodes"][0]["type"] = "evil-widget"
        rejected = self.client.put(
            f"/api/dashboards/{dash_id}",
            json={"schema": invalid_schema, "expectedRevision": 2},
            headers=alice_headers,
        )
        self.assertEqual(rejected.status_code, 422)
        latest = self.client.get(f"/api/dashboards/{dash_id}", headers=alice_headers).json()
        self.assertEqual(latest["revision"], 2)
        self.assertEqual(latest["title"], "销售经营看板 v2")

        # 本人删除成功
        deleted = self.client.delete(f"/api/dashboards/{dash_id}", headers=alice_headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["deleted"])


if __name__ == "__main__":
    unittest.main()
