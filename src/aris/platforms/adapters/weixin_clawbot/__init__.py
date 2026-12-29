"""微信 ClawBot 协议客户端与扫码登录状态机。

协议与登录逻辑移植自 AstrBot（https://github.com/AstrBotDevs/AstrBot）的
`astrbot/core/platform/sources/weixin_oc/`，原项目许可证 AGPL-3.0-or-later；
本目录保留其来源归属，仅实现协议客户端与登录状态机，HTTP 层改用 httpx，
不引入 AstrBot 框架层或媒体 / AES 代码。
"""

from .client import (
    BOT_TYPE,
    CHANNEL_VERSION,
    DEFAULT_BASE_URL,
    ILINK_APP_CLIENT_VERSION,
    ILINK_APP_HEADERS,
    QR_POLL_TIMEOUT_MS,
    STALE_TOKEN_PAUSE_S,
    StaleTokenPaused,
    WeixinClawbotClient,
    WeixinClawbotError,
    WeixinClawbotUnavailable,
    base_info,
    random_wechat_uin,
)
from .login import (
    MAX_QR_REFRESH,
    LoginCredentials,
    LoginPollResult,
    QrCodeRegistration,
    QrStatus,
    WeixinClawbotLogin,
    interpret_qr_status,
    validate_redirect_host,
)

__all__ = [
    "BOT_TYPE",
    "CHANNEL_VERSION",
    "DEFAULT_BASE_URL",
    "ILINK_APP_CLIENT_VERSION",
    "ILINK_APP_HEADERS",
    "MAX_QR_REFRESH",
    "QR_POLL_TIMEOUT_MS",
    "STALE_TOKEN_PAUSE_S",
    "LoginCredentials",
    "LoginPollResult",
    "QrCodeRegistration",
    "QrStatus",
    "StaleTokenPaused",
    "WeixinClawbotClient",
    "WeixinClawbotError",
    "WeixinClawbotLogin",
    "WeixinClawbotUnavailable",
    "base_info",
    "interpret_qr_status",
    "random_wechat_uin",
    "validate_redirect_host",
]
