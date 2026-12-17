# SPEC v2 —— 底表扩容 + Schema Linking 适配 + 50 条固定查询 + Watchdog 无头验收

> 本文件是 v2 迭代的唯一实现规格（SDD / TDD 前置产物）。
> 作者：项目维护者。
> 日期：2026-12-16。

---

## 0. 实测现状（必须先看，避免瞎猜）

- 示例 1「各项目平均响应时效是多少」**失败**：LLM 生成
  `SELECT project_name, ... FROM inspections JOIN projects ON ...`
  → DuckDB `Binder Error: Ambiguous reference to column name "project_name"`。
- 示例 2「李娜的项目平均质检得分是多少」通过（80.0）。
- 示例 3「导出所有业主电话」按设计拦截（仅敏感列）。
- 现有数据规模：`inspections.csv` 18 行、`projects.csv` 4 行、只有 4 个维度、月份只有 2026-03/04。
- 结论：失败不是 LLM 乱写，而是 **JOIN 后未限定表名** + 数据/语义层太薄。两件事都要修。

---

## 1. 目标（本轮交付）

1. **底表做大且自洽**：6 个项目 × 12 个物业维度 × 1~12 月，含每项目每月「总分」「服务得分」。
2. **Schema Linking 与语义层适配**：新表/新字段可被准确召回、可被 LLM 正确使用；保留值链接、敏感列、行级大区策略。
3. **SQL 正确性加固**：多表查询的列限定不再靠模型自觉（确定性重写 + prompt 约束 + 回归用例）。
4. **固定查询 50 条**：`GET /api/suggestions` 返回 50 条；页面默认只显示 3 条，可展开查看完整 50 条（弹窗/抽屉），点击即问。
5. **Watchdog 无头验收**：一条命令跑完数据完整性 + API + 真实 LLM 冒烟 + 护栏/身份，产出报告与退出码。
6. **本地可跑**：`py server.py` 直接可用；不要求正式公网部署（外网临时访问由协调者收尾）。

非目标：不改 LLM 供应商 / 不引入前端框架 / 不做正式生产部署 / 不删既有能力（白盒页、身份切换、脱敏、只读护栏必须继续工作）。

---

## 2. Grillme：需求澄清（owner 已睡，按此执行；实现时不得默默改口径）

