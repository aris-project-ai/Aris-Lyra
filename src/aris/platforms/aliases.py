"""AliasBook：别名生成 / 清洗 / 去重 / 解析（平台无关；§4.4 别名规则 2026-11-13 定）。

- 格式 `平台短名·名称`（如 Matrix·摸鱼群）；**默认不拼完整 id**、不加「群 / 私聊」段；
- 优先级：用户手填（[[chats]].name）＞ 运行时自动名；
- 唯一性**按角色（cid）**：覆盖该角色绑定的所有账号；
- 撞车处理：先补账号显示名（Matrix·摸鱼群（小号）），仍撞才补完整 id。
- 解析失败返回 None + 全部候选（错误列候选给模型）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AliasEntry:
    """一条别名 → 聊天映射。"""

    alias: str  # 清洗后的最终别名（Matrix·摸鱼群）
    account: str
    chat_id: str
    chat_type: str  # group | private
    display_name: str  # 手填名或自动名（不含平台前缀）
    source: str  # "manual" | "auto"


@dataclass(frozen=True)
class RuntimeChat:
    """同步后从平台房间得出的运行时信息（适配器产出 → manager 汇总进别名簿）。

    `candidates` 是自动名候选，按优先级排；用户手填的 `[[chats]].name` 优先于全部候选。
    """

    account: str
    chat_id: str
    chat_type: str  # group | private（`[[chats]].type` 可覆盖）
    candidates: list[str]  # 自动名候选


@dataclass
class AliasBook:
    """一个角色（cid）的别名簿：注册（sync 后重建）→ 解析（send_message 用）。"""

    platform_label: str = "Matrix"  # 默认平台短名（单平台兼容）
    platform_labels: dict[str, str] = field(default_factory=dict)  # 账号 → 平台短名
    entries: dict[str, AliasEntry] = field(default_factory=dict)  # 清洗别名 → entry

    def label_for(self, account: str) -> str:
        """按账号取平台短名（未知账号退回默认）。"""
        return self.platform_labels.get(account, self.platform_label)

    def register(
        self,
        *,
        account: str,
        account_display: str,
        chat_id: str,
        chat_type: str,
        manual_name: str = "",
        auto_candidates: list[str] | None = None,
    ) -> str | None:
        """注册一个聊天；返回最终别名（撞到完全相同 chat_id 时幂等返回旧别名）。"""
        existing = self._find_by_chat(chat_id)
        if existing is not None:
            return existing.alias
        display = (manual_name or "").strip()
        source = "manual"
        if not display:
            source = "auto"
            display = next((c for c in (auto_candidates or []) if c.strip()), "")
        if not display:
            return None  # 无任何候选：不注册（模型侧看不到该聊天）
        base = f"{self.label_for(account)}·{display}"
        alias = base
        if alias in self.entries:
            alias = f"{base}（{account_display or account}）"  # 撞车 → 补账号显示名
            if alias in self.entries:
                alias = f"{base}（{chat_id}）"  # 仍撞 → 补完整 id
        entry = AliasEntry(
            alias=alias,
            account=account,
            chat_id=chat_id,
            chat_type=chat_type,
            display_name=display,
            source=source,
        )
        self.entries[alias] = entry
        return alias

    def resolve(self, alias: str) -> AliasEntry | None:
        """别名 → 映射（清洗后精确匹配；大小写不敏感）。"""
        wanted = self._clean(alias)
        for key, entry in self.entries.items():
            if key.lower() == wanted.lower():
                return entry
        return None

    def candidates(self) -> list[str]:
        """全部别名（解析失败时列给模型）。"""
        return sorted(self.entries)

    def _find_by_chat(self, chat_id: str) -> AliasEntry | None:
        for entry in self.entries.values():
            if entry.chat_id == chat_id:
                return entry
        return None

    @staticmethod
    def _clean(alias: str) -> str:
        """清洗：全角点 / 空白归一。"""
        return alias.strip().replace("・", "·").replace("．", "·")


def build_book(
    *,
    platform_label: str,
    config: Any,  # PlatformsConfig：手填名 / 类型覆盖在 [[chats]]，账号显示名在 [[accounts]]
    runtime_chats: Any,  # Iterable[RuntimeChat]：各账号同步到的房间
    platform_labels: dict[str, str] | None = None,  # 账号 → 平台短名
) -> AliasBook:
    """从配置 + 同步到的房间清单重建别名簿（每次房间快照更新后调用）。

    手填名（`[[chats]].name`）优先于运行时自动名；`[[chats]].type` 覆盖同步判出的聊天类型。
    一个房间只注册一次：先到的账号拿到别名，其余账号再进同一房间沿用。
    """
    labels = dict(platform_labels or {})
    book = AliasBook(platform_label=platform_label, platform_labels=labels)
    manual = {(chat.account, chat.id): chat for chat in getattr(config, "chats", None) or []}
    account_names = {
        acc.id: (acc.name or acc.id) for acc in getattr(config, "accounts", None) or []
    }
    for chat in runtime_chats:
        override = manual.get((chat.account, chat.chat_id))
        book.register(
            account=chat.account,
            account_display=account_names.get(chat.account, chat.account),
            chat_id=chat.chat_id,
            chat_type=override.type if override is not None else chat.chat_type,
            manual_name=override.name if override is not None else "",
            auto_candidates=chat.candidates,
        )
    return book


def whitelist_allows(
    *,
    whitelist: Any,
    chat_id: str,
    sender: str,
) -> bool:
    """白名单判定（§4.4：enabled=False = 不限；关时不生效）。"""
    if not whitelist.enabled:
        return True
    if chat_id in whitelist.allow_rooms:
        return True
    return sender in whitelist.allow_users


__all__ = ["AliasBook", "AliasEntry", "RuntimeChat", "build_book", "whitelist_allows"]
