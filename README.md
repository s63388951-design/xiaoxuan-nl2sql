# 小玄问数 · NL2SQL 智能问数 Demo

用自然语言向业务数据库提问，系统自动完成「语义层 Schema 召回 → LLM 生成 SQL → 安全护栏 → DuckDB 执行 → 返回单值 / 表格答案」，并提供一个白盒调试页查看每一步中间产物。

> 练习作品。仓库内业务数据全部由 `data/generate_data.py` 合成生成，不包含任何真实业务数据或个人信息。

## 功能特性

- **语义层 Schema Linking**：`semantic_layer.json` 维护 4 张表、32 个字段卡片（中文名、同义词、口径定义、样例值、安全级别），`schema_linker.py` 用 jieba 分词 + BM25 按问题召回最相关字段，而不是把整库 Schema 塞给模型。
- **NL2SQL 管线**：`core.run_pipeline` 串联召回 → Prompt 构建 → LLM 调用 → SQL 规范化 → 护栏 → DuckDB 执行，返回 `query / recall / messages / sql_raw / guard / result / error` 七段结构化结果。
- **SQL 安全护栏**：
  - 只读校验（AST 拦截 INSERT/UPDATE/DELETE/DDL 等写操作，含 CTE 内部）；
  - 危险函数 / 系统表黑名单（`read_*`、`getenv`、`glob`、`duckdb_*` 等，防任意文件读取与元数据探测）；
  - 敏感列拦截与自动脱敏（如 `owner_phone` 默认不输出）；
  - 行级权限注入（按演示身份的 `role / region` 自动追加过滤条件）；
  - 自动补全 JOIN、GROUP BY 与列限定，降低弱模型生成 SQL 的执行失败率；
  - 密钥回显兜底：响应中任何字符串若命中 `LLM_API_KEY` 明文都会被替换为 `***REDACTED***`。
- **双前端**：
  - `/` 手机端对话页（对话气泡 + 单值 / 表格答案 + 「查看召回」白盒折叠区）；
  - `/debug` 白盒调试页（召回 / 原始 SQL / 护栏 / 结果 四段全量展示，支持切换演示身份）。
- **回归与对抗测试**：核心回归、Flask API 回归、Prompt 注入对抗用例、无头验收脚本（Watchdog），全部可离线运行（mock LLM），`--live` 模式才真实调用模型。

## 技术栈

Python 3.10+ · Flask · DuckDB · sqlglot · jieba · rank-bm25 · pandas · requests（前端为原生 HTML/CSS/JS，无构建步骤）

## 目录结构

```
.
├── server.py                  # Flask 服务：/、/debug、/api/*
├── start.py                   # 启动入口（python start.py）
├── core.py                    # 核心编排：召回 → Prompt → LLM → 护栏 → SQL 执行
├── schema_linker.py           # 语义层召回（jieba + BM25）
├── semantic_layer.json        # 语义层：4 张表 32 个字段卡片
├── app.py                     # 早期 Streamlit 白盒页（存档保留，可选用）
├── requirements.txt
├── .env.example               # 环境变量模板（复制为 .env 后自行填写 Key）
├── data/
│   ├── generate_data.py       # 合成数据生成器（可复现）
│   ├── projects.csv           # 项目维表（集团 → 地区 → 项目 三级架构）
│   ├── inspections.csv        # 质检会话明细
│   ├── monthly_scores.csv     # 项目月度总分
│   └── dimension_scores.csv   # 项目月度维度得分
├── web/                       # 手机对话页 + 白盒调试页（原生 HTML/CSS/JS）
├── tests/
│   └── test_core.py           # 核心回归（49 例，mock LLM）
└── chat_spec/
    ├── PRD.md                 # 需求规格
    ├── UI_DESIGN.md           # UI 设计说明
    ├── SPEC-v2.md             # v2 实现规格
    ├── TEST_REPORT.md         # 测试报告
    ├── ADVERSARIAL_REPORT.md  # 对抗性回归报告
    ├── suggestions.json       # 50 条固定查询示例
    ├── test_chat_api.py       # Flask API 回归（mock LLM）
    ├── test_adversarial.py    # 对抗性用例（Prompt 注入 / 越权 / 脱敏绕过）
    ├── watchdog.py            # 无头验收脚本（数据 / 语义层 / API / 护栏）
    └── verify_live.py         # 真实 LLM 冒烟脚本（手动执行）
```

## 快速开始

### 1. 安装依赖

```bash
git clone <repo-url> xiaoxuan-nl2sql
cd xiaoxuan-nl2sql
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. 配置环境变量（必须填写你自己的 API Key）

```bash
# Windows
copy .env.example .env
# macOS / Linux
cp .env.example .env
```

编辑 `.env`，填写你自己的大模型 API Key：

| 变量 | 说明 | 示例 |
| --- | --- | --- |
| `LLM_API_KEY` | **必填**，你自己的 API Key（仓库中不含任何可用 Key） | `your-api-key-here` |
| `LLM_BASE_URL` | OpenAI 兼容的 Chat Completions 接口地址 | `https://open.bigmodel.cn/api/paas/v4` |
| `LLM_MODEL` | 模型名称 | `glm-4-flash` |
| `LLM_ENABLE_THINKING` | 是否开启思考模式；弱模型建议 `false`（`true` 时推理内容可能占满输出，导致 `content` 为空） | `false` |

