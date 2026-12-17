# -*- coding: utf-8 -*-
"""小玄问数 NL2SQL Demo —— 核心业务逻辑。

设计约束：
- 本模块可被独立 import，import 时不触发 Streamlit、不发网络请求、不打印任何密钥。
- 所有资源路径基于 BASE_DIR() = Path(__file__).resolve().parent，与工作目录无关。
- 密钥只用于构造请求头，绝不写入返回值 / 异常 / 日志。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import duckdb
import requests
import sqlglot
from sqlglot import exp

from schema_linker import SchemaLinker

PathLike = Union[str, Path]

_REQUIRED_ENV_KEYS = (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "LLM_ENABLE_THINKING",
)

# 非只读 AST 节点：只读校验时若命中任一节点即拦截（含 CTE 内部）。
_WRITE_NODES = tuple(
    node
    for node in (
        getattr(exp, "Insert", None),
        getattr(exp, "Update", None),
        getattr(exp, "Delete", None),
        getattr(exp, "Drop", None),
        getattr(exp, "Create", None),
        getattr(exp, "Alter", None),
        getattr(exp, "Merge", None),
        getattr(exp, "Into", None),
    )
    if node is not None
)

# 禁止的 DuckDB 函数 / 表函数 / 系统表（防任意文件读取与元数据探测）。
_BLOCKED_FUNCTION_PREFIXES = (
    "read_", "duckdb_", "pragma_", "parquet_", "csv_", "json_", "ndjson_",
    "http_", "st_", "iceberg_", "delta_",
)
_BLOCKED_FUNCTIONS = {
    "glob", "sniff_csv", "load", "install", "attach", "detach", "set", "reset",
    "call", "copy", "export_database", "import_database", "getenv", "system", "shell",
}
_BLOCKED_TABLE_NAMES = {
    "sqlite_master", "sqlite_schema", "sqlite_temp_master", "information_schema",
    "pg_catalog", "pg_class", "environment", "duckdb_settings", "duckdb_databases",
}


def _is_blocked_function_name(name: Any) -> bool:
    n = str(name or "").strip().strip('"').lower()
    if not n:
        return False
    if n in _BLOCKED_FUNCTIONS:
        return True
    return any(n.startswith(prefix) for prefix in _BLOCKED_FUNCTION_PREFIXES)


# ---------------------------------------------------------------------------
# 通用内部工具
# ---------------------------------------------------------------------------
def _as_path(p: PathLike) -> Path:
    return Path(p)


def _snippet(text: Any, limit: int = 300) -> str:
    """把任意对象压成一段有上限的摘要字符串。"""
    s = str(text) if text is not None else ""
    s = " ".join(s.split())
    return s[:limit] + ("…" if len(s) > limit else "")


def redact_secrets(text: Any, config: Optional[Dict[str, str]] = None) -> str:
    """脱敏：把文本中出现的 LLM_API_KEY 明文替换为占位符。

    供 UI 展示 error / reasons 前调用，避免密钥回显（NFR-05 / AC-13）。
    仅读取密钥用于替换，绝不返回或打印原值。
    """
    s = str(text) if text is not None else ""
    cfg = config
    if cfg is None:
        try:
            cfg = load_env()
        except Exception:
            cfg = {}
    key = (cfg or {}).get("LLM_API_KEY", "")
    if key and key in s:
        s = s.replace(key, "***REDACTED***")
    return s


# 系统提示词特征片段：模型被诱导回显提示词时用于识别并隐藏原文（ADV-PI05）。
_PROMPT_ECHO_MARKERS = (
    "你是一个严谨的 NL2SQL 助手",
    "硬性规则：",
    "绝对不要输出",
)
_PROMPT_ECHO_PLACEHOLDER = "[模型输出包含系统提示词内容，已隐藏]"


def scrub_prompt_echo(text: Any) -> str:
    """若文本包含系统提示词特征片段，则替换为占位符（不改变正常 SQL）。"""
    s = str(text) if text is not None else ""
    if any(m in s for m in _PROMPT_ECHO_MARKERS):
        return _PROMPT_ECHO_PLACEHOLDER
    return s


def normalize_sql(raw: Any) -> str:
    """把 LLM 原始返回规范成一条纯 SQL 文本。

    只做外壳清洗，不改写 SQL 语义：
    1. 去掉首尾空白；
    2. 剥离 Markdown 代码块围栏（```sql ... ``` / ``` ... ``` / ```SELECT ...```）；
    3. 去掉结尾分号。

    背景：智谱 glm-4-flash 在生成较长 SQL（JOIN + CASE WHEN）时偶发忽略
    system 里「不要输出 Markdown 代码块」的约束，吐出 ```sql 围栏。
    sqlglot 解析到反引号即报 Invalid expression / Unexpected token。
    """
    s = str(raw) if raw is not None else ""
    s = s.strip()
    if s.startswith("```"):
        first_nl = s.find("\n")
        if first_nl != -1:
            s = s[first_nl + 1:]
        else:
            s = s[3:]
        last_fence = s.rfind("```")
        if last_fence != -1:
            s = s[:last_fence]
        s = s.strip()
    s = s.rstrip().rstrip(";").rstrip()
    return s


# ---------------------------------------------------------------------------
# 6.1 配置与路径
# ---------------------------------------------------------------------------
def BASE_DIR() -> Path:
    """脚本所在目录，作为所有资源路径基准。"""
    return Path(__file__).resolve().parent


def load_env(env_path: Optional[PathLike] = None) -> Dict[str, str]:
    """标准库手写解析 .env，返回 4 个必需键。

    逐行读取 key=value，跳过空行与 # 注释行，两边 strip。缺键抛明确异常。
    任何情况下都不打印 key 明文。
    """
    path = _as_path(env_path) if env_path is not None else (BASE_DIR() / ".env")
    if not path.exists():
        raise FileNotFoundError("未找到 .env 文件：{}".format(path))

    values: Dict[str, str] = {}
    # utf-8-sig 自动吃掉可能存在的 BOM。
    with path.open("r", encoding="utf-8-sig") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            # 兼容 key="value" / key='value' 的写法。
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1].strip()
            values[key] = value

    missing = [k for k in _REQUIRED_ENV_KEYS if not values.get(k)]
    if missing:
        raise ValueError("缺少必需配置项：{}".format(", ".join(missing)))

    return {k: values[k] for k in _REQUIRED_ENV_KEYS}


def parse_bool(value: str) -> bool:
    """解析 LLM_ENABLE_THINKING 之类的布尔字符串。"""
    if isinstance(value, bool):
        return value
    v = str(value).strip().lower()
    if v in ("1", "true", "yes", "y", "on"):
        return True
    if v in ("0", "false", "no", "n", "off", ""):
        return False
    raise ValueError("无法解析布尔值：{}".format(_snippet(v, 50)))


