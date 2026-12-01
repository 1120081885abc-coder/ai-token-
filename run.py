"""开发启动入口：在项目根目录运行 `python run.py` 即可（自动重载）。
等价于 python -m uvicorn app.main:app --reload，但对 VS Code 的"直接运行"更友好。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn

from app.config import get_settings

if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=True,
        reload_dirs=[str(Path(__file__).resolve().parent / "app")],
    )
