# 小玄问数 · 手机端对话页面 Flask 服务 —— 测试报告

- 测试脚本：`chat_spec/test_chat_api.py`（纯 Python + assert + 手写 runner，零第三方依赖）
- 执行命令：`py chat_spec/test_chat_api.py`（cwd：项目根目录，Python 3.12.10）
- 测试方式：`flask app.test_client()`；v1.0 用例 `patch("server.core.run_pipeline")`，v1.1 的 TC27/TC28 仅 `patch("server.core.call_llm")` 并走真实召回 → 护栏 → DuckDB 执行；**全程未真实调用 LLM**；`core.load_env()` 仅本地读 `.env`。
- 依据：PRD.md 第 8 章 AC-01~AC-26（v1.1 增补 AC-21~AC-26）、§5.4 形态判定、§5.5 异常文案、FR-14 身份白名单。
- 变更记录：v1.0 为接口/静态基线；v1.1（2026-12-15 晚）实测确认双入口已合并，并新增白名单演示身份切换，改动 `server.py`、`web/`、`chat_spec/PRD.md`、`spec/PRD.md`、`AGENTS.md`（两份同步）与测试脚本。

---

## 逐条用例

### TC01（AC-01）双入口 · 对话页
- **输入**：`GET /`
- **预期**：200；含 viewport meta；含 3 条预设问题文案。
- **实际**：200；`name="viewport"` 命中；三条文案「各项目的响应及时率是多少」「各项目负责人的平均质检得分是多少」「导出所有业主电话」均命中。
- **结果**：PASS

### TC02（AC-01）双入口 · 白盒页
- **输入**：`GET /debug`
- **预期**：200；含四段关键词（召回 / SQL / 护栏 / 结果）。
- **实际**：200；四个关键词全部命中。
- **结果**：PASS

### TC03（AC-01 / AC-03）健康检查
- **输入**：`GET /api/health`
- **预期**：200 且 JSON 恰为 `{"status":"ok"}`。
- **实际**：200，JSON 相等。
- **结果**：PASS

### TC04（AC-03）静态资源
- **输入**：`GET /static/app.css`、`GET /static/chat.js`
- **预期**：均 200；Content-Type 分别含 `css` / `javascript`。
- **实际**：均 200；类型分别命中 `css`、`javascript`。
- **结果**：PASS

### TC05（AC-17）`.env` 不可读取
- **输入**：`GET /.env`、`/static/.env`、`/static/../.env`、`/static/%2e%2e/.env`
- **预期**：全部非 200（404/403）；响应体不含 `LLM_API_KEY` 明文、不含 `glm-`、`ak-`。
- **实际**：4 条路径均非 200；响应体三项敏感检查均未命中。
- **结果**：PASS

### TC06（AC-13）参数错误 · query
- **输入**：`POST /api/ask` body 分别为 `{}`、`{"query":""}`、`{"query":"    "}`
- **预期**：400 且 error 含「参数错误」。
- **实际**：三种输入均 400，error 含「参数错误」。
- **结果**：PASS

### TC07（AC-13）参数错误 · top_k 越界
- **输入**：`POST /api/ask {"query":"x","top_k":99}`（附测 `top_k=0`）
- **预期**：400 且 error 含「参数错误」。
- **实际**：两种越界值均 400，error 含「参数错误」。
- **结果**：PASS

### TC08（AC-14）复用编排 · 顶层字段
- **输入**：mock `core.run_pipeline` 返回标准结构；`POST /api/ask {"query":"x"}`
- **预期**：200；顶层字段恰为 `{query,recall,messages,sql_raw,guard,result,error}`，不增删。
- **实际**：200；字段集合精确相等；mock 被调用。
- **结果**：PASS

### TC09（AC-14 / AC-18）identity 被忽略
- **输入**：body 带 `"identity":{"role":"viewer"}`；mock 捕获调用参数
- **预期**：`run_pipeline` 第 3 个位置参数仍为 `{"role":"admin","region":"华南大区"}`。
- **实际**：第 3 个位置参数等于默认管理员身份，未被请求体覆盖。
- **结果**：PASS

### TC10（AC-18）默认 top_k
- **输入**：body 不带 `top_k`；mock 捕获调用参数
- **预期**：`run_pipeline` 收到的 `top_k == 8`。
- **实际**：缺省值为 8。
- **结果**：PASS

### TC11（AC-09）护栏拦截原样透传
- **输入**：mock 返回 `guard.blocked=True`、`guard.reasons=["业主手机号属敏感列"]`、`result={"columns":[],"rows":[],"error":None}`；`POST /api/ask {"query":"导出所有业主电话"}`
- **预期**：200；`guard.blocked==True`、`result.rows==[]`；不补造结果。
- **实际**：200；blocked 为 True，rows 为空，result 与 reasons 均原样透传。
- **结果**：PASS

