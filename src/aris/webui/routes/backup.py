"""备份与恢复页（S3）。

契约见 `docs/process/v1.0.0-plan.md` §3.4「WebUI 全流程」：
列表（时间 / 大小 / 版本 / 是否 full / 备注）、新建（含 full 开关）、恢复（两次确认）、下载、删除。

路由只经总线（`backup.*`）；恢复要求应用已停——但应用在跑时本页只能提示，
真正的恢复走 CLI（见 §3.4「运行中拒绝恢复」）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from loguru import logger

from ...core import call
from ...core.bus import ServiceMissing
from ..templates import render

router = APIRouter()


@router.get("/backup", response_class=HTMLResponse)
async def backup_page(request: Request) -> HTMLResponse:
    """备份列表页（新建 / 恢复 / 下载 / 删除入口）。"""
    try:
        items = call("backup.list") or []
        directory = call("backup.dir") or ""
    except ServiceMissing as exc:
        logger.warning(str(exc))
        items, directory = [], ""
    except Exception as exc:  # noqa: BLE001 —— 页面层宽容降级，不 500
        logger.warning(f"读取备份清单失败：{exc}")
        items, directory = [], ""
    return render(
        request,
        "backup.html",
        {"items": items, "directory": directory},
        active_page="backup",
    )


@router.post("/backup/create", response_model=None)
def backup_create(
    full: str = Form(""),
    notes: str = Form(""),
) -> RedirectResponse:
    """新建备份（`full` 勾选时包含可重建内容）。"""
    from ...core import emit

    try:
        # WebUI 在应用内：先发冻结事件让各模块 drain，再按需停库
        emit("system.freeze", {"reason": "webui-backup"})
        try:
            call(
                "backup.create",
                full=bool(full),
                notes=notes,
                force=False,
            )
        finally:
            emit("system.thaw", {"reason": "webui-backup"})
    except Exception as exc:  # noqa: BLE001 —— 页面层给可读错误，不 500
        logger.error(f"WebUI 备份失败：{exc}")
    return RedirectResponse("/backup", status_code=303)


@router.post("/backup/delete", response_model=None)
def backup_delete(path: str = Form(...)) -> RedirectResponse:
    """删除一个备份。"""
    try:
        call("backup.delete", path)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"删除备份失败：{exc}")
    return RedirectResponse("/backup", status_code=303)


@router.get("/backup/download", response_model=None)
def backup_download(path: str) -> FileResponse | RedirectResponse:
    """下载备份包（只允许备份目录内的文件）。"""
    from ...backup.service import backups_dir

    target = Path(path).resolve()
    root = backups_dir().resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return RedirectResponse("/backup", status_code=303)
    return FileResponse(target, filename=target.name, media_type="application/octet-stream")


@router.post("/backup/restore", response_model=None)
def backup_restore(path: str = Form(...), confirm: str = Form("")) -> RedirectResponse:
    """恢复备份（两次确认；应用在跑时总线服务会拒绝并给提示）。"""
    if confirm != "yes":
        return RedirectResponse("/backup", status_code=303)
    try:
        call("backup.restore", path)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"WebUI 恢复失败：{exc}")
    return RedirectResponse("/backup", status_code=303)
