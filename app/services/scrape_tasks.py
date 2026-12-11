"""整理与刮削定时任务管理（多任务模式）。

每条 :class:`ScrapeTask` 独立配置源目录、目标媒体库目录、整理/刮削策略
与 5 字段 cron 表达式，并实时同步到进程内调度中心 :data:`scheduler_center`：

- 启动时 :func:`sync_all_schedules` 将所有任务注册到调度中心；
- 增 / 改 / 启停 / 删除立即同步调度中心（无需重启容器）；
- 手动「立即执行」走同一条 :meth:`scheduler_center.run_now` 链路，复用
  防重入锁、``job_runs`` 执行历史与优雅停机等待。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.logging import get_logger
from app.core.timeutils import bj_now
from app.db.models import ScrapeTask
from app.db.session import session_scope
from app.domain.scrape_types import OrganizeAction, ScrapePolicy
from app.services.errors import ServiceError
from app.services.organize_service import run_organize
from app.services.scheduler import JobSpec, JobStep, scheduler_center
from app.services.scrape_jobs import run_scrape_metadata

logger = get_logger(__name__)

TASK_MODE_ORGANIZE = "organize"
TASK_MODE_SCRAPE = "scrape"
VALID_TASK_MODES: frozenset[str] = frozenset({TASK_MODE_ORGANIZE, TASK_MODE_SCRAPE})

DEFAULT_ORGANIZE_CRON = "23 * * * *"
DEFAULT_SCRAPE_CRON = "41 3 * * *"

#: 动态任务在调度中心里的作业名前缀（调度 API 据此屏蔽这些作业）。
DYNAMIC_JOB_PREFIX = "scrape_task_"


def job_name_for(task_id: int) -> str:
    """多任务在调度中心里的唯一作业名。"""
    return f"{DYNAMIC_JOB_PREFIX}{task_id}"


def _serialize(row: ScrapeTask) -> dict[str, Any]:
    job_name = job_name_for(row.id)
    return {
        "id": row.id,
        "name": row.name,
        "mode": row.mode,
        "source_dir": row.source_dir,
        "target_dir": row.target_dir,
        "organize_action": row.organize_action,
        "conflict_policy": row.conflict_policy,
        "scrape_enabled": bool(row.scrape_enabled),
        "scrape_policy": row.scrape_policy,
        "cron": row.cron,
        "enabled": bool(row.enabled),
        "job_name": job_name,
        "running": scheduler_center.is_running(job_name),
        "next_run_at": scheduler_center.next_run_at(job_name),
        "last_run_at": row.last_run_at,
        "last_status": row.last_status,
        "last_summary": row.last_summary or "",
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _validate_fields(
    *,
    name: str,
    mode: str,
    source_dir: str,
    target_dir: str,
    cron: str,
) -> tuple[str, str, str, str, str]:
    """校验并清洗任务字段，返回 ``(name, mode, source_dir, target_dir, cron)``。

    Args:
        name: 任务名称，去除首尾空白后不得为空。
        mode: 任务模式，仅支持 ``organize`` / ``scrape``。
        source_dir: 整理模式下的源目录（逗号分隔），可为空。
        target_dir: 目标媒体库目录，不得为空。
        cron: 5 字段 cron 表达式；为空时按模式取默认值。

    Raises:
        ServiceError: 名称 / 模式 / 目录非法或 cron 无法解析（HTTP 400）。
    """
    clean_name = name.strip()
    if not clean_name:
        raise ServiceError("任务名称不能为空", status=400)
    clean_mode = mode.strip().lower()
    if clean_mode not in VALID_TASK_MODES:
        raise ServiceError(
            f"不支持的任务模式：{mode}（仅支持 organize / scrape）",
            status=400,
        )
    clean_source = source_dir.strip()
    clean_target = target_dir.strip()
    if not clean_target:
        raise ServiceError("目标媒体库目录不能为空", status=400)
    if clean_mode == TASK_MODE_ORGANIZE and not clean_source:
        raise ServiceError("整理模式下必须填写源目录", status=400)
    clean_cron = cron.strip()
    if not clean_cron:
        clean_cron = (
            DEFAULT_ORGANIZE_CRON
            if clean_mode == TASK_MODE_ORGANIZE
            else DEFAULT_SCRAPE_CRON
        )
    try:
        scheduler_center.validate_cron(clean_cron)
    except ValueError as exc:
        raise ServiceError(f"Cron 表达式无效：{exc}", status=400) from exc
    return clean_name, clean_mode, clean_source, clean_target, clean_cron


def _build_spec(row: ScrapeTask) -> JobSpec:
    job_name = job_name_for(row.id)
    is_org = row.mode == TASK_MODE_ORGANIZE
    title = f"{'整理' if is_org else '刮削'} · {row.name}"
    desc = (
        f"{row.source_dir} → {row.target_dir}"
        if is_org
        else f"刮削目录：{row.target_dir}"
    )
    task_id = int(row.id)

    async def _run() -> dict[str, Any]:
        return await _execute_task(task_id)

    return JobSpec(
        name=job_name,
        func=_run,
        cron=row.cron,
        enabled=bool(row.enabled),
        title=title,
        description=desc,
        module="media",
    )


def _register_row(row: ScrapeTask) -> None:
    """将单条任务同步注册到调度中心（先注销旧项，再按最新配置注册）。"""
    job_name = job_name_for(row.id)
    scheduler_center.unregister(job_name)
    scheduler_center.register(_build_spec(row))


def _derive_status(result: dict[str, Any]) -> str:
    steps = result.get("steps")
    if isinstance(steps, list) and steps:
        statuses = {
            s.status if isinstance(s, JobStep) else str(s.get("status", ""))
            for s in steps
        }
        if "fail" in statuses:
            return "fail"
        if "warn" in statuses:
            return "warn"
        if "ok" in statuses:
            return "ok"
        if "skip" in statuses:
            return "skip"
    return "ok"


async def _execute_task(task_id: int) -> dict[str, Any]:
    """执行单条整理/刮削任务并写回最近运行摘要。"""
    async with session_scope() as db:
        row = await db.get(ScrapeTask, task_id)
        if row is None:
            return {
                "summary": f"任务 {task_id} 不存在（已删除）",
                "steps": [JobStep("整理与刮削", "skip", None, "任务已删除")],
            }
        mode = row.mode
        source_dir = row.source_dir
        target_dir = row.target_dir
        organize_action = row.organize_action
        conflict_policy = row.conflict_policy
        scrape_enabled = bool(row.scrape_enabled)
        scrape_policy = row.scrape_policy

    policy_str = (
        ScrapePolicy.OVERWRITE if scrape_policy == 1 else ScrapePolicy.MISSING_ONLY
    )

    try:
        if mode == TASK_MODE_ORGANIZE:
            source_paths = [
                Path(part.strip()) for part in source_dir.split(",") if part.strip()
            ]
            action_str = (
                OrganizeAction.MOVE if organize_action == 1 else OrganizeAction.COPY
            )
            conflict_str = "disambiguate" if conflict_policy == 1 else "fail"
            result = await run_organize(
                source_dirs=source_paths,
                library_root=Path(target_dir),
                action=action_str,
                conflict_policy=conflict_str,
                scrape_enabled=scrape_enabled,
                scrape_policy=policy_str,
                ignore_global_switch=True,
            )
        else:
            result = await run_scrape_metadata(
                library_root=Path(target_dir),
                policy=policy_str,
                ignore_global_switch=True,
            )
    except Exception as exc:
        # 执行体直接抛异常时也要写回失败状态：否则「最近执行」列会一直显示
        # 上一次成功的摘要与时间，用户误以为任务运行正常。
        logger.exception("整理/刮削任务执行异常：task_id=%d", task_id)
        now = bj_now()
        async with session_scope() as db:
            row = await db.get(ScrapeTask, task_id)
            if row is not None:
                row.last_run_at = now
                row.last_status = "fail"
                row.last_summary = f"{type(exc).__name__}: {exc}"[:512]
        raise

    summary = str(result.get("summary") or "")
    status = _derive_status(result)
    now = bj_now()

    async with session_scope() as db:
        row = await db.get(ScrapeTask, task_id)
        if row is not None:
            row.last_run_at = now
            row.last_status = status
            row.last_summary = summary[:512]

    return result


async def sync_all_schedules() -> int:
    """启动期将 DB 中所有整理/刮削任务注册进调度中心。

    单条任务的 cron 非法（版本差异 / 手工改库）只登记降级并跳过该条，
    不能让一个任务的配置错误阻断整个应用启动。
    """
    from app.services import startup_status

    async with session_scope() as db:
        rows = (
            (await db.execute(select(ScrapeTask).order_by(ScrapeTask.id)))
            .scalars()
            .all()
        )
    synced = 0
    for row in rows:
        try:
            _register_row(row)
        except (ValueError, TypeError) as exc:
            # ``register`` 已经把 spec 放进调度中心才在排期时抛错，
            # 这里清掉半成品，避免带着非法 cron 的作业残留在列表里。
            scheduler_center.unregister(job_name_for(row.id))
            logger.warning(
                "整理/刮削任务注册调度失败，已跳过：task_id=%d cron=%r：%s",
                row.id,
                row.cron,
                exc,
            )
            startup_status.record("scrape_tasks_sync", exc)
            continue
        synced += 1
    if synced:
        logger.info("已同步 %d 条整理与刮削定时任务到调度中心", synced)
    return synced


async def list_tasks() -> list[dict[str, Any]]:
    """列出全部整理与刮削任务（含调度中心实时运行态）。"""
    async with session_scope() as db:
        rows = (
            (await db.execute(select(ScrapeTask).order_by(ScrapeTask.id)))
            .scalars()
            .all()
        )
    return [_serialize(row) for row in rows]


async def create_task(
    *,
    name: str,
    mode: str = TASK_MODE_ORGANIZE,
    source_dir: str = "",
    target_dir: str,
    organize_action: int = 0,
    conflict_policy: int = 0,
    scrape_enabled: bool = True,
    scrape_policy: int = 0,
    cron: str = "",
    enabled: bool = True,
) -> dict[str, Any]:
    """新建整理/刮削定时任务并同步调度中心。"""
    clean_name, clean_mode, clean_source, clean_target, clean_cron = _validate_fields(
        name=name,
        mode=mode,
        source_dir=source_dir,
        target_dir=target_dir,
        cron=cron,
    )
    async with session_scope() as db:
        row = ScrapeTask(
            name=clean_name,
            mode=clean_mode,
            source_dir=clean_source if clean_mode == TASK_MODE_ORGANIZE else "",
            target_dir=clean_target,
            organize_action=1 if organize_action == 1 else 0,
            conflict_policy=1 if conflict_policy == 1 else 0,
            scrape_enabled=bool(scrape_enabled),
            scrape_policy=1 if scrape_policy == 1 else 0,
            cron=clean_cron,
            enabled=bool(enabled),
        )
        db.add(row)
        await db.flush()
        await db.refresh(row)
        _register_row(row)
        return _serialize(row)


async def update_task(
    task_id: int,
    *,
    name: str | None = None,
    mode: str | None = None,
    source_dir: str | None = None,
    target_dir: str | None = None,
    organize_action: int | None = None,
    conflict_policy: int | None = None,
    scrape_enabled: bool | None = None,
    scrape_policy: int | None = None,
    cron: str | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """更新整理/刮削任务配置并即时刷新调度中心。"""
    async with session_scope() as db:
        row = await db.get(ScrapeTask, task_id)
        if row is None:
            raise ServiceError(f"任务不存在：{task_id}", status=404)

        next_name = name if name is not None else row.name
        next_mode = mode if mode is not None else row.mode
        next_source = source_dir if source_dir is not None else row.source_dir
        next_target = target_dir if target_dir is not None else row.target_dir
        next_cron = cron if cron is not None else row.cron

        clean_name, clean_mode, clean_source, clean_target, clean_cron = (
            _validate_fields(
                name=next_name,
                mode=next_mode,
                source_dir=next_source,
                target_dir=next_target,
                cron=next_cron,
            )
        )
        row.name = clean_name
        row.mode = clean_mode
        row.source_dir = clean_source if clean_mode == TASK_MODE_ORGANIZE else ""
        row.target_dir = clean_target
        if organize_action is not None:
            row.organize_action = 1 if organize_action == 1 else 0
        if conflict_policy is not None:
            row.conflict_policy = 1 if conflict_policy == 1 else 0
        if scrape_enabled is not None:
            row.scrape_enabled = bool(scrape_enabled)
        if scrape_policy is not None:
            row.scrape_policy = 1 if scrape_policy == 1 else 0
        row.cron = clean_cron
        if enabled is not None:
            row.enabled = bool(enabled)
        await db.flush()
        await db.refresh(row)
        _register_row(row)
        return _serialize(row)


async def toggle_task(task_id: int, *, enabled: bool) -> dict[str, Any]:
    """启停单条整理/刮削定时任务。"""
    return await update_task(task_id, enabled=enabled)


async def delete_task(task_id: int) -> None:
    """删除整理/刮削定时任务并从调度中心注销。"""
    async with session_scope() as db:
        row = await db.get(ScrapeTask, task_id)
        if row is None:
            raise ServiceError(f"任务不存在：{task_id}", status=404)
        await db.delete(row)
    scheduler_center.unregister(job_name_for(task_id))


async def run_task_now(task_id: int) -> dict[str, Any]:
    """立即执行单条整理/刮削任务（经由调度中心防重入并写 job_runs）。"""
    async with session_scope() as db:
        row = await db.get(ScrapeTask, task_id)
        if row is None:
            raise ServiceError(f"任务不存在：{task_id}", status=404)
        job_name = job_name_for(row.id)
        if scheduler_center.is_running(job_name):
            raise ServiceError("该任务正在执行中，请稍候", status=409)
        if scheduler_center.list_job_cron(job_name) is None:
            _register_row(row)

    try:
        run_result = await scheduler_center.run_now(job_name)
    except RuntimeError as exc:
        raise ServiceError(str(exc), status=409) from exc

    if not run_result.ok and run_result.error:
        raise ServiceError(run_result.error, status=409)

    async with session_scope() as db:
        updated = await db.get(ScrapeTask, task_id)
        if updated is None:
            raise ServiceError(f"任务不存在：{task_id}", status=404)
        return _serialize(updated)


__all__ = [
    "DEFAULT_ORGANIZE_CRON",
    "DEFAULT_SCRAPE_CRON",
    "DYNAMIC_JOB_PREFIX",
    "TASK_MODE_ORGANIZE",
    "TASK_MODE_SCRAPE",
    "VALID_TASK_MODES",
    "create_task",
    "delete_task",
    "job_name_for",
    "list_tasks",
    "run_task_now",
    "sync_all_schedules",
    "toggle_task",
    "update_task",
]
