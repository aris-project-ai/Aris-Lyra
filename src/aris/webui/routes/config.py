"""设置页路由（S8）：消费 `config.items` 元数据渲染与保存。

**三条防污染纪律**（S8-settings.md §3）：
1. 前端偏好只进 `<data>/state/ui.json`，绝不写进任何模块 toml；
2. 保存白名单写入——只写 `config.items` 登记过的键，未登记键丢弃 + 记审计；
3. 「界面」偏好卡片从 ui.json 渲染，不注册进 config.items、不随配置档。

值联接：元数据给 default 与类型，当前值从 TOML 读（随档文件读 `<config>/<cfid>/`，
缺失回落种子）；写回 tomlkit 只改对应键，保留注释与格式。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import tomlkit
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from loguru import logger

from ...infra import paths
from ...infra import toml as cfgtoml
from ..templates import render
from ..theme import load_ui_preference

if TYPE_CHECKING:
    from ...infra.config_items import ConfigItem

router = APIRouter()

_SCALAR = (str, bool, int, float)


# ---------------------------------------------------------------- 读取


def _write_target(file: str) -> Path:
    """写回目标：随档文件写 `<config>/<active cfid>/`，全局文件写 `<config>/` 根。"""
    from ...infra import profile

    if profile.is_profile_file(file):
        return profile.profile_dir(profile.active_cfid()) / file
    return cfgtoml.config_dir() / file


def _effective_doc(file: str) -> tuple[tomlkit.TOMLDocument, Path]:
    """读当前生效文档：用户/随档文件优先，缺失用种子物化基底；返回 (文档, 写回路径)。"""
    target = _write_target(file)
    source = target if target.is_file() else paths.seed_config_file(file)
    if source is None:
        return tomlkit.document(), target
    return tomlkit.parse(source.read_text(encoding="utf-8")), target


def _toml_get(doc: tomlkit.TOMLDocument, section: str | None, name: str) -> Any:
    """按元数据的 section 路径取值（无 section = 顶层扁平键）。"""
    node: Any = doc
    if section:
        node = node.get(section)
        if node is None:
            return None
    return node.get(name) if hasattr(node, "get") else None


def _toml_set(doc: tomlkit.TOMLDocument, section: str | None, name: str, value: Any) -> None:
    """按元数据 section 路径写值；section 表缺失时创建。"""
    node: Any = doc
    if section:
        table = doc.get(section)
        if table is None or not hasattr(table, "append"):
            table = tomlkit.table()
            doc[section] = table
        node = table
    node[name] = value


def _display(value: Any, *, secret: bool = False) -> str:
    """标量 → 输入框文本（bool 统一小写）。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value) if value is not None else ""


# ---------------------------------------------------------------- 页面


@router.get("/config", response_class=HTMLResponse)
async def config_page(request: Request, tab: str | None = None) -> HTMLResponse:
    """设置页：全部配置项按分类 → section → 卡片渲染（S8 T1）。"""
    from ...config_registry import load_all
    from ...infra.profile import list_profiles, read_active

    settings = get_settings()
    prefs = load_ui_preference(settings.data_dir)
    all_items = load_all()
    from aris.service.store import pg_diagnose as bus_store_pg_diagnose

    pg_status = dict(bus_store_pg_diagnose() or {}) if bus_store_pg_diagnose.bound else {}

    # 值联接：按文件缓存文档（一个文件只 parse 一次）
    docs: dict[str, tomlkit.TOMLDocument] = {}
    cards: list[dict[str, Any]] = []
    categories: list[str] = []
    for item in all_items:
        if item.hidden:
            continue  # hidden：任何 tab 都不渲染（优先级最高）
        if item.file not in docs:
            docs[item.file], _ = _effective_doc(item.file)
        stem = item.file.removesuffix(".toml")
        current = _toml_get(docs[item.file], item.section, item.key.removeprefix(f"{stem}."))
        cards.append(
            {
                "key": item.key,
                "file": item.file,
                "name": item.key.removeprefix(f"{stem}."),
                "section": item.section,
                "category": item.category,
                "module": item.module,
                "module_enabled": item.as_dict().get("module_enabled", True),
                "label": _label(item.key),
                "desc": _desc(item.key),
                "value": _display(current),
                "control": item.control,
                "choices": item.choices or [],
                "min": item.min,
                "max": item.max,
                "required": item.required,
                "nullable": item.nullable,
                "advanced": item.advanced,
                "experimental": item.experimental,
                "condition": item.condition,
                "section_condition": item.section_condition,
                "apply": item.apply,
            }
        )
        if item.category not in categories:
            categories.append(item.category)

    # 实验室 tab：experimental 项的聚合视图（原 tab 照常保留）
    lab_cards = [c for c in cards if c["experimental"]]
    base_tabs = [*categories, "profiles", "security"]  # 配置管理 + 安全（并入设置页）
    cfg_tabs = [*base_tabs, "lab"] if lab_cards else base_tabs
    active = tab if tab in cfg_tabs else (categories[0] if categories else "ui")
    if active in ("security", "profiles"):
        shown = []  # 这两个 tab 用独立片段，不放配置卡片
    elif active == "lab":
        shown = lab_cards
    else:
        shown = [c for c in cards if c["category"] == active]

    # 模块分组（组头挂「高级参数」开关；一个开关管一个模块）
    # condition / section_condition 求值（S8 T2：某项只在相关开关打开时出现）
    # 先建「键 → 当前值」表（跨全部卡片，不只本 tab）
    all_values: dict[str, str] = {c["key"]: c["value"] for c in cards}
    for card in cards:
        cond = card.get("condition")
        card["cond_ok"] = _cond_ok(cond, all_values)

    # 「界面」偏好卡片（防污染纪律 3：从 ui.json 渲染，非配置项、不随配置档）
    if active == "ui":
        shown = [*shown, _ui_prefs_card(prefs)]
    groups: dict[str, list[dict[str, Any]]] = {}
    for card in shown:
        groups.setdefault(card["module"], []).append(card)
    group_list = [
        {
            "module": module,
            "enabled": next(c["module_enabled"] for c in cards_),
            "has_advanced": any(c["advanced"] for c in cards_),
            "advanced_on": prefs.advanced_on(module),
            "sections": _group_sections(cards_),
        }
        for module, cards_ in groups.items()
    ]

    profiles = list_profiles()  # ProfileInfo(cfid/path/is_active/is_default)
    active_profile = read_active()
    return render(
        request,
        "config.html",
        {
            "cfg_tabs": cfg_tabs,
            "active_tab": active,
            "groups": group_list,
            "profiles": profiles,
            "config_root": _config_root(),
            "active_profile": active_profile,
            "show_raw_keys": prefs.show_raw_keys,
            "values_json": _values_json(cards),
            "lab": active == "lab",
            "saved": request.query_params.get("saved") == "1",
            "error": request.query_params.get("error"),
            "restart_banner": request.query_params.get("restart") == "1",
            "pg_status": pg_status,
        },
        active_page="settings",  # 与侧栏 NavItem key 一致（否则不高亮）
    )