| # | 追问 | 决定（本轮口径） |
|---|---|---|
| Q1 | 「12 个维度」具体是哪 12 个？ | 物业服务评价：服务态度、响应时效、问题记录规范、费用透明、电梯运行、环境卫生、绿化养护、秩序维护、设施维修、停车管理、消防管理、社区文化活动。前 4 个沿用现有数据里的维度名。 |
| Q2 | 「项目的总分」「服务得分」怎么算？ | 总分 = 当月 12 个维度得分的算术平均（保留 2 位）；服务得分 = 4 个服务类维度（服务态度/响应时效/问题记录规范/费用透明）的算术平均（保留 2 位）。projects 表的 total_score / service_score = 该项目的 12 个月均值（保留 2 位）。 |
| Q3 | 1~12 月指哪一年？ | 2026-01 ~ 2026-12，`check_month` 格式固定 `YYYY-MM`。 |
| Q4 | 项目数量要不要加？ | 加，并改为**集团 → 地区 → 项目 三级架构**：1 个集团（恒大物业集团）→ 6 个地区 → 12 个项目（每地区 2 个）。项目与负责人：华南（惠州恒大悦龙台/李娜、佛山恒大滨江华府/张伟）、华东（上海恒大御景湾/王强、苏州恒大悦澜湾/赵敏）、华中（长沙恒大御府/陈磊、郑州恒大绿洲/周婷）、华北（天津恒大绿洲/刘洋、石家庄恒大御景半岛/孙悦）、西南（成都恒大城/黄磊、重庆恒大御龙天峰/吴敏）、西北（西安恒大御龙湾/马超、兰州恒大帝景/徐静）。`projects.csv` 新增 `group_name` 列（集团），`region` 语义升级为「地区」。 |
| Q5 | 50 条固定查询是后端还是前端写死？ | 后端唯一数据源：`chat_spec/suggestions.json`（50 条，含 id/category/text），`GET /api/suggestions` 返回；前端只渲染，不写死文案。 |
| Q6 | 默认 3 条怎么选？ | 取 suggestions.json 前 3 条（顺序即优先级），且必须覆盖不同类别（总分/维度/趋势）。 |
| Q7 | 50 条都要真的能查出来吗？ | 是。Watchdog `--live` 逐条真实调用 LLM，要求 `result.error == null`、`guard.blocked == false`、`rows 非空`（拦截类示例单独白名单，且必须证明被拦截）。 |
| Q8 | Watchdog 是什么？放哪？ | 独立脚本 `chat_spec/watchdog.py`，不依赖 pytest，退出码 0/1，报告写 `chat_spec/WATCHDOG_REPORT.md` + `.json`。默认离线（mock/直连数据层），`--live` 才调真实 LLM。 |
| Q9 | 「异常场景不要遗漏」指哪些？ | 至少：空/超长 query、非法 identity_id、非法 top_k、非 JSON body、只读违规 SQL、敏感列投影/过滤、行级越权、LLM 返回围栏 SQL、LLM 空 content、SQL 执行错误、数据缺月/缺维度、金额/分值空值。 |
| Q10 | 旧测试与旧文档怎么办？ | 全部保留并跑绿；PRD/TEST_REPORT 追加 v2 条目（不删 v1.1 历史）。七份同步纪律继续执行，新增数据文件也纳入同步清单。 |
| Q11 | 「示例 SQL 都失败」怎么防复发？ | 三层：prompt 强制多表列限定 → 新增确定性 `qualify_columns` 护栏步骤 → 回归用例覆盖"LLM 返回未限定列也能通过"。 |
| Q16 | 三级架构怎么落到数据与权限上？ | 层级为 `group_name`（集团）→ `region`（地区）→ `project_name`（项目）。聚合表（projects / monthly_scores / dimension_scores / inspections）都带 `group_name` 与 `region`，保持可下钻；行级权限仍按 `region`（地区）过滤，非管理员只能看本地区 2 个项目；50 条建议、召回规则、测试、watchdog 都要覆盖「集团/地区/项目」三级问法（如「各地区的服务得分排名」「华南大区各项目总分」「集团整体平均总分」）。 |
| Q12 | 明天打开电脑要能跑，需要什么？ | `py server.py`（8501）+ 可选 `run_local.bat`；不新增必须安装的依赖（沿用 Flask/DuckDB/sqlglot/jieba/rank-bm25/requests）。 |
| Q13 | 移动端外网访问？ | 本轮不实现进代码；由协调者用临时隧道暴露 8501（进程在跑才可用）。 |
| Q14 | 是否允许改 `.env` / 密钥？ | 禁止。不得打印、提交、回显任何 key；不得统一两份 `.env`。 |
| Q15 | 是否允许重写历史测试用例来"变绿"？ | 禁止。旧用例只能因新增字段做**向后兼容**的最小扩展；任何断言放宽必须在 TEST_REPORT 注明理由。 |

---

## 3. 数据模型 v2（DATA-01）

目录 `data/`（UTF-8 **带 BOM**，供 Excel 直接打开）：

### 3.1 `projects.csv`（12 行 = 6 地区 × 2 项目）
| 列 | 说明 |
|---|---|
| group_name | 集团名（恒大物业集团，本轮全部相同） |
| project_name | 项目全称（主键） |
| region | 地区（华南/华东/华中/华北/西南/西北 大区，行级策略依据） |
| project_level | 标杆项目 / 标准项目 |
| managed_area_wan | 管理面积（万平方米，1 位小数） |
| manager | 项目负责人（12 人唯一） |
| total_score | 12 个月总分均值（2 位） |
| service_score | 12 个月服务得分均值（2 位） |

### 3.2 `monthly_scores.csv`（12 × 12 = 144 行）
`group_name, project_name, region, check_month, total_score, service_score`

### 3.3 `dimension_scores.csv`（12 × 12 × 12 = 1728 行）
`group_name, project_name, region, check_month, dimension, score`

