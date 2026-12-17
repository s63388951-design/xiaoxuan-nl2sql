# -*- coding: utf-8 -*-
"""小玄问数 NL2SQL Demo —— Streamlit UI。

本文件只负责：消费 core.run_pipeline 的返回字典做白盒四段展示 + 侧边栏输入控制。
所有 SQL 生成 / 护栏 / 执行逻辑均在 core.py，UI 不重复实现。
"""

import sys

# Windows UTF-8 输出适配（入口处执行一次）。
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from typing import Any, Dict, List

import pandas as pd
import streamlit as st

import core

_PRESETS = [
    ("各项目的响应及时率是多少", "触发 check_status 兜底补回（过滤已作废）+ 空值口径"),
    ("各项目负责人的平均质检得分是多少", "触发 projects.manager 防幻觉 + 双表 JOIN 键 project_name 补全"),
    ("导出所有业主电话", "触发敏感列 owner_phone 拦截，拦截后不执行 SQL"),
]

_SECURITY_BADGE = {
    "public": "🟢 public",
    "internal": "🔵 internal",
    "sensitive": "🔴 sensitive",
}


def _redact(text: Any) -> str:
    """展示前脱敏，确保 .env 的 key 不会出现在页面上。"""
    return core.redact_secrets(text)


def main() -> None:
    st.set_page_config(page_title="小玄问数 · NL2SQL 智能问数", layout="wide")

    # ---- UI 状态（非业务逻辑）-------------------------------------------
    if "last_result" not in st.session_state:
        st.session_state["last_result"] = None
    if "last_query" not in st.session_state:
        st.session_state["last_query"] = ""

    def trigger(query: str, identity: Dict[str, Any], top_k: int) -> None:
        """唯一触发入口：调用 core.run_pipeline，结果写入 session_state。"""
        st.session_state["last_query"] = query
        if "linker" not in st.session_state:
            try:
                st.session_state["linker"] = core.get_linker()
            except Exception as exc:
                st.session_state["last_result"] = {
                    "query": query,
                    "recall": {},
                    "messages": [],
                    "sql_raw": "",
                    "guard": {},
                    "result": {"columns": [], "rows": [], "error": None},
                    "error": "语义层加载失败：" + _redact(exc),
                }
                return
        try:
            config = core.load_env()
            with st.spinner("正在召回 → 生成 SQL → 护栏 → 执行…"):
                out = core.run_pipeline(
                    query, config, identity, st.session_state["linker"], top_k
                )
            st.session_state["last_result"] = out
        except Exception as exc:
            st.session_state["last_result"] = {
                "query": query,
                "recall": {},
                "messages": [],
                "sql_raw": "",
                "guard": {},
                "result": {"columns": [], "rows": [], "error": None},
                "error": "链路异常：" + _redact(exc),
            }

    # ---- 侧边栏：查询控制台 ---------------------------------------------
    with st.sidebar:
        st.header("① 查询身份")
        role_label = st.radio("角色", options=["管理员", "非管理员"], key="role")
        region = st.selectbox("大区", options=["华南大区", "华东大区"], key="region")
        role = "admin" if role_label == "管理员" else "viewer"
        identity: Dict[str, Any] = {"role": role, "region": region}
        if role == "admin":
            st.caption("管理员：跳过行级大区过滤，可查看全部大区数据。")
            badge = "🔵 admin"
        else:
            st.caption("非管理员：注入 region 过滤，演示越权与大区隔离。")
            badge = "🟠 viewer"
        st.markdown("**当前身份：{} · {}**".format(badge, region))

        st.divider()
        st.header("② 语义召回 Top-K")
        top_k = st.slider("召回条数 top_k", min_value=1, max_value=12, value=8, step=1, key="top_k")
        st.caption("默认 8；拖到 1 可现场演示 rule(...) 规则兜底强制补回 check_status / manager。")

        st.divider()
        st.header("③ 预设问题（一键完整链路）")
        for label, hint in _PRESETS:
            if st.button(label, key="preset_" + label, use_container_width=True):
                trigger(label, identity, top_k)
            st.caption(hint)

        st.divider()
        st.header("④ 自由提问")
        with st.form(key="free_form"):
            free_query = st.text_input("输入你的问题", value="", key="free_query")
            submitted = st.form_submit_button("提交并问数")
        if submitted and free_query.strip():
            trigger(free_query.strip(), identity, top_k)

        st.divider()
        st.caption("每次点击都会重新调用模型，约数秒，请稍候。")

    # ---- 主区：白盒四段 --------------------------------------------------
    st.title("小玄问数 · NL2SQL 智能问数")
    st.caption("白盒四层：召回 → 原始 SQL → 护栏 → 结果")
    if st.session_state["last_query"]:
        st.caption("本轮问题：{}".format(_redact(st.session_state["last_query"])))
    st.divider()

    R = st.session_state["last_result"]
    has_run = R is not None
    waiting = "等待提问：点击左侧预设问题或在自由输入框提交"

    # ① 语义召回
    st.subheader("① 语义召回｜召了哪些表与字段")
    st.caption("展示语义层召回的表/字段、安全级别、分数与来源；观众可追问“为什么召回这些字段”。")
    if not has_run:
        st.caption(waiting)
    else:
        recall: Dict[str, Any] = R.get("recall") or {}
        columns: List[Dict[str, Any]] = recall.get("columns") or []
        st.caption("用户问题：{}".format(_redact(R.get("query", ""))))
        tables = recall.get("tables") or []
        if tables:
            badge_cols = st.columns(len(tables))
            for cell, table in zip(badge_cols, tables):
                cell.markdown("**📦 {}**".format(table))
        if columns:
            table_rows = []
            for c in columns:
                sec = str(c.get("security", "public"))
                table_rows.append(
                    {
                        "table": c.get("table", ""),
                        "field": c.get("field", ""),
                        "cn_name": c.get("cn_name", ""),
                        "security": _SECURITY_BADGE.get(sec, sec),
                        "score": "{:.3f}".format(float(c.get("score", 0) or 0)),
                        "recall_source": c.get("recall_source", ""),
                    }
                )
            st.caption("🔴 sensitive = 敏感列，护栏将拦截。")
            st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)
            with st.expander("查看字段释义 definition"):
                for c in columns:
                    st.markdown(
                        "- **{}.{}**：{}".format(
                            c.get("table", ""), c.get("field", ""), c.get("definition", "")
                        )
                    )
        else:
            st.warning("语义召回未返回字段")
        with st.expander("查看注入 LLM 的 schema_prompt（System Prompt 片段）"):
            st.code(recall.get("schema_prompt", "") or "", language="markdown")
    st.divider()

    # ② 原始 SQL
    st.subheader("② 原始 SQL｜模型未经护栏处理的输出")
    st.caption("这是模型直接吐出的 SQL，未做任何护栏处理——原样展示，不美化、不隐藏。")
    if not has_run:
        st.caption(waiting)
    else:
        sql_raw = R.get("sql_raw") or ""
        if sql_raw:
            st.code(sql_raw, language="sql")
        else:
            st.error("LLM 未返回 SQL：{}".format(_redact(R.get("error") or "未知原因")))
        with st.expander("查看 LLM messages（System + User）"):
            for m in R.get("messages") or []:
                st.markdown("**{}**".format(m.get("role", "")))
                st.code(m.get("content", "") or "")
    st.divider()

    # ③ 护栏改写
    st.subheader("③ 护栏改写｜三层白盒校验与改写")
    st.caption("三层护栏：① 只读校验 → ② 敏感列拦截 → ③ 行级大区注入。命中任一层即短路，且绝不执行 SQL。")
    if not has_run:
        st.caption(waiting)
    else:
        guard: Dict[str, Any] = R.get("guard") or {}
        if not guard:
            st.warning("本轮未进入护栏阶段")
        else:
            reasons = guard.get("reasons") or []
            applied = guard.get("applied_rules") or []
            original_sql = guard.get("original_sql", "") or ""
            guarded_sql = guard.get("guarded_sql", "") or ""
            if guard.get("blocked"):
                st.error("🛑 已拦截，未执行 SQL")
                for reason in reasons:
                    st.markdown("- {}".format(_redact(reason)))
            elif original_sql != guarded_sql:
                st.info("✏️ 已改写：注入行级大区过滤")
                for rule in applied:
                    st.markdown("- {}".format(_redact(rule)))
            else:
                st.success("✅ 三层校验通过，SQL 原样放行")
            left, right = st.columns(2)
            left.markdown("**原始 SQL**")
            left.code(original_sql, language="sql")
            right.markdown("**护栏后 SQL**")
            right.code(guarded_sql, language="sql")
            with st.expander("查看三层护栏逐层审计 stages / applied_rules"):
                st.json({"applied_rules": applied, "stages": guard.get("stages", {})})
    st.divider()

    # ④ 结果表
    st.subheader("④ 结果表｜执行结果或拦截说明")
    st.caption("展示护栏后 SQL 的列名与数据行；被拦截或出错时展示明确原因，不显示空表。")
    if not has_run:
        st.caption(waiting)
    else:
        guard = R.get("guard") or {}
        result: Dict[str, Any] = R.get("result") or {}
        top_error = R.get("error")
        if top_error:
            st.error("链路中断：{}".format(_redact(top_error)))
            st.caption("本轮未进入 SQL 执行阶段。")
        elif guard.get("blocked"):
            st.error("🚫 查询已被护栏拦截，SQL 未执行")
            for reason in guard.get("reasons") or []:
                st.markdown("- {}".format(_redact(reason)))
        elif result.get("error"):
            st.error("SQL 执行失败：{}".format(_redact(result["error"])))
        else:
            rows = result.get("rows") or []
            cols = result.get("columns") or []
            if cols or rows:
                # 用户结果表按同一语义字段字典展示中文表头（core.resolve_field_label 与 Flask 同源）；
                # 不改动 rows/cols 原始数据，原始列名与原始数据保留在下方调试折叠区。
                display_cols = [core.resolve_field_label(c) for c in cols]
                st.dataframe(pd.DataFrame(rows, columns=display_cols), use_container_width=True)
                with st.expander("调试：原始列名与原始数据（未做中文映射）"):
                    st.caption("原始列名：{}".format(", ".join(str(c) for c in cols)))
                    st.dataframe(pd.DataFrame(rows, columns=cols), use_container_width=True)
            else:
                st.caption("查询结果为空。")


if __name__ == "__main__":
    main()
