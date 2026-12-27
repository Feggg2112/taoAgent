"""恢复已初始化的本机样本服务，等待可查询后逐项核对。不会创建或导入数据。"""

import argparse
import os
import subprocess
import time

import psycopg
import pymssql
import pymysql

from extra import connect_extra
from lab import ROOT, connect
from verify import check

SERVICES = {
    "my": ["mysql"],
    "pg": ["pg"],
    "ms": ["sqlserver"],
    "doris": ["fe", "be"],
}


def wait_for(engine):
    """只通过只读账号探测真实表，FE 可连但 BE 未就绪时继续等待。"""
    deadline = time.monotonic() + 180
    while True:
        try:
            open_db = connect_extra if engine in ("ms", "doris") else connect
            with open_db(engine) as db, db.cursor() as cur:
                cur.execute("SELECT id FROM regions WHERE id = 1")
                if cur.fetchone() == (1,):
                    return
        except (pymssql.Error, pymysql.MySQLError, psycopg.Error):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{engine} 未就绪，请核实容器、卷和初次导入状态")
        time.sleep(3)


def main():
    """无参数时启动并核对四库，也可仅指定若干引擎。"""
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("engines", nargs="*", metavar="ENGINE", help="my pg ms doris")
    cli.add_argument("--restart", action="store_true", help="重启选中服务后核对")
    args = cli.parse_args()
    selected = args.engines or list(SERVICES)
    if set(selected) - SERVICES.keys():
        cli.error("仅支持 my pg ms doris")
    os.chdir(ROOT)
    services = [svc for engine in selected for svc in SERVICES[engine]]
    subprocess.run(
        ["docker", "compose", "restart" if args.restart else "start", *services],
        check=True,
    )
    for engine in selected:
        wait_for(engine)
        check(engine)
    print("通过行数、业务基准和拒写检查", *selected)


if __name__ == "__main__":
    main()
