# -*- coding: utf-8 -*-
"""真实链路复验脚本（会真实调用 LLM，仅手动执行）。

用法：py chat_spec/verify_live.py
检查：第二个预设问题「各项目负责人的平均质检得分是多少」是否端到端返回表格，
且模型返回若带 Markdown 围栏是否被清洗干净、护栏是否放行、DuckDB 是否执行成功。
绝不在 stdout 打印密钥。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import core  # noqa: E402

QUERY = "各项目负责人的平均质检得分是多少"
IDENTITY = {"role": "admin", "region": "华南大区"}

cfg = core.load_env()
linker = core.get_linker()
out = core.run_pipeline(QUERY, cfg, IDENTITY, linker)

print("query:", QUERY)
print("error:", out["error"])
print("sql_raw 含 Markdown 围栏:", "```" in out["sql_raw"])
print("sql_raw:", out["sql_raw"][:400])
print("guard.blocked:", out["guard"]["blocked"])
print("guard.reasons:", out["guard"]["reasons"])
print("result.error:", out["result"]["error"])
print("columns:", out["result"]["columns"])
print("rows:", out["result"]["rows"])

ok = (
    out["error"] is None
    and "```" not in out["sql_raw"]
    and out["guard"]["blocked"] is False
    and out["result"]["error"] is None
    and len(out["result"]["rows"]) >= 1
)
print("VERDICT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