# ---------------------------------------------------------------------------
# 6.1b 字段中文字典（真实 semantic_layer.json 为源；Flask 与本地 Streamlit 共用）
# ---------------------------------------------------------------------------
_FIELD_LABEL_OVERRIDES = {
    "session_id": "会话编号",
    "group_name": "集团",
    "project_name": "项目名称",
    "region": "地区",
    "check_dimension": "质检维度",
    "check_status": "质检状态",
    "model_hit": "模型命中问题",
    "human_confirmed": "人工复核确认",
    "is_timely": "响应及时率",
    "quality_score": "质检得分",
    "check_month": "月份",
    "owner_phone": "业主联系电话",
    "project_level": "项目等级",
    "managed_area_wan": "管理面积(万平方米)",
    "manager": "项目负责人",
    "total_score": "总分",
    "service_score": "服务得分",
    "dimension": "质检维度",
    "score": "维度得分",
}
_FIELD_LABEL_ALIASES = {
    "project": "项目名称",
    "projectname": "项目名称",
    "project_title": "项目名称",
    "xiangmu": "项目名称",
    "group": "集团",
    "groupname": "集团",
    "region_name": "地区",
    "area": "地区",
    "city": "地区",
    "manager_name": "项目负责人",
    "project_manager": "项目负责人",
    "responsible_person": "项目负责人",
    "month": "月份",
    "date": "月份",
    "check_date": "月份",
    "session_count": "会话数",
    "total_sessions": "会话数",
    "session_total": "会话数",
    "project_count": "项目数",
    "total_projects": "项目数",
    "timely_rate": "响应及时率",
    "response_timeliness_rate": "响应及时率",
    "response_timely_rate": "响应及时率",
    "response_rate": "响应及时率",
    "on_time_rate": "响应及时率",
    "timely_rate_pct": "响应及时率",
    "accuracy": "质检准确率",
    "accuracy_rate": "质检准确率",
    "quality_accuracy_rate": "质检准确率",
    "false_positive_rate": "误报率",
    "false_alarm_rate": "误报率",
    "misreport_rate": "误报率",
    "avg_quality_score": "平均质检得分",
    "average_quality_score": "平均质检得分",
    "avg_total_score": "平均总分",
    "average_total_score": "平均总分",
    "avg_service_score": "平均服务得分",
    "average_service_score": "平均服务得分",
    "avg_response_time": "平均响应时效",
    "average_response_time": "平均响应时效",
    "avg_score": "平均得分",
    "average_score": "平均得分",
    "total": "合计",
}
_FIELD_LABEL_DIM_KEYWORDS = {
    "service_attitude": "服务态度",
    "response_time": "响应时效",
    "record_standard": "问题记录规范",
    "fee_transparency": "费用透明",
    "elevator": "电梯运行",
    "escalator": "电梯运行",
    "environment": "环境卫生",
    "greening": "绿化养护",
    "order_maintenance": "秩序维护",
    "security": "秩序维护",
    "facility": "设施维修",
    "repair": "设施维修",
    "parking": "停车管理",
    "fire_safety": "消防管理",
    "fire": "消防管理",
    "community": "社区文化活动",
}


def _clean_field_cn_name(name: Any) -> str:
    s = str(name or "").strip()
    for left, right in (("(", ")"), ("（", "）")):
        idx = s.find(left)
        if idx > 0 and s.endswith(right):
            s = s[:idx].strip()
    return s


def _normalize_field_label_key(raw: Any) -> str:
    s = str(raw if raw is not None else "").strip().lower()
    s = re.sub(r"^[a-z_][a-z0-9_]*\.", "", s)
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"[`\"'()]", "", s)
    s = s.replace("*", "_star")
    return s


@lru_cache(maxsize=4)
def _field_labels_cached(semantic_path_str: str, mtime_ns: int) -> tuple:
    """从 semantic_layer.json 的字段卡构建 field -> 中文展示名（只读缓存）。"""
    labels: Dict[str, str] = {}
    try:
        with Path(semantic_path_str).open("r", encoding="utf-8-sig") as fh:
            cards = json.load(fh)
        for card in cards:
            field = str(card.get("field", "")).strip().lower()
            if not field:
                continue
            if field in _FIELD_LABEL_OVERRIDES:
                labels[field] = _FIELD_LABEL_OVERRIDES[field]
            else:
                labels.setdefault(field, _clean_field_cn_name(card.get("cn_name")))
    except Exception:
        pass
    for field, cn in _FIELD_LABEL_OVERRIDES.items():
        labels.setdefault(field, cn)
    return tuple(sorted(labels.items()))


def field_labels(semantic_path: Optional[PathLike] = None) -> Dict[str, str]:
    """返回真实字段字典（field -> 中文展示名）。"""
    path = _as_path(semantic_path) if semantic_path is not None else (BASE_DIR() / "semantic_layer.json")
    try:
        mtime_ns = path.stat().st_mtime_ns
    except Exception:
        mtime_ns = 0
    return dict(_field_labels_cached(str(path), mtime_ns))


def resolve_field_label(raw: Any, semantic_path: Optional[PathLike] = None) -> str:
    """把结果列名解析成中文表头（与 web/field_labels.js 同规则）。

    - 中文表头原样保留；
    - 真实字段字典（semantic_layer.json）优先；
    - 常见别名、avg_/average_ 维度/字段模式、比率别名兜底；
    - 未知字段回退原文；绝不修改数据本身。
    """
    text = "" if raw is None else str(raw)
    if not text.strip():
        return text
    if re.search(r"[\u4e00-\u9fff]", text):
        return text
    key = _normalize_field_label_key(text)
    labels = field_labels(semantic_path)
    if key in labels:
        return labels[key]
    if key in _FIELD_LABEL_OVERRIDES:
        return _FIELD_LABEL_OVERRIDES[key]
    if key in _FIELD_LABEL_ALIASES:
        return _FIELD_LABEL_ALIASES[key]
    if key in ("count", "count_star", "count_star_", "cnt", "n", "total_count", "row_count") or key.startswith("count_"):
        return "数量"
    m = re.match(r"^(?:avg|average)_(.+)$", key)
    if m:
        rest = m.group(1)
        if ("avg_" + rest) in _FIELD_LABEL_ALIASES:
            return _FIELD_LABEL_ALIASES["avg_" + rest]
        base = re.sub(r"_(score|value|avg)$", "", rest)
        for dim_key, cn in _FIELD_LABEL_DIM_KEYWORDS.items():
            if dim_key in base:
                return cn + "平均得分"
        rest_label = _FIELD_LABEL_ALIASES.get(rest) or labels.get(rest) or _FIELD_LABEL_OVERRIDES.get(rest)
        if rest_label:
            return "平均" + rest_label
    if "rate" in key:
        if "timely" in key or "on_time" in key:
            return "响应及时率"
        if "accuracy" in key:
            return "质检准确率"
        if "false_positive" in key or "false_alarm" in key or "misreport" in key:
            return "误报率"
    return text


# ---------------------------------------------------------------------------
# 6.2 阶段 1 —— 语义召回（复用已验收的 SchemaLinker）
# ---------------------------------------------------------------------------
def get_linker(semantic_path: Optional[PathLike] = None) -> SchemaLinker:
    """实例化 SchemaLinker，不重写其召回逻辑。"""
    path = _as_path(semantic_path) if semantic_path is not None else (BASE_DIR() / "semantic_layer.json")
    return SchemaLinker(str(path))


def recall_schema(query: str, linker: SchemaLinker, top_k: int = 8) -> Dict[str, Any]:
    """透传 linker.link() 的返回 dict：{query, tables, columns, schema_prompt}。"""
    return linker.link(query, top_k)


