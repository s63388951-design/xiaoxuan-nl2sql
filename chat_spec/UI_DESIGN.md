# 小玄问数 · 手机端对话页面 UI / 交互设计文档

> 本文仅描述界面与交互，不写实现代码、不改 spec、不增改需求。所有取值、判定与文案严格对齐 `PRD.md`（v1.0）：FR-01~FR-13、§5.4 形态判定、§5.5 异常文案、AC-01~AC-20、§9 不做项。
> 研发请按本文「哪个区域显示 API 的哪个键、什么条件用什么样式」实现 `web/index.html`、`web/debug.html`、`web/app.css`、`web/chat.js`、`web/debug.js`。

---

## 0. 设计总纲（给研发的 3 秒速读）

| 项 | 决定 |
| --- | --- |
| 主题 | **浅色主题**（唯一，不做暗色切换）。白底 + 极浅灰底，品牌蓝点缀。理由：演示现场多为明亮室内、手机屏幕小，浅色对比度高、30 秒可读；贴近早期 ChatGPT 干净对话感；数据（数值/表格）在浅底上最清晰。 |
| 看到什么 | 只呈现**答案数据本身**：单值大数字 / 紧凑表格 + 口径标签。原始 SQL、`schema_prompt`、`messages`、`definition`、`stages` 一律不上对话页（OOS-07）。 |
| 技术后台 | 「查看召回」是每条回答的展开道具；四段白盒在 `/debug`，顶部文字链接可达即可，不喧宾夺主。 |
| 交互基调 | 极简、即时反馈、防连点；无身份切换、无 top_k 控件、无框架、零外部资源。 |

---

## 1. 整体视觉基调

### 1.1 配色（浅色主题，单一）

品牌取「玄」意但落地为**专业墨蓝**，避免玄学/暗黑感，贴合 B 端数据产品与演示场景。

| 用途 | 建议色值 | 说明 |
| --- | --- | --- |
| 页面底色 | `#F5F6F8` | 消息流所在的大背景，比气泡略暗，形成层次 |
| 卡片/回答气泡底 | `#FFFFFF` | 回答消息、面板 |
| 用户气泡底 | `#EAF0FF` | 品牌浅蓝，与回答气泡区分 |
| 品牌主色 | `#3B5BDB` | 大数值、发送按钮、链接、聚焦环 |
| 品牌主色（按下） | `#2F49B4` | active 态 |
| 主文字 | `#1F2329` | 正文、数值 |
| 次文字 | `#646A73` | 口径标签、副文案 |
| 三级文字 | `#8F959E` | 占位符、元信息、score |
| 描边 | `#E5E6EB` | 气泡/表格/输入栏描边 |
| 危险/拦截 | `#D03050` + 底 `#FEF0F3` | ERROR_GUARD 图标与底色 |
| 警示 | `#D48806` + 底 `#FFF7E6` | ERROR_LLM / ERROR_SQL 图标 |
| 中性/空 | `#8F959E` + 底 `#F5F6F8` | EMPTY |

**security 三值专有视觉**（对话页召回区与 `/debug` 共用）：

| security | 徽章底色 | 文字色 | 圆点色 | 语义 |
| --- | --- | --- | --- | --- |
| `public` | `#E8F7EE` | `#18A058` | `#18A058` | 可公开 |
| `internal` | `#FFF7E6` | `#B7791F` | `#D48806` | 内部 |
| `sensitive` | `#FEF0F3` | `#D03050` | `#D03050` | 敏感（护栏依据） |

> security 仅按值直显 + 视觉增强，**不是新字段、不改变 `guard` 判定**。

### 1.2 字体

- 系统字体栈（零外链）：`-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif`。
- 数值统一 `font-variant-numeric: tabular-nums`（等宽数字，避免跳动）。
- `/debug` 的代码块用等宽栈：`ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`。
- 字号：正文 14px；口径/副文案 12~13px；大数值 32~44px（见 §4.1）；`/debug` 代码 12px。
- **输入框字号 ≥16px**（iOS Safari 在 <16px 时会自动放大页面）。

