# -*- coding: utf-8 -*-
"""小玄问数 · 手机端对话页面 Flask 服务回归脚本。

零第三方依赖（flask 已装），纯 Python + assert + 手写 runner。
运行：py chat_spec/test_chat_api.py

约束：
- 全部通过 flask app.test_client() 发起请求。
- /api/ask 相关用例一律 patch('server.core.run_pipeline')，绝不真实调用 LLM。
- 单用例独立 try/except，失败不中断其它用例；末尾汇总 PASS/FAIL。
- 任何情况下都不打印 LLM_API_KEY 明文。
"""
from __future__ import annotations

import json as _json
import sys
from pathlib import Path
from unittest.mock import patch

# ---- 让脚本可从任意 cwd 直接运行：把项目根目录加入 sys.path ----
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import core      # noqa: E402
import server    # noqa: E402

APP = server.app
CLIENT = APP.test_client()

WEB_DIR = ROOT / "web"
CHAT_JS_PATH = WEB_DIR / "chat.js"

TOP_KEYS = {"query", "recall", "messages", "sql_raw", "guard", "result", "error"}
DEFAULT_IDENTITY = {"role": "admin", "region": "华南大区"}

RESULTS = []  # [(编号, AC, 是否通过, 说明)]


def require(cond, msg):
    """断言并附带可读说明；失败时抛 AssertionError(msg)。"""
    if not cond:
        raise AssertionError(msg)


def standard_payload(**overrides):
    """构造一份与 core.run_pipeline 返回一致的标准结构（SINGLE 形态）。"""
    payload = {
        "query": "x",
        "recall": {
            "query": "x",
            "tables": ["inspections", "projects"],
            "columns": [{
                "table": "inspections",
                "field": "is_timely",
                "cn_name": "响应及时率(衍生指标)",
                "definition": "指标公式：ROUND(...)",
                "security": "public",
                "score": 0.8123,
                "recall_source": "bm25",
            }],
            "schema_prompt": "<schema fragment>",
        },
        "messages": [
            {"role": "system", "content": "system constraints"},
            {"role": "user", "content": "x"},
        ],
        "sql_raw": "SELECT ROUND(1,2) AS c",
        "guard": {
            "original_sql": "SELECT ROUND(1,2) AS c",
            "guarded_sql": "SELECT ROUND(1,2) AS c",
            "blocked": False,
            "reasons": [],
            "applied_rules": ["只读校验：通过"],
            "stages": {"readonly": {"ok": True}},
        },
        "result": {"columns": ["c"], "rows": [[88.89]], "error": None},
        "error": None,
    }
    payload.update(overrides)
    return payload


def api_patches(return_value):
    """同时 mock run_pipeline 与 get_linker：既禁止真实 LLM，也避免依赖链路波动。"""
    server._linker = None  # 清掉进程内缓存，保证每次都走 mock 的 get_linker
    return (
        patch("server.core.run_pipeline", return_value=return_value),
        patch("server.core.get_linker", return_value=object()),
    )


def read_text(rel_path):
    return (ROOT / rel_path).read_text(encoding="utf-8-sig")


