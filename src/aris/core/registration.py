"""core 常驻服务的显式注册（由 serve.assemble 调用）。

core 自身的基础服务不依赖 import 副作用：组装根在每次装配开始时重置总线，
再调用 :func:`register_core_services` 显式绑定。实例型服务（LLM 引擎的
stream / deltas）由 behavior 运行时在构建时绑定。
"""

from __future__ import annotations


def register_core_services() -> None:
    """绑定 core 基础设施的契约服务。"""
    from .. import config_registry
    from ..service.core import audit as audit_contract
    from ..service.core import config as config_contract
    from ..service.core import http as http_contract
    from ..service.core.llm import fetch as fetch_contract
    from ..service.core.llm import missing as missing_contract
    from ..service.core.llm import providers as providers_contract
    from . import audit, http
    from .connection.llm import fetch, manage

    audit_contract.recent.bind(audit.query_recent)
    audit_contract.summary.bind(audit.query_summary)
    http_contract.request.bind(http.request)
    config_contract.items.bind(config_registry.config_items)
    providers_contract.load.bind(manage.providers_load)
    providers_contract.add.bind(manage.provider_add)
    providers_contract.delete.bind(manage.provider_delete)
    providers_contract.model_add.bind(manage.model_add)
    providers_contract.model_delete.bind(manage.model_delete)
    providers_contract.check.bind(manage.providers_check)
    fetch_contract.plan.bind(fetch.fetch_plan)
    fetch_contract.apply.bind(fetch.fetch_apply)
    missing_contract.list.bind(fetch.missing_list)


__all__ = ["register_core_services"]
