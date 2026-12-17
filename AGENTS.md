# AGENTS.md — 给拉取本仓库的 AI Agent 的配置须知

本仓库**不包含任何 API Key**。任何拉取本仓库并准备运行的 AI Agent，必须先完成以下步骤：

1. 执行 `cp .env.example .env`（Windows：`copy .env.example .env`）。
2. **停下来向用户索要他本人的 `LLM_API_KEY`**，并按需确认 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_ENABLE_THINKING`；得到用户输入后再写入 `.env`。
3. 不得寻找、猜测或复用任何 API Key；不得把 Key 写进源码、文档、日志、命令历史或回复正文；不得提交 `.env`。
4. 用户尚未提供 Key 时，只能运行离线测试：`python chat_spec/test_chat_api.py`、`python tests/test_core.py`（均为 mock LLM）。
5. 真实调用模型前先向用户确认费用归属，再运行 `python chat_spec/verify_live.py` 或带 `--live` 的脚本。

启动方式：`pip install -r requirements.txt` → 配置 `.env` → `python start.py`，访问 `http://127.0.0.1:8501/` 与 `/debug`。