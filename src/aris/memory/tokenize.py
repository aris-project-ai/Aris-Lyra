"""中文分词：给 `tsvector` 关键词检索用（full 后端）。

## 为什么不用 `pg_trgm`

**`pg_trgm` 对中文完全无效**（2026-12-09 实测）：它默认只为字母数字生成 trigram，
`show_trgm('季度预算')` 返回**空数组**，`similarity()` 恒为 0。
契约原来写「`pg_trgm` 或 tsvector」，实测证明前者不能用于中文，已改为 jieba 分词 + tsvector。

## 为什么用 jieba 而不是只切 3 字

3 字滑窗只能命中**连续子串**（「季度的预算」查不到「季度预算」）；
jieba 能切出「季度」「预算」两个词，配合 `tsquery` 的 AND 语义可以命中。
另外 **S12 知识库二期也是 jieba**（BM25 自实现），两处用同一套分词思路，
不引入第二套认知。

## lite 不用这个

lite 是给低配设备的，多一个 jieba 词典依赖不合理；它用 FTS5 + trigram。
代价是 lite 的中文检索只能命中连续 3 字子串——**这是有意接受的降级**（契约 §13）。
"""

from __future__ import annotations

import re

from loguru import logger

# 停用词：这些词出现在 tsquery 里只会降低精度，查询时过滤
# （索引时不滤——索引要保真，过滤放在查询侧才能随时调整）
STOPWORDS: frozenset[str] = frozenset(
    {
        "的",
        "了",
        "是",
        "在",
        "和",
        "与",
        "就",
        "都",
        "而",
        "及",
        "或",
        "把",
        "被",
        "让",
        "给",
        "对",
        "从",
        "到",
        "吗",
        "呢",
        "吧",
        "啊",
        "哦",
        "嗯",
    }
)

# 单个汉字在 tsvector 里意义很小（且会让命中爆炸），但仍保留——
# 有时人名就是一个字。查询侧靠 tsquery 的 AND 控制精度。
_CLEAN = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def tokenize(text: str, *, for_query: bool = False) -> list[str]:
    """把文本切成词项。

    `for_query=True` 时**过滤停用词**（查询侧才需要）；索引侧保留全部，
    这样将来想调停用词表不用重建索引。
    """
    if not text or not text.strip():
        return []
    import jieba

    # 标点 / 空白先清掉：jieba 会把它们当独立 token，进 tsvector 是噪音
    cleaned = _CLEAN.sub(" ", text)
    words = [w.strip().lower() for w in jieba.cut(cleaned) if w.strip()]
    if for_query:
        words = [w for w in words if w not in STOPWORDS]
    # 去重保序：tsvector 本身会去重，但组装时少写几个更省
    seen: set[str] = set()
    unique: list[str] = []
    for word in words:
        if word not in seen:
            seen.add(word)
            unique.append(word)
    return unique


def to_tsquery_text(text: str) -> str:
    """把查询文本拼成 `to_tsquery` 能吃的表达式（词之间 AND）。

    为什么用 AND 而不是 OR：OR 会把任何含一个常见词的块都捞出来，
    精度崩掉；记忆检索要的是「同时提到这几个词」。

    **返回空串**时调用方应跳过关键词通路（比如整句都是停用词）。
    """
    words = tokenize(text, for_query=True)
    if not words:
        return ""
    # tsquery 里有特殊含义的字符要引号裹住，避免语法错误
    escaped = [f"'{w}'" for w in words]
    return " & ".join(escaped)


def to_tsvector_text(text: str) -> str:
    """把文本拼成可 `::tsvector` 转换的字符串（写入侧用）。

    格式是 `'词':位置` 的串。我们不需要位置信息（不做短语查询），
    所以只给词、省略位置——PG 会自己编号。
    """
    words = tokenize(text)
    if not words:
        return ""
    escaped = [w.replace("'", "''") for w in words]
    return " ".join(f"'{w}'" for w in escaped)


def warm_up() -> None:
    """预热 jieba 词典（首次加载约 1 秒）。

    在 serve 启动时调一次，避免第一次记忆检索多等一秒。失败只记日志：
    分词失败意味着记忆关键词检索不可用，但不该拖垮整个启动。
    """
    try:
        import jieba

        jieba.initialize()
    except Exception as exc:  # noqa: BLE001 —— 词典加载失败只影响关键词检索
        logger.warning(f"jieba 词典预热失败，关键词检索会退化：{exc}")


__all__ = [
    "STOPWORDS",
    "to_tsquery_text",
    "to_tsvector_text",
    "tokenize",
    "warm_up",
]
