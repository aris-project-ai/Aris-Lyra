"""契约加载守门：坏契约不得被 walk_packages 静默吞掉，须汇总抛出。"""

from __future__ import annotations

import pkgutil
from pathlib import Path

import pytest

import aris.service as service_pkg


def test_bad_contract_imports_collected_and_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "broken_a.py").write_text('raise ImportError("boom-a")\n', encoding="utf-8")
    (tmp_path / "broken_b.py").write_text('raise ImportError("boom-b")\n', encoding="utf-8")
    monkeypatch.setattr(service_pkg, "__path__", [str(tmp_path)])
    with pytest.raises(ImportError, match="契约声明加载失败") as exc:
        service_pkg._load_contracts()
    assert "broken_a" in str(exc.value) and "boom-a" in str(exc.value)
    assert "broken_b" in str(exc.value) and "boom-b" in str(exc.value)


def test_walk_packages_onerror_is_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def _walk(path: object, *, prefix: str, onerror: object) -> list[object]:
        assert callable(onerror) and prefix == "aris.service."
        try:
            raise ImportError("scan-failed")
        except ImportError:
            onerror("aris.service.broken_pkg")  # type: ignore[operator]
        seen.append("called")
        return []

    monkeypatch.setattr(pkgutil, "walk_packages", _walk)
    with pytest.raises(ImportError, match="契约声明加载失败") as exc:
        service_pkg._load_contracts()
    assert "broken_pkg" in str(exc.value)
    assert "scan-failed" in str(exc.value)
    assert seen == ["called"]
