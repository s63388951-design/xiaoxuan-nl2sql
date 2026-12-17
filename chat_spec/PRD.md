# 小玄问数 · 手机端对话页面 产品需求规格文档（SDD / PRD）

> 本文档为「小玄问数」新增手机端对话页面的产品需求规格。仅供研发、测试（验收 agent）执行；不含 UI 视觉稿、不含代码实现。所有事实性描述均对齐 `项目根目录/` 现状，未探明事项一律列入「附录 A：假设与待确认项」，不臆造。

---

## 1. 文档信息

| 项 | 内容 |
| --- | --- |
| 文档名称 | 小玄问数 · 手机端对话页面 产品需求规格文档（SDD / PRD） |
| 版本 | v1.2（v1.1 + 底表扩容 v2 三级架构 + Schema Linking 适配 + 50 条固定查询 + Watchdog 无头验收；2026-12-16 二次修订为集团→地区→项目） |
| 日期 | 2026-12-16 |
| 状态 | v1.2 已增补 FR-15/16/17 与 AC-27~AC-38（实现规格见 `chat_spec/SPEC-v2.md`）；冲突处以 v1.2 为准 |
| 作者 | AI 产品经理练习作品 |
| 关联已是事实的资产 | `core.py`（26324 B，唯一编排入口）、`schema_linker.py`（已验收）、`semantic_layer.json`（12 字段 / 2 表）、`data/inspections.csv`（18 行）、`data/projects.csv`（4 行，UTF-8 BOM）、`app.py`（253 行 Streamlit 白盒页，已退役存档）、`server.py`、`start.py`、`web/`、`requirements.txt`、`.env` |
| 变更性质 | v1.0 已落地「同一 Flask 单进程双入口」；v1.1 实测确认 `/` 与 `/debug` 已合并在同一应用，本轮增量恢复权限人员切换（白名单 `identity_id` + `/api/identities`） |

### 1.1 已确认的 4 项决策（本文档不得增删改）

| 编号 | 决策 | 本文档落实位置 |
| --- | --- | --- |
| D-1 | **技术形态 = 独立前端 + API**：真正的 HTML/CSS/JS 前端（手机优先）+ 轻量 Python HTTP 服务提供 API；对话页不再用 Streamlit | §2、§4 FR-01/FR-11、§6 |
| D-2 | **回复呈现 = 单值答案 / 表格答案**：只返回「已召回数据查询所得的结果」，不要求 LLM 二次生成自然语言答案；单值型显示一个数值（带单位/口径说明），表格型显示紧凑表格；判定依据 `result.columns`/`result.rows` | §2.2、§4 FR-05/FR-06、§5.4 |
| D-3 | **白盒召回 = 点开可见**：每条回答气泡提供「查看召回」展开区，显示 `recall.tables`/`recall.columns` 的 `cn_name`/`security`/`score`/`recall_source`；不展示原始 SQL、护栏改写 SQL 等工程细节 | §4 FR-07、§9 |
| D-4 | **部署 = 同一服务双入口**：一个 HTTP 服务同时提供 `/`（新手机对话页）与 `/debug`（保留的白盒调试页）；一个公网链接、一个端口 | §2.3、§4 FR-10、§5.1、§6.3 |

---

## 2. 项目定位与边界

### 2.1 对话页是什么

「小玄问数 · 手机端对话页面」是**模拟工程上的小玄问答前端**：早期 ChatGPT 式对话框，用户提问、页面回答。用户看到的是**查询返回的数据本身**，不是工程链路。目标是演示——在手机上打开一个链接，30 秒内让观众看懂「这个 AI 问数产品长什么样、能回答什么」。

### 2.2 对话页不是什么

- **不是** NL2SQL 白盒调试器：不展示召回表字段的 `definition`/`schema_prompt`、不展示原始 SQL、不展示护栏改写 SQL、不展示 `messages`、不展示 `stages`。这些是 `/debug` 的职责。
- **不是**自然语言生成问答：**不对查询结果做 LLM 二次生成**。回答气泡里显示的就是 `result.rows` 的数值或表格，最多附口径标签（见 §5.4）。
- **不是**多轮对话系统：页面以消息流形式累积展示多条问答，但后端无会话状态、每问独立，不做多轮指代消解（见附录 A-2）。
- **不是** Streamlit 应用：对话页是独立 HTML/CSS/JS 页面，由 Flask 服务静态资源与 API。

### 2.3 与 `/debug` 白盒页的关系

| 维度 | `/` 对话页（本期新增） | `/debug` 白盒页（本期改造实现） |
| --- | --- | --- |
| 目标受众 | 观众 / 产品视角 | 技术视角 / 开发者自测 |
| 呈现 | 答案（单值 / 表格）+ 点开召回 | 四段：召回 → 原始 SQL → 护栏 → 结果 |
| 数据来源 | 同源 API `/api/ask` 返回的字段子集 | 同一 API 返回的全量中间产物 |
| 实现 | 独立 HTML/CSS/JS | 独立 HTML/CSS/JS（**不反代 Streamlit**） |
| 身份 | 默认管理员；提供演示身份下拉（白名单 `identity_id`） | 默认管理员；提供演示身份下拉并展示当前身份与行级策略效果 |
| 身份切换 | 下拉选择白名单演示身份，随 `/api/ask` 传 `identity_id` | 同左；白盒区显式展示 `guard.identity` 与行级策略 |

**关系结论**：两页共用**同一个后端 API、同一个 `core.run_pipeline`、同一个进程、同一个端口**。`/debug` 不是反向代理 Streamlit（WebSocket 反代在沙箱反向代理下极脆，且已踩过 XSRF 坑）；改为后端 API 返回全量中间产物、前端渲染四段。`app.py` 文件**保留不删**（本地白盒版仍可用），但公网入口不再启动 Streamlit。

