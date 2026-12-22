"""角色的 `prompt.md`:完整人设 / 系统提示词正文(S10 §4.8)。

一个角色只有两类文件:

- `prompt.md` —— 人设正文,单文件、整段可编辑、所见即所得;
- `character.toml` —— 配置(名字 / 记忆库 / 模型 / 两周记模型 / 思考档位 / 报错文案)。

**默认不带角色设定**:新角色的 `prompt.md` 是空的,人设完全交予用户。
工具提示与技能菜单也不写进文件:它们由 `BehaviorRuntime.system_prompt()` 运行期追加。
"""

from __future__ import annotations

from pathlib import Path

PROMPT_FILE = "prompt.md"
CHARACTER_FILE = "character.toml"
DEFAULT_NAME = "Aris"
# 默认人设为空:不替用户设定角色
DEFAULT_PROMPT = ""


def read_prompt(directory: Path) -> str:
    """读 `prompt.md`;缺失返回空串(是否存在由调用方判定)。"""
    path = directory / PROMPT_FILE
    return path.read_text("utf-8") if path.is_file() else ""


def write_prompt(directory: Path, text: str) -> None:
    """写 `prompt.md`(整段覆盖)。"""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / PROMPT_FILE).write_text(text, "utf-8")


__all__ = [
    "CHARACTER_FILE",
    "DEFAULT_NAME",
    "DEFAULT_PROMPT",
    "PROMPT_FILE",
    "read_prompt",
    "write_prompt",
]
