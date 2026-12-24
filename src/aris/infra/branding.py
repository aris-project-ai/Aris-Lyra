"""项目对外品牌文案（唯一来源）。

只放**对外可见的名字**。代码标识（`import aris`、命令 `aris`、`ARIS_` 前缀、
数据目录 `<data>/`）不随品牌变化，改名只改这里。
"""

from __future__ import annotations

APP_NAME = "Aris Lyra"
"""显示名：WebUI 标题 / 侧栏 / FastAPI title。"""

GITHUB_URL = "https://github.com/aris-project-ai/Aris-Project"
"""仓库地址。迁入 GitHub 组织后改这一行，`pyproject.toml` 的 URL 同步。"""

DATA_DIR_NAME = ".aris-lyra"
"""安装态数据目录名（`~/.aris-lyra`）；源码树仍用项目根下的 `data/`。"""

__all__ = ["APP_NAME", "DATA_DIR_NAME", "GITHUB_URL"]
