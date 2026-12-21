"""确定性离线规则解析器，仅在未绑定模型时启用；模型调用出错后不会回退到此模块。"""

import re


def interpret(req, agent):
    """按中文关键字与字段/别名匹配，将自然语言请求解析为局部 ``patch`` 或 ``clarify``。

    Args:
        req: ``RequestPlan`` 请求对象。
        agent: 智能体配置字典，用于读取 ``fieldAliases``。

    Returns:
        形如 ``{"patch": {...}}`` 或 ``{"clarify": "..."}`` 的字典。

    Raises:
        ValueError: 用户指定了跨表、不存在字段或缺少目标查询字段时抛出。
    """
    q = re.sub(r"\s+", "", req.question)
    fields = {f.name: f for f in req.fields}
    # 仅采纳指向真实字段且不与真实字段重名的别名
    aliases = {k: v for k, v in agent["fieldAliases"].items() if v in fields and k not in fields}
    # 按长度降序拼正则，防止短字段名抢先匹配长字段名的前缀
    tokens = sorted([*fields, *aliases], key=len, reverse=True)

    def matches(s: str) -> list[str]:
        """提取文本中出现的所有真实字段名（别名会自动映射回真实名）。"""
        return [aliases.get(n, n) for n in re.findall("|".join(map(re.escape, tokens)), s)]

    if "返回明细" in q or "切换明细" in q:
        return {"patch": {"report": None, "title": req.sheet + " 表数据查询"}}

    if re.search("报表|汇总|统计|求和|平均值|分组|折线图|柱状图", q):
        chart = "line" if "折线" in q else "bar"
        found = list(dict.fromkeys(matches(q)))
        # 已在报表视图且未提及新字段时，仅切换图表类型
        if req.current.report and not found and re.search("折线图|柱状图", q):
            return {"patch": {"report": {"chart": chart}}}
        if not found:
            return {"clarify": "请指定分组或统计字段"}
        groups = [n for n in found if fields[n].type != "number"]
        metrics = []
        for n in found:
            if fields[n].type != "number":
                continue
            for op, word in [
                ("sum", "合计|总额|求和|汇总"),
                ("avg", "平均"),
                ("max", "最大"),
                ("min", "最小"),
            ]:
                if re.search(word, q) or (op == "sum" and not re.search("平均|最大|最小", q)):
                    metrics.append({"field": n, "op": op})
        if not metrics or re.search("记录数|订单数|笔数|行数", q):
            metrics.append({"op": "count"})
        report = {
            "groupBy": groups,
            "metrics": metrics,
            "chart": chart,
            "direction": "asc" if "升序" in q else "desc",
        }
        # 折线趋势默认按首个分组维度升序排列
        if chart == "line" and groups:
            report.update(orderBy=groups[0], direction="asc")
        return {"patch": {"title": req.sheet + " 统计报表", "report": report}}

    patch = {}
    style = {}
    edits = {}
    searches = {s.field: s.model_dump() for s in req.current.searchFields}
    filters = [f.model_dump() for f in req.current.filters]
    cols = [c.field for c in req.current.columns]
    # 检测跨表查询描述，本工具仅支持单工作表
    sheet = re.search(r"(?:查询|查看|展示)([A-Za-z0-9_]+)表的", q)
    if sheet and sheet[1] != req.sheet and sheet[1] + "表" != req.sheet:
        raise ValueError("请先切换到 " + sheet[1] + " 表")
    head = re.match(
        r"^(?:请|帮我|我想|我要|我需要|请帮我)*(?:查询|展示|显示|查看|只展示)(?:.*?表的)?(.+)",
        q,
    )
    if head:
        names = []
        for piece in re.split("[,，、。；;]", head[1]):
            if re.search("作为|支持|搜索|下拉|条件|等于|大于|小于|[=<>]|排序|查询项", piece):
                break
            name = re.sub(r"(?:这些|这几个|三个|的)?字段$", "", piece)
            if name in ("全部", "所有", "*"):
                names = list(fields)
                break
            if name not in fields and name not in aliases:
                raise ValueError("未找到字段 " + name)
            names.append(aliases.get(name, name))
        if names:
            cols = names
            patch["columns"] = [{"field": n} for n in cols]
            patch["sort"] = [s.model_dump() for s in req.current.sort if s.field in cols]

    for part in re.split("[,，。；;]", q):
        found = matches(part)
        if re.search("搜索|查询项|查询条件|作为.*查询|下拉|区间查询|范围查询|用于查询", part):
            if not found:
                raise ValueError("请指定真实的查询字段")
            for name in found:
                if re.search("去掉|删除|取消", part):
                    searches.pop(name, None)
                else:
                    comp = (
                        "select"
                        if "下拉" in part
                        else "input"
                        if re.search("精确|模糊|输入框", part)
                        else ("dateRange" if fields[name].type == "date" else "range")
                        if re.search("范围|区间", part)
                        else "auto"
                    )
                    searches[name] = {
                        "field": name,
                        "component": comp,
                        "operator": "contains"
                        if "模糊" in part
                        else "eq"
                        if "精确" in part
                        else None,
                    }
            patch["searchFields"] = list(searches.values())
        if found and (
            (re.search("去掉|删除|隐藏|不展示", part) and "搜索" not in part)
            or "只用于查询" in part
        ):
            cols = [n for n in cols if n not in found]
            patch["columns"] = [{"field": n} for n in cols]
            patch["sort"] = [s.model_dump() for s in req.current.sort if s.field in cols]
        if found and re.search("降序|升序|从高到低|从低到高", part):
            patch["sort"] = [
                {
                    "field": found[-1],
                    "direction": "desc" if re.search("降序|从高到低", part) else "asc",
                }
            ]
        # 解析比较条件并替换同字段同操作符的旧固定过滤
        op = re.search(r"(大于等于|小于等于|大于|小于|等于|>=|<=|>|<|=)(.+?)(?:的数据)?$", part)
        if op and found:
            code = {
                "大于": "gt",
                "小于": "lt",
                "等于": "eq",
                ">": "gt",
                "<": "lt",
                "=": "eq",
                ">=": "gte",
                "<=": "lte",
                "大于等于": "gte",
                "小于等于": "lte",
            }[op[1]]
            filters = [f for f in filters if (f["field"], f["op"]) != (found[0], code)]
            filters.append({"field": found[0], "op": code, "value": op[2]})
            patch["filters"] = filters
        if "清除过滤" in part:
            patch["filters"] = []
        for name in found:
            change = {}
            for word, align in [("居中", "center"), ("右对齐", "right"), ("左对齐", "left")]:
                if word in part:
                    change["align"] = align
            if "两位" in part or "2位" in part:
                change.update(decimals=2, thousands=True)
            if change:
                edits.setdefault(name, {}).update(change)
        # 条件标签规则默认挂载在当前展示列中名称含“状态”的首列
        tag = re.search(r"(.+?)显示(绿色|橙色|红色)标签", part)
        status = next((n for n in cols if "状态" in n), None)
        if tag and status:
            edits.setdefault(status, {}).setdefault("rules", []).append(
                {
                    "op": "eq",
                    "value": tag[1],
                    "color": {"绿色": "#078260", "橙色": "#c46508", "红色": "#ce3546"}[tag[2]],
                }
            )

    if edits:
        patch["columnUpdates"] = [dict(field=k, **v) for k, v in edits.items()]
    for word, key, val in [
        ("蓝白", "theme", "business-blue"),
        ("深色", "theme", "dark"),
        ("简约", "theme", "light"),
        ("斑马纹", "striped", True),
        ("紧凑", "density", "compact"),
        ("边框", "bordered", True),
        ("固定表头", "sticky", True),
    ]:
        if word in q:
            style[key] = (
                False if isinstance(val, bool) and re.search("(取消|去掉)" + word, q) else val
            )
    if "表头" in q and "蓝" in q:
        style["headerColor"] = "#dcecff"
    if style:
        patch["style"] = style
    if not patch:
        return {"clarify": "离线模式仅支持常用指令，请使用示例或配置模型"}
    return {"patch": patch}