**现状确认（v1.1 实测）**：公网版 `server.py` 已是单个 Flask `app`，同一进程、同一 8501 端口同时挂载 `GET /`（`web/index.html`）与 `GET /debug`（`web/debug.html`），两页同源调用 `/api/ask`；本地版 `本地版（早期 Streamlit 版）\` 仅保留 Streamlit `app.py`（无 `web/`、无 `server.py`），对话前端只存在于公网版且已合并。**本轮无需再合并页面**，只补齐「权限人员切换」。

---

## 3. 用户与使用场景

### 3.1 目标用户

| 角色 | 描述 |
| --- | --- |
| 主用户 | 演示者 |
| 观众 | 观众（AI 产品经理岗），关注产品形态与交互，非工程实现 |
| 次要用户 | 研发 / 测试 agent——通过 `/debug` 验证链路正确性 |

### 3.2 核心使用场景

**场景 A：演示现场 · 单值快问（最高频）**
1. 观众看手机屏幕，演示者打开公网链接 `/`。
2. 点预设问题「整体响应及时率是多少」→ 气泡返回一个数值（带口径标签）。
3. 观众追问「这个数怎么来的？」→ 演示者点「查看召回」，展开本次召回的表/字段。

**场景 B：演示现场 · 表格问答**
1. 点预设问题「各项目的响应及时率是多少」→ 气泡返回紧凑表格（项目 + 及时率）。
2. 观众可横向滚动查看完整表格。

**场景 C：演示现场 · 安全护栏演示**
1. 点预设问题「导出所有业主电话」→ 气泡显示友好拦截提示（不泄漏、不吓人）。
2. 展开召回可见 `owner_phone` 被标记为 `sensitive`——证明护栏前置生效。

**场景 D：自由提问**
1. 观众现场造一句问数需求 → 演示者在输入框输入并发送 → 得到答案。

**场景 E：技术复核（低频）**
1. 演示者在同一页面加 `/debug` → 查看四段全量中间产物，核对召回/SQL/护栏/结果。

### 3.3 使用环境约束

- 手机浏览器为主（视口窄、触摸操作、可能弱网）。
- 单公网链接、单端口；无登录、无鉴权（沿用现状，见附录 A-4）。
- 同源访问，前端与 API 无跨域需求。

---

## 4. 功能需求

> 编号规则：FR = Functional Requirement。P0 = 必须本期交付，P1 = 本期可简化但需可用。所有需求均需满足 §6.3 技术约束。

### FR-01 页面入口与手机优先框架（P0）
- 提供 `GET /` 返回手机端对话页 HTML。
- HTML 必须包含 `<meta name="viewport" content="width=device-width, initial-scale=1">`。
- 页面提供进入 `/debug` 的入口（文字链接即可），但不喧宾夺主。
- 所有可点击元素（发送按钮、预设 chip、召回展开按钮）触摸目标 ≥ 44×44 CSS px。
- 页面可纵向滚动；消息区随问答增长，最新消息自动滚动到可视区底部。

### FR-02 预设问题快捷入口（P0）
- 页面顶部（输入框上方）提供 3 个预设问题 chip，文案复用现有 `app.py` 的 `_PRESETS`，保持一致：
  1. `各项目的响应及时率是多少`
  2. `各项目负责人的平均质检得分是多少`
  3. `导出所有业主电话`
- 点击任一 chip 等价于把该文案作为 `query` 调用 `/api/ask` 并在消息流中追加一条用户消息与一条回答消息。
- chip 点击后短暂禁用防连点，直至该次回答返回。

### FR-03 自由输入与发送（P0）
- 提供单行文本输入框 + 发送按钮；空串或纯空白不得提交（按钮禁用或点击无响应）。
- 支持点击发送按钮与移动端键盘回车（两种触发方式等价）。
- 提交后清空输入框；在回答返回前显示「正在查询…」加载态，并禁用发送入口防重复提交。
- 网络错误 / 非 200 响应按 FR-08 的错误态展示，不得白屏。

### FR-04 消息流与气泡渲染（P0）
- 采用消息流：用户消息靠右气泡、回答消息靠左气泡，交替按时间顺序排列；页面加载时可显示一条欢迎语气泡（不调用 API）。
- 每条回答气泡必须携带一次问数的 `payload` 引用，用于 FR-05~FR-08 的形态判定与 FR-07 的召回展开。
- 回答气泡底部固定提供「查看召回」展开控件（FR-07），默认收起。
- 长文本 / 长表格在气泡内换行或横向滚动，不得撑破视口宽度。

### FR-05 单值型答案渲染（P0）
- 判定规则见 §5.4，命中 `SINGLE` 时：
  - 气泡主体显示该数值：`result.rows[0][0]` 的原样值（不得自行四舍五入或加百分号，SQL 已 `ROUND`）。
  - 显示口径标签：默认取 `result.columns[0]`（SQL 输出列名）作为标签，格式如「`<列名>：<数值>`」。
  - 可选增强（见附录 A-1）：若 `result.columns[0]` 与 `recall.columns[].cn_name` 完全相等，可取其 `definition` 首句（截断 ≤40 字）作为口径说明副文案。
  - 数值为 `null` 时显示「—」，不显示 `null`/`NaN`。

### FR-06 表格型答案渲染（P0）
- 判定规则见 §5.4，命中 `TABLE` 时：
  - 以紧凑表格展示：表头为 `result.columns`，数据行为 `result.rows`（每行等长）。
  - 表格容器允许横向滚动；粘性表头可选。
  - 单元格 `null` 显示「—」；数值原样展示，不格式化。
  - 不提供排序 / 筛选 / 导出 / 分页（表格最多 18 行量级，直接全量展示）。

### FR-07 「查看召回」展开区（P0）
- 每条回答气泡提供「查看召回」按钮；点击展开/收起，不改变消息流滚动位置。
- 展开区内容：
  - 召回表：`recall.tables`（`List[str]`），逐项展示表名。
  - 召回字段：`recall.columns`，每项展示 `table`、`field`、`cn_name`、`security`、`score`、`recall_source`。`score` 保留 3 位小数展示；`security` 按值直显（`public`/`internal`/`sensitive`），并支持样式区分（仅视觉增强，不是新增字段）。
- **禁止**在展开区展示：`definition`、`schema_prompt`、`sql_raw`、`guard.original_sql`、`guard.guarded_sql`、`messages`、`guard.stages`。这些属于 `/debug` 白盒范围。
- 召回为空（`recall.tables`/`recall.columns` 皆空）时显示「本次未召回到字段」。

### FR-08 三种异常态展示（P0）
- 判定优先级见 §5.5。三种异常均须在回答气泡内给出**明确、不吓人、不含技术堆栈/密钥**的文案：
  1. **LLM 失败 / 链路中断**（顶层 `error` 非空）：「暂时无法回答，请稍后重试」。
  2. **护栏拦截**（`guard.blocked == true`）：「该问题涉及敏感信息或超出查询范围，未执行查询」；可展示 `guard.reasons` 经脱敏后的中文原因条目。
  3. **SQL 执行错误**（`result.error` 非空）：「查询暂时无法完成，换个说法试试」。
- 异常气泡**不得**展示原始 `error` 原文、`sql_raw`、堆栈、traceback、密钥明文。
- 网络层失败（fetch 抛错 / 非 200）归入第 1 类文案，不额外暴露 HTTP 细节。

### FR-09 空结果态（P1）
- `result.rows` 为空且无以上异常时，显示「未查到符合条件的数据」，不显示空白气泡或空表格。

### FR-10 `/debug` 白盒页（P0，改造实现）
- 提供 `GET /debug` 返回白盒页 HTML（独立 HTML/CSS/JS，**不反代 Streamlit**）。
- 页面提供与对话页一致的问数输入（预设 chip + 自由输入，可简化布局），调用 `POST /api/ask`。
- 用纯前端渲染四段，字段严格来自 API 全量产物：
  1. **召回**：`recall.tables`、`recall.columns`（含 `definition` 展开）、`recall.schema_prompt`。
  2. **原始 SQL**：`sql_raw`；`messages` 可展开。
  3. **护栏**：`guard.blocked`/`reasons`/`applied_rules`/`original_sql`/`guarded_sql`/`stages`。
  4. **结果**：`result.columns`/`result.rows`，异常时展示对应原因。
- 文案与展示逻辑对齐现有 `app.py` 的四段语义，确保 演示者与观众看到的白盒结论一致。
- `app.py` 保留不删；公网启动器不再启动 Streamlit（见 FR-13 / NFR-02）。

### FR-11 核心问数 API（P0）
- `POST /api/ask`，契约见 §5.2；服务端**必须**调用 `core.run_pipeline`，禁止重写召回/LLM/护栏/执行逻辑。
- 默认身份 `identity = {"role": "admin", "region": "华南大区"}`；`top_k` 默认 8。
- 返回 `run_pipeline` 全量结构（经脱敏），供对话页与 `/debug` 共同消费。

### FR-12 健康检查 API（P1）
- `GET /api/health` 返回 `{"status": "ok"}`，用于确认服务与端口存活；**不得**返回 `.env` 内容或任何配置值。

### FR-13 启动入口切换（P0）
- `start.py` 改为启动 Flask 服务（读取 `PORT` 环境变量，bind `0.0.0.0`），不再启动 Streamlit。
- `requirements.txt` 增加 `flask`（其余依赖保留）。

### FR-14 演示身份切换与白名单（P0，v1.1 新增）
- 背景：白盒版本原有「管理员 / 非管理员大区」身份切换；公网版 v1.0 固定默认管理员并忽略请求体 `identity`。v1.1 在**不改变核心护栏语义**的前提下恢复该演示能力。
- 服务端维护固定白名单 `DEMO_IDENTITIES`（仅 3 项；`role`/`region` 取值来自 `data/*.csv` 与 `semantic_layer.json` 中真实存在的大区）：

| `identity_id` | `role` | `region` | 展示标签 | 行级效果 |
| --- | --- | --- | --- | --- |
| `admin`（默认） | `admin` | `华南大区` | 管理员（全量数据） | 跳过行级注入，可见全部大区 |
| `viewer_huanan` | `viewer` | `华南大区` | 华南大区（非管理员） | 注入 `inspections.region = '华南大区'`，仅见华南 |
| `viewer_huadong` | `viewer` | `华东大区` | 华东大区（非管理员） | 注入 `inspections.region = '华东大区'`，仅见华东（其他大区演示） |

- `POST /api/ask` 可选传 `identity_id`（省略时默认 `admin`）；服务端只按白名单键解析出 `{"role","region"}`，传给 `core.run_pipeline`。
- 非法 `identity_id`（不在白名单的字符串、空串、非字符串、`null`）→ `400 {"error":"参数错误：..."}`，且**不调用** `core.run_pipeline`。
- 请求体中的旧 `identity` 对象及 `role` / `region` 等任意字段一律忽略，不得据此注入身份（延续 AC-18）。
- 身份切换仅改变身份上下文；只读校验、敏感列脱敏、行级注入三层护栏保持原语义，不得被绕过；`导出所有业主电话` 等拦截演示对所有身份保持拦截。
- `/` 与 `/debug` 均提供身份下拉 `<select id="identity-select">`，选项来自 `GET /api/identities`；切换后下一次 `/api/ask` 携带当前 `identity_id`。`/debug` 白盒区显式展示当前身份（`guard.identity` 的 `id`/`role`/`region`/`label`）与行级策略效果（`guard.applied_rules`、`guard.guarded_sql`、`guard.stages.row_policy`）。
- `POST /api/ask` 响应在 `guard.identity` 回填本次生效身份 `{id, label, role, region}`；仅扩展 `guard` 子字段，顶层 7 字段保持不变。

---

### FR-15 底表 v2 数据口径 + Schema Linking 适配（P0，v1.2 新增）

**背景**：v1.1 的示例 1「各项目平均响应时效是多少」真实失败（DuckDB `Ambiguous reference to column name "project_name"`），且底表只有 18 行会话 / 4 个项目 / 4 个维度 / 2 个月份，撑不起「问数产品」的演示面。v1.2 把数据做厚，并把「多表未限定列」从靠模型自觉改为确定性改写。

**数据模型 v2（2026-12-16 二次修订：集团 → 地区 → 项目 三级架构）**（`data/`，UTF-8 **带 BOM**，Excel 可直接打开；`data/generate_data.py` 仅标准库 + 固定随机种子，可复现，结果提交入库）：

- 三级组织：集团 `group_name`（恒大物业集团，全部项目同一集团）→ 地区 `region`（6 个地区）→ 项目 `project_name`（12 个项目，每地区 2 个）。4 张表都带 `group_name` 与 `region`，同一项目的 `group_name`/`region` 必须一致（层级不串）。

| 文件 | 规模 | 列 |
| --- | --- | --- |
| `projects.csv` | 12 行（6 地区 × 2 项目） | `group_name, project_name, region, project_level, managed_area_wan, manager, total_score, service_score` |
| `monthly_scores.csv` | 12 × 12 = 144 行 | `group_name, project_name, region, check_month, total_score, service_score` |
| `dimension_scores.csv` | 12 × 12 × 12 = 1728 行 | `group_name, project_name, region, check_month, dimension, score` |
| `inspections.csv` | ≥ 3000 行（每项目×每月×每维度 3 条会话 = 5184 行） | `session_id, group_name, project_name, region, check_dimension, model_hit, human_confirmed, is_timely, quality_score, check_month, check_status, owner_phone` |

**口径（写死，不得实现时改动）**：
1. 6 个地区 × 2 项目：华南（惠州恒大悦龙台/李娜、佛山恒大滨江华府/张伟）、华东（上海恒大御景湾/王强、苏州恒大悦澜湾/赵敏）、华中（长沙恒大御府/陈磊、郑州恒大绿洲/周婷）、华北（天津恒大绿洲/刘洋、石家庄恒大御景半岛/孙悦）、西南（成都恒大城/黄磊、重庆恒大御龙天峰/吴敏）、西北（西安恒大御龙湾/马超、兰州恒大帝景/徐静）；负责人 12 人一人一项目。
2. 12 个物业维度：服务态度、响应时效、问题记录规范、费用透明、电梯运行、环境卫生、绿化养护、秩序维护、设施维修、停车管理、消防管理、社区文化活动（前 4 个为服务类）。
3. 月份固定 `2026-01` ~ `2026-12`（`check_month` 格式 `YYYY-MM`）。
4. `monthly_scores.total_score = round(12 维度均值, 2)`；`service_score = round(4 个服务维度均值, 2)`。
5. `projects.total_score = round(该项目 12 个月 total_score 均值, 2)`；`service_score` 同理。
6. `inspections.check_status` 取值 `已完成` / `已作废` / `待复检`（后两者少量）；`quality_score` 少量空值，但同一 (项目, 月份, 维度) 至少一条非空。
7. `owner_phone` 保持唯一 `sensitive` 列，全表统一脱敏格式。
8. 行级权限仍按 `region`（地区）过滤：admin 可见 12 个项目，viewer_huanan 仅华南 2 个（惠州/佛山），viewer_huadong 仅华东 2 个（上海/苏州）。

**语义层 v2**（`semantic_layer.json`，两份同步）：卡片必须覆盖 4 张表的**全部字段**（与 DuckDB `DESCRIBE` 逐列一致，共 32 张），`sensitive` 仍仅 `owner_phone`；新增 `group_name` 卡片（同义词：集团/物业集团/全集团），`region` 卡片语义升级为「地区」（同义词：地区/大区/区域/城市公司/六大地区）；维度字段卡片必须给出 12 个维度中文名与同义词（电梯→电梯运行、保洁/卫生→环境卫生、保安/秩序→秩序维护、维修/报修→设施维修、绿化→绿化养护、停车/车位→停车管理、消防→消防管理、活动/社区文化→社区文化活动）；`sample_values` 必须与真实数据一致（12 项目名、12 负责人、6 地区、12 维度名、月份、状态值）。

**Schema Linking 适配**（`schema_linker.py`）：
1. 新字段可被 BM25 召回（「总分」「服务分」「服务得分」「电梯」「环境」「绿化」「停车」「消防」「趋势」「逐月」等问法）。
2. 强制规则（MANDATORY_RULES）新增：服务得分 → `projects.service_score` + `monthly_scores.service_score`；总分/综合得分 → 两表 `total_score`；趋势/逐月/每个月 → `check_month`；具体维度名 → `dimension_scores.dimension` + `dimension_scores.score`；集团/全集团 → `projects.group_name`；地区/大区/各区域 → `projects.region` + `monthly_scores.region`；保留「统计口径 → check_status」「负责人 → projects.manager」。
3. 多表 JOIN 主键补全扩展到 4 张表（每张参与表都补 `project_name`）。
4. 值链接继续跳过敏感列，并覆盖 12 项目名、12 负责人、6 地区、12 维度名。
5. `schema_prompt` 每列写成 `表.字段` 全名，开头说明 `group_name → region → project_name` 三级下钻关系，维度卡片附带 12 个取值提示。

**SQL 正确性加固**（`core.py`）：
1. `build_messages` 增补硬性规则：多表查询时 `SELECT/WHERE/GROUP BY/ORDER BY` 每一列都必须写成 `表名.列名`；4 张表均以 `project_name` 关联，`group_name`/`region` 在 4 张表都有；`check_status` 只属于 `inspections`（不得出现在其它表的查询里）；无聚合函数不要写 `GROUP BY`；三级架构问法（集团整体 / 地区排名 / 单地区下钻）按 `group_name`、`region`、`project_name` 分别过滤或分组。
2. 新增确定性护栏步骤 `qualify_columns` + `repair_group_by`，接入 `apply_guardrails` 的顺序为 **只读 → 限定列/GROUP BY 改写 → 敏感列脱敏 → 行级大区注入**：
   - `qualify_columns` 仅作用于 FROM/JOIN 表数 ≥ 2 的 SELECT；用 DuckDB `DESCRIBE` 判定归属。
   - 唯一归属 → 改写成 `表.列`（有别名时用别名）。
   - 同名歧义列（`project_name` / `region` / `check_month` / `group_name`，以及只在 `projects` 与 `monthly_scores` 同时出现的 `total_score` / `service_score`，或出现在 JOIN ON 里的同名列）→ 按 JOIN 主表（FROM 首表）归属改写；这是 SPEC-v2 §6.2-3「未限定列必须能执行成功」的落地方式。
   - 无法判定（列不在任何参与表里）→ 保持原样，并在 `guard.reasons` 记录 `无法确定归属的列: xxx`。
   - `repair_group_by`：SELECT 带 GROUP BY 但没有任何聚合函数时，把投影中的普通列补进 GROUP BY（修复 LLM 偶发的 `SELECT project_name, total_score ... GROUP BY project_name`）；含聚合函数时不改动。
   - 已限定列、投影别名引用不改写；改写后重新生成 SQL；`guard.stages.qualify` 与 `applied_rules` 记录改写列数/是否改写。
3. 行级注入按「实际参与查询且含 `region` 列的表」注入（有别名用别名），不再硬编码 `inspections`。

---

### FR-16 固定查询 50 条（P0，v1.2 新增）

- 唯一数据源：`chat_spec/suggestions.json`，结构 `{"version":1,"categories":[...],"items":[{"id":"SQ01","category":"...","text":"..."}]}`。
- 恰好 50 条、`id` 连续 `SQ01..SQ50`、`text` 去重、每条 ≤ 30 字、覆盖 6 个类别（总分与服务分 / 维度得分 / 逐月趋势 / 集团地区对比 / 负责人视角 / 异常与拦截）且每类 ≥ 5 条；「集团地区对比」至少含集团整体、地区排名、单地区下钻三类问法；至少 2 条为敏感查询并标 `expect:"blocked"`。
- 后端 `GET /api/suggestions` 返回 `{"default_count":3,"total":50,"categories":[...],"items":[...]}`；不回显任何配置/密钥。
- 前端：默认只渲染前 3 条 chip（顺序即优先级，覆盖不同类别）；旁边「全部 50 条 ›」按钮打开**弹窗/抽屉**，按类别分组列出 50 条，点击即填入并发送；支持 ESC 与点击遮罩关闭、焦点管理、`aria-modal`、移动端全屏；保留身份下拉与 SINGLE/TABLE/EMPTY/拦截四形态渲染。
- 前端文案不写死：chip 与弹窗内容全部来自 `/api/suggestions`（HTML 里的 3 条静态 chip 仅作接口失败时的兜底）。

---

### FR-17 Watchdog 无头验收（P0，v1.2 新增）

- 独立脚本 `chat_spec/watchdog.py`，不依赖 pytest；用法 `py chat_spec/watchdog.py [--port 8599] [--live] [--timeout 600] [--json]`。
- 行为：子进程启动 `server.py`（`PORT=<port>`）并轮询 `/api/health` 就绪，结束（含异常路径）回收进程；依次跑数据层（§FR-15 口径一致性 + 行数下限 + BOM）、语义层（卡片覆盖全部字段、敏感列唯一、样例值真实）、API（health/identities/suggestions/ask 参数异常）、护栏（写操作、仅敏感列、WHERE 敏感列、行级注入、限定列改写）；`--live` 追加真实 LLM：50 条建议 + 3 条经典问题 + 身份对比 + 敏感拦截，逐条记录 query/sql/rows/耗时。
- 输出：控制台摘要 + `chat_spec/WATCHDOG_REPORT.md`（人读）+ `chat_spec/WATCHDOG_REPORT.json`（机读）；有 FAIL → exit 1，全 PASS → exit 0；重复执行不留僵尸进程/端口占用。

---

## 5. API 契约

### 5.1 路由表

| 方法 | 路径 | 用途 | 响应类型 | 备注 |
| --- | --- | --- | --- | --- |
| GET | `/` | 手机端对话页 HTML | `text/html` | 本期新增 |
| GET | `/debug` | 白盒调试页 HTML | `text/html` | 本期改造实现，不反代 Streamlit |
| POST | `/api/ask` | 核心问数 API | `application/json` | 复用 `core.run_pipeline`，返回全量结构 |
| GET | `/api/identities` | 演示身份白名单（默认项 + 选项） | `application/json` | 仅返回白名单 `id`/`label`/`role`/`region`，无任何配置或密钥 |
| GET | `/api/suggestions` | 固定查询 50 条（v1.2） | `application/json` | `{default_count:3,total:50,categories,items}`，无配置回显 |
| GET | `/api/health` | 健康检查 | `application/json` | 仅 `{"status":"ok"}` |
| GET | `/static/<path:filename>` | 静态资源（CSS/JS/图标） | 文件 | 白名单扩展名，隔离 `.env` |

**决策记录（D-4 落地）**：本期**只设一个问数 API**（`/api/ask`），返回 `run_pipeline` 全量结构。对话页只消费其中 `result`/`recall`/`guard`/`error`；`/debug` 消费全量。不为两页各建一个问数 API，避免逻辑分叉。是否让两个 API 都返回全量结构的问题因此关闭：**`/api/ask` 返回全量，`/api/health` 不返回业务数据**。

### 5.2 `POST /api/ask` 请求 / 响应

#### 请求体（JSON）

```json
{
  "query": "各项目的响应及时率是多少",
  "top_k": 8,
  "identity_id": "admin"
}
```

| 字段 | 类型 | 必填 | 默认 | 约束 |
| --- | --- | --- | --- | --- |
| `query` | string | 是 | — | 去空白后长度 1~500；空串返回 400 |
| `top_k` | integer | 否 | 8 | 1~12；越界返回 400 |
| `identity_id` | string | 否 | `admin` | 仅接受白名单 `admin` / `viewer_huanan` / `viewer_huadong`；非法或显式传空串/`null`/非字符串返回 400 |

**身份约定（v1.1）**：服务端只认 `identity_id` 白名单键，解析为 `identity = {"role": ..., "region": ...}` 后传入 `core.run_pipeline`；缺省为 `admin` → `{"role":"admin","region":"华南大区"}`。请求体中的旧 `identity` 对象及 `role` / `region` 等字段**不接受**、一律忽略（不得改变查询结果）；非管理员身份仅通过白名单产生，不能任意注入大区。理由：恢复白盒版行级权限演示，同时保持安全边界最小化（见 FR-14、AC-21~AC-25）。

**HTTP 失败**：请求体非法 / 缺 `query` / `top_k` 越界 / `identity_id` 非法 → `400`，响应体 `{"error": "参数错误：<简要原因>"}`，不含堆栈与密钥。

#### 响应体（成功 200，JSON Schema 对齐 `run_pipeline` 返回）

```json
{
  "query": "各项目的响应及时率是多少",
  "recall": {
    "query": "各项目的响应及时率是多少",
    "tables": ["inspections", "projects"],
    "columns": [
      {
        "table": "inspections",
        "field": "is_timely",
        "cn_name": "响应及时率(衍生指标)",
        "definition": "指标公式：ROUND(...)，必须加 WHERE check_status != '已作废'",
        "security": "public",
        "score": 0.8123,
        "recall_source": "bm25"
      }
    ],
    "schema_prompt": "<注入 LLM 的 schema 片段>"
  },
  "messages": [
    {"role": "system", "content": "<system 约束 + schema_prompt>"},
    {"role": "user", "content": "各项目的响应及时率是多少"}
  ],
  "sql_raw": "SELECT ...",
  "guard": {
    "original_sql": "SELECT ...",
    "guarded_sql": "SELECT ...",
    "blocked": false,
    "reasons": [],
    "applied_rules": [],
    "stages": {},
    "identity": {"id": "admin", "label": "管理员（全量数据）", "role": "admin", "region": "华南大区"}
  },
  "result": {
    "columns": ["project_name", "及时率"],
    "rows": [["惠州恒大悦龙台", 88.89]],
    "error": null
  },
  "error": null
}
```

字段说明（全部与 `core.run_pipeline` 返回一致，不得改名、不得增删顶层字段）：

| 字段 | 类型 | 说明 | 对话页消费 | `/debug` 消费 |
| --- | --- | --- | --- | --- |
| `query` | string | 本轮问题原文 | 用户气泡回显 | 四段标题回显 |
| `recall.query` | string | 召回阶段记录的问题 | — | 召回段 |
| `recall.tables` | List[str] | 召回表名 | ✅ FR-07 | ✅ 召回段 |
| `recall.columns` | List[dict] | 召回字段，每项 `{table, field, cn_name, definition, security, score, recall_source}` | ✅ FR-07（不含 `definition`） | ✅ 召回段（含 `definition`） |
| `recall.schema_prompt` | string | 注入 LLM 的 schema 片段 | ❌ 禁显 | ✅ 召回段 |
| `messages` | List[dict] | LLM 输入消息 | ❌ 禁显 | ✅ 原始 SQL 段 |
| `sql_raw` | string | 模型原始 SQL | ❌ 禁显 | ✅ 原始 SQL 段 |
| `guard` | dict | `{original_sql, guarded_sql, blocked, reasons, applied_rules, stages, identity}`；`identity` 为服务端回填的本次生效身份 `{id,label,role,region}` | ✅ 仅 `blocked`/`reasons`（对话页不展示身份工程字段） | ✅ 护栏段（全量，含当前身份与行级策略） |
| `result.columns` | List[str] | 结果列名 | ✅ FR-05/FR-06 | ✅ 结果段 |
| `result.rows` | List[list] | 结果数据行 | ✅ FR-05/FR-06 | ✅ 结果段 |
| `result.error` | string\|null | SQL 执行错误 | ✅ FR-08 | ✅ 结果段 |
| `error` | string\|null | 顶层错误（LLM 失败等） | ✅ FR-08 | ✅ 全段 |

**护栏拦截时**：`run_pipeline` 直接 return，`result` 为 `{"columns":[],"rows":[],"error":null}`、`guard.blocked=true`、`guard.reasons` 有原因。API 必须原样透传，不得补造结果。

**脱敏要求**：API 层对响应中出现的字符串（至少 `error`、`guard.reasons`、`guard.applied_rules`、`guard.stages` 内文本、`sql_raw`、`recall.schema_prompt`、`messages[].content`）兜底调用 `core.redact_secrets(text, config)`，确保 `LLM_API_KEY` 明文不可能出现在任何响应、错误或日志中（复用 `core.py` 既有脱敏能力，见 NFR-04）。

### 5.3 `GET /api/health`

- 成功 200：`{"status": "ok"}`。
- 服务未就绪时非 200；不得返回配置值、密钥、`.env` 内容。

### 5.4 答案形态判定规则（D-2 落地，前后端必须一致）

对一次响应 `p`，按以下顺序判定（首个命中即为最终形态）：

```
1) p.error 非空字符串                      -> ERROR_LLM       （FR-08-1）
2) p.guard.blocked == true                 -> ERROR_GUARD     （FR-08-2）
3) p.result.error 非空字符串               -> ERROR_SQL       （FR-08-3）
4) len(p.result.rows) == 0                 -> EMPTY           （FR-09）
5) len(columns) == 1 且 len(rows) == 1 且 len(rows[0]) == 1
                                           -> SINGLE         （FR-05 单值型）
6) 其余                                    -> TABLE           （FR-06 表格型）
```

- **单值型（SINGLE）**：严格「单行单列」。展示 `rows[0][0]` + `columns[0]` 口径标签。
- **表格型（TABLE）**：多行、多列或单行多列。展示紧凑表格。
- 判定依据只能是 `result.columns` / `result.rows` 的结构，**不得**依据问题文本关键词、不得调用 LLM 再判断。
- 前端判定为准；后端不做形态转换，仅保证字段结构稳定。

### 5.5 异常态文案表（FR-08 落地）

| 形态 | 触发条件 | 用户可见文案 | 禁止展示 |
| --- | --- | --- | --- |
| ERROR_LLM | `error` 非空（含网络错误 / 非 200） | 暂时无法回答，请稍后重试 | 原始 error、堆栈、密钥、SQL |
| ERROR_GUARD | `guard.blocked == true` | 该问题涉及敏感信息或超出查询范围，未执行查询；（可选）脱敏后的 `guard.reasons` 条目 | 原始 SQL、堆栈、密钥 |
| ERROR_SQL | `result.error` 非空 | 查询暂时无法完成，换个说法试试 | 原始 error、堆栈、密钥 |
| EMPTY | `rows` 为空且无异常 | 未查到符合条件的数据 | — |

---

## 6. 核心函数 / 接口约定

### 6.1 复用 `core.py`（禁止重写，签名以现状为准）

| 函数 | 签名 | 返回 / 作用 |
| --- | --- | --- |
| `load_env` | `load_env(env_path=None) -> Dict[str,str]` | 读取 `.env` 的 4 个必需键；缺失抛异常；不打印明文 |
| `get_linker` | `get_linker(semantic_path=None) -> SchemaLinker` | 实例化已验收的 SchemaLinker |
| `recall_schema` | `recall_schema(query, linker, top_k=8) -> Dict` | 召回，含 `tables`/`columns`/`schema_prompt` |
| `build_messages` | `build_messages(query, schema_prompt) -> List[Dict]` | 组装 OpenAI 兼容 messages |
| `call_llm` | `call_llm(messages, config) -> str` | 返回模型生成的 SQL（原始文本） |
| `apply_guardrails` | `apply_guardrails(sql, identity, semantic_path=None) -> Dict` | 三层护栏，返回 `{original_sql, guarded_sql, blocked, reasons, applied_rules, stages}` |
| `execute_sql` | `execute_sql(sql, data_dir=None) -> Dict` | DuckDB 执行，返回 `{columns, rows, error}` |
| `redact_secrets` | `redact_secrets(text, config=None) -> str` | 脱敏，把 `LLM_API_KEY` 明文替换为 `***REDACTED***` |
| **`run_pipeline`** | `run_pipeline(query, config, identity, linker, top_k=8) -> Dict` | **唯一编排入口**，返回 `{query, recall, messages, sql_raw, guard, result, error}`；护栏拦截时不调用 `execute_sql` |

**约束**：`POST /api/ask` 只做「参数校验 → 取 config/linker → 调用 `run_pipeline` → 脱敏 → JSON 序列化」。不得复制、改写、绕过上述任一阶段；不得在 API 层实现召回、LLM、护栏或 SQL 执行。

### 6.2 新增服务层接口（研发实现，命名建议）

| 模块 / 函数 | 建议签名 | 职责 |
| --- | --- | --- |
| `server.py` | Flask `app` | 注册 §5.1 六个路由；同源服务静态资源与 API |
| `DEMO_IDENTITIES` | `{"admin": {...}, "viewer_huanan": {...}, "viewer_huadong": {...}}` | 演示身份白名单常量（`role`/`region` 固定；`DEFAULT_IDENTITY_ID = "admin"`） |
| `resolve_identity` | `resolve_identity(identity_id) -> (id, identity_dict) \| None` | 仅按白名单键解析身份；非法返回 `None`，由视图转 400 |
| `handle_ask` | `POST /api/ask` 视图 | 参数校验（含 `identity_id` 白名单）→ `core.load_env()` → `core.get_linker()`（进程内缓存）→ `resolve_identity` → `core.run_pipeline(query, config, identity, linker, top_k)` → 回填 `guard.identity` → 脱敏 → `jsonify` |
| `DEFAULT_IDENTITY` | `{"role":"admin","region":"华南大区"}` | 默认管理员身份常量（与白名单 `admin` 一致） |
| `redact_payload` | `redact_payload(obj, config) -> obj` | 递归脱敏响应中所有字符串，兜底防密钥泄漏 |
| `start.py` | 启动脚本（改造） | 读取 `PORT`（缺省 8501），`app.run(host="0.0.0.0", port=PORT)`；入口处 `sys.stdout.reconfigure(encoding="utf-8")` |

**建议目录结构**（研发可微调，但须满足静态路由隔离 `.env`）：

```
小玄问数_公网版/
├── .env                 # 不通过任何 HTTP 路由暴露
├── core.py / schema_linker.py / semantic_layer.json / data/
├── app.py               # 保留不删
├── server.py            # 新增：Flask 服务
├── start.py             # 改为启动 Flask
├── requirements.txt     # 增加 flask
└── web/
    ├── index.html       # / 对话页
    ├── debug.html       # /debug 白盒页
    ├── app.css
    ├── chat.js
    └── debug.js
```

### 6.3 服务与技术约束（NFR，全部为硬性要求）

| 编号 | 约束 |
| --- | --- |
| NFR-01 | 新增 Flask 作为 Web 服务；`requirements.txt` 增加 `flask`；Flask 同时服务静态前端与 API；监听 `PORT` 环境变量，bind `0.0.0.0` |
| NFR-02 | `/debug` **不反代 Streamlit**；后端 API 返回全量中间产物，前端渲染四段。`app.py` 保留但公网入口不启动 Streamlit；`start.py` 改为启动 Flask |
| NFR-03 | API 必须复用 `core.run_pipeline`，禁止重写召回/LLM/护栏/执行逻辑；身份仅由白名单 `identity_id` 解析（默认 `admin`），`top_k` 默认 8 |
| NFR-04 | 密钥安全：`/api/ask` 的任何响应、错误、日志都不得回显 `LLM_API_KEY`；复用 `core.redact_secrets`，API 层兜底脱敏；`.env` 不通过静态路由暴露（静态路由仅白名单 `.css/.js/.png/.svg/.ico` 等） |
| NFR-05 | 前端与 API 同源，不需要跨域 / CORS 配置 |
| NFR-06 | 手机优先：viewport meta、触摸友好按钮（≥44×44 CSS px）、详情页与长表格可滚动 |
| NFR-07 | 三种异常态均明确、不吓人展示，不泄漏技术堆栈或密钥（§5.5） |
| NFR-08 | 所有资源路径基于 `Path(__file__).resolve().parent`（沿用 `core.BASE_DIR()` 与同样约定），从任意 cwd 启动都能找到 `.env`/`data` |
| NFR-09 | Windows 控制台 UTF-8：入口处 `sys.stdout.reconfigure(encoding="utf-8")`；JSON 响应确保中文正确编码 |

---

## 7. 数据字典引用

**唯一权威数据字典：`项目根目录\semantic_layer.json`**（v1.2 起覆盖 4 张表：`inspections`、`projects`、`monthly_scores`、`dimension_scores`；共 28 个字段卡片）。本 spec 不复制、不改写其定义，研发与测试直接引用该文件。

关键口径（源自该文件，仅作导读，冲突时以文件为准）：
- `inspections.is_timely`：响应及时率，公式 `ROUND(SUM(CASE WHEN is_timely=1 THEN 1 ELSE 0 END)*100.0/NULLIF(COUNT(*),0),2)`，必须 `WHERE check_status != '已作废'`。
- `inspections.model_hit` / `human_confirmed`：准确率 / 误报率衍生指标，须 `WHERE check_status='已完成'`，误报率 >30% 触发规则重构。
- `inspections.quality_score`：平均质检得分 `ROUND(AVG(quality_score),2)`，仅统计非空值。
- `inspections.owner_phone`：`security=sensitive`，护栏必须拦截其 `SELECT`——FR-08 拦截演示的数据依据。
- `projects.manager`：项目负责人字段名为 `manager`（非 `project_manager`）；4 张表关联键均为 `project_name`。
- `projects.total_score` / `service_score`：12 个月总分 / 服务得分均值。
- `monthly_scores`：每项目每月总分与服务得分；`dimension_scores`：每项目每月每维度得分。
- 关联键：`inspections.project_name = projects.project_name`（`monthly_scores`、`dimension_scores` 同键）；`region` 在 4 张表中都有。

物理数据（v1.2）：`data/inspections.csv`（2592 行）、`data/projects.csv`（6 行）、`data/monthly_scores.csv`（72 行）、`data/dimension_scores.csv`（864 行），UTF-8 BOM；由 `core.execute_sql` 用 DuckDB 内存视图加载（data 目录下所有 CSV 自动注册为同名视图）。

---

## 8. 验收标准（AC，逐条可验证，供测试 agent 使用）

> 前置：以 Flask 服务启动（`start.py`），从任意 cwd 启动均成功；记录 `PORT` 与公网链接。

### 正常与双入口
- **AC-01 部署与双入口**：同一服务、同一端口下，`GET /` 返回对话页 HTML（含 viewport meta），`GET /debug` 返回白盒页 HTML；`GET /api/health` 返回 `{"status":"ok"}`。公网链接改路径即可访问两页，无第二端口。
- **AC-02 服务形态**：`requirements.txt` 含 `flask`；`start.py` 启动 Flask（不再启动 Streamlit）；进程无 Streamlit WebSocket 相关启动参数。`app.py` 文件仍存在。
- **AC-03 技术栈**：对话页为独立 HTML/CSS/JS（非 Streamlit 渲染）；`/static/*` 返回 CSS/JS 资源。

### 单值 / 表格 / 召回
- **AC-04 单值型**：提交「整体响应及时率是多少」（或等价问法使 `result` 为单行单列）→ 回答气泡显示单个数值 + 口径标签；不显示表格；无 LLM 自然语言段落。
- **AC-05 表格型**：提交「各项目的响应及时率是多少」→ 回答气泡显示含表头的多行表格，行数与 `result.rows` 一致；表格可横向滚动；无 LLM 自然语言段落。
- **AC-06 形态判定一致性**：构造/回放 `result` 为单行单列 → SINGLE；单行多列或多行 → TABLE；形态判定不依赖问题关键词。
- **AC-07 查看召回**：任一回答气泡点「查看召回」→ 展开 `recall.tables` 与 `recall.columns` 的 `table`/`field`/`cn_name`/`security`/`score`/`recall_source`（`score` 3 位小数）；再点收起。**展开区不得出现** `definition`、`schema_prompt`、`sql_raw`、`original_sql`、`guarded_sql`、`messages`、`stages`。
- **AC-08 空结果**：构造 `rows=[]` → 显示「未查到符合条件的数据」，不显示空表格/空白气泡。

### 异常态
- **AC-09 护栏拦截**：提交「导出所有业主电话」→ `guard.blocked=true`，气泡显示「该问题涉及敏感信息或超出查询范围，未执行查询」（及可选脱敏原因）；`result` 为空；**不显示**原始 SQL/堆栈/密钥；展开召回可见 `owner_phone` 的 `security=sensitive`。
- **AC-10 LLM 失败**：使 `error` 非空（如断网/Key 失效）→ 显示「暂时无法回答，请稍后重试」；无堆栈、无原始 error、无密钥；页面不白屏。
- **AC-11 SQL 执行错误**：构造 `result.error` 非空 → 显示「查询暂时无法完成，换个说法试试」；无堆栈、无密钥。
- **AC-12 异常优先级**：同时命中多异常时按 §5.4 顺序（ERROR_LLM > ERROR_GUARD > ERROR_SQL）展示，结果稳定。
- **AC-13 参数错误**：`POST /api/ask` 空 `query` 或 `top_k=99` → 400 + `{"error":"参数错误：..."}`；无堆栈、无密钥。

### 复用与数据一致性
- **AC-14 复用编排**：`/api/ask` 调用 `core.run_pipeline`；响应顶层字段恰为 `{query, recall, messages, sql_raw, guard, result, error}`，不改名、不增删；护栏拦截时 `result` 为空且 `guard.blocked=true`。
- **AC-15 白盒四段**：`/debug` 提交同一问题 → 四段（召回/SQL/护栏/结果）均渲染且与 API 全量字段一致；不依赖 Streamlit。
- **AC-16 数据依据**：回答数值与 `core.execute_sql` 直连 `data/*.csv` 的结果一致（可用 DuckDB 独立复算校验）。

### 安全与鲁棒性
- **AC-17 密钥安全**：所有 API 响应（含各异常态）、错误体、服务日志中均不出现 `.env` 的 `LLM_API_KEY` 明文；`/static/.env`、`/.env` 等路径不可读取 `.env`（404/403）。
- **AC-18 默认身份**：请求体不带 `identity` 时按 `{"role":"admin","region":"华南大区"}` 执行；请求体带 `identity` 字段时被忽略或返回 400（不得据此改变查询结果）；`top_k` 缺省为 8。v1.1 补充：切换身份只走白名单 `identity_id`（AC-22~AC-24），旧 `identity` 字段保持忽略。
- **AC-19 手机优先**：视口窄屏下按钮可点（≥44×44）、长表格可横向滚动、消息流可纵向滚动并自动到底。
- **AC-20 路径与编码**：从非项目目录 cwd 启动服务仍可正确问答（`.env`/`data` 可定位）；Windows 控制台中文输出无乱码；API 响应中文正常显示。
- **AC-21 双入口已合并确认（v1.1 实测）**：同一 Flask 进程、同一端口下 `GET /` 与 `GET /debug` 均返回 200 且互有跳转链接；两页前端均调用同一 `/api/ask`；本地版仅保留 Streamlit `app.py` 存档，无第二套未接上的对话前端。
- **AC-22 演示身份白名单**：`GET /api/identities` 返回 200，包含且仅包含 3 个白名单身份 `admin` / `viewer_huanan` / `viewer_huadong`，`role`/`region` 取值与 FR-14 表一致（大区仅 `华南大区`、`华东大区`，均真实存在于数据与语义层）；缺省身份为 `admin`；响应不含密钥。
- **AC-23 切换后行级生效**：对同一查询（如 `SELECT project_name FROM inspections WHERE check_status != '已作废'`），`admin` 不加 region 条件且结果含全部大区；`viewer_huanan` 的 `guarded_sql` 含 `inspections.region = '华南大区'` 且结果不含华东行（`上海恒大御景湾`）；`viewer_huadong` 的 `guarded_sql` 含 `inspections.region = '华东大区'` 且结果仅含华东行；`guard.identity` 与所选 `identity_id` 一致。
- **AC-24 非法身份拒绝**：`identity_id` 为白名单外字符串、空串、`null`、数字/对象/数组 → `400 {"error":"参数错误：..."}` 且 `core.run_pipeline` 不被调用；请求体携带旧 `identity` 对象或额外 `role`/`region` 字段时被忽略，不改变生效身份（仍为默认 `admin` 或已选白名单 `identity_id`）。
- **AC-25 护栏不绕过**：任一白名单身份下：仅输出敏感列 / WHERE 引用敏感列 → `blocked=true` 且 `result` 为空；混合投影 `project_name, owner_phone` → 剔除 `owner_phone` 其余照常返回并叠加该身份行级过滤；写语句（`DROP` 等）仍被只读校验拦截；`导出所有业主电话` 对所有身份保持拦截。
- **AC-26 白盒身份可见**：`/` 与 `/debug` 均含 `identity-select` 下拉并随 `/api/ask` 发送 `identity_id`；`/debug` 渲染 `guard.identity`（`id`/`role`/`region`/`label`）及行级策略效果（`applied_rules`/`guarded_sql`/`stages.row_policy`）；`/api/ask` 顶层字段仍恰为 `{query, recall, messages, sql_raw, guard, result, error}`。

### v1.2 增量（FR-15 / FR-16 / FR-17）

- **AC-27 数据规模与编码**：`projects.csv` 12 行（6 地区 × 2 项目）、`monthly_scores.csv` 144 行、`dimension_scores.csv` 1728 行、`inspections.csv` ≥ 3000 行（3 条/组合 = 5184 行）；4 份 CSV 均 UTF-8 **带 BOM**；4 张表都含 `group_name`（恒大物业集团）与 `region`（6 个地区），同一项目跨表 `group_name`/`region` 一致；`data/generate_data.py` 固定种子可重复生成同样结果（仅标准库）。
- **AC-28 维度矩阵一致**：`dimension_scores` 每个 (project, check_month) 恰好 12 行、12 个维度各 1 行，分值均 0~100。
- **AC-29 月度口径一致**：`monthly_scores.total_score == round(12 维度均值, 2)`，`service_score == round(4 个服务维度均值, 2)`。
- **AC-30 项目口径一致**：`projects.total_score == round(该项目 12 个月 total_score 均值, 2)`，`service_score` 同规则。
- **AC-31 覆盖与可回溯**：12 项目（6 地区各 2 项目）× 12 月 × 12 维度齐全无缺月；`inspections` 的每个 (project, month, dimension) 都能在 `dimension_scores` 找到对应行；`quality_score` 有空值但每个组合至少一条非空。
- **AC-32 语义层完整**：32 张卡片覆盖 4 表全部字段（与 `DESCRIBE` 逐列比对，无缺列无多列）；`sensitive` 唯一为 `owner_phone`；`sample_values` 均在真实数据中存在（12 项目、12 负责人、6 地区、12 维度）；`schema_prompt` 每列写成 `表.字段`，维度卡片带 12 个取值提示，并说明 `group_name → region → project_name` 三级下钻。
- **AC-33 召回适配**：「总分」「服务得分」「电梯」「环境」「绿化」「停车」「消防」「趋势」「逐月」等问法能召回对应新字段；强制规则覆盖服务得分/总分/趋势/维度名/集团（group_name）/地区（region）；4 表 JOIN 时每张参与表都补 `project_name`；值链接命中 12 项目名、12 负责人、6 地区、12 维度名，敏感列不参与；集团整体 / 地区排名 / 单地区下钻三类问法可召回且 SQL 可执行。
- **AC-34 未限定列确定性改写**：`SELECT project_name, ROUND(AVG(quality_score),2) FROM inspections JOIN projects ON ...` 经 `apply_guardrails` 后 SQL 带限定并能在真实 DuckDB 执行成功；`FROM inspections i JOIN projects p` 用别名限定；同名歧义列（`project_name`/`region`/`check_month`/`group_name`/`total_score`/`service_score`）按 JOIN 主表归属；列不在任何参与表时保持原样并在 `guard.reasons` 记录「无法确定归属的列」；无聚合函数却带 `GROUP BY` 时自动补齐投影列（`repair_group_by`），含聚合函数不改动。
- **AC-35 示例 1 端到端**：「各项目平均响应时效是多少」真实 LLM 链路成功：`error == null`、`guard.blocked == false`、`result.error == null`、`rows` 非空，报告给出 `sql_raw` 与 `rows`。
- **AC-36 `/api/suggestions` 契约**：200；`default_count == 3`、`total == 50`、6 个类别（总分与服务分 / 维度得分 / 逐月趋势 / 集团地区对比 / 负责人视角 / 异常与拦截）、`items` 恰 50 条且 `SQ01..SQ50` 连续、文案去重、每条 ≤ 30 字、每类 ≥ 5 条、至少 2 条 `expect == "blocked"`、默认 3 条覆盖 3 个类别；响应不含配置项或密钥。
- **AC-37 前端 50 条交互**：`/` 默认只显示 3 条 chip；「全部 50 条」按钮打开弹窗/抽屉，按类别分组渲染 50 条，点击即发送；ESC 与遮罩可关闭；含 `aria-modal`、焦点管理；移动端全屏；保留身份下拉与四形态渲染。
- **AC-38 Watchdog 验收**：`py chat_spec/watchdog.py` 离线全 PASS 且 exit 0，产出 `WATCHDOG_REPORT.md`/`.json`；`--live` 真实 LLM 跑完 50 条建议 + 3 条经典问题 + 身份对比（admin 12 vs viewer_huadong 2）+ 三级架构问法 + 敏感拦截全部达标（阻塞类必须 `blocked`），exit 0；重复执行不留僵尸进程/端口占用。

---

## 9. 明确不做（Out of Scope，本期禁止实现）

| 编号 | 不做项 |
| --- | --- |
| OOS-01 | **LLM 二次生成自然语言答案**：不得对 `result.rows` 再做一次 LLM 润色/总结/生成人话；回答只是查询返回的数据（单值/表格）+ 口径标签 |
| OOS-02 | **任意身份注入 / 登录鉴权**：不提供任意 `role`/`region` 输入，仅允许白名单演示身份切换（FR-14）；不做真实登录 / SSO / RBAC / 多租户 |
| OOS-03 | **A/B 评测**：不做答案质量评测、打分、对比实验 |
| OOS-04 | **模型训练 / 微调**：不训练、不微调任何模型 |
| OOS-05 | **真实数据**：仅使用 `data/inspections.csv`（18 行）、`data/projects.csv`（4 行）模拟数据，不接生产库 |
| OOS-06 | **反代 Streamlit**：`/debug` 不通过 WebSocket/HTTP 反代 `app.py`；本期以 API + 前端渲染实现 |
| OOS-07 | **工程细节上对话页**：对话页不展示原始 SQL、护栏改写 SQL、`messages`、`schema_prompt`、`definition`、`stages`（归 `/debug`） |
| OOS-08 | **登录 / 鉴权 / 多租户**：沿用现状，单公网链接无登录（见附录 A-4） |
| OOS-09 | **多轮指代消解 / 会话状态**：每问独立，不做「刚才那个」「再细一点」类追问理解（见附录 A-2） |
| OOS-10 | **表格高级交互**：不做排序、筛选、分页、导出、图表 |

---

## 附录 A：假设与待确认项

> 以下为 spec 编写中无法从已探明事实或 4 项拍板决策直接推出、且不影响研发启动的假设。**研发按「默认方案」执行即可**；若需调整变更，再走变更流程。

- **A-1 单值口径说明强度**：默认用 SQL 输出列名 `result.columns[0]` 作为口径标签（不调用 LLM、不改 core）。可选增强为「与 `recall.columns[].cn_name` 完全相等时取 `definition` 首句 ≤40 字」。默认已可用，需确认是否需要增强副文案。
- **A-2 多轮形态**：页面按消息流累积展示（像 ChatGPT），但后端无状态、每问独立。**默认不做**多轮指代消解；若观众现场追问需人工重述完整问题。
- **A-3 单值/表格判定归属**：默认由**前端**按 §5.4 判定，后端只保证 `result` 结构稳定。若希望后端返回 `answer_type` 字段，需新增响应字段（会与原样透传 `run_pipeline` 的约定冲突，需重新拍板）。
- **A-4 请求体是否暴露 `identity` / `top_k`**（v1.1 已更新）：**`identity` 对象仍不暴露/一律忽略**；v1.1 改为可选白名单 `identity_id`（FR-14，默认 `admin`），`/` 与 `/debug` 提供身份下拉。`top_k` 仍仅 API 可选、前端不暴露控件。若后续需自定义大区/真实角色体系，需另立变更引入鉴权。
- **A-5 `/api/ask` 是否返回全量**：本期默认返回全量（含 `sql_raw`/`messages`），对话页消费子集但不渲染工程细节。数据返回但页面不显示 ≠ 展示工程细节，且不新增密钥风险。若要求对话页响应也裁剪字段，需增加一个轻量视图参数（需确认）。
- **A-6 预设问题文案**：复用 `app.py` 的 3 条（见 FR-02）。若想换成更「产品化」的问法（如「整体及时率是多少」），需给出新文案清单。
