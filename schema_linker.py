import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import jieba
from rank_bm25 import BM25Okapi

# 12 个物业质检维度（与 data/generate_data.py、semantic_layer.json 完全一致）。
DIMENSION_VALUES = [
    "服务态度", "响应时效", "问题记录规范", "费用透明",
    "电梯运行", "环境卫生", "绿化养护", "秩序维护",
    "设施维修", "停车管理", "消防管理", "社区文化活动",
]
# 维度字段卡片在 schema_prompt 里附带 12 个取值提示，防止 LLM 编造维度名。
DIMENSION_FIELDS = ("dimension", "check_dimension")


class SchemaLinker:
    """
    NL2SQL 第一阶段：白盒 Schema 链接器
    职责：基于本地语义层字典，通过 BM25 检索 + 确定性业务规则兜底，
          从全量表结构中精准召回与用户问题相关的表与列，供后续 SQL 生成使用。
    """

    # 业务规则映射表：触发词 -> 必须强制召回的 (表名, 字段名) 列表
    # 解决纯文本检索无法覆盖的“隐含过滤条件”与“防字段幻觉”问题。
    # v2 起一条规则可对应多个目标字段（如「总分」同时对应 projects 与 monthly_scores）。
    MANDATORY_RULES = [
        {
            "keywords": ["及时率", "准确率", "误报率", "得分", "质量分", "平均分"],
            "targets": [("inspections", "check_status")],
            "reason": "统计口径强制要求过滤 check_status != '已作废'",
        },
        {
            "keywords": ["负责人", "经理", "项目总", "谁负责"],
            "targets": [("projects", "manager")],
            "reason": "明确映射至 projects.manager，防止 LLM 幻觉编造 project_manager",
        },
        {
            "keywords": ["集团", "物业集团", "全集团"],
            "targets": [("projects", "group_name")],
            "reason": "集团层级映射至 group_name（三级架构：集团→地区→项目）",
        },
        {
            "keywords": ["地区", "大区", "各大区", "各区域", "地区排名", "区域排名", "片区"],
            "targets": [
                ("projects", "region"),
                ("monthly_scores", "region"),
            ],
            "reason": "地区层级映射至 region（三级架构：集团→地区→项目）",
        },
        {
            "keywords": ["服务得分", "服务分", "服务评分", "服务类得分"],
            "targets": [
                ("projects", "service_score"),
                ("monthly_scores", "service_score"),
            ],
            "reason": "服务得分映射至 projects.service_score / monthly_scores.service_score",
        },
        {
            "keywords": ["总分", "综合得分", "总得分", "总体得分", "综合评分"],
            "targets": [
                ("projects", "total_score"),
                ("monthly_scores", "total_score"),
            ],
            "reason": "总分映射至 projects.total_score / monthly_scores.total_score",
        },
        {
            "keywords": ["趋势", "逐月", "每个月", "每月", "各月", "逐月趋势",
                         "12个月", "12 个月", "上半年", "下半年", "月份"],
            "targets": [
                ("monthly_scores", "check_month"),
                ("dimension_scores", "check_month"),
            ],
            "reason": "趋势/逐月问法必须按 check_month 分组",
        },
        {
            "keywords": DIMENSION_VALUES + ["维度", "质检维度", "考核维度"],
            "targets": [
                ("dimension_scores", "dimension"),
                ("dimension_scores", "score"),
            ],
            "reason": "具体物业维度映射至 dimension_scores.dimension + score",
        },
    ]

    def __init__(self, semantic_path: str = "semantic_layer.json"):
        self.semantic_path = Path(semantic_path)
        self.cards: List[Dict[str, Any]] = self._load_semantic_layer()
        self.card_index: Dict[tuple, Dict[str, Any]] = {
            (c["table"], c["field"]): c for c in self.cards
        }

        # 预注入业务复合词，防止 jieba 默认词典将其切碎（如“及时率”被切成“及时/率”）
        self._register_domain_words()

        # 构建 BM25 语料库与索引
        self.corpus_tokens: List[List[str]] = [
            self._build_doc_tokens(card) for card in self.cards
        ]
        self.bm25 = BM25Okapi(self.corpus_tokens)

    def _load_semantic_layer(self) -> List[Dict[str, Any]]:
        """读取语义层 JSON 配置"""
        with self.semantic_path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _register_domain_words(self) -> None:
        """向 jieba 动态注册业务专有词与同义词，提升分词颗粒度准确度"""
        for card in self.cards:
            jieba.add_word(card.get("cn_name", ""))
            for syn in card.get("synonyms", []):
                if len(syn) >= 2:
                    jieba.add_word(syn)
        for rule in self.MANDATORY_RULES:
            for kw in rule["keywords"]:
                jieba.add_word(kw)

    def _tokenize(self, text: str) -> List[str]:
        """基础分词与停用符号清洗"""
        tokens = jieba.lcut(text.lower())
        stop_chars = {" ", "，", "。", "？", "！", "、", "(", ")", "（", "）", ":", "："}
        return [t.strip() for t in tokens if t.strip() and t.strip() not in stop_chars]

    def _build_doc_tokens(self, card: Dict[str, Any]) -> List[str]:
        """
        构造单张字段卡片的检索文档并分词。
        加权策略：cn_name 与 synonyms 重复 2 次，提高核心业务词的词频（TF），
                  避免被较长的 definition 文本稀释权重。
        """
        cn_name = card.get("cn_name", "")
        synonyms_str = " ".join(card.get("synonyms", []))
        definition = card.get("definition", "")
        field = card.get("field", "")
        table = card.get("table", "")

        weighted_text = (
            f"{cn_name} {cn_name} "
            f"{synonyms_str} {synonyms_str} "
            f"{definition} {field} {table}"
        )
        return self._tokenize(weighted_text)

    def link(self, query: str, top_k: int = 8) -> Dict[str, Any]:
        """
        执行 Schema 链接主流程：
        1. BM25 相似度打分并取 Top-K
        2. 业务规则兜底强制补全关键字段
        3. 保留 sensitive 字段标记（不在此层直接丢弃，交由下游护栏拦截提示）
        4. 组装结构化结果与 LLM 注入提示词片段
        """
        query_tokens = self._tokenize(query)
        scores = self.bm25.get_scores(query_tokens)

        # 1. 绑定卡片与 BM25 分数，按分数降序排列
        scored_items = []
        for card, score in zip(self.cards, scores):
            scored_items.append(
                {
                    "table": card["table"],
                    "field": card["field"],
                    "cn_name": card["cn_name"],
                    "definition": card["definition"],
                    "security": card.get("security", "public"),
                    "score": round(float(score), 4),
                    "recall_source": "bm25",
                }
            )

        scored_items.sort(key=lambda x: x["score"], reverse=True)

        # 截取 Top-K（过滤掉 0 分完全无关项，若全为 0 则保留前 top_k 个兜底）
        positive_items = [item for item in scored_items if item["score"] > 0]
        selected = positive_items[:top_k] if positive_items else scored_items[:top_k]

        # 2. 规则兜底：检查是否命中强制口径或防幻觉规则
        selected_keys = {(item["table"], item["field"]) for item in selected}
        max_score = selected[0]["score"] if selected else 1.0

        for rule in self.MANDATORY_RULES:
            if any(kw in query for kw in rule["keywords"]):
                for target_key in rule["targets"]:
                    if target_key not in self.card_index:
                        continue
                    if target_key in selected_keys:
                        # BM25 已召回：仍把来源升级为 rule(...)，让「强制规则已生效」
                        # 在白盒里可见（SPEC-v2 §5 强制规则要求确定性兜底而非靠模型自觉）。
                        for item in selected:
                            if (item["table"], item["field"]) == target_key:
                                if not str(item["recall_source"]).startswith("rule("):
                                    item["recall_source"] = "rule({})".format(rule["reason"])
                                break
                        continue
                    card = self.card_index[target_key]
                    # 赋予略高于当前最高分的虚拟权重，确保在后续截断或排序中不被挤出
                    forced_score = round(max_score + 0.01, 4)
                    selected.append(
                        {
                            "table": card["table"],
                            "field": card["field"],
                            "cn_name": card["cn_name"],
                            "definition": card["definition"],
                            "security": card.get("security", "public"),
                            "score": forced_score,
                            "recall_source": f"rule({rule['reason']})",
                        }
                    )
                    selected_keys.add(target_key)

        # 若触发了多表关联（参与表 ≥ 2），自动补全每张表的 JOIN 关联键 project_name。
        # v2 起 4 张表都以 project_name 关联，逐表补全避免 JOIN 条件缺键。
        tables_involved = {item["table"] for item in selected}
        if len(tables_involved) > 1:
            for tbl in sorted(tables_involved):
                join_key = (tbl, "project_name")
                if join_key not in selected_keys and join_key in self.card_index:
                    card = self.card_index[join_key]
                    selected.append(
                        {
                            "table": card["table"],
                            "field": card["field"],
                            "cn_name": card["cn_name"],
                            "definition": card["definition"],
                            "security": card.get("security", "public"),
                            "score": 0.01,
                            "recall_source": "rule(多表关联主键自动补全)",
                        }
                    )
                    selected_keys.add(join_key)

        # 2.5 值链接（value linking）：query 中出现的取值若命中某字段样例值，
        # 强制召回该字段并在 schema_prompt 中显式提示取值归属。
        # 背景（2026-12-15 实测）：「李娜的项目平均质检得分」中「李娜」是
        # projects.manager 的样例值，但 LLM 把它写成了
        # WHERE inspections.project_name = '李娜'（没有任何项目叫李娜）→ 空结果。
        # 确定性规则不赌模型自觉，这是经典 NL2SQL value linking 的轻量实现。
        value_hints: List[str] = []
        matched_value_keys: set = set()
        for card in self.cards:
            if str(card.get("security", "public")).strip().lower() == "sensitive":
                continue  # 敏感列不参与值链接，避免强化其可查询性
            for val in card.get("sample_values", []) or []:
                v = str(val).strip()
                if len(v) < 2 or v not in query:
                    continue
                key = (card["table"], card["field"])
                if key not in matched_value_keys:
                    matched_value_keys.add(key)
                    value_hints.append(
                        f"查询中的值「{v}」是 {card['table']}.{card['field']}"
                        f"（{card.get('cn_name', '')}）的样例值，"
                        f"过滤条件必须写成 {card['table']}.{card['field']} = '{v}'，"
                        f"禁止写入其他字段（如 project_name）"
                    )
                if key not in selected_keys and key in self.card_index:
                    c = self.card_index[key]
                    forced = round(
                        max((i["score"] for i in selected), default=1.0) + 0.01, 4
                    )
                    selected.append(
                        {
                            "table": c["table"],
                            "field": c["field"],
                            "cn_name": c["cn_name"],
                            "definition": c["definition"],
                            "security": c.get("security", "public"),
                            "score": forced,
                            "recall_source": f"rule(值链接:'{v}'命中样例值)",
                        }
                    )
                    selected_keys.add(key)
                else:
                    # 已在召回集中：给条目补充值链接来源标记，保留白盒审计链路。
                    for item in selected:
                        if (item["table"], item["field"]) == key and "值链接" not in item["recall_source"]:
                            item["recall_source"] = "{}+rule(值链接:'{}'命中样例值)".format(
                                item["recall_source"], v
                            )
                            break
                break  # 每张卡片命中一个样例值即可

        # 最终按 score 降序重排
        selected.sort(key=lambda x: x["score"], reverse=True)

        # 提取去重后的表名列表（保持首次出现顺序）
        tables = list(dict.fromkeys(item["table"] for item in selected))

        return {
            "query": query,
            "tables": tables,
            "columns": selected,
            "schema_prompt": self.format_schema_prompt(selected, value_hints),
        }

    def format_schema_prompt(
        self, columns: List[Dict[str, Any]], value_hints: List[str] = None
    ) -> str:
        """
        生成注入给 LLM 的精简 Schema 子集描述（仅包含命中列的表名、列名、中文名、
        安全级别、业务口径及样例值）。
        样例值是 LLM 判断「取值归属哪一列」的关键依据（value linking）。
        供第 5 步主流程直接拼入 System Prompt。
        """
        if not columns:
            return "未匹配到相关数据表字段。"

        # 按表分组展示，降低 LLM 理解关联关系的认知负担
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for col in columns:
            grouped.setdefault(col["table"], []).append(col)

        lines = ["【已召回相关表与字段口径】"]
        lines.append(
            "组织架构（三级）：集团 group_name → 地区 region → 项目 project_name。"
            "问集团整体用 group_name；问地区/大区排名或筛选用 region（取值：华南大区/华东大区/"
            "华中大区/华北大区/西南大区/西北大区）；问单个项目用 project_name；"
            "4 张表都含 group_name 与 region，取值一致。"
        )
        for table, cols in grouped.items():
            lines.append(f"表名: {table}")
            for c in cols:
                sec_tag = f"[{c['security']}]"
                card = self.card_index.get((c["table"], c["field"]), {})
                samples = [
                    str(s) for s in (card.get("sample_values") or []) if str(s).strip()
                ]
                sample_txt = f"；样例值: {'、'.join(samples)}" if samples else ""
                dim_txt = ""
                if c["field"] in DIMENSION_FIELDS:
                    dim_txt = f"；12 个维度取值: {'、'.join(DIMENSION_VALUES)}"
                # 每列都带 表.字段 全名，配合 system 里「多表必须限定列」的硬规则。
                lines.append(
                    f"  - {c['table']}.{c['field']} ({c['cn_name']}) {sec_tag}: "
                    f"{c['definition']}{sample_txt}{dim_txt}"
                )
        if value_hints:
            lines.append("【值匹配提示（重要：取值必须归属正确的字段）】")
            for h in value_hints:
                lines.append(f"  - {h}")
        return "\n".join(lines)


if __name__ == "__main__":
    # 适配 Windows 控制台 UTF-8 输出，防止中文乱码
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    test_query = sys.argv[1] if len(sys.argv) > 1 else "及时率最低的项目"

    # 让配置文件路径相对于脚本所在目录，避免从其他目录运行时找不到
    base_dir = Path(__file__).resolve().parent
    linker = SchemaLinker(str(base_dir / "semantic_layer.json"))
    result = linker.link(test_query)

    print(f"=== 查询问题: {result['query']} ===")
    print(f"\n[命中表名]: {result['tables']}")
    print("\n[命中字段明细]:")
    for col in result["columns"]:
        print(
            f"  {col['table']}.{col['field']} | {col['cn_name']} | "
            f"score={col['score']} | security={col['security']} | 来源={col['recall_source']}"
        )

    print("\n[注入 LLM 的 Schema 描述]:")
    print(result["schema_prompt"])