def _config_root() -> str:
    """配置根目录（配置管理片段展示用；经 infra 解析，不硬编码）。"""
    from ...infra import profile

    return str(profile.config_root())


def _label(key: str) -> str:
    """取 zh-CN 文案；缺了测试会红（test_config_items）。"""
    from ...i18n import t

    return t(f"config.{key}.label")


def _desc(key: str) -> str:
    from ...i18n import t

    return t(f"config.{key}.desc")


def _group_sections(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """组内再按 section 分组（无 section 归 ""）；section_condition 不满足时整节不渲染。"""
    sections: dict[str, list[dict[str, Any]]] = {}
    for card in cards:
        sections.setdefault(card["section"] or "", []).append(card)
    out: list[dict[str, Any]] = []
    for name, cards_ in sections.items():
        # 一个 section 内条件取自第一张带 section_condition 的卡片（同 section 声明一次即可）
        sec_cond = next(
            (c.get("section_condition") for c in cards_ if c.get("section_condition")), None
        )
        if sec_cond is not None:
            values = {c["key"]: c["value"] for c in cards_}
            if not _cond_ok(sec_cond, values):
                continue  # 整节隐藏
        out.append({"name": name, "cards": cards_})
    return out


def _cond_ok(cond: Any, values: dict[str, str]) -> bool:
    """条件求值：{key, equals}（缺省 / 空 = 无条件下显示）。"""
    if not cond:
        return True
    key = cond.get("key")
    if not key:
        return True
    want = cond.get("equals")
    if want is None:
        return True
    return str(values.get(key, "")) == str(want)


def _restart_pending(data_dir: Path) -> bool:
    """是否有待重启标记（serve/restart 写、启动时清）。"""
    return (data_dir / "state" / "restart_pending.json").is_file()


def get_settings() -> Any:
    """settings.get_settings 的本模块别名（多处用）。"""
    from ...infra.settings import get_settings as _gs

    return _gs()


# ---------------------------------------------------------------- 保存


@router.post("/config/save", response_model=None)
async def config_save(request: Request) -> RedirectResponse:
    """白名单保存：只写 `config.items` 登记过的键（S8 防污染纪律 2）。

    表单键形如 `cfg:<完整配置键>`（如 cfg:chat.temperature）；未登记键直接丢弃并记审计。
    任一保存项 `apply=restart` → 写待重启标记（T3 消费）。
    """
    settings = get_settings()
    items = {i.key: i for i in _load_all_items()}
    form = dict(await request.form())

    # 白名单解析：表单键 = cfg:<完整配置键>（key 全局唯一）；未登记键丢弃 + 审计
    per_file: dict[str, list[tuple[Any, Any]]] = {}
    errors: list[str] = []
    need_restart = False
    for form_key, raw in form.items():
        if not form_key.startswith("cfg:"):
            continue
        full_key = form_key.removeprefix("cfg:")
        item = items.get(full_key)
        if item is None:
            from ...core.audit import audit_event

            audit_event("config.save.rejected", 0.0, detail=f"未登记键 {full_key}")
            logger.warning(f"设置页丢弃未登记键 {full_key}")
            continue
        value, err = _coerce_meta(item, str(raw))
        if err:
            errors.append(f"{item.key}: {err}")
            continue
        per_file.setdefault(item.file, []).append((item, value))
        if item.apply == "restart":
            need_restart = True
    if errors:
        # 任一校验失败：整体不写，带错误返回（引用完整性优先）
        from urllib.parse import quote

        return RedirectResponse(
            f"/config?error={quote('; '.join(errors))}",
            status_code=303,
        )

    for file, pairs in per_file.items():
        doc, target = _effective_doc(file)
        _backup_config(file, target)
        for item, value in pairs:
            _toml_set(doc, item.section, _name_of(item), value)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(tomlkit.dumps(doc), encoding="utf-8")
        logger.info(f"设置页写回 {target}（{len(pairs)} 键）")

    if need_restart:
        _mark_restart_pending(settings.data_dir)
    redirect_url = "/config?saved=1" + ("&restart=1" if need_restart else "")
    return RedirectResponse(redirect_url, status_code=303)


def _name_of(item: Any) -> str:
    """从完整键取 TOML 里的键名（去掉文件名前缀）。"""
    return item.key.removeprefix(item.file.removesuffix(".toml") + ".")


def _load_all_items() -> list[ConfigItem]:
    from ...config_registry import load_all

    return load_all()


def _coerce_meta(item: Any, raw: str) -> tuple[Any, str | None]:
    """按元数据类型转换 + 校验（nullable / choices / min / max / required）。"""
    value: Any = raw
    if item.type == "bool":
        value = raw.strip().lower() in ("1", "true", "yes", "on")
    elif item.type in ("int", "float"):
        text = raw.strip()
        if text == "":
            if item.required and not item.nullable:
                return (None, "必填")
            return (None, None)
        try:
            value = int(text) if item.type == "int" else float(text)
        except ValueError:
            return (None, f"需要 {item.type}")
        if item.min is not None and value < item.min:
            return (None, f"不小于 {item.min}")
        if item.max is not None and value > item.max:
            return (None, f"不大于 {item.max}")
    elif item.choices:
        value = raw.strip()
        if value and value not in item.choices:
            return (None, f"只能是 {'/'.join(item.choices)}")
    else:
        value = raw
        if value == "" and item.nullable:
            return (None, None)
    if item.required and (value is None or value == ""):
        return (None, "必填")
    return (value, None)


def _backup_config(file: str, source: Path) -> None:
    """备份当前配置到 data/backup/config/（写回前）。"""
    import datetime
    import shutil

    if not source.is_file():
        return
    settings = get_settings()
    backup_dir = settings.data_dir / "backup" / "config"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    shutil.copy2(source, backup_dir / f"{file.removesuffix('.toml')}-{ts}.toml")


def _mark_restart_pending(data_dir: Path) -> None:
    """写待重启标记（T3 消费；进程正常启动时清除）。"""
    import json

    path = data_dir / "state" / "restart_pending.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    import datetime

    payload = {"marked_at": datetime.datetime.now().isoformat(timespec="seconds")}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@router.post("/config/profile", response_model=None)
async def config_profile(cfid: str = "") -> RedirectResponse:
    """切换配置档（S4 同机制：write_active；随档文件在下次读取时生效）。"""
    from ...infra import profile

    if cfid and profile.valid_cfid(cfid):
        profile.write_active(cfid)
        logger.info(f"设置页切换配置档 → {cfid}")
    return RedirectResponse("/config?saved=1", status_code=303)


def _ui_prefs_card(prefs: Any) -> dict[str, Any]:
    """「界面」分类的偏好卡片（show_raw_keys；非配置项，写 ui.json）。"""
    from ...i18n import t

    return {
        "key": "ui.show_raw_keys",
        "file": "（界面偏好 ui.json）",
        "name": "ui.show_raw_keys",
        "section": None,
        "category": "ui",
        "module": "webui",
        "module_enabled": True,
        "label": t("settings.raw_keys_label"),
        "desc": t("settings.raw_keys_desc"),
        "value": "true" if prefs.show_raw_keys else "false",
        "control": "switch",
        "choices": [],
        "min": None,
        "max": None,
        "required": False,
        "nullable": False,
        "advanced": False,
        "experimental": False,
        "apply": "hot",  # 前端偏好立即生效，不需重启
        "condition": None,
        "section_condition": None,
        "ui_pref": True,  # 模板据此走 /ui/prefs 而不是 /config/save
    }


def _values_json(cards: list[dict[str, Any]]) -> str:
    """当前分类全部键的当前值（供前端 condition 显隐判定）。"""
    import json

    return json.dumps({c["key"]: c["value"] for c in cards}, ensure_ascii=False)
