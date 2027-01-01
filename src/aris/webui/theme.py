"""界面主题与强调色：服务端渲染到 <html> 上（S2）。

契约（`docs/process/v1.0.0-plan.md` §4.1）：

- **深浅色**：跟随系统（`prefers-color-scheme`），v1 也提供界面切换入口；
  用户显式选择存 `<data>/state/ui.json`，**不进模块 toml**（前端偏好，不是后端行为）。
- **强调色**：预设 6 色 + 自定义色，同样存 `ui.json`；派生色由样式层算。
- 默认：跟随系统；强调色蓝（浅色 `#2563eb` / 深色 `#3b82f6`）。

本模块只管「读出偏好 + 生成 `<html>` 属性」，不写文件（写入在设置页路由，S8 接）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 预设强调色（与 app.css 的 data-accent 选择器一一对应）
ACCENTS: tuple[str, ...] = ("blue", "cyan", "green", "purple", "orange", "pink")
ACCENT_CUSTOM = "custom"
THEMES: tuple[str, ...] = ("system", "light", "dark")
UI_STATE_FILE = "ui.json"

_DEFAULTS: dict[str, Any] = {
    "theme": "system",
    "accent": "blue",
    "accent_custom": "",
    "show_raw_keys": False,  # 设置页显示原始键名与所在文件（非配置项，S8）
    "advanced_modules": [],  # 打开「高级参数」的模块清单（S8；调坏会明显变差的项默认隐藏）
}


@dataclass(frozen=True)
class UiPreference:
    """界面偏好（主题 / 强调色）。"""

    theme: str = "system"
    accent: str = "blue"
    accent_custom: str = ""
    show_raw_keys: bool = False
    advanced_modules: list[str] = field(default_factory=list)

    def advanced_on(self, module: str) -> bool:
        """该模块的「高级参数」开关是否打开。"""
        return module in self.advanced_modules

    def html_attrs(self) -> dict[str, str]:
        """生成 `<html>` 上的 data-* 属性。

        主题用 `data-theme`（system / light / dark）表达；深色本身由 `html.dark` 类承载，
        由 `base.html` 的首屏脚本在首次绘制前补上，避免闪白（S5.5 起不再用 daisyUI 主题名）。
        """
        return {"data-accent": self.accent, "data-theme": self.theme}

    def accent_style(self) -> str:
        """自定义色的内联变量（空串 = 不注入）。"""
        if self.accent != ACCENT_CUSTOM or not self.accent_custom:
            return ""
        return f"--accent-custom: {self.accent_custom};"


def ui_state_path(data_dir: Path) -> Path:
    """`<data>/state/ui.json`。"""
    return data_dir / "state" / UI_STATE_FILE


def _sanitize(raw: dict[str, Any]) -> UiPreference:
    theme = str(raw.get("theme", "system"))
    accent = str(raw.get("accent", "blue"))
    custom = str(raw.get("accent_custom", ""))
    if theme not in THEMES:
        theme = "system"
    if accent not in (*ACCENTS, ACCENT_CUSTOM):
        accent = "blue"
    # 只接受 #rgb / #rrggbb，别的一律忽略（前端会再校验一次）
    if not _valid_hex(custom):
        custom = ""
    advanced_raw = raw.get("advanced_modules", [])
    advanced = [str(m) for m in advanced_raw] if isinstance(advanced_raw, list) else []
    return UiPreference(
        theme=theme,
        accent=accent,
        accent_custom=custom,
        show_raw_keys=bool(raw.get("show_raw_keys", False)),
        advanced_modules=advanced,
    )


def _valid_hex(value: str) -> bool:
    value = value.strip()
    if not value.startswith("#"):
        return False
    body = value[1:]
    return len(body) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in body)


def load_ui_preference(data_dir: Path) -> UiPreference:
    """读界面偏好；文件缺失 / 损坏一律按默认值（读取侧宽容降级）。"""
    path = ui_state_path(data_dir)
    if not path.is_file():
        return UiPreference()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return UiPreference()
    if not isinstance(raw, dict):
        return UiPreference()
    return _sanitize(raw)


def save_ui_preference(data_dir: Path, **changes: Any) -> UiPreference:
    """合并写入界面偏好（原子写；只接受已知键）。"""
    current = load_ui_preference(data_dir).__dict__ | _DEFAULTS
    current.update({key: value for key, value in changes.items() if key in _DEFAULTS})
    merged = _sanitize(current)
    path = ui_state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "theme": merged.theme,
        "accent": merged.accent,
        "accent_custom": merged.accent_custom,
        "show_raw_keys": merged.show_raw_keys,
        "advanced_modules": merged.advanced_modules,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return merged


__all__ = [
    "ACCENTS",
    "ACCENT_CUSTOM",
    "THEMES",
    "UI_STATE_FILE",
    "UiPreference",
    "load_ui_preference",
    "save_ui_preference",
    "ui_state_path",
]