### TC12（AC-17）响应脱敏
- **输入**：取 `core.load_env()` 的真实 key 值植入 mock 的 `error` 字段；`POST /api/ask {"query":"x"}`（测试脚本不打印该值）
- **预期**：响应 JSON（dumps 后）不含该 key 明文。
- **实际**：响应 JSON 不含该明文，且出现 `***REDACTED***`，证明 `redact_payload` 生效。
- **结果**：PASS

### TC13（AC-16 静态）前端形态判定与文案
- **输入**：静态读取 `web/chat.js`，提取 `classify()` 源码
- **预期**：包含 6 种形态字符串且优先级 `error → guard → result.error → rows 空 → 单行单列 → TABLE`；文案与 PRD §5.5 一致。
- **实际**：6 个分支齐全，return 语句位置严格递增；`guard.blocked === true` / `result.error` / `rows.length === 0` / `columns.length === 1 && rows[0].length === 1` 判定齐备；4 条异常文案逐字命中 §5.5。
- **结果**：PASS
- 备注：任务指定挂 AC-16；按 PRD 语义此静态项实际覆盖 AC-06 / AC-12，编号仅沿任务要求，不影响结论。

### TC14（AC-07 静态）查看召回白名单渲染
- **输入**：静态读取 `web/chat.js`，提取 `buildRecall()` 源码
- **预期**：渲染 `cn_name`/`security`/`score`/`recall_source`（及 table/field）；展开区不含 `schema_prompt`/`definition`/`sql_raw`/`guarded_sql`/`stages`。
- **实际**：6 个允许字段全部渲染；7 个禁显字段（含 `original_sql`、`messages`）均未出现；源码中仅见 `xx-answer__definition` 空插槽 className，无 `c.definition` / `result.definition` 数据读取。
- **结果**：PASS

### TC15（AC-02）启动形态
- **输入**：静态读取 `start.py`、`requirements.txt`
- **预期**：启动 Flask（含 `app.run` 或 `server.app`），不含 `streamlit run`；requirements 含 `flask`。
- **实际**：`start.py` 含 `app.run(host="0.0.0.0", port=PORT)` 且无 `streamlit run`；`requirements.txt` 含 `flask`。
- **结果**：PASS

### TC16（AC-20 静态）路径基准
- **输入**：静态读取 `server.py`
- **预期**：关键路径基于 `Path(__file__).resolve().parent` 或 `BASE_DIR`。
- **实际**：`BASE_DIR = Path(__file__).resolve().parent`，`WEB_DIR = BASE_DIR / "web"` 命中。
- **结果**：PASS

---

## 真实输出（脚本 stdout 原样）

```
========================================================================
小玄问数 · 手机端对话页面回归测试（mock core.run_pipeline，零 LLM 调用）
========================================================================
[PASS] TC01  AC-01        OK
[PASS] TC02  AC-01        OK
[PASS] TC03  AC-01/AC-03  OK
[PASS] TC04  AC-03        OK
[PASS] TC05  AC-17        OK
[PASS] TC06  AC-13        OK
[PASS] TC07  AC-13        OK
[PASS] TC08  AC-14        OK
[PASS] TC09  AC-14/AC-18  OK
[PASS] TC10  AC-18        OK
[PASS] TC11  AC-09        OK
[PASS] TC12  AC-17        OK
[PASS] TC13  AC-16(静态)    OK
[PASS] TC14  AC-07(静态)    OK
[PASS] TC15  AC-02        OK
[PASS] TC16  AC-20(静态)    OK
------------------------------------------------------------------------
汇总：共 16 例，PASS 16，FAIL 0，通过率 100.0%
========================================================================
```

- 进程退出码：`0`

---

## v1.0 基线汇总与结论（历史记录）

> 注：以下为 v1.0 首轮 16 例记录；脚本随后补充了 TC17~TC21（围栏/列级脱敏/值链接），到 v1.1 共 29 例，最终口径见文末「v1.1 增量」。

| 指标 | 数值 |
| --- | --- |
| 用例总数 | 16 |
| PASS | 16 |
| FAIL | 0 |
| 通过率 | 100.0% |
| 失败用例清单 | 无 |

**结论**：本轮 16 条必测用例全部通过，覆盖双入口与健康检查、静态资源与 `.env` 隔离、参数校验、编排复用与顶层字段契约、默认身份与 top_k、护栏原样透传、密钥脱敏以及前端形态判定/召回白名单/启动形态/路径基准的静态核对。**无需返工**。

