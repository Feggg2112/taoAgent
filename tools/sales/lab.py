import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from random import Random

import psycopg
import pymysql

ROOT = Path(__file__).resolve().parent


def secret(name):
    return (ROOT / (".env." + name)).read_text()


def connect(engine, admin=False):
    mysql = engine == "my"
    args = {
        "host": "127.0.0.1",
        "port": 23306 if mysql else 25432,
        "user": ("root" if mysql else "postgres") if admin else "analyst",
        "password": secret(engine if admin else engine + "_reader"),
        "connect_timeout": 6,
    }
    if mysql:
        return pymysql.connect(
            database="sales_lab", ssl={"check_hostname": False}, **args
        )
    return psycopg.connect(dbname="sales_lab", **args)


# @ 指定物理外键。库存来源随类型变化，保留逻辑关联。
schema = {
    "regions": "name:s",
    "cities": "region_id@regions name:s",
    "stores": "city_id@cities name:s",
    "warehouses": "region_id@regions name:s",
    "suppliers": "name:s",
    "categories": "department:s name:s",
    "products": "category_id@categories name:s",
    "skus": "product_id@products variant:s price_cents",
    "customers": "city_id@cities tier:s acquisition:s",
    "purchases": "supplier_id@suppliers warehouse_id@warehouses sku_id@skus received_at:t qty cost_cents",
    "orders": "store_id@stores customer_id@customers channel:s ordered_at:t status:s gross_cents discount_cents due_cents",
    "items": "order_id@orders sku_id@skus qty unit_cents discount_cents net_cents",
    "payments": "order_id@orders paid_at:t method:s status:s amount_cents",
    "shipments": "order_id@orders warehouse_id@warehouses shipped_at:t",
    "shipment_items": "shipment_id@shipments item_id@items qty",
    "refunds": "item_id@items payment_id@payments refunded_at:t reason:s amount_cents",
    "stock_moves": "warehouse_id@warehouses sku_id@skus moved_at:t source_type:s source_id qty_delta",
}


def create(cur, mysql):
    types = {
        "s": "varchar(64)",
        "t": "datetime" if mysql else "timestamp",
        "": "integer",
    }
    for table, fields in schema.items():
        cols = ["id integer primary key"]
        refs = []
        for field in fields.split():
            spec, _, parent = field.partition("@")
            name, _, kind = spec.partition(":")
            cols.append(f"{name} {types[kind]} not null")
            if parent:
                refs.append(f"foreign key ({name}) references {parent}(id)")
        cur.execute(f"create table {table} ({','.join(cols + refs)})")


