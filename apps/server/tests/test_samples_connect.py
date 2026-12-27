"""目标镜像内四种驱动的只读连通。只在设置 TAO_SAMPLES 时执行。"""

import unittest

import sqlalchemy as sa
from django.test import SimpleTestCase

from tests.samples import enabled_samples, raw_connection, sales_analysis, sales_catalog


class SampleTests(SimpleTestCase):
    """样例自身的检查。"""

    def test_example_plans_only_use_known_fields(self):
        catalog, analysis = sales_catalog(), sales_analysis()
        self.assertEqual(len(analysis.plans), 4)
        for plan in analysis.plans:
            self.assertIsNotNone(catalog.identity(plan.base.table))
            self.assertTrue(
                all(catalog.field(f.field) for f in plan.filters if hasattr(f, "field"))
            )

    @unittest.skipUnless(enabled_samples(), "未设置 TAO_SAMPLES")
    def test_drivers_connect(self):
        for engine in enabled_samples():
            with self.subTest(engine=engine), raw_connection(engine) as con:
                self.assertEqual(
                    int(con.execute(sa.text("select count(*) from orders")).scalar()), 141010
                )