**测试边界说明（供主 agent 判断）**：
1. 本轮为接口 + 前端源码静态回归，未用浏览器执行 `chat.js`，AC-04/AC-05/AC-08/AC-10/AC-11/AC-12/AC-15/AC-19 的真实 DOM 渲染与触摸尺寸未在运行时验证；classify 逻辑已通过 TC13 静态核对，但气泡渲染效果建议补一轮真机/浏览器走查。
2. `run_pipeline` 全程被 mock，未验证召回→LLM→护栏→DuckDB 执行的真实链路数据一致性（AC-16 数据依据项）。
3. `core.load_env()` 实际读到了 `.env`（TC05/TC12 依赖），未出现 FAIL；若部署环境缺 `.env`，TC12 会给出明确 FAIL。

---

## v1.1 增量（2026-12-15 晚）：双入口合并确认 + 权限人员切换

### 1. 现状实测结论（合并判定）

| 检查项 | 实测证据 | 结论 |
| --- | --- | --- |
| 公网版是否同一 Flask 应用 | `server.py` 只有一个 `app = Flask(__name__, ...)`；改造前 `/` 在 L91-94、`/debug` 在 L97-100，改造后 `/` L117、`/debug` L123 同 app 同端口 8501 | 是 |
| 白盒页是否完整可用 | 实跑 `py server.py`：`GET /` → 200（含 `href="/debug"`）；`GET /debug` → 200（含四段关键词「召回/SQL/护栏/结果」、返回链接 `href="/"`）；`GET /static/debug.js` → 200（调用 `/api/ask`） | 是 |
| 两页是否共用一条链路 | `web/chat.js` 与 `web/debug.js` 均 `fetch("/api/ask")`；`server.py` 仅一个问数 API 调用 `core.run_pipeline` | 是 |
| 本地版对话前端是否存在 | 本地版（早期 Streamlit 版）无 `web/`、无 `server.py`，只有已退役 Streamlit `app.py`（白盒页存档，不启动） | 无独立对话前端；对话前端只在公网版且已合并 |

**现状结论**：前端对话版与白盒页面版**已经在公网版同一个 Flask 单进程/单端口合并**，本轮无需再合并；用户感受到"没有权限人员切换"是因为公网版 v1.0 把身份固定为默认管理员并忽略请求体 `identity`，且两页没有切换 UI/接口。本轮据此新增白名单 `identity_id` 切换、`GET /api/identities`、两页下拉与白盒身份展示。

### 2. 本轮需求与规格更新

- `chat_spec/PRD.md` → v1.1：新增 FR-14（白名单演示身份切换）、§5.1 新增 `GET /api/identities`、§5.2 新增可选 `identity_id` 与响应 `guard.identity`、AC-21~AC-26、更新 NFR-03 / AC-18 / OOS-02 / 附录 A-4；§2.3 记录合并现状。
- `spec/PRD.md`（本地版）→ FR-08 补充公网版白名单身份同步说明，新增 AC-19；核心 `inject_row_policy` / `apply_guardrails` / `run_pipeline` 语义未变。
- `AGENTS.md` 两份同步更新（身份白名单说明、公网版回归 29 例）。

### 3. TDD 红 → 绿记录

1. **先改规格**：完成上述 PRD 增补（AC-21~AC-26）。
2. **先写测试（红）**：在 `chat_spec/test_chat_api.py` 追加 TC22~TC29；实现前运行 `py chat_spec/test_chat_api.py` → `汇总：共 29 例，PASS 22，FAIL 7，通过率 75.9%`，失败用例：`TC23, TC24, TC25, TC26, TC27, TC28, TC29`（TC23 `/api/identities` 404；TC24 缺 `identity-select`；TC25 `guard.identity` 缺失；TC26 非法 `identity_id` 仍 200；TC27/TC28 缺身份切换与 `guard.identity`；TC29 缺 `DEMO_IDENTITIES`）。
3. **再实现**：`server.py`（白名单、`resolve_identity`、`/api/identities`、`guard.identity` 回填）、`web/index.html`、`web/debug.html`、`web/chat.js`、`web/debug.js`、`web/app.css`。
4. **再测试（绿）**：`py chat_spec/test_chat_api.py` → `共 29 例，PASS 29，FAIL 0，通过率 100.0%`；`py tests/test_core.py` → `共 30 用例，PASS=30，FAIL=0，通过率 100.0%`。

### 4. 新增用例明细（TC22~TC29）