### 1.3 圆角与气泡风格（ChatGPT 对话感如何实现）

- 圆角变量：气泡 `--radius-bubble: 14px`；chip 药丸 `--radius-pill: 999px`；卡片 `--radius-card: 12px`。
- **无尖角尾巴**（新版 ChatGPT 风格），改用「一侧角收窄」暗示方向：用户气泡 `border-bottom-right-radius: 4px`；回答气泡 `border-bottom-left-radius: 4px`。
- 回答气泡：白底 + 1px 描边 + 极浅阴影 `0 1px 2px rgba(0,0,0,.04)`；用户气泡：品牌浅蓝无描边。
- 头像：回答气泡左侧一个 24~28px 圆形品牌标记（纯色圆内一个「玄」字，CSS 绘制，不用图片/emoji）；用户气泡无头像。头像强化「这是 AI 在回答」的对话感。
- 消息左右留白不一致：用户右对齐并留左边距，回答左对齐并留右边距；气泡 `max-width`：用户 85%、回答 92%（表格需要更宽）。
- 行间距舒适（1.5），气泡内边距 12px 14px，问答之间纵向间隔 16~20px。

### 1.4 CSS 变量命名建议（研发直接采用或等价命名）

```css
:root{
  --xx-bg: #F5F6F8;
  --xx-surface: #FFFFFF;
  --xx-bubble-user: #EAF0FF;
  --xx-brand: #3B5BDB;
  --xx-brand-active: #2F49B4;
  --xx-text: #1F2329;
  --xx-text-2: #646A73;
  --xx-text-3: #8F959E;
  --xx-border: #E5E6EB;
  --xx-danger: #D03050; --xx-danger-bg: #FEF0F3;
  --xx-warn: #D48806;   --xx-warn-bg: #FFF7E6;
  --xx-public: #18A058; --xx-public-bg: #E8F7EE;
  --xx-internal: #D48806; --xx-internal-bg: #FFF7E6;
  --xx-sensitive: #D03050; --xx-sensitive-bg: #FEF0F3;
  --xx-radius-bubble: 14px;
  --xx-radius-pill: 999px;
  --xx-radius-card: 12px;
  --xx-shadow-bubble: 0 1px 2px rgba(0,0,0,.04);
  --xx-header-h: 56px;
  --xx-composer-h: 56px;
  --xx-tap-min: 44px;
  --xx-font: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif;
  --xx-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
```
> 命名约定：统一前缀 `--xx-`（小玄），BEM 类名前缀 `xx-`（见 §10.2）。禁止使用外部字体/图标库/CDN。

---

## 2. 页面布局图（自上而下）

采用**整屏 flex 纵向布局**，不用 `position:fixed` 钉死输入栏——用 `height:100dvh` + flex，让消息区成为唯一纵向滚动区，输入栏天然贴底，且更抗移动端软键盘遮挡（AC-01 / FR-01）。

```
┌───────────────────────────────────────────┐
│ 顶部标题栏 .xx-header  高 56px + 安全区上   │  flex-shrink:0
│  小玄问数 | 让数据开口说话      [技术后台›] │  /debug 文字链接，弱样式
├───────────────────────────────────────────┤
│                                           │
│ 消息流区 .xx-stream   flex:1; min-height:0 │  唯一纵向滚动区
│ overflow-y:auto; 内边距 16px              │  ← 内容增高时此区滚动
│                                           │
│   ●玄  欢迎气泡（首次，不调 API）           │
│              你好，我是小玄…      用户气泡→ │
│   ●玄  回答气泡（数值/表格/异常）           │
│         └ 查看召回 ▾（默认收起）            │
│      …（问答按时间交替累积）…               │
│                                           │
├───────────────────────────────────────────┤
│ 预设 chip 区 .xx-chips   高 auto(~2行)      │  flex-shrink:0
│  试试这些：                                │
│  [各项目的响应及时率是多少] [各项目负责人…]  │  flex-wrap
│  [导出所有业主电话]                        │
├───────────────────────────────────────────┤
│ 输入栏 .xx-composer 高 56px + 安全区下      │  flex-shrink:0
│  [ 输入你的数据问题…        ] [ 发送 ]      │  text + button(≥44)
└───────────────────────────────────────────┘
             ▲ 底部为安全区 safe-area-inset-bottom
```

