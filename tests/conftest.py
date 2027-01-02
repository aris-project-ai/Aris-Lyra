"""pytest 共享配置：全局静音 + 公共 fixture。

原根目录各测试脚本模块顶部反复做的两件事——静音 loguru、静音
notify.broadcast——收口到此处一次完成。公共 fixture 管理 mock 服务器的
生命周期与工具注册表。

注意：bus 服务级别的临时替换（如 web 迁移测试的 fake http.request）在各
测试文件内部自行负责恢复，不在此全局处理（保持 conftest 精简）。
"""

from __future__ import annotations

import sys
from collections.abc import Iterator

import pytest
from loguru import logger

logger.remove()
logger.add(sys.stderr, level="WARNING")

# 触发 aris.core 包导入（其 http 子模块导入即 provide http.request 服务），
# 保证 test_http_request.py 里走真实 call("http.request") 的用例可用。
import aris.core  # noqa: E402,F401
import aris.core.connection.llm.notify as notify  # noqa: E402

# 错误处理会广播桌面通知，测试里全局静音
notify.broadcast = lambda *a, **k: None

from aris.behavior.registry import ToolRegistry  # noqa: E402
from aris.behavior.tools.http_request import register as reg_http  # noqa: E402
from aris.serve import assemble as _assemble  # noqa: E402

# 全量组装总线服务：与 `aris serve` / `aris web` 共用同一份（serve.assemble()）。
# 测试也是宿主——create_app() 不再自己 import 各模块，建应用前得先注册好服务。
_assemble()

# 会话启动时记录原始数据目录（后续用例可能改 ARIS_DATA_DIR / paths.data_root）
from aris.infra import paths as _paths  # noqa: E402

_ORIG_ROOT = _paths.data_root()

# 语言固定为 zh-CN：CI / 终端环境的 LANG 可能把 t() 切成 en，让断言中文输出的用例随机失败。
# 需要别的语言的用例自己 set_locale。
from aris.i18n import set_locale as _set_locale  # noqa: E402
from support.mock_http import MockHTTP  # noqa: E402
from support.mock_llm_server import MockLLMServer  # noqa: E402

_set_locale("zh-CN")


@pytest.fixture(scope="session", autouse=True)
def _require_external_services() -> None:
    """集成 job 的保险：声明需要 PG / embedding 时，缺服务必须失败而不是 skip。"""
    from support.marks import require_services

    require_services()


@pytest.fixture(autouse=True)
def _skip_unprovisioned_embedding(request: pytest.FixtureRequest) -> None:
    """带 embedding 标记的用例：运行时或模型没装就跳过；装了却坏不跳，让用例自己失败。

    放在 setup 而不是收集期：判断只在真要跑这类用例时才做，`--collect-only`（IDE 的
    测试发现）与 `-m` / `-k` 筛掉的用例都不触发。
    """
    if request.node.get_closest_marker("embedding") is None:
        return

    from support.embedding import embedding_skip_reason

    reason = embedding_skip_reason()
    if reason is not None:
        pytest.skip(reason)


@pytest.fixture(autouse=True)
def _isolate_temp_data_dir_from_real_db(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用例把数据目录打到临时目录时，不得静默连到默认端口上的真实库。

    `detect()` 在临时目录探不到便携实例，原会回落到 DEFAULT_PORT 55432——
    正好是开发机真实库。这里在 detect 层显式钉端口：声明 `pg` marker 的用例
    钉到真实运行端口（直连与连接池一致），其余用例钉到无监听的隔离端口。
    """
    import os
    from pathlib import Path

    from aris.store import db as store_db
    from aris.store import pool as store_pool
    from aris.store.pgenv import DEFAULT_PORT, detect

    real_root = Path(os.environ.get("ARIS_DATA_DIR") or _ORIG_ROOT).resolve()
    real_port = detect(real_root).port
    is_pg = request.node.get_closest_marker("pg") is not None
    guard_port = DEFAULT_PORT + 1 if real_port == DEFAULT_PORT else DEFAULT_PORT
    if not is_pg:
        from dataclasses import replace

        from aris.store.conf import get_store_config

        # 非集成用例不保证 PG 在跑；短超时避免每次借连接白等生产值 5 秒
        monkeypatch.setattr(
            store_pool,
            "get_store_config",
            lambda: replace(get_store_config(), pool_timeout=0.2),
        )

    def guarded_detect(data_dir: Path | str | None = None):
        root = (
            Path(data_dir)
            if data_dir is not None
            else Path(os.environ.get("ARIS_DATA_DIR") or "").resolve()
            if os.environ.get("ARIS_DATA_DIR")
            else Path(_ORIG_ROOT)
        ).resolve()
        if (
            root != real_root
            and not os.environ.get("ARIS_PG_DSN")
            and "ARIS_PG_PORT" not in os.environ
        ):
            monkeypatch.setenv("ARIS_PG_PORT", str(real_port if is_pg else guard_port))
        return detect(data_dir)

    monkeypatch.setattr(store_pool, "detect", guarded_detect)
    monkeypatch.setattr(store_db, "detect", guarded_detect)


@pytest.fixture
def llm_server() -> Iterator[MockLLMServer]:
    """干净的 mock LLM 端点：测试自行 register 场景，teardown 关闭。"""
    server = MockLLMServer().start()
    yield server
    server.stop()


@pytest.fixture
def http_server() -> Iterator[MockHTTP]:
    """本地 mock HTTP 服务（http_request 工具测试用）。"""
    server = MockHTTP().start()
    yield server
    server.stop()


@pytest.fixture
def http_registry() -> ToolRegistry:
    """注册了 http_request 工具的 ToolRegistry。"""
    reg = ToolRegistry()
    reg_http(reg)
    return reg