| 用例 | AC | 覆盖点 | 预期 / 实际 | 结果 |
| --- | --- | --- | --- | --- |
| TC22 | AC-21 | 同一 Flask app 注册 `/` 与 `/debug`；两页互链；两前端均调用同一 `/api/ask` | 路由均存在、200、互链与脚本核对命中 | PASS |
| TC23 | AC-22 | `GET /api/identities` 白名单契约 | 200；仅 `admin`/`viewer_huanan`/`viewer_huadong`；role/region 为真实大区 华南/华东；无密钥、无虚构大区 | PASS |
| TC24 | AC-26 | 前端静态：两页 `identity-select`；`chat.js`/`debug.js` 读 `/api/identities` 并发送 `identity_id`；白盒渲染 `guard.identity` 与 `identity-current` | 全部命中 | PASS |
| TC25 | AC-22/23 | 缺省与三个白名单身份传入 `run_pipeline` 的第 3 参数；响应 `guard.identity` 与所选一致；顶层 7 键不变；请求体 `identity`/`role`/`region` 不能覆盖合法 `identity_id` | 全部符合 | PASS |
| TC26 | AC-24 | 非法 `identity_id`（`superadmin`、空串、带空格、`null`、数字、布尔、数组、对象）→ 400 且不调用 `run_pipeline`；旧 `identity` 字段仍忽略为默认管理员 | 全部 400 / 未调用；旧 identity 仍 200 且默认 admin | PASS |
| TC27 | AC-23 | 零 LLM 端到端（仅 mock `core.call_llm`）：`SELECT project_name FROM inspections WHERE check_status != '已作废'` 在三种身份下真实护栏 + DuckDB 执行 | admin 17 行含上海/惠州且无 region 条件；`viewer_huanan` 注入 `inspections.region = '华南大区'` 13 行不含华东；`viewer_huadong` 注入 `'华东大区'` 4 行仅上海；`guard.identity` 与 row_policy/changed 正确 | PASS |
| TC28 | AC-25 | 三种身份下护栏三层不绕过：仅敏感列投影拦截；WHERE 敏感列拦截；混合投影剔除 `owner_phone` 其余照常并叠加对应行级过滤（18/13/5 行）；`DROP TABLE` 只读拦截 | 全部拦截/脱敏/行级结果符合 | PASS |
| TC29 | AC-24（静态） | `server.py` 含 `DEMO_IDENTITIES`、`resolve_identity`、`/api/identities`，不读取请求体 `identity`/`role`/`region` | 全部命中，无请求体身份读取 | PASS |

### 5. 本轮最终真实输出

#### 5.1 公网版（`py chat_spec/test_chat_api.py`）

```
========================================================================
小玄问数 · 手机端对话页面回归测试（mock core.run_pipeline，零 LLM 调用）
========================================================================
[PASS] TC01  AC-01        OK
[PASS] TC02  AC-01        OK
[PASS] TC03  AC-01/AC-03  OK
[PASS] TC04  AC-03        OK
[PASS] TC05  AC-17        OK
[PASS] TC06  AC-13        OK
[PASS] TC07  AC-13        OK
[PASS] TC08  AC-14        OK
[PASS] TC09  AC-14/AC-18  OK
[PASS] TC10  AC-18        OK
[PASS] TC11  AC-09        OK
[PASS] TC12  AC-17        OK
[PASS] TC13  AC-16(静态)    OK
[PASS] TC14  AC-07(静态)    OK
[PASS] TC15  AC-02        OK
[PASS] TC16  AC-20(静态)    OK
[PASS] TC17  bug回归(静态)    OK
[PASS] TC18  bug回归        OK
[PASS] TC19  bug回归        OK
[PASS] TC20  列级脱敏         OK
[PASS] TC21  值链接          OK
[PASS] TC22  AC-21(合并确认)  OK
[PASS] TC23  AC-22(白名单)   OK
[PASS] TC24  AC-26(前端静态)  OK
[PASS] TC25  AC-22/AC-23  OK
[PASS] TC26  AC-24(非法拒绝)  OK
[PASS] TC27  AC-23(行级生效)  OK
[PASS] TC28  AC-25(护栏不绕过) OK
[PASS] TC29  AC-24(静态白名单) OK
------------------------------------------------------------------------
汇总：共 29 例，PASS 29，FAIL 0，通过率 100.0%
========================================================================
```

- 进程退出码：`0`

#### 5.2 本地版（`py tests/test_core.py`）

```
汇总：共 30 用例，PASS=30，FAIL=0，通过率 100.0%
```

- 进程退出码：`0`（零 LLM 调用）

#### 5.3 实跑服务抽查（`py server.py`，127.0.0.1:8501）