**各区高度 / 滚动行为**

| 区 | 高度 | 滚动 | 关键样式 |
| --- | --- | --- | --- |
| 顶部标题栏 | `56px + env(safe-area-inset-top)` | 不滚动 | sticky 视觉，白底 + 底描边 |
| 消息流区 | `flex:1; min-height:0` | **纵向滚动**（`overflow-y:auto; -webkit-overflow-scrolling:touch`） | 初始显示欢迎气泡；高度随问答增长 |
| 预设 chip 区 | 内容自适应，约 2 行（375px 宽） | 不滚动（chip 多时最多换行，不横向溢出） | `flex-wrap:wrap; gap:8px` |
| 输入栏 | `56px + env(safe-area-inset-bottom)` | 不滚动 | 白底 + 顶描边，聚焦时随软键盘上推 |

> 顶层容器：`height:100dvh; display:flex; flex-direction:column; overflow:hidden`；`min-height:0` 必须加在消息区，否则 flex 子项无法收缩滚动。低版本浏览器用 `100vh` 兜底。

---

## 3. 消息流与气泡设计

### 3.1 用户消息 vs 回答消息

| 维度 | 用户消息 `.xx-msg--user` | 回答消息 `.xx-msg--ai` |
| --- | --- | --- |
| 对齐 | 靠右 | 靠左 |
| 内容来源 | 回显提交的 `query`（chip 文案或输入文本） | 由 §5.4 判定后的答案数据 |
| 气泡 | `.xx-bubble--user`：底 `--xx-bubble-user`、无描边、右下角 4px | `.xx-bubble--ai`：白底、1px `--xx-border`、阴影、左下角 4px |
| 头像 | 无 | 左侧「玄」圆标（CSS 绘制） |
| 最大宽度 | 85% | 92% |
| 结构 | 一段文本 | 形态主体 + 底部「查看召回」控件 |

每条回答消息节点上**挂一次问数的完整 payload 引用**（前端内存对象，即 `/api/ask` 返回的全量结构），供形态判定、召回展开、异常判定使用；但渲染时**只白名单读取**允许字段（见 §5 禁止清单）。

### 3.2 欢迎语气泡（首次打开，不调 API）

- 位置：消息流第一条、靠左、带头像。
- 文案（纯文本，无 emoji）：`你好，我是小玄。问我一个数据问题吧，比如「各项目的响应及时率是多少」。`
- 副行（可选，13px 次文字）：`我会直接返回查询结果，点「查看召回」能看到这个数是怎么来的。`
- 触发：DOM 渲染时静态插入，**不请求 `/api/ask`**。

### 3.3 加载态：选「三点脉冲气泡」，不用打字机

**决定：回答气泡内显示三点脉冲动画 + 文案「正在查询…」**（`.xx-state--loading`）。

理由（务必让研发理解，避免选错）：
1. 本产品**明确不做 LLM 自然语言生成**（OOS-01），打字机逐字效果会误导观众以为在「生成人话」，与"只返回数据"的产品定位相悖。
2. 这是一次数据查询，三点脉冲更诚实、实现简单、对弱网友好。
3. 视觉：白底气泡 + 三个 6px 圆点依次明暗跳动（CSS `@keyframes`），下方或右侧 13px 次文字「正在查询…」。

加载期间进入「查询中」状态，禁用所有提交入口（见 §7）。响应返回或失败后，该加载气泡被同位置的答案气泡替换（或直接移除后追加答案气泡）。