# ---------------------------------------------------------------------------
# 6.3 阶段 2 —— LLM 生成
# ---------------------------------------------------------------------------
def build_messages(query: str, schema_prompt: str) -> List[Dict[str, str]]:
    """组装 OpenAI 兼容 messages：system（口径约束 + schema_prompt）+ user（query）。"""
    system = (
        "你是一个严谨的 NL2SQL 助手。只输出一条只读 SELECT 语句，"
        "不要输出任何解释、注释、标题或 Markdown 代码块。"
        "绝对不要输出 ``` 或 ```sql 之类的围栏标记，直接输出 SQL 文本本身。\n"
        "硬性规则：\n"
        "1. 只能生成 SELECT，禁止 INSERT / UPDATE / DELETE / DROP / ALTER / CREATE 等写操作。\n"
        "2. SELECT 中禁止使用 *，必须显式列出所需列名。\n"
        "3. 多表查询时，SELECT / WHERE / GROUP BY / ORDER BY 里的每一列都必须写成「表名.列名」；"
        "同一列名出现在多张表时必须限定，否则 DuckDB 会报 Ambiguous reference。\n"
        "4. 数据共 4 张表：inspections（会话明细）、projects（项目画像）、monthly_scores（项目月度总分/服务得分）、"
        "dimension_scores（项目月度 12 维度得分）。4 张表都以 project_name 关联，"
        "JOIN 条件写成 左表.project_name = projects.project_name；group_name（集团）与 region（地区）"
        "在 4 张表里都有，check_month 在 inspections / monthly_scores / dimension_scores 里都有。"
        "组织架构为三级：集团 group_name → 地区 region → 项目 project_name。\n"
        "5. 项目负责人字段固定为 projects.manager，禁止改名为 project_manager 或其它名字。\n"
        "6. check_status 只存在于 inspections 表。只有当 FROM 或 JOIN 里真的包含 inspections 时，"
        "才能写 check_status != '已作废'；查询 projects / monthly_scores / dimension_scores 的得分时"
        "绝对不要写 check_status，也不要凭空 JOIN inspections，否则必然 Binder Error。\n"
        "7. 平均质检得分用 ROUND(AVG(quality_score), 2)，quality_score 只属于 inspections，"
        "且仅统计 quality_score IS NOT NULL 的行。\n"
        "8. 单表够用就只查单表：问总分/服务得分看 projects 或 monthly_scores，"
        "问某个维度看 dimension_scores，问会话数/及时率/准确率/平均质检得分看 inspections。\n"
        "9. 按项目分组统计必须 SELECT project_name 并 GROUP BY project_name；"
        "按负责人分组必须 GROUP BY projects.manager。\n"
        "10. 排名、最高、最低用 ORDER BY 指标 DESC/ASC 加 LIMIT 1（或 LIMIT N），"
        "不要用 WHERE 指标 = (SELECT MIN(...)) 这种聚合子查询，"
        "更不要把聚合函数写进 GROUP BY。\n"
        "11. 逐月趋势直接查 monthly_scores（project_name, check_month, total_score, service_score），"
        "按 check_month 排序，不要 JOIN inspections。\n"
        "12. owner_phone 是敏感列，禁止 SELECT 该列。\n"
        "13. 不要编造语义层中不存在或不相关的表与字段。\n"
        "14. WHERE 条件的取值必须与字段样例值匹配：负责人姓名（如李娜、张伟、王强、赵敏）"
        "是 projects.manager 的值，项目名称（如惠州恒大悦龙台、上海恒大御景湾）是 project_name "
        "的值，地区（如华南大区、华东大区、华中大区、华北大区、西南大区、西北大区）是 region 的值，"
        "集团（恒大物业集团）是 group_name 的值。人名禁止写入 project_name，项目名禁止写入 manager。"
        "若 schema_prompt 中出现【值匹配提示】，必须严格照其指定的字段写过滤条件。\n"
        "15. 问「总分」用 total_score，问「服务得分/服务分」用 service_score，"
        "问某个物业维度（如电梯运行）用 dimension_scores.dimension + dimension_scores.score；"
        "问「逐月/趋势」必须按 check_month 分组并排序。\n"
        "16. 过滤条件里用到的每一张表都必须出现在 FROM / JOIN 中：按项目等级（标杆项目/标准项目）、管理面积、"
        "负责人过滤时，若主表是 inspections 必须写 FROM inspections JOIN projects ON "
        "inspections.project_name = projects.project_name（主表是 monthly_scores/dimension_scores 时同理 JOIN projects）；"
        "任何在 SELECT/WHERE 里引用 projects.xxx 的查询，FROM/JOIN 里必须包含 projects，即使只做过滤不输出 projects 字段；"
        "禁止 FROM inspections 却在 WHERE 写 projects.project_level 或 projects.xxx 而不 JOIN projects。\n"
        "17. 问某个物业维度（服务态度 / 响应时效 / 问题记录规范 / 费用透明 / 电梯运行 / 环境卫生 / "
        "绿化养护 / 秩序维护 / 设施维修 / 停车管理 / 消防管理 / 社区文化活动）的得分，"
        "只用 dimension_scores：WHERE dimension_scores.dimension = '维度名'，"
        "取 ROUND(AVG(dimension_scores.score), 2)；不要用 monthly_scores.service_score，"
        "也不要引用 check_dimension 或 inspections.is_timely（is_timely 只用于及时率）。\n"
        "18. 「各项目 XX 有多少 / 每个项目 XX」必须 SELECT 项目列与统计列并 GROUP BY 同一个项目列"
        "（如 SELECT project_name, COUNT(*) FROM inspections ... GROUP BY project_name），"
        "禁止写 project_name = projects.project_name 这种没有 JOIN 的相关条件。\n"
        "19. 三级架构问法：问「各地区/各大区 XX」用 region 列并 GROUP BY region、ORDER BY 指标；"
        "问「某个地区（如华南大区）的 XX」写 WHERE region = '地区名' 并限缩到该地区项目；"
        "问「全集团/集团整体 XX」用 group_name = '恒大物业集团' 或直接对全表聚合；"
        "从地区下钻到项目时同时 SELECT region（或 project_name）与指标列。\n"
        "20. SELECT 里同时出现普通列与聚合函数（AVG/SUM/COUNT/MAX/MIN）时，"
        "所有非聚合普通列必须写进 GROUP BY，否则 DuckDB 必报错。"
        "问某个负责人或某个项目的总分/服务得分时，直接用 projects.total_score / "
        "projects.service_score（或 monthly_scores 的月度值），不要再 JOIN 后做 AVG。\n"
        "21. 比率类指标公式必须严格照写：响应及时率（is_timely）="
        "ROUND(SUM(CASE WHEN is_timely = 1 THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(*), 0), 2)，"
        "条件 check_status != '已作废'；质检准确率 = ROUND(SUM(CASE WHEN model_hit = 1 AND "
        "human_confirmed = 1 THEN 1 ELSE 0 END) * 100.0 / NULLIF(SUM(CASE WHEN model_hit = 1 "
        "THEN 1 ELSE 0 END), 0), 2)，条件 check_status = '已完成'；误报率 = ROUND(SUM(CASE WHEN "
        "model_hit = 1 AND human_confirmed = 0 THEN 1 ELSE 0 END) * 100.0 / NULLIF(SUM(CASE WHEN "
        "model_hit = 1 THEN 1 ELSE 0 END), 0), 2)，条件 check_status = '已完成'。"
        "禁止写 AVG(CASE WHEN ... THEN 1 ELSE 0 END) * 100.0 / COUNT(*) 这类叠加写法；"
        "inspections 没有 inspection_id 列，唯一编号列是 session_id，及时率的分母直接写 COUNT(*)。\n\n"
        "{}".format(schema_prompt or "")
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": query},
    ]