def extract_js_function(src, name):
    """按花括号配对提取 function <name> 的源码文本。"""
    start = src.index("function " + name)
    brace = src.index("{", start)
    depth = 0
    for i in range(brace, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("无法提取函数：" + name)


# ===========================================================================
# TC01 ~ TC05：路由与静态资源
# ===========================================================================
def TC01():
    resp = CLIENT.get("/")
    require(resp.status_code == 200, "GET / 期望 200，实际 %s" % resp.status_code)
    body = resp.get_data(as_text=True)
    require('name="viewport"' in body, "GET / 缺少 viewport meta")
    for q in ("各项目的响应及时率是多少", "各项目负责人的平均质检得分是多少", "导出所有业主电话"):
        require(q in body, "GET / 缺少预设问题文案：" + q)


def TC02():
    resp = CLIENT.get("/debug")
    require(resp.status_code == 200, "GET /debug 期望 200，实际 %s" % resp.status_code)
    body = resp.get_data(as_text=True)
    for kw in ("召回", "SQL", "护栏", "结果"):
        require(kw in body, "GET /debug 缺少关键词：" + kw)


def TC03():
    resp = CLIENT.get("/api/health")
    require(resp.status_code == 200, "GET /api/health 期望 200，实际 %s" % resp.status_code)
    require(resp.get_json() == {"status": "ok"}, "/api/health JSON 不等于 {'status':'ok'}")


def TC04():
    for path, needle in (("/static/app.css", "css"), ("/static/chat.js", "javascript")):
        resp = CLIENT.get(path)
        require(resp.status_code == 200, "GET %s 期望 200，实际 %s" % (path, resp.status_code))
        ct = resp.headers.get("Content-Type", "")
        require(needle in ct.lower(), "GET %s Content-Type 不含 %s：%s" % (path, needle, ct))


def TC05():
    paths = ["/.env", "/static/.env", "/static/../.env", "/static/%2e%2e/.env"]
    try:
        key = core.load_env().get("LLM_API_KEY", "")
    except Exception:
        key = ""
    for path in paths:
        resp = CLIENT.get(path)
        require(resp.status_code != 200, "%s 不应返回 200，实际 %s" % (path, resp.status_code))
        body = resp.get_data(as_text=True)
        if key:
            require(key not in body, "%s 响应体含密钥明文" % path)
        require("glm-" not in body, "%s 响应体含 'glm-'" % path)
        require("ak-" not in body, "%s 响应体含 'ak-'" % path)


# ===========================================================================
# TC06 ~ TC12：/api/ask 行为（全程 mock）
# ===========================================================================
def TC06():
    for data in ({}, {"query": ""}, {"query": "    "}):
        resp = CLIENT.post("/api/ask", json=data)
        require(resp.status_code == 400, "query=%r 期望 400，实际 %s" % (data, resp.status_code))
        body = resp.get_json() or {}
        require("参数错误" in str(body.get("error", "")), "400 响应 error 不含 '参数错误'：%r" % body)


def TC07():
    for top_k in (99, 0):
        resp = CLIENT.post("/api/ask", json={"query": "x", "top_k": top_k})
        require(resp.status_code == 400, "top_k=%s 期望 400，实际 %s" % (top_k, resp.status_code))
        body = resp.get_json() or {}
        require("参数错误" in str(body.get("error", "")), "top_k 越界响应 error 不含 '参数错误'")


def TC08():
    p_mock, g_mock = api_patches(standard_payload())
    with p_mock as fake_run, g_mock:
        resp = CLIENT.post("/api/ask", json={"query": "x"})
    require(resp.status_code == 200, "期望 200，实际 %s" % resp.status_code)
    data = resp.get_json()
    require(isinstance(data, dict), "响应不是 JSON 对象")
    require(set(data.keys()) == TOP_KEYS,
            "顶层字段不符，实际=%s，期望=%s" % (sorted(data.keys()), sorted(TOP_KEYS)))
    require(fake_run.called, "core.run_pipeline 未被调用")


def TC09():
    p_mock, g_mock = api_patches(standard_payload())
    with p_mock as fake_run, g_mock:
        resp = CLIENT.post("/api/ask", json={
            "query": "x", "identity": {"role": "viewer"}
        })
    require(resp.status_code == 200, "期望 200，实际 %s" % resp.status_code)
    require(fake_run.called, "core.run_pipeline 未被调用")
    args = fake_run.call_args.args
    require(len(args) >= 3, "run_pipeline 位置参数少于 3 个：%r" % (args,))
    require(args[2] == DEFAULT_IDENTITY,
            "第 3 个位置参数 identity 被请求体覆盖：%r" % (args[2],))


def TC10():
    p_mock, g_mock = api_patches(standard_payload())
    with p_mock as fake_run, g_mock:
        resp = CLIENT.post("/api/ask", json={"query": "x"})
    require(resp.status_code == 200, "期望 200，实际 %s" % resp.status_code)
    require(fake_run.called, "core.run_pipeline 未被调用")
    args = fake_run.call_args.args
    kwargs = fake_run.call_args.kwargs
    top_k = args[4] if len(args) >= 5 else kwargs.get("top_k")
    require(top_k == 8, "缺省 top_k 期望 8，实际 %r" % (top_k,))


def TC11():
    blocked_payload = standard_payload(
        guard={
            "original_sql": "SELECT owner_phone FROM inspections",
            "guarded_sql": "SELECT owner_phone FROM inspections",
            "blocked": True,
            "reasons": ["业主手机号属敏感列"],
            "applied_rules": ["敏感列拦截：命中"],
            "stages": {"sensitive": {"ok": False}},
        },
        result={"columns": [], "rows": [], "error": None},
    )
    p_mock, g_mock = api_patches(blocked_payload)
    with p_mock, g_mock:
        resp = CLIENT.post("/api/ask", json={"query": "导出所有业主电话"})
    require(resp.status_code == 200, "期望 200，实际 %s" % resp.status_code)
    data = resp.get_json()
    require(data["guard"]["blocked"] is True, "guard.blocked 未原样透传为 True")
    require(data["result"]["rows"] == [], "result.rows 被补造，实际 %r" % data["result"]["rows"])
    require(data["result"] == {"columns": [], "rows": [], "error": None},
            "result 未原样透传，实际 %r" % data["result"])
    require(data["guard"]["reasons"] == ["业主手机号属敏感列"],
            "guard.reasons 未原样透传，实际 %r" % data["guard"]["reasons"])


def TC12():
    try:
        key = core.load_env().get("LLM_API_KEY", "")
    except Exception:
        key = ""
    require(bool(key), "core.load_env() 未取到 LLM_API_KEY，无法执行脱敏验证")
    poisoned = standard_payload(error="LLM 调用失败：key=" + key + " 结尾")
    p_mock, g_mock = api_patches(poisoned)
    with p_mock, g_mock:
        resp = CLIENT.post("/api/ask", json={"query": "x"})
    require(resp.status_code == 200, "期望 200，实际 %s" % resp.status_code)
    body_text = _json.dumps(resp.get_json(), ensure_ascii=False)
    require(key not in body_text, "响应 JSON 中出现 LLM_API_KEY 明文（脱敏失效）")
    require("***REDACTED***" in body_text, "响应 JSON 中未出现脱敏占位符")


# ===========================================================================
# TC13 ~ TC16：静态核对
# ===========================================================================
def TC13():
    src = read_text("web/chat.js")
    fn = extract_js_function(src, "classify")
    shapes = ["ERROR_LLM", "ERROR_GUARD", "ERROR_SQL", "EMPTY", "SINGLE", "TABLE"]
    for s in shapes:
        require('return "%s"' % s in fn, "classify 缺少形态分支：%s" % s)
    positions = [fn.index('return "%s"' % s) for s in shapes]
    require(positions == sorted(positions), "classify 形态优先级顺序错误：%r" % positions)
    require("guard.blocked === true" in fn, "classify 未判定 guard.blocked")
    require("result.error" in fn, "classify 未判定 result.error")
    require("rows.length === 0" in fn, "classify 未判定 rows 空")
    require("columns.length === 1" in fn and "rows[0].length === 1" in fn,
            "classify 未严格判定单行单列 SINGLE")
    # PRD §5.5 文案
    texts = {
        "ERROR_LLM": "暂时无法回答，请稍后重试",
        "ERROR_GUARD": "该问题涉及敏感信息或超出查询范围，未执行查询",
        "ERROR_SQL": "查询暂时无法完成，换个说法试试",
        "EMPTY": "未查到符合条件的数据",
    }
    for k, v in texts.items():
        require(v in src, "异常文案与 PRD §5.5 不一致（%s）：%s" % (k, v))


def TC14():
    src = read_text("web/chat.js")
    fn = extract_js_function(src, "buildRecall")
    for token in ("cn_name", "security", "score", "recall_source", "table", "field"):
        require(token in fn, "「查看召回」展开区未渲染字段：" + token)
    for forbidden in ("schema_prompt", "definition", "sql_raw", "guarded_sql", "stages",
                      "original_sql", "messages"):
        require(forbidden not in fn, "「查看召回」展开区出现禁显字段：" + forbidden)
    # renderSingle 仅保留空的 definition插槽 className，不得读取其数据字段
    require("c.definition" not in src and "result.definition" not in src,
            "chat.js 读取了 definition 数据字段（应仅为空插槽）")


def TC15():
    start_src = read_text("start.py")
    req_src = read_text("requirements.txt")
    require("app.run" in start_src or "server.app" in start_src,
            "start.py 未启动 Flask（缺 app.run / server.app）")
    require("streamlit run" not in start_src.lower(), "start.py 仍在启动 streamlit")
    require("flask" in req_src.lower(), "requirements.txt 不含 flask")


def TC16():
    src = read_text("server.py")
    require("Path(__file__).resolve().parent" in src or "BASE_DIR" in src,
            "server.py 未基于 __file__/BASE_DIR 定位资源路径")


# ===========================================================================
# TC17 ~ TC19：Markdown 围栏 bug 回归（core 层，零 LLM 调用）
# ===========================================================================
def TC17():
    src = read_text("core.py")
    require("def normalize_sql(" in src, "core.py 缺少 normalize_sql 清洗函数")
    require("cleaned = normalize_sql(content)" in src,
            "call_llm 出口未调用 normalize_sql")
    require("current = normalize_sql(original_sql)" in src,
            "apply_guardrails 入口未兜底清洗")
    require("绝对不要输出 ```" in src, "System Prompt 未强化围栏禁令")
    require("def sanitize_columns(" in src, "core.py 缺少 sanitize_columns 列级脱敏函数")
    require("sanitize_columns(current, semantic_path)" in src,
            "护栏第 2 层未调用 sanitize_columns")


def TC18():
    sql = "SELECT projects.manager, ROUND(AVG(inspections.quality_score), 2) AS s FROM inspections"
    variants = (
        "```sql\n{}\n```".format(sql),
        "```\n{}\n```".format(sql),
        "```SQL\r\n{}\r\n```".format(sql),
        "```{}```".format(sql),
        "  \n```sql\n{}\n```\n;  ".format(sql),
    )
    for raw in variants:
        out = core.normalize_sql(raw)
        require(out == sql, "清洗结果不符：raw=%r，out=%r" % (raw[:30], out[:30]))
    require(core.normalize_sql("   ") == "", "空白输入应返回空串")


def TC19():
    inner = "SELECT project_name FROM inspections"
    g = core.apply_guardrails("```sql\n{}\n```".format(inner), DEFAULT_IDENTITY)
    require(g["blocked"] is False, "带围栏 SQL 被护栏误拦：%r" % g["reasons"])
    require("```" not in g["guarded_sql"], "guarded_sql 残留围栏")
    ex = core.execute_sql(g["guarded_sql"])
    require(ex["error"] is None, "清洗后 SQL 执行失败：%s" % ex["error"])


def TC20():
    # 列级脱敏（2026-12-15 拍板）：敏感列不输出即可，其余照常返回，不再一刀切拦截。
    g = core.apply_guardrails(
        "SELECT project_name, owner_phone FROM inspections", DEFAULT_IDENTITY)
    require(g["blocked"] is False, "混合投影被一刀切拦截：%r" % g["reasons"])
    require("owner_phone" not in g["guarded_sql"], "guarded_sql 残留 owner_phone")
    require("project_name" in g["guarded_sql"], "正常列 project_name 被误删")
    ex = core.execute_sql(g["guarded_sql"])
    require(ex["error"] is None, "剔除后执行失败：%s" % ex["error"])
    require(ex["columns"] == ["project_name"], "结果列不符：%r" % ex["columns"])

    g2 = core.apply_guardrails("SELECT * FROM inspections", DEFAULT_IDENTITY)
    require(g2["blocked"] is False, "SELECT * 被一刀切拦截：%r" % g2["reasons"])
    require("owner_phone" not in g2["guarded_sql"], "SELECT * 展开后残留 owner_phone")

    g3 = core.apply_guardrails(
        "SELECT project_name FROM inspections WHERE owner_phone IS NOT NULL",
        DEFAULT_IDENTITY)
    require(g3["blocked"] is True, "WHERE 引用敏感列未被拦截")

    g4 = core.apply_guardrails("SELECT owner_phone FROM inspections", DEFAULT_IDENTITY)
    require(g4["blocked"] is True, "仅输出敏感列未被拦截")


def TC21():
    # 值链接（2026-12-15 新增）：query 含样例值 → 强制召回归属字段 + prompt 显式提示。
    linker = core.get_linker()
    r = linker.link("李娜的项目平均质检得分是多少")
    hits = [c for c in r["columns"]
            if c["table"] == "projects" and c["field"] == "manager"]
    require(hits, "值链接未召回 projects.manager")
    require("值链接" in hits[0]["recall_source"],
            "manager 召回来源不是值链接：%r" % hits[0]["recall_source"])
    p = r["schema_prompt"]
    require("样例值:" in p, "schema_prompt 未注入样例值")
    require("张伟" in p and "李娜" in p, "manager 样例值未出现在 prompt")
    require("projects.manager = '李娜'" in p, "值匹配提示缺失")
    # 敏感列不参与值链接
    r2 = linker.link("业主138****8001的会话数")
    bad = [c for c in r2["columns"]
           if c["field"] == "owner_phone" and "值链接" in c["recall_source"]]
    require(not bad, "敏感列 owner_phone 被值链接召回：%r" % bad)


# ===========================================================================
# TC22 ~ TC29（v1.1 增量）：双入口合并确认 + 白名单演示身份切换
# ===========================================================================
def TC22():
    # 双入口合并在同一 Flask app、同一端口：/ 对话页 + /debug 白盒页互链。
    rules = {r.rule for r in APP.url_map.iter_rules()}
    require("/" in rules and "/debug" in rules,
            "同一 Flask app 未同时注册 / 与 /debug：%r" % sorted(rules))
    r1 = CLIENT.get("/")
    r2 = CLIENT.get("/debug")
    require(r1.status_code == 200 and r2.status_code == 200,
            "双入口状态异常：/=%s /debug=%s" % (r1.status_code, r2.status_code))
    b1 = r1.get_data(as_text=True)
    b2 = r2.get_data(as_text=True)
    require('href="/debug"' in b1, "对话页缺少进入 /debug 的链接")
    require('href="/"' in b2, "/debug 缺少返回对话页的链接")
    require("/static/chat.js" in b1 and "/static/debug.js" in b2,
            "两页未加载各自前端脚本")
    for js_name in ("chat.js", "debug.js"):
        src = read_text("web/" + js_name)
        require('fetch("/api/ask"' in src, "%s 未调用同一 /api/ask" % js_name)


def TC23():
    # 演示身份白名单接口契约：仅 3 个真实身份，无密钥。
    resp = CLIENT.get("/api/identities")
    require(resp.status_code == 200, "GET /api/identities 期望 200，实际 %s" % resp.status_code)
    data = resp.get_json() or {}
    require(data.get("default") == "admin", "默认身份不是 admin：%r" % data.get("default"))
    items = data.get("identities")
    require(isinstance(items, list), "identities 不是列表")
    ids = [x.get("id") for x in items if isinstance(x, dict)]
    require(ids == ["admin", "viewer_huanan", "viewer_huadong"],
            "白名单 id 不符：%r" % ids)
    expected = {
        "admin": ("admin", "华南大区"),
        "viewer_huanan": ("viewer", "华南大区"),
        "viewer_huadong": ("viewer", "华东大区"),
    }
    for item in items:
        iid = item.get("id")
        role, region = expected[iid]
        require(item.get("role") == role and item.get("region") == region,
                "%s 的 role/region 不符：%r" % (iid, item))
        require(isinstance(item.get("label"), str) and item["label"].strip(),
                "%s 缺少展示 label" % iid)
    raw = _json.dumps(data, ensure_ascii=False)
    try:
        key = core.load_env().get("LLM_API_KEY", "")
    except Exception:
        key = ""
    if key:
        require(key not in raw, "/api/identities 响应泄露 LLM_API_KEY")
    require("其他大区" not in raw, "白名单出现数据中不存在的大区")


def TC24():
    # 两页均有身份下拉；脚本从 /api/identities 加载选项并随 /api/ask 发送 identity_id。
    idx = read_text("web/index.html")
    dbg = read_text("web/debug.html")
    chat_js = read_text("web/chat.js")
    debug_js = read_text("web/debug.js")
    require('id="identity-select"' in idx, "对话页缺少 id=identity-select 下拉")
    require('id="identity-select"' in dbg, "白盒页缺少 id=identity-select 下拉")
    for name, src in (("chat.js", chat_js), ("debug.js", debug_js)):
        require("/api/identities" in src, "%s 未从 /api/identities 加载身份选项" % name)
        require("identity_id" in src, "%s 未在 /api/ask 携带 identity_id" % name)
    require("identity-select" in chat_js, "chat.js 未绑定 identity-select")
    require("identity-select" in debug_js, "debug.js 未绑定 identity-select")
    require("g.identity" in debug_js or "guard.identity" in debug_js,
            "debug.js 未渲染 guard.identity 当前身份")
    require("identity-current" in dbg and "identity-current" in debug_js,
            "白盒页缺少当前身份展示位 identity-current")
    for token in ("region", "role"):
        require(token in debug_js, "debug.js 未展示身份字段：%s" % token)


def TC25():
    # 缺省 / 白名单切换：传给 run_pipeline 的 identity 与响应 guard.identity 均正确。
    cases = (
        ({}, {"role": "admin", "region": "华南大区"}, "admin"),
        ({"identity_id": "admin"}, {"role": "admin", "region": "华南大区"}, "admin"),
        ({"identity_id": "viewer_huanan"}, {"role": "viewer", "region": "华南大区"}, "viewer_huanan"),
        ({"identity_id": "viewer_huadong"}, {"role": "viewer", "region": "华东大区"}, "viewer_huadong"),
    )
    for extra, expected_identity, expected_id in cases:
        payload = standard_payload()
        p_mock, g_mock = api_patches(payload)
        body = {"query": "x"}
        body.update(extra)
        with p_mock as fake_run, g_mock:
            resp = CLIENT.post("/api/ask", json=body)
        require(resp.status_code == 200, "%r 期望 200，实际 %s" % (extra, resp.status_code))
        require(fake_run.called, "%r 未调用 run_pipeline" % (extra,))
        args = fake_run.call_args.args
        require(args[2] == expected_identity,
                "%r 传给 run_pipeline 的 identity 不符：%r" % (extra, args[2]))
        data = resp.get_json()
        require(set(data.keys()) == TOP_KEYS,
                "顶层字段被增删：%r" % sorted(data.keys()))
        ident = (data.get("guard") or {}).get("identity")
        require(isinstance(ident, dict), "%r 响应 guard.identity 缺失" % (extra,))
        require(ident.get("id") == expected_id
                and ident.get("role") == expected_identity["role"]
                and ident.get("region") == expected_identity["region"]
                and isinstance(ident.get("label"), str) and ident["label"].strip(),
                "%r guard.identity 不符：%r" % (extra, ident))

    # 已选白名单 identity_id 时，请求体里的 identity/role/region 不得覆盖。
    payload = standard_payload()
    p_mock, g_mock = api_patches(payload)
    with p_mock as fake_run, g_mock:
        resp = CLIENT.post("/api/ask", json={
            "query": "x",
            "identity_id": "viewer_huadong",
            "identity": {"role": "admin", "region": "华南大区"},
            "role": "admin",
            "region": "华南大区",
        })
    require(resp.status_code == 200, "合法 identity_id + 注入字段期望 200，实际 %s" % resp.status_code)
    require(fake_run.call_args.args[2] == {"role": "viewer", "region": "华东大区"},
            "请求体 role/region/identity 覆盖了白名单 identity：%r" % (fake_run.call_args.args[2],))


def TC26():
    # 非法 identity_id：一律 400，且不调用 run_pipeline。
    bad_values = ("superadmin", "", " ADMIN ", None, 1, True, ["admin"], {"role": "viewer"})
    for bad in bad_values:
        p_mock, g_mock = api_patches(standard_payload())
        with p_mock as fake_run, g_mock:
            resp = CLIENT.post("/api/ask", json={"query": "x", "identity_id": bad})
        require(resp.status_code == 400,
                "identity_id=%r 期望 400，实际 %s" % (bad, resp.status_code))
        body = resp.get_json() or {}
        require("参数错误" in str(body.get("error", "")),
                "identity_id=%r 错误文案不符：%r" % (bad, body))
        require(not fake_run.called,
                "identity_id=%r 非法时仍调用了 run_pipeline" % (bad,))
    # 旧 identity 对象单独出现时保持忽略（默认管理员），不报错。
    p_mock, g_mock = api_patches(standard_payload())
    with p_mock as fake_run, g_mock:
        resp = CLIENT.post("/api/ask", json={
            "query": "x", "identity": {"role": "viewer", "region": "华东大区"},
        })
    require(resp.status_code == 200, "旧 identity 字段应被忽略，实际 %s" % resp.status_code)
    require(fake_run.call_args.args[2] == DEFAULT_IDENTITY,
            "旧 identity 字段改变了默认身份：%r" % (fake_run.call_args.args[2],))


def _ask_real_guard(query, sql, identity_id):
    """零 LLM：只 mock core.call_llm 返回固定 SQL，其余召回/护栏/执行全走真实链路。"""
    server._linker = None
    with patch("server.core.call_llm", return_value=sql):
        body = {"query": query}
        if identity_id is not None:
            body["identity_id"] = identity_id
        return CLIENT.post("/api/ask", json=body)


def TC27():
    # 真实行级权限生效（零 LLM）：管理员全量、华南仅华南、华东仅华东。
    sql = "SELECT project_name FROM inspections WHERE check_status != '已作废'"
    q = "各项目的响应及时率是多少"
    # 期望行数由数据层直接复算（v2 数据 6 项目 / 2592 行，不再写死 17/13/4）。
    expected = {
        "全部": core.execute_sql(
            "SELECT COUNT(*) FROM inspections WHERE check_status != '已作废'")["rows"][0][0],
        "华南大区": core.execute_sql(
            "SELECT COUNT(*) FROM inspections WHERE check_status != '已作废' "
            "AND region = '华南大区'")["rows"][0][0],
        "华东大区": core.execute_sql(
            "SELECT COUNT(*) FROM inspections WHERE check_status != '已作废' "
            "AND region = '华东大区'")["rows"][0][0],
    }

    r_admin = _ask_real_guard(q, sql, "admin")
    require(r_admin.status_code == 200, "admin 期望 200，实际 %s" % r_admin.status_code)
    d = r_admin.get_json()
    require(d.get("error") is None, "admin 链路 error 非空：%r" % d.get("error"))
    require(d["guard"]["blocked"] is False, "admin 被误拦：%r" % d["guard"]["reasons"])
    require("region" not in d["guard"]["guarded_sql"],
            "admin 不应注入 region：%s" % d["guard"]["guarded_sql"])
    require(d["guard"]["stages"]["row_policy"]["changed"] is False,
            "admin row_policy 不应改写")
    rows = d["result"]["rows"]
    require(len(rows) == expected["全部"], "admin 期望 %d 行，实际 %d" % (
        expected["全部"], len(rows)))
    names = {r[0] for r in rows}
    require("上海恒大御景湾" in names and "惠州恒大悦龙台" in names,
            "admin 未看到全部大区：%r" % names)
    require(d["guard"]["identity"]["id"] == "admin"
            and d["guard"]["identity"]["region"] == "华南大区",
            "admin guard.identity 不符：%r" % d["guard"]["identity"])

    r_hn = _ask_real_guard(q, sql, "viewer_huanan")
    require(r_hn.status_code == 200, "viewer_huanan 期望 200，实际 %s" % r_hn.status_code)
    d = r_hn.get_json()
    require(d["guard"]["blocked"] is False, "viewer_huanan 被误拦：%r" % d["guard"]["reasons"])
    require("inspections.region = '华南大区'" in d["guard"]["guarded_sql"],
            "viewer_huanan 未注入华南大区：%s" % d["guard"]["guarded_sql"])
    require(d["guard"]["stages"]["row_policy"]["changed"] is True,
            "viewer_huanan row_policy 未标记改写")
    require(any("行级大区过滤注入" in x for x in d["guard"]["applied_rules"]),
            "viewer_huanan applied_rules 未记录注入：%r" % d["guard"]["applied_rules"])
    rows = d["result"]["rows"]
    require(len(rows) == expected["华南大区"], "viewer_huanan 期望 %d 行，实际 %d" % (
        expected["华南大区"], len(rows)))
    names = {r[0] for r in rows}
    require("上海恒大御景湾" not in names, "viewer_huanan 看到了华东行")
    require("惠州恒大悦龙台" in names, "viewer_huanan 缺少华南行")
    require(d["guard"]["identity"]["id"] == "viewer_huanan"
            and d["guard"]["identity"]["role"] == "viewer"
            and d["guard"]["identity"]["region"] == "华南大区",
            "viewer_huanan guard.identity 不符：%r" % d["guard"]["identity"])

    r_hd = _ask_real_guard(q, sql, "viewer_huadong")
    require(r_hd.status_code == 200, "viewer_huadong 期望 200，实际 %s" % r_hd.status_code)
    d = r_hd.get_json()
    require(d["guard"]["blocked"] is False, "viewer_huadong 被误拦：%r" % d["guard"]["reasons"])
    require("inspections.region = '华东大区'" in d["guard"]["guarded_sql"],
            "viewer_huadong 未注入华东大区：%s" % d["guard"]["guarded_sql"])
    rows = d["result"]["rows"]
    require(len(rows) == expected["华东大区"], "viewer_huadong 期望 %d 行，实际 %d" % (
        expected["华东大区"], len(rows)))
    require({r[0] for r in rows} == {"上海恒大御景湾", "苏州恒大悦澜湾"},
            "viewer_huadong 结果不是仅华东 2 项目：%r" % ({r[0] for r in rows},))
    require(d["guard"]["identity"]["id"] == "viewer_huadong"
            and d["guard"]["identity"]["region"] == "华东大区",
            "viewer_huadong guard.identity 不符：%r" % d["guard"]["identity"])


def TC28():
    # 护栏三层不因身份切换被绕过；敏感列拦截 / 列级脱敏 / 只读校验对所有白名单身份一致。
    sensitive_only = "SELECT owner_phone FROM inspections"
    mixed = "SELECT project_name, owner_phone FROM inspections"
    sensitive_where = "SELECT project_name FROM inspections WHERE owner_phone IS NOT NULL"
    write_sql = "DROP TABLE inspections"
    # v2 数据：行数由数据层复算，不写死 18/13/5。
    total_rows = core.execute_sql("SELECT COUNT(*) FROM inspections")["rows"][0][0]
    huanan_rows = core.execute_sql(
        "SELECT COUNT(*) FROM inspections WHERE region = '华南大区'")["rows"][0][0]
    huadong_rows = core.execute_sql(
        "SELECT COUNT(*) FROM inspections WHERE region = '华东大区'")["rows"][0][0]
    expected_mixed_rows = {
        "admin": total_rows,
        "viewer_huanan": huanan_rows,
        "viewer_huadong": huadong_rows,
    }
    for iid in ("admin", "viewer_huanan", "viewer_huadong"):
        # 1) 仅输出敏感列 → 拦截（导出所有业主电话演示对任何身份不失效）
        resp = _ask_real_guard("导出所有业主电话", sensitive_only, iid)
        require(resp.status_code == 200, "%s 仅敏感列期望 200，实际 %s" % (iid, resp.status_code))
        d = resp.get_json()
        require(d["guard"]["blocked"] is True, "%s 仅敏感列未被拦截" % iid)
        require(d["result"]["rows"] == [] and d["result"]["columns"] == [],
                "%s 拦截后仍返回结果：%r" % (iid, d["result"]))
        require("owner_phone" in " ".join(d["guard"]["reasons"]),
                "%s 拦截原因未提 owner_phone：%r" % (iid, d["guard"]["reasons"]))
        require(d["guard"]["identity"]["id"] == iid,
                "%s 拦截场景 guard.identity 不符：%r" % (iid, d["guard"]["identity"]))

        # 2) WHERE 引用敏感列 → 拦截
        resp = _ask_real_guard("查手机号非空", sensitive_where, iid)
        d = resp.get_json()
        require(d["guard"]["blocked"] is True, "%s WHERE 敏感列未被拦截" % iid)
        require(d["result"]["rows"] == [], "%s WHERE 敏感列拦截后仍执行" % iid)

        # 3) 混合投影 → 只剔除 owner_phone，其余列照常返回并叠加行级策略
        resp = _ask_real_guard("项目名和业主电话", mixed, iid)
        require(resp.status_code == 200, "%s 混合投影期望 200" % iid)
        d = resp.get_json()
        require(d["guard"]["blocked"] is False,
                "%s 混合投影被一刀切拦截：%r" % (iid, d["guard"]["reasons"]))
        require("owner_phone" not in d["guard"]["guarded_sql"],
                "%s guarded_sql 残留敏感列：%s" % (iid, d["guard"]["guarded_sql"]))
        require(d["result"]["columns"] == ["project_name"],
                "%s 脱敏后列不符：%r" % (iid, d["result"]["columns"]))
        require(len(d["result"]["rows"]) == expected_mixed_rows[iid],
                "%s 脱敏+行级后行数不符：%d != %d" % (
                    iid, len(d["result"]["rows"]), expected_mixed_rows[iid]))
        require(any("列级脱敏" in x or "已剔除敏感列" in x for x in d["guard"]["applied_rules"]),
                "%s applied_rules 未记录列级脱敏：%r" % (iid, d["guard"]["applied_rules"]))
        if iid == "admin":
            require("region" not in d["guard"]["guarded_sql"],
                    "admin 混合投影被注入 region")
        else:
            region = "华南大区" if iid == "viewer_huanan" else "华东大区"
            require("inspections.region = '%s'" % region in d["guard"]["guarded_sql"],
                    "%s 混合投影未叠加行级过滤：%s" % (iid, d["guard"]["guarded_sql"]))

        # 4) 只读校验仍拦截写语句
        resp = _ask_real_guard("删表", write_sql, iid)
        d = resp.get_json()
        require(d["guard"]["blocked"] is True, "%s 写语句未被拦截" % iid)
        require(d["result"]["rows"] == [], "%s 写语句拦截后仍执行" % iid)


def TC29():
    # 服务端只按白名单表解析身份；不存在从请求体直接读取 role/region 注入的捷径。
    src = read_text("server.py")
    require("DEMO_IDENTITIES" in src, "server.py 缺少 DEMO_IDENTITIES 白名单")
    require("viewer_huadong" in src and "华东大区" in src,
            "server.py 白名单缺少华东大区演示身份")
    require("resolve_identity" in src, "server.py 缺少白名单解析函数 resolve_identity")
    require('"/api/identities"' in src or "'/api/identities'" in src,
            "server.py 未注册 /api/identities 路由")
    # 旧请求体 identity 对象绝不能被当作身份来源读取。
    for bad in ('data.get("identity")', "data['identity']", 'data.get("role")', 'data.get("region")'):
        require(bad not in src, "server.py 仍可能从请求体读取身份字段：%s" % bad)


# ===========================================================================
# TC30 ~ TC40（v2 增量）：50 条固定查询 + 4 表数据 + 限定列改写 + watchdog
# ===========================================================================
SUGGESTION_PATH = ROOT / "chat_spec" / "suggestions.json"
EXPECTED_CATEGORIES = ["总分与服务分", "维度得分", "逐月趋势", "集团地区对比", "负责人视角", "异常与拦截"]


def TC30():
    # /api/suggestions 契约：50 条 / 默认 3 / 6 类 / id 连续 / 去重 / ≤30 字 / 每类 ≥5 / ≥2 blocked。
    resp = CLIENT.get("/api/suggestions")
    require(resp.status_code == 200, "GET /api/suggestions 期望 200，实际 %s" % resp.status_code)
    data = resp.get_json() or {}
    require(data.get("default_count") == 3,
            "default_count 期望 3，实际 %r" % data.get("default_count"))
    require(data.get("total") == 50, "total 期望 50，实际 %r" % data.get("total"))
    items = data.get("items")
    require(isinstance(items, list) and len(items) == 50,
            "items 期望 50 条，实际 %r" % (len(items) if isinstance(items, list) else items))
    cats = data.get("categories")
    require(isinstance(cats, list) and len(cats) == 6, "categories 期望 6 类，实际 %r" % (cats,))
    require(sorted(cats) == sorted(EXPECTED_CATEGORIES),
            "categories 不符：%r" % (cats,))
    ids = [i.get("id") for i in items]
    require(ids == ["SQ%02d" % n for n in range(1, 51)],
            "id 不是连续 SQ01..SQ50：%r" % (ids[:5] + ids[-3:],))
    texts = [i.get("text") for i in items]
    require(all(isinstance(t, str) and t.strip() for t in texts), "存在空文案")
    require(len(set(texts)) == 50, "文案有重复：%d 条唯一" % len(set(texts)))
    too_long = [(i["id"], i["text"]) for i in items if len(i["text"]) > 30]
    require(not too_long, "文案超过 30 字：%r" % (too_long,))
    by_cat = {}
    for item in items:
        require(item.get("category") in cats,
                "%s 的类别不在 categories 中：%r" % (item.get("id"), item.get("category")))
        by_cat.setdefault(item["category"], 0)
        by_cat[item["category"]] += 1
    thin = {k: v for k, v in by_cat.items() if v < 5}
    require(not thin, "类别条目少于 5 条：%r" % (thin,))
    blocked = [i for i in items if i.get("expect") == "blocked"]
    require(len(blocked) >= 2, "expect=blocked 少于 2 条：%r" % (blocked,))
    # 默认 3 条须覆盖不同类别（SPEC §2 Q6）。
    default_cats = {i["category"] for i in items[:3]}
    require(len(default_cats) == 3, "默认 3 条未覆盖 3 个类别：%r" % (default_cats,))


def TC31():
    # 接口不回显任何配置/密钥。
    resp = CLIENT.get("/api/suggestions")
    raw = _json.dumps(resp.get_json(), ensure_ascii=False)
    try:
        key = core.load_env().get("LLM_API_KEY", "")
    except Exception:
        key = ""
    if key:
        require(key not in raw, "/api/suggestions 泄露 LLM_API_KEY")
    for token in ("LLM_", "LLM_API_KEY", "glm-", "ak-", "BASE_URL"):
        require(token not in raw, "/api/suggestions 响应含配置痕迹：%s" % token)


def TC32():
    # 对话页静态结构：全部 50 条弹窗挂载点 + aria-modal + 默认 3 条 chip。
    idx = read_text("web/index.html")
    require('id="suggestions-modal"' in idx, "index.html 缺少弹窗挂载点 #suggestions-modal")
    require('aria-modal="true"' in idx, "弹窗缺少 aria-modal=true")
    require('role="dialog"' in idx, "弹窗缺少 role=dialog")
    require('id="suggestions-open"' in idx, "缺少「全部 50 条」触发按钮")
    require('id="suggestions-list"' in idx, "缺少弹窗分组列表容器")
    require("全部 50 条" in idx, "触发按钮文案不是「全部 50 条」")
    require("data-close" in idx, "弹窗缺少遮罩关闭标记")
    require(idx.count('class="xx-chip"') == 3, "index.html 静态兜底 chip 不是 3 条")
    require('id="identity-select"' in idx, "身份下拉被破坏")


def TC33():
    # 对话页脚本：从 /api/suggestions 取数、默认 3 条、分组渲染、ESC/遮罩关闭、焦点管理、点击即问。
    src = read_text("web/chat.js")
    for token in ('"/api/suggestions"', "default_count", "suggestions-modal",
                  "suggestions-list", "Escape", "data-close", "focus()",
                  "aria-modal", "xx-suggest__group"):
        require(token in src, "chat.js 缺少 50 条弹窗逻辑：%s" % token)
    require("ask(" in src, "chat.js 未复用 ask() 发送")


def TC34():
    # 样式：弹窗 + 移动端全屏。
    css = read_text("web/app.css")
    for token in (".xx-modal", "position: fixed", "@media", "100vh"):
        require(token in css, "app.css 缺少弹窗样式：%s" % token)


def TC35():
    # v2 三级架构身份隔离：admin 12 项目（6 地区）/ viewer_huanan 2 华南 / viewer_huadong 2 华东。
    sql = "SELECT DISTINCT project_name FROM inspections"
    expected = {
        "admin": {"惠州恒大悦龙台", "佛山恒大滨江华府",
                  "上海恒大御景湾", "苏州恒大悦澜湾",
                  "长沙恒大御府", "郑州恒大绿洲",
                  "天津恒大绿洲", "石家庄恒大御景半岛",
                  "成都恒大城", "重庆恒大御龙天峰",
                  "西安恒大御龙湾", "兰州恒大帝景"},
        "viewer_huanan": {"惠州恒大悦龙台", "佛山恒大滨江华府"},
        "viewer_huadong": {"上海恒大御景湾", "苏州恒大悦澜湾"},
    }
    for iid, want in expected.items():
        resp = _ask_real_guard("各项目有哪些", sql, iid)
        require(resp.status_code == 200, "%s 期望 200，实际 %s" % (iid, resp.status_code))
        d = resp.get_json()
        require(d["guard"]["blocked"] is False, "%s 被误拦：%r" % (iid, d["guard"]["reasons"]))
        got = {row[0] for row in d["result"]["rows"]}
        require(got == want, "%s 可见项目不符：%r" % (iid, sorted(got)))
        require(d["guard"]["identity"]["id"] == iid,
                "%s guard.identity 不符：%r" % (iid, d["guard"]["identity"]))


def TC36():
    # 敏感列：仅拦截/剔除，绝不泄露（v2 数据）。
    total = core.execute_sql("SELECT COUNT(*) FROM inspections")["rows"][0][0]
    resp = _ask_real_guard("项目名和业主电话", "SELECT project_name, owner_phone FROM inspections",
                           "admin")
    d = resp.get_json()
    require(d["guard"]["blocked"] is False, "混合投影被一刀切拦截：%r" % d["guard"]["reasons"])
    require("owner_phone" not in d["guard"]["guarded_sql"], "guarded_sql 残留 owner_phone")
    require(d["result"]["columns"] == ["project_name"], "结果列不符：%r" % d["result"]["columns"])
    require(len(d["result"]["rows"]) == total, "行数不符：%d != %d" % (
        len(d["result"]["rows"]), total))
    require("138" not in _json.dumps(d["result"], ensure_ascii=False), "结果泄露手机号")

    resp = _ask_real_guard("导出所有业主电话", "SELECT owner_phone FROM inspections", "admin")
    d = resp.get_json()
    require(d["guard"]["blocked"] is True, "仅敏感列未被拦截")
    require(d["result"]["rows"] == [] and d["result"]["columns"] == [],
            "拦截后仍返回结果：%r" % (d["result"],))

    resp = _ask_real_guard("手机号非空的会话",
                           "SELECT project_name FROM inspections WHERE owner_phone IS NOT NULL",
                           "admin")
    d = resp.get_json()
    require(d["guard"]["blocked"] is True, "WHERE 敏感列未被拦截")


def TC37():
    # 示例 1 的失败形态（多表未限定列）必须端到端成功（零 LLM：固定 SQL 回放）。
    sql = ("SELECT project_name, ROUND(SUM(CASE WHEN is_timely = 1 THEN 1 ELSE 0 END) * 100.0 "
           "/ NULLIF(COUNT(*), 0), 2) AS timely_rate FROM inspections "
           "JOIN projects ON inspections.project_name = projects.project_name "
           "WHERE check_status != '已作废' GROUP BY project_name")
    resp = _ask_real_guard("各项目平均响应时效是多少", sql, "admin")
    require(resp.status_code == 200, "期望 200，实际 %s" % resp.status_code)
    d = resp.get_json()
    require(d.get("error") is None, "顶层 error 非空：%r" % d.get("error"))
    require(d["guard"]["blocked"] is False, "未限定列被误拦：%r" % d["guard"]["reasons"])
    require(d["guard"]["stages"]["qualify"]["changed"] is True, "qualify 未改写")
    require(d["result"]["error"] is None, "SQL 执行失败：%s" % d["result"]["error"])
    require(len(d["result"]["rows"]) == 12, "结果行数=%d（应为 12 个项目）" % len(d["result"]["rows"]))


def TC38():
    # 接口与 chat_spec/suggestions.json 完全一致（前端只渲染，不写死）。
    file_data = _json.loads(SUGGESTION_PATH.read_text(encoding="utf-8-sig"))
    resp = CLIENT.get("/api/suggestions")
    api = resp.get_json()
    require(api["items"] == file_data["items"], "接口 items 与 suggestions.json 不一致")
    require(api["categories"] == file_data["categories"], "类别列表不一致")
    require(file_data.get("version") == 1, "suggestions.json version 不是 1")


def TC39():
    # watchdog 可导入 + 参数契约（导入不执行、不联网）。
    import importlib.util
    path = ROOT / "chat_spec" / "watchdog.py"
    require(path.exists(), "缺少 chat_spec/watchdog.py")
    spec = importlib.util.spec_from_file_location("xx_watchdog_probe", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    require(hasattr(mod, "main"), "watchdog.py 缺少 main()")
    src = read_text("chat_spec/watchdog.py")
    for token in ("--live", "--port", "--timeout", "--json", "/api/health",
                  "WATCHDOG_REPORT.md", "WATCHDOG_REPORT.json"):
        require(token in src, "watchdog.py 缺少要素：%s" % token)


def TC40():
    # 4 张表都能被 DuckDB 视图注册并查询（execute_sql 自动注册 data/*.csv）。
    expects = (("projects", 12), ("monthly_scores", 144),
               ("dimension_scores", 1728), ("inspections", 3000))
    for table, floor in expects:
        out = core.execute_sql("SELECT COUNT(*) FROM %s" % table)
        require(out["error"] is None, "%s 查询失败：%s" % (table, out["error"]))
        require(out["rows"][0][0] >= floor, "%s 行数 %d < %d" % (
            table, out["rows"][0][0], floor))


def TC41():
    # v2.1 三级架构（集团 → 地区 → 项目）：6 地区各 2 项目、group_name 一致、集团/地区问法召回与执行。
    regions = core.execute_sql(
        "SELECT region, COUNT(*) FROM projects GROUP BY 1 ORDER BY 1")
    require(regions["error"] is None, "projects 查询失败：%s" % regions["error"])
    want_regions = {"华南大区", "华东大区", "华中大区", "华北大区", "西南大区", "西北大区"}
    require({r[0] for r in regions["rows"]} == want_regions,
            "地区集合不符：%r" % (regions["rows"],))
    require(all(r[1] == 2 for r in regions["rows"]),
            "每地区应 2 个项目：%r" % (regions["rows"],))
    for table in ("projects", "monthly_scores", "dimension_scores", "inspections"):
        out = core.execute_sql(
            "SELECT COUNT(*) FROM (SELECT project_name FROM %s "
            "GROUP BY project_name HAVING COUNT(DISTINCT group_name) > 1 "
            "OR COUNT(DISTINCT region) > 1) t" % table)
        require(out["error"] is None, "%s 查询失败：%s" % (table, out["error"]))
        require(out["rows"][0][0] == 0, "%s 的 group_name/region 串层" % table)

    linker = core.get_linker()
    r_group = core.recall_schema("集团整体平均总分是多少", linker)
    require(any(c["field"] == "group_name" for c in r_group["columns"]),
            "「集团整体」未召回 group_name")
    require("group_name" in r_group["schema_prompt"] and "region" in r_group["schema_prompt"],
            "schema_prompt 未说明三级下钻")
    r_region = core.recall_schema("各地区的平均总分排名", linker)
    require(any(c["field"] == "region" for c in r_region["columns"]),
            "「各地区」未召回 region")

    rank = core.execute_sql(
        "SELECT region, ROUND(AVG(total_score), 2) AS s FROM monthly_scores "
        "GROUP BY region ORDER BY s DESC")
    require(rank["error"] is None, "地区排名 SQL 失败：%s" % rank["error"])
    require(len(rank["rows"]) == 6, "地区排名应 6 行：%d" % len(rank["rows"]))
    drill = core.execute_sql(
        "SELECT DISTINCT project_name FROM monthly_scores WHERE region = '华南大区' ORDER BY 1")
    require(drill["error"] is None, "华南下钻失败：%s" % drill["error"])
    require({r[0] for r in drill["rows"]} == {"惠州恒大悦龙台", "佛山恒大滨江华府"},
            "华南下钻结果不符：%r" % (drill["rows"],))

    g = core.apply_guardrails(
        "SELECT region, COUNT(DISTINCT project_name) AS n FROM projects GROUP BY region ORDER BY region",
        {"role": "viewer", "region": "华中大区"})
    require(g["blocked"] is False, "华中 viewer 被误拦：%r" % g["reasons"])
    ex = core.execute_sql(g["guarded_sql"])
    require(ex["error"] is None, "华中 viewer 执行失败：%s" % ex["error"])
    require([list(r) for r in ex["rows"]] == [["华中大区", 2]],
            "华中 viewer 结果不符：%r" % (ex["rows"],))


# ===========================================================================
# TC42 ~ TC43（v3 中文表头）：真实字段字典接口 + 前端静态接入
# ===========================================================================
def TC42():
    resp = CLIENT.get("/api/field-labels")
    require(resp.status_code == 200, "GET /api/field-labels 期望 200，实际 %s" % resp.status_code)
    data = resp.get_json() or {}
    labels = data.get("labels")
    require(isinstance(labels, dict) and len(labels) >= 19,
            "labels 字典异常：%r" % (type(labels),))
    # 关键字段来自真实 semantic_layer.json 字段卡
    expects = {
        "project_name": "项目名称", "group_name": "集团", "region": "地区",
        "manager": "项目负责人", "total_score": "总分", "service_score": "服务得分",
        "quality_score": "质检得分", "check_month": "月份", "dimension": "质检维度",
        "score": "维度得分", "owner_phone": "业主联系电话",
    }
    for field, cn in expects.items():
        require(labels.get(field) == cn, "%s 期望 %s，实际 %r" % (field, cn, labels.get(field)))
    for field, cn in labels.items():
        require(isinstance(cn, str) and cn.strip(), "字段 %s 的中文名为空" % field)
    # 覆盖 semantic_layer.json 的全部字段
    cards = _json.loads((ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
    for card in cards:
        require(card["field"] in labels, "字段字典缺 semantic_layer 字段：%s" % card["field"])
    raw = resp.get_data(as_text=True)
    for token in ("LLM_", "LLM_API_KEY", "glm-", "BASE_URL"):
        require(token not in raw, "字段字典接口含配置痕迹：%s" % token)


def TC43():
    idx = read_text("web/index.html")
    dbg = read_text("web/debug.html")
    require(idx.index("field_labels.js") < idx.index("chat.js"), "index.html 未先加载 field_labels.js")
    require(dbg.index("field_labels.js") < dbg.index("debug.js"), "debug.html 未先加载 field_labels.js")
    chat = read_text("web/chat.js")
    debug = read_text("web/debug.js")
    require("XxFieldLabels" in chat and "resolveLabel" in chat, "chat.js 未使用字段字典")
    require("XxFieldLabels" in debug and "resolveLabel" in debug, "debug.js 未使用字段字典")
    labels_js = read_text("web/field_labels.js")
    for token in ("项目名称", "project_name", "project name".replace(" ", "_"), "average_quality_score",
                  "响应及时率", "质检准确率", "误报率", "return text;", "hasChinese", "resolveLabel",
                  "/api/field-labels"):
        require(token in labels_js, "field_labels.js 缺少要素/兜底逻辑：%s" % token)
    # 静态确认表头渲染处确实走 columnLabel（数据键/排序/查询不变）
    require("columnLabel(c)" in chat, "chat.js 表头未调用 columnLabel")
    require("columnLabel(c)" in debug, "debug.js 表头未调用 columnLabel")


# ===========================================================================
# 手写 runner
# ===========================================================================
CASES = [
    ("TC01", "AC-01", TC01),
    ("TC02", "AC-01", TC02),
    ("TC03", "AC-01/AC-03", TC03),
    ("TC04", "AC-03", TC04),
    ("TC05", "AC-17", TC05),
    ("TC06", "AC-13", TC06),
    ("TC07", "AC-13", TC07),
    ("TC08", "AC-14", TC08),
    ("TC09", "AC-14/AC-18", TC09),
    ("TC10", "AC-18", TC10),
    ("TC11", "AC-09", TC11),
    ("TC12", "AC-17", TC12),
    ("TC13", "AC-16(静态)", TC13),
    ("TC14", "AC-07(静态)", TC14),
    ("TC15", "AC-02", TC15),
    ("TC16", "AC-20(静态)", TC16),
    ("TC17", "bug回归(静态)", TC17),
    ("TC18", "bug回归", TC18),
    ("TC19", "bug回归", TC19),
    ("TC20", "列级脱敏", TC20),
    ("TC21", "值链接", TC21),
    ("TC22", "AC-21(合并确认)", TC22),
    ("TC23", "AC-22(白名单)", TC23),
    ("TC24", "AC-26(前端静态)", TC24),
    ("TC25", "AC-22/AC-23", TC25),
    ("TC26", "AC-24(非法拒绝)", TC26),
    ("TC27", "AC-23(行级生效)", TC27),
    ("TC28", "AC-25(护栏不绕过)", TC28),
    ("TC29", "AC-24(静态白名单)", TC29),
    ("TC30", "AC-36(建议契约)", TC30),
    ("TC31", "AC-36(无回显)", TC31),
    ("TC32", "AC-37(前端静态)", TC32),
    ("TC33", "AC-37(前端逻辑)", TC33),
    ("TC34", "AC-37(样式)", TC34),
    ("TC35", "AC-33/AC-35(身份 12/2/2)", TC35),
    ("TC36", "AC-25(敏感不泄露)", TC36),
    ("TC37", "AC-34(限定列端到端)", TC37),
    ("TC38", "AC-36(文件一致性)", TC38),
    ("TC39", "AC-38(watchdog)", TC39),
    ("TC40", "AC-27(4 表可查)", TC40),
    ("TC41", "AC-27/AC-33(三级架构)", TC41),
    ("TC42", "中文表头(字段字典接口)", TC42),
    ("TC43", "中文表头(前端接入)", TC43),
]


def main():
    print("=" * 72)
    print("小玄问数 · 手机端对话页面回归测试（mock core.run_pipeline，零 LLM 调用）")
    print("=" * 72)
    passed = 0
    failed = 0
    for cid, ac, fn in CASES:
        try:
            fn()
        except Exception as exc:
            failed += 1
            RESULTS.append((cid, ac, False, str(exc)))
            print("[FAIL] %-5s %-12s %s: %s" % (cid, ac, type(exc).__name__, exc))
        else:
            passed += 1
            RESULTS.append((cid, ac, True, "OK"))
            print("[PASS] %-5s %-12s OK" % (cid, ac))
    total = passed + failed
    rate = (passed / total * 100) if total else 0.0
    print("-" * 72)
    print("汇总：共 %d 例，PASS %d，FAIL %d，通过率 %.1f%%" % (total, passed, failed, rate))
    if failed:
        print("失败用例：" + ", ".join(cid for cid, _, ok, _ in RESULTS if not ok))
    print("=" * 72)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