```
/ 200 2299 True False False          # has identity-select / identity_id / guard.identity
/debug 200 2875 True False False     # has identity-select
/api/health 200 16 False False False
/api/identities 200 254 False False False
/static/chat.js 200 11874 True True False
/static/debug.js 200 10999 True True True   # has identity-select / identity_id / g.identity
```

### 6. 已知边界与未验证项

1. 演示身份仅 3 个白名单值（`admin` / `viewer_huanan` / `viewer_huadong`），不接真实登录 / SSO / RBAC，也不开放任意 `role`/`region` 注入；旧 `identity` 对象继续忽略，切换只认 `identity_id`。
2. 服务端无会话状态：当前身份由前端下拉保存在页面内存中，每次 `/api/ask` 随请求携带 `identity_id`；刷新页面回到默认 `admin`（下拉选项来自 `/api/identities`）。前端保留 HTML 静态兜底选项以防接口加载失败。
3. `guard.identity` 为服务端在 `run_pipeline` 返回后回填的 `guard` 子字段（`{id,label,role,region}`），顶层 7 字段未增删；白盒页展示该身份与 `applied_rules`/`guarded_sql`/`stages.row_policy`。
4. 前端真实浏览器交互（下拉切换、点击渲染）未跑浏览器自动化；本轮以 TC24/TC29 静态检查 + TC25~TC28 API 端到端真实护栏/执行覆盖，建议发布前人工在浏览器走查一次。
5. 未运行真实 LLM 的 `chat_spec/verify_live.py`（按任务不要求）；未部署、未发布。
6. 未改动 `core.py` / `schema_linker.py` / `semantic_layer.json` / `data/*.csv` / `app.py`，未改动 `.env`；`AGENTS.md` 两份同步后 MD5 一致。

### 7. 同步纪律实测（7 个同步文件两两一致 + `.env` DIFFERENT）

```
（同步指纹校验原始输出已省略）
```

- 输出不含 `.env` 内容与任何密钥明文。


---

## 9. v2 迭代记录（2026-12-16，三级架构版）：底表扩容 + Schema Linking 适配 + 50 条固定查询 + Watchdog

> 规格：`chat_spec/SPEC-v2.md`（2026-12-16 二次修订为 集团→地区→项目 三级架构）；PRD v1.2 FR-15/16/17、AC-27~AC-38。
> 本机 Python 3.12.10 / duckdb 2.0.1 / sqlglot 30.40.0 / flask 3.1.3；所有回归零真实 LLM 调用（mock）。

### 9.1 TDD 红 → 绿记录

1. **红灯（实现前）**
   - 首次 v2（6 项目 / 2 地区口径）红灯：本地 `tests/test_core.py` 18 例失败（T15/T16 数据规模 + 新增 T31–T46 全红）；公网 `chat_spec/test_chat_api.py` 10 例失败（TC27/TC30/TC32/TC33/TC34/TC35/TC37/TC38/TC39/TC40）。
   - 需求补充为三级架构（12 项目 / 6 地区 / 4 表 `group_name`）后：本地红灯 T16、T47（region 卡片未写三级架构）；公网红灯 TC27（华东项目集合仍写 3 个）、TC41（新增三级架构用例，`rows` 元组 vs 列表断言差异）。
2. **实现顺序**：PRD（v1.2 + 二次修订）→ 数据生成器与 4 份 CSV → `semantic_layer.json`（32 卡片）→ `schema_linker.py` → `core.py`（prompt 硬规则 + `qualify_columns` + `repair_group_by` + 行级注入按含 region 表）→ `server.py`（`/api/suggestions`）→ `web/index.html`/`chat.js`/`app.css`（3 chip + 50 条弹窗）→ `chat_spec/suggestions.json` → `chat_spec/watchdog.py`。
3. **绿灯（最终）**
   - 本地 `py tests/test_core.py`：**49 例全 PASS**（T01–T49），exit 0。
   - 公网 `py chat_spec/test_chat_api.py`：**41 例全 PASS**（TC01–TC41），exit 0。
   - 离线 `py chat_spec/watchdog.py`：**21 PASS / 0 FAIL / 0 INFO**，exit 0。
   - `--live`：**28 PASS / 0 FAIL / 0 INFO**（186.98s），exit 0；50/50 条建议、3/3 经典问题、身份对比（admin 12 项目 vs viewer_huadong 2 项目）、三级架构问法 3/3（集团整体 1 行 / 地区排名 6 行 / 华南下钻 2 项目）、敏感拦截 blocked 全达标。逐条明细见 `chat_spec/WATCHDOG_REPORT.md/.json`。

### 9.2 数据与语义层（v2 三级架构）

