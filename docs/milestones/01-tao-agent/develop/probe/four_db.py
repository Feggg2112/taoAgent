"""第一期四库候选驱动实测：只读探针，不是应用代码。

用法：python four_db.py pg|my|ms|doris [结果文件.json]
密码由本程序从 tools/sales/.env.*_reader 读取。所有输出先替换掉密码再打印。
计划取自同级目录的《查询计划与页面协议》，不改样本：差异都用查询参数或常量输入模拟。
"""

import ast
import json
import re
import sys
import threading
import time
import warnings
from datetime import datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.pool import NullPool

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
DB = {
    "my": ("mysql+pymysql", 23306, "PyMySQL"),
    "pg": ("postgresql+psycopg", 25432, "psycopg"),
    "ms": ("mssql+mssqlpython", 21433, "mssql-python"),
    "doris": ("mysql+pymysql", 29030, "PyMySQL"),
}
E = sys.argv[1]
DIALECT, PORT, DRIVER = DB[E]
SECRET = (ROOT / f"tools/sales/.env.{E}_reader").read_text().rstrip("\r\n")
NOW = datetime(2026, 12, 26, 12)
LAST = datetime(2026, 12, 21)  # 样本最后一单在 12 月 20 日
ROWS = []
WARN = []
warnings.showwarning = lambda m, *a, **k: WARN.append(str(m))


def clean(x):
    """任何要打印或写文件的文字都经过这里，去掉密码。"""
    return str(x).replace(SECRET, "***")


def record(kind, item, expect, actual, ok, how="真实连接"):
    ROWS.append(dict(kind=kind, item=item, expect=clean(expect), actual=clean(actual), ok=ok, how=how))
    mark = {True: "通过", False: "不符", None: "记录"}[ok]
    print(f"{mark} | {kind} | {item} | 预期 {clean(expect)} | 实测 {clean(actual)}", flush=True)


def attempt(kind, item, expect, fn, how="真实连接"):
    """fn 返回 (实测, 是否符合)。出错也记录，不中断后面的检查。"""
    try:
        actual, ok = fn()
    except Exception as e:  # noqa: BLE001 探针需要记录任何失败
        actual, ok = f"{type(e).__name__}: {clean(e).splitlines()[0][:220]}", False
    record(kind, item, expect, actual, ok, how)
    return ok


def engine(**extra):
    args = {
        "my": {"ssl": {"check_hostname": False}, "charset": "utf8mb4"},
        "doris": {"charset": "utf8mb4"},
    }.get(E, {})
    query = {"Encrypt": "yes", "TrustServerCertificate": "yes"} if E == "ms" else {}
    url = sa.URL.create(DIALECT, "analyst", SECRET, "127.0.0.1", PORT, "sales_lab", query=query)
    return sa.create_engine(url, poolclass=NullPool, connect_args=args | extra)


ENG = engine()

# ---------------------------------------------------------------- 目录与计划
CATALOG = {
    "tb_orders": ("orders", {"fd_o_id": "id", "fd_o_store": "store_id", "fd_o_at": "ordered_at", "fd_o_status": "status", "fd_o_due": "due_cents"}),
    "tb_payments": ("payments", {"fd_p_id": "id", "fd_p_order": "order_id", "fd_p_status": "status", "fd_p_amount": "amount_cents", "fd_p_at": "paid_at"}),
    "tb_refunds": ("refunds", {"fd_r_id": "id", "fd_r_payment": "payment_id", "fd_r_item": "item_id", "fd_r_amount": "amount_cents", "fd_r_at": "refunded_at"}),
    "tb_stores": ("stores", {"fd_s_id": "id", "fd_s_city": "city_id"}),
    "tb_cities": ("cities", {"fd_c_id": "id", "fd_c_region": "region_id"}),
    "tb_regions": ("regions", {"fd_g_id": "id", "fd_g_name": "name"}),
}
TEXT, TIME = {"status", "name"}, {"ordered_at", "paid_at", "refunded_at"}
RELATION = {
    "rl_payment_order": ("tb_payments", "fd_p_order", "tb_orders", "fd_o_id"),
    "rl_refund_payment": ("tb_refunds", "fd_r_payment", "tb_payments", "fd_p_id"),
    "rl_order_store": ("tb_orders", "fd_o_store", "tb_stores", "fd_s_id"),
    "rl_store_city": ("tb_stores", "fd_s_city", "tb_cities", "fd_c_id"),
    "rl_city_region": ("tb_cities", "fd_c_region", "tb_regions", "fd_g_id"),
}
# 业务键单独登记，核对时只用它，不读上面的关系
IDENTITY = {"tb_orders": "fd_o_id", "tb_payments": "fd_p_id", "tb_refunds": "fd_r_id", "tb_stores": "fd_s_id", "tb_cities": "fd_c_id", "tb_regions": "fd_g_id"}
REFERENCE = {("tb_payments", "tb_orders"): "fd_p_order", ("tb_refunds", "tb_payments"): "fd_r_payment", ("tb_orders", "tb_stores"): "fd_o_store", ("tb_stores", "tb_cities"): "fd_s_city", ("tb_cities", "tb_regions"): "fd_c_region"}
DOC = (HERE.parent / "查询计划与页面协议.md").read_text(encoding="utf-8")
ANALYSIS = next(json.loads(x) for x in re.findall(r"```json\n(.*?)```", DOC, flags=re.S) if '"tao.analysis/1.0"' in x)
PLANS = {p["id"]: p for p in ANALYSIS["plans"]}


def sqltype(col):
    return sa.Unicode(64) if col in TEXT else sa.DateTime() if col in TIME else sa.BigInteger()


def real(tid):
    name, fields = CATALOG[tid]
    return sa.table(name, *[sa.column(c, sqltype(c)) for c in fields.values()])


def constant(tid, rows):
    """用常量代替整张表，作为独立测试输入，不碰样本。"""
    name, fields = CATALOG[tid]
    cols = list(fields.values())
    one = [sa.select(*[sa.cast(sa.literal(v, sqltype(c)), sqltype(c)).label(c) for c, v in zip(cols, r)]) for r in rows]
    return (sa.union_all(*one) if len(one) > 1 else one[0]).cte("t_" + name)


class Tables:
    def __init__(self, given=None):
        self.t = {tid: (given or {}).get(tid) if given and tid in given else real(tid) for tid in CATALOG}

    def __getitem__(self, tid):
        return self.t[tid]


