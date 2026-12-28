"""统一日志配置（loguru）。

输出到控制台（stderr）与日志文件，文件按「天 + 大小」双重轮转：
- 目录结构：`<data_dir>/logs/YYYY-MM-DD/aris.log`，跨天自动建新文件夹
- 文件达到大小上限（默认 10 MB）自动切新文件（aris.log.1、aris.log.2 ...）

控制台日志级别可与文件日志分离：默认控制台只显示 WARNING 及以上（安静），
调试时可通过 CLI `--verbose` 把控制台级别提上来。

**写入前脱敏**（S5 §12「日志」）：`sk-…` / `Bearer …` / `api_key=…` 一律替换成
`[REDACTED]`。日志是给人看的运维材料，不是密钥的第二份副本。

**`[chat]` 频道**：对话正文默认写、可整体关闭（`logging.toml` 的 `log_chat_content`）；
运维日志一条不少。`aris logs export` 导出时默认剔除 `[chat]` 行，避免对话原样进 issue。
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from .toml import load_config

if TYPE_CHECKING:
    from loguru import Record

_CONSOLE_FORMAT = (
    "<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | "
    "<cyan>{name}</cyan> | <level>{message}</level>"
)
_FILE_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | "
    "<cyan>{name}</cyan> | <level>{message}</level>"
)

# 对话频道标记：正文类日志以它开头，导出时可整类剔除
CHAT_CHANNEL = "[chat]"

# 单条消息上限（字符）：超长截断并标 `…[+N]`，避免一条日志吃掉几 MB
MAX_MESSAGE_CHARS = 4000

# 脱敏规则（写进文件与控制台之前统一过一遍）
# 只用标准库 re：不为「替换几个前缀」引第三方库
_SK_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)
_APIKEY_RE = re.compile(
    r"(api[_-]?key\s*[=:]\s*)"
    r"[A-Za-z0-9._\-]{8,}",
    re.IGNORECASE,
)


@dataclass
class LoggingConfig:
    """文件日志可调参数（data/config/logging.toml）。"""

    file_rotation: str = "10 MB"
    retention: str = "30 days"
    # 是否把对话正文写进日志（默认写；关掉后 `[chat]` 行整条丢弃）
    log_chat_content: bool = True


_logging_config = load_config(LoggingConfig(), "logging.toml")


def redact(text: str) -> str:
    """把密钥与令牌替换成 `[REDACTED]`（写入与导出共用）。"""
    result = _SK_RE.sub("[REDACTED]", text)
    result = _BEARER_RE.sub(r"\1[REDACTED]", result)
    return _APIKEY_RE.sub(r"\1[REDACTED]", result)


def truncate(text: str, *, limit: int = MAX_MESSAGE_CHARS) -> str:
    """超长消息截断并标注被砍掉多少字符。"""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…[+{len(text) - limit}]"


def prepare(message: Any) -> str:
    """写日志前的统一处理：脱敏 → 截断。"""
    return truncate(redact(str(message)))


def is_chat_line(line: str) -> bool:
    """判断一行是否属于对话频道（导出时整类剔除）。"""
    return CHAT_CHANNEL in line


def _patcher(record: Record) -> None:
    """loguru patcher：每条记录进 sink 之前过一遍脱敏 / 截断 / 频道开关。"""
    message = record["message"]
    if is_chat_line(message) and not _logging_config.log_chat_content:
        # 关掉对话正文时整条丢弃：留空壳会让人以为「有内容被藏了」
        record["extra"]["_skip"] = True
        return
    record["message"] = prepare(message)


def _filter(record: Record) -> bool:
    """sink 过滤器：patcher 标记跳过的记录不进 sink。"""
    return not record["extra"].get("_skip", False)


def setup_logging(
    level: str = "INFO",
    data_dir: Path | None = None,
    *,
    console: bool = True,
    console_level: str | None = None,
) -> None:
    """配置全局日志：控制台（可选）+ 按天/大小轮转的文件日志。

    参数:
        level: 文件日志级别（DEBUG / INFO / WARNING / ERROR），大小写不敏感。
        data_dir: 数据根目录，日志文件写入 `<data_dir>/logs/YYYY-MM-DD/`；
            为 None 时取全局配置 settings.data_dir。
        console: 是否向控制台（stderr）输出日志。全屏 TUI 等「外部直接写终端
            会破坏渲染」的场景应传 False；日志仍写入文件，不会丢失。
        console_level: 控制台日志级别；为 None 时默认显示 WARNING 及以上。
    """
    if data_dir is None:
        from .settings import get_settings

        data_dir = get_settings().data_dir
    level = level.upper()
    console_level = (console_level or "WARNING").upper()
    logger.remove()
    logger.configure(patcher=_patcher)

    if console:
        logger.add(
            sys.stderr,
            level=console_level,
            format=_CONSOLE_FORMAT,
            filter=_filter,
        )

    # 按天建文件夹 + 按大小轮转：{time:YYYY-MM-DD} 在跨天时自动切新目录
    logger.add(
        data_dir / "logs" / "{time:YYYY-MM-DD}" / "aris.log",
        level=level,
        format=_FILE_FORMAT,
        rotation=_logging_config.file_rotation,
        retention=_logging_config.retention,
        encoding="utf-8",
        enqueue=True,  # 线程安全，异步写文件
        backtrace=True,  # 记录异常完整堆栈
        diagnose=True,  # 记录异常变量值，便于调试
        filter=_filter,
    )


__all__ = [
    "CHAT_CHANNEL",
    "LoggingConfig",
    "is_chat_line",
    "prepare",
    "redact",
    "setup_logging",
    "truncate",
]
