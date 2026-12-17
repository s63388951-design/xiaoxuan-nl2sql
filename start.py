"""公网版启动入口：启动 Flask 服务（已移除原 Streamlit 的全部启动参数）。"""
import os
import sys
from pathlib import Path

# Windows 控制台 UTF-8，避免中文日志乱码（PRD NFR-09）。
sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from server import app  # noqa: E402  （需先把项目目录加入 sys.path）

PORT = int(os.environ.get("PORT", "8501"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