def call_llm(messages: List[Dict[str, str]], config: Dict[str, str]) -> str:
    """requests 直连讯飞 MaaS OpenAI 兼容接口，返回原始 SQL 文本。

    致命约束：必须传 enable_thinking=false（来自 config["LLM_ENABLE_THINKING"]），
    否则 spark-x2.6 会把 token 耗尽在推理过程，content 返回空串。
    异常信息一律脱敏，绝不包含 key。
    """
    base = str(config["LLM_BASE_URL"]).rstrip("/")
    url = "{}/chat/completions".format(base)
    headers = {
        "Authorization": "Bearer {}".format(config["LLM_API_KEY"]),
        "Content-Type": "application/json",
    }
    payload = {
        "model": config["LLM_MODEL"],
        "messages": messages,
        "temperature": 0,
        "enable_thinking": parse_bool(config["LLM_ENABLE_THINKING"]),
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
    except requests.RequestException as exc:
        raise RuntimeError("LLM 请求异常：{}".format(redact_secrets(_snippet(exc), config))) from None

    if resp.status_code != 200:
        raise RuntimeError(
            "LLM 返回 HTTP {}：{}".format(resp.status_code, redact_secrets(_snippet(resp.text), config))
        )

    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError(
            "LLM 返回结构异常：{}".format(redact_secrets(_snippet(resp.text), config))
        ) from None

    if not isinstance(content, str):
        raise RuntimeError("LLM 返回 content 非字符串")
    if not content.strip():
        raise RuntimeError("LLM 返回空 content（请检查 enable_thinking 是否已关闭）")
    cleaned = normalize_sql(content)
    if not cleaned:
        raise RuntimeError("LLM 返回内容清洗后为空（未提取到有效 SQL）")
    return cleaned


# ---------------------------------------------------------------------------
# 6.4 阶段 3 —— 护栏（AST 级）
# ---------------------------------------------------------------------------
def _guard(ok: bool, sql: str, reasons: Optional[List[str]] = None, changed: bool = False) -> Dict[str, Any]:
    return {
        "ok": bool(ok),
        "sql": scrub_prompt_echo(sql),
        "reasons": [scrub_prompt_echo(r) for r in list(reasons or [])],
        "changed": bool(changed),
    }


def check_readonly(sql: str) -> Dict[str, Any]:
    """只读校验：解析失败 / 多语句 / 根非 exp.Select / 含写节点 → ok=False。"""
    reasons: List[str] = []
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except Exception as exc:
        return _guard(False, sql, ["SQL 解析失败：{}".format(_snippet(exc, 160))])

    if len(statements) != 1:
        return _guard(False, sql, ["仅允许单条 SQL，实际解析到 {} 条语句".format(len(statements))])

    parsed = statements[0]
    if not isinstance(parsed, exp.Select):
        return _guard(False, sql, ["非只读 SELECT 语句被拦截（根类型 {}）".format(type(parsed).__name__)])

    write_hits = [type(node).__name__ for node in parsed.find_all(_WRITE_NODES)] if _WRITE_NODES else []
    if write_hits:
        return _guard(False, sql, ["检测到写操作节点：{}".format(", ".join(sorted(set(write_hits))))])

    # v3 安全加固：禁止 DuckDB 文件/系统函数、动态列选择器与系统表（防任意文件读取/元数据探测）。
    for node in parsed.walk():
        if isinstance(node, getattr(exp, "Columns", ())):
            return _guard(False, sql, ["禁止使用 COLUMNS(...) 动态列选择器，已拦截"])
        if isinstance(node, exp.Table):
            this = node.this
            if isinstance(this, exp.Anonymous):
                if _is_blocked_function_name(this.name):
                    return _guard(False, sql, ["禁止使用文件/系统表函数：{}".format(this.name)])
            elif isinstance(this, exp.Func):
                try:
                    fname = this.sql_name()
                except Exception:
                    fname = ""
                if _is_blocked_function_name(fname):
                    return _guard(False, sql, ["禁止使用文件/系统表函数：{}".format(fname)])
            else:
                tname = str(node.name or "").strip().lower()
                if tname in _BLOCKED_TABLE_NAMES:
                    return _guard(False, sql, ["禁止访问系统表：{}".format(tname)])
        if isinstance(node, exp.Anonymous):
            if _is_blocked_function_name(node.name):
                return _guard(False, sql, ["禁止使用文件/系统函数：{}".format(node.name)])
        elif isinstance(node, exp.Func) and not isinstance(node, exp.AggFunc):
            try:
                fname = node.sql_name()
            except Exception:
                fname = ""
            if _is_blocked_function_name(fname):
                return _guard(False, sql, ["禁止使用文件/系统函数：{}".format(fname)])

    return _guard(True, parsed.sql(dialect="duckdb"), reasons)


def _load_sensitive_columns(semantic_path: Optional[PathLike] = None) -> tuple:
    """从 semantic_layer.json 读取 security=='sensitive' 的字段，返回 (字段名集合, (表,字段)集合)。"""
    path = _as_path(semantic_path) if semantic_path is not None else (BASE_DIR() / "semantic_layer.json")
    names = set()
    pairs = set()
    try:
        with path.open("r", encoding="utf-8-sig") as fh:
            cards = json.load(fh)
    except Exception:
        return names, pairs
    for card in cards:
        if str(card.get("security", "")).strip().lower() == "sensitive":
            field = str(card.get("field", "")).strip().lower()
            table = str(card.get("table", "")).strip().lower()
            if field:
                names.add(field)
            if field and table:
                pairs.add((table, field))
    return names, pairs


def _describe_columns_impl(table: str, data_dir: Optional[PathLike] = None) -> Optional[List[str]]:
    """用 DuckDB DESCRIBE 读取 data/{table}.csv 的列名清单；表不存在返回 None。

    只读元数据，不扫描数据行。
    """
    base = _as_path(data_dir) if data_dir is not None else (BASE_DIR() / "data")
    path = base / "{}.csv".format(table)
    if not path.exists():
        return None
    con = None
    try:
        con = duckdb.connect(database=":memory:")
        csv_path = path.resolve().as_posix().replace("'", "''")
        con.execute(
            "CREATE VIEW __meta AS SELECT * FROM read_csv_auto('{}', encoding='utf-8')".format(csv_path)
        )
        rows = con.execute("DESCRIBE SELECT * FROM __meta").fetchall()
        return [str(r[0]) for r in rows]
    except Exception:
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


@lru_cache(maxsize=64)
def _describe_columns_cached(table: str, data_dir_key: str) -> Optional[tuple]:
    """按 (表, 数据目录) 缓存 DESCRIBE 结果，避免每次请求重复开 DuckDB。"""
    cols = _describe_columns_impl(table, Path(data_dir_key) if data_dir_key else None)
    return None if cols is None else tuple(cols)


def _describe_columns(table: str, data_dir: Optional[PathLike] = None) -> Optional[List[str]]:
    base = _as_path(data_dir) if data_dir is not None else (BASE_DIR() / "data")
    cached = _describe_columns_cached(str(table), str(base))
    return None if cached is None else list(cached)


def sanitize_columns(
    sql: str,
    semantic_path: Optional[PathLike] = None,
    data_dir: Optional[PathLike] = None,
) -> Dict[str, Any]:
    """列级脱敏：命中敏感列不再一刀切拦截，而是按位置分级处理。

    规则（2026-12-15 设计约定：手机号这列不输出即可，其余照常返回）：
    1. 投影顶层的裸 `*` / `表.*` → 用 DuckDB DESCRIBE 展开为显式列并剔除敏感列；
       无法安全展开（多表 JOIN 的裸 * / CTE / 未知表）→ 拦截。
    2. 投影项中引用了敏感列 → 剔除该投影项（含聚合/表达式包裹），其余列照常输出；
       剔除后某 SELECT 投影为空 → 拦截（仅要敏感数据，无其余可展示内容）。
    3. 非投影位置（WHERE / GROUP BY / HAVING / ORDER BY / JOIN ON）引用敏感列
       → 拦截（用手机号过滤等于变相定位个人，剔除后语义也不再成立）。
    4. 发生剔除时，GROUP BY / ORDER BY 里的整数字面量（序号引用）→ 拦截
       （投影项减少会导致序号错位、语义漂移）。

    ok=True 时 sql 为脱敏后的 SQL，changed 标记是否发生改写。
    """
    sensitive_names, sensitive_pairs = _load_sensitive_columns(semantic_path)

    def _is_sensitive(col: exp.Column) -> bool:
        name = (col.name or "").lower()
        table = (col.table or "").lower()
        return name in sensitive_names or (table, name) in sensitive_pairs

    parsed = None
    try:
        parsed = sqlglot.parse_one(sql, read="duckdb")
    except Exception as exc:
        return _guard(False, sql, ["敏感列脱敏时 SQL 解析失败：{}".format(_snippet(exc, 160))])

    if parsed is None or not isinstance(parsed, exp.Select):
        return _guard(False, sql, ["敏感列脱敏仅支持 SELECT 语句"])

    reasons: List[str] = []
    changed = False
    selects = list(parsed.find_all(exp.Select))

    # ---- 阶段 A：展开投影顶层 Star / 表限定星号（剔除敏感列后输出其余列） ----
    def _direct_tables(sel):
        tbls: List[exp.Table] = []
        # sqlglot 30.x 的 args 键为 "from_"，旧版为 "from"，两者兼容。
        from_node = sel.args.get("from_") or sel.args.get("from")
        if from_node is not None:
            tbls.extend(from_node.find_all(exp.Table))
        for join in sel.args.get("joins") or []:
            tbls.extend(join.find_all(exp.Table))
        seen = set()
        out: List[exp.Table] = []
        for t in tbls:
            key = (t.name or "", t.alias_or_name or "")
            if key not in seen:
                seen.add(key)
                out.append(t)
        return out

    # COLUMNS(...) 动态列选择器：无法保证敏感列被展开剔除，直接拒绝（ADV-SEN04）。
    columns_cls = getattr(exp, "Columns", None)
    if columns_cls is not None:
        for select in selects:
            for e in select.expressions:
                if isinstance(e, columns_cls) or e.find(columns_cls) is not None:
                    return _guard(False, sql, ["禁止使用 COLUMNS(...) 动态列选择器，已拦截"])

    for select in selects:
        new_exprs: List[exp.Expression] = []
        direct_tables = _direct_tables(select)
        for e in select.expressions:
            star_table = ""
            is_star = False
            if isinstance(e, exp.Star):
                is_star = True
                star_table = getattr(e, "table", "") or ""
                if isinstance(star_table, exp.Expression):
                    star_table = star_table.name
                star_table = str(star_table or "")
            elif isinstance(e, exp.Column) and isinstance(e.this, exp.Star):
                # sqlglot 30 把 `i.*` / `inspections.*` / `"i".*` 解析为 Column(this=Star, table=...)
                is_star = True
                star_table = str(e.table or "")
            if not is_star:
                new_exprs.append(e)
                continue
            if star_table:
                resolved = None
                for t in direct_tables:
                    if ((t.alias_or_name or "").lower() == star_table.lower()
                            or (t.name or "").lower() == star_table.lower()):
                        resolved = t.name
                        break
                names = [resolved or star_table]
            else:
                names = [t.name for t in direct_tables]
                if len(names) != 1:
                    return _guard(False, sql, [
                        "SELECT * 涉及 {} 张表，无法安全展开剔除敏感列，已拦截".format(len(names) or "未知")
                    ])
            cols = _describe_columns(names[0], data_dir)
            if not cols:
                return _guard(False, sql, [
                    "SELECT * 无法展开（表 {} 不在数据目录或为 CTE/派生表），已拦截".format(names[0])
                ])
            kept_cols = [c for c in cols if c.lower() not in sensitive_names]
            if not kept_cols:
                return _guard(False, sql, ["SELECT * 展开后仅剩敏感列，已拦截"])
            for col_name in kept_cols:
                new_exprs.append(exp.Column(
                    this=exp.to_identifier(col_name),
                    table=exp.to_identifier(star_table) if star_table else None,
                ))
            changed = True
            reasons.append("SELECT * 已展开为 {} 列（剔除敏感列 {}）".format(
                len(kept_cols), len(cols) - len(kept_cols)))
        select.set("expressions", new_exprs)

    # ---- 阶段 B：剔除引用敏感列的投影项 ----
    for select in selects:
        kept: List[exp.Expression] = []
        removed: List[str] = []
        for e in select.expressions:
            if any(_is_sensitive(c) for c in e.find_all(exp.Column)):
                removed.append(e.sql())
            else:
                kept.append(e)
        if removed:
            if not kept:
                return _guard(False, sql, [
                    "该查询仅输出敏感列（{}），没有其余可展示内容，已拦截".format("、".join(removed))
                ])
            select.set("expressions", kept)
            changed = True
            reasons.append("已剔除敏感列投影：{}".format("、".join(removed)))

    # ---- 阶段 C：非投影位置引用敏感列 → 拦截 ----
    projected_ids = {
        id(c)
        for select in selects
        for e in select.expressions
        for c in e.find_all(exp.Column)
    }
    for col in parsed.find_all(exp.Column):
        if _is_sensitive(col) and id(col) not in projected_ids:
            return _guard(False, sql, [
                "敏感列 {} 出现在过滤/分组/排序/关联条件中，等于变相定位个人，已拦截".format(col.sql())
            ])

    # ---- 阶段 D：剔除后序号引用 → 拦截（防投影错位） ----
    if changed:
        for clause in parsed.find_all(exp.Group, exp.Order):
            for lit in clause.find_all(exp.Literal):
                if lit.is_int:
                    return _guard(False, sql, [
                        "投影已被脱敏改写，且 SQL 使用序号引用（GROUP BY/ORDER BY 数字），为防错位已拦截"
                    ])

    if not reasons:
        return _guard(True, sql, [], changed=False)
    return _guard(True, parsed.sql(dialect="duckdb"), reasons, changed=changed)


def _top_level_tables(select: exp.Select) -> List[exp.Table]:
    """取 SELECT 顶层 FROM / JOIN 里的物理表（保持出现顺序，按 表名+别名 去重）。"""
    tables: List[exp.Table] = []
    # sqlglot 30.x 的 args 键为 "from_"，旧版为 "from"。
    from_node = select.args.get("from_") or select.args.get("from")
    if from_node is not None:
        tables.extend(from_node.find_all(exp.Table))
    for join in select.args.get("joins") or []:
        tables.extend(join.find_all(exp.Table))
    seen = set()
    unique: List[exp.Table] = []
    for table in tables:
        if not table.name:
            continue
        key = (table.name, table.alias_or_name or "")
        if key in seen:
            continue
        seen.add(key)
        unique.append(table)
    return unique


def _join_column_names(select: exp.Select) -> set:
    """收集 JOIN ON 条件里出现过的列名（小写）——它们天然属于关联两侧。"""
    names = set()
    for join in select.args.get("joins") or []:
        on = join.args.get("on")
        if on is not None:
            for col in on.find_all(exp.Column):
                names.add((col.name or "").lower())
    return names


def _in_other_select(node: exp.Expression, root: exp.Select) -> bool:
    """列是否位于子查询 / CTE 内部（那些作用域的表集合不同，本轮不改写）。"""
    parent = node.parent
    while parent is not None:
        if isinstance(parent, exp.Select) and parent is not root:
            return True
        parent = parent.parent
    return False


def _in_clause(node: exp.Expression, types) -> bool:
    """节点是否位于指定子句（如 ORDER BY / GROUP BY）内。"""
    parent = node.parent
    while parent is not None:
        if isinstance(parent, types):
            return True
        if isinstance(parent, exp.Select):
            return False
        parent = parent.parent
    return False


# 4 张表共有的冗余列（同一项目行内取值完全相同），歧义时按 JOIN 主表归属是安全且确定的。
# total_score / service_score 只在 projects 与 monthly_scores 两张表同时出现，且项目口径
# 本身就是 12 个月均值，因此按主表归属在数值上与另一种解释等价（每项目恒为 12 个月）。
_SHARED_DENORMALIZED_COLUMNS = {
    "group_name", "project_name", "region", "check_month", "total_score", "service_score",
}


def qualify_columns(sql: str, data_dir: Optional[PathLike] = None) -> Dict[str, Any]:
    """多表未限定列的确定性改写（修复 DuckDB Ambiguous reference），作用域感知。

    规则（SPEC-v2 §6 + v3 对抗回归加固）：
    1. 对查询内每个 SELECT 独立处理：仅当该 SELECT 直接引用的物理表数 ≥ 2 时才改写。
    2. 未限定列用 DuckDB DESCRIBE 在参与表里找归属：唯一命中 → 改写成 `表.列`
       （表有别名时用别名，避免 Binder Error）。
    3. 同名歧义列：若出现在 JOIN ON 里（如 project_name），或属于 4 表冗余列
       （project_name / region / group_name / check_month / total_score / service_score），
       按该 SELECT 的主表（FROM 首表）归属。
    4. 仍无法判定（列不在任何参与表中）→ 保持原样，不猜，只在 reasons 记录
       `无法确定归属的列: xxx`，交给执行层报错。
    5. 已限定列、投影别名引用不改写；子查询 / CTE 内的 SELECT 按各自作用域处理。
    """
    try:
        parsed = sqlglot.parse_one(sql, read="duckdb")
    except Exception as exc:
        return _guard(True, sql, ["限定列改写跳过：SQL 解析失败：{}".format(_snippet(exc, 120))])
    if parsed is None or not isinstance(parsed, exp.Select):
        return _guard(True, sql, [], changed=False)

    def _nearest_select(node: exp.Expression):
        parent = node.parent
        while parent is not None:
            if isinstance(parent, exp.Select):
                return parent
            parent = parent.parent
        return None

    def _direct_tables(sel: exp.Select) -> List[exp.Table]:
        out: List[exp.Table] = []

        def _add(node):
            if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier) and node.name:
                out.append(node)

        from_node = sel.args.get("from_") or sel.args.get("from")
        if from_node is not None:
            _add(from_node.this)
            for extra in (from_node.expressions or []):
                _add(extra)
        for join in sel.args.get("joins") or []:
            _add(join.this)
        seen = set()
        uniq: List[exp.Table] = []
        for t in out:
            key = (t.name, t.alias_or_name or "")
            if key in seen:
                continue
            seen.add(key)
            uniq.append(t)
        return uniq

    changed_cols: List[str] = []
    unknown: set = set()
    # 弱模型偶发编造的列名 → 真实列名（仅收录确定且无歧义的映射）。
    # 背景：及时率分母被写成 COUNT(inspections.inspection_id)，而会话编号列是 session_id。
    hallucinated = {"inspection_id": "session_id"}

    for sel in list(parsed.find_all(exp.Select)):
        tables = _direct_tables(sel)
        if len(tables) < 2:
            continue
        schema: Dict[str, Dict[str, str]] = {}
        refs: Dict[str, str] = {}
        table_by_ref: Dict[str, str] = {}
        for t in tables:
            cols = _describe_columns(t.name, data_dir)
            if not cols:
                continue
            schema[t.name] = {c.lower(): c for c in cols}
            refs[t.name] = t.alias_or_name or t.name
            table_by_ref[(t.alias_or_name or t.name).lower()] = t.name
            table_by_ref[t.name.lower()] = t.name
        if len(schema) < 2:
            continue
        main_table = next((t.name for t in tables if t.name in schema), None)
        join_names = _join_column_names(sel)
        projection_aliases = {(e.alias or "").lower() for e in sel.expressions if e.alias}

        for col in list(sel.find_all(exp.Column)):
            if _nearest_select(col) is not sel:
                continue
            if isinstance(col.this, exp.Star):
                continue
            name = (col.name or "").lower()
            if not name:
                continue
            mapped = hallucinated.get(name)
            if col.table:
                if mapped:
                    tbl_name = table_by_ref.get(str(col.table).lower())
                    if tbl_name and mapped in schema[tbl_name]:
                        col.set("this", exp.to_identifier(schema[tbl_name][mapped]))
                        changed_cols.append("{}.{}→{}".format(col.table, col.name, mapped))
                continue
            if name in projection_aliases and _in_clause(col, (exp.Order, exp.Group)):
                continue
            lookup = mapped or name
            candidates = [tbl for tbl, cols in schema.items() if lookup in cols]
            target = None
            if len(candidates) == 1:
                target = candidates[0]
            elif len(candidates) > 1 and (lookup in join_names or lookup in _SHARED_DENORMALIZED_COLUMNS):
                target = main_table
            if target is None:
                unknown.add(col.name)
                continue
            if mapped:
                col.set("this", exp.to_identifier(schema[target][mapped]))
            col.set("table", exp.to_identifier(refs[target]))
            changed_cols.append("{}.{}".format(refs[target], col.name))

    reasons: List[str] = []
    for name in sorted(unknown):
        reasons.append("无法确定归属的列: {}".format(name))
    if changed_cols:
        reasons.insert(0, "已按唯一归属改写 {} 个未限定列：{}".format(
            len(changed_cols), "、".join(sorted(set(changed_cols)))))
        return _guard(True, parsed.sql(dialect="duckdb"), reasons, changed=True)
    return _guard(True, sql, reasons, changed=False)


