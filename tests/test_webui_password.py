"""WebUI 密码哈希与存储（S5a 安全修复）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aris.webui import password as pw


def test_hash_format_and_verify() -> None:
    encoded = pw.hash_password("hunter2")
    assert pw.is_hash(encoded)
    assert encoded.startswith("scrypt$")
    assert "hunter2" not in encoded
    assert pw.verify_password("hunter2", encoded)
    assert not pw.verify_password("wrong", encoded)


def test_hash_is_salted() -> None:
    """同一密码两次哈希不同（salt 随机）。"""
    first = pw.hash_password("same")
    second = pw.hash_password("same")
    assert first != second
    assert pw.verify_password("same", first) and pw.verify_password("same", second)


def test_empty_password_rejected() -> None:
    with pytest.raises(ValueError):
        pw.hash_password("")


def test_verify_rejects_garbage() -> None:
    assert not pw.verify_password("x", "")
    assert not pw.verify_password("x", "not-a-hash")
    assert not pw.verify_password("x", "scrypt$bad")
    assert not pw.verify_password("", pw.hash_password("x"))


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    (root / "config").mkdir(parents=True)
    monkeypatch.setenv("ARIS_DATA_DIR", str(root))
    from aris.infra import paths

    monkeypatch.setattr(paths, "data_root", lambda: root)
    return root


def test_write_password_hash_no_plaintext(data_dir: Path) -> None:
    from aris.webui.secrets_store import HASH_FIELD, WEBUI_SECTION, write_password_hash

    path = write_password_hash("secret123")
    text = path.read_text(encoding="utf-8")
    assert WEBUI_SECTION in text and HASH_FIELD in text
    assert "secret123" not in text
    assert oct(path.stat().st_mode)[-3:] == "600"


def test_write_replaces_legacy_plaintext(data_dir: Path) -> None:
    from aris.webui.secrets_store import LEGACY_FIELD, WEBUI_SECTION, write_password_hash

    secrets_file = data_dir / "config" / "secrets.toml"
    secrets_file.write_text(f'[{WEBUI_SECTION}]\n{LEGACY_FIELD} = "oldplain"\n', encoding="utf-8")
    path = write_password_hash("newpass")
    text = path.read_text(encoding="utf-8")
    assert "oldplain" not in text


def test_clear_password(data_dir: Path) -> None:
    from aris.webui.secrets_store import clear_password, write_password_hash

    write_password_hash("x")
    assert clear_password() is True
    assert clear_password() is False


def test_legacy_plaintext_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """旧明文密码兼容（未来版本移除）。"""
    from aris.webui import auth

    monkeypatch.setattr(auth, "_password_hash", lambda: "")
    monkeypatch.setattr(auth, "_legacy_password", lambda: "plain")
    assert auth.is_password_configured()
    assert auth.check_password("plain")
    assert not auth.check_password("wrong")


def test_hash_takes_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    from aris.webui import auth

    monkeypatch.setattr(auth, "_password_hash", lambda: pw.hash_password("hashed"))
    monkeypatch.setattr(auth, "_legacy_password", lambda: "plain")
    assert auth.check_password("hashed")
    assert not auth.check_password("plain")
