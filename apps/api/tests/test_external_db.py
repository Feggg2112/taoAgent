"""外部数据源白名单列/行过滤隔离与 SQLAlchemy 参数化只读查询单测。"""

import unittest

from fastapi import HTTPException
from sqlalchemy import (
    Column,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    column,
    create_engine,
    insert,
)
from sqlalchemy.dialects import mysql, postgresql

from app.external_db import _build_filter_clause, query_external_table


class ExternalDbQueryTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:", future=True)
        meta = MetaData()
        orders = Table(
            "orders",
            meta,
            Column("id", Integer, primary_key=True),
            Column("region", String(32)),
            Column("amount", Float),
            Column("secret_cost", Float),  # 模拟未开放的敏感字段
        )
        meta.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.execute(
                insert(orders),
                [
                    {"id": 1, "region": "华东", "amount": 100.0, "secret_cost": 40.0},
                    {"id": 2, "region": "华东", "amount": 250.0, "secret_cost": 90.0},
                    {"id": 3, "region": "华南", "amount": 80.0, "secret_cost": 30.0},
                ],
            )
        self.addCleanup(self.engine.dispose)

    def test_allowed_columns_and_row_filters_enforced(self):
        # 仅开放 region 与 amount，并固定限定华东
        res = query_external_table(
            self.engine,
            "orders",
            allowed_columns=["region", "amount"],
            row_filters=[{"field": "region", "op": "eq", "value": "华东"}],
            sort=[{"field": "amount", "direction": "desc"}],
        )
        self.assertEqual(res["columns"], ["region", "amount"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["rows"], [["华东", 250.0], ["华东", 100.0]])

        # 请求未开放列必须被拒绝
        with self.assertRaises(HTTPException) as ctx:
            query_external_table(
                self.engine,
                "orders",
                allowed_columns=["region", "amount"],
                columns=["secret_cost"],
            )
        self.assertEqual(ctx.exception.status_code, 400)

        # 通过过滤探测未开放列也必须被拒绝
        with self.assertRaises(HTTPException) as ctx2:
            query_external_table(
                self.engine,
                "orders",
                allowed_columns=["region", "amount"],
                filters=[{"field": "secret_cost", "op": "gt", "value": 10}],
            )
        self.assertEqual(ctx2.exception.status_code, 400)

    def test_parameterized_aggregation(self):
        res = query_external_table(
            self.engine,
            "orders",
            allowed_columns=["region", "amount"],
            group_by=["region"],
            metrics=[{"op": "sum", "field": "amount", "label": "total_amount"}],
            sort=[{"field": "total_amount", "direction": "desc"}],
        )
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["summary"]["count"], 3)
        self.assertAlmostEqual(res["summary"]["totals"][0], 430.0)
        self.assertEqual(res["rows"][0], ["华东", 350.0])

    def test_contains_casts_non_text_columns_across_dialects(self):
        # 数值列与整数列执行 contains 筛选必须正常命中（DEF-BE-01 回归）
        res = query_external_table(
            self.engine,
            "orders",
            allowed_columns=["id", "region", "amount"],
            filters=[{"field": "amount", "op": "contains", "value": "250"}],
        )
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["rows"][0][0], 2)

        # 核对 PostgreSQL 与 MySQL 方言均输出显式 CAST
        expr = _build_filter_clause(column("amount"), "contains", "100")
        pg_sql = str(expr.compile(dialect=postgresql.dialect()))
        mysql_sql = str(expr.compile(dialect=mysql.dialect()))
        self.assertIn("CAST(amount AS VARCHAR)", pg_sql)
        self.assertIn("CAST(amount AS CHAR)", mysql_sql)

    def test_sql_error_translated_to_502_without_leak(self):
        # 查询不存在的底层表时应转为脱敏 502，避免返回未捕获 500
        with self.assertRaises(HTTPException) as ctx:
            query_external_table(
                self.engine,
                "missing_table",
                allowed_columns=["id"],
            )
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertNotIn("missing_table", str(ctx.exception.detail))