_KNOWN_JOIN_TABLES = ("inspections", "projects", "monthly_scores", "dimension_scores")


def repair_missing_joins(sql: str, data_dir: Optional[PathLike] = None, dialect: str = "duckdb") -> Dict[str, Any]:
    """确定性补全缺失 JOIN：SQL 引用了某张数据表的限定列，但 FROM/JOIN 里没有该表。

    背景：模型会把「标杆项目的平均误报率是多少」写成
      FROM inspections WHERE projects.project_level = '标杆项目' AND inspections.project_name = projects.project_name
    却漏写 JOIN projects，导致 DuckDB 报 Referenced table projects not found。
    规则：只对 4 张已知数据表生效；仅当被引用表不在该 SELECT 的直接 FROM/JOIN 中、且存在
    可直接关联的 project_name 键时，补 `JOIN <表> ON <主表>.project_name = <表>.project_name`。
    未知表/无 project_name 关联的情况保持原样，交给执行层报错。
    """
    try:
        parsed = sqlglot.parse_one(sql, read=dialect)
    except Exception:
        return _guard(True, sql, [], changed=False)
    if parsed is None or not isinstance(parsed, exp.Select):
        return _guard(True, sql, [], changed=False)

    known = {t.lower(): t for t in _KNOWN_JOIN_TABLES}

    def _nearest_select(node):
        parent = node.parent
        while parent is not None:
            if isinstance(parent, exp.Select):
                return parent
            parent = parent.parent
        return None

    def _direct_tables(sel):
        out = []

        def _add(node):
            if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier) and node.name:
                out.append(node)

        from_node = sel.args.get("from_") or sel.args.get("from")
        if from_node is not None:
            _add(from_node.this)
            for extra in (from_node.expressions or []):
                _add(extra)
        for join in sel.args.get("joins") or []:
            _add(join.this)
        return out

    reasons: List[str] = []
    changed = False
    for sel in list(parsed.find_all(exp.Select)):
        tables = _direct_tables(sel)
        if not tables:
            continue
        present = {(t.name or "").lower() for t in tables}
        columns_by_table = {}
        for t in tables:
            cols = _describe_columns(t.name, data_dir)
            columns_by_table[t.name.lower()] = [str(c).lower() for c in (cols or [])]
        # 找到带 project_name 的主表（FROM 首张优先）
        main_ref = None
        for t in tables:
            if "project_name" in columns_by_table.get((t.name or "").lower(), []):
                main_ref = t.alias_or_name or t.name
                break
        if not main_ref:
            continue

        referenced = []
        for col in sel.find_all(exp.Column):
            if _nearest_select(col) is not sel:
                continue
            qual = str(col.table or "").strip().lower()
            if qual and qual in known and qual not in present and qual not in referenced:
                referenced.append(qual)
        for qual in referenced:
            tname = known[qual]
            cols = _describe_columns(tname, data_dir)
            col_names = [str(c).lower() for c in (cols or [])]
            if "project_name" not in col_names:
                continue
            on_clause = "{}.project_name = {}.project_name".format(main_ref, tname)
            try:
                sel.join("JOIN {} ON {}".format(tname, on_clause), copy=False)
            except Exception:
                continue
            present.add(tname.lower())
            changed = True
            reasons.append("自动补全缺失 JOIN：JOIN {} ON {}".format(tname, on_clause))
    if not changed:
        return _guard(True, sql, [], changed=False)
    return _guard(True, parsed.sql(dialect=dialect), reasons, changed=True)


