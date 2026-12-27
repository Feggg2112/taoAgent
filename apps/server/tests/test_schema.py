"""平台库结构与《数据模型》一致，关键约束和账号权限由数据库保证。"""

import re
import unittest
from pathlib import Path

from django.apps import apps
from django.db import DatabaseError, connection, transaction
from django.test import TestCase

DOC = (
    Path(__file__).resolve().parents[3] / "docs/milestones/05-tao-agent/develop/shared/数据模型.md"
)
_PG = {
    "int4": "integer", "int8": "bigint", "int2": "smallint", "bool": "boolean",
    "_text": "text[]", "_uuid": "uuid[]",
}  # fmt: skip


def dictionary() -> dict[str, dict[str, tuple[str, bool]]]:
    """从数据字典读出每张表的列、类型和是否可空。"""
    body = DOC.read_text(encoding="utf-8").split("## 数据字典", 1)[1].split("## 关键事务", 1)[0]
    parts = re.split(r"^#### `(\w+)` .+$", body, flags=re.M)
    out = {}
    for name, text in zip(parts[1::2], parts[2::2], strict=True):
        found = re.findall(
            r"^\| `(\w+)` \| `([^`]+)` \| (是|否) \|", text.split("| 约束或索引 |")[0], re.M
        )
        out[name] = {col: (typ, null == "是") for col, typ, null in found}
    return out


class SchemaTests(TestCase):
    """结构对照。"""

    @unittest.skipUnless(DOC.exists(), "没有挂载文档目录")
    def test_tables_match_data_dictionary(self):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT table_name, column_name, udt_name, is_nullable = 'YES' FROM information_schema.columns"
                " WHERE table_schema = 'public'"
            )
            actual: dict[str, dict] = {}
            for table, col, udt, null in cur.fetchall():
                actual.setdefault(table, {})[col] = (_PG.get(udt, udt), null)
        for table, cols in dictionary().items():
            self.assertEqual(actual[table], cols, table)

    def test_models_match_tables(self):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='public'"
            )
            actual: dict[str, set] = {}
            for table, col in cur.fetchall():
                actual.setdefault(table, set()).add(col)
        mapped = [m for m in apps.get_models() if m.__module__.startswith("tao.")]
        self.assertEqual(len(mapped), 41)
        for model in mapped:
            cols = {f.column for f in model._meta.local_concrete_fields}
            self.assertEqual(cols, actual[model._meta.db_table], model._meta.db_table)

    def test_runtime_roles_cannot_change_immutable_tables(self):
        for role in ("tao_web", "tao_worker"):
            for sql in (
                "UPDATE board_version SET version_no = 2",
                "DELETE FROM audit_log",
                "UPDATE audit_log SET action = 'x'",
                "UPDATE caliber_confirmation SET caliber_id = 'x'",
                "ALTER TABLE board ADD COLUMN x integer",
            ):
                with self.subTest(role=role, sql=sql), self.assertRaises(DatabaseError):
                    with transaction.atomic(), connection.cursor() as cur:
                        cur.execute(f"SET LOCAL ROLE {role}")
                        cur.execute(sql)