### 3.4 最新消息自动滚动到底部（实现要点）

1. 时机：①追加用户气泡后；②插入加载气泡后；③答案气泡渲染完成后（含表格渲染）。**均需滚动**。
2. 方式：`requestAnimationFrame(() => { stream.scrollTop = stream.scrollHeight })`，等 DOM/布局完成后再滚；表格渲染后尤其需要，避免高度未算准。
3. 尊重用户上滑：可选增强——仅当用户当前已在底部附近（距底 < 80px）才自动滚动，否则不打断手动查看历史。
4. **例外**：「查看召回」展开/收起**不改变滚动位置**（FR-07 硬性要求），展开逻辑中禁止调用滚动。

---

## 4. 两种答案形态的渲染设计

严格按 §5.4 判定（前端判定为准，只看 `result` 结构，不看问题文本、不调 LLM）：
`error`→`ERROR_LLM` > `guard.blocked`→`ERROR_GUARD` > `result.error`→`ERROR_SQL` > `rows`空→`EMPTY` > 单行单列→`SINGLE` > 其余→`TABLE`。

### 4.1 SINGLE（单值型）

数据映射：`result.rows[0][0]` = 数值；`result.columns[0]` = 口径标签。

```
┌─ ●玄 ────────────────────────────┐
│  响应及时率            ← 口径标签(.xx-answer__label, 13px 次文字)
│                                  │
│  88.89              ← 大数值(.xx-answer__value, 32~44px 粗体 品牌色)
│                                  │
│  ───────────────────────────────  │
│  ﹀ 查看召回                      │
└──────────────────────────────────┘
```

- 数值：`font-size: clamp(32px, 10vw, 44px)`、`font-weight:600`、`color:var(--xx-brand)`、`tabular-nums`；**原样显示**，不四舍五入、不加百分号（SQL 已 ROUND，见 FR-05）。
- 口径标签：默认取 `result.columns[0]`，作为数值上方的小标题或下方副文案，格式遵循 FR-05「`<列名>：<数值>`」语义——本设计用「列名在上、数值在下」的强弱对比呈现，语义一致且更适合手机。
- `null`：数值位显示「—」（三级文字），不显示 `null`/`NaN`。

**A-1 专业判断（是否加 `definition` 首句副文案）：建议默认不启用。** 三条理由：
1. `semantic_layer.json` 中 `definition` 含 SQL 公式与过滤条件（如 `ROUND(...)`、`WHERE check_status != '已作废'`），属工程口径细节，与「用户只看答案、不看工程链路」基调冲突，触碰 OOS-07 精神。
2. 演示 30 秒场景要极简有力，「大数值 + 口径标签」的视觉冲击最佳；多一行副文案会稀释重点。
3. 增强触发条件（`columns[0]` 与 `cn_name` 完全相等）在本数据下很少命中，收益低。
- 若 后续如坚持增强：只取**安全的业务中文名 `cn_name`** 作副文案仍可读；但 `definition` 原文绝不直接上屏。研发可预留 `.xx-answer__definition` 空插槽，默认不渲染。

### 4.2 TABLE（表格型）

数据映射：表头 `result.columns`；数据行 `result.rows`（每行等长）。

```
┌─ ●玄 ────────────────────────────┐
│ ┌ .xx-table-wrap (overflow-x:auto) ┐ │
│ │ 项目               │ 及时率       │ │ ← 粘性表头 thead th
│ ├────────────────────┼──────────────┤ │
│ │ 惠州恒大悦龙台      │ 88.89        │ │
│ │ 广州XX花园         │ 75.00        │ │
│ │ …（全量展示，最多 18 行）           │ │
│ └────────────────────┴──────────────┘ │
│  ﹀ 查看召回                          │
└──────────────────────────────────┘
```

