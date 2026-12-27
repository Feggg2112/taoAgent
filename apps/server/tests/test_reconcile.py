"""四库逐区对账的规则：任何一处不同都要发现，行的先后不影响结果。"""

import unittest

import sqlalchemy as sa
from django.test import SimpleTestCase

from tao.query.reconcile import GroupFact, exact_int, reconcile
from tests.samples import DECEMBER, enabled_samples, raw_connection

BASE = {name: GroupFact(n, h) for name, (_, n, h) in DECEMBER.items()}
ROWS = [(name, f.orders, f.checksum) for name, f in BASE.items()]
DBS = ("pg", "my", "ms", "doris")


def run(**changed):
    """四库默认都与基准相同，按参数替换其中几库的结果。``None`` 表示该库没有结果。"""
    results = {db: changed.get(db, ROWS) for db in DBS}
    return reconcile(
        {k: v for k, v in results.items() if v is not None}, sources=DBS, expected=BASE
    )


class ReconcileTests(SimpleTestCase):
    """产品说明列出的正反例。"""

    def test_same_values_in_any_order_pass(self):
        self.assertEqual(run(ms=list(reversed(ROWS))), [])

    def test_every_kind_of_difference_is_reported(self):
        first, second, *rest = ROWS
        cases = {
            "删一区": (ROWS[1:], {"分组缺失"}),
            "多一区": ([*ROWS, ("东北", 1, 1)], {"多出分组"}),
            "区域重复": ([*ROWS, first], {"分组重复"}),
            "改一单": ([(first[0], first[1] + 1, first[2]), second, *rest], {"订单数"}),
            "校验和差 1": ([(first[0], first[1], first[2] + 1), second, *rest], {"订单号校验和"}),
            "对调两区": (
                [(first[0], *second[1:]), (second[0], *first[1:]), *rest],
                {"订单数", "订单号校验和"},
            ),
            "没有任何行": ([], {"分组缺失"}),
        }
        for name, (rows, items) in cases.items():
            with self.subTest(name):
                found = run(doris=rows)
                self.assertEqual({m.item for m in found}, items)
                self.assertTrue(all("doris" in m.source for m in found))

    def test_missing_database_fails(self):
        self.assertEqual([m.item for m in run(ms=None)], ["来源缺失"])

    def test_cross_check_works_without_baseline(self):
        other = [(n, c, h + 1) for n, c, h in ROWS]
        found = reconcile({"pg": ROWS, "my": other}, sources=("pg", "my"))
        self.assertEqual(len(found), 4)

    def test_float_is_rejected(self):
        self.assertEqual(exact_int("19925143377196969306"), 19925143377196969306)
        for bad in (1.0, "1.5", True):
            with self.assertRaises((TypeError, ValueError)):
                exact_int(bad)


@unittest.skipUnless(enabled_samples(), "未设置 TAO_SAMPLES")
class SampleDatabaseTests(SimpleTestCase):
    """探针模式的语句在真实样本上与固定基准一致。"""

    def test_probe_statement(self):
        from tao.query.management.commands.reconcile_sources import probe_sql

        results = {}
        for engine in enabled_samples():
            with raw_connection(engine) as con:
                results[engine] = [tuple(r) for r in con.execute(sa.text(probe_sql(engine)))]
        self.assertEqual(reconcile(results, sources=enabled_samples(), expected=BASE), [])