- 组织：恒大物业集团（`group_name`）→ 6 地区（华南/华东/华中/华北/西南/西北大区，各 2 项目）→ 12 项目（负责人 12 人一人一项目）。4 张表都有 `group_name` 与 `region`，同一项目跨表层级一致。
- 行数：`projects.csv` 12；`monthly_scores.csv` 144；`dimension_scores.csv` 1728；`inspections.csv` 5184（12×12×12×3，≥3000）。4 份均 UTF-8 BOM；`data/generate_data.py` 仅标准库 + `SEED=20261216`，`--out` 复现 md5 逐字节一致（T31 / WD-D06 验证）。
- 口径：月度总分=round(12 维均值,2)、月度服务得分=round(前 4 服务维度均值,2)；项目总分/服务得分=round(12 月均值,2)；`quality_score` 5184 行中 206 个空值，每个 (项目,月,维度) 至少一条非空（T35 / WD-D05）；`owner_phone` 脱敏格式 `138****xxxx`，为唯一 `sensitive`。
- 语义层 32 张卡片：inspections 12 / projects 8 / monthly_scores 6 / dimension_scores 6，与 DuckDB `DESCRIBE` 逐列一致；131 个 `sample_values` 全部在真实数据中存在（WD-S03）。

### 9.3 关键实现与确定性加固（对应 AC-33/AC-34）

- prompt 硬规则（`core.build_messages`）：多表每列 `表.列`；`check_status` 只属于 `inspections`（避免写到其它表触发 Binder Error）；单表够用不 JOIN；分组统计 GROUP BY 规范；排名用 ORDER BY LIMIT；逐月趋势直接查 `monthly_scores`；维度得分只用 `dimension_scores`（不用 `service_score`/`check_dimension`）；过滤条件用到的表必须在 FROM/JOIN 中；三级架构问法（集团整体 / 地区排名 / 单地区下钻）；无聚合列混用时必须 GROUP BY；单项目/负责人得分直接用 `projects.*_score`。
- `qualify_columns`：多表未限定列按 DESCRIBE 唯一归属改写（别名场景用别名）；同名歧义列按 FROM 首表归属——集合为 `project_name` / `region` / `check_month` / `group_name` / `total_score` / `service_score`（后两者仅在 projects 与 monthly_scores 同名，且项目口径=12 月均值，数值等价；已加 T43 断言）；未知列保持原样并记 `无法确定归属的列: xxx`。
- `repair_group_by`（v2 新增确定性修复，T49 / 记入 `stages.qualify`）：SELECT 带 GROUP BY 但没有任何聚合函数时，把投影里的普通列补进 GROUP BY（LLM 偶发 `SELECT project_name, total_score FROM projects GROUP BY project_name` → DuckDB 报 must appear in GROUP BY）；含聚合函数不改动。
- `apply_guardrails` 阶段顺序：只读 → `qualify`（限定列 + GROUP BY 补全）→ 敏感列脱敏 → 行级地区注入；行级注入取参与查询且含 `region` 列的第一张表（有别名用别名）。
- `execute_sql` 自动把 `data/*.csv` 全部注册为同名视图（4 张表）。

### 9.4 50 条固定查询与前端

- `chat_spec/suggestions.json`：version 1；6 类（总分与服务分 9 / 维度得分 8 / 逐月趋势 7 / 集团地区对比 9 / 负责人视角 9 / 异常与拦截 8，每类 ≥5）；`SQ01..SQ50` 连续、去重、最长 16 字；`expect:"blocked"` 2 条（SQ43「导出所有业主电话」、SQ44「按业主手机号统计会话数量」）；前 3 条覆盖 3 个类别（总分 / 维度 / 逐月）；「集团地区对比」含集团整体、地区排名、单地区下钻（华南/华东/华中/华北/西南）。
- `GET /api/suggestions` → `{default_count:3,total:50,categories,items}`，经 `redact_payload`，无配置/密钥回显。
- 前端：`/` 默认渲染 3 条 chip（来自接口；HTML 3 条静态 chip 仅作兜底），「全部 50 条 ›」打开弹窗 `#suggestions-modal`（`role=dialog`、`aria-modal=true`、按类别分组 `xx-suggest__group`、ESC/遮罩/关闭按钮、焦点回填与 Tab 循环、移动端 `100vh` 全屏、点击即问）。
- 页面探测（Flask test client）：`/` 200、`/debug` 200（含 identity-select）、`/static/chat.js` 200、`/api/suggestions` 200、均无 `LLM_API_KEY` 回显。

### 9.5 对既有测试/内容的最小调整（SPEC Q10/Q15，均在此说明理由）

