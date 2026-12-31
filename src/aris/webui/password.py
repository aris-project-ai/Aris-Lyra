"""WebUI 密码哈希（scrypt，标准库）。

**为什么密码要哈希而 API key 不哈希**：密码只用于「验证相等」，永远不需要还原；
API key 要发给第三方，必须还原成原文。所以前者必须哈希，后者靠 0600 + 脱敏。

格式：`scrypt$n$r$p$<b64 salt>$<b64 hash>`
参数：n=2^15 / r=8 / p=1 / maxmem=64MB —— 单次约 0.12s，对「5 次/5 分钟」限流下的登录开销可接受。

**注意**：`hashlib.scrypt` 必须显式传 `maxmem`，否则 OpenSSL 默认 32MB 上限会在 n=2^15 时
报 `memory limit exceeded`。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from typing import Final

# 当前参数：内存 64MB，约 0.12s；改参数只影响新写入的 hash，老的按自身参数校验
_N: Final = 2**15
_R: Final = 8
_P: Final = 1
_MAXMEM: Final = 64 * 1024 * 1024
_DKLEN: Final = 32
_SALT_BYTES: Final = 16
_PREFIX: Final = "scrypt"


class PasswordHashError(ValueError):
    """密码哈希格式非法。"""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except Exception as exc:
        raise PasswordHashError(f"base64 解码失败：{exc}") from exc


def hash_password(password: str) -> str:
    """生成 `scrypt$n$r$p$salt$hash` 形式的密码哈希。"""
    if not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_N,
        r=_R,
        p=_P,
        maxmem=_MAXMEM,
        dklen=_DKLEN,
    )
    return f"{_PREFIX}${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """校验密码是否匹配给定哈希（常量时间比较）。"""
    if not password or not encoded:
        return False
    try:
        prefix, n_raw, r_raw, p_raw, salt_b64, hash_b64 = encoded.split("$")
        if prefix != _PREFIX:
            return False
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        salt = _unb64(salt_b64)
        expected = _unb64(hash_b64)
    except ValueError, PasswordHashError:
        return False
    # maxmem 按参数算，兼容将来调大 n 的旧 hash
    maxmem = 128 * n * r * 2
    try:
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=maxmem, dklen=len(expected)
        )
    except ValueError, OSError:
        return False
    return hmac.compare_digest(actual, expected)


def is_hash(value: str) -> bool:
    """字符串是否已经是本项目格式的密码哈希。"""
    return value.startswith(f"{_PREFIX}$") and value.count("$") == 5


__all__ = [
    "PasswordHashError",
    "hash_password",
    "is_hash",
    "verify_password",
]