### 3.4 `inspections.csv`（会话级明细，≥ 3000 行；3 条/组合时 5184 行）
沿用现有列：`session_id, group_name, project_name, region, check_dimension, model_hit, human_confirmed, is_timely, quality_score, check_month, check_status, owner_phone`
- 每项目 × 每月 × 每维度 ≥ 2 条会话（建议 3 条），`check_dimension` 取值必须与 12 维度完全一致。
- `check_status` 取值：已完成 / 已作废 / 待复检（后两者少量）。
- `quality_score` 少量空值（测试 AVG 非空口径），但同一 (project, month, dimension) 至少要有一条非空。
- `owner_phone` 保持敏感列语义（形如 138****8001 或纯数字，二者择一，全表一致）。

### 3.5 生成器与一致性
- 新增 `data/generate_data.py`（仅标准库，固定随机种子），可重复生成上述 4 份 CSV；**提交生成结果**，运行时不需要重算。
- 一致性铁律（测试断言）：
  1. `dimension_scores` 的 (project, month) 必须正好 12 行、12 个维度各 1 行；分值 0~100。
  2. `monthly_scores.total_score == round(avg(12 维),2)`；`service_score == round(avg(4 个服务维度),2)`。
  3. `projects.total_score == round(avg(该项目的 monthly.total_score),2)`；同样的 service_score 规则。
  4. 全部 12 项目 × 12 月 × 12 维度齐全，无缺月；6 个地区各 2 个项目。
  5. `inspections` 的 (project, month, dimension) 组合必须能在 `dimension_scores` 找到对应行。
  6. 每张表同一项目的 `group_name`/`region` 必须一致（层级不串）。

---

## 4. 语义层 v2（DATA-02）

`semantic_layer.json`（两份同步）：
- 保留现有 12 张卡片，`owner_phone` 仍是唯一 `sensitive`。
- 新增卡片：`group_name`（集团）、`projects.total_score`、`projects.service_score`、`monthly_scores.group_name/project_name/region/check_month/total_score/service_score`、`dimension_scores.group_name/project_name/region/check_month/dimension/score`。
- `region` 卡片语义升级为「地区」，同义词含「大区/地区/区域/城市公司」；`group_name` 卡片同义词含「集团/物业集团/全集团」。
- 维度字段的卡面必须给出 12 个维度的中文名与同义词（「电梯」→电梯运行、「保洁/卫生」→环境卫生、「保安/秩序」→秩序维护、「维修/报修」→设施维修、「绿化」→绿化养护、「停车/车位」→停车管理、「消防」→消防管理、「活动/社区文化」→社区文化活动等）。
- `sample_values` 必须与真实数据一致（12 个项目名、12 位负责人、6 个地区、12 维度名、月份区间、状态值）。
- 卡片总数需覆盖全部表字段（schema 完整性测试会逐列比对 DESCRIBE 结果）。

---

## 5. Schema Linking 适配（LINK-01）

`schema_linker.py`：
1. 新字段可被 BM25 召回：中文名/同义词要能命中「总分」「服务分」「服务得分」「电梯」「环境」「绿化」「停车」「消防」「趋势」「逐月」等问法。
2. 业务规则补充（MANDATORY_RULES）：
   - 问「服务得分/服务分」→ 强制召回 `projects.service_score` 与 `monthly_scores.service_score`；
   - 问「总分/综合得分」→ 强制召回 `projects.total_score`、`monthly_scores.total_score`；
   - 问「趋势/逐月/每个月/1~12 月」→ 强制召回 `check_month`；
   - 问具体维度名 → 强制召回 `dimension_scores.dimension` 与 `dimension_scores.score`；
   - 问「集团/全集团」→ 强制召回 `group_name`；问「地区/大区/各区域」→ 强制召回 `region`；
   - 保留原有「统计口径 → check_status」「负责人 → projects.manager」规则。