def col(tab, fid):
    return next(tab.c[f[fid]] for _, f in CATALOG.values() if fid in f)


def month(d, k):
    y, m = divmod(d.year * 12 + d.month - 1 + k, 12)
    return datetime(y, m + 1, 1)


def bounds(plan, param, values):
    p = next(x for x in plan["params"] if x["id"] == param)
    v = values.get(param, p["default"])
    end = month(NOW, v["offset"] + 1)  # offset 是最后一个月，length 往前数
    return month(end, -v["length"]), end


def condition(c, f, plan, values):
    if "param" in f:
        if f["op"] == "in_window":
            a, b = bounds(plan, f["param"], values)
            b = values.get("_end") or b
            return sa.and_(c >= a, c < b)
        v = values.get(f["param"])
        if v is None:
            return None
        return c.in_(v) if f["op"] == "in" else sa.cast(c, sa.String(64)) == str(v)
    return {"eq": lambda: c == f["value"], "not_in": lambda: sa.or_(c.not_in(f["value"]), c.is_(None))}[f["op"]]()


def key_hash(c):
    """键校验和：MD5 前 14 位十六进制转整数。四种数据库写法不同，结果相同。"""
    n = str(c.compile(dialect=ENG.dialect))
    return sa.literal_column({
        "pg": f"(('x'||substr(md5({n}::text),1,14))::bit(56)::bigint)::numeric",
        "my": f"CAST(CONV(SUBSTRING(MD5({n}),1,14),16,10) AS DECIMAL(38,0))",
        "ms": f"CAST(CAST(SUBSTRING(HASHBYTES('MD5',CAST({n} AS varchar(64))),1,7) AS bigint) AS decimal(38,0))",
        "doris": f"CAST(CONV(SUBSTRING(MD5(CAST({n} AS STRING)),1,14),16,10) AS DECIMAL(38,0))",
    }[E])


def bucket(c):
    n = str(c.compile(dialect=ENG.dialect))
    return sa.literal_column({"pg": f"to_char({n},'YYYY-MM')", "my": f"DATE_FORMAT({n},'%Y-%m')", "ms": f"CONVERT(char(7),{n},126)", "doris": f"DATE_FORMAT({n},'%Y-%m')"}[E])


def main_query(plan, T, values, relation=None, tamper=None):
    """按计划取数，同时返回每组的行数、键数和键校验和。"""
    rel = {**RELATION, **(relation or {})}
    b = T[plan["base"]["table"]].alias("b")
    env, src = {"base": b}, b
    for lk in plan["lookups"]:
        cur = b
        for r in lk["path"]:
            _, ff, tt, tf = rel[r]
            nxt = T[tt].alias(f"{lk['id']}_{r}")
            src = src.outerjoin(nxt, col(cur, ff) == col(nxt, tf))
            cur = nxt
        env[lk["id"]] = cur
    where = [w for f in plan["filters"] if "field" in f and (w := condition(col(env[f["at"]], f["field"]), f, plan, values)) is not None]
    where += [w for f in plan["filters"] if "targets" in f and (w := condition(col(env[f["targets"][0]["at"]], f["targets"][0]["field"]), f, plan, values)) is not None]
    gid = plan["base"]["grain"][0]
    pick = [col(b, gid).label("k")]
    dim = plan["dimensions"][0] if plan.get("dimensions") else None
    if dim:
        d = col(env[dim["at"]], dim["field"])
        pick.append((bucket(d) if dim.get("bucket") else d).label("d"))
    if plan["base"]["table"] == "tb_refunds":
        pick.append(col(env["lk_payment"], "fd_p_order").label("o"))
    if plan["mode"] == "detail":
        pick += [col(b, "fd_o_at").label("at"), col(env["lk_region"], "fd_g_name").label("region")]
    q = sa.select(*pick).select_from(src).where(*where)
    if tamper:
        q = tamper(q)
    kept = q.cte("kept")
    out, val = kept, {}
    for ru in plan["rollups"]:
        f = T[ru["table"]].alias("f_" + ru["id"])
        src2, cur = f, f
        for r in ru["path"][:-1]:
            _, ff, tt, tf = rel[r]
            nxt = T[tt].alias(f"{ru['id']}_{r}")
            src2, cur = src2.join(nxt, col(cur, ff) == col(nxt, tf)), nxt
        key = col(cur, rel[ru["path"][-1]][1])
        ms = ru["measures"][0]
        cte = (
            sa.select(key.label("k"), sa.func.sum(col(f, ms["field"])).label("v"))
            .select_from(src2)
            .where(*[condition(col(f, x["field"]), x, plan, values) for x in ru["filters"]], key.in_(sa.select(kept.c.k)))
            .group_by(key)
            .cte(ru["id"])
        )
        out = out.outerjoin(cte, cte.c.k == kept.c.k)
        val[ms["id"]] = sa.func.coalesce(cte.c.v, 0)
    if plan["mode"] == "detail":
        net = val["ms_paid"] - val["ms_refund"]
        return kept, sa.select(kept.c.k, kept.c.at, kept.c.region, val["ms_paid"].label("paid"), val["ms_refund"].label("refund"), net.label("net")).select_from(out)
    measure = [sa.func.count().label("n"), sa.func.count(sa.distinct(kept.c.k)).label("keys"), sa.func.sum(key_hash(kept.c.k)).label("h")]
    if val:
        measure.append(sa.func.sum(val["ms_paid"] - val["ms_refund"]).label("net"))
    else:
        measure.append(sa.func.count(sa.distinct(kept.c.o)).label("net"))
    if not dim:
        return kept, sa.select(*measure).select_from(out)
    return kept, sa.select(kept.c.d, *measure).select_from(out).group_by(kept.c.d)


def keymap(T, tid, fields, name):
    """每个业务键只留一行。n 大于 1 说明键重复，核对不能通过。"""
    a = T[tid].alias("a_" + name)
    k = col(a, IDENTITY[tid])
    return sa.select(k.label("k"), *[sa.func.min(col(a, f)).label(f) for f in fields], sa.func.count().label("n")).group_by(k).subquery("m_" + name)


