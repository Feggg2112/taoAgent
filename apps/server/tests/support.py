"""后端单元测试共用的真实库基类与并发辅助函数。"""

import threading
from concurrent.futures import ThreadPoolExecutor

from django.db import connection
from django.test import TransactionTestCase


def in_threads(count: int, work) -> list:
    """用屏障让多个线程同时开始执行，每个线程使用独立的数据库连接。"""
    gate = threading.Barrier(count)

    def run(i):
        try:
            gate.wait(10)
            return work(i)
        finally:
            connection.close()

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(run, range(count)))


class RealDbTestCase(TransactionTestCase):
    """需要真实提交或并发事务的测试基类。

    业务表均为 ``managed = False``，Django 自带的清理不会清空它们，这里在每条用例后统一截断。
    """

    def _fixture_teardown(self):
        super()._fixture_teardown()
        with connection.cursor() as cur:
            cur.execute(
                "SELECT string_agg(quote_ident(tablename), ', ') FROM pg_tables"
                " WHERE schemaname = 'public' AND tablename <> 'django_migrations'"
            )
            tables = cur.fetchone()[0]
            if tables:
                cur.execute(f"TRUNCATE {tables} CASCADE")
