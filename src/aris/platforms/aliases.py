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


@dataclass
class AliasBook:
    """一个角色（cid）的别名簿：注册（sync 后重建）→ 解析（send_message 用）。"""

    platform_label: str = "Matrix"  # 平台短名
    entries: dict[str, AliasEntry] = field(default_factory=dict)  # 清洗别名 → entry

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
        base = f"{self.platform_label}·{display}"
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
    accounts: list[Any],  # MatrixAccount（含手填 [[chats]].name）
    runtime_names: dict[str, list[str]],  # chat_id → 自动名候选（naming 层产出）
) -> AliasBook:
    """从配置 + 运行时状态重建别名簿（Matrix 初始 /sync 后调用）。"""
    book = AliasBook(platform_label=platform_label)
    manual_by_chat: dict[str, str] = {}
    for chat in getattr(accounts, "chats", []) or []:
        if chat.name.strip():
            manual_by_chat[chat.id] = chat.name.strip()
    for account in getattr(accounts, "accounts", []) or []:
        for chat_id, cands in runtime_names.items():
            book.register(
                account=account.id,
                account_display=account.name or account.id,
                chat_id=chat_id,
                chat_type="group",  # 调用方按 m.direct / 成员数判定后传入
                manual_name=manual_by_chat.get(chat_id, ""),
                auto_candidates=cands,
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


__all__ = ["AliasBook", "AliasEntry", "build_book", "whitelist_allows"]