def base_query(plan, T, values):
    """基准：每张事实表单独取数，只用登记的业务键找归属。"""
    bt = plan["base"]["table"]
    dim = plan["dimensions"][0] if plan.get("dimensions") else None
    chain = [("tb_orders", "tb_stores"), ("tb_stores", "tb_cities"), ("tb_cities", "tb_regions")]
    filters = [f for f in plan["filters"] if "field" in f]

    def located(root, root_col, tag):
        """从某个订单号出发，取区域、时间、状态。"""
        maps = keymap(T, "tb_orders", ["fd_o_at", "fd_o_status", "fd_o_store"], tag + "o")
        src = root.join(maps, maps.c.k == root_col)
        cur = maps
        for i, (a, z) in enumerate(chain):
            nxt = keymap(T, z, [REFERENCE[chain[i + 1]]] if i < 2 else ["fd_g_name"], f"{tag}{i}")
            src = src.outerjoin(nxt, nxt.c.k == cur.c[REFERENCE[a, z]])
            cur = nxt
        return src, maps, cur

    def region_of(maps, last):
        return bucket(maps.c.fd_o_at) if dim and dim.get("bucket") else last.c.fd_g_name

    def where(maps, last):
        ref = {"fd_g_name": last.c.fd_g_name, "fd_o_at": maps.c.fd_o_at, "fd_o_status": maps.c.fd_o_status}
        return [w for f in filters if (w := condition(ref[f["field"]], f, plan, values)) is not None]

    b = T[bt].alias("b")
    src, maps, last = located(b, col(b, IDENTITY[bt]), "x")
    k = col(b, IDENTITY[bt])
    head = [region_of(maps, last).label("d")] if dim else []
    group = [region_of(maps, last)] if dim else []
    qs = {"base": sa.select(*head, sa.func.count().label("n"), sa.func.count(sa.distinct(k)).label("keys"), sa.func.sum(key_hash(k)).label("h"), sa.func.max(maps.c.n).label("dup")).select_from(src).where(*where(maps, last)).group_by(*group)}
    for ru in plan["rollups"]:
        f = T[ru["table"]].alias("f")
        if ru["table"] == "tb_refunds":
            pay = keymap(T, "tb_payments", ["fd_p_order"], ru["id"] + "p")
            root, own = f.join(pay, pay.c.k == col(f, REFERENCE["tb_refunds", "tb_payments"])), pay.c.fd_p_order
        else:
            root, own = f, col(f, REFERENCE["tb_payments", "tb_orders"])
        src, maps, last = located(root, own, ru["id"][3:])
        head = [region_of(maps, last).label("d")] if dim else []
        group = [region_of(maps, last)] if dim else []
        qs[ru["id"]] = sa.select(*head, sa.func.sum(col(f, ru["measures"][0]["field"])).label("v")).select_from(src).where(*[condition(col(f, x["field"]), x, plan, values) for x in ru["filters"]], *where(maps, last)).group_by(*group)
    return qs


def num(v):
    return 0 if v is None else int(Decimal(str(v)))


def run_main(con, plan, T, values, **kw):
    _, q = main_query(plan, T, values, **kw)
    return {(r.d if hasattr(r, "d") else "*"): (num(r.n), num(r.keys), num(r.h), num(r.net)) for r in con.execute(q)}


def run_base(con, plan, T, values):
    out = {}
    for name, q in base_query(plan, T, values).items():
        for r in con.execute(q):
            d = r.d if hasattr(r, "d") else "*"
            n, k, h, net = out.get(d, (0, 0, 0, 0))
            if name == "base":
                n, k, h = num(r.n), num(r.keys), num(r.h)
                net += 0 if num(r.dup) <= 1 else 10**15
            else:
                net += num(r.v) * (-1 if name == "ru_refund" else 1)
            out[d] = (n, k, h, net)
    return out


def verify(con, plan, T, end=lambda rnd, side: None, values=None, **kw):
    """首次不一致就完整重算并复核一次，最多两轮。"""
    prev = None
    for rnd in (1, 2):
        m = run_main(con, plan, T, {**(values or {}), "_end": end(rnd, "main")}, **kw)
        b = run_base(con, plan, T, {**(values or {}), "_end": end(rnd, "base")})
        diff = {d: (m.get(d), b.get(d)) for d in {*m, *b} if m.get(d) != b.get(d)}
        if not diff:
            return "通过", rnd, {}
        if rnd == 2:
            return "未核实" + ("，两次差异相同" if diff == prev else ""), rnd, diff
        prev = diff


def yuan(cents):
    return f"{Decimal(cents) / 100:,.2f}"


# ---------------------------------------------------------------- 检查项
def part_connect():
    k = "连接"
    with ENG.connect() as c:
        ver = {
            "my": "select version()", "pg": "select version()",
            "ms": "select cast(serverproperty('ProductVersion') as nvarchar(64)) + N' ' + cast(serverproperty('Edition') as nvarchar(64))",
            "doris": "select @@version_comment",
        }[E]
        record(k, "服务器版本", "可读取", c.exec_driver_sql(ver).scalar(), None)
        record(k, "驱动与方言", DIALECT, f"SQLAlchemy {sa.__version__}，{DRIVER} {version(DRIVER)}，参数写法 {ENG.dialect.paramstyle}，Python {sys.version.split()[0]}", None)
        tls = {
            "my": "show session status like 'Ssl_cipher'",
            "pg": "select ssl from pg_stat_ssl where pid=pg_backend_pid()",
            "ms": "select cast(connectionproperty('net_transport') as nvarchar(40))",
        }.get(E)
        if tls:
            record(k, "传输", "可读取", list(c.exec_driver_sql(tls).first()), None)


