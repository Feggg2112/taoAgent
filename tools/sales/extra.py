"""用既有固定样本初始化独立 SQL Server 或 Doris。拒绝覆盖已存在的库。"""

import argparse
import base64
import json
import re
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

import pymssql
import pymysql

from lab import generate, schema, secret


def key(name):
    """本地生成的凭据仅允许固定字符集，避免误将任意文本拼入 DDL。"""
    value = secret(name)
    if not re.fullmatch(r"Aa9![a-f0-9]{44}", value):
        raise ValueError("本地凭据格式异常")
    return value


def connect_extra(engine, admin=False, empty=False):
    """按固定回环端口连接，空密码仅用于新 Doris 的首次初始化。"""
    password = key(engine if admin else engine + "_reader")
    database = None if admin else "sales_lab"
    if engine == "ms":
        return pymssql.connect(
            server="127.0.0.1",
            port=21433,
            user="sa" if admin else "analyst",
            password=password,
            database=database or "master",
            login_timeout=10,
            timeout=150,
            autocommit=True,
        )
    if engine != "doris":
        raise ValueError(engine)
    return pymysql.connect(
        host="127.0.0.1",
        port=29030,
        user="root" if admin else "analyst",
        password="" if empty else password,
        database=database,
        autocommit=True,
        connect_timeout=8,
        read_timeout=150,
        charset="utf8mb4",
    )


def create_tables(cur, ms):
    """支付金额按 BIGINT 入库，以免 SQL Server 汇总分值溢出。"""
    types = {"s": "nvarchar(64)" if ms else "varchar(192)", "t": "datetime", "": "int"}
    for table, fields in schema.items():
        cols = ["id int primary key" if ms else "id int not null"]
        refs = []
        for field in fields.split():
            spec, _, parent = field.partition("@")
            name, _, kind = spec.partition(":")
            dtype = "bigint" if name.endswith("_cents") else types[kind]
            cols.append(f"{name} {dtype} not null")
            if parent and ms:
                refs.append(f"foreign key ({name}) references {parent}(id)")
        suffix = (
            ""
            if ms
            else (
                ' duplicate key(id) distributed by hash(id) buckets 1 properties ("replication_num"="1")'
            )
        )
        cur.execute(f"create table {table} ({','.join(cols + refs)}){suffix}")


def stream(table, path, expected):
    """直接向本地 BE 导入完整表，核对所有行均已可见，拒绝重定向。"""
    auth = base64.b64encode(("root:" + key("doris")).encode()).decode()
    conn = HTTPConnection("127.0.0.1", 28040, timeout=240)
    try:
        with path.open("rb") as data:
            conn.request(
                "PUT",
                f"/api/sales_lab/{table}/_stream_load",
                body=data,
                headers={
                    "Authorization": "Basic " + auth,
                    "Content-Length": str(path.stat().st_size),
                    "Expect": "100-continue",
                    "strict_mode": "true",
                    "max_filter_ratio": "0",
                },
            )
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError((table, response.status))
            result = json.load(response)
            if result["Status"] != "Success" or result["NumberLoadedRows"] != expected:
                raise RuntimeError((table, result["Status"], result.get("Message")))
    finally:
        conn.close()


def load_doris():
    """分批生成临时 TSV，逐表上传，避免逐行提交。仅使用固定样本。"""
    with TemporaryDirectory() as tmp:
        counts = dict.fromkeys(schema, 0)
        for batch in generate():
            for table, rows in batch.items():
                with (Path(tmp) / table).open("a", encoding="utf-8") as out:
                    for row in rows:
                        out.write("\t".join(map(str, row)) + "\n")
                counts[table] += len(rows)
        for table, count in counts.items():
            stream(table, Path(tmp) / table, count)
            print(table, count, flush=True)


def check_backend(cur):
    """确认 BE 已经注册且能够提供服务，避免初始化中途改密影响首次注册。"""
    cur.execute("show backends")
    alive = [d[0].lower() for d in cur.description].index("alive")
    if not any(str(row[alive]).lower() in ("true", "1") for row in cur.fetchall()):
        raise RuntimeError("等待 Doris BE 就绪后重试")


def seed(engine):
    """先检查授权和服务状态，再建新库，导入完整后才开放只读账号。"""
    ms = engine == "ms"
    try:
        db = connect_extra(engine, True)
    except pymysql.err.OperationalError as exc:
        if ms or exc.args[0] != 1045:
            raise
        with connect_extra(engine, True, empty=True) as init, init.cursor() as cur:
            check_backend(cur)
            cur.execute("set password for 'admin'@'%%' = password(%s)", (key(engine),))
            cur.execute("set password = password(%s)", (key(engine),))
        db = connect_extra(engine, True)
    with db, db.cursor() as cur:
        if not ms:
            check_backend(cur)
        # 无 IF NOT EXISTS，避免误重灌。
        cur.execute("create database sales_lab")
        cur.execute("use sales_lab")
        create_tables(cur, ms)
        reader = key(engine + "_reader")
        if ms:
            for batch in generate():
                for table in schema:
                    if batch[table]:
                        db.bulk_copy(table, batch[table], check_constraints=True)
            cur.execute(
                f"create login analyst with password = '{reader}', default_database=sales_lab"
            )
            cur.execute("create user analyst for login analyst")
            cur.execute("grant select on schema::dbo to analyst")
        else:
            load_doris()
            cur.execute("create user 'analyst'@'%%' identified by %s", (reader,))
            cur.execute("grant select_priv on sales_lab.* to 'analyst'@'%'")
    print(engine, "完成")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("engine", choices=("ms", "doris"))
    seed(cli.parse_args().engine)
