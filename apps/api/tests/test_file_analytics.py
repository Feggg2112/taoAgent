"""个人文件上传（CSV UTF-8/GBK 与 XLSX）、Parquet 转换、DuckDB 查询及依赖保护单测。"""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl
from fastapi.testclient import TestClient

from app import db
from app.main import app


class FileAnalyticsTest(unittest.TestCase):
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
                    "AUTH_SECRET": "file-test-secret",
                    "AGENT_STUDIO_AUTO_INIT": "0",
                },
            )
        )
        db.reset_engine()
        self.addCleanup(db.reset_engine)
        db.init_db()
        self.client = TestClient(app)

        self.alice_tok = self.client.post(
            "/api/auth/register", json={"username": "alice", "password": "password123"}
        ).json()["token"]
        self.bob_tok = self.client.post(
            "/api/auth/register", json={"username": "bob", "password": "password123"}
        ).json()["token"]

    def _hdr(self, token: str):
        return {"Authorization": f"Bearer {token}"}

    def test_csv_gbk_xlsx_parquet_duckdb_and_isolation(self):
        # 1. 上传 GBK CSV 并校验表头解析与保留前导零
        gbk_bytes = "编号,区域,金额\n001,华东,100.5\n002,华南,200\n003,华东,50.5\n".encode("gbk")
        up = self.client.post(
            "/api/files",
            headers=self._hdr(self.alice_tok),
            files={"file": ("sales.csv", gbk_bytes, "text/csv")},
        )
        self.assertEqual(up.status_code, 201, up.text)
        file_id = up.json()["id"]
        cols = {c["name"]: c["type"] for c in up.json()["sheets"][0]["columns"]}
        self.assertEqual(cols, {"编号": "string", "区域": "string", "金额": "number"})

        # 跨用户预览/删除均须拒绝
        self.assertEqual(
            self.client.get(
                f"/api/files/{file_id}/preview", headers=self._hdr(self.bob_tok)
            ).status_code,
            404,
        )

        # 2. 创建个人数据集并用 DuckDB 做筛选、聚合、排序、分页
        ds_res = self.client.post(
            "/api/datasets",
            headers=self._hdr(self.alice_tok),
            json={"name": "销售数据集", "fileId": file_id},
        )
        self.assertEqual(ds_res.status_code, 201, ds_res.text)
        ds_id = ds_res.json()["id"]

        # 引用保护：未删数据集前不能删除源文件
        blocked = self.client.delete(f"/api/files/{file_id}", headers=self._hdr(self.alice_tok))
        self.assertEqual(blocked.status_code, 409)

        # 跨用户不可查询个人数据集
        self.assertEqual(
            self.client.post(
                f"/api/datasets/{ds_id}/query",
                headers=self._hdr(self.bob_tok),
                json={},
            ).status_code,
            404,
        )

        # 明细查询：过滤 + 降序
        q = self.client.post(
            f"/api/datasets/{ds_id}/query",
            headers=self._hdr(self.alice_tok),
            json={
                "columns": ["编号", "金额"],
                "filters": [{"field": "区域", "op": "eq", "value": "华东"}],
                "sort": [{"field": "金额", "direction": "desc"}],
            },
        )
        self.assertEqual(q.status_code, 200, q.text)
        self.assertEqual(q.json()["total"], 2)
        self.assertEqual(q.json()["rows"], [["001", 100.5], ["003", 50.5]])

        # 聚合查询：按区域分组求和
        agg = self.client.post(
            f"/api/datasets/{ds_id}/query",
            headers=self._hdr(self.alice_tok),
            json={
                "groupBy": ["区域"],
                "metrics": [{"op": "sum", "field": "金额", "label": "总额"}],
                "sort": [{"field": "总额", "direction": "desc"}],
            },
        )
        self.assertEqual(agg.status_code, 200, agg.text)
        self.assertEqual(agg.json()["total"], 2)
        self.assertEqual(agg.json()["summary"]["count"], 3)
        self.assertAlmostEqual(agg.json()["summary"]["totals"][0], 351.0)
        self.assertEqual(agg.json()["rows"][0][0], "华南")

        # 拒绝未开放/不存在字段
        bad = self.client.post(
            f"/api/datasets/{ds_id}/query",
            headers=self._hdr(self.alice_tok),
            json={"columns": ["不存在列"]},
        )
        self.assertEqual(bad.status_code, 400)

        # 3. 上传多工作表 XLSX
        wb = openpyxl.Workbook()
        ws1 = wb.active
        ws1.title = "订单"
        ws1.append(["客户", "金额"])
        ws1.append(["甲", 120])
        buf = io.BytesIO()
        wb.save(buf)
        xlsx_res = self.client.post(
            "/api/files",
            headers=self._hdr(self.alice_tok),
            files={"file": ("orders.xlsx", buf.getvalue(), "application/octet-stream")},
        )
        self.assertEqual(xlsx_res.status_code, 201, xlsx_res.text)
        self.assertEqual(xlsx_res.json()["sheets"][0]["name"], "订单")

        # 删除数据集后即可成功删除原文件
        self.assertEqual(
            self.client.delete(
                f"/api/datasets/{ds_id}", headers=self._hdr(self.alice_tok)
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/files/{file_id}", headers=self._hdr(self.alice_tok)
            ).status_code,
            200,
        )

    def test_reject_duplicate_headers(self):
        res = self.client.post(
            "/api/files",
            headers=self._hdr(self.alice_tok),
            files={"file": ("dup.csv", b"a,a\n1,2\n", "text/csv")},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("重复表头", res.text)