def part_catalog():
    k = "目录"
    src = (ROOT / "tools/sales/lab.py").read_text(encoding="utf-8")
    want = next(ast.literal_eval(n.value) for n in ast.parse(src).body if isinstance(n, ast.Assign) and n.targets[0].id == "schema")
    fields = {t: ["id"] + [x.split(":")[0].split("@")[0] for x in s.split()] for t, s in want.items()}
    fks = {(t, x.split(":")[0].split("@")[0], x.split("@")[1]) for t, s in want.items() for x in s.split() if "@" in x}
    schema = {"pg": "public", "ms": "dbo"}.get(E)

    def tables():
        t0 = time.time()
        got = set(sa.inspect(ENG).get_table_names(schema=schema))
        return f"{len(got)} 张，{time.time() - t0:.2f} 秒", got == set(want)

    def columns():
        t0, bad, types = time.time(), [], {}
        ins = sa.inspect(ENG)
        for t in want:
            cs = ins.get_columns(t, schema=schema)
            if [x["name"] for x in cs] != fields[t]:
                bad.append(t)
            for x in cs:
                types.setdefault(str(x["type"]).split(" COLLATE")[0], 0)
                types[str(x["type"]).split(" COLLATE")[0]] += 1
        return f"{sum(types.values())} 个字段，类型 {types}，不符的表 {bad or '无'}，{time.time() - t0:.2f} 秒", not bad and sum(types.values()) == sum(map(len, fields.values()))

    def keys():
        ins = sa.inspect(ENG)
        pk = sum(ins.get_pk_constraint(t, schema=schema)["constrained_columns"] == ["id"] for t in want)
        got = {(t, f["constrained_columns"][0], f["referred_table"]) for t in want for f in ins.get_foreign_keys(t, schema=schema)}
        if E == "doris":
            return f"主键 {pk} 个，外键 {len(got)} 条", pk == 0 and not got
        return f"主键 {pk} 个，外键 {len(got)} 条", pk == 17 and got == fks

    attempt(k, "表", "17 张", tables)
    attempt(k, "字段", f"{sum(map(len, fields.values()))} 个，名称和顺序一致", columns)
    attempt(k, "主键与外键", "没有声明，读不到" if E == "doris" else f"主键 17 个，外键 {len(fks)} 条", keys)

    def identity():
        with ENG.connect() as c:
            bad = [t for t in want if (r := c.execute(sa.select(sa.func.count(), sa.func.count(sa.distinct(sa.column("id")))).select_from(sa.table(t))).first()) and r[0] != r[1]]
        return f"17 张表的 id 都不重复" if not bad else f"有重复：{bad}", not bad

    attempt(k, "用统计识别业务标识", "id 能认出一行", identity)
    if E == "doris":
        def model():
            with ENG.connect() as c:
                r = c.exec_driver_sql("select column_key, count(*) from information_schema.columns where table_schema='sales_lab' and column_key<>'' group by column_key").fetchall()
            return f"键列标记 {[tuple(x) for x in r]}，反射警告 {len(WARN)} 条", len(r) == 1 and r[0][0] == "DUP"
        attempt(k, "表模型", "标记为 DUP，不保证唯一", model)
    if E in ("ms", "my"):
        def strict_tls():
            if E == "ms":
                url = sa.URL.create(DIALECT, "analyst", SECRET, "127.0.0.1", PORT, "sales_lab", query={"Encrypt": "yes", "TrustServerCertificate": "no"})
                eng = sa.create_engine(url, poolclass=NullPool)
            else:
                eng = sa.create_engine(ENG.url, poolclass=NullPool, connect_args={"ssl_verify_cert": True, "ssl_verify_identity": True})
            try:
                eng.connect().close()
                return "连接成功，证书受信任", None
            except Exception as e:  # noqa: BLE001
                return "被拒绝：" + clean(getattr(e, "orig", e)).splitlines()[0][:140], None
        attempt("连接", "要求校验证书", "样本是自签证书，应被拒绝", strict_tls)
    if E == "ms":
        def spare():
            try:
                import pyodbc
                return f"pyodbc {pyodbc.version}，本机 ODBC 驱动 {pyodbc.drivers() or '无'}", None
            except ImportError:
                return "本机没有 unixODBC，加载失败，没有测", None
        attempt("连接", "备选驱动 pyodbc", "可用时另测", spare)


def part_baseline():
    """样本自带的 12 道题，改由候选驱动执行。答案取自样本的核对脚本。"""
    src = ast.parse((ROOT / "tools/sales/verify.py").read_text(encoding="utf-8"))
    want = next(ast.literal_eval(n.value) for n in src.body if isinstance(n, ast.Assign) and n.targets[0].id == "EXPECTED_CHECKS")
    sqls = [x for x in (ROOT / "tools/sales/checks.sql").read_text(encoding="utf-8").split(";") if x.strip()]

    def all_checks():
        good, bad = 0, []
        with ENG.connect() as c:
            for i, (q, w) in enumerate(zip(sqls, want, strict=True), 1):
                if E in ("ms", "doris"):
                    q = re.sub(r"extract\(month from (\w+)\)", r"month(\1)", q)
                got = [tuple(str(int(v)) if isinstance(v, Decimal) else str(v) for v in r) for r in c.exec_driver_sql(q)]
                good += got == w
                if got != w:
                    bad.append(i)
        return f"{good} 题相同" + (f"，第 {bad} 题不同" if bad else ""), good == 12

    attempt("计划", "样本的 12 道基线题，由候选驱动执行", "12 题与固定答案相同", all_checks)