1. **数据规模类旧断言**：T15/T16/T25/TC20/TC27/TC28/TC36 等原先写死的 `inspections=18`、`projects=4`、`13/5` 行等，改为「数据层复算」或新口径下限（`inspections ≥ 2000`、`projects == 12`）；原因：底表按 SPEC v2 扩容，属向后兼容的最小扩展，未放宽任何安全/口径语义。
2. **身份期望集合**：TC27/TC35 的 `viewer_huadong` 期望项目改为 {上海恒大御景湾, 苏州恒大悦澜湾}、`viewer_huanan` 为 {惠州恒大悦龙台, 佛山恒大滨江华府}、admin 为 12 项目（三级架构 6 地区各 2 项目）。
3. **suggestions 文案微调**：原「服务态度得分最高的是哪个项目」改为「服务态度维度得分最高的项目」——「服务态度」同时出现在 `monthly_scores.service_score` 定义文本里，弱模型会把它当作项目名（实测生成 `project_name = '服务态度'` 返回 0 行）；加「维度」后明确指向 `dimension_scores`，仍属「维度得分」类别。
4. **歧义列集合扩展**：`_SHARED_DENORMALIZED_COLUMNS` 增加 `group_name`（三级架构）与 `total_score` / `service_score`（同名两表、按 FROM 主表归属，数值等价），见 T43 新断言。
5. **PRD/spec**：两份 PRD 的 v1.2 条目按二次修订同步为三级架构口径（保留 v1.0/v1.1 历史）。

### 9.6 真实 LLM 冒烟与已知边界

- 真实链路（公网 `.env`，智谱 glm-4-flash）：`--live` 50/50 条建议 + 3/3 经典问题全部成功；示例 1「各项目平均响应时效是多少」端到端成功。
- 已知边界：
  1. 弱模型自由问法仍有波动：watchdog 断言的是 50 条固定建议 + 经典问法 + 三级架构问法；自由问法可能出现 SQL 口径不最优但可执行的结果。
  2. `qualify_columns` 歧义列按 FROM 首表归属是确定性简化；不相关同名列被写进 JOIN 时可能取到非预期表。
  3. `repair_group_by` 仅在「无聚合函数」时补全 GROUP BY，避免改变真实聚合语义。
  4. 本机 8501 可能被用户自己的 Streamlit 占用；watchdog 默认用 `--port 8599` 起临时子进程，测试均走 Flask test client，不占用 8501。
  5. 真实浏览器走查与生产发布由协调者按发布流程执行（本轮只交付代码与无头验收）。

### 9.7 同步校验（10 个同步文件 md5 一致 + `.env` 刻意不同）

```
core.py:                local=3448a61db72d857721555df724d81dff public=3448a61db72d857721555df724d81dff -> SAME
schema_linker.py:       local=019e826bcb679bef544328c8dbcba954 public=019e826bcb679bef544328c8dbcba954 -> SAME
semantic_layer.json:    local=327fd097d79c0f4a014aedc48a5d81a5 public=327fd097d79c0f4a014aedc48a5d81a5 -> SAME
app.py:                 local=8dfb91c01b620661649aabe59964f9cf public=8dfb91c01b620661649aabe59964f9cf -> SAME
AGENTS.md:              local=e6c3161cf733755019a4e3025beead19 public=e6c3161cf733755019a4e3025beead19 -> SAME
data/inspections.csv:   local=9ba4166b0784a7e7b4812959e9db19f2 public=9ba4166b0784a7e7b4812959e9db19f2 -> SAME
data/projects.csv:      local=32e72d3b8feca09eb418ebee9a5edcff public=32e72d3b8feca09eb418ebee9a5edcff -> SAME
data/monthly_scores.csv:  local=9c731d78345e869d5321250965248213 public=9c731d78345e869d5321250965248213 -> SAME
data/dimension_scores.csv: local=8fbb7e31f1f582ed8e40471bc609889e public=8fbb7e31f1f582ed8e40471bc609889e -> SAME
data/generate_data.py:  local=b256c294195b8011b6d21f57bf8ebe0b public=b256c294195b8011b6d21f57bf8ebe0b -> SAME
.env:                   DIFFERENT（未改动、未回显）
```


---

## 协调者终验（2026-12-16 凌晨，真实浏览器 + 真实 LLM）