`core.load_env()` 只读取项目根目录的 `.env`，只支持上述 4 个键；`.env` 已被 `.gitignore` 忽略，**请勿提交**。

### 3. 启动

```bash
python start.py
# 或
python server.py
```

默认监听 `8501` 端口（可用环境变量 `PORT` 覆盖）：

- 手机端对话页：<http://127.0.0.1:8501/>
- 白盒调试页：<http://127.0.0.1:8501/debug>
- 健康检查：<http://127.0.0.1:8501/api/health>

> 本机验证建议使用 `127.0.0.1` 而不是 `localhost`，避免被其他本地服务占用解析。

（可选）早期 Streamlit 白盒页：`streamlit run app.py`。

## 给 AI Agent 的拉取与配置说明

如果你是受用户委托拉取并运行本仓库的 AI Agent，请严格遵守：

1. **不要尝试寻找、猜测或复用任何 API Key**。仓库内没有任何可用 Key，`.env` 也不会被提交。
2. 拉取代码后先执行 `cp .env.example .env`（Windows：`copy .env.example .env`），然后**停下来向用户索要其本人的 `LLM_API_KEY`**（以及需要时确认 `LLM_BASE_URL`、`LLM_MODEL`），由用户提供后再写入 `.env`。
3. 不得把 Key 写入源码、文档、命令历史、日志或回复正文；不得执行 `git add .env` 或提交任何密钥。
4. 用户未提供 Key 前，可先运行离线测试验证环境：`python chat_spec/test_chat_api.py`、`python tests/test_core.py`（`test_core.py` 只把 Key 用于请求头断言，不会真实调用模型）。
5. 需要真实调用模型时，先向用户确认由谁承担调用费用，再运行 `python chat_spec/verify_live.py`。

相同的约束也写在仓库根目录的 `AGENTS.md` 中。

## API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 手机端对话页 |
| GET | `/debug` | 白盒调试页 |
| GET | `/api/health` | 健康检查，返回 `{"status":"ok"}` |
| GET | `/api/identities` | 演示身份白名单（`admin` / `viewer_huanan` / `viewer_huadong`） |
| GET | `/api/suggestions` | 50 条固定查询示例（按类分组） |
| GET | `/api/field-labels` | 字段中文展示名字典 |
| POST | `/api/ask` | 核心问数接口 |

`POST /api/ask` 请求体：

```json
{
  "query": "各项目的响应及时率是多少",
  "top_k": 8,
  "identity_id": "viewer_huadong",
  "include_prompt": false
}
```

- `query`：必填，1–500 字符；
- `top_k`：可选，1–12，默认 8；
- `identity_id`：可选，仅接受白名单内的演示身份，默认 `admin`；请求体中的其他身份字段一律忽略；
- `include_prompt`：可选，默认 `false`（响应中的 system 消息会被省略）。

响应为 `core.run_pipeline` 的 7 个字段：`query / recall / messages / sql_raw / guard / result / error`，所有字符串均经过密钥脱敏兜底。

## 演示身份与权限

| `identity_id` | 角色 | 数据范围 |
| --- | --- | --- |
| `admin` | 管理员 | 全部 12 个项目 |
| `viewer_huanan` | 普通用户 | 仅华南大区 2 个项目 |
| `viewer_huadong` | 普通用户 | 仅华东大区 2 个项目 |

敏感列（如 `owner_phone`）对所有身份默认拦截 / 不输出。

## 测试

| 命令 | 内容 | 是否调用真实 LLM |
| --- | --- | --- |
| `python tests/test_core.py` | 核心管线、护栏、SQL 改写回归（49 例） | 否（mock） |
| `python chat_spec/test_chat_api.py` | Flask 接口、静态资源隔离、脱敏回归 | 否（mock） |
| `python chat_spec/test_adversarial.py` | 提示词注入、越权、脱敏绕过等对抗用例 | 否（加 `--live` 才调用） |
| `python chat_spec/watchdog.py` | 数据 / 语义层 / API / 护栏无头验收 | 否（加 `--live` 才调用） |
| `python chat_spec/verify_live.py` | 单条问题的真实链路冒烟 | 是 |

运行以上测试前需先完成 `.env` 配置（真实 LLM 用例会消耗你的 Key 额度）。

## 数据说明

- 4 张表均为合成数据，由 `data/generate_data.py` 生成，可用 `python data/generate_data.py` 复现；
- 组织架构为「1 个集团 → 6 个地区 → 12 个项目」，时间跨度为 2026-01 至 2026-06；
- `owner_phone` 为合成脱敏号码（形如 `138****8001`）。

## 文档

- 需求规格：[chat_spec/PRD.md](chat_spec/PRD.md)
- UI 设计：[chat_spec/UI_DESIGN.md](chat_spec/UI_DESIGN.md)
- v2 实现规格：[chat_spec/SPEC-v2.md](chat_spec/SPEC-v2.md)
- 测试报告：[chat_spec/TEST_REPORT.md](chat_spec/TEST_REPORT.md)
- 对抗性回归报告：[chat_spec/ADVERSARIAL_REPORT.md](chat_spec/ADVERSARIAL_REPORT.md)

## 声明

本项目为个人学习与练习作品，业务数据与场景均为虚构合成，仅用于演示 NL2SQL 问数链路与安全护栏设计。