- 容器 `.xx-table-wrap`：`overflow-x:auto; -webkit-overflow-scrolling:touch; max-width:100%`，气泡不被撑破（FR-04）。
- 表格：`border-collapse:collapse; font-size:13px; width:max-content; min-width:100%`；`tabular-nums`。
- 表头 `th`：`position:sticky; top:0; z-index:1; background:var(--xx-surface)`；1px 底描边；文字 `--xx-text-2`、加粗。
- 单元格：`padding:8px 12px; border-bottom:1px var(--xx-border); white-space:nowrap`；数值右对齐、文本列左对齐。
- 列宽建议：每列 `min-width:72px`；首列（通常是 `project_name` 等项目名）`min-width:120px`；其余按内容自适应，不强制等宽。
- `null` 单元格显示「—」（`--xx-text-3`）；数值原样显示不格式化（FR-06）。
- **不提供**排序/筛选/导出/分页/图表（OOS-10）；数据全量直接展示。
- 斑马纹可选（极浅 `#FAFBFC`），保持克制。

---

## 5. 「查看召回」展开区设计

- 每条回答气泡底部固定一个展开控件 `.xx-recall__toggle`：`「查看召回 ▾」`，默认收起；展开后箭头转 `▴`、文案可改为「收起召回」。触摸目标 ≥44×44（`min-height:44px`）。用 `aria-expanded` 标注状态；可用原生 `<details>/<summary>` 实现无 JS 收展（注意展开时不触发滚动）。
- 展开面板 `.xx-recall__panel`：浅灰底 `--xx-bg` + 顶部 1px 虚线描边 + `12px` 内边距，字号 12px，信息密度低、留白足。

**展示字段（白名单，仅这些）**

1. **召回表**：`recall.tables`（`List[str]`）逐项以小 chip 展示表名。
2. **召回字段**：`recall.columns` 每项一张紧凑小卡：
   - 第一行：`cn_name`（加粗主文字）+ 右侧 security 徽章（圆点 + 文本 `public`/`internal`/`sensitive`，按 §1.1 配色）。
   - 第二行：`table.field`（等宽、三级文字）+ `recall_source`（如 `bm25`，小标签）；右侧 `score`（**保留 3 位小数**，前端 `Number(score).toFixed(3)`）。
   - 例：`响应及时率(衍生指标)  ●public` ／ `inspections.is_timely  ·bm25      0.812`
3. **召回为空**：`recall.tables` 与 `recall.columns` 皆空时，面板显示「本次未召回到字段」。

**禁止展示（务必白名单过滤，防止 API 全量数据误上屏）**

`definition`、`schema_prompt`、`sql_raw`、`guard.original_sql`、`guard.guarded_sql`、`messages`、`guard.stages`（FR-07 / OOS-07 / AC-07）。研发注意：即使 payload 里 `recall.columns[]` 对象带 `definition`，渲染召回卡时**只取** `table/field/cn_name/security/score/recall_source` 六个键，不要 `Object.assign` 整体输出。

**异常气泡的召回**：ERROR_GUARD 保留「查看召回」，让观众看到 `owner_phone` 的 `sensitive`（场景 C 的关键道具）。ERROR_LLM / ERROR_SQL / EMPTY 同样保留控件；若无 payload（纯网络失败），展开显示「本次未召回到字段」。

---

## 6. 三种异常态 + 空态

统一原则：气泡内**友好文案 + 纯 CSS/符号图标**；**不得**展示原始 `error` 原文、`sql_raw`、堆栈、traceback、密钥明文、HTTP 细节（FR-08 / AC-09~12 / NFR-07）。图标全部用 CSS 绘制（圆/盾牌 + 感叹号或符号文本），**不引外部图标库、不用 emoji**。