3. 多表 JOIN 主键自动补全逻辑扩展到 4 张表（两两与 projects 的 project_name 关联）。
4. 值链接继续跳过敏感列；新增值的命中（12 项目名、12 负责人、6 地区、12 维度名）要有单测。
5. 白盒输出 `schema_prompt` 中每列必须带 `表.字段` 全名，维度卡片带 12 个取值提示，并说明 `group_name → region → project_name` 的层级下钻关系。

---

## 6. SQL 正确性加固（SQL-01，修复"示例都失败"）

1. **prompt**：`build_messages` 增补硬性规则——"多表查询时，SELECT / WHERE / GROUP BY / ORDER BY 中每一列都必须写成 `表名.列名`；同一列名出现在多张表时必须限定"。并说明 4 张表都是 `project_name` 关联、`region` 两表都有。
2. **新增确定性护栏步骤 `qualify_columns`**（`core.py`，在只读校验通过后、敏感列脱敏前执行）：
   - 仅作用于多表（FROM/JOIN 表数 ≥ 2）的 SELECT；
   - 对未限定的列引用，用 DuckDB `DESCRIBE`（`_describe_columns`）在涉及表里找唯一归属表 → 改写成 `表.列`；
   - 多表同名（如两表都有 `project_name`/`region`）无法判定时，按「JOIN 条件里已出现的同名列 → 取主表」规则？不做猜测：**无法唯一判定则保持原样**，交给执行层报错并在 `guard.reasons` 记录 `无法确定归属的列: xxx`；
   - 已限定、聚合、表达式内的列不重复改写；改写后重新 `parsed.sql()`；
   - `apply_guardrails` 的 `stages` 增加 `qualify`，`applied_rules` 记录改写列数。
3. 回归用例：LLM 返回 `SELECT project_name ... FROM inspections JOIN projects ON ...` 时，护栏后 SQL 必须带限定并执行成功（用真实 DuckDB 跑）。
4. 别名（`inspections i`）场景：限定需使用别名，不得写原表名导致 Binder Error；至少一条用例覆盖。

---

## 7. 固定查询 50 条（SUG-01）

- 文件：`chat_spec/suggestions.json`，结构：
```json
{"version": 1, "categories": ["总分与服务分","维度得分","逐月趋势","集团地区对比","负责人视角","异常与拦截"], "items": [{"id":"SQ01","category":"总分与服务分","text":"..."}]}
```
- 恰好 50 条、id 连续 `SQ01..SQ50`、text 去重、每条 ≤ 30 字、必须覆盖 6 个类别且每类 ≥ 5 条；其中「集团地区对比」类至少含集团整体、地区排名/对比、单地区下钻三种问法。
- 每条都必须是本项目可答的（字段、取值、月份都在语义层里）；至少 2 条是「应当被拦截」的敏感查询，并在 items 上加 `expect: "blocked"`。
- 后端：`GET /api/suggestions` → `{"default_count":3,"total":50,"categories":[...],"items":[...]}`（脱敏、无配置回显）。
- 前端：默认只渲染前 3 条 chip；旁边一个「全部 50 条 ›」按钮，点开**弹窗/抽屉**（移动端全屏、桌面居中），按类别分组列出 50 条，点击即填入并发送；支持 ESC/点遮罩关闭、焦点管理、`aria-modal`。
- 白盒页 `/debug` 增加一段「固定查询 50 条」只读清单（可选，但推荐；不影响主流程）。
- 回归用例：接口 50 条/结构/类别/默认 3 条；`index.html`/`chat.js` 含弹窗挂载点与 50 条渲染逻辑（静态断言）。

---

## 8. Watchdog 无头验收（WD-01）

