"""serve 模块 —— 启动编排（`aris serve`，见 docs/forAiDoc/SERVE.md）。

定位：**组装根 + 启动编排**，相当于一次 init——按序把各模块拉起来，前台打印启动
清单与日志，`Ctrl-C` 收尾。它只调用各模块自己的启动动作（经 CMCB），**不对外提供
任何查询服务**；**非守护**（不做 daemonize / systemd）；**不含 TUI**（`aris tui`
是纯前端，与 serve 互不干涉）。

用法::

    aris serve                    # 全启：PG + 迁移 + embedding + 知识库 + WebUI
    aris serve --only knowledge   # 只启知识库（自动补齐 store.db）
    aris serve --skip webui       # 不启 WebUI
    aris serve --dry-run          # 只跑探针、打印清单，不启动任何东西

失败分级（对齐 AGENTS.md §6「依赖与错误处理」）：只有 ``store.db`` 是 required，其余 optional；
降级/跳过/失败**一律记日志并给出可执行提示**，绝不静默降级。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

from loguru import logger

from .. import __version__
from ..behavior.runtime import get_runtime
from ..core.bus import reset, services, set_assembled
from ..core.registration import register_core_services
from ..infra.modules import ModulesState, load_modules, resolve_modules
from ..infra.settings import get_settings
from .conf import ServeConfig, get_serve_config
from .steps import ServeStep, build_steps

_STATUS_SYMBOL = {"ok": "✓", "degraded": "!", "failed": "✗", "skipped": "–", "pending": "·"}
_LABEL_WIDTH = 12


@dataclass
class StepOutcome:
    """一步的执行结果。"""

    step: ServeStep
    status: str  # ok / failed / skipped / pending（待用）
    detail: str = ""

    @property
    def line(self) -> str:
        """清单里的一行（符号 + 步骤名 + 说明）。"""
        symbol = _STATUS_SYMBOL.get(self.status, "?")
        return f"{symbol} {self.step.label:<{_LABEL_WIDTH}} {self.detail}"


def assemble() -> None:
    """集中 import 各服务所有者模块 + 装配进程级运行时（唯一的组装根）。

    这里的 import 是**装配动作**（触发自注册），不是跨模块业务调用——对齐
    AGENTS.md §6 CMCB 的边界（CLI 组装根可直接引用）。

    v1.0 M1：`tools.execute` / `loop.run` / `skills.menu` / 引擎的 `llm.deltas`
    都是**单槽**总线服务，原来由每个 `ChatSession` 构造时自建并 provide，
    多开一段对话就互相顶掉；现在建一次进程级 `BehaviorRuntime`——单例归
    `behavior/runtime.py`（v0.4.4 W4），serve 只转调、不持有。
    LLM 配置不可用时**只记警告不抛**——`aris doctor` / WebUI 仍要能起来；
    真要用 LLM 的入口（chat / serve 的 behavior 步骤）会拿到明确报错。
    """
    import importlib

    import aris.service

    from ..infra import paths

    # 一次完整装配：清空上一轮绑定、订阅与装配集合，避免重复装配累积
    reset()

    # 首次运行播种 data/config/：必须早于各模块 import（模块级 load_config 在 import 时读配置）
    seeded = paths.seed_config()
    if seeded:
        logger.info(f"已播种默认配置：{', '.join(seeded)}")

    # W3 模块开关：先读配置再 import（注册即 import，关了就不能碰）
    state = resolve_modules(load_modules())
    # MMCB：先把「本次实际装配」注入总线，再 import——保证 --skip / --only
    # 与 behavior 装配失败都能被 ServiceMissing 正确表达（docs/forAiDoc/MMCB.md）
    assembled = frozenset(name for name, enabled in state.enabled.items() if enabled)
    set_assembled(assembled)

    # 核心基础设施始终装配（LLM 配置 / 总线审计是全局能力，不在模块开关内）
    import aris.chat

    aris.chat.register()  # chat 非可关模块，assemble 显式注册（chat.submit / chat.drain）
    import aris.core.llm
    from aris.core.llm import fetch as _fetch  # noqa: F401  —— llm.fetch.* / llm.missing.*
    from aris.core.llm import manage as _manage  # noqa: F401  —— llm.providers.*

    register_core_services()

    for module_name, import_path in state.import_paths():
        module = importlib.import_module(import_path)
        # 可关模块的 provide() / 迁移登记收在模块级 register()（AGENTS §6）
        register = getattr(module, "register", None)
        if callable(register):
            register()
        logger.debug(f"模块已装配：{module_name}（{import_path}）")

    # 重启编排（S8 T3）：webui 经 call("system.restart") 触发，不 import serve。
    # 必须先于 behavior 运行时注册：下面装配失败会提前返回，而那种降级下 WebUI
    # 仍要能起来——重启入口不能跟着一起缺。
    from ..service.system import restart as system_restart_contract
    from .restart import request_restart

    system_restart_contract.bind(request_restart)

    if state.enabled.get("behavior"):
        try:
            runtime = get_runtime()
        except Exception as exc:  # noqa: BLE001 —— 组装期降级：只有 LLM 相关入口不可用
            logger.warning(f"behavior 运行时未装配（LLM 配置不可用？）：{exc}")
            return
        logger.debug(f"behavior 运行时已装配（{runtime.tool_count()} 个工具）")


def select_steps(
    steps: list[ServeStep],
    only: list[str] | None = None,
    skip: list[str] | None = None,
) -> list[ServeStep]:
    """按 ``--only`` / ``--skip`` 选步骤，并补齐依赖。

    规则：``--only`` 会自动带上被依赖的步骤（``--only knowledge`` 自动补 ``store.db``）；
    ``--skip`` 是**硬性排除**——被跳过的步骤不会因为别人依赖它而被加回来，依赖它的
    步骤在 :func:`run_plan` 里标记 skipped。写了不存在的步骤名直接报错，不猜。
    """
    by_name = {step.name: step for step in steps}
    for raw in list(only or []) + list(skip or []):
        if raw not in by_name:
            raise ValueError(f"未知步骤 {raw!r}；可选：{', '.join(by_name)}")
    excluded = set(skip or [])
    selected = (set(only) if only else set(by_name)) - excluded
    # 依赖闭包：被选中的步骤所需的步骤一并带上（--skip 掉的不补回）
    changed = True
    while changed:
        changed = False
        for name in list(selected):
            for dep in by_name[name].needs:
                if dep not in selected and dep not in excluded:
                    selected.add(dep)
                    changed = True
    return [step for step in steps if step.name in selected]


def _honor_explicit_only(plan: list[ServeStep], only: list[str] | None) -> list[ServeStep]:
    """显式 --only 点名的待用步骤按用户意图直接启动（不改变 --only 既有语义）。"""
    if not only:
        return plan
    named = set(only)
    return [replace(step, deferred_reason="") if step.name in named else step for step in plan]


def run_plan(
    steps: list[ServeStep],
    *,
    dry_run: bool = False,
    force_skip: dict[str, str] | None = None,
) -> tuple[list[StepOutcome], list[ServeStep]]:
    """按序执行非阻塞步骤，返回 `(结果, 待执行的常驻步骤)`。

    三档（SERVE.md §5）：`fatal` 立即中止；`required` 记 failed 后继续、结束时退出 1；
    `optional` 只影响自己。`needs` 只负责顺序与 `--only` 闭包，**不再**「依赖失败就跳过
    依赖方」——每个模块自己降级、残缺运行。
    `dry_run=True` 只跑探针。`force_skip`：模块开关关闭的步骤 → 跳过原因。
    """
    outcomes: list[StepOutcome] = []
    deferred: list[ServeStep] = []
    forced = force_skip or {}
    for step in steps:
        if step.name in forced:
            reason = forced[step.name]
            logger.warning(f"跳过 {step.label}：{reason}")
            outcomes.append(StepOutcome(step, "skipped", reason))
            continue
        if step.deferred_reason:
            detail = f"待用：{step.deferred_reason}"
            logger.info(f"{step.label} {detail}")
            outcomes.append(StepOutcome(step, "pending", detail))
            continue
        if not dry_run and step.blocks:
            deferred.append(step)
            outcomes.append(StepOutcome(step, "ok", "待启动（清单打印后拉起）"))
            continue
        action = step.probe if dry_run else (step.start or step.probe)
        try:
            detail = action() or ""
        except Exception as exc:  # noqa: BLE001
            logger.error(f"{step.label} 启动失败：{exc}")
            outcomes.append(StepOutcome(step, "failed", str(exc)))
            if step.level == "fatal":
                logger.error("fatal 步骤失败，立即中止后续步骤")
                break
        else:
            outcomes.append(StepOutcome(step, "ok", str(detail)))
    return outcomes, deferred


def _teardown_steps(steps: list[ServeStep], config: ServeConfig) -> int:
    """收尾：按装配顺序倒序调 stop（幂等；单个失败只 warning）。

    固定语义（SERVE.md §5）：`platforms.stop` → `chat.drain` → WebUI 自停 →
    `store.stop`；S1 时 platforms / chat.drain 可能还没装配，按「存在才调」处理。
    返回退出码：收尾期间的二次 Ctrl-C → 130。
    """
    exit_code = 0
    for step in reversed(steps):
        if step.stop is None:
            continue
        try:
            step.stop()
        except KeyboardInterrupt:
            logger.warning("再次收到中断：强制退出，数据库可能仍在运行（用 `aris db stop` 停）")
            return 130
        except Exception as exc:  # noqa: BLE001 —— 单个 stop 失败不连坐
            logger.warning(f"收尾 {step.label} 失败：{exc}")
    # 未装配（模块关闭）时契约未绑定，跳过即可；已绑定则调用并记录失败
    from ..service.chat import drain as chat_drain_contract
    from ..service.platforms import stop as platforms_stop_contract

    for contract in (platforms_stop_contract, chat_drain_contract):
        if not contract.bound:
            continue
        try:
            contract()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"收尾 {contract.path} 失败：{exc}")
    if not config.stop_db_on_exit:
        logger.info("按配置保留数据库运行（stop_db_on_exit = false）")
    return exit_code


def _log_outcome(outcome: StepOutcome) -> None:
    """打印一行启动清单（失败/跳过必定有日志，见 SERVE.md 第 5 节）。"""
    if outcome.status == "ok":
        logger.success(outcome.line)
    elif outcome.status == "pending":
        logger.info(outcome.line)
    else:
        logger.warning(outcome.line)


def _module_state() -> ModulesState:
    """读模块开关并记日志（依赖被关的模块用 error，用户主动关的用 info）。"""
    state = resolve_modules(load_modules())
    for name, reason in state.reasons.items():
        if "依赖的模块已关闭" in reason:
            logger.error(f"模块 {name} 不装配：{reason}")
        else:
            logger.info(f"模块 {name} 已关闭：{reason}")
    return state


def probe_all(only: list[str] | None = None, skip: list[str] | None = None) -> list[StepOutcome]:
    """只跑探针并返回清单（供 `aris doctor` 复用；不启动任何东西）。

    与 `aris serve --dry-run` 走同一条路径，保证「体检结论」与「启动结论」一致。
    """
    config = get_serve_config()
    assemble()
    state = _module_state()
    skipped = list(config.skip) + list(skip or [])
    if not config.web_enabled and not (only and "webui" in only):
        skipped.append("webui")
    plan = select_steps(build_steps(config), only, skipped)
    plan = _honor_explicit_only(plan, only)
    outcomes, _ = run_plan(plan, dry_run=True, force_skip=state.enabled_steps())
    return outcomes


def serve(
    *,
    only: list[str] | None = None,
    skip: list[str] | None = None,
    dry_run: bool = False,
) -> int:
    """`aris serve` 的入口：组装 → 选步骤 → 执行 → 打清单 → 拉起阻塞步骤 → 收尾。

    退出码：``0`` 正常（含 Ctrl-C 正常收尾）、``1`` 有 required 步骤失败或阻塞步骤
    起不来、``130`` 收尾时再次 Ctrl-C 强制退出（数据库可能仍在运行）。CLI 参数写错
    由调用方返回 ``2``。详见 docs/forAiDoc/SERVE.md「退出语义」。
    """
    config = get_serve_config()
    settings = get_settings()

    skipped = list(config.skip) + list(skip or [])
    if not config.web_enabled and not (only and "webui" in only):
        skipped.append("webui")  # 配置里关了 WebUI；显式 --only webui 时以用户为准

    # 单实例锁（S8 T5）：第二进程退出 1；execv 时 fd 不设 CLOEXEC，锁原地延续
    from ..infra import instance_lock

    if instance_lock.acquire() is None:
        logger.error(f"另一 Aris 实例正在运行（{instance_lock.lock_path()} 被占用）；退出")
        return 1

    # 新进程起来 = 上次的重启已完成；清「待重启」标记（S8 T3）
    restart_flag = settings.data_dir / "state" / "restart_pending.json"
    if restart_flag.is_file():
        restart_flag.unlink()
        logger.info("已清除待重启标记（重启完成）")

    assemble()
    state = _module_state()
    plan = select_steps(build_steps(config), only, skipped)
    plan = _honor_explicit_only(plan, only)

    # S10.6 lazy：仅当 serve 把 store.db 标为待用时启用 PG 启动闸门
    from ..store.startup import gate
    from .conf import StartupMode

    db_step = next((s for s in plan if s.name == "store.db"), None)
    if (
        config.startup_mode == StartupMode.LAZY
        and not dry_run
        and db_step is not None
        and bool(db_step.deferred_reason)
        and "store.db" not in state.enabled_steps()
    ):
        gate.enable_lazy()
    else:
        gate.disable()

    # 登记当前计划：重启编排收尾复用同一份步骤表（S8 T3）
    from .restart import set_active_steps

    set_active_steps(plan, config)

    logger.info(
        f"aris serve v{__version__}  data={settings.data_dir}  pid={os.getpid()}"
        + ("  [dry-run]" if dry_run else "")
    )
    outcomes, deferred = run_plan(plan, dry_run=dry_run, force_skip=state.enabled_steps())
    for outcome in outcomes:
        _log_outcome(outcome)

    failed_fatal = [o for o in outcomes if o.status == "failed" and o.step.level == "fatal"]
    failed_required = [o for o in outcomes if o.status == "failed" and o.step.level == "required"]
    if dry_run:
        passed = sum(outcome.status == "ok" for outcome in outcomes)
        pending = sum(outcome.status == "pending" for outcome in outcomes)
        failed = sum(outcome.status == "failed" for outcome in outcomes)
        logger.info(
            f"dry-run 结束：探针通过 {passed} 项、待用 {pending} 项、失败 {failed} 项；"
            "未启动任何东西"
        )
        return 1 if (failed_fatal or failed_required) else 0

    bound = sum(1 for info in services() if info.bound)
    logger.info(f"总线服务已绑定 {bound} 个 · Ctrl-C 停止")
    exit_code = 1 if (failed_fatal or failed_required) else 0
    if failed_fatal:
        # fatal 已经中止了后续步骤，不必再拉起常驻步骤
        _teardown_steps(plan, config)
        return exit_code
    if not deferred:
        # 没有常驻步骤（webui 未启用 / 被 --skip）时不该「起了又立刻停」——那等于白折腾
        # 一遍，也让 `aris serve --only store.db` 这种用法彻底没用
        logger.warning(
            "没有常驻步骤（webui 未启用或被跳过）：不执行收尾，数据库保持运行"
            "（需要停止用 `aris db stop`）"
        )
        return exit_code
    try:
        for step in deferred:
            logger.info(f"拉起 {step.label}（阻塞，Ctrl-C 停止）...")
            if step.start is not None:
                step.start()
    except KeyboardInterrupt:
        logger.info("收到中断，正在收尾（再按一次 Ctrl-C 可强制退出）...")
    except Exception as exc:  # 阻塞步骤启动失败（如端口被占）不拖垮收尾  # noqa: BLE001
        logger.error(f"{deferred[0].label if deferred else 'serve'} 启动失败：{exc}")
        exit_code = 1
    finally:
        teardown_code = _teardown_steps(plan, config)
        if teardown_code:
            exit_code = teardown_code
    return exit_code


__all__ = [
    "StepOutcome",
    "assemble",
    "probe_all",
    "run_plan",
    "select_steps",
    "serve",
]