| 形态 | 触发条件 | 图标建议（CSS 绘制） | 气泡文案（严格对齐 §5.5） | 附加 |
| --- | --- | --- | --- | --- |
| ERROR_LLM | 顶层 `error` 非空；含 fetch 抛错 / 非 200 | 警示色圆形 +「!」 | `暂时无法回答，请稍后重试` | 不显示原始 error；可保留「查看召回」 |
| ERROR_GUARD | `guard.blocked == true` | 危险色盾牌/圆 +「!」 | `该问题涉及敏感信息或超出查询范围，未执行查询` | 可选：脱敏后的 `guard.reasons` 中文条目列表（如后端已脱敏），逐条 `· ` 前缀；保留召回展开 |
| ERROR_SQL | `result.error` 非空 | 警示色圆形 +「!」 | `查询暂时无法完成，换个说法试试` | 不显示原始 error |
| EMPTY | `rows` 为空且无上述异常 | 中性色虚线圆 / 放大镜轮廓 | `未查到符合条件的数据` | 不显示空表格/空白气泡（AC-08） |

- 异常气泡样式 `.xx-state--error`：底色 `--xx-warn-bg` / `--xx-danger-bg`，描边同色更浅，图标与文案同行、左对齐；文案为准里的原句，不自行改写、不加技术后缀。
- 异常优先级按 §5.4 顺序判定，**首个命中即止**（AC-12）：`ERROR_LLM > ERROR_GUARD > ERROR_SQL > EMPTY > SINGLE > TABLE`。
- 网络层失败（fetch 异常 / 非 200）统一归入 ERROR_LLM 文案，不暴露状态码。

---

## 7. 交互状态流转与防连点

状态机（每个问答一轮）：

```
首次打开 ──(点chip/输入发送)──▶ 查询中 ──(200 & 命中形态)──▶ 成功:SINGLE | 成功:TABLE
                                    │                          └─▶ 空结果:EMPTY
                                    ├─ guard.blocked ─────────▶ 护栏拦截:ERROR_GUARD
                                    ├─ result.error ──────────▶ 失败:ERROR_SQL
                                    └─ error/网络/非200 ──────▶ 失败:ERROR_LLM
任意终态 ──(再次提问)──▶ 回到 查询中（消息流继续累积）
```

| 状态 | 界面表现 | 提交入口 disable 逻辑 |
| --- | --- | --- |
| 首次打开 | 欢迎气泡 + 3 chip + 空输入框 | 发送按钮 disabled（空串）；chip 可用 |
| 查询中 | 追加用户气泡 + 三点脉冲加载气泡，自动滚到底 | **发送按钮 disabled、输入框只读或忽略回车、所有 chip disabled**；设 `isPending=true` 锁，杜绝连点/重复提交 |
| 成功 SINGLE/TABLE | 加载气泡替换为答案气泡（含召回控件） | 恢复：发送按钮仅当输入非空时 enabled；chip enabled；`isPending=false` |
| 护栏拦截 | ERROR_GUARD 气泡（保留召回） | 同上恢复 |
| 失败 LLM/SQL | ERROR_LLM / ERROR_SQL 气泡，页面不白屏 | 同上恢复 |
| 空结果 | EMPTY 气泡 | 同上恢复 |

补充要点：
- 空串/纯空白不提交（`query.trim().length===0` 时发送按钮 disabled 或点击无响应，FR-03）。
- 支持点击发送 + 回车两种触发，二者等价且共用同一发送函数（避免重复逻辑）。
- 提交后立即清空输入框（FR-03）。
- `disable` 必须在 `try/finally` 的 `finally` 中恢复，保证网络异常也不卡死。
- 前端请求体固定 `{query, top_k:8}`（top_k 不暴露控件），**不带 `identity`**（服务端固定默认管理员，A-4 / FR-11）。

---

## 8. 预设问题文案（A-6 判断）

3 条 chip 文案**原样复用** `app.py` 的 `_PRESETS`，不改字（FR-02 硬约束；点击后把该完整文案作为 `query` 发送）：

1. `各项目的响应及时率是多少`
2. `各项目负责人的平均质检得分是多少`
3. `导出所有业主电话`

