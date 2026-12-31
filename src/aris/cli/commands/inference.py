""" "inference 命令域：本地推理运行时与模型管理。"""

from __future__ import annotations

import argparse
from typing import Protocol

from aris.i18n import t


class _JsonModule(Protocol):
    """CLI 只用到的 JSON 序列化接口。"""

    def dumps(self, obj: object, *, ensure_ascii: bool = ..., indent: int | None = ...) -> str: ...


def _cmd_inference(args: argparse.Namespace) -> int:
    """inference 命令：status / hardware / runtime list|install|remove。

    `status` 与 `hardware` 只读；`runtime install` 会真的装 venv（需联网）。
    """
    import json

    action = args.inference_command
    if action == "status":
        return _inference_status(args, json_module=json)
    if action == "hardware":
        return _inference_hardware(args, json_module=json)
    if action == "backends":
        return _inference_backends(args, json_module=json)
    if action == "runtime":
        return _inference_runtime(args)
    if action == "models":
        return _inference_models(args)
    if action == "load":
        return _inference_load(args)
    if action == "unload":
        return _inference_unload(args)
    if action == "ps":
        return _inference_ps(args, json_module=json)
    print(t("common.unknown_subcommand", command="inference", value=action))
    return 2


def _inference_status(args: argparse.Namespace, *, json_module: _JsonModule) -> int:
    """`aris inference status`：模块事实（只读）。"""
    from aris.infra.modules import module_enabled

    if not module_enabled("inference"):
        print(t("cli.inference.disabled"))
        return 1

    from aris.inference.service import status

    info = status()
    if getattr(args, "json", False):
        print(json_module.dumps(info, ensure_ascii=False, indent=2))
        return 0

    runtime = info["runtime"]
    models = info["models"]
    cpu = info["cpu"]
    cfg = info["config"]
    print(t("cli.inference.header"))
    print(t("cli.inference.module_row", state=t("cli.inference.module_on")))
    if runtime["exists"]:
        print(t("cli.inference.runtime_row", path=runtime["path"], count=runtime["entries"]))
    else:
        print(t("cli.inference.runtime_missing", path=runtime["path"]))
    print(t("cli.inference.models_row", path=models["path"], count=models["entries"]))
    print(t("cli.inference.cpu_row", cores=cpu["cores"], threads=cpu["threads"]))
    offline = t("cli.inference.offline_on" if cfg["offline"] else "cli.inference.offline_off")
    print(t("cli.inference.source_row", source=cfg["download_source"], offline=offline))
    default = cfg["default_embedding_model"] or t("cli.inference.not_set")
    print(t("cli.inference.default_embedding_row", model=default))
    runtimes = info.get("runtimes") or []
    if runtimes:
        print(t("cli.inference.runtime_list_header", count=len(runtimes)))
        for item in runtimes:
            mark = t("cli.inference.runtime_current") if item["current"] else ""
            print(
                t(
                    "cli.inference.runtime_list_row",
                    backend=item["backend"],
                    variant=item["variant"],
                    version=item["version"],
                    mark=mark,
                )
            )
    return 0


def _inference_hardware(args: argparse.Namespace, *, json_module: _JsonModule) -> int:
    """`aris inference hardware`：GPU / 磁盘 / CPU 探测（只读，不落盘）。"""
    from aris.inference.service import hardware

    info = hardware()
    if getattr(args, "json", False):
        print(json_module.dumps(info, ensure_ascii=False, indent=2))
        return 0
    gpu = info["gpu"]
    if gpu["available"]:
        print(t("cli.inference.gpu_row", kind=gpu["kind"], name=gpu["name"]))
        if gpu["total_mb"]:
            print(t("cli.inference.gpu_vram", total=gpu["total_mb"], free=gpu["free_mb"]))
    else:
        print(t("cli.inference.gpu_none", detail=gpu["detail"]))
    print(
        t(
            "cli.inference.disk_row",
            free=info["disk_free_mb"],
            path=info.get("runtime_root", ""),
        )
    )
    cpu = info["cpu"]
    print(t("cli.inference.cpu_row", cores=cpu["cores"], threads=cpu["threads"]))
    return 0


def _inference_error(exc: BaseException) -> str:
    """把 inference 的异常翻成一句人话；没有错误码就原样给技术细节。"""
    from aris.i18n import error_text

    code = str(getattr(exc, "code", "") or "")
    message = str(exc)
    if not code:
        return message
    # 有码时：人话 + 技术细节（细节对排查不可少，放同一行）
    human = error_text(code, message)
    return human if human == message else f"{human}（{message}）"