def generate():
    rng = Random(505)
    rows = defaultdict(list)
    ids = defaultdict(int)

    def add(table, *values):
        ids[table] += 1
        rows[table].append((ids[table], *values))
        return ids[table]

    channels = ["门店", "小程序", "电商", "直播"]
    for region, cities in [
        ("华东", "上海 杭州 南京"),
        ("华南", "广州 深圳 厦门"),
        ("华北", "北京 天津 石家庄"),
        ("西南", "成都 重庆 昆明"),
    ]:
        rid = add("regions", region)
        add("warehouses", rid, region + "中心仓")
        for city in cities.split():
            cid = add("cities", rid, city)
            for suffix in ["中心店", "北城店", "南站店", "社区店"]:
                add("stores", cid, city + suffix)
    for i in range(16):
        add("suppliers", f"模拟供应商{i + 1:02}")
    prices = {}
    for dept, names in [
        ("居家", "保温杯 收纳箱 台灯"),
        ("运动", "背包 瑜伽垫 跳绳"),
        ("数码", "耳机 键盘 充电器"),
        ("办公", "笔记本 文件夹 签字笔"),
    ]:
        for name in names.split():
            cat = add("categories", dept, name)
            for model in range(8):
                prod = add("products", cat, f"{name} M{model + 1}")
                for color in ["蓝", "白", "黑"]:
                    price = (cat % 10 + 1) * (model + 2) * 390
                    prices[add("skus", prod, color, price)] = price
    for _ in range(24000):
        add(
            "customers",
            rng.randint(1, 12),
            rng.choice(["普通", "普通", "银卡", "金卡"]),
            rng.choice(channels),
        )
    start = datetime(2024, 1, 1)
    balance = defaultdict(int)

    def receive(wh, sku, when):
        qty = rng.randint(180, 320)
        purchase = add(
            "purchases", 1 + sku % 16, wh, sku, when, qty, prices[sku] * 6 // 10
        )
        add("stock_moves", wh, sku, when, "receipt", purchase, qty)
        balance[wh, sku] += qty

    for wh in range(1, 5):
        for sku in prices:
            receive(wh, sku, start - timedelta(days=7))
    yield rows
    rows = defaultdict(list)
    # 先生成并排序订单日期，按大促、周末和年度增长加权。
    dates = []
    for day in range(1085):
        d = start + timedelta(days=day)
        n = rng.randint(72, 110) + day // 35 + 22 * (d.weekday() >= 5)
        if (d.month == 11 and d.day <= 11) or (d.month == 6 and d.day <= 18):
            n *= 3
        dates.extend(
            d + timedelta(seconds=rng.randrange(8 * 3600, 22 * 3600)) for _ in range(n)
        )
    for i, date in enumerate(sorted(dates), 1):
        store = rng.randint(1, 48)
        wh = (store - 1) // 12 + 1
        status = rng.choices(
            ["completed", "cancelled", "partial", "paid"], [88, 8, 3, 1]
        )[0]
        if date < datetime(2026, 12, 15) and status in ("partial", "paid"):
            status = "completed"
        if i <= 3:
            status = ["completed", "cancelled", "completed"][i - 1]
        basket = [
            (s, rng.randint(1, 4))
            for s in rng.sample(range(1, 289), 4 if i == 1 else rng.randint(2, 5))
        ]
        gross = sum(prices[s] * q for s, q in basket)
        discount = gross * rng.choice([0, 0, 5, 10, 15]) // 100 + (1 if i == 1 else 0)
        due = gross - discount
        oid = add(
            "orders",
            store,
            rng.randint(1, 24000),
            rng.choice(channels),
            date,
            status,
            gross,
            discount,
            due,
        )
        paid = date + timedelta(minutes=5)
        if i % 9 == 0:
            add("payments", oid, date + timedelta(minutes=1), "银行卡", "failed", due)
        if status != "cancelled":
            split = i % 5 == 0 or i == 1
            if split:
                add(
                    "payments",
                    oid,
                    paid - timedelta(minutes=1),
                    "余额",
                    "success",
                    due // 3,
                )
            pid = add(
                "payments",
                oid,
                paid,
                rng.choice(["微信", "支付宝", "银行卡"]),
                "success",
                due - (due // 3 if split else 0),
            )
        packages = {}
        allocated = 0
        for j, (sku, qty) in enumerate(basket):
            amount = prices[sku] * qty
            # 分摊向下取整，最后一行吸收尾差。
            share = (
                discount - allocated
                if j == len(basket) - 1
                else discount * amount // gross
            )
            allocated += share
            net = amount - share
            line = add("items", oid, sku, qty, prices[sku], share, net)
            if status in ("paid", "cancelled") or (status == "partial" and j):
                continue
            group = j % 2 if i % 3 == 0 or i == 1 else 0
            sent = paid + timedelta(hours=6 + group * 12)
            if group not in packages:
                packages[group] = add("shipments", oid, wh, sent)
            detail = add("shipment_items", packages[group], line, qty)
            # 补货提前一天入账，覆盖同仓同款并发出库。
            if balance[wh, sku] < qty:
                receive(wh, sku, date - timedelta(days=1))
            balance[wh, sku] -= qty
            add("stock_moves", wh, sku, sent, "dispatch", detail, -qty)
            if not j and status == "completed" and (i % 11 == 0 or i == 1):
                # 售后只冲末笔支付，单行退款上限为行净额的一半。
                multi = i % 4 == 0 or i == 1
                for k in range(2 if multi else 1):
                    when = sent + timedelta(
                        days=(32 if i == 1 or i % 3 == 0 else 3) + k
                    )
                    if when >= datetime(2026, 12, 27):
                        continue
                    add(
                        "refunds",
                        line,
                        pid,
                        when,
                        "售后补偿" if k or qty < 4 else "退货退款",
                        net // 4,
                    )
                    if not k and qty >= 4:
                        add("stock_moves", wh, sku, when, "return", ids["refunds"], 1)
        if i % 2000 == 0:
            yield rows
            rows = defaultdict(list)
    yield rows


def seed(engine):
    mysql = engine == "my"
    with connect(engine, True) as db, db.cursor() as cur:
        # 仅初始化空库，绝不覆盖已有表。
        cur.execute(
            "select count(*) from information_schema.tables where table_schema="
            + ("database()" if mysql else "'public'")
        )
        if cur.fetchone()[0]:
            raise RuntimeError("目标库非空，停止写入")
        create(cur, mysql)
        for batch in generate():
            for table in schema:
                data = batch[table]
                if not data:
                    continue
                if mysql:
                    params = ",".join(["%s"] * len(data[0]))
                    cur.executemany(f"insert into {table} values ({params})", data)
                else:
                    with cur.copy(f"copy {table} from stdin") as copy:
                        for row in data:
                            copy.write_row(row)
            db.commit()
        grant_reader(engine, db, cur)
        print(engine, "完成")


def grant_reader(engine, db, cur):
    mysql = engine == "my"
    # 账号只在完整灌入后开放。
    password = secret(engine + "_reader")
    if len(password) != 48 or not all(c in "0123456789abcdef" for c in password):
        raise ValueError("本地凭据格式异常")
    if mysql:
        cur.execute("create user 'analyst'@'%%' identified by %s", (password,))
        cur.execute("grant select on sales_lab.* to 'analyst'@'%'")
    else:
        cur.execute(f"create role analyst login password '{password}'")
        cur.execute("revoke create on schema public from public")
        cur.execute("revoke temporary on database sales_lab from public")
        cur.execute("grant select on all tables in schema public to analyst")
        cur.execute("alter role analyst set default_transaction_read_only=on")
    db.commit()


if __name__ == "__main__":
    seed(sys.argv[1])
