"""思考档位解析（§4.3.1：不映射档位，原样透传）。

各提供商的档位名 / 语义不同，映射表必然漂移；Aris 只做原样透传：
- 模型元信息存原样的档位表（thinking_efforts）与是否支持显式关闭（thinking_off_supported）；
- 角色 / 模型 / 请求都填原样值；
- 请求原样发给提供商。

优先级：请求级（会话已把角色级合成进 ChatRequest.thinking）> 模型级 thinking_default >
提供方默认（None = 不传）。非思考模型（capabilities 无 reasoning）设了也忽略。
"""

from __future__ import annotations

from .config import LLMModel

# 档位字符串里的「显式关闭」标记（不是提供方档位名）；是否允许由 off_supported 决定
THINKING_OFF = "off"


def resolve_thinking_level(request_level: str | None, model: LLMModel | None) -> str | None:
    """按「请求级 > 模型级 > 提供方默认」解析本次请求的思考档位。

    参数:
        request_level: 请求携带的档位（会话已把角色级合成进来）；None / 空串 = 未指定。
        model: 本次实际要用的模型条目（fallback 时逐条解析）。

    返回:
        要发给提供方的档位字符串；None = 不传该字段。
    """
    if model is not None and "reasoning" not in model.capabilities:
        # 非思考模型：设了也忽略
        return None
    level = request_level or (model.thinking_default if model is not None else None)
    if not level:
        return None
    if level == THINKING_OFF and not (model is not None and model.thinking_off_supported):
        # 模型不支持显式关闭：off 不传，跟提供方默认（UI 上该档位置灰）
        return None
    return level


__all__ = ["THINKING_OFF", "resolve_thinking_level"]