def _inference_load(args: argparse.Namespace) -> int:
    """`aris inference load <model>`：加载到内存（预算不足报 device.oom 并列出可卸载项）。"""
    from aris.inference.scheduler import BudgetExceeded, ModelAlreadyLoaded
    from aris.inference.service import model_load

    try:
        info = model_load(
            args.model_id,
            artifact_id=args.artifact,
            mode="explicit" if args.keep else "on_demand",
            forced=args.force,
        )
    except ModelAlreadyLoaded as exc:
        print(t("cli.inference.already_loaded", model=exc.model.model_id if exc.model else ""))
        return 0
    except BudgetExceeded as exc:
        print(t("cli.inference.budget_exceeded", detail=exc))
        for item in exc.unloadable:
            print(t("cli.inference.unloadable_row", model=item["model"], mb=item["vram_mb"]))
        print(t("cli.inference.force_hint"))
        return 1
    except RuntimeError as exc:
        print(t("cli.inference.error", error=_inference_error(exc)))
        return 1
    print(t("cli.inference.loaded", model=info["model"], state=info["state"]))
    return 0


def _inference_unload(args: argparse.Namespace) -> int:
    """`aris inference unload <model>`：从内存卸载。"""
    from aris.inference.service import model_unload

    if not model_unload(args.model_id):
        print(t("cli.inference.not_loaded", model=args.model_id))
        return 1
    print(t("cli.inference.unloaded", model=args.model_id))
    return 0


def _inference_ps(args: argparse.Namespace, *, json_module: _JsonModule) -> int:
    """`aris inference ps`：在内存的模型与预算。"""
    from aris.inference.service import scheduler_snapshot

    info = scheduler_snapshot()
    if getattr(args, "json", False):
        print(json_module.dumps(info, ensure_ascii=False, indent=2))
        return 0
    budget = info["budget_mb"] or t("cli.inference.budget_unset")
    print(t("cli.inference.ps_header", used=info["used_mb"], budget=budget))
    if not info["models"]:
        print(t("cli.inference.ps_empty"))
        return 0
    for model in info["models"]:
        mark = t("cli.inference.ps_forced") if model["forced"] else ""
        print(
            t(
                "cli.inference.ps_row",
                model=model["model"],
                state=model["state"],
                mode=model["mode"],
                mb=model["vram_mb"],
                idle=model["idle_s"],
                mark=mark,
            )
        )
    return 0