def part_plan():
    k, T = "计划", Tables()
    with ENG.connect() as c:
        def one(pid, values=None):
            t0 = time.time()
            m = run_main(c, PLANS[pid], T, values or {})
            t1 = time.time()
            b = run_base(c, PLANS[pid], T, values or {}) if PLANS[pid]["base"]["table"] == "tb_orders" else None
            return m, b, t1 - t0, time.time() - t1

        def sales():
            m, b, x, y = one("pl_sales")
            return "，".join(f"{d} {yuan(v[3])} 元 {v[0]} 单" for d, v in sorted(m.items())) + f"；主查询 {x:.2f} 秒，基准 {y:.2f} 秒", m == b and len(m) == 4

        def picked():
            m, b, *_ = one("pl_sales", {"pa_region": ["华东", "华南"]})
            return "，".join(sorted(m)) , m == b and set(m) == {"华东", "华南"}

        def trend():
            m, b, *_ = one("pl_trend")
            return "，".join(f"{d} {yuan(v[3])}" for d, v in sorted(m.items())), m == b and sorted(m) == ["2026-10", "2026-11", "2026-12"]

        def refunds():
            m, *_ = one("pl_refund_orders")
            n, _, _, orders = m["*"]
            alt = c.execute(sa.text("select count(distinct i.order_id), count(*) from refunds r join items i on i.id=r.item_id where r.refunded_at>=:a and r.refunded_at<:b"), {"a": datetime(2026, 10, 1), "b": datetime(2026, 11, 1)}).first()
            return f"{orders} 单，{n} 笔；换用订单行归属得 {alt[0]} 单，{alt[1]} 笔", (orders, n) == tuple(map(int, alt))

        def whole():
            """探针绕过计划的 12 个月上限，用全期数据测规模。"""
            m, b, x, y = one("pl_sales", {"pa_month": {"offset": 0, "length": 36}})
            return f"{sum(v[0] for v in m.values()):,} 单，净额 {yuan(sum(v[3] for v in m.values()))}；主查询 {x:.2f} 秒，基准 {y:.2f} 秒", m == b and sum(v[3] for v in m.values()) == 11359881756

        def sums():
            m, *_ = one("pl_sales")
            return "，".join(f"{d} {v[2]}" for d, v in sorted(m.items())), len(m) == 4

        attempt(k, "各区实收，2026 年 12 月", "四库相同，与基准逐组一致", sales)
        attempt(k, "各区订单号的键校验和", "四库相同", sums)
        attempt(k, "全期 36 个月各区实收合计", "113,598,817.56，与固定答案一致", whole)
        attempt(k, "只看华东、华南", "中文参数正常，只剩两组", picked)
        attempt(k, "近三月实收", "三个月，与基准一致", trend)
        attempt(k, "上上月退款订单数", "两条归属路径结果相同", refunds)

        def injected():
            _, q = main_query(PLANS["pl_order_detail"], T, {"pa_keyword": "1' OR '1'='1"})
            _, q1 = main_query(PLANS["pl_order_detail"], T, {"pa_keyword": "141010"})
            return f"恶意内容返回 {len(c.execute(q).fetchall())} 行，正常订单号返回 {len(c.execute(q1).fetchall())} 行", not c.execute(q).fetchall()

        attempt(k, "检索框输入带引号的恶意内容", "当作普通文字，0 行", injected)

        def pages():
            kept, q = main_query(PLANS["pl_order_detail"], T, {})
            at, key = q.selected_columns.at, q.selected_columns.k
            order = (at.desc(), key.desc())
            whole = [r.k for r in c.execute(q.order_by(*order).limit(151))]
            seen, last = [], None
            for _ in range(3):
                p = q if last is None else q.where(sa.or_(at < last.at, sa.and_(at == last.at, key < last.k)))
                rows = c.execute(p.order_by(*order).limit(50)).fetchall()
                seen, last = seen + [r.k for r in rows], rows[-1]
            return f"三页 {len(seen)} 行，与一次取出的前 150 行{'相同' if seen == whole[:150] else '不同'}", seen == whole[:150]

        attempt(k, "明细按排序键续读三页", "不重复不遗漏", pages)


def part_types():
    k = "类型"
    with ENG.connect() as c:
        def raw():
            r = c.execute(sa.text("select o.ordered_at, p.amount_cents from orders o join payments p on p.order_id=o.id where o.id=1 order by p.id")).first()
            s = c.execute(sa.text("select sum(amount_cents) from payments where status='success'")).scalar()
            return f"时间 {type(r[0]).__name__}，金额 {type(r[1]).__name__}，合计 {type(s).__name__} = {s}", isinstance(r[0], datetime) and Decimal(str(s)) == Decimal(11451948550)

        def exact():
            a, b = sa.bindparam("a", type_=sa.Numeric(18, 2)), sa.bindparam("b", type_=sa.Numeric(18, 2))
            v = c.execute(sa.select(sa.cast(a, sa.Numeric(18, 2)) + sa.cast(b, sa.Numeric(18, 2)), sa.cast(sa.literal(Decimal("1234567890123456.78"), sa.Numeric(18, 2)), sa.Numeric(18, 2))), {"a": Decimal("0.10"), "b": Decimal("0.20")}).first()
            return f"0.10 + 0.20 = {v[0]!r}，大数 {v[1]!r}", v[0] == Decimal("0.30") and v[1] == Decimal("1234567890123456.78")

        def window():
            o = real("tb_orders")
            q = lambda a, b: c.execute(sa.select(sa.func.count()).select_from(o).where(o.c.ordered_at >= a, o.c.ordered_at < b)).scalar()
            days = [q(datetime(2026, 12, 1) + timedelta(d), datetime(2026, 12, 2) + timedelta(d)) for d in range(31)]
            whole = q(datetime(2026, 12, 1), datetime(2027, 1, 1))
            return f"整月 {whole} 单，逐日相加 {sum(days)} 单，20 日 {days[19]} 单，21 日以后 {sum(days[20:])} 单", whole == sum(days) and days[19] and not sum(days[20:])

        attempt(k, "时间、整数金额与合计", "datetime，合计 11,451,948,550 分不丢位", raw)
        attempt(k, "十进制参数与精度", "得 0.30，18 位金额不变", exact)
        attempt(k, "月份边界", "整月等于逐日相加，最后一单在 20 日", window)


