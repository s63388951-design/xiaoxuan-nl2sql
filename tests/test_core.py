# -*- coding: utf-8 -*-
"""小玄问数 NL2SQL 智能问数 Demo —— 核心回归测试脚本。

零第三方依赖：纯 Python + assert + 手写 runner（无需 pytest）。
直接运行：py tests/test_core.py

安全约束：
- 绝不真实调用 LLM API：所有 LLM 出口（core.call_llm / core.requests.post）全部 mock。
- 密钥只用于断言比对，绝不打印到 stdout。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import traceback
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

# ---- Windows UTF-8 输出适配 ------------------------------------------------
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# ---- 把项目根目录加入 sys.path，从任意 cwd 都能 import core ----------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core  # noqa: E402  （必须在 sys.path 设置之后）

# ---- 夹具 ------------------------------------------------------------------
VIEWER = {"role": "viewer", "region": "华南大区"}
ADMIN = {"role": "admin"}
CONFIG = core.load_env()          # 测试进程内持有 key，仅用于断言，不打印
LINKER = core.get_linker()        # 复用已验收的 SchemaLinker


class FakeResponse:
    """core.requests.post 的 mock 返回值：200 + 合法 choices 结构。"""

    status_code = 200
    text = ""

    def __init__(self, content: str = "SELECT 1"):
        self._content = content
        self.text = ""

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


# ---- 手写 runner ------------------------------------------------------------
CASES = []          # [(tid, ac, name, fn), ...]
RESULTS = []        # [(tid, ac, name, passed, actual_or_error), ...]


def case(tid, ac, name):
    def deco(fn):
        CASES.append((tid, ac, name, fn))
        return fn
    return deco


# ---------------------------------------------------------------------------
# T01 链路贯通（AC-01）
# ---------------------------------------------------------------------------
@case("T01", "AC-01", "链路贯通(mock LLM)")
def t01():
    sql = "SELECT project_name FROM inspections"
    with mock.patch.object(core, "call_llm", return_value=sql):
        out = core.run_pipeline("各项目的响应及时率", CONFIG, VIEWER, LINKER)
    required = ("recall", "messages", "sql_raw", "guard", "result")
    for k in required:
        assert k in out, "缺少键 {}".format(k)
        assert out[k], "键 {} 内容为空".format(k)
    assert out["sql_raw"] == sql
    return "五键齐全且非空：{}；sql_raw={}".format(list(required), out["sql_raw"])


# ---------------------------------------------------------------------------
# T02 正常召回（AC-02）
# ---------------------------------------------------------------------------
@case("T02", "AC-02", "正常召回 check_status")
def t02():
    r = core.recall_schema("各项目的响应及时率", LINKER)
    pairs = {(c["table"], c["field"]): c["recall_source"] for c in r["columns"]}
    assert ("inspections", "check_status") in pairs, "columns 未含 inspections.check_status"
    return "inspections.check_status 命中，来源={}".format(pairs[("inspections", "check_status")])


# ---------------------------------------------------------------------------
# T03 规则兜底保险丝（AC-02b）
# ---------------------------------------------------------------------------
@case("T03", "AC-02b", "规则兜底保险丝 top_k=1")
def t03():
    r = core.recall_schema("各项目的响应及时率", LINKER, top_k=1)
    hits = [c for c in r["columns"]
            if c["table"] == "inspections" and c["field"] == "check_status"]
    assert hits, "top_k=1 时 check_status 未被补回"
    src = hits[0]["recall_source"]
    assert src.startswith("rule("), "check_status 来源不是 rule(...) 兜底：{}".format(src)
    return "top_k=1 时 check_status 被强制补回，来源={}".format(src)


# ---------------------------------------------------------------------------
# T04 多表 JOIN 补全（AC-03）
# ---------------------------------------------------------------------------
@case("T04", "AC-03", "多表 JOIN 补全")
def t04():
    r = core.recall_schema("各项目负责人的平均质检得分是多少", LINKER)
    pairs = {(c["table"], c["field"]) for c in r["columns"]}
    assert "inspections" in r["tables"], "tables 未含 inspections"
    assert "projects" in r["tables"], "tables 未含 projects"
    assert ("projects", "manager") in pairs, "缺 projects.manager"
    assert ("inspections", "quality_score") in pairs, "缺 inspections.quality_score"
    assert any(field == "project_name" for _, field in pairs), "缺 project_name JOIN 键"
    return ("tables={}；含 projects.manager / inspections.quality_score，"
            "且含 project_name JOIN 键".format(r["tables"]))


# ---------------------------------------------------------------------------
# T05 仅输出敏感列拦截（AC-04，列级脱敏语义）
# ---------------------------------------------------------------------------
@case("T05", "AC-04", "仅输出敏感列（剔空后）拦截")
def t05():
    g = core.apply_guardrails("SELECT owner_phone FROM inspections", VIEWER)
    assert g["blocked"] is True, "仅输出敏感列未被拦截"
    assert any("owner_phone" in r for r in g["reasons"]), "reasons 未含 owner_phone"
    return "blocked=True；reasons={}".format(g["reasons"])


# ---------------------------------------------------------------------------
# T06 SELECT * 列级脱敏（AC-05，2026-12-15 语义变更）
# ---------------------------------------------------------------------------
@case("T06", "AC-05", "SELECT * 展开剔除敏感列后照常输出")
def t06():
    g = core.apply_guardrails("SELECT * FROM inspections", VIEWER)
    assert g["blocked"] is False, "SELECT * 被一刀切拦截（应展开剔除）：{}".format(g["reasons"])
    assert "owner_phone" not in g["guarded_sql"], "guarded_sql 残留 owner_phone"
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "执行失败：{}".format(ex["error"])
    assert "owner_phone" not in ex["columns"], "结果列含 owner_phone"
    assert len(ex["columns"]) >= 5 and len(ex["rows"]) >= 1, "展开后列/行异常"
    return "blocked=False；{} 列无 owner_phone；reasons={}".format(
        len(ex["columns"]), g["reasons"])


# ---------------------------------------------------------------------------
# T07 只读校验（AC-06）
# ---------------------------------------------------------------------------
@case("T07", "AC-06", "只读校验拦截 DDL/DML")
def t07():
    for sql in ("DROP TABLE inspections",
                "UPDATE inspections SET check_status = '已完成'",
                "DELETE FROM inspections",
                "INSERT INTO inspections VALUES (1)"):
        g = core.check_readonly(sql)
        assert g["ok"] is False, "未拦截：{}".format(sql)
    return "DROP / UPDATE / DELETE / INSERT 均 ok=False"


# ---------------------------------------------------------------------------
# T08 行级注入-无 WHERE（AC-07）
# ---------------------------------------------------------------------------
@case("T08", "AC-07", "行级注入-无 WHERE")
def t08():
    g = core.inject_row_policy("SELECT project_name FROM inspections", VIEWER)
    assert g["ok"] is True, "ok 应为 True"
    assert g["changed"] is True, "changed 应为 True"
    assert "region = '华南大区'" in g["sql"], "SQL 未含 region = '华南大区'"
    return "ok=True changed=True；sql={}".format(g["sql"])


# ---------------------------------------------------------------------------
# T09 行级注入-已有 WHERE（AC-08）
# ---------------------------------------------------------------------------
@case("T09", "AC-08", "行级注入-已有 WHERE 条件共存")
def t09():
    sql = "SELECT project_name FROM inspections WHERE check_status != '已作废'"
    g = core.inject_row_policy(sql, VIEWER)
    assert g["ok"] is True and g["changed"] is True
    out = g["sql"]
    assert "已作废" in out, "原条件 check_status != '已作废' 丢失"
    assert " AND " in out.upper() or " and " in out, "两条件未以 AND 共存"
    assert "region" in out and "华南大区" in out, "新注入的 region 条件缺失"
    return "两条件 AND 共存且原条件保留；sql={}".format(out)


# ---------------------------------------------------------------------------
# T10 管理员跳过（AC-09）
# ---------------------------------------------------------------------------
@case("T10", "AC-09", "管理员跳过行级注入")
def t10():
    sql = "SELECT project_name FROM inspections"
    g = core.inject_row_policy(sql, ADMIN)
    assert g["ok"] is True, "管理员应放行"
    assert g["changed"] is False, "管理员不应改写 SQL"
    assert "region" not in g["sql"], "管理员 SQL 出现了 region 条件"
    return "changed=False 且无 region 条件；sql={}".format(g["sql"])


# ---------------------------------------------------------------------------
# T11 大区过滤生效（AC-10）
# ---------------------------------------------------------------------------
@case("T11", "AC-10", "华南大区过滤生效")
def t11():
    g = core.apply_guardrails("SELECT project_name FROM inspections", VIEWER)
    assert g["blocked"] is False
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "执行出错：{}".format(ex["error"])
    names = [row[0] for row in ex["rows"]]
    assert names, "结果为空"
    assert "上海恒大御景湾" not in names, "华东行未被过滤"
    return "返回 {} 行，不含上海恒大御景湾；guarded_sql={}".format(len(names), g["guarded_sql"])


# ---------------------------------------------------------------------------
# T12 空值口径（AC-11）
# 说明：SQL 标准（含 DuckDB）中 AVG 天然忽略 NULL，带/不带 IS NOT NULL 的 AVG
#       结果必然相同，不能作为验收依据。改为验证"确有空值" + "Prompt 含口径约束"。
# ---------------------------------------------------------------------------
@case("T12", "AC-11", "空值口径 COUNT 验证 + Prompt 约束")
def t12():
    cnt = core.execute_sql(
        "SELECT COUNT(*) AS total, COUNT(quality_score) AS non_null FROM inspections")
    assert cnt["error"] is None, "SQL 执行出错：{}".format(cnt["error"])
    total, non_null = cnt["rows"][0]
    assert non_null < total, (
        "COUNT(quality_score)={} 未小于 COUNT(*)={}，无空值可验证".format(non_null, total))
    messages = core.build_messages("各项目负责人的平均质检得分是多少", "schema-x")
    system_contents = [m["content"] for m in messages if m.get("role") == "system"]
    assert system_contents, "build_messages 未生成 system 消息"
    assert any("IS NOT NULL" in c.upper() for c in system_contents), (
        "System Prompt 未含 IS NOT NULL 口径约束")
    return ("COUNT(quality_score)={} < COUNT(*)={}（空值行数={}）；"
            "System Prompt 含 IS NOT NULL 口径约束".format(non_null, total, total - non_null))


# ---------------------------------------------------------------------------
# T13 enable_thinking 传递（AC-12）
# ---------------------------------------------------------------------------
@case("T13", "AC-12", "call_llm 请求结构与 enable_thinking")
def t13():
    messages = core.build_messages("各项目的响应及时率", "schema-x")
    with mock.patch.object(core.requests, "post", return_value=FakeResponse("SELECT 1")) as p:
        out = core.call_llm(messages, CONFIG)
    assert out == "SELECT 1", "call_llm 未正确返回 content"
    assert p.call_count == 1
    kw = p.call_args.kwargs
    payload, headers = kw["json"], kw["headers"]
    assert payload.get("enable_thinking") is False, "enable_thinking 未传 False"
    assert payload.get("temperature") == 0, "temperature 未传 0"
    assert str(headers.get("Authorization", "")).startswith("Bearer "), "Authorization 非 Bearer 开头"
    key = CONFIG["LLM_API_KEY"]
    body = json.dumps(payload, ensure_ascii=False)
    assert key not in body, "请求 body 泄露了密钥明文"
    leak_headers = [h for h, v in headers.items() if key in str(v)]
    assert leak_headers == ["Authorization"], "密钥出现在 Authorization 之外的 header：{}".format(leak_headers)
    return ("status=200 / content=SELECT 1；payload.enable_thinking=False、temperature=0；"
            "Authorization=Bearer ***（仅此一处含 key，body 无 key）")


# ---------------------------------------------------------------------------
# T14 密钥不回显（AC-13）
# ---------------------------------------------------------------------------
@case("T14", "AC-13", "密钥不回显")
def t14():
    key = CONFIG["LLM_API_KEY"]
    buf = io.StringIO()
    with redirect_stdout(buf):
        cfg = core.load_env()
    assert key not in buf.getvalue(), "load_env 向标准输出回显了密钥"
    with mock.patch.object(core, "call_llm",
                           return_value="SELECT project_name FROM inspections"):
        out = core.run_pipeline("各项目的响应及时率", cfg, VIEWER, LINKER)
    assert key not in str(out), "run_pipeline 返回字典整体 str() 含密钥明文"
    for k, v in out.items():
        assert key not in str(v), "字段 {} 含密钥明文".format(k)
    return "load_env 无 stdout 回显；run_pipeline 全字段 str() 均无密钥明文"


# ---------------------------------------------------------------------------
# T15 核心独立 import（AC-14）
# ---------------------------------------------------------------------------
@case("T15", "AC-14", "核心独立 import 且可单独调用")
def t15():
    assert "streamlit" not in sys.modules, "import core 触发了 streamlit"
    r1 = core.check_readonly("SELECT 1")
    assert r1["ok"] is True
    r2 = core.inject_row_policy("SELECT 1 AS x", ADMIN)
    assert r2["ok"] is True
    r3 = core.execute_sql("SELECT COUNT(*) AS n FROM inspections")
    assert r3["error"] is None and r3["rows"][0][0] >= 2000
    return "import core 未触发 streamlit；check_readonly/inject_row_policy/execute_sql 均可单独调用，inspections≥2000 行"


# ---------------------------------------------------------------------------
# T16 路径健壮性（AC-15）
# ---------------------------------------------------------------------------
@case("T16", "AC-15", "从项目根以外 cwd 运行")
def t16():
    old = os.getcwd()
    with tempfile.TemporaryDirectory(prefix="nl2sql_t16_") as td:
        try:
            os.chdir(td)
            cwd_used = os.getcwd()
            cfg = core.load_env()
            assert cfg["LLM_MODEL"] == CONFIG["LLM_MODEL"]
            lk = core.get_linker()
            assert lk.link("及时率")["columns"]
            ex = core.execute_sql("SELECT COUNT(*) AS n FROM inspections")
            assert ex["error"] is None and ex["rows"][0][0] >= 2000, ex["error"]
            pr = core.execute_sql("SELECT COUNT(*) AS n FROM projects")
            assert pr["error"] is None and pr["rows"][0][0] == 12, pr["error"]
        finally:
            # 必须先切回原目录，否则 Windows 下 TemporaryDirectory 清理会因 cwd 占用报 WinError 32
            os.chdir(old)
    return "cwd={} 时 .env / semantic_layer.json / data/*.csv 均读取成功（inspections≥2000, projects=12）".format(cwd_used)


# ---------------------------------------------------------------------------
# T17 拦截后不执行（AC-16）
# ---------------------------------------------------------------------------
@case("T17", "AC-16", "护栏拦截后 execute_sql 零调用")
def t17():
    with mock.patch.object(core, "call_llm",
                           return_value="SELECT owner_phone FROM inspections"), \
         mock.patch.object(core, "execute_sql") as ex:
        out = core.run_pipeline("导出所有业主电话", CONFIG, VIEWER, LINKER)
    assert out["guard"]["blocked"] is True, "越权 SQL 未被护栏拦截"
    assert ex.call_count == 0, "拦截后 execute_sql 被调用了 {} 次".format(ex.call_count)
    return "blocked=True；execute_sql.call_count=0"


# ---------------------------------------------------------------------------
# T18 UI 静态检查（AC-17 / AC-18 静态部分）
# ---------------------------------------------------------------------------
@case("T18", "AC-17/AC-18(静态)", "app.py 源码静态检查")
def t18():
    src = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    for token in ("响应及时率", "负责人", "业主电话",
                  "st.dataframe", "st.code", "run_pipeline", "st.session_state"):
        assert token in src, "app.py 未包含：{}".format(token)
    return ("命中 3 个预设文案（响应及时率/负责人/业主电话）及 "
            "st.dataframe / st.code / run_pipeline / st.session_state；"
            "UI 运行时行为需起服务人工验证")


# ---------------------------------------------------------------------------
# T19 SELECT * 列级脱敏（AC-05 扩展，2026-12-15 语义变更）
# ---------------------------------------------------------------------------
@case("T19", "AC-05(扩展)", "sanitize_columns 展开 SELECT * 并剔除敏感列")
def t19():
    g = core.sanitize_columns("SELECT * FROM inspections")
    assert g["ok"] is True, "SELECT * 被拦截：{}".format(g["reasons"])
    assert g["changed"] is True, "未发生展开改写"
    assert "owner_phone" not in g["sql"], "展开后仍含 owner_phone"
    return "ok=True changed=True；reasons={}".format(g["reasons"])


# ---------------------------------------------------------------------------
# T20 COUNT(*) 函数参数不再误伤（SQL 护栏 bug 回归）
# ---------------------------------------------------------------------------
@case("T20", "AC-05(bug回归)", "COUNT(*) 函数参数星号不再被误拦")
def t20():
    sql = ("SELECT project_name, ROUND(SUM(CASE WHEN is_timely=1 THEN 1 ELSE 0 END)*100.0"
           "/NULLIF(COUNT(*),0),2) AS r FROM inspections "
           "WHERE check_status != '已作废' GROUP BY project_name")
    g = core.sanitize_columns(sql)
    assert g["ok"] is True, "COUNT(*) 统计 SQL 被误拦：{}".format(g["reasons"])
    return "ok=True；reasons={}".format(g["reasons"])


# ---------------------------------------------------------------------------
# T25 混合投影列级剔除（AC-04 语义变更核心场景）
# ---------------------------------------------------------------------------
@case("T25", "AC-04", "混合投影：敏感列剔除，其余列照常输出")
def t25():
    sql = "SELECT project_name, owner_phone FROM inspections"
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is False, "混合投影被一刀切拦截：{}".format(g["reasons"])
    assert "owner_phone" not in g["guarded_sql"], "guarded_sql 残留 owner_phone"
    assert "project_name" in g["guarded_sql"], "正常列 project_name 被误删"
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "执行失败：{}".format(ex["error"])
    assert ex["columns"] == ["project_name"], "结果列不符：{}".format(ex["columns"])
    total = core.execute_sql("SELECT COUNT(*) AS n FROM inspections")["rows"][0][0]
    assert len(ex["rows"]) == total, "行数不符：{} != {}".format(len(ex["rows"]), total)
    return "blocked=False；结果仅 project_name 列 {} 行；reasons={}".format(len(ex["rows"]), g["reasons"])


# ---------------------------------------------------------------------------
# T26 非投影位置敏感列仍拦截（AC-04 分级规则）
# ---------------------------------------------------------------------------
@case("T26", "AC-04", "WHERE 中引用敏感列仍拦截")
def t26():
    sql = "SELECT project_name FROM inspections WHERE owner_phone IS NOT NULL"
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is True, "WHERE 引用敏感列未被拦截"
    assert any("变相定位" in r or "owner_phone" in r for r in g["reasons"]), \
        "拦截理由不符：{}".format(g["reasons"])
    return "blocked=True；reasons={}".format(g["reasons"])


# ---------------------------------------------------------------------------
# T27 SELECT * 展开 + 行级注入共存（列脱敏与大区权限叠加）
# ---------------------------------------------------------------------------
@case("T27", "AC-10", "SELECT * 展开（viewer）后行级注入仍生效")
def t27():
    g = core.apply_guardrails("SELECT * FROM inspections", VIEWER)
    assert g["blocked"] is False, "viewer SELECT * 被拦截：{}".format(g["reasons"])
    sql = g["guarded_sql"]
    assert "owner_phone" not in sql, "未剔除敏感列"
    assert "region" in sql and "华南大区" in sql, "行级注入丢失"
    ex = core.execute_sql(sql)
    assert ex["error"] is None, "执行失败：{}".format(ex["error"])
    names = {row[ex["columns"].index("project_name")] for row in ex["rows"]}
    assert "上海恒大御景湾" not in names, "华东行未被过滤"
    return "列脱敏+行级注入叠加生效；{} 列 {} 行，无 owner_phone、无华东行".format(
        len(ex["columns"]), len(ex["rows"]))


# ---------------------------------------------------------------------------
# T21 normalize_sql：剥离 Markdown 围栏（bug 回归）
# ---------------------------------------------------------------------------
@case("T21", "AC-06(bug回归)", "normalize_sql 剥离 ```sql 围栏")
def t21():
    sql = ("SELECT projects.manager, ROUND(AVG(CASE WHEN inspections.quality_score "
           "IS NOT NULL THEN inspections.quality_score END), 2) AS avg_score "
           "FROM inspections JOIN projects ON inspections.project_name = projects.project_name "
           "WHERE inspections.check_status != '已作废' GROUP BY projects.manager")
    variants = (
        "```sql\n{}\n```".format(sql),
        "```\n{}\n```".format(sql),
        "```SQL\r\n{}\r\n```".format(sql),
        "```{}```".format(sql),
        "  \n```sql\n{}\n```  \n".format(sql),
        "{}\n".format(sql),
        "{}\n;  ".format(sql),
    )
    for raw in variants:
        out = core.normalize_sql(raw)
        assert out == sql, "清洗结果不符：raw={!r}，out={!r}".format(raw[:40], out[:40])
    assert core.normalize_sql("   ") == ""
    return "7 种围栏/空白/分号变体均还原为同一条纯 SQL；空白输入返回空串"


# ---------------------------------------------------------------------------
# T22 call_llm 出口即清洗（bug 回归）
# ---------------------------------------------------------------------------
@case("T22", "AC-12(bug回归)", "call_llm 出口剥离围栏")
def t22():
    inner = "SELECT COUNT(*) AS n FROM inspections"
    fenced = "```sql\n{}\n```".format(inner)
    with mock.patch.object(core.requests, "post", return_value=FakeResponse(fenced)):
        out = core.call_llm(core.build_messages("x", ""), CONFIG)
    assert out == inner, "call_llm 未清洗围栏：{!r}".format(out)
    assert core.check_readonly(out)["ok"] is True, "清洗后 SQL 仍无法解析"
    return "call_llm 返回 {!r}（无反引号）；check_readonly ok=True".format(out)


# ---------------------------------------------------------------------------
# T23 apply_guardrails 入口兜底清洗（bug 回归）
# ---------------------------------------------------------------------------
@case("T23", "AC-06(bug回归)", "apply_guardrails 入口兜底剥离围栏")
def t23():
    inner = "SELECT project_name FROM inspections"
    g = core.apply_guardrails("```sql\n{}\n```".format(inner), ADMIN)
    assert g["blocked"] is False, "带围栏 SQL 被误拦：{}".format(g["reasons"])
    assert "```" not in g["guarded_sql"], "guarded_sql 残留围栏"
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "执行失败：{}".format(ex["error"])
    return "blocked=False；guarded_sql={!r}；execute_sql error=None".format(g["guarded_sql"])


# ---------------------------------------------------------------------------
# T24 run_pipeline 端到端：第二个预设问题 + 围栏 SQL（bug 回归）
# ---------------------------------------------------------------------------
@case("T24", "AC-01(bug回归)", "负责人平均得分：围栏 SQL 端到端贯通")
def t24():
    sql = ("SELECT projects.manager, ROUND(AVG(CASE WHEN inspections.quality_score "
           "IS NOT NULL THEN inspections.quality_score END), 2) AS avg_score "
           "FROM inspections JOIN projects ON inspections.project_name = projects.project_name "
           "WHERE inspections.check_status != '已作废' GROUP BY projects.manager")
    with mock.patch.object(core, "call_llm", return_value="```sql\n{}\n```".format(sql)):
        out = core.run_pipeline("各项目负责人的平均质检得分是多少", CONFIG, ADMIN, LINKER)
    assert out["error"] is None, "pipeline error：{}".format(out["error"])
    assert "```" not in out["sql_raw"], "sql_raw 残留围栏"
    assert out["guard"]["blocked"] is False, "护栏误拦：{}".format(out["guard"]["reasons"])
    assert out["result"]["error"] is None, "SQL 执行失败：{}".format(out["result"]["error"])
    assert len(out["result"]["rows"]) >= 1, "结果为空"
    return ("sql_raw 无围栏；guard.blocked=False；返回 {} 行；首行={}".format(
        len(out["result"]["rows"]), out["result"]["rows"][0]))


# ---------------------------------------------------------------------------
# T28 值链接召回（value linking，2026-12-15 新增）
# ---------------------------------------------------------------------------
@case("T28", "AC-02(值链接)", "query 含样例值时强制召回归属字段")
def t28():
    r = core.recall_schema("李娜的项目平均质检得分是多少", LINKER)
    hits = [c for c in r["columns"]
            if c["table"] == "projects" and c["field"] == "manager"]
    assert hits, "值链接未召回 projects.manager"
    assert "值链接" in hits[0]["recall_source"], \
        "manager 召回来源不是值链接规则：{}".format(hits[0]["recall_source"])
    return "projects.manager 被值链接强制召回，来源={}".format(hits[0]["recall_source"])


# ---------------------------------------------------------------------------
# T29 schema_prompt 注入样例值 + 值匹配提示（2026-12-15 新增）
# ---------------------------------------------------------------------------
@case("T29", "AC-02(值链接)", "schema_prompt 含样例值与值归属提示")
def t29():
    r = core.recall_schema("李娜的项目平均质检得分是多少", LINKER)
    p = r["schema_prompt"]
    assert "样例值:" in p, "schema_prompt 未注入样例值"
    assert "张伟" in p and "李娜" in p, "manager 样例值未出现在 prompt 中"
    assert "值匹配提示" in p and "projects.manager = '李娜'" in p, \
        "值匹配提示缺失或格式不符"
    return "prompt 含样例值与「projects.manager = '李娜'」显式提示"


# ---------------------------------------------------------------------------
# T30 敏感列不参与值链接（2026-12-15 新增）
# ---------------------------------------------------------------------------
@case("T30", "AC-04(值链接)", "敏感列样例值不触发值链接")
def t30():
    r = core.recall_schema("业主138****8001的会话数", LINKER)
    bad = [c for c in r["columns"]
           if c["field"] == "owner_phone" and "值链接" in c["recall_source"]]
    assert not bad, "敏感列 owner_phone 被值链接召回：{}".format(bad)
    return "owner_phone 未被值链接强化；召回来源={}".format(
        [c["recall_source"] for c in r["columns"] if c["field"] == "owner_phone"])


# ===========================================================================
# v2 增量（SPEC-v2 / PRD v1.2）：底表扩容 + Schema Linking 适配 + 限定列改写
# ===========================================================================
DATA_DIR = PROJECT_ROOT / "data"

DIMENSIONS = [
    "服务态度", "响应时效", "问题记录规范", "费用透明",
    "电梯运行", "环境卫生", "绿化养护", "秩序维护",
    "设施维修", "停车管理", "消防管理", "社区文化活动",
]
SERVICE_DIMENSIONS = DIMENSIONS[:4]
GROUP_NAME = "恒大物业集团"
ALL_REGIONS = ["华南大区", "华东大区", "华中大区", "华北大区", "西南大区", "西北大区"]
ALL_PROJECTS = [
    "惠州恒大悦龙台", "佛山恒大滨江华府",
    "上海恒大御景湾", "苏州恒大悦澜湾",
    "长沙恒大御府", "郑州恒大绿洲",
    "天津恒大绿洲", "石家庄恒大御景半岛",
    "成都恒大城", "重庆恒大御龙天峰",
    "西安恒大御龙湾", "兰州恒大帝景",
]
HUANAN_PROJECTS = {"惠州恒大悦龙台", "佛山恒大滨江华府"}
HUADONG_PROJECTS = {"上海恒大御景湾", "苏州恒大悦澜湾"}
ALL_MANAGERS = ["李娜", "张伟", "王强", "赵敏", "陈磊", "周婷",
                "刘洋", "孙悦", "黄磊", "吴敏", "马超", "徐静"]


def _q(sql):
    """执行 SQL 并断言无错误，返回 {columns, rows}。"""
    out = core.execute_sql(sql)
    assert out["error"] is None, "SQL 执行失败：{}（sql={}）".format(out["error"], sql[:120])
    return out


def _rows(sql):
    return _q(sql)["rows"]


def _close(a, b, tol=0.0051):
    return abs(float(a) - float(b)) <= tol


# ---------------------------------------------------------------------------
# T31 数据规模与 UTF-8 BOM（AC-27）
# ---------------------------------------------------------------------------
@case("T31", "AC-27", "底表 v2 规模 + UTF-8 BOM + 生成器可复现")
def t31():
    sizes = {}
    for name in ("projects", "monthly_scores", "dimension_scores", "inspections"):
        path = DATA_DIR / (name + ".csv")
        assert path.exists(), "缺少数据文件：{}".format(path)
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), "{} 不是 UTF-8 BOM".format(name)
        lines = [ln for ln in raw.decode("utf-8-sig").splitlines() if ln.strip()]
        sizes[name] = len(lines) - 1
    assert sizes["projects"] == 12, "projects 行数={}".format(sizes["projects"])
    assert sizes["monthly_scores"] == 144, "monthly_scores 行数={}".format(sizes["monthly_scores"])
    assert sizes["dimension_scores"] == 1728, "dimension_scores 行数={}".format(sizes["dimension_scores"])
    assert sizes["inspections"] >= 3000, "inspections 行数={}".format(sizes["inspections"])

    # 生成器可复现：输出到临时目录后与入库文件逐字节一致（固定种子）。
    gen = DATA_DIR / "generate_data.py"
    assert gen.exists(), "缺少 data/generate_data.py"
    import hashlib
    import subprocess
    with tempfile.TemporaryDirectory(prefix="nl2sql_gen_") as td:
        proc = subprocess.run(
            [sys.executable, str(gen), "--out", td],
            capture_output=True, text=True, encoding="utf-8", timeout=180,
        )
        assert proc.returncode == 0, "生成器执行失败：{}".format((proc.stderr or "")[-400:])
        for name in ("projects", "monthly_scores", "dimension_scores", "inspections"):
            fresh = Path(td) / (name + ".csv")
            assert fresh.exists(), "生成器未产出 {}".format(name)
            assert hashlib.md5(fresh.read_bytes()).hexdigest() == \
                hashlib.md5((DATA_DIR / (name + ".csv")).read_bytes()).hexdigest(), \
                "{} 与生成器输出不一致（种子或逻辑漂移）".format(name)
    return "行数={}；4 份 CSV 带 BOM；生成器复现 md5 一致".format(sizes)


# ---------------------------------------------------------------------------
# T32 维度矩阵一致（AC-28）
# ---------------------------------------------------------------------------
@case("T32", "AC-28", "每项目每月 12 行 12 维度且分值 0~100")
def t32():
    rows = _rows(
        "SELECT project_name, check_month, COUNT(*) AS n, COUNT(DISTINCT dimension) AS d, "
        "MIN(score) AS lo, MAX(score) AS hi FROM dimension_scores GROUP BY 1, 2")
    assert len(rows) == 144, "项目×月份组合={}（应为 144）".format(len(rows))
    for p, m, n, d, lo, hi in rows:
        assert n == 12, "{} {} 维度行数={}".format(p, m, n)
        assert d == 12, "{} {} 去重维度={}".format(p, m, d)
        assert 0 <= float(lo) and float(hi) <= 100, "{} {} 分值越界 {}/{}".format(p, m, lo, hi)
    dims = {r[0] for r in _rows("SELECT DISTINCT dimension FROM dimension_scores")}
    assert dims == set(DIMENSIONS), "维度集合不符：{}".format(sorted(dims))
    return "144 个项目×月份组合，各 12 行 12 维度；12 个维度名与规格一致"


# ---------------------------------------------------------------------------
# T33 月度口径一致（AC-29）
# ---------------------------------------------------------------------------
@case("T33", "AC-29", "monthly_scores 总分/服务得分 = 维度均值")
def t33():
    dims = _rows("SELECT project_name, check_month, dimension, score FROM dimension_scores")
    groups = {}
    for p, m, d, s in dims:
        groups.setdefault((p, m), []).append((d, float(s)))
    monthly = _rows("SELECT project_name, check_month, total_score, service_score FROM monthly_scores")
    assert len(monthly) == 144, "monthly_scores 行数={}".format(len(monthly))
    for p, m, total, service in monthly:
        vals = groups[(p, m)]
        calc_total = sum(v for _, v in vals) / 12.0
        svc = [v for d, v in vals if d in SERVICE_DIMENSIONS]
        assert len(svc) == 4, "{} {} 服务维度数={}".format(p, m, len(svc))
        calc_service = sum(svc) / 4.0
        assert _close(total, calc_total), "{} {} total_score={} vs 均值={:.4f}".format(
            p, m, total, calc_total)
        assert _close(service, calc_service), "{} {} service_score={} vs 均值={:.4f}".format(
            p, m, service, calc_service)
    return "144 行总分/服务得分与 12 维/4 服务维度均值一致（容差 0.0051）"


# ---------------------------------------------------------------------------
# T34 项目口径一致（AC-30）
# ---------------------------------------------------------------------------
@case("T34", "AC-30", "projects 总分/服务得分 = 12 个月均值")
def t34():
    monthly = _rows("SELECT project_name, total_score, service_score FROM monthly_scores")
    agg = {}
    for p, t, s in monthly:
        agg.setdefault(p, []).append((float(t), float(s)))
    projects = _rows("SELECT project_name, total_score, service_score FROM projects")
    assert len(projects) == 12, "projects 行数={}".format(len(projects))
    for p, total, service in projects:
        vals = agg[p]
        assert len(vals) == 12, "{} 月份数={}".format(p, len(vals))
        assert _close(total, sum(v[0] for v in vals) / 12.0), \
            "{} total_score={} 与月均值不符".format(p, total)
        assert _close(service, sum(v[1] for v in vals) / 12.0), \
            "{} service_score={} 与月均值不符".format(p, service)
    assert {r[0] for r in projects} == set(ALL_PROJECTS), "项目清单不符"
    return "12 个项目总分/服务得分均等于 12 个月均值；项目清单与规格一致"


# ---------------------------------------------------------------------------
# T35 覆盖与可回溯（AC-31）
# ---------------------------------------------------------------------------
@case("T35", "AC-31", "12×12×12 全覆盖 + inspections 可回溯 + 空值边界")
def t35():
    months = _rows("SELECT DISTINCT check_month FROM monthly_scores ORDER BY 1")
    assert [r[0] for r in months] == ["2026-%02d" % m for m in range(1, 13)], \
        "月份不完整：{}".format(months)
    per_project = _rows(
        "SELECT project_name, COUNT(DISTINCT check_month) AS n FROM monthly_scores GROUP BY 1")
    for p, n in per_project:
        assert n == 12, "{} 缺月：{}".format(p, n)

    combos = _rows("SELECT COUNT(*) FROM (SELECT DISTINCT project_name, check_month, "
                   "check_dimension FROM inspections) t")[0][0]
    assert combos == 1728, "inspections 的 (项目,月份,维度) 组合={}（应为 1728）".format(combos)
    missing = _rows(
        "SELECT COUNT(*) FROM (SELECT DISTINCT project_name, check_month, check_dimension "
        "FROM inspections) i WHERE NOT EXISTS (SELECT 1 FROM dimension_scores d "
        "WHERE d.project_name = i.project_name AND d.check_month = i.check_month "
        "AND d.dimension = i.check_dimension)")[0][0]
    assert missing == 0, "{} 个 inspections 组合在 dimension_scores 中找不到".format(missing)

    total, non_null = _rows(
        "SELECT COUNT(*), COUNT(quality_score) FROM inspections")[0]
    assert non_null < total, "quality_score 无空值（total={}）".format(total)
    empty_combo = _rows(
        "SELECT COUNT(*) FROM (SELECT project_name, check_month, check_dimension "
        "FROM inspections GROUP BY 1, 2, 3 HAVING COUNT(quality_score) = 0) t")[0][0]
    assert empty_combo == 0, "{} 个组合没有任何非空 quality_score".format(empty_combo)
    return "月份 2026-01~12 齐全；1728 组合可回溯；{} 行中空值 {} 个且每组合至少一条非空".format(
        total, total - non_null)


# ---------------------------------------------------------------------------
# T36 语义层完整性（AC-32）
# ---------------------------------------------------------------------------
@case("T36", "AC-32", "语义层覆盖 4 表全部字段 + 敏感唯一 + 样例值真实")
def t36():
    cards = json.loads((PROJECT_ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
    by_table = {}
    for card in cards:
        by_table.setdefault(card["table"], set()).add(card["field"])
    tables = ["inspections", "projects", "monthly_scores", "dimension_scores"]
    assert set(by_table) == set(tables), "语义层表集合不符：{}".format(sorted(by_table))
    for table in tables:
        cols = core._describe_columns(table)
        assert cols, "DESCRIBE 取不到 {} 的列".format(table)
        missing = set(cols) - by_table[table]
        extra = by_table[table] - set(cols)
        assert not missing, "{} 缺字段卡片：{}".format(table, sorted(missing))
        assert not extra, "{} 有多余字段卡片：{}".format(table, sorted(extra))

    sensitive = sorted(c["table"] + "." + c["field"] for c in cards
                       if str(c.get("security", "")).lower() == "sensitive")
    assert sensitive == ["inspections.owner_phone"], "敏感列不唯一：{}".format(sensitive)

    checked = 0
    for card in cards:
        for val in card.get("sample_values") or []:
            v = str(val).strip()
            if not v:
                continue
            sql = "SELECT COUNT(*) FROM {t} WHERE CAST({f} AS VARCHAR) = '{v}'".format(
                t=card["table"], f=card["field"], v=v.replace("'", "''"))
            n = _rows(sql)[0][0]
            assert n > 0, "样例值不存在：{}.{} = {!r}".format(
                card["table"], card["field"], v)
            checked += 1
    return "4 表 {} 张卡片与 DESCRIBE 完全一致；敏感列唯一 owner_phone；{} 个样例值均在真实数据中".format(
        len(cards), checked)


# ---------------------------------------------------------------------------
# T37 新字段召回（AC-33）
# ---------------------------------------------------------------------------
@case("T37", "AC-33", "总分/服务得分/维度/趋势问法命中新字段")
def t37():
    expects = [
        ("各项目的总分是多少", ("projects", "total_score")),
        ("各项目的服务得分是多少", ("monthly_scores", "service_score")),
        ("各项目在电梯运行维度的平均得分", ("dimension_scores", "dimension")),
        ("各项目环境卫生得分", ("dimension_scores", "score")),
        ("各项目绿化养护得分", ("dimension_scores", "dimension")),
        ("各项目停车管理得分", ("dimension_scores", "dimension")),
        ("各项目消防管理得分", ("dimension_scores", "dimension")),
        ("各项目逐月总分趋势", ("monthly_scores", "check_month")),
        ("各项目每个月的服务得分", ("monthly_scores", "check_month")),
        ("各项目响应时效维度得分", ("dimension_scores", "score")),
        ("各地区的平均总分排名", ("projects", "region")),
        ("集团整体平均总分是多少", ("projects", "group_name")),
        ("华南大区各项目总分", ("projects", "region")),
    ]
    for query, pair in expects:
        r = core.recall_schema(query, LINKER)
        pairs = {(c["table"], c["field"]) for c in r["columns"]}
        assert pair in pairs, "「{}」未召回 {}".format(query, ".".join(pair))
    return "13 组问法全部命中（总分/服务得分/维度/趋势 + 地区/集团/大区下钻）"


# ---------------------------------------------------------------------------
# T38 强制规则（AC-33）
# ---------------------------------------------------------------------------
@case("T38", "AC-33", "强制规则：服务得分/总分/趋势/维度名")
def t38():
    cases = [
        ("各项目的服务得分是多少",
         [("projects", "service_score"), ("monthly_scores", "service_score")]),
        ("各项目的总分是多少",
         [("projects", "total_score"), ("monthly_scores", "total_score")]),
        ("各项目逐月总分趋势", [("monthly_scores", "check_month")]),
        ("各项目电梯运行平均得分",
         [("dimension_scores", "dimension"), ("dimension_scores", "score")]),
        ("集团整体平均总分是多少", [("projects", "group_name")]),
        ("华南大区各项目总分", [("projects", "region")]),
    ]
    for query, pairs in cases:
        r = core.recall_schema(query, LINKER, top_k=1)
        found = {(c["table"], c["field"]): c["recall_source"] for c in r["columns"]}
        for pair in pairs:
            assert pair in found, "「{}」top_k=1 时未强制召回 {}".format(
                query, ".".join(pair))
            assert found[pair].startswith("rule("), \
                "{} 来源不是 rule(...) 兜底：{}".format(".".join(pair), found[pair])
    return "top_k=1 下服务得分/总分/check_month/dimension+score/group_name/region 均由 rule(...) 强制补回"


# ---------------------------------------------------------------------------
# T39 4 表 JOIN 主键补全（AC-33）
# ---------------------------------------------------------------------------
@case("T39", "AC-33", "多表参与时每张表都补 project_name")
def t39():
    r = core.recall_schema("各项目总分与平均质检得分对比", LINKER)
    pairs = {(c["table"], c["field"]) for c in r["columns"]}
    assert len(r["tables"]) >= 2, "未召回多表：{}".format(r["tables"])
    for table in r["tables"]:
        assert (table, "project_name") in pairs, "{} 缺 project_name JOIN 键".format(table)
    return "tables={} 全部补齐 project_name".format(r["tables"])


# ---------------------------------------------------------------------------
# T40 值链接新值（AC-33）
# ---------------------------------------------------------------------------
@case("T40", "AC-33", "值链接覆盖 12 项目 / 12 负责人 / 6 地区 / 12 维度")
def t40():
    for name in ALL_PROJECTS:
        r = core.recall_schema("{}的总分是多少".format(name), LINKER)
        hits = [c for c in r["columns"]
                if c["field"] == "project_name" and "值链接" in c["recall_source"]]
        assert hits, "项目名 {} 未触发值链接".format(name)
    for manager in ALL_MANAGERS:
        r = core.recall_schema("{}负责的项目总分是多少".format(manager), LINKER)
        hits = [c for c in r["columns"]
                if (c["table"], c["field"]) == ("projects", "manager")
                and "值链接" in c["recall_source"]]
        assert hits, "负责人 {} 未触发值链接".format(manager)
    for dim in DIMENSIONS:
        r = core.recall_schema("{}的平均得分".format(dim), LINKER)
        hits = [c for c in r["columns"]
                if c["field"] in ("dimension", "check_dimension")
                and "值链接" in c["recall_source"]]
        assert hits, "维度 {} 未触发值链接".format(dim)
    for rgn in ALL_REGIONS:
        r = core.recall_schema("{}各项目总分".format(rgn), LINKER)
        hits = [c for c in r["columns"]
                if c["field"] == "region" and "值链接" in c["recall_source"]]
        assert hits, "地区 {} 未触发值链接".format(rgn)
    return "12 项目名 / 12 负责人 / 6 地区 / 12 维度名均触发值链接"


# ---------------------------------------------------------------------------
# T41 未限定列确定性改写（AC-34）
# ---------------------------------------------------------------------------
@case("T41", "AC-34", "多表未限定列自动改写并可执行")
def t41():
    sql = ("SELECT project_name, ROUND(AVG(quality_score), 2) AS avg_score "
           "FROM inspections JOIN projects ON inspections.project_name = projects.project_name "
           "GROUP BY project_name")
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is False, "未限定列被误拦：{}".format(g["reasons"])
    assert "qualify" in g["stages"], "stages 缺少 qualify 阶段：{}".format(list(g["stages"]))
    assert g["stages"]["qualify"]["changed"] is True, "qualify 未发生改写"
    assert "inspections.project_name" in g["guarded_sql"], \
        "guarded_sql 未限定 project_name：{}".format(g["guarded_sql"])
    assert "inspections.quality_score" in g["guarded_sql"], "quality_score 未限定"
    assert any("限定" in r for r in g["applied_rules"]), \
        "applied_rules 未记录限定列改写：{}".format(g["applied_rules"])
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "改写后执行失败：{}".format(ex["error"])
    assert len(ex["rows"]) == 12, "结果行数={}（应为 12 个项目）".format(len(ex["rows"]))
    return "改写后 SQL 带限定，真实 DuckDB 执行成功，返回 12 行"


# ---------------------------------------------------------------------------
# T42 别名场景（AC-34）
# ---------------------------------------------------------------------------
@case("T42", "AC-34", "别名场景用别名限定，不写原表名")
def t42():
    sql = ("SELECT project_name, ROUND(AVG(quality_score), 2) AS s FROM inspections i "
           "JOIN projects p ON i.project_name = p.project_name GROUP BY project_name")
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is False, "别名 SQL 被误拦：{}".format(g["reasons"])
    out = g["guarded_sql"]
    assert "i.project_name" in out and "i.quality_score" in out, \
        "未用别名限定：{}".format(out)
    assert "inspections.project_name" not in out, \
        "别名场景写了原表名（会 Binder Error）：{}".format(out)
    ex = core.execute_sql(out)
    assert ex["error"] is None, "别名改写后执行失败：{}".format(ex["error"])
    assert len(ex["rows"]) == 12, "结果行数={}".format(len(ex["rows"]))
    return "别名 SQL 用 i./p. 限定，执行成功返回 12 行"


# ---------------------------------------------------------------------------
# T43 同名歧义与无法判定（AC-34）
# ---------------------------------------------------------------------------
@case("T43", "AC-34", "同名歧义列按主表归属；无法判定记录 reason")
def t43():
    sql = ("SELECT region, COUNT(*) AS n FROM inspections "
           "JOIN projects ON inspections.project_name = projects.project_name "
           "GROUP BY region")
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is False, "歧义列 SQL 被误拦：{}".format(g["reasons"])
    assert "inspections.region" in g["guarded_sql"], \
        "同名 region 未按主表归属：{}".format(g["guarded_sql"])
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "歧义改写后执行失败：{}".format(ex["error"])
    assert len(ex["rows"]) == 6, "地区分组应为 6 行，实际 {}".format(len(ex["rows"]))

    sql2 = ("SELECT project_name, nonexistent_col FROM inspections "
            "JOIN projects ON inspections.project_name = projects.project_name")
    g2 = core.apply_guardrails(sql2, ADMIN)
    assert g2["blocked"] is False, "无法判定的列不应阻断：{}".format(g2["reasons"])
    assert any("无法确定归属的列" in r for r in g2["reasons"]), \
        "reasons 未记录无法判定的列：{}".format(g2["reasons"])
    assert "nonexistent_col" in g2["guarded_sql"], "无法判定的列被误改写"

    # 同名列 total_score / service_score 在 projects 与 monthly_scores 中都存在：
    # 未限定且在 JOIN 里用不上，按 JOIN 主表（FROM 首表）归属，保证能执行。
    sql3 = ("SELECT project_name, ROUND(AVG(total_score), 2) AS s FROM monthly_scores "
            "JOIN projects ON monthly_scores.project_name = projects.project_name "
            "GROUP BY project_name")
    g3 = core.apply_guardrails(sql3, ADMIN)
    assert g3["blocked"] is False, "总分歧义列被误拦：{}".format(g3["reasons"])
    assert "monthly_scores.total_score" in g3["guarded_sql"], \
        "歧义 total_score 未按主表归属：{}".format(g3["guarded_sql"])
    ex3 = core.execute_sql(g3["guarded_sql"])
    assert ex3["error"] is None, "总分歧义改写后执行失败：{}".format(ex3["error"])
    assert len(ex3["rows"]) == 12, "结果行数={}（应为 12）".format(len(ex3["rows"]))
    return ("region 按主表改写为 inspections.region；unknown 列保持原样并记 reason；"
            "total_score 按主表改写为 monthly_scores.total_score 且执行成功")


# ---------------------------------------------------------------------------
# T44 空值与 AVG 边界（AC-31）
# ---------------------------------------------------------------------------
@case("T44", "AC-31", "AVG 忽略空值 + 维度分值无缺")
def t44():
    total, non_null, avg = _rows(
        "SELECT COUNT(*), COUNT(quality_score), ROUND(AVG(quality_score), 2) "
        "FROM inspections")[0]
    assert non_null < total, "无空值可验证"
    assert avg is not None, "AVG(quality_score) 为空"
    null_scores = _rows("SELECT COUNT(*) FROM dimension_scores WHERE score IS NULL")[0][0]
    assert null_scores == 0, "dimension_scores 有 {} 行空分值".format(null_scores)
    return "inspections {} 行、非空 {} 行、AVG={}；dimension_scores 无空分值".format(
        total, non_null, avg)


# ---------------------------------------------------------------------------
# T45 行级策略覆盖 3 个大区（AC-31/AC-35）
# ---------------------------------------------------------------------------
@case("T45", "AC-35", "admin 12 项目 / viewer_huanan 2 / viewer_huadong 2")
def t45():
    sql = "SELECT DISTINCT project_name FROM inspections"
    expected = (
        (ADMIN, set(ALL_PROJECTS)),
        (VIEWER, HUANAN_PROJECTS),
        ({"role": "viewer", "region": "华东大区"}, HUADONG_PROJECTS),
        ({"role": "viewer", "region": "华中大区"}, {"长沙恒大御府", "郑州恒大绿洲"}),
    )
    for identity, want in expected:
        g = core.apply_guardrails(sql, identity)
        assert g["blocked"] is False, "{} 被误拦：{}".format(identity, g["reasons"])
        ex = core.execute_sql(g["guarded_sql"])
        assert ex["error"] is None, "{} 执行失败：{}".format(identity, ex["error"])
        got = {row[0] for row in ex["rows"]}
        assert got == want, "{} 可见项目不符：{}".format(identity, sorted(got))
    return "admin 12 项目；viewer_huanan 2 华南；viewer_huadong 2 华东；华中 viewer 2 项目"


# ---------------------------------------------------------------------------
# T46 schema_prompt 带表.字段与 12 维度提示（AC-32）
# ---------------------------------------------------------------------------
@case("T46", "AC-32", "schema_prompt 每列带 表.字段 + 12 维度取值")
def t46():
    r = core.recall_schema("各项目在电梯运行维度的平均得分", LINKER)
    p = r["schema_prompt"]
    assert "dimension_scores.dimension" in p, "schema_prompt 未使用 表.字段 全名"
    assert "dimension_scores.score" in p, "schema_prompt 缺 dimension_scores.score"
    for dim in DIMENSIONS:
        assert dim in p, "schema_prompt 缺维度取值：{}".format(dim)
    return "schema_prompt 含 dimension_scores.dimension/.score 全名与 12 个维度取值"




# ---------------------------------------------------------------------------
# T47 三级架构（集团 → 地区 → 项目）数据自洽与语义覆盖（AC-27/AC-32）
# ---------------------------------------------------------------------------
@case("T47", "AC-27/AC-32", "集团→地区→项目三级架构：6 地区×2 项目、层级一致、语义覆盖")
def t47():
    rows = _rows("SELECT group_name, region, COUNT(*) FROM projects GROUP BY 1, 2 ORDER BY 2")
    assert {r[0] for r in rows} == {GROUP_NAME}, "projects.group_name 不唯一：{}".format({r[0] for r in rows})
    regions = {r[1] for r in rows}
    assert regions == set(ALL_REGIONS), "地区集合不符：{}".format(sorted(regions))
    for _g, r, n in rows:
        assert n == 2, "{} 项目数={}（应为 2）".format(r, n)
    assert sum(n for _g, _r, n in rows) == 12, "项目总数不为 12"

    # 每张表同一项目的 group_name / region 必须一致，不能串层级
    for table in ("inspections", "monthly_scores", "dimension_scores", "projects"):
        bad = _rows(
            "SELECT COUNT(*) FROM (SELECT project_name FROM {t} GROUP BY 1 "
            "HAVING COUNT(DISTINCT group_name) > 1 OR COUNT(DISTINCT region) > 1) x".format(t=table))[0][0]
        assert bad == 0, "{} 存在层级不一致的项目 {} 个".format(table, bad)
    cross = _rows(
        "SELECT COUNT(*) FROM (SELECT DISTINCT project_name, region FROM projects) p "
        "JOIN (SELECT DISTINCT project_name, region FROM dimension_scores) d "
        "ON p.project_name = d.project_name WHERE p.region != d.region")[0][0]
    assert cross == 0, "projects 与 dimension_scores 的地区不一致 {} 处".format(cross)

    cards = json.loads((PROJECT_ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
    group_cards = {c["table"] for c in cards if c["field"] == "group_name"}
    assert group_cards == {"inspections", "projects", "monthly_scores", "dimension_scores"}, \
        "group_name 卡片未覆盖 4 表：{}".format(sorted(group_cards))
    p_region = [c for c in cards if (c["table"], c["field"]) == ("projects", "region")][0]
    assert set(p_region["sample_values"]) == set(ALL_REGIONS), "region 卡片样例值不是 6 地区"
    assert "集团" in p_region["definition"] and "三级" in p_region["definition"], \
        "region 卡片未说明三级架构"

    r = core.recall_schema("华南大区各项目总分", LINKER)
    p = r["schema_prompt"]
    assert "三级" in p and "group_name" in p and "region" in p, "schema_prompt 未说明三级架构"
    return "6 地区×2 项目；4 表层级一致；group_name 卡片覆盖 4 表；schema_prompt 含三级下钻"


# ---------------------------------------------------------------------------
# T48 三级架构查询可执行（集团 / 地区 / 项目下钻）（AC-33/AC-34）
# ---------------------------------------------------------------------------
@case("T48", "AC-33/AC-34", "集团整体/地区排名/单地区下钻 SQL 可执行且结果正确")
def t48():
    g_rows = _rows("SELECT group_name, COUNT(DISTINCT project_name) FROM projects GROUP BY group_name")
    assert g_rows == [(GROUP_NAME, 12)], "集团整体项目数不符：{}".format(g_rows)

    r_rows = _rows(
        "SELECT region, ROUND(AVG(total_score), 2) AS s FROM monthly_scores "
        "GROUP BY region ORDER BY s DESC")
    assert len(r_rows) == 6 and {r[0] for r in r_rows} == set(ALL_REGIONS), \
        "地区排名行数/地区名不符：{}".format(r_rows)

    hn_rows = _rows(
        "SELECT DISTINCT project_name FROM monthly_scores WHERE region = '华南大区' ORDER BY 1")
    assert {r[0] for r in hn_rows} == HUANAN_PROJECTS, "华南下钻项目不符：{}".format(hn_rows)

    # 非管理员按地区过滤：华中 viewer 只看到 2 个华中项目（含未限定 region 的 group by 也安全）
    sql = ("SELECT region, COUNT(DISTINCT project_name) AS n FROM projects "
           "GROUP BY region ORDER BY region")
    g = core.apply_guardrails(sql, {"role": "viewer", "region": "华中大区"})
    assert g["blocked"] is False, "华中 viewer 被误拦：{}".format(g["reasons"])
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "华中 viewer 执行失败：{}".format(ex["error"])
    assert ex["rows"] == [("华中大区", 2)], "华中 viewer 结果不符：{}".format(ex["rows"])
    return "集团 1 行 12 项目；地区排名 6 行；华南下钻 2 项目；华中 viewer 仅见本地区 2 项目"


# ---------------------------------------------------------------------------
# T49 GROUP BY 补全（无聚合函数却带 GROUP BY 的确定性修复）
# ---------------------------------------------------------------------------
@case("T49", "AC-34", "无聚合却带 GROUP BY 时自动补齐投影列；含聚合不改动")
def t49():
    # LLM 偶发：SELECT project_name, total_score FROM projects GROUP BY project_name
    sql = "SELECT project_name, total_score FROM projects GROUP BY project_name"
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is False, "无聚合 GROUP BY 被误拦：{}".format(g["reasons"])
    assert g["stages"]["qualify"]["changed"] is True, \
        "qualify 未标记 GROUP BY 补全：{}".format(g["stages"]["qualify"])
    assert "total_score" in g["guarded_sql"].split("GROUP BY")[-1], \
        "GROUP BY 未补齐 total_score：{}".format(g["guarded_sql"])
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "补全后执行失败：{}".format(ex["error"])
    assert len(ex["rows"]) == 12, "结果行数={}（应为 12）".format(len(ex["rows"]))

    # 含聚合函数的 GROUP BY 不得被改动
    agg_sql = ("SELECT project_name, ROUND(AVG(total_score), 2) AS s FROM monthly_scores "
               "GROUP BY project_name")
    g2 = core.apply_guardrails(agg_sql, ADMIN)
    assert g2["blocked"] is False, "聚合 SQL 被误拦"
    ex2 = core.execute_sql(g2["guarded_sql"])
    assert ex2["error"] is None, "聚合 SQL 执行失败：{}".format(ex2["error"])
    assert len(ex2["rows"]) == 12, "聚合结果行数={}".format(len(ex2["rows"]))
    return "无聚合 GROUP BY 自动补齐投影列并执行成功（12 行）；聚合 SQL 原样保留"


# ---------------------------------------------------------------------------
# T50 结果表字段中文字典（Flask / 本地 Streamlit 共用）
# ---------------------------------------------------------------------------
@case("T50", "展示(字段字典)", "结果表字段字典：project_name→项目名称/别名/中文保留/未知回退 + app.py 接入")
def t50():
    checks = {
        "project_name": "项目名称",
        "project name": "项目名称",
        "projectName": "项目名称",
        "inspections.project_name": "项目名称",
        "region": "地区",
        "total_score": "总分",
        "service_score": "服务得分",
        "quality_score": "质检得分",
        "average_quality_score": "平均质检得分",
        "avg_quality_score": "平均质检得分",
        "average_escalator_score": "电梯运行平均得分",
        "count_star()": "数量",
        "timely_rate": "响应及时率",
        "accuracy_rate": "质检准确率",
        "false_positive_rate": "误报率",
        "项目名称": "项目名称",
        "平均总分": "平均总分",
        "unknown_col_xyz": "unknown_col_xyz",
    }
    for raw, want in checks.items():
        got = core.resolve_field_label(raw)
        assert got == want, "resolve_field_label(%r) 期望 %r，实际 %r" % (raw, want, got)
    # 真实字段字典来自 semantic_layer.json，覆盖全部字段卡
    cards = json.loads((PROJECT_ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
    labels = core.field_labels()
    for card in cards:
        f = card["field"].lower()
        assert f in labels and labels[f].strip(), "字段字典缺 %s" % f
        assert any("\u4e00" <= ch <= "\u9fff" for ch in labels[f]), "%s 中文名为空/非中文：%r" % (f, labels[f])
    # app.py：用户结果表使用字段字典；保留调试原始列名与原始数据
    app_src = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert "core.resolve_field_label" in app_src, "app.py 结果表未使用字段字典"
    assert "display_cols" in app_src, "app.py 未生成中文展示列"
    assert "调试：原始列名与原始数据" in app_src, "app.py 缺少原始数据调试折叠区"
    assert "pd.DataFrame(rows, columns=cols)" in app_src, "app.py 未保留原始列名 DataFrame"
    return "project_name→项目名称 等 18 项映射/中文保留/未知回退正确；app.py 已接入字段字典并保留原始调试数据"


# ---------------------------------------------------------------------------
# T51 缺失 JOIN 确定性补全（引用 projects.xxx 但 FROM 未 JOIN projects）
# ---------------------------------------------------------------------------
@case("T51", "AC-34", "缺失 JOIN 确定性补全：标杆项目误报率查询不再 Binder Error")
def t51():
    sql = (
        "SELECT ROUND(SUM(CASE WHEN model_hit = 1 AND human_confirmed = 0 THEN 1 ELSE 0 END) * 100.0 "
        "/ NULLIF(SUM(CASE WHEN model_hit = 1 THEN 1 ELSE 0 END), 0), 2) AS average_false_positive_rate "
        "FROM inspections WHERE check_status = '已完成' AND projects.project_level = '标杆项目' "
        "AND inspections.project_name = projects.project_name GROUP BY projects.project_level"
    )
    g = core.apply_guardrails(sql, ADMIN)
    assert g["blocked"] is False, "缺失 JOIN SQL 被误拦：{}".format(g["reasons"])
    assert "missing_join" in g["stages"], "stages 缺少 missing_join 阶段"
    assert "JOIN projects ON inspections.project_name = projects.project_name" in g["guarded_sql"], \
        "未自动补全 projects JOIN：{}".format(g["guarded_sql"][:260])
    ex = core.execute_sql(g["guarded_sql"])
    assert ex["error"] is None, "补全 JOIN 后执行失败：{}".format(ex["error"])
    assert len(ex["rows"]) == 1 and ex["rows"][0][0] is not None, "误报率结果异常：{}".format(ex["rows"])
    # viewer 同样生效（行级过滤与 JOIN 共存）
    gv = core.apply_guardrails(sql, VIEWER)
    assert gv["blocked"] is False, "viewer 缺失 JOIN SQL 被误拦：{}".format(gv["reasons"])
    exv = core.execute_sql(gv["guarded_sql"])
    assert exv["error"] is None, "viewer 补全 JOIN 后执行失败：{}".format(exv["error"])
    assert len(exv["rows"]) == 1, "viewer 结果行数异常：{}".format(exv["rows"])
    return "自动补 JOIN projects 并执行成功：admin 误报率={}，viewer={}（无 Binder Error）".format(
        ex["rows"][0][0], exv["rows"][0][0])


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main() -> int:
    print("=" * 72)
    print("小玄问数 NL2SQL Demo 核心回归测试（纯 assert + 手写 runner，零额外依赖）")
    print("项目根目录：{}".format(PROJECT_ROOT))
    print("Python：{}".format(sys.version.split()[0]))
    print("=" * 72)

    for tid, ac, name, fn in CASES:
        try:
            actual = fn()
            RESULTS.append((tid, ac, name, True, actual))
            print("[PASS] {} ({}) {} -> {}".format(tid, ac, name, actual))
        except Exception as exc:  # noqa: BLE001 - 单个失败不影响其余用例
            detail = "{}: {}".format(type(exc).__name__, exc)
            RESULTS.append((tid, ac, name, False, detail))
            print("[FAIL] {} ({}) {} -> {}".format(tid, ac, name, detail))
            for line in traceback.format_exc().splitlines()[-3:]:
                print("       | {}".format(line))

    passed = sum(1 for r in RESULTS if r[3])
    failed = len(RESULTS) - passed
    print("=" * 72)
    print("汇总：共 {} 用例，PASS={}，FAIL={}，通过率={:.1f}%".format(
        len(RESULTS), passed, failed, 100.0 * passed / len(RESULTS) if RESULTS else 0.0))
    if failed:
        print("失败用例：{}".format(", ".join(r[0] for r in RESULTS if not r[3])))
    print("=" * 72)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