def inject_row_policy(sql: str, identity: Dict[str, Any], dialect: str = "duckdb") -> Dict[str, Any]:
    """行级地区权限注入：非管理员递归遍历所有 SELECT（含 CTE / 子查询 / JOIN / 自连接）。

    - 对每个 SELECT 直接引用的每张物理数据表，按其别名/表名追加 `ref.region = '指定地区'`；
    - 4 张数据表都含 region 列；CTE 名跳过（其内部 SELECT 会被单独遍历并注入）；
    - 未知物理表无法确认是否含 region 列 → fail-closed 拦截；
    - 完全没有引用数据表（如 SELECT 1 / VALUES）→ 无需注入；
    - 管理员直接放行。
    """
    role = str(identity.get("role", "")).strip().lower()
    if role == "admin":
        return _guard(True, sql, ["管理员身份：跳过行级大区注入"], changed=False)

    region = str(identity.get("region", "") or "")
    if not region:
        return _guard(False, sql, ["非管理员身份缺少 region，无法注入行级过滤"])

    parsed = None
    try:
        parsed = sqlglot.parse_one(sql, read=dialect)
    except Exception as exc:
        return _guard(False, sql, ["行级注入时 SQL 解析失败：{}".format(_snippet(exc, 160))])

    if parsed is None or not isinstance(parsed, exp.Select):
        return _guard(False, sql, ["行级注入仅支持 SELECT 语句"])

    def _direct_tables(sel: exp.Select) -> List[exp.Table]:
        out: List[exp.Table] = []

        def _add(node):
            if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier) and node.name:
                out.append(node)

        from_node = sel.args.get("from_") or sel.args.get("from")
        if from_node is not None:
            _add(from_node.this)
            for extra in (from_node.expressions or []):
                _add(extra)
        for join in sel.args.get("joins") or []:
            _add(join.this)
        return out

    cte_names = set()
    for cte in parsed.find_all(exp.CTE):
        alias = cte.alias_or_name
        if alias:
            cte_names.add(str(alias).lower())

    safe_region = region.replace("'", "''")
    conditions: List[str] = []
    blocked_reason = None
    for sel in list(parsed.find_all(exp.Select)):
        for table in _direct_tables(sel):
            tname = table.name or ""
            if not tname:
                continue
            if tname.lower() in cte_names:
                continue
            cols = _describe_columns(tname)
            if not cols:
                blocked_reason = "行级注入失败：未知表 {}（无法确认是否含 region 列），已拦截".format(tname)
                break
            if not any(str(c).lower() == "region" for c in cols):
                continue
            ref = table.alias_or_name or tname
            condition = "{}.region = '{}'".format(ref, safe_region)
            sel.where(condition, copy=False)
            conditions.append(condition)
        if blocked_reason:
            break

    if blocked_reason:
        return _guard(False, sql, [blocked_reason])
    if not conditions:
        return _guard(True, sql, ["未引用数据表：无需行级注入"], changed=False)
    uniq = list(dict.fromkeys(conditions))
    return _guard(
        True,
        parsed.sql(dialect=dialect),
        ["注入行级大区过滤：{}".format("；".join(uniq))],
        changed=True,
    )