def part_semantics():
    k, how = "计算语义", "真实连接，常量输入"
    with ENG.connect() as c:
        def text():
            w = {"my": "utf8mb4", "ms": "N"}.get(E)
            u = lambda s: f"N'{s}'" if w == "N" else f"'{s}'"
            q = "select count(distinct x), {b} from (select {a} x union all select {l} union all select {s}) t"
            strict = {"pg": "count(distinct x)", "doris": "count(distinct x)", "my": "count(distinct x collate utf8mb4_0900_bin)", "ms": "count(distinct x collate Latin1_General_100_BIN2)"}[E]
            strict2 = {"ms": ", count(distinct convert(varbinary(256), x))"}.get(E, "")
            r = c.exec_driver_sql(q.format(a=u("A001"), l=u("a001"), s=u("A001 "), b=strict + strict2)).first()
            return f"默认 {r[0]} 组，指定比较规则后 {r[1]} 组" + (f"，按字节比较 {r[2]} 组" if len(r) > 2 else ""), r[-1] == 3

        def nulls():
            sm = {"my": "signed", "doris": "bigint"}.get(E, "bigint")
            r = c.exec_driver_sql(f"select count(*), sum(v), sum(coalesce(v,0)), sum(case when v is null then 1 else 0 end) from (select cast(100 as {sm}) v union all select cast(null as {sm})) t").first()
            return f"行数 {r[0]}，合计 {r[1]}，空值行 {r[3]}", (int(r[0]), int(r[1]), int(r[3])) == (2, 100, 1)

        def zero():
            try:
                v = c.exec_driver_sql("select 10 / nullif(a, 0), 10 / a from (select 0 a) t").first()
                return f"用 nullif 得 {v[0]}，直接除得 {v[1]}", v[0] is None
            except Exception as e:  # noqa: BLE001
                c.rollback()
                v = c.exec_driver_sql("select 10 / nullif(a, 0) from (select 0 a) t").scalar()
                return f"用 nullif 得 {v}，直接除报错 {type(e.__cause__ or e).__name__}", v is None

        def exact_match():
            u = lambda s: f"N'{s}'" if E == "ms" else f"'{s}'"
            t = f"(select {u('A001')} x union all select {u('a001')} union all select {u('A001 ')}) t"
            plain = c.exec_driver_sql(f"select count(*) from {t} where x = {u('A001')}").scalar()
            how_to = {"my": f"x collate utf8mb4_0900_bin = {u('A001')}", "ms": f"x collate Latin1_General_100_BIN2 = {u('A001')} and datalength(x) = datalength({u('A001')})"}.get(E, f"x = {u('A001')}")
            strict = c.exec_driver_sql(f"select count(*) from {t} where {how_to}").scalar()
            groups = {"my": "x collate utf8mb4_0900_bin", "ms": "x collate Latin1_General_100_BIN2, datalength(x)"}.get(E, "x")
            n = c.exec_driver_sql(f"select count(*) from (select count(*) n from {t} group by {groups}) g").scalar()
            return f"直接写等号命中 {plain} 行，按规定写法命中 {strict} 行、分成 {n} 组", (int(strict), int(n)) == (1, 3)

        attempt(k, "大小写和尾部空格不同的编号", "应分成 3 组", text, how)
        def text_key():
            """中文编号做键：换成另一个编号，校验和必须变。关联时大小写不同的编号不能连上。"""
            h = {
                "pg": "md5({}::text)", "my": "md5({})", "doris": "md5({})",
                "ms": "convert(varchar(32), hashbytes('MD5', convert(varbinary(8000), {})), 2)",
            }[E]
            u = lambda s: f"N'{s}'" if E == "ms" else f"'{s}'"
            a, b = c.exec_driver_sql(f"select {h.format(u('甲01'))}, {h.format(u('乙01'))}").first()
            loss = ""
            if E == "ms":
                x, y = c.exec_driver_sql("select hashbytes('MD5', cast(N'甲01' as varchar(64))), hashbytes('MD5', cast(N'乙01' as varchar(64)))").first()
                loss = f"；若先转成 varchar，两个编号的哈希{'相同' if x == y else '不同'}"
            j = f"from (select {u('A001')} x) o join (select {u('a001')} x union all select {u('A001')}) r on "
            strict = {"my": "o.x collate utf8mb4_0900_bin = r.x", "ms": "o.x collate Latin1_General_100_BIN2 = r.x and datalength(o.x) = datalength(r.x)"}.get(E, "o.x = r.x")
            plain = c.exec_driver_sql(f"select count(*) {j} o.x = r.x").scalar()
            n = c.exec_driver_sql(f"select count(*) {j} {strict}").scalar()
            return f"甲01 与 乙01 的哈希{'不同' if a != b else '相同'}{loss}；A001 直接关联到 {plain} 行，按规定写法 {n} 行", a != b and int(n) == 1

        attempt(k, "精确查找编号 A001", "只命中 1 行，分组仍为 3 组", exact_match, how)
        attempt(k, "中文编号作业务键", "哈希不同，关联只命中 1 行", text_key, how)
        attempt(k, "空值不当作 0", "2 行，合计 100，1 行为空", nulls, how)
        attempt(k, "除数为 0", "得空值，不报错", zero, how)

        d = lambda *a: datetime(2026, 12, *a)
        base = {"tb_regions": [(1, "甲"), (2, "乙")], "tb_cities": [(1, 1), (2, 2)], "tb_stores": [(1, 1), (2, 2)]}

        def given(orders, payments, refunds):
            return Tables({**{t: constant(t, r) for t, r in base.items()}, "tb_orders": constant("tb_orders", orders), "tb_payments": constant("tb_payments", payments), "tb_refunds": constant("tb_refunds", refunds)})

        P = PLANS["pl_sales"]
        fifty = given([(1, 1, d(5), "completed", 10000)], [(11, 1, "success", 6000, d(5))], [(21, 11, 1, 1000, d(8))])
        two = given([(1, 1, d(5), "completed", 10000), (2, 2, d(6), "completed", 10000)], [(11, 1, "success", 10000, d(5)), (12, 2, "success", 10000, d(6))], [(21, 11, 12, 1000, d(8)), (22, 11, 12, 2000, d(9))])
        show = lambda m: "，".join(f"{x} {v[3] / 100:g} 元 {v[0]} 单" for x, v in sorted(m.items(), key=lambda i: i[0] != "甲"))

        def example():
            m, b = run_main(c, P, fifty, {}), run_base(c, P, fifty, {})
            return show(m), m == b and m["甲"][3] == 5000

        def pair():
            m, b = run_main(c, P, two, {}), run_base(c, P, two, {})
            return show(m), m == b and m["甲"][3] == 7000 and m["乙"][3] == 10000

        def wrong():
            r = verify(c, P, two, relation={"rl_refund_payment": ("tb_refunds", "fd_r_item", "tb_payments", "fd_p_id")})
            m = {x: v[0][3] // 100 for x, v in r[2].items()}
            return f"主查询甲 {m['甲']}、乙 {m['乙']}，合计仍为 {sum(m.values())}；{r[0]}，共 {r[1]} 轮", r[0].startswith("未核实") and m == {"甲": 100, "乙": 70}

        attempt(k, "下单 100、实付 60、退款 10", "50 元", example, how)
        attempt(k, "两单各 100，第一单退 10 和 20", "70、100", pair, how)
        attempt(k, "退款错连到另一区", "合计不变也要拦住", wrong, how)


def part_verify():
    k, T, P = "核对", Tables(), PLANS["pl_sales"]
    with ENG.connect() as c:
        if E != "doris":  # 依次读取最新数据，不靠快照。MySQL 默认的可重复读会让两侧读同一快照，必须改
            c = c.execution_options(isolation_level="READ COMMITTED")
        level = {"pg": "select current_setting('transaction_isolation')", "my": "select @@transaction_isolation", "ms": "select transaction_isolation_level from sys.dm_exec_sessions where session_id=@@spid", "doris": "select @@tx_isolation"}[E]
        record(k, "依次读取时的隔离级别", "不使用快照", c.exec_driver_sql(level).scalar(), None)
        o = real("tb_orders")
        # 找同区、同为 12 月、同额的两单，用来演示“漏一单又重复一单”
        row = c.execute(sa.text("select o.store_id s, p.amt a, min(o.id) x, max(o.id) y from orders o join (select order_id, sum(amount_cents) amt from payments where status='success' group by order_id) p on p.order_id=o.id left join payments q on q.order_id=o.id left join refunds r on r.payment_id=q.id where o.ordered_at>=:a and o.status='completed' and r.id is null group by o.store_id, p.amt having count(distinct o.id)>1 order by o.store_id, p.amt"), {"a": datetime(2026, 12, 1)}).first()

        def swap():
            """去掉 y，再把 x 重复一次：行数和金额都不变。"""
            def t(q):
                b = q.get_final_froms()[0]
                k0 = q.selected_columns.k
                return q.where(k0 != row.y).union_all(q.where(k0 == row.x))
            r = verify(c, P, T, tamper=t)
            (d, (m, b)), = r[2].items()
            return f"{d}：行数 {m[0]} 对 {b[0]}，金额差 {m[3] - b[3]}，不同订单 {m[1]} 对 {b[1]}；{r[0]}", m[0] == b[0] and m[3] == b[3] and m[1] == b[1] - 1

        def replace():
            """用已取消的同额订单顶替：行数、键数、金额都可以相同，只有校验和不同。"""
            m = run_main(c, P, T, {})
            b = run_base(c, P, T, {})
            d = sorted(m)[0]
            fake = {**m, d: (m[d][0], m[d][1], m[d][2] + 1, m[d][3])}
            return "校验和差 1 时能发现" if fake != b and m == b else "不能发现", fake != b and m == b

        def relation():
            r = verify(c, P, T, relation={"rl_refund_payment": ("tb_refunds", "fd_r_item", "tb_payments", "fd_p_id")})
            n = len(r[2])
            return f"{n} 个区的金额不符；{r[0]}，共 {r[1]} 轮", n > 0 and r[1] == 2

        def order1():
            q = sa.text("select count(*), sum(p.amount_cents) from items i join payments p on i.order_id=p.order_id join shipments h on h.order_id=i.order_id join refunds r on r.item_id=i.id where i.order_id=1")
            bad = c.execute(q).first()
            _, d = main_query(PLANS["pl_order_detail"], T, {"pa_keyword": "1", "pa_month": {"offset": -35, "length": 1}})
            good = c.execute(d).first()
            return f"直接联接 {bad[0]} 行 {yuan(num(bad[1]))}，按计划 {yuan(num(good.paid))}", (num(bad[1]), num(good.paid)) == (427436, 106859)

        attempt(k, "真实数据：漏一单又重复同区同额一单", "行数、金额不变也要发现", swap)
        attempt(k, "键校验和只差 1", "能发现", replace, "真实连接，改动结果模拟")
        attempt(k, "真实数据：退款关系用错字段", "复核一次后仍拦住", relation)
        attempt(k, "订单 1 不被放大", "直接联接 4,274.36，按计划 1,068.59", order1)

        how = "真实连接，用查询范围模拟数据变化"
        day = timedelta(days=1)
        still = lambda r, s: LAST
        once = lambda r, s: LAST if (r, s) != (1, "main") else LAST - day
        always = lambda r, s: LAST - day * {(1, "main"): 4, (1, "base"): 3, (2, "main"): 2, (2, "base"): 1}[r, s]
        for name, fn, want in (("数据没变", still, ("通过", 1)), ("两侧之间变了一次", once, ("通过", 2)), ("每次读取前都在变", always, ("未核实", 2))):
            def go(fn=fn, want=want):
                r = verify(c, P, T, fn)
                return f"{r[0]}，共 {r[1]} 轮", (r[0].split("，")[0], r[1]) == want
            attempt(k, "依次读取：" + name, f"{want[0]}，{want[1]} 轮", go, how)


def part_consistency():
    k = "一致读取"
    P, T = PLANS["pl_sales"], Tables()
    if E in ("pg", "my"):
        def snap():
            with ENG.connect() as c:
                if E == "pg":
                    c = c.execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True)
                    lvl = c.exec_driver_sql("select current_setting('transaction_isolation')||' '||current_setting('transaction_read_only')").scalar()
                else:
                    raw = c.connection.cursor()
                    raw.execute("set session transaction isolation level repeatable read")
                    raw.execute("start transaction with consistent snapshot, read only")
                    lvl = c.exec_driver_sql("select @@transaction_isolation").scalar() + " 只读快照事务"
                ok = run_main(c, P, T, {}) == run_base(c, P, T, {})
                return f"{lvl}，主查询与基准{'一致' if ok else '不一致'}", ok
        attempt(k, "只读快照事务内执行两侧", "可以开启", snap)
    if E == "ms":
        def state():
            with ENG.connect() as c:
                r = c.exec_driver_sql("select snapshot_isolation_state_desc, cast(is_read_committed_snapshot_on as int) from sys.databases where name=db_name()").first()
                return f"事务级快照 {r[0]}，语句级快照 {'开' if r[1] else '关'}", None
        def refuse():
            try:
                with ENG.connect().execution_options(isolation_level="SNAPSHOT") as c:
                    c.exec_driver_sql("select count(*) from orders").scalar()
                    return "可以使用快照", None
            except Exception as e:  # noqa: BLE001
                return "被拒绝：" + re.sub(r"^.*?\[SQL Server\]", "", clean(getattr(e, "orig", e)).splitlines()[0])[:170], None
        attempt(k, "数据库的快照开关", "可读取", state)
        attempt(k, "直接使用事务级快照", "没有开启时应报错", refuse)
        def live():
            with ENG.connect() as c:
                lvl = c.exec_driver_sql("select transaction_isolation_level from sys.dm_exec_sessions where session_id=@@spid").scalar()
                ok = run_main(c, P, T, {}) == run_base(c, P, T, {})
                return f"隔离级别 {lvl}（2 为已提交读），没有快照也能取数并核对{'一致' if ok else '不一致'}", ok
        attempt(k, "没有快照时依次读取", "可以取数和核对", live)
    if E == "doris":
        def merged():
            """只保证单条语句内一致：把主查询和基准合成一条。"""
            _, m = main_query(P, T, {})
            qs = base_query(P, T, {})
            m = m.subquery("mm")
            parts = [sa.select(sa.literal("main").label("s"), m.c.d, m.c.net.label("v"))]
            for n, q in qs.items():
                if n != "base":
                    s = q.subquery("b_" + n)
                    parts.append(sa.select(sa.literal(n), s.c.d, s.c.v))
            out = {}
            with ENG.connect() as c:
                for s, d, v in c.execute(sa.union_all(*parts)):
                    out.setdefault(d, {})[s] = num(v)
            ok = all(v["main"] == v["ru_paid"] - v.get("ru_refund", 0) for v in out.values())
            return f"一条语句返回两侧，{len(out)} 组{'一致' if ok else '不一致'}", ok
        attempt(k, "主查询和基准合成一条语句", "可以执行，结果一致", merged)


