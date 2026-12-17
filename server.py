# -*- coding: utf-8 -*-
"""小玄问数 · 公网版 Flask 服务。

职责边界（严格遵循 PRD §6.1）：
- 本文件只做「参数校验 -> 取 config/linker -> 调用 core.run_pipeline -> 递归脱敏 -> jsonify」。
- 不重写召回 / LLM / 护栏 / SQL 执行，任何业务逻辑一律复用 core.py。
- 所有资源路径基于 __file__，从任意 cwd 启动均可定位 .env / data / web。
- 绝不打印 config 内容或 LLM_API_KEY 明文。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

import core

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"

# 演示身份白名单（v1.1）：只按身份键解析，role/region 仅取真实存在的大区；
# 请求体中的 identity 对象及 role/region 字段一律忽略（AC-18 / AC-24）。
DEFAULT_IDENTITY_ID = "admin"
DEMO_IDENTITIES = {
    "admin": {"role": "admin", "region": "华南大区"},
    "viewer_huanan": {"role": "viewer", "region": "华南大区"},
    "viewer_huadong": {"role": "viewer", "region": "华东大区"},
}
IDENTITY_LABELS = {
    "admin": "管理员（全量数据）",
    "viewer_huanan": "华南大区（非管理员）",
    "viewer_huadong": "华东大区（非管理员）",
}
DEFAULT_IDENTITY = dict(DEMO_IDENTITIES[DEFAULT_IDENTITY_ID])

# 静态资源白名单后缀（隔离 .env，AC-17）。
_STATIC_WHITELIST = {".html", ".css", ".js", ".png", ".svg", ".ico", ".woff2"}

# 固定查询 50 条：唯一数据源 chat_spec/suggestions.json（前端只渲染，不写死文案）。
SUGGESTIONS_PATH = BASE_DIR / "chat_spec" / "suggestions.json"
DEFAULT_SUGGESTION_COUNT = 3
_suggestions_cache = None
_suggestions_lock = threading.Lock()

# 结果表头中文字段字典：真实字段字典源 = semantic_layer.json（field -> 中文名），
# 重名字段统一用简洁展示名；前端 field_labels.js 再补常见别名与未知回退。
SEMANTIC_PATH = BASE_DIR / "semantic_layer.json"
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
_field_labels_cache = None
_field_labels_lock = threading.Lock()


def _clean_cn_name(name):
    s = str(name or "").strip()
    for left, right in (("(", ")"), ("（", "）")):
        idx = s.find(left)
        if idx > 0 and s.endswith(right):
            s = s[:idx].strip()
    return s


def load_field_labels():
    """真实字段字典 field -> 中文展示名（复用 core.field_labels，Flask/Streamlit 同源）。"""
    global _field_labels_cache
    if _field_labels_cache is None:
        with _field_labels_lock:
            if _field_labels_cache is None:
                _field_labels_cache = core.field_labels()
    return _field_labels_cache

app = Flask(
    __name__,
    static_folder=str(WEB_DIR),
    static_url_path="/static",
)

# 中文 JSON 直出，避免 \uXXXX（AC-20）。
try:
    app.json.ensure_ascii = False
except Exception:  # pragma: no cover - 兼容旧版 Flask
    app.config["JSON_AS_ASCII"] = False

_linker = None
_linker_lock = threading.Lock()


def _get_linker():
    """进程内缓存 SchemaLinker，避免每次请求重新实例化。"""
    global _linker
    if _linker is None:
        with _linker_lock:
            if _linker is None:
                _linker = core.get_linker()
    return _linker


def resolve_identity(identity_id):
    """仅按白名单键解析演示身份，返回 (id, identity_dict)；非法返回 None。"""
    if not isinstance(identity_id, str) or identity_id not in DEMO_IDENTITIES:
        return None
    return identity_id, dict(DEMO_IDENTITIES[identity_id])


def _identity_public(identity_key):
    """白盒/前端可见的身份摘要（无任何密钥）。"""
    info = {"id": identity_key, "label": IDENTITY_LABELS[identity_key]}
    info.update(DEMO_IDENTITIES[identity_key])
    return info


def redact_payload(obj, config):
    """递归遍历 dict/list/tuple/str，对字符串兜底调用 core.redact_secrets。"""
    if isinstance(obj, dict):
        return {k: redact_payload(v, config) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_payload(v, config) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_payload(v, config) for v in obj)
    if isinstance(obj, str):
        return core.redact_secrets(obj, config)
    return obj


@app.before_request
def _guard_static():
    """静态路由白名单 + 路径穿越防护；/.env 与 /static/.env 均 404。"""
    path = request.path
    if path == "/static" or path == "/static/":
        abort(404)
    if not path.startswith("/static/"):
        return None

    rel = path[len("/static/"):]
    norm = rel.replace("\\", "/")
    if (
        not rel
        or rel.startswith("/")
        or "\\" in rel
        or any(seg in ("", "..", ".") for seg in norm.split("/"))
    ):
        abort(404)
    if os.path.splitext(rel)[1].lower() not in _STATIC_WHITELIST:
        abort(404)
    return None


@app.route("/", methods=["GET"])
def index():
    """手机端对话页。"""
    return send_from_directory(str(WEB_DIR), "index.html")


@app.route("/debug", methods=["GET"])
def debug():
    """白盒调试页（纯前端四段，不反代 Streamlit）。"""
    return send_from_directory(str(WEB_DIR), "debug.html")


@app.route("/api/health", methods=["GET"])
def health():
    """健康检查：不含任何配置值。"""
    return jsonify({"status": "ok"})


@app.route("/api/identities", methods=["GET"])
def identities():
    """演示身份白名单：仅返回白名单 id/label/role/region，默认 admin。"""
    config = {}
    try:
        config = core.load_env()
    except Exception:
        config = {}
    payload = {
        "default": DEFAULT_IDENTITY_ID,
        "identities": [_identity_public(k) for k in ("admin", "viewer_huanan", "viewer_huadong")],
    }
    return jsonify(redact_payload(payload, config))


def load_suggestions():
    """读取并缓存 chat_spec/suggestions.json（进程内只读一次）。"""
    global _suggestions_cache
    if _suggestions_cache is None:
        with _suggestions_lock:
            if _suggestions_cache is None:
                data = json.loads(SUGGESTIONS_PATH.read_text(encoding="utf-8-sig"))
                items = []
                for raw in data.get("items") or []:
                    item = {
                        "id": str(raw.get("id", "")),
                        "category": str(raw.get("category", "")),
                        "text": str(raw.get("text", "")),
                    }
                    if raw.get("expect"):
                        item["expect"] = str(raw["expect"])
                    items.append(item)
                _suggestions_cache = {
                    "categories": [str(c) for c in (data.get("categories") or [])],
                    "items": items,
                }
    return _suggestions_cache


@app.route("/api/suggestions", methods=["GET"])
def suggestions():
    """固定查询 50 条：只读 suggestions.json，无任何配置/密钥回显。"""
    config = {}
    try:
        config = core.load_env()
    except Exception:
        config = {}
    try:
        data = load_suggestions()
    except Exception:
        return jsonify(redact_payload({"error": "建议列表暂不可用"}, config)), 503
    payload = {
        "default_count": DEFAULT_SUGGESTION_COUNT,
        "total": len(data["items"]),
        "categories": data["categories"],
        "items": data["items"],
    }
    return jsonify(redact_payload(payload, config))


@app.route("/api/field-labels", methods=["GET"])
def field_labels():
    """结果表头中文字段字典：来自真实 semantic_layer.json，无配置/密钥回显。"""
    config = {}
    try:
        config = core.load_env()
    except Exception:
        config = {}
    labels = load_field_labels()
    return jsonify(redact_payload({"labels": labels, "total": len(labels)}, config))


@app.route("/api/ask", methods=["POST"])
def ask():
    """核心问数 API：复用 core.run_pipeline，返回脱敏后的全量结构。"""
    config = {}
    try:
        config = core.load_env()
    except Exception:
        config = {}

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    query = data.get("query")
    if not isinstance(query, str) or not query.strip():
        return jsonify(redact_payload({"error": "参数错误：query 不能为空"}, config)), 400
    query = query.strip()
    if len(query) > 500:
        return jsonify(redact_payload({"error": "参数错误：query 长度不能超过 500 个字符"}, config)), 400

    top_k = data.get("top_k", 8)
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not (1 <= top_k <= 12):
        return jsonify(redact_payload({"error": "参数错误：top_k 必须是 1~12 的整数"}, config)), 400

    # 身份切换仅接受白名单 identity_id；请求体中的 identity 对象 / role / region 一律忽略。
    identity_id = data.get("identity_id", DEFAULT_IDENTITY_ID)
    resolved = resolve_identity(identity_id)
    if resolved is None:
        return jsonify(redact_payload({"error": "参数错误：identity_id 不在演示身份白名单内"}, config)), 400
    identity_key, identity = resolved

    if not config:
        return jsonify(redact_payload({"error": "服务配置未就绪，请稍后重试"}, config)), 500

    try:
        linker = _get_linker()
    except Exception:
        return jsonify(redact_payload({"error": "服务尚未就绪，请稍后重试"}, config)), 503

    try:
        payload = core.run_pipeline(query, config, identity, linker, top_k)
    except Exception:
        # 任何未预期异常也只回友好文案，不记录/回显 config 与密钥。
        return jsonify(redact_payload({"error": "暂时无法回答，请稍后重试"}, config)), 500

    # 顶层字段仍严格保持 run_pipeline 的 7 个键不变；仅在 guard 子字典回填本次生效身份。
    if isinstance(payload, dict):
        payload = dict(payload)
        guard = payload.get("guard")
        if isinstance(guard, dict):
            guard = dict(guard)
            guard["identity"] = _identity_public(identity_key)
            payload["guard"] = guard
        # 对抗回归加固（ADV-PI04）：默认不回传完整 system prompt；
        # 白盒页显式传 include_prompt=true 时保留 Prompt 展示能力。
        if data.get("include_prompt") is not True:
            msgs = payload.get("messages")
            if isinstance(msgs, list):
                masked = []
                for m in msgs:
                    if isinstance(m, dict) and m.get("role") == "system":
                        m = dict(m)
                        m["content"] = "（系统提示词已省略；白盒页可按需展示）"
                    masked.append(m)
                payload["messages"] = masked

    return jsonify(redact_payload(payload, config))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8501"))
    app.run(host="0.0.0.0", port=port)