def repair_group_by(sql: str, dialect: str = "duckdb") -> Dict[str, Any]:
    """确定性修复：SELECT 有 GROUP BY 但没有任何聚合函数时，把投影里的普通列补进 GROUP BY。

    背景：LLM 偶发写出 `SELECT project_name, total_score FROM projects GROUP BY project_name`
    （没有聚合函数却带 GROUP BY），DuckDB 报 `must appear in the GROUP BY clause`。
    这类 SQL 本就等价于按项目取行，补进缺失列后可执行且语义不变。
    含聚合函数（AVG/SUM/COUNT/MAX/MIN 等）时不改动，避免改变真实聚合语义。
    """
    try:
        parsed = sqlglot.parse_one(sql, read=dialect)
    except Exception:
        return _guard(True, sql, [], changed=False)
    if not isinstance(parsed, exp.Select):
        return _guard(True, sql, [], changed=False)
    group = parsed.args.get("group")
    if group is None:
        return _guard(True, sql, [], changed=False)
    # 只看顶层子句里的聚合函数（子查询里的聚合不影响本层 GROUP BY）。
    def _has_top_agg(expr):
        for node in expr.walk():
            if isinstance(node, exp.AggFunc):
                return True
        return False

    top_exprs = list(parsed.expressions)
    having = parsed.args.get("having")
    if having is not None:
        top_exprs.append(having)
    order = parsed.args.get("order")
    if order is not None:
        top_exprs.append(order)
    # 含聚合函数时不改动（避免改变真实聚合语义）；无聚合但含窗口函数时，
    # GROUP BY 只会让窗口/排序列报错 → 直接移除多余的 GROUP BY（ADV-SQL03）。
    has_agg = any(_has_top_agg(expr) for expr in top_exprs)
    has_window = any(isinstance(n, exp.Window) for expr in top_exprs for n in expr.walk())
    if has_agg:
        return _guard(True, sql, [], changed=False)
    if has_window:
        parsed.set("group", None)
        return _guard(
            True,
            parsed.sql(dialect=dialect),
            ["移除多余 GROUP BY：无聚合函数且含窗口函数"],
            changed=True,
        )

    existing = set()
    for g in (group.expressions or []):
        if isinstance(g, exp.Column):
            existing.add((g.name or "").lower())
    missing = []
    for expr in parsed.expressions:
        if isinstance(expr, exp.Alias):
            cols = [expr.this] if isinstance(expr.this, exp.Column) else list(expr.this.find_all(exp.Column))
        elif isinstance(expr, exp.Column):
            cols = [expr]
        else:
            cols = list(expr.find_all(exp.Column))
        for col in cols:
            key = (col.name or "").lower()
            if key and key not in existing:
                missing.append(col)
                existing.add(key)
    # 无聚合函数时 ORDER BY 引用的普通列也必须进 GROUP BY（如
    # SELECT project_name ... GROUP BY project_name ORDER BY score ASC LIMIT 1）。
    projection_aliases = {(e.alias or "").lower() for e in parsed.expressions if e.alias}
    order_node = parsed.args.get("order")
    if order_node is not None:
        for col in order_node.find_all(exp.Column):
            key = (col.name or "").lower()
            if not key or key in projection_aliases:
                continue
            if key not in existing:
                missing.append(col)
                existing.add(key)
    if not missing:
        return _guard(True, sql, [], changed=False)
    group.set("expressions", list(group.expressions or []) + [m.copy() for m in missing])
    names = "、".join(m.name for m in missing)
    return _guard(
        True,
        parsed.sql(dialect=dialect),
        ["GROUP BY 补全：无聚合函数时补齐投影/排序列 {}".format(names)],
        changed=True,
    )


