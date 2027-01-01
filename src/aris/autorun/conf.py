"""autorun 模块配置（`data/config/autorun.toml`，§4.11）。

扁平键；时区探测规则：**显式 toml > tzlocal > UTC+warning**
（tzlocal 在 Windows 自动带 tzdata 并读注册表映射 IANA 名，Linux/macOS 读 /etc/localtime）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from loguru import logger
from tzlocal import get_localzone

from ..infra.toml import load_config


@dataclass
class AutorunConfig:
    """autorun 可调参数（data/config/autorun.toml）。"""

    # IANA 时区名；空 = 启动时探测（显式配置优先，不存「已验证状态」）
    timezone: str = ""
    # 漏跑补偿窗口（秒）；超出只重算下次触发不补跑
    catch_up_window: int = 3600
    # 排队超过该秒数丢弃
    max_delay: int = 600
    # 每 cid 任务数上限（含 agent 自建任务）
    max_tasks_per_cid: int = 50
    # 没配决策模型或重试仍失败时的行为：deliver（投给会话主 LLM）/ skip
    no_decision_action: str = "deliver"


_autorun_config: AutorunConfig | None = None


def get_autorun_config() -> AutorunConfig:
    """加载 autorun 配置（模块级单例；缺失用代码默认值）。"""
    global _autorun_config
    if _autorun_config is None:
        _autorun_config = load_config(AutorunConfig(), "autorun.toml")
    return _autorun_config


def reset_autorun_config() -> None:
    """丢掉缓存（测试用）。"""
    global _autorun_config
    _autorun_config = None


def resolve_timezone(explicit: str = "", *, task_timezone: str = "") -> ZoneInfo:
    """运行时重探时区：任务级显式 > 全局显式 > tzlocal > UTC+warning。

    不把探测结果存进库（可迁移性：换机重探）。
    """
    name = task_timezone.strip() or explicit.strip()
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            logger.warning(f"配置的 IANA 时区非法（{name!r}），回退探测：{exc}")
    try:
        detected = str(get_localzone())
        if detected:
            return ZoneInfo(detected)
    except Exception as exc:  # noqa: BLE001 —— 时区探测失败按 UTC+warning 降级
        logger.warning(f"本地时区探测失败，回退 UTC：{type(exc).__name__}: {exc}")
        return ZoneInfo("UTC")
    logger.warning("本地时区探测为空，回退 UTC（请在 autorun.toml 显式设置 timezone）")
    return ZoneInfo("UTC")


def utc_now() -> datetime:
    """统一的 UTC aware 当前时间（表内时间一律 UTC，展示按任务时区）。"""
    return datetime.now(UTC)
