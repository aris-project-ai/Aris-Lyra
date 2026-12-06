"""入站去重（§4.4）：内存快路径 + 数据库落库记录。

Matrix 规范明确同一事件可能因 API 不同被重复返回 → 平台层按 `event_id` 去重，
**不是 chat 层**。记录保留在数据库（platform_events），不做 LRU 淘汰；
内存 set 只是同一进程内的快路径（重连后靠 DB 判重）。
"""

from __future__ import annotations

from loguru import logger

from .migrations import DEDUP_TABLE


def claim(account: str, event_id: str, chat_id: str) -> bool:
    """占用一条事件：True = 首次（应处理），False = 重复（跳过）。

    DB 不可用时保守返回 True（宁可重复处理也不丢消息），只记 warning。
    """
    from aris.core import call, has_service

    if not has_service("store.connect"):
        return True
    try:
        with call("store.connect") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"INSERT INTO {DEDUP_TABLE} (account, event_id, chat_id) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (account, event_id, chat_id),
                )
                inserted = cur.rowcount > 0
            conn.commit()
            return inserted
    except Exception as exc:  # noqa: BLE001 —— 去重失败不阻塞入站（宁可重复）
        logger.warning(f"[{account}] 去重写入失败（按首次处理）：{exc}")
        return True


def recent(account: str, limit: int = 100) -> list[dict]:
    """最近处理过的事件（诊断 / WebUI 用）。"""
    from aris.core import call, has_service

    if not has_service("store.connect"):
        return []
    with call("store.connect") as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT event_id, chat_id, received_at FROM {DEDUP_TABLE} "
            "WHERE account = %s ORDER BY received_at DESC LIMIT %s",
            (account, limit),
        )
        return [
            {"event_id": r[0], "chat_id": r[1], "received_at": r[2].isoformat()}
            for r in cur.fetchall()
        ]


__all__ = ["claim", "recent"]
