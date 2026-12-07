"""WebUI 的可调参数（优先级：代码内默认值 < `<data>/config/webui.toml`）。

WebUI 是管理后台，host / port / 会话天数都是本机运维参数，**不随配置档**。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..infra.toml import load_config


@dataclass
class WebUIConfig:
    """WebUI 监听与会话参数。"""

    host: str = "0.0.0.0"
    port: int = 9690
    session_days: int = 7
    # 侧栏是否显示审计入口（审计本身只在内存，见 plan §4.20）
    show_audit: bool = False


def get_webui_config() -> WebUIConfig:
    """加载 WebUI 配置（不需要单例：解析监听地址时现读一次）。"""
    return load_config(WebUIConfig(), "webui.toml")