def _inference_backends(args: argparse.Namespace, *, json_module: _JsonModule) -> int:
    """`aris inference backends`：列出后端 × 变体与各自的包 / 设备要求。

    这是「我该装哪个变体」的唯一查询入口（CLI ≥ WebUI）：
    ONNX 与 llama.cpp 的变体名不同，页面和外设都靠这份清单对齐。
    """
    from aris.inference.backends import BACKENDS
    from aris.inference.runtime.detect import detect_gpu, variant_available

    gpu = detect_gpu()
    rows: list[dict[str, object]] = []
    for name, spec in sorted(BACKENDS.items()):
        for variant, v_spec in spec.variants.items():
            ok, why = variant_available(variant, gpu)
            rows.append(
                {
                    "backend": name,
                    "variant": variant,
                    "default": variant == spec.default_variant,
                    "formats": list(spec.formats),
                    "capabilities": list(spec.capabilities),
                    "device": v_spec.device,
                    "packages": list(v_spec.packages),
                    "index_url": v_spec.index_url,
                    "estimated_mb": v_spec.estimated_mb,
                    "installable": ok,
                    "detail": why,
                }
            )
    if getattr(args, "json", False):
        print(json_module.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(t("cli.inference.backends_header", gpu=gpu.name or gpu.detail))
    for row in rows:
        mark = t("cli.inference.backends_default") if row["default"] else ""
        state = (
            t("cli.inference.backends_ok")
            if row["installable"]
            else t("cli.inference.backends_blocked")
        )
        print(
            t(
                "cli.inference.backends_row",
                backend=row["backend"],
                variant=row["variant"],
                device=row["device"],
                size=row["estimated_mb"],
                mark=mark,
                state=state,
            )
        )
        if not row["installable"]:
            print(t("cli.inference.backends_reason", detail=row["detail"]))
    return 0


def _inference_runtime(args: argparse.Namespace) -> int:
    """`aris inference runtime list|install|remove`：运行时供给。"""
    from aris.inference.service import runtime_install, runtime_list, runtime_remove

    action = getattr(args, "runtime_command", None) or "list"
    if action == "list":
        items = runtime_list()
        if not items:
            print(t("cli.inference.runtime_empty"))
            return 0
        print(t("cli.inference.runtime_list_header", count=len(items)))
        for item in items:
            mark = t("cli.inference.runtime_current") if item["current"] else ""
            broken = t("cli.inference.runtime_broken") if item["broken"] else ""
            print(
                t(
                    "cli.inference.runtime_list_row",
                    backend=item["backend"],
                    variant=item["variant"],
                    version=item["version"],
                    mark=mark + broken,
                )
            )
        return 0

    if action == "install":
        try:
            result = runtime_install(
                args.backend, variant=args.variant, version=args.version, force=args.force
            )
        except (ValueError, RuntimeError) as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        if result.get("created"):
            print(
                t("cli.inference.runtime_installed", path=result["path"], detail=result["detail"])
            )
        else:
            print(t("cli.inference.runtime_reused", path=result["path"], detail=result["detail"]))
        if result.get("previous"):
            print(t("cli.inference.runtime_previous", path=result["previous"]))
        return 0

    if action == "remove":
        try:
            removed = runtime_remove(args.backend, variant=args.variant)
        except (ValueError, RuntimeError) as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        if not removed:
            print(t("cli.inference.runtime_nothing_removed"))
            return 0
        for path in removed:
            print(t("cli.inference.runtime_removed", path=path))
        return 0

    print(t("common.unknown_subcommand", command="inference runtime", value=action))
    return 2


def _inference_models(args: argparse.Namespace) -> int:
    """`aris inference models list|recommended|remove`：本地模型目录。"""
    import json

    from aris.inference.catalog import models, recommended

    action = getattr(args, "models_command", None) or "list"

    if action == "recommended":
        items = list(recommended.RECOMMENDED)
        if not items:
            print(t("cli.inference.models_no_recommended"))
            return 0
        print(t("cli.inference.models_recommended_header", count=len(items)))
        for item in items:
            print(
                t(
                    "cli.inference.models_recommended_row",
                    name=item.display_name,
                    model_id=item.model_id,
                    license=item.license,
                    dimension=item.dimension,
                )
            )
            print(t("cli.inference.models_recommended_note", notes=item.notes))
        return 0

    if action == "list":
        entries = models.list_entries()
        if getattr(args, "json", False):
            print(json.dumps([e.as_dict() for e in entries], ensure_ascii=False, indent=2))
            return 0
        if not entries:
            print(t("cli.inference.models_empty", root=models.models_root()))
            return 0
        print(t("cli.inference.models_header", root=models.models_root(), count=len(entries)))
        from aris.inference.runtime.layout import current_version

        for entry in entries:
            artifact = entry.artifact()
            detail = (
                t(
                    "cli.inference.models_artifact",
                    fmt=artifact.format,
                    quant=artifact.quantization or "-",
                    size=f"{artifact.total_bytes / 1024 / 1024:.1f} MB",
                )
                if artifact is not None
                else t("cli.inference.models_no_artifact")
            )
            # 四层（S5 §4）：模型 → 量化版本 → 推理后端 → 运行时变体
            layers = []
            for backend in entry.backends_of(artifact) if artifact else ():
                variant = current_version(backend, "cpu")
                layers.append(f"{backend}/{variant or '-'}")
            if layers:
                detail += "  ·  " + ", ".join(layers)
            mark = (
                t("cli.inference.models_verified")
                if entry.verified
                else t("cli.inference.models_unverified")
            )
            print(
                t(
                    "cli.inference.models_list_row",
                    name=entry.display_name or entry.id,
                    kind=entry.kind,
                    mark=mark,
                    detail=detail,
                )
            )
        return 0

    if action == "add":
        from aris.inference.service import model_add_custom, model_add_recommended

        if not models.valid_model_id(args.model_id):
            print(t("cli.inference.models_bad_id", model=args.model_id))
            return 2
        try:
            if args.repo or args.file:
                # 自定义模型：元信息必须由调用方给全（embedding 的维度推不出来）
                meta: dict[str, object] = {}
                if args.dimension:
                    meta["dimension"] = args.dimension
                if args.pooling:
                    meta["pooling"] = args.pooling
                if args.max_length:
                    meta["max_length"] = args.max_length
                if args.query_prefix:
                    meta["query_prefix"] = args.query_prefix
                if args.document_prefix:
                    meta["document_prefix"] = args.document_prefix
                result = model_add_custom(
                    args.model_id,
                    kind=args.kind,
                    display_name=args.name or "",
                    source=args.repo or "",
                    filename=args.remote_file or "",
                    local_path=args.file or "",
                    quantization=args.quantization or "",
                    sha256=args.sha256 or "",
                    meta=meta,
                )
            else:
                result = model_add_recommended(args.model_id)
        except (ValueError, RuntimeError) as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        print(
            t(
                "cli.inference.models_added",
                model=result["model"],
                dimension=result["dimension"],
                pooling=result["pooling"],
                path=result["path"],
            )
        )
        return 0

    if action == "remove":
        try:
            removed = models.remove_entry(args.model_id, force=args.force)
        except models.CatalogError as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        if not removed:
            print(t("cli.inference.models_not_found", model=args.model_id))
            return 1
        print(t("cli.inference.models_removed", model=args.model_id))
        return 0

    print(t("common.unknown_subcommand", command="inference models", value=action))
    return 2
