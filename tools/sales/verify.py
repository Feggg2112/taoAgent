"""使用只读账号按引擎执行相同基准，逐题比较结果。"""

import re
import sys

import psycopg
import pymysql

from lab import ROOT, connect, schema

# 固定样本 505 的基准，金额单位为分。可单独验证一套环境，无需另两个库在线。
EXPECTED_ROWS = {
    "regions": 4,
    "cities": 12,
    "stores": 48,
    "warehouses": 4,
    "suppliers": 16,
    "categories": 12,
    "products": 96,
    "skus": 288,
    "customers": 24000,
    "purchases": 5134,
    "orders": 141010,
    "items": 494080,
    "payments": 171164,
    "shipments": 172814,
    "shipment_items": 453967,
    "refunds": 14690,
    "stock_moves": 461988,
}
EXPECTED_CHECKS = [
    [("0",)],
    [("0",)],
    [("0",)],
    [("0",)],
    [("11451948550", "92066794", "11359881756", "129594")],
    [("224810392", "1842936", "754785", "222967456")],
    [("华东", "上海", "上海中心店", "85", "7120722")],
    [("8", "427436", "106859")],
    [("cancelled", "11416"), ("completed", "129560"), ("paid", "9"), ("partial", "25")],
    [("11755", "14690", "4643")],
    [("25903", "43229", "2935")],
    [("0",)],
]


def check(engine):
    """仅按引擎适配月份函数及权限拒绝方式，保留原有双库的驱动依赖。"""
    if engine in ("ms", "doris"):
        import pymssql

        from extra import connect_extra

        db = connect_extra(engine)
        denied = (pymssql.DatabaseError, pymysql.MySQLError)
    elif engine in ("pg", "my"):
        db = connect(engine)
        denied = (psycopg.errors.InsufficientPrivilege, pymysql.err.OperationalError)
    else:
        raise ValueError(engine)
    with db, db.cursor() as cur:
        result = []
        for table in schema:
            cur.execute(f"select count(*) from {table}")
            result.append((table, cur.fetchone()[0]))
        print(engine, result, flush=True)
        for sql in (ROOT / "checks.sql").read_text().split(";"):
            if sql.strip():
                if engine in ("ms", "doris"):
                    sql = re.sub(r"extract\(month from (\w+)\)", r"month(\1)", sql)
                cur.execute(sql)
                rows = [tuple(str(v) for v in row) for row in cur.fetchall()]
                print(sql.strip().splitlines()[0], rows, flush=True)
                result.append(rows)
        if engine == "pg":
            db.rollback()
            cur.execute("set transaction read write")
        try:
            # Doris DUPLICATE KEY 表不支持 UPDATE，改用空 INSERT 核实写权限。
            if engine == "doris":
                cur.execute("insert into orders select * from orders where 1=0")
            else:
                cur.execute("update orders set id=id where 1=0")
        except denied as exc:
            if engine == "my" and exc.args[0] != 1142:
                raise
            if engine == "ms" and exc.args[0] != 229:
                raise
            if engine == "doris" and not any(
                token in str(exc).lower() for token in ("denied", "privilege")
            ):
                raise
            print(engine, "拒绝写入")
            if engine in ("pg", "my"):
                db.rollback()
        else:
            raise RuntimeError("可写")
        if dict(result[: len(schema)]) != EXPECTED_ROWS:
            raise ValueError(f"{engine} 与固定行数不符")
        for index, (actual, expected) in enumerate(
            zip(result[len(schema) :], EXPECTED_CHECKS, strict=True), start=1
        ):
            if actual != expected:
                raise ValueError(f"{engine} 第 {index} 题与固定基准不符")
        return result


if __name__ == "__main__":
    for engine in sys.argv[1:] or ["pg", "my"]:
        check(engine)