**A-6 专业判断：不建议缩短文案。** 理由：
- FR-02 要求与 `_PRESETS` 一致，缩短会造成「显示文案 ≠ 发送 query」的错位，要么违背需求、要么引入 display/value 双值的额外复杂度。
- 最长第 2 条 15 个汉字，在 375px 屏、13px 字号下约 195px 文本 + 24px 内边距 ≈ 220px，可单行放下；用 `flex-wrap` 布局时三条自然分成 2~3 行，完整可读。
- 完整问法本身就是「产品能答什么」的示例，对观众更有说明力。

手机显示建议：chip 用 `flex-wrap:wrap; gap:8px`；`font-size:13px; padding:10px 12px; min-height:44px; border:1px var(--xx-border); border-radius:var(--xx-radius-pill)`；上方 12px 次文字标签「试试这些：」。**不设 `white-space:nowrap` 强制单行、不横向滚动**——允许换行优先保证文案完整与触摸友好。

---

## 9. `/debug` 白盒页设计

与对话页**同源 CSS 变量、共享视觉基调**（同一 `app.css`），信息密度更高；四段字段严格来自 `/api/ask` 全量产物（FR-10 / AC-15）。顶部提供返回 `/` 的文字链接；输入框/chip 可简化复用。

布局：单列卡片纵向堆叠，每张卡 `.xx-segment` = 标题条（序号 + 名称）+ 内容区。长文本用原生 `<details>/<summary>` 折叠，默认收起，避免首屏过长。

```
[ ‹ 返回对话 ]
小玄问数 · 技术后台（四段白盒）
[问数输入 + 3 chip（简化）]
┌─ ① 召回 ────────────────────────┐
│ 问题: recall.query              │
│ 表: recall.tables               │
│ 字段表: recall.columns          │
│   table/field/cn_name/security/ │
│   score(3位)/recall_source      │
│   ▸ definition（details 展开）   │
│ ▸ schema_prompt（pre/details）   │
└────────────────────────────────┘
┌─ ② 原始 SQL ────────────────────┐
│ sql_raw（pre, 可横向滚动）        │
│ ▸ messages（details, 逐条 role+content）│
└────────────────────────────────┘
┌─ ③ 护栏 ────────────────────────┐
│ blocked 徽章 / reasons / applied_rules│
│ ▸ original_sql / guarded_sql(pre)│
│ ▸ stages（details, JSON）         │
└────────────────────────────────┘
┌─ ④ 结果 ────────────────────────┐
│ result.columns + result.rows 表   │
│ result.error / error（若有）      │
└────────────────────────────────┘
```

字段映射（严格对应 API 键，不改名不增删）：

| 段 | 内容 | 来源键 |
| --- | --- | --- |
| ① 召回 | 问题回显 / 表 / 字段表 / 口径 / schema | `recall.query`、`recall.tables`、`recall.columns`（含 `definition`）、`recall.schema_prompt` |
| ② 原始 SQL | 原始 SQL / LLM 消息 | `sql_raw`、`messages` |
| ③ 护栏 | 拦截标志 / 原因 / 命中规则 / SQL 前后 / 阶段 | `guard.blocked`、`guard.reasons`、`guard.applied_rules`、`guard.original_sql`、`guard.guarded_sql`、`guard.stages` |
| ④ 结果 | 结果列 / 结果行 / 执行错误 / 顶层错误 | `result.columns`、`result.rows`、`result.error`、`error` |

- `<pre>` 用 `--xx-mono`、12px、`white-space:pre-wrap; word-break:break-all; overflow-x:auto`，长 SQL 不撑破视口。
- 安全徽章、表格样式复用对话页同名类；`blocked=true` 用危险色徽章。
- 本页属技术后台，文案可保留字段名与技术原文（已由 API 脱敏），但**仍不得出现密钥明文**。

---

## 10. 组件 / 样式清单与适配要点

### 10.1 原生组件（零框架、零外部资源）

