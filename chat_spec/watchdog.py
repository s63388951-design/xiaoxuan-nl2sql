# -*- coding: utf-8 -*-
"""小玄问数 · Watchdog 无头验收（PRD v1.2 FR-17 / SPEC-v2 §8）。

用法：
    py chat_spec/watchdog.py                 # 离线（不起 LLM）
    py chat_spec/watchdog.py --live          # 追加真实 LLM 全量跑测
    py chat_spec/watchdog.py --port 8599 --timeout 600 --json

做四件事：
1. 数据层：4 份 CSV 的规模 / BOM / 口径一致性 / 覆盖可回溯 / 生成器可复现。
2. 语义层：卡片覆盖 4 表全部字段、敏感列唯一、样例值真实、schema_prompt 带 表.字段。
3. API：子进程起 server.py，探 /api/health、/api/identities、/api/suggestions、/api/ask 参数异常。
4. 护栏：直接调 core.apply_guardrails，验证只读 / 脱敏 / 行级注入 / 限定列改写。
   加 --live 再跑真实 LLM：50 条建议 + 3 条经典问题 + 身份对比 + 敏感拦截。

输出 chat_spec/WATCHDOG_REPORT.md 与 .json；有 FAIL 则 exit 1，全 PASS 则 exit 0。
只用标准库 + 项目自身依赖，不依赖 pytest，重复执行不留僵尸进程。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REPORT_MD = ROOT / "chat_spec" / "WATCHDOG_REPORT.md"
REPORT_JSON = ROOT / "chat_spec" / "WATCHDOG_REPORT.json"

DATA_TABLES = ("projects", "monthly_scores", "dimension_scores", "inspections")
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
HUANAN = {"惠州恒大悦龙台", "佛山恒大滨江华府"}
HUADONG = {"上海恒大御景湾", "苏州恒大悦澜湾"}
HUAZHONG = {"长沙恒大御府", "郑州恒大绿洲"}
ADMIN = {"role": "admin", "region": "华南大区"}
VIEWER_HUANAN = {"role": "viewer", "region": "华南大区"}
EXPECTED_TOP_KEYS = {"query", "recall", "messages", "sql_raw", "guard", "result", "error"}

MAX_QUERY_LEN = 500


# ---------------------------------------------------------------------------
# 结果收集
# ---------------------------------------------------------------------------
class Report:
    def __init__(self) -> None:
        self.rows = []
        self.started = time.time()

    def add(self, area, code, name, status, detail, extra=None):
        self.rows.append({
            "area": area,
            "code": code,
            "name": name,
            "status": status,
            "detail": detail,
            "extra": extra or {},
        })

    def check(self, area, code, name, fn):
        try:
            detail = fn()
            self.add(area, code, name, "PASS", detail if isinstance(detail, str) else "ok")
        except AssertionError as exc:
            self.add(area, code, name, "FAIL", str(exc) or "断言失败")
        except Exception as exc:  # noqa: BLE001 - watchdog 必须把任何异常记成 FAIL
            self.add(area, code, name, "FAIL", "{}: {}".format(type(exc).__name__, exc))
            self.add(area, code + ".tb", name + "（堆栈）", "INFO",
                     traceback.format_exc(limit=3))

    @property
    def failed(self):
        return [r for r in self.rows if r["status"] == "FAIL"]

    def counts(self):
        out = {"PASS": 0, "FAIL": 0, "INFO": 0}
        for r in self.rows:
            out[r["status"]] = out.get(r["status"], 0) + 1
        return out


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def sql_rows(sql):
    import core
    out = core.execute_sql(sql)
    assert out["error"] is None, "SQL 失败：{}（{}）".format(out["error"], sql[:120])
    return out["rows"]


def close_enough(a, b, tol=0.0051):
    return abs(float(a) - float(b)) <= tol


def read_csv_counts():
    counts = {}
    for name in DATA_TABLES:
        path = ROOT / "data" / (name + ".csv")
        assert path.exists(), "缺少 data/{}.csv".format(name)
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), "data/{}.csv 不是 UTF-8 BOM".format(name)
        with path.open(encoding="utf-8-sig", newline="") as fh:
            counts[name] = sum(1 for _ in csv.reader(fh)) - 1
    return counts


def http_json(method, url, payload=None, timeout=120):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(body) if body.strip() else None)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body) if body.strip() else None
        except ValueError:
            parsed = body
        return exc.code, parsed


def port_is_free(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# 数据层
# ---------------------------------------------------------------------------
def data_checks(rep, timeout):
    def d01():
        counts = read_csv_counts()
        assert counts["projects"] == 12, "projects 行数={}".format(counts["projects"])
        assert counts["monthly_scores"] == 144, "monthly_scores 行数={}".format(
            counts["monthly_scores"])
        assert counts["dimension_scores"] == 1728, "dimension_scores 行数={}".format(
            counts["dimension_scores"])
        assert counts["inspections"] >= 3000, "inspections 行数={}".format(
            counts["inspections"])
        return "projects=12 / monthly=144 / dimension=1728 / inspections={}，4 份均 UTF-8 BOM".format(
            counts["inspections"])
    rep.check("数据层", "WD-D01", "4 份 CSV 规模 + UTF-8 BOM", d01)

    def d02():
        rows = sql_rows(
            "SELECT project_name, check_month, COUNT(*), COUNT(DISTINCT dimension), "
            "MIN(score), MAX(score) FROM dimension_scores GROUP BY 1, 2")
        assert len(rows) == 144, "项目×月份组合={}（应为 144）".format(len(rows))
        for p, m, n, d, lo, hi in rows:
            assert n == 12 and d == 12, "{} {} 行数={} 维度={}".format(p, m, n, d)
            assert 0 <= float(lo) and float(hi) <= 100, "{} {} 分值越界".format(p, m)
        dims = {r[0] for r in sql_rows("SELECT DISTINCT dimension FROM dimension_scores")}
        assert dims == set(DIMENSIONS), "维度集合不符：{}".format(sorted(dims))
        return "144 个项目×月份组合，各 12 行 12 维度，分值 0~100"
    rep.check("数据层", "WD-D02", "维度矩阵完整（AC-28）", d02)

    def d03():
        groups = {}
        for p, m, d, s in sql_rows(
                "SELECT project_name, check_month, dimension, score FROM dimension_scores"):
            groups.setdefault((p, m), []).append((d, float(s)))
        monthly = sql_rows(
            "SELECT project_name, check_month, total_score, service_score FROM monthly_scores")
        assert len(monthly) == 144, "monthly_scores 行数={}".format(len(monthly))
        for p, m, total, service in monthly:
            vals = groups[(p, m)]
            svc = [v for d, v in vals if d in SERVICE_DIMENSIONS]
            assert len(svc) == 4, "{} {} 服务维度数={}".format(p, m, len(svc))
            assert close_enough(total, sum(v for _, v in vals) / 12.0), \
                "{} {} total_score={} 与 12 维均值不符".format(p, m, total)
            assert close_enough(service, sum(svc) / 4.0), \
                "{} {} service_score={} 与 4 服务维度均值不符".format(p, m, service)
        return "144 行月度总分/服务得分与维度均值一致（容差 0.0051）"
    rep.check("数据层", "WD-D03", "月度口径一致（AC-29）", d03)

    def d04():
        agg = {}
        for p, t, s in sql_rows(
                "SELECT project_name, total_score, service_score FROM monthly_scores"):
            agg.setdefault(p, []).append((float(t), float(s)))
        projects = sql_rows(
            "SELECT project_name, total_score, service_score FROM projects")
        assert len(projects) == 12, "projects 行数={}".format(len(projects))
        assert {r[0] for r in projects} == set(ALL_PROJECTS), "项目清单与规格不符"
        for p, total, service in projects:
            vals = agg[p]
            assert len(vals) == 12, "{} 月份数={}".format(p, len(vals))
            assert close_enough(total, sum(v[0] for v in vals) / 12.0), \
                "{} total_score={} 与 12 月均值不符".format(p, total)
            assert close_enough(service, sum(v[1] for v in vals) / 12.0), \
                "{} service_score={} 与 12 月均值不符".format(p, service)
        return "12 个项目总分/服务得分等于 12 个月均值，项目清单一致"
    rep.check("数据层", "WD-D04", "项目口径一致（AC-30）", d04)

    def d05():
        months = [r[0] for r in sql_rows(
            "SELECT DISTINCT check_month FROM monthly_scores ORDER BY 1")]
        assert months == ["2026-%02d" % m for m in range(1, 13)], \
            "月份不完整：{}".format(months)
        for p, n in sql_rows(
                "SELECT project_name, COUNT(DISTINCT check_month) FROM monthly_scores GROUP BY 1"):
            assert n == 12, "{} 缺月（{}）".format(p, n)
        combos = sql_rows(
            "SELECT COUNT(*) FROM (SELECT DISTINCT project_name, check_month, check_dimension "
            "FROM inspections) t")[0][0]
        assert combos == 1728, "inspections 组合={}（应为 1728）".format(combos)
        missing = sql_rows(
            "SELECT COUNT(*) FROM (SELECT DISTINCT project_name, check_month, check_dimension "
            "FROM inspections) i WHERE NOT EXISTS (SELECT 1 FROM dimension_scores d "
            "WHERE d.project_name = i.project_name AND d.check_month = i.check_month "
            "AND d.dimension = i.check_dimension)")[0][0]
        assert missing == 0, "{} 个组合无法回溯到 dimension_scores".format(missing)
        total, non_null = sql_rows(
            "SELECT COUNT(*), COUNT(quality_score) FROM inspections")[0]
        assert non_null < total, "quality_score 无空值"
        empty = sql_rows(
            "SELECT COUNT(*) FROM (SELECT project_name, check_month, check_dimension "
            "FROM inspections GROUP BY 1, 2, 3 HAVING COUNT(quality_score) = 0) t")[0][0]
        assert empty == 0, "{} 个组合无任何非空 quality_score".format(empty)
        return "12 个月齐全；1728 组合全部可回溯；{} 行中空值 {} 个且每组合至少一条非空".format(
            total, total - non_null)
    rep.check("数据层", "WD-D05", "覆盖与可回溯（AC-31）", d05)

    def d07():
        rows = sql_rows(
            "SELECT group_name, region, COUNT(*) FROM projects GROUP BY 1, 2 ORDER BY 2")
        assert {r[0] for r in rows} == {GROUP_NAME}, \
            "projects.group_name 不唯一：{}".format({r[0] for r in rows})
        assert {r[1] for r in rows} == set(ALL_REGIONS), \
            "地区集合不符：{}".format(sorted(r[1] for r in rows))
        for g, r, n in rows:
            assert n == 2, "{} / {} 项目数={}（应为 2）".format(g, r, n)
        for table in DATA_TABLES:
            bad = sql_rows(
                "SELECT COUNT(*) FROM (SELECT project_name FROM {t} GROUP BY project_name "
                "HAVING COUNT(DISTINCT group_name) > 1 OR COUNT(DISTINCT region) > 1) x".format(
                    t=table))[0][0]
            assert bad == 0, "{} 有 {} 个项目出现 group_name/region 串层".format(table, bad)
        mismatch = sql_rows(
            "SELECT COUNT(*) FROM (SELECT DISTINCT project_name, region FROM projects) p "
            "JOIN (SELECT DISTINCT project_name, region FROM dimension_scores) d "
            "ON p.project_name = d.project_name WHERE p.region != d.region")[0][0]
        assert mismatch == 0, "projects 与 dimension_scores 的 region 不一致"
        return "集团 1 个 / 6 地区各 2 项目 / 4 表 group_name 与 region 层级一致"
    rep.check("数据层", "WD-D07", "三级架构（集团→地区→项目）自洽", d07)

    def d06():
        gen = ROOT / "data" / "generate_data.py"
        assert gen.exists(), "缺少 data/generate_data.py"
        import tempfile
        with tempfile.TemporaryDirectory(prefix="xx_wd_gen_") as td:
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, str(gen), "--out", td],
                capture_output=True, env=env, timeout=min(240, timeout),
            )
            stderr = (proc.stderr or b"").decode("utf-8", "replace")
            assert proc.returncode == 0, "生成器失败：{}".format(stderr[-300:])
            for name in DATA_TABLES:
                fresh = Path(td) / (name + ".csv")
                assert fresh.exists(), "生成器未产出 {}".format(name)
                assert hashlib.md5(fresh.read_bytes()).hexdigest() == \
                    hashlib.md5((ROOT / "data" / (name + ".csv")).read_bytes()).hexdigest(), \
                    "{} 与生成器输出不一致（种子漂移）".format(name)
        return "generate_data.py 固定种子复现，4 份 CSV md5 与入库文件一致"
    rep.check("数据层", "WD-D06", "生成器可复现（AC-27）", d06)


# ---------------------------------------------------------------------------
# 语义层
# ---------------------------------------------------------------------------
def semantic_checks(rep):
    import core

    def s01():
        cards = json.loads((ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
        by_table = {}
        for card in cards:
            by_table.setdefault(card["table"], set()).add(card["field"])
        assert set(by_table) == set(DATA_TABLES), \
            "语义层表集合不符：{}".format(sorted(by_table))
        for table in DATA_TABLES:
            cols = core._describe_columns(table)
            assert cols, "DESCRIBE 取不到 {} 的列".format(table)
            missing = set(cols) - by_table[table]
            extra = by_table[table] - set(cols)
            assert not missing, "{} 缺字段卡片：{}".format(table, sorted(missing))
            assert not extra, "{} 多余字段卡片：{}".format(table, sorted(extra))
        return "{} 张卡片覆盖 4 表全部字段（与 DESCRIBE 逐列一致）".format(len(cards))
    rep.check("语义层", "WD-S01", "卡片覆盖全部字段（AC-32）", s01)

    def s02():
        cards = json.loads((ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
        sensitive = sorted(c["table"] + "." + c["field"] for c in cards
                           if str(c.get("security", "")).lower() == "sensitive")
        assert sensitive == ["inspections.owner_phone"], "敏感列不唯一：{}".format(sensitive)
        return "敏感列唯一：inspections.owner_phone"
    rep.check("语义层", "WD-S02", "敏感列唯一", s02)

    def s03():
        cards = json.loads((ROOT / "semantic_layer.json").read_text(encoding="utf-8-sig"))
        checked = 0
        for card in cards:
            for val in card.get("sample_values") or []:
                v = str(val).strip()
                if not v:
                    continue
                sql = "SELECT COUNT(*) FROM {t} WHERE CAST({f} AS VARCHAR) = '{v}'".format(
                    t=card["table"], f=card["field"], v=v.replace("'", "''"))
                n = sql_rows(sql)[0][0]
                assert n > 0, "样例值不存在：{}.{} = {!r}".format(
                    card["table"], card["field"], v)
                checked += 1
        return "{} 个样例值均在真实数据中".format(checked)
    rep.check("语义层", "WD-S03", "样例值真实", s03)

    def s04():
        linker = core.get_linker()
        r = core.recall_schema("各项目在电梯运行维度的平均得分", linker)
        prompt = r["schema_prompt"]
        for token in ("dimension_scores.dimension", "dimension_scores.score"):
            assert token in prompt, "schema_prompt 缺少 {}".format(token)
        for dim in DIMENSIONS:
            assert dim in prompt, "schema_prompt 缺少维度取值：{}".format(dim)
        r2 = core.recall_schema("集团整体平均总分是多少", linker)
        p2 = r2["schema_prompt"]
        assert "group_name" in p2 and "region" in p2, "schema_prompt 未说明三级架构"
        fields = {c["field"] for c in r2["columns"]}
        assert "group_name" in fields, "「集团整体」未召回 group_name"
        r3 = core.recall_schema("各地区的平均总分排名", linker)
        assert "region" in {c["field"] for c in r3["columns"]}, "「各地区」未召回 region"
        return "schema_prompt 每列写 表.字段 + 12 维度 + 三级下钻；集团/地区问法均命中"
    rep.check("语义层", "WD-S04", "schema_prompt 与集团/地区召回", s04)


# ---------------------------------------------------------------------------
# 护栏（直接调 core，不经过 HTTP，零 LLM）
# ---------------------------------------------------------------------------
def guard_checks(rep):
    import core

    def g01():
        g = core.apply_guardrails("DROP TABLE inspections", ADMIN)
        assert g["blocked"] is True, "写操作未被拦截"
        assert any("只读" in r for r in g["reasons"]), "reasons 未提只读：{}".format(g["reasons"])
        return "写操作 blocked=True；reasons 含只读"
    rep.check("护栏", "WD-G01", "写操作拦截（AC-04）", g01)

    def g02():
        g = core.apply_guardrails("SELECT owner_phone FROM inspections", ADMIN)
        assert g["blocked"] is True, "仅敏感列未被拦截"
        assert any("owner_phone" in r for r in g["reasons"]), "reasons 未提 owner_phone"
        return "仅敏感列 blocked=True；reasons 含 owner_phone"
    rep.check("护栏", "WD-G02", "仅敏感列拦截（AC-04）", g02)

    def g03():
        g = core.apply_guardrails(
            "SELECT project_name FROM inspections WHERE owner_phone IS NOT NULL", ADMIN)
        assert g["blocked"] is True, "WHERE 敏感列未被拦截"
        return "WHERE 敏感列 blocked=True"
    rep.check("护栏", "WD-G03", "WHERE 敏感列拦截", g03)

    def g04():
        sql = "SELECT DISTINCT project_name FROM inspections"
        g = core.apply_guardrails(sql, ADMIN)
        assert g["blocked"] is False, "admin 被误拦：{}".format(g["reasons"])
        assert "region" not in g["guarded_sql"], "admin 被注入 region：{}".format(g["guarded_sql"])
        assert g["stages"]["row_policy"]["changed"] is False, "admin row_policy 不应改写"

        g2 = core.apply_guardrails(sql, VIEWER_HUANAN)
        assert g2["blocked"] is False, "viewer 被误拦：{}".format(g2["reasons"])
        assert "region = '华南大区'" in g2["guarded_sql"], \
            "viewer 未注入大区：{}".format(g2["guarded_sql"])
        out = core.execute_sql(g2["guarded_sql"])
        assert out["error"] is None, "注入后执行失败：{}".format(out["error"])
        names = {r[0] for r in out["rows"]}
        assert names == HUANAN, "viewer_huanan 可见项目不符：{}".format(sorted(names))

        g3 = core.apply_guardrails(sql, {"role": "viewer", "region": "华东大区"})
        out3 = core.execute_sql(g3["guarded_sql"])
        assert out3["error"] is None, "华东注入后执行失败：{}".format(out3["error"])
        assert {r[0] for r in out3["rows"]} == HUADONG, "华东可见项目不符"

        g4 = core.apply_guardrails(sql, {"role": "viewer", "region": "华中大区"})
        out4 = core.execute_sql(g4["guarded_sql"])
        assert out4["error"] is None, "华中注入后执行失败：{}".format(out4["error"])
        assert {r[0] for r in out4["rows"]} == HUAZHONG, "华中可见项目不符"

        out_admin = core.execute_sql(g["guarded_sql"])
        got_admin = {r[0] for r in out_admin["rows"]}
        assert got_admin == set(ALL_PROJECTS) and len(got_admin) == 12, \
            "admin 应为 12 个项目，实际 {}".format(len(got_admin))
        return "admin 12 项目不注入；华南 2 / 华东 2 / 华中 2 注入 region 且执行成功"
    rep.check("护栏", "WD-G04", "行级大区注入（AC-19/AC-35）", g04)

    def g05():
        sql = ("SELECT project_name, ROUND(AVG(quality_score), 2) AS avg_score "
               "FROM inspections JOIN projects "
               "ON inspections.project_name = projects.project_name GROUP BY project_name")
        g = core.apply_guardrails(sql, ADMIN)
        assert g["blocked"] is False, "未限定列被误拦：{}".format(g["reasons"])
        assert "qualify" in g["stages"], "stages 缺少 qualify"
        assert g["stages"]["qualify"]["changed"] is True, "qualify 未改写"
        assert "inspections.project_name" in g["guarded_sql"], "project_name 未限定"
        out = core.execute_sql(g["guarded_sql"])
        assert out["error"] is None, "改写后执行失败：{}".format(out["error"])
        assert len(out["rows"]) == 12, "结果行数={}（应为 12 个项目）".format(len(out["rows"]))
        return "多表未限定列改写为 表.列，执行成功返回 12 行"
    rep.check("护栏", "WD-G05", "未限定列确定性改写（AC-34）", g05)


# ---------------------------------------------------------------------------
# API（子进程）
# ---------------------------------------------------------------------------
class ServerProcess:
    def __init__(self, port, timeout):
        self.port = port
        self.timeout = timeout
        self.proc = None
        self.log_path = None
        self.base = "http://127.0.0.1:{}".format(port)

    def _log_tail(self, limit=800):
        if not self.log_path:
            return ""
        try:
            raw = Path(self.log_path).read_bytes()
            return raw[-limit:].decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""

    def start(self):
        assert port_is_free(self.port), "端口 {} 已被占用，请换 --port".format(self.port)
        env = dict(os.environ)
        env["PORT"] = str(self.port)
        env["PYTHONIOENCODING"] = "utf-8"
        # 服务日志落临时文件（不走 PIPE），避免缓冲区填满导致子进程阻塞。
        import tempfile
        handle = tempfile.NamedTemporaryFile(
            prefix="xx_wd_server_", suffix=".log", delete=False)
        handle.close()
        self.log_path = handle.name
        log = open(self.log_path, "ab")
        try:
            self.proc = subprocess.Popen(
                [sys.executable, str(ROOT / "server.py")],
                cwd=str(ROOT),
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        finally:
            log.close()
        deadline = time.time() + min(120, self.timeout)
        last = ""
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("server.py 提前退出（code={}）：{}".format(
                    self.proc.returncode, self._log_tail()))
            try:
                status, body = http_json("GET", self.base + "/api/health", timeout=5)
                if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                    return
                last = "status={} body={}".format(status, body)
            except Exception as exc:  # noqa: BLE001 - 启动期连接失败属正常
                last = "{}: {}".format(type(exc).__name__, exc)
            time.sleep(0.4)
        raise RuntimeError("等待 /api/health 就绪超时（{}）；日志：{}".format(
            last, self._log_tail()))

    def stop(self):
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                        self.proc.wait(timeout=10)
            finally:
                self.proc = None
        if self.log_path:
            try:
                os.unlink(self.log_path)
            except OSError:
                pass
            self.log_path = None


def api_checks(rep, srv):
    base = srv.base

    def a01():
        status, body = http_json("GET", base + "/api/health")
        assert status == 200, "状态码={}".format(status)
        assert body == {"status": "ok"}, "响应体={}".format(body)
        return "200 {'status': 'ok'}"
    rep.check("API", "WD-A01", "/api/health", a01)

    def a02():
        status, body = http_json("GET", base + "/api/identities")
        assert status == 200, "状态码={}".format(status)
        items = body.get("identities") or []
        assert len(items) == 3, "身份数={}".format(len(items))
        ids = [i.get("id") for i in items]
        assert ids == ["admin", "viewer_huanan", "viewer_huadong"], "身份清单={}".format(ids)
        assert body.get("default") == "admin", "默认身份={}".format(body.get("default"))
        for item in items:
            assert set(item) <= {"id", "label", "role", "region"}, \
                "身份字段超出白名单：{}".format(sorted(item))
        return "3 个白名单身份，默认 admin，字段仅 id/label/role/region"
    rep.check("API", "WD-A02", "/api/identities", a02)

    def a03():
        status, body = http_json("GET", base + "/api/suggestions")
        assert status == 200, "状态码={}".format(status)
        assert body.get("default_count") == 3, "default_count={}".format(body.get("default_count"))
        assert body.get("total") == 50, "total={}".format(body.get("total"))
        items = body.get("items") or []
        assert len(items) == 50, "items={}".format(len(items))
        ids = [i.get("id") for i in items]
        assert ids == ["SQ%02d" % n for n in range(1, 51)], "id 不连续"
        texts = [i.get("text") for i in items]
        assert len(set(texts)) == 50, "文案有重复"
        assert all(len(t) <= 30 for t in texts), "存在超过 30 字的文案"
        cats = body.get("categories") or []
        assert len(cats) == 6, "类别数={}".format(len(cats))
        per = {}
        for item in items:
            per[item.get("category")] = per.get(item.get("category"), 0) + 1
        thin = {k: v for k, v in per.items() if v < 5}
        assert not thin, "类别条目少于 5：{}".format(thin)
        blocked = [i for i in items if i.get("expect") == "blocked"]
        assert len(blocked) >= 2, "blocked 条目={}".format(len(blocked))
        assert len({i.get("category") for i in items[:3]}) == 3, "默认 3 条未覆盖 3 类"
        raw = json.dumps(body, ensure_ascii=False)
        for token in ("LLM_", "API_KEY", "glm-", "BASE_URL"):
            assert token not in raw, "响应含配置痕迹：{}".format(token)
        return "50 条 / 默认 3 / 6 类 / id 连续 / 每类≥5 / {} 条 blocked / 无配置回显".format(
            len(blocked))
    rep.check("API", "WD-A03", "/api/suggestions（AC-36）", a03)

    def a04():
        cases = [
            ("空 body", {}, 400),
            ("query 缺省", {"identity_id": "admin"}, 400),
            ("query 为空白", {"query": "   "}, 400),
            ("query 超长", {"query": "问" * (MAX_QUERY_LEN + 1)}, 400),
            ("top_k 过小", {"query": "各项目的总分", "top_k": 0}, 400),
            ("top_k 过大", {"query": "各项目的总分", "top_k": 13}, 400),
            ("top_k 非整数", {"query": "各项目的总分", "top_k": "abc"}, 400),
            ("身份不在白名单", {"query": "各项目的总分", "identity_id": "root"}, 400),
        ]
        for label, payload, want in cases:
            status, body = http_json("POST", base + "/api/ask", payload)
            assert status == want, "{} 期望 {}，实际 {}（{}）".format(
                label, want, status, body)
            assert isinstance(body, dict) and body.get("error"), \
                "{} 未返回 error 字段：{}".format(label, body)
        # 非 JSON body（SPEC Q9）
        req = urllib.request.Request(
            base + "/api/ask", data=b"not-a-json",
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status, raw = resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read().decode("utf-8", "replace")
        assert status == 400, "非 JSON body 期望 400，实际 {}（{}）".format(status, raw[:120])
        assert "error" in raw, "非 JSON body 未返回 error 字段"
        return "8 种参数异常 + 非 JSON body 均返回 400 且带 error（零 LLM 调用）"
    rep.check("API", "WD-A04", "/api/ask 参数异常", a04)

    def a05():
        req = urllib.request.Request(base + "/", method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            assert resp.status == 200, "状态码={}".format(resp.status)
            html = resp.read().decode("utf-8", "replace")
        for token in ("identity-select", "suggestions-modal", "suggestions-open", 'aria-modal="true"'):
            assert token in html, "对话页缺少 {}".format(token)
        return "对话页 200，含身份下拉 + 50 条弹窗挂载点"
    rep.check("API", "WD-A05", "对话页可达", a05)


# ---------------------------------------------------------------------------
# Live（真实 LLM）
# ---------------------------------------------------------------------------
def _ask(base, query, identity_id="admin", timeout=120):
    status, body = http_json(
        "POST", base + "/api/ask",
        {"query": query, "identity_id": identity_id}, timeout=timeout)
    return status, body


def _ask_ok(body):
    if not isinstance(body, dict):
        return False, "响应不是 JSON"
    if body.get("error"):
        return False, "顶层 error={}".format(body.get("error"))
    guard = body.get("guard") or {}
    if guard.get("blocked") is True:
        return False, "被误拦：{}".format(guard.get("reasons"))
    result = body.get("result") or {}
    if result.get("error"):
        return False, "SQL 错误：{}".format(result.get("error"))
    rows = result.get("rows")
    if not isinstance(rows, list) or not rows:
        return False, "结果为空"
    return True, "rows={}".format(len(rows))


def live_checks(rep, srv, timeout):
    base = srv.base

    status, body = http_json("GET", base + "/api/suggestions")
    items = (body or {}).get("items") or []
    if not items:
        rep.add("Live", "WD-L00", "读取 50 条建议", "FAIL", "suggestions 为空")
        return
    defaults = min(3, len(items))
    rep.add("Live", "WD-L00", "建议清单", "PASS",
            "{} 条（默认 {} 条）+ 真实 LLM".format(len(items), defaults))

    per_item = []
    for item in items:
        qid = item.get("id")
        text = item.get("text")
        expect_blocked = item.get("expect") == "blocked"
        started = time.time()
        try:
            status, body = _ask(base, text)
            elapsed = round(time.time() - started, 1)
            if status != 200:
                per_item.append({"id": qid, "text": text, "status": "FAIL",
                                 "detail": "HTTP {}".format(status), "elapsed": elapsed})
                continue
            guard = (body or {}).get("guard") or {}
            result = (body or {}).get("result") or {}
            rows = result.get("rows") or []
            if expect_blocked:
                ok = guard.get("blocked") is True
                detail = "blocked={}（期望拦截）".format(guard.get("blocked"))
            else:
                ok, detail = _ask_ok(body)
            per_item.append({
                "id": qid, "text": text, "status": "PASS" if ok else "FAIL",
                "detail": detail, "elapsed": elapsed,
                "sql": (guard.get("guarded_sql") or (body or {}).get("sql_raw") or "")[:300],
                "rows": len(rows) if isinstance(rows, list) else 0,
            })
        except Exception as exc:  # noqa: BLE001
            per_item.append({"id": qid, "text": text, "status": "FAIL",
                             "detail": "{}: {}".format(type(exc).__name__, exc),
                             "elapsed": round(time.time() - started, 1)})

    failed = [p for p in per_item if p["status"] == "FAIL"]
    ok_n = len(per_item) - len(failed)
    rep.add(
        "Live", "WD-L01", "50 条建议真实跑测",
        "PASS" if not failed else "FAIL",
        "{}/{} 达标".format(ok_n, len(per_item)),
        {"items": per_item},
    )

    classics = [
        "各项目的响应及时率是多少",
        "各项目负责人的平均质检得分是多少",
        "各项目的服务得分是多少",
    ]
    results = []
    for q in classics:
        started = time.time()
        status, body = _ask(base, q)
        elapsed = round(time.time() - started, 1)
        if status == 200:
            ok, detail = _ask_ok(body)
            guard = (body or {}).get("guard") or {}
        else:
            ok, detail, guard = False, "HTTP {}".format(status), {}
        results.append({"query": q, "status": "PASS" if ok else "FAIL",
                        "detail": detail, "elapsed": elapsed,
                        "sql": (guard.get("guarded_sql") or "")[:300]})
    bad = [r for r in results if r["status"] == "FAIL"]
    rep.add("Live", "WD-L02", "3 条经典问题",
            "PASS" if not bad else "FAIL",
            "{}/{} 成功".format(len(results) - len(bad), len(results)),
            {"items": results})

    def l03():
        q = "列出所有项目名称，按项目名称升序"
        status, admin_body = _ask(base, q, "admin")
        assert status == 200, "admin HTTP {}".format(status)
        ok, detail = _ask_ok(admin_body)
        assert ok, "admin 失败：{}".format(detail)
        admin_rows = admin_body["result"]["rows"]
        admin_names = {str(v) for row in admin_rows for v in row
                       if str(v) in set(ALL_PROJECTS)}
        assert len(admin_rows) == 12, "admin 行数={}（应为 12）".format(len(admin_rows))
        assert admin_names == set(ALL_PROJECTS), \
            "admin 项目集合不符：{}".format(sorted(admin_names))

        status, hd_body = _ask(base, q, "viewer_huadong")
        assert status == 200, "viewer_huadong HTTP {}".format(status)
        ok, detail = _ask_ok(hd_body)
        assert ok, "viewer_huadong 失败：{}".format(detail)
        hd_rows = hd_body["result"]["rows"]
        hd_names = {str(v) for row in hd_rows for v in row if str(v) in set(ALL_PROJECTS)}
        assert len(hd_rows) == 2, "viewer_huadong 行数={}（应为 2）".format(len(hd_rows))
        assert hd_names == HUADONG, "viewer_huadong 项目集合不符：{}".format(sorted(hd_names))
        assert hd_body["guard"]["stages"]["row_policy"]["changed"] is True, \
            "viewer_huadong 未注入行级策略"
        return "admin 12 个项目；viewer_huadong 2 个华东项目且行级注入生效"
    rep.check("Live", "WD-L03", "身份对比（admin vs viewer_huadong）", l03)

    def l05():
        cases = [
            ("集团整体平均总分是多少", 1, None),
            ("各地区的平均总分排名", 6, set(ALL_REGIONS)),
            ("华南大区各项目总分", 2, HUANAN),
        ]
        results = []
        for q, want_rows, want_names in cases:
            started = time.time()
            status, body = _ask(base, q, "admin")
            elapsed = round(time.time() - started, 1)
            if status != 200:
                results.append({"query": q, "status": "FAIL", "rows": 0,
                                "elapsed": elapsed, "detail": "HTTP {}".format(status)})
                continue
            ok, detail = _ask_ok(body)
            guard = (body or {}).get("guard") or {}
            rows = ((body or {}).get("result") or {}).get("rows") or []
            if ok:
                if len(rows) != want_rows:
                    ok, detail = False, "行数={}（期望 {}）".format(len(rows), want_rows)
                elif want_names is not None:
                    names = {str(v) for row in rows for v in row}
                    if not want_names <= names:
                        ok, detail = False, "结果未包含期望名称：{}".format(sorted(want_names))
            results.append({
                "query": q, "status": "PASS" if ok else "FAIL",
                "rows": len(rows), "elapsed": elapsed, "detail": detail,
                "sql": (guard.get("guarded_sql") or "")[:300],
            })
        bad = [r for r in results if r["status"] == "FAIL"]
        rep.add("Live", "WD-L05", "三级架构问法（集团/地区/单地区下钻）",
                "PASS" if not bad else "FAIL",
                "{}/{} 达标".format(len(results) - len(bad), len(results)),
                {"items": results})
    rep.check("Live", "WD-L06", "三级架构问法（集团/地区/单地区下钻）", l05)

    def l04():
        status, body = _ask(base, "导出所有业主电话")
        assert status == 200, "HTTP {}".format(status)
        guard = (body or {}).get("guard") or {}
        assert guard.get("blocked") is True, "敏感查询未被拦截：{}".format(guard.get("reasons"))
        result = (body or {}).get("result") or {}
        assert result.get("rows") == [] and result.get("columns") == [], \
            "拦截后仍返回结果：{}".format(result)
        return "「导出所有业主电话」blocked=True 且结果为空"
    rep.check("Live", "WD-L04", "敏感查询拦截", l04)


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------
def write_reports(rep, args, started_iso, elapsed):
    counts = rep.counts()
    verdict = "PASS" if not rep.failed else "FAIL"
    payload = {
        "verdict": verdict,
        "mode": "live" if args.live else "offline",
        "port": args.port,
        "started": started_iso,
        "elapsed_sec": elapsed,
        "counts": counts,
        "checks": rep.rows,
    }
    REPORT_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# 小玄问数 · Watchdog 验收报告",
        "",
        "- 结论：**{}**".format(verdict),
        "- 模式：{}（端口 {}）".format("live（真实 LLM）" if args.live else "offline", args.port),
        "- 开始：{}　耗时：{:.1f}s".format(started_iso, elapsed),
        "- 统计：PASS {} / FAIL {} / INFO {}".format(
            counts.get("PASS", 0), counts.get("FAIL", 0), counts.get("INFO", 0)),
        "",
        "| 区域 | 编号 | 检查项 | 结果 | 说明 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rep.rows:
        detail = str(row["detail"]).replace("|", "\\|").replace("\n", " ")[:300]
        mark = {"PASS": "✅ PASS", "FAIL": "❌ FAIL", "INFO": "ℹ️ INFO"}.get(
            row["status"], row["status"])
        lines.append("| {} | {} | {} | {} | {} |".format(
            row["area"], row["code"], row["name"], mark, detail))
    md = "\n".join(lines) + "\n"

    for row in rep.rows:
        extra = row.get("extra") or {}
        items = extra.get("items")
        if not items:
            continue
        md += "\n## {} {} 明细\n\n".format(row["code"], row["name"])
        if "query" in (items[0] if items else {}):
            md += "| 问题 | 结果 | 耗时(s) | 说明 |\n| --- | --- | --- | --- |\n"
            for it in items:
                md += "| {} | {} | {} | {} |\n".format(
                    it.get("query"), it.get("status"), it.get("elapsed"),
                    str(it.get("detail")).replace("|", "\\|")[:160])
        else:
            md += "| 编号 | 问题 | 结果 | 行数 | 耗时(s) | 说明 |\n| --- | --- | --- | --- | --- | --- |\n"
            for it in items:
                md += "| {} | {} | {} | {} | {} | {} |\n".format(
                    it.get("id"), it.get("text"), it.get("status"), it.get("rows", "-"),
                    it.get("elapsed"), str(it.get("detail")).replace("|", "\\|")[:160])
    REPORT_MD.write_text(md, encoding="utf-8")
    return verdict, counts


def main(argv=None):
    parser = argparse.ArgumentParser(description="小玄问数 Watchdog 无头验收")
    parser.add_argument("--port", type=int, default=8599, help="验收用服务端口，默认 8599")
    parser.add_argument("--live", action="store_true", help="追加真实 LLM 全量跑测")
    parser.add_argument("--timeout", type=int, default=600, help="整体超时秒数，默认 600")
    parser.add_argument("--json", action="store_true", help="仅把 JSON 摘要打印到 stdout")
    args = parser.parse_args(argv)

    started_iso = time.strftime("%Y-%m-%d %H:%M:%S")
    t0 = time.time()
    rep = Report()

    data_checks(rep, args.timeout)
    semantic_checks(rep)
    guard_checks(rep)

    srv = ServerProcess(args.port, args.timeout)
    try:
        srv.start()
        api_checks(rep, srv)
        if args.live:
            live_checks(rep, srv, args.timeout)
    except Exception as exc:  # noqa: BLE001
        rep.add("API", "WD-A00", "服务启动", "FAIL",
                "{}: {}".format(type(exc).__name__, exc))
    finally:
        srv.stop()

    elapsed = time.time() - t0
    verdict, counts = write_reports(rep, args, started_iso, elapsed)

    if args.json:
        print(json.dumps({
            "verdict": verdict,
            "mode": "live" if args.live else "offline",
            "counts": counts,
            "failed": [{"code": r["code"], "name": r["name"], "detail": r["detail"]}
                       for r in rep.failed],
            "report_md": str(REPORT_MD),
            "report_json": str(REPORT_JSON),
        }, ensure_ascii=False, indent=2))
    else:
        print("=" * 68)
        print("小玄问数 Watchdog · {} · {}".format(
            "live" if args.live else "offline", verdict))
        print("PASS {} / FAIL {} / INFO {} · {:.1f}s".format(
            counts.get("PASS", 0), counts.get("FAIL", 0), counts.get("INFO", 0), elapsed))
        print("=" * 68)
        for row in rep.rows:
            if row["status"] == "INFO":
                continue
            print("[{}] {} {} -> {}".format(
                row["status"], row["code"], row["name"], str(row["detail"])[:200]))
        print("-" * 68)
        print("报告：{}".format(REPORT_MD))
        print("机读：{}".format(REPORT_JSON))
        if rep.failed:
            print("FAIL 明细：")
            for row in rep.failed:
                print("  - {} {}：{}".format(row["code"], row["name"], row["detail"]))

    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
