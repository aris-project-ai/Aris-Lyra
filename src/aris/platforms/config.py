"""platforms.toml 解析与校验（§4.4 平台配置结构，2026-11-11 定）。

一个文件装两样：`[[accounts]]`（账号 + 白名单 + 门控默认）与平铺 `[[chats]]`（按聊天覆盖）。
**平铺不嵌套**：`[[accounts.chats]]` 在 TOML 里绑定「最后一个条目」，手改容易挂错账号；
平铺数组用 `account` 指归属。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from typing import Any

from aris.infra.toml import config_path

# 门控档位（§4.4 门控段；decision_batch 判定 S11 接线，本批降级 probability）
GATES = ("always", "only_trigger", "direct", "mention", "slash", "probability", "decision_batch")

# 支持的平台类型与别名短名（新增平台只改这两处 + registry 工厂）
PLATFORM_TYPES = ("matrix", "weixin_clawbot")
PLATFORM_LABELS = {"matrix": "Matrix", "weixin_clawbot": "微信"}


def platform_label(account_or_type: Any) -> str:
    """按账号（或类型字符串）取别名/入站平台短名。"""
    acc_type = getattr(account_or_type, "type", account_or_type)
    return PLATFORM_LABELS.get(str(acc_type), str(acc_type))


@dataclass(frozen=True)
class GateConfig:
    """门控默认（按聊天类型）。"""

    private: str = "always"
    group: str = "only_trigger"
    probability: float = 0.3


@dataclass(frozen=True)
class ChatOverride:
    """`[[chats]]`：按聊天覆盖门控 / 手填别名。"""

    account: str
    id: str
    type: str = "group"  # group | private
    name: str = ""  # 用户手填别名（最高优先级；空 = 运行时自动名）
    gate: str | None = None  # None = 走 gate_defaults.<type>
    probability: float | None = None


@dataclass(frozen=True)
class Whitelist:
    """白名单（谁进得来）。"""

    enabled: bool = True
    allow_users: list[str] = field(default_factory=list)
    allow_rooms: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PlatformAccount:
    """一个消息平台账号（按 type 分支，Matrix 字段非必填）。"""

    id: str
    type: str = "matrix"
    name: str = ""
    enabled: bool = True
    homeserver: str = ""
    user_id: str = ""
    cid: str = ""  # 绑定角色（character.toml.platform_ids 反向校验）
    device_id: str = ""  # 空 = 首登由 homeserver 生成后写回
    e2ee: bool = False
    auto_join: bool = False
    offline_replay_minutes: int = 60
    offline_replay_max_per_room: int = 50
    max_media_bytes: int = 20 * 1024 * 1024
    whitelist: Whitelist = field(default_factory=Whitelist)
    gate_defaults: GateConfig = field(default_factory=GateConfig)


@dataclass(frozen=True)
class PlatformsConfig:
    """platforms.toml 全量。"""

    accounts: list[PlatformAccount] = field(default_factory=list)
    chats: list[ChatOverride] = field(default_factory=list)
    allow_mention: bool = True
    allow_quote: bool = True


class PlatformsConfigError(Exception):
    """platforms.toml 非法（启动清单 / 页面醒目展示；不静默兜底）。"""


def load_platforms() -> PlatformsConfig:
    """读 platforms.toml 并校验（文件缺失 = 空配置，模块照常装配）。"""
    path = config_path("platforms.toml")
    if path is None or not path.is_file():
        return PlatformsConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise PlatformsConfigError(f"platforms.toml 解析失败：{e}") from e
    return parse_platforms(data)


def parse_platforms(data: dict) -> PlatformsConfig:
    """从字典解析并校验（测uale试可直接喂字典）。"""
    accounts: list[PlatformAccount] = []
    by_id: dict[str, PlatformAccount] = {}
    for raw in data.get("accounts", []):
        acc = PlatformAccount(
            id=str(raw.get("id", "")),
            type=str(raw.get("type", "matrix")),
            name=str(raw.get("name", "")),
            enabled=bool(raw.get("enabled", True)),
            homeserver=str(raw.get("homeserver", "")),
            user_id=str(raw.get("user_id", "")),
            cid=str(raw.get("cid", "")),
            device_id=str(raw.get("device_id", "")),
            e2ee=bool(raw.get("e2ee", False)),
            auto_join=bool(raw.get("auto_join", False)),
            offline_replay_minutes=int(raw.get("offline_replay_minutes", 60)),
            offline_replay_max_per_room=int(raw.get("offline_replay_max_per_room", 50)),
            max_media_bytes=int(raw.get("max_media_bytes", 20 * 1024 * 1024)),
            whitelist=Whitelist(
                enabled=bool(raw.get("whitelist", {}).get("enabled", True)),
                allow_users=list(raw.get("whitelist", {}).get("allow_users", [])),
                allow_rooms=list(raw.get("whitelist", {}).get("allow_rooms", [])),
            ),
            gate_defaults=GateConfig(
                private=str(raw.get("gate_defaults", {}).get("private", "always")),
                group=str(raw.get("gate_defaults", {}).get("group", "only_trigger")),
                probability=float(raw.get("gate_defaults", {}).get("probability", 0.3)),
            ),
        )
        if not acc.id:
            raise PlatformsConfigError("[[accounts]] 缺少 id")
        if acc.id in by_id:
            raise PlatformsConfigError(f"账号 id 重复：{acc.id}")
        if acc.type not in PLATFORM_TYPES:
            raise PlatformsConfigError(
                f"账号 {acc.id} 平台类型未知：{acc.type}（可选 {'/'.join(PLATFORM_TYPES)}）"
            )
        if acc.type == "matrix":
            if not acc.homeserver:
                raise PlatformsConfigError(f"账号 {acc.id} 缺少 homeserver")
            if not acc.user_id:
                raise PlatformsConfigError(f"账号 {acc.id} 缺少 user_id")
        for gate in (acc.gate_defaults.private, acc.gate_defaults.group):
            if gate not in GATES:
                raise PlatformsConfigError(
                    f"账号 {acc.id} 门控档位非法：{gate}（可选 {'/'.join(GATES)}）"
                )
        by_id[acc.id] = acc
        accounts.append(acc)

    chats: list[ChatOverride] = []
    for raw in data.get("chats", []):
        chat = ChatOverride(
            account=str(raw.get("account", "")),
            id=str(raw.get("id", "")),
            type=str(raw.get("type", "group")),
            name=str(raw.get("name", "")),
            gate=(str(raw["gate"]) if "gate" in raw else None),
            probability=(float(raw["probability"]) if "probability" in raw else None),
        )
        if chat.account not in by_id:
            raise PlatformsConfigError(f"[[chats]] account 不存在：{chat.account}")
        if chat.type not in ("group", "private"):
            raise PlatformsConfigError(f"[[chats]] {chat.id} type 非法：{chat.type}")
        if chat.gate is not None and chat.gate not in GATES:
            raise PlatformsConfigError(f"[[chats]] {chat.id} gate 非法：{chat.gate}")
        chats.append(chat)

    return PlatformsConfig(
        accounts=accounts,
        chats=chats,
        allow_mention=bool(data.get("allow_mention", True)),
        allow_quote=bool(data.get("allow_quote", True)),
    )


__all__ = [
    "GATES",
    "PLATFORM_LABELS",
    "PLATFORM_TYPES",
    "ChatOverride",
    "GateConfig",
    "MatrixAccount",
    "PlatformAccount",
    "PlatformsConfig",
    "PlatformsConfigError",
    "Whitelist",
    "load_platforms",
    "parse_platforms",
    "platform_label",
]


# 兼容旧导入名（Matrix 是首个平台，内部统一用 PlatformAccount）
MatrixAccount = PlatformAccount
