"""技能（Skill）管理器：发现 / 菜单 / 激活 / 注册。

skill 是目录化能力包（SKILL.md + 可选 tools.py），遵循三层渐进式披露：
- 菜单（L1）：启动时只读各 skill 的 frontmatter（name/description），
  注入 system prompt 供模型判断何时激活（省 token）。
- 激活（L2）：模型调用 `activate_skill(name)` → 读取该 SKILL.md 全文、
  加载其 tools.py 的工具注册进 registry、返回正文给模型。
- 详情（L3）：references/ 等按需读取（预留，AstrBook skill 时再实现）。

激活是幂等的：已激活的 skill 重复激活只返回正文，不重复注册工具。
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil as _shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from aris.service.behavior.skills import create as bus_behavior_skills_create
from aris.service.behavior.skills import delete as bus_behavior_skills_delete
from aris.service.behavior.skills import detail as bus_behavior_skills_detail
from aris.service.behavior.skills import import_zip as bus_behavior_skills_import_zip
from aris.service.behavior.skills import list as bus_behavior_skills_list
from aris.service.behavior.skills import save as bus_behavior_skills_save

from ..registry import ToolRegistry
from .frontmatter import SkillMeta, read_skill_meta
from .import_zip import import_skill_zip

# 内置技能（包内，只读）与用户技能（<data>/skills/，可导入 / 自建 / 删除）
SKILLS_DIR = Path(__file__).resolve().parent


def user_skills_dir() -> Path:
    """用户技能根目录（随数据目录走，不写进包内）。"""
    from ...infra import paths

    return paths.skills_dir()


# 菜单中单条 description 的最大长度（字符，超过截断）。Anthropic 官方 skill
# 的 description 可达 400+ 字符（含触发关键词），截断过短会让模型漏判激活时机，
# 故放宽到 500（note 等中文描述则远短于此）。
_DESC_MAX = 500


@dataclass
class Skill:
    """一个已发现的 skill：目录、元数据、路径。"""

    name: str
    meta: SkillMeta
    path: Path


class SkillManager:
    """扫描 skills/ 目录，提供技能菜单与按需激活。

    在 session 构造时实例化（装配动作），并把 `activate_skill` 注册进
    registry 供模型调用；菜单文本经 `core.call("skills.menu")` 获取。
    """

    def __init__(self, registry: ToolRegistry, skills_dir: Path | None = None) -> None:
        self.registry = registry
        self.skills_dir = skills_dir or SKILLS_DIR
        self._skills: dict[str, Skill] = {}
        self._activated: set[str] = set()
        self._discover()
        registry.register(
            "activate_skill",
            description=(
                "激活一个可用技能（skill），读取其使用手册并把相关工具装载给当前会话。"
                "参数 name 必须是系统提示中列出的技能名。"
                "当需要用到某个技能描述的能力时调用它。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "要激活的技能名（见系统的可用技能列表）",
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
            fn=self.activate,
        )

    def _discover(self) -> None:
        """扫描内置与用户技能目录（内置先、用户后，同名内置优先）。"""
        self._skills.clear()
        for root in (self.skills_dir, user_skills_dir()):
            if not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                skill_md = child / "SKILL.md"
                if not child.is_dir() or not skill_md.exists():
                    continue
                try:
                    text = skill_md.read_text(encoding="utf-8")
                except OSError as e:
                    logger.warning(f"skill {child.name} 的 SKILL.md 读取失败: {e}")
                    continue
                meta = read_skill_meta(text)
                if not meta.name:
                    logger.warning(f"skill {child.name} 缺少 name，忽略")
                    continue
                self._skills.setdefault(meta.name, Skill(name=meta.name, meta=meta, path=child))

    def menu(self) -> str:
        """技能菜单文本：每次重建以反映导入 / 删除（下一轮请求前生效，不要求重启）。"""
        self._discover()
        if not self._skills:
            return ""
        lines = ["可用技能（skill）列表："]
        for name, skill in self._skills.items():
            desc = skill.meta.description.strip()
            if len(desc) > _DESC_MAX:
                desc = desc[:_DESC_MAX] + "…"
            lines.append(f"- {name}：{desc}")
        lines.append("需要用某技能时调用 activate_skill 激活。")
        return "\n".join(lines)

    def _load_tools(self, skill: Skill) -> None:
        """加载 skill 的 tools.py（若有），把工具注册进 registry。"""
        tools_py = skill.path / "tools.py"
        if not tools_py.exists():
            return
        spec = importlib.util.spec_from_file_location(
            f"aris.behavior.skills.{skill.name}.tools", tools_py
        )
        if spec is None or spec.loader is None:
            logger.warning(f"skill {skill.name} 的 tools.py 无法加载")
            return
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if callable(register):
                register(self.registry)
            else:
                logger.warning(f"skill {skill.name} 的 tools.py 缺少 register(registry) 函数")
        except Exception as e:  # noqa: BLE001 —— skill 工具加载失败不影响主流程
            logger.warning(f"skill {skill.name} 的工具加载失败: {e}")

    def activate(self, name: str) -> str:
        """激活 skill：读取 SKILL.md 全文并装载工具，返回正文 JSON。

        幂等：重复激活仅返回正文。skill 不存在时返回可读错误
        （宽容降级，模型可自行判断）。
        """
        skill = self._skills.get(name)
        if skill is None:
            known = ", ".join(self._skills) if self._skills else "（无）"
            return json.dumps(
                {
                    "type": "skill_activate_error",
                    "name": name,
                    "error": f"技能 {name} 不存在，可用技能：{known}。需先列出或检查名字。",
                },
                ensure_ascii=False,
            )
        if name not in self._activated:
            self._load_tools(skill)
            self._activated.add(name)
        try:
            content = (skill.path / "SKILL.md").read_text(encoding="utf-8")
        except OSError as e:
            return json.dumps(
                {"type": "skill_activate_error", "name": name, "error": f"读取失败：{e}"},
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "type": "skill_activated",
                "name": name,
                "description": skill.meta.description,
                "manual": content,
                "note": "该技能的工具已装载，现在可直接使用。",
            },
            ensure_ascii=False,
        )


# ---------- 技能文件 CRUD 总线服务（供 WebUI 常驻服务经 core.call 调用）----------
#
# 与 SkillManager 的运行时能力（菜单/激活）互补：这里只做 SKILL.md 目录的
# 增删改查文件操作，操作目标固定在包内 SKILLS_DIR。名称白名单 + resolve()
# 目录包含双保险，杜绝路径穿越（此前的 webui 实现即存在该漏洞）。
#
# 返回约定：skills_detail 缺失返回 None；skills_create 返回 (ok, error) 元组，
# 失败原因给前端展示用。

_NAME_RE = re.compile(r"[a-z0-9-]+")


def _validate_skill_name(name: str) -> bool:
    """技能名合法性：小写字母/数字/连字符（fullmatch 防尾部换行绕过）。"""
    return bool(_NAME_RE.fullmatch(name))


def _safe_skill_dir(name: str, *, root: Path | None = None) -> Path | None:
    """校验通过返回技能目录；非法或解析后越出根目录返回 None。"""
    if not _validate_skill_name(name):
        return None
    base = (root or user_skills_dir()).resolve()
    skill_dir = (base / name).resolve()
    if not skill_dir.is_relative_to(base):
        return None
    return skill_dir


def skills_list() -> list[dict]:
    """扫描技能目录，返回 name + description（frontmatter 解析）。"""
    result: list[dict] = []
    seen: set[str] = set()
    for root in (SKILLS_DIR, user_skills_dir()):
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            if not d.is_dir() or d.name in seen:
                continue
            skill_md = d / "SKILL.md"
            if not skill_md.exists():
                continue
            seen.add(d.name)
            try:
                desc = read_skill_meta(skill_md.read_text(encoding="utf-8")).description
            except OSError as exc:
                logger.warning(f"skill {d.name} 的 SKILL.md 读取失败: {exc}")
                desc = ""
            if not desc:
                for line in skill_md.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        desc = line[:100]
                        break
            result.append({"name": d.name, "description": desc})
    return result


def _find_skill_dir(name: str) -> Path | None:
    """先用户目录、再内置目录定位技能（同名内置优先，与菜单一致）。"""
    for root in (SKILLS_DIR, user_skills_dir()):
        candidate = _safe_skill_dir(name, root=root)
        if candidate is not None and candidate.is_dir() and (candidate / "SKILL.md").is_file():
            return candidate
    return None


def skills_detail(name: str) -> dict | None:
    """读取单个技能详情（SKILL.md 全文 + 是否有 tools.py）。"""
    skill_dir = _find_skill_dir(name)
    if skill_dir is None:
        return None
    skill_md = skill_dir / "SKILL.md"
    try:
        content = skill_md.read_text(encoding="utf-8") if skill_md.exists() else ""
    except OSError as e:
        logger.warning(f"skill {name} 的 SKILL.md 读取失败: {e}")
        content = ""
    return {
        "name": skill_dir.name,
        "content": content,
        "has_tools": (skill_dir / "tools.py").exists(),
    }


def skills_create(name: str, description: str) -> tuple[bool, str]:
    """创建技能目录 + 初始化 SKILL.md。成功返回 (True, "")，失败给出原因。"""
    if not _validate_skill_name(name):
        return False, "名称格式错误（仅允许小写字母/数字/连字符）"
    if _find_skill_dir(name) is not None:
        return False, f"技能 {name} 已存在"
    skill_dir = user_skills_dir() / name
    skill_dir.mkdir(parents=True)
    content = f"# {name}\n\n{description}\n" if description else f"# {name}\n"
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    return True, ""


def skills_save(name: str, content: str) -> bool:
    """保存用户技能编辑（覆盖 SKILL.md 全文；内置只读）。"""
    skill_dir = _safe_skill_dir(name)
    if skill_dir is None or not skill_dir.is_dir():
        return False
    try:
        (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    except OSError as e:
        logger.warning(f"skill {name} 保存失败: {e}")
        return False
    return True


def skills_delete(name: str) -> bool:
    """删除用户技能（内置技能只读；防御：拒绝删除 skills 根目录自身）。"""
    skill_dir = _safe_skill_dir(name)
    skills_root = user_skills_dir().resolve()
    if skill_dir is None or skill_dir == skills_root or not skill_dir.is_dir():
        return False
    _shutil.rmtree(skill_dir)
    return True


def skills_import_zip(path: str) -> str:
    """导入用户技能 zip（经契约暴露；同名冲突与校验失败抛 SkillImportError）。"""
    return import_skill_zip(path, user_skills_dir(), builtin_dir=SKILLS_DIR)


def register_skills_services() -> None:
    """注册技能 CRUD 总线服务（由 `behavior.register()` 调用，import 不注册）。"""

    bus_behavior_skills_list.bind(skills_list)
    bus_behavior_skills_detail.bind(skills_detail)
    bus_behavior_skills_create.bind(skills_create)
    bus_behavior_skills_save.bind(skills_save)
    bus_behavior_skills_delete.bind(skills_delete)
    bus_behavior_skills_import_zip.bind(skills_import_zip)