`header` / `main`（消息流）/ `section`（chip、输入）/ `div` / `button`（发送、召回展开）/ `input[type=text]` / `table thead tbody th td`（答案表格、debug 字段表）/ `span`（徽章、元信息）/ `details + summary`（召回收展、debug 长文本折叠）/ `pre code`（debug 代码）。动画用 CSS `@keyframes`。**不引入**任何图标库、字体 CDN、JS 框架。

### 10.2 类名约定（BEM 风格，前缀 `xx-`）

```
.xx-header / .xx-header__title / .xx-header__debug-link
.xx-stream / .xx-msg / .xx-msg--user / .xx-msg--ai / .xx-bubble / .xx-avatar
.xx-answer__label / .xx-answer__value / .xx-answer__definition   (后者默认不渲染)
.xx-table-wrap / .xx-table / .xx-table th / .xx-table td
.xx-recall__toggle / .xx-recall__panel / .xx-recall__table-chip / .xx-recall__field
.xx-badge / .xx-badge--public / .xx-badge--internal / .xx-badge--sensitive
.xx-chips / .xx-chip
.xx-composer / .xx-composer__input / .xx-composer__send
.xx-state / .xx-state--loading / .xx-state--error / .xx-state--empty
.xx-debug / .xx-segment / .xx-segment__title / .xx-code
.is-pending / is-disabled   (状态修饰类)
```
> 状态类（`is-pending` 等）只负责 disable 视觉，逻辑以 JS `isPending` 布尔量为准。

### 10.3 手机适配要点

- viewport meta：`width=device-width, initial-scale=1, viewport-fit=cover`（含 FR-01 要求；追加 `viewport-fit=cover` 仅为启用安全区 env()，不违背需求）。
- 全屏高度用 `100dvh`，`100vh` 兜底；顶层 `overflow:hidden`。
- 安全区：顶栏 `padding-top:env(safe-area-inset-top, 0)`、输入栏 `padding-bottom:env(safe-area-inset-bottom, 0)`。
- **所有可点元素 ≥44×44 CSS px**（发送、chip、召回展开；用 `min-height/min-width:var(--xx-tap-min)`），AC-19。
- 输入框 `font-size:16px` 防 iOS 缩放；按钮 `-webkit-tap-highlight-color:transparent`。
- 表格/代码横向滚动加 `-webkit-overflow-scrolling:touch`；消息流纵向滚动同上。
- 长文本 `overflow-wrap:anywhere`，气泡 `max-width` 限制，绝不撑破视口（FR-04）。

### 10.4 版本兼容性提醒

- 面向近 2~3 年主流移动浏览器（iOS Safari、Chrome/Android）。`@keyframes`、flexbox、`dvh`、`env()`、`details/summary`、`toFixed`、`fetch` 均可用；`dvh`/`env()` 提供降级值。
- 不使用容器查询、`:has()` 等新特性作为关键布局依赖（如需用需有 fallback）。
- 资源全部同源 `/static/*`，无外链；静态路由白名单扩展名，隔离 `.env`（NFR-04 / AC-17）。

---

## 附：AC 对照速查（研发自检）

| AC | 落点 |
| --- | --- |
| AC-01/03 | §2 布局 + §10 组件（viewport、独立 HTML/CSS/JS、/static） |
| AC-04 | §4.1 SINGLE（大数值+口径标签，无表格无 LLM 段落） |
| AC-05 | §4.2 TABLE（表头+数据行、横向滚动，行数=rows） |
| AC-06 | §4 判定规则（只看 result 结构，不依赖关键词） |
| AC-07 | §5 召回白名单（含 score 3 位、禁显字段清单） |
| AC-08 | §6 EMPTY |
| AC-09~12 | §6 异常文案/图标 + §4 优先级 |
| AC-15 | §9 /debug 四段字段映射 |
| AC-19 | §10.3 触摸目标、滚动、自动到底 |
| 安全 NFR-04/AC-17 | §5 白名单、§6 不露 error、§10.4 同源隔离 |