`chat_spec/watchdog.py`：
- 用法：`py chat_spec/watchdog.py [--port 8599] [--live] [--timeout 600] [--json]`
- 行为：
  1. 在指定端口以子进程启动 `server.py`（`PORT=<port>`），轮询 `/api/health` 至就绪；结束时确保进程被回收（含异常路径）。
  2. **数据层**：直接 DuckDB 读 CSV，跑 §3.5 的 5 条一致性铁律 + 行数下限 + 12 维度/12 月覆盖 + BOM 检查。
  3. **语义层**：卡片覆盖全部字段（DESCRIBE 对比）、敏感列唯一、样例值真实存在。
  4. **API**：`/api/health`、`/api/identities`（3 身份）、`/api/suggestions`（50/默认 3）、`/api/ask` 参数异常（空 query、超长、非法 identity_id、非法 top_k、非 JSON）全部命中预期状态码。
  5. **护栏**：用 monkeypatch 方式（子进程内不可行 → 用 `core.apply_guardrails` 直接调用）验证只读/敏感/行级三层；至少覆盖：写操作拦截、仅敏感列拦截、WHERE 敏感列拦截、非管理员注入 region、限定列改写。
  6. **--live**：真实 LLM 跑 50 条建议 + 3 条经典问题 + 身份对比（admin vs viewer_huadong）+ 敏感拦截；断言见 §2 Q7；每条记录 query/sql/rows/耗时。
  7. 输出：控制台摘要 + `chat_spec/WATCHDOG_REPORT.md`（人读）+ `chat_spec/WATCHDOG_REPORT.json`（机读），列出 PASS/FAIL 明细；有 FAIL → exit 1。
- 零依赖：只用标准库 + 项目已有依赖；不新增 pytest。
- 幂等：重复执行不留僵尸进程/端口占用。

---

## 9. TDD 流程（硬性顺序，先红后绿）

1. 更新 `chat_spec/PRD.md` 到 v1.2：新增 FR-15（底表 v2 数据口径）、FR-16（50 条固定查询）、FR-17（Watchdog），AC-27~AC-38。
2. 更新 `spec/PRD.md`（本地版）对应 FR/AC。
3. **先写测试**（红）：
   - `tests/test_core.py` 新增：数据一致性/覆盖、qualify_columns（含别名/歧义）、语义层完整性、新召回规则、值链接新值、空值 AVG、行级策略新大区。
   - `chat_spec/test_chat_api.py` 新增：`/api/suggestions` 结构、50 条、默认 3、异常输入、前端静态结构（弹窗/50 条）、身份与拦截回归。
   - 先在实现前跑一遍，记录红灯数量（写进 TEST_REPORT）。
4. 实现（数据 → 语义层 → linker → core 护栏 → server → 前端）。
5. 全绿：本地 30+ 新例、公网 29+ 新例；同步两份 7 文件 + 新数据文件；`md5` 一致；`.env` 必须不同。
6. 更新 `chat_spec/TEST_REPORT.md`（含红→绿记录、真实 LLM 冒烟结果、已知边界）。
7. 更新两份 `AGENTS.md`：数据模型 v2、4 张表、50 条建议、watchdog 用法、同步清单新增文件。

---

## 10. 验收定义（Done）

- [ ] 4 份 CSV 规模/一致性达标（12 项目 × 6 地区 × 集团），`data/generate_data.py` 可复现。
- [ ] 语义层覆盖全部字段，linker 能召回新字段（含集团/地区），白盒 schema_prompt 带表名与 12 维度。
- [ ] 多表未限定列自动改写；「各项目平均响应时效是多少」端到端成功（真实 LLM）。
- [ ] 50 条建议接口/页面/弹窗达标；默认 3 条；含集团/地区/项目三级问法。
- [ ] Watchdog `--offline` 与 `--live` 均 PASS，报告落盘。
- [ ] 旧 59 例 + 新增用例全绿；两份同步文件 md5 一致；`.env` 未变。
- [ ] 身份：admin 可见 12 个项目；viewer_huadong 只见华东 2 个；viewer_huanan 只见华南 2 个（行级策略仍按地区）。
- [ ] `py server.py` 在 8501 可启动，`/`、`/debug`、身份切换、敏感拦截均正常。
- [ ] 不打印/不落盘任何密钥；不新增必须安装的依赖。

## 11. 禁止事项

- 禁止改 `.env`、禁止回显密钥、禁止提交密钥。
- 禁止删除既有测试或放宽断言来"变绿"（需在 TEST_REPORT 说明）。
- 禁止改 `.env`；同步只同步清单内文件。
- 禁止在源码目录之外落任何代码/数据。
- 禁止为了过测试在 `execute_sql` 里吞掉异常或改口径。