def part_limits():
    k = "只读与超时"
    zero = "insert into orders select * from orders where 1=0" if E == "doris" else "update orders set id=id where 1=0"

    def denied():
        with ENG.connect() as c:
            try:
                c.exec_driver_sql(zero)
                return "没有被拒绝", False
            except Exception as e:  # noqa: BLE001
                return clean(getattr(e, "orig", e)).splitlines()[0][:150], True

    def rights():
        q = {
            "pg": "select has_table_privilege('orders','INSERT') or has_table_privilege('orders','UPDATE') or has_table_privilege('orders','DELETE')",
            "ms": "select has_perms_by_name('dbo.orders','OBJECT','INSERT') + has_perms_by_name('dbo.orders','OBJECT','UPDATE') + has_perms_by_name('dbo.orders','OBJECT','DELETE')",
        }.get(E, "show grants")
        with ENG.connect() as c:
            rows = [" ".join(str(v) for v in r if v) for r in c.exec_driver_sql(q)]
        text = " ; ".join(rows)
        text = re.sub(r"\s+", " ", clean(text))[:260]
        ok = (rows[0] if rows else "") in ("False", "0", "") if E in ("pg", "ms") else not re.search(r"INSERT|UPDATE|DELETE|ALL PRIV|Load_priv|Alter_priv|Admin_priv", text, re.I)
        return (f"查询权限函数：不可写" if ok and E in ("pg", "ms") else text), ok

    heavy = "select count(*) from items a join items b on a.qty=b.qty join items c on c.qty=a.qty where a.net_cents+b.net_cents+c.net_cents<0"

    def timeout():
        with ENG.connect() as c:
            {"pg": lambda: c.exec_driver_sql("set statement_timeout=1500"), "my": lambda: c.exec_driver_sql("set session max_execution_time=1500"), "doris": lambda: c.exec_driver_sql("set query_timeout=2"), "ms": lambda: setattr(c.connection.driver_connection, "timeout", 2)}[E]()
            t0 = time.time()
            try:
                c.exec_driver_sql(heavy).scalar()
                return f"{time.time() - t0:.1f} 秒后正常结束，没有超时", False
            except Exception as e:  # noqa: BLE001
                return f"{time.time() - t0:.1f} 秒后报错：{clean(getattr(e, 'orig', e)).splitlines()[0][:150]}", time.time() - t0 < 6

    def cancel():
        with ENG.connect() as c:
            raw = c.connection.driver_connection
            sid = {"pg": "select pg_backend_pid()", "ms": "select @@spid"}.get(E, "select connection_id()")
            sid = c.exec_driver_sql(sid).scalar()
            if E == "pg":
                c.exec_driver_sql("set statement_timeout=20000")
            elif E == "my":
                c.exec_driver_sql("set session max_execution_time=20000")
            elif E == "doris":
                c.exec_driver_sql("set query_timeout=20")
            else:
                raw.timeout = 20
            out = {}
            cur = raw.cursor()

            def work():
                t = time.time()
                try:
                    cur.execute(heavy)
                    cur.fetchall()
                    out["r"] = "正常结束"
                except Exception as e:  # noqa: BLE001
                    out["r"] = clean(e).splitlines()[0][:120]
                out["t"] = time.time() - t

            th = threading.Thread(target=work)
            th.start()
            time.sleep(1.5)
            t0 = time.time()
            if E == "pg":
                raw.cancel_safe()
            elif E == "ms":
                cur.cancel()
            else:
                with ENG.connect() as c2:
                    c2.exec_driver_sql(f"kill query {sid}")
            th.join(25)
            took = time.time() - t0
            try:
                c.rollback()
                again = "还能继续用" if c.exec_driver_sql("select 1").scalar() == 1 else "不能用"
            except Exception as e:  # noqa: BLE001
                again = "不能再用"
            with ENG.connect() as c3:
                left = {
                    "doris": f"select count(*) from information_schema.processlist where id={sid} and command='Query'",
                    "pg": f"select count(*) from pg_stat_activity where pid={sid} and state='active'",
                    "my": f"select count(*) from information_schema.processlist where id={sid} and command='Query'",
                }.get(E)
                left = f"，源库侧仍在执行 {c3.exec_driver_sql(left).scalar()} 个" if left else ""
            return f"发出取消后 {took:.2f} 秒停止：{out.get('r', '没有停止')}{left}，同一连接{again}", took < 5 and out.get("r") != "正常结束"

    attempt(k, "零行写入", "被拒绝", denied)
    attempt(k, "不尝试写入，只查权限", "能判断为不可写", rights)
    attempt(k, "超时", "约 2 秒内停止并报错", timeout)
    attempt(k, "取消", "5 秒内停止", cancel)


for part in (part_connect, part_catalog, part_baseline, part_plan, part_types, part_semantics, part_verify, part_consistency, part_limits):
    try:
        part()
    except Exception as e:  # noqa: BLE001
        record(part.__name__, "整段中断", "", f"{type(e).__name__}: {clean(e).splitlines()[0][:240]}", False)
n = [r["ok"] for r in ROWS]
print(f"合计 {n.count(True)} 项符合，{n.count(False)} 项不符，{n.count(None)} 项只作记录")
if len(sys.argv) > 2:
    Path(sys.argv[2]).write_text(json.dumps(ROWS, ensure_ascii=False, indent=1), encoding="utf-8")
