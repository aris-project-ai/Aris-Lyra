"""CLI 组装根 / 入口（AGENTS.md §4：独立顶层包，不做可开关 CMCB 模块）。

结构：main.py（入口）/ parser.py（argparse 组装）/ commands/*（命令域）。
入口仍为 `aris.cli:main`（pyproject [project.scripts]）。
"""

from .commands.config import _cmd_config, _cmd_modules
from .commands.info import _cmd_components, _cmd_info
from .main import main

__all__ = [
    "_cmd_components",
    "_cmd_config",
    "_cmd_info",
    "_cmd_modules",
    "main",
]