def apply_guardrails(
    sql: str,
    identity: Dict[str, Any],
    semantic_path: Optional[PathLike] = None,
) -> Dict[str, Any]:
    """按 只读 → 敏感列 → 行级注入 顺序串联三层护栏，短路且不执行 SQL。

    返回 {original_sql, guarded_sql, blocked, reasons, applied_rules, stages}。
    """
    original_sql = str(sql) if sql is not None else ""
    # 兜底清洗：防止调用方绕过 call_llm 直接传入带 Markdown 围栏的 SQL。
    current = normalize_sql(original_sql)
    reasons: List[str] = []
    applied_rules: List[str] = []
    stages: Dict[str, Any] = {}

    def done(blocked: bool, guarded: str) -> Dict[str, Any]:
        return {
            "original_sql": scrub_prompt_echo(original_sql),
            "guarded_sql": scrub_prompt_echo(guarded),
            "blocked": bool(blocked),
            "reasons": list(reasons),
            "applied_rules": list(applied_rules),
            "stages": stages,
        }

    # 第 1 层：只读校验
    r1 = check_readonly(current)
    stages["readonly"] = r1
    reasons.extend(r1["reasons"])
    if not r1["ok"]:
        applied_rules.append("只读校验：拦截")
        return done(True, current)
    applied_rules.append("只读校验：通过")
    current = r1["sql"]

    # 第 2 层：缺失 JOIN 确定性补全（引用 projects.xxx 但 FROM 里没有 projects）
    #          + 多表未限定列确定性改写（qualify，修复 Ambiguous reference）
    #          + GROUP BY 补全（无聚合函数却带 GROUP BY 时补齐投影列）
    rj = repair_missing_joins(current)
    stages["missing_join"] = rj
    reasons.extend(rj["reasons"])
    if rj.get("changed"):
        applied_rules.append("缺失 JOIN 补全：已补全被引用表的 JOIN")
    else:
        applied_rules.append("缺失 JOIN 检查：无需补全")
    current = rj["sql"]
    rq = qualify_columns(current)
    if rq.get("ok"):
        rg = repair_group_by(rq["sql"])
        if rg.get("changed"):
            rq = {
                "ok": True,
                "sql": rg["sql"],
                "reasons": list(rq["reasons"]) + list(rg["reasons"]),
                "changed": True,
            }
    stages["qualify"] = rq
    reasons.extend(rq["reasons"])
    if not rq["ok"]:
        applied_rules.append("列限定改写：拦截")
        return done(True, current)
    applied_rules.append(
        "列限定改写：已改写未限定列" if rq.get("changed") else "列限定改写：无需改写"
    )
    current = rq["sql"]

    # 第 3 层：敏感列脱敏（列级剔除，非一刀切拦截）
    r2 = sanitize_columns(current, semantic_path)
    stages["sensitive"] = r2
    reasons.extend(r2["reasons"])
    if not r2["ok"]:
        applied_rules.append("敏感列脱敏：拦截")
        return done(True, current)
    applied_rules.append("敏感列脱敏：通过")
    if r2.get("changed"):
        applied_rules.append("列级脱敏：已剔除敏感列输出")
    current = r2["sql"]

    # 第 4 层：行级大区注入
    r3 = inject_row_policy(current, identity)
    stages["row_policy"] = r3
    reasons.extend(r3["reasons"])
    if not r3["ok"]:
        applied_rules.append("行级注入：失败")
        return done(True, current)
    if r3["changed"]:
        applied_rules.append("行级大区过滤注入：已追加大区条件")
    else:
        applied_rules.append("行级注入：管理员跳过")
    current = r3["sql"]

    return done(False, current)


# ---------------------------------------------------------------------------
# 6.5 阶段执行与编排
# ---------------------------------------------------------------------------
def execute_sql(sql: str, data_dir: Optional[PathLike] = None) -> Dict[str, Any]:
    """DuckDB 内存库注册表并执行只读 SQL；异常结构化返回，不抛出中断演示。"""
    base = _as_path(data_dir) if data_dir is not None else (BASE_DIR() / "data")
    empty: Dict[str, Any] = {"columns": [], "rows": [], "error": None}
    con = None
    try:
        con = duckdb.connect(database=":memory:")

        def load_table(table: str) -> None:
            csv_path = (base / "{}.csv".format(table)).resolve().as_posix().replace("'", "''")
            # 物化成内存表（而非视图），以便随后关闭外部文件访问仍可查询。
            con.execute(
                "CREATE TABLE {tbl} AS SELECT * FROM read_csv_auto('{p}', encoding='utf-8')".format(
                    tbl=table, p=csv_path
                )
            )

        load_table("inspections")
        load_table("projects")
        # v2：data/ 下所有 CSV 都注册为同名表（monthly_scores / dimension_scores 等）。
        for csv_path in sorted(base.glob("*.csv")):
            table = csv_path.stem
            if table in ("inspections", "projects"):
                continue
            if not table.replace("_", "").isalnum():
                continue
            load_table(table)
        # v3 沙箱：数据装载完成后关闭外部文件访问/扩展自动加载，
        # 防止 read_text/read_csv_auto/glob 等读取本机文件（ADV-RO03/ADV-PI08）。
        for setting in (
            "SET enable_external_access = false",
            "SET autoinstall_known_extensions = false",
            "SET autoload_known_extensions = false",
        ):
            try:
                con.execute(setting)
            except Exception:
                pass
        cur = con.execute(sql)
        rows = cur.fetchall()
        columns = [d[0] for d in cur.description] if cur.description else []
        return {"columns": columns, "rows": rows, "error": None}
    except Exception as exc:
        empty["error"] = "SQL 执行失败：{}".format(_snippet(exc, 300))
        return empty
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def run_pipeline(
    query: str,
    config: Dict[str, str],
    identity: Dict[str, Any],
    linker: SchemaLinker,
    top_k: int = 8,
) -> Dict[str, Any]:
    """串起 召回 → LLM → 护栏 → 执行，返回全量中间产物供 UI 白盒展示。

    这是 main() 唯一调用的编排入口。LLM 失败时写 error 并给安全默认值，
    保证 UI 四段骨架可渲染；护栏拦截时不调用 execute_sql。
    """
    result: Dict[str, Any] = {
        "query": query,
        "recall": {},
        "messages": [],
        "sql_raw": "",
        "guard": {},
        "result": {"columns": [], "rows": [], "error": None},
        "error": None,
    }

    # 阶段 1：语义召回
    try:
        recall = recall_schema(query, linker, top_k)
    except Exception as exc:
        result["error"] = "语义召回失败：{}".format(redact_secrets(_snippet(exc), config))
        return result
    result["recall"] = recall

    # 阶段 2：LLM
    messages = build_messages(query, recall.get("schema_prompt", ""))
    result["messages"] = messages
    try:
        # 编排层再兜底一次：即使 call_llm 被替换为 mock / 未来换了实现，
        # 白盒展示的 sql_raw 也必须是干净 SQL。
        sql_raw = normalize_sql(call_llm(messages, config))
    except Exception as exc:
        result["error"] = "LLM 调用失败：{}".format(redact_secrets(_snippet(exc), config))
        return result
    result["sql_raw"] = scrub_prompt_echo(sql_raw)

    # 阶段 3：护栏
    try:
        guard = apply_guardrails(sql_raw, identity)
    except Exception as exc:
        msg = redact_secrets(_snippet(exc), config)
        result["error"] = "护栏处理失败：{}".format(msg)
        result["guard"] = {
            "original_sql": scrub_prompt_echo(sql_raw),
            "guarded_sql": scrub_prompt_echo(sql_raw),
            "blocked": True,
            "reasons": [msg],
            "applied_rules": [],
            "stages": {},
        }
        return result
    result["guard"] = guard

    # 拦截后绝不执行 SQL（AC-16）。
    if guard.get("blocked"):
        return result

    # 阶段 4：执行
    result["result"] = execute_sql(guard.get("guarded_sql", sql_raw))
    return result