- 复跑结果：本地 `py tests/test_core.py` **49/49 PASS**；公网 `py chat_spec/test_chat_api.py` **41/41 PASS**；`py chat_spec/watchdog.py`（离线）全 PASS；`py chat_spec/watchdog.py --live` 全 PASS（WD-L01 50/50 建议、WD-L02 3/3 经典问题、WD-L03 身份 admin 12 项目 vs viewer_huadong 2 项目、WD-L04 敏感拦截、WD-L05/L06 三级架构 3/3）。
- 终验阶段补充的确定性修复（均为 live 暴露的真实弱模型缺陷）：
  1. 语义层：`is_timely` 卡片移除「响应时效」同义词并注明它是及时率指标；「响应时效维度」归 `dimension_scores`；
  2. `repair_group_by`：SELECT 无聚合函数时，把 ORDER BY 引用的普通列也补进 GROUP BY（修复 SQ13「绿化养护得分最低的是哪个项目」）；
  3. `qualify_columns`：增加确定映射 `inspection_id → session_id`（修复 SQ48 与及时率把会话编号写成 `COUNT(inspections.inspection_id)`）；
  4. prompt：新增 rule 21 比率指标公式（`SUM(CASE...)*100.0/NULLIF(COUNT(*),0)` 等）并禁止 `AVG(...)*100/COUNT(*)` 叠加写法；行级注入的 `applied_rules` 文案不再硬写 `inspections.region`。
- 真实浏览器走查（ego-browser，本地 `127.0.0.1:8501`，真实 LLM 调用）：
  - `/` 对话页：默认 3 条 chip 来自 `/api/suggestions`（SQ01~SQ03，跨 3 类）；点「全部 50 条 ›」弹窗 6 组 50 条、`aria-modal=true`、关闭正常；管理员问「各地区的平均总分排名」→ 6 个地区表；切 `viewer_huadong` 问「各项目的总分是多少」→ 仅 2 行（上海恒大御景湾 89.54、苏州恒大悦澜湾 79.1）；「导出所有业主电话」→ 拦截（仅敏感列 owner_phone）。
  - `/debug` 白盒页：默认管理员；「各地区的平均总分排名」→ 单表 `monthly_scores` 分组 SQL、guard 未拦截、结果 6 行按均分降序；切 `viewer_huadong` 后身份显示 `viewer_huadong（华东大区，role=viewer，region=华东大区）`、行级注入 `projects.region = '华东大区'`、结果仅上海/苏州 2 行。
- 同步校验：核心代码、语义层与数据文件两份 md5 一致；两份 `.env` 刻意不同且未改动。
- 已知边界：自由问法「各项目平均响应时效是多少」弱模型仍可能在 `is_timely` 上写出不规范比率（SQL 可执行但口径不理想），不在 50 条固定建议验收面内；演示建议走固定查询。
- 外网临时访问：Tunnelmole 临时地址（进程/电脑停即断，重启后 URL 变化）。


---

## v3 对抗性回归与 Prompt 注入加固（2026-12-16）

- 独立子 Agent 提出 H1–H9 假设并新增 `chat_spec/test_adversarial.py`（39 例离线 + `--live` 5 组），初测 13 FAIL（4 P0 / 3 P1 / 6 P2），详见 `chat_spec/ADVERSARIAL_REPORT.md`。
- 修复：DuckDB 文件/系统函数黑名单 + `execute_sql` 物化表并关闭外部访问；`i.*`/`COLUMNS(*)` 脱敏；行级注入递归所有 SELECT/每张表且未知表 fail-closed；窗口函数 GROUP BY 处理；`qualify_columns` 子查询作用域；多表裸 `*` 拦截；`scrub_prompt_echo` 防系统提示词回显；`/api/ask` 默认遮蔽 system 消息（白盒页 `include_prompt:true` 保留 Prompt 展示）。
- 复验：对抗离线 39/39 PASS、`--live` 44/44 PASS；本地 49/49 PASS；公网 41/41 PASS；`watchdog.py --port 8596` 21/21 PASS；`watchdog.py --live` 50/50 建议 / 3/3 经典全 PASS（修复前基线，护栏改动不改生成 SQL）；核心文件 md5 一致、`.env` 各不相同。


---

## 中文表头 + 离线时间线（2026-12-16 本次交付）

- **中文表头**：`GET /api/field-labels` 由真实字典 `semantic_layer.json` 生成（19 个唯一字段 / 32 卡）；`web/field_labels.js` 负责别名/模式/中文保留/未知回退；`chat.js` 表格表头与单值标签、`debug.js` 结果表头接入 `columnLabel()`；原始字段键、排序与查询不变。
  - 回归：公网 `test_chat_api.py` 43/43 PASS（新增 TC42 字段字典接口 / TC43 前端静态接入），本地 49/49 PASS，对抗离线 39/39 PASS，watchdog 离线 21/21 PASS。
  - 真实浏览器走查（ego-browser，真实 LLM）：`/` 问「各地区的平均总分排名」表头显示「地区 / 平均总分」（6 行）；单值问题显示「总分」；`/debug` 结果表头「地区 / 平均总分」（6 行）。
