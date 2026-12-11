"""流水线 → STRM 自动扫描触发器单元测试。"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest
from app.db.models import Driver
from app.db.session import session_scope
from app.services import scan_jobs, scan_runner, scan_trigger, watch_manager


async def _create_driver(
    *,
    name: str = "主盘",
    enabled: bool = True,
    role: str = "master",
    media_cid: str = "12345",
    output_dir: str = "/strm/main",
    auto_prune: bool = True,
) -> int:
    async with session_scope() as db:
        row = Driver(
            name=name,
            type="guangya",
            credential="{}",
            enabled=enabled,
            role=role,
            media_cid=media_cid,
            output_dir=output_dir,
            auto_prune=auto_prune,
        )
        db.add(row)
        await db.flush()
        return int(row.id)


@pytest.mark.asyncio
async def test_debounce_coalesces_multiple_triggers(
    db_engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """防抖窗口内多次触发应合并为一次扫描。"""
    driver_id = await _create_driver(name="光鸭主盘", auto_prune=True)
    started: list[tuple[int, str, bool]] = []
    fake_job = scan_jobs.ScanJob(id="job1", driver_id=driver_id, driver_name="光鸭主盘")

    def fake_start(did: int, dname: str, *, prune: bool = False) -> scan_jobs.ScanJob:
        started.append((did, dname, prune))
        return fake_job

    monkeypatch.setattr(scan_runner, "start_scan_job", fake_start)
    scan_jobs.clear_all()

    assert scan_trigger.schedule_auto_scan(driver_id, reason="文件1", debounce_sec=0.05)
    await asyncio.sleep(0.01)
    assert scan_trigger.schedule_auto_scan(driver_id, reason="文件2", debounce_sec=0.05)
    assert driver_id in scan_trigger.pending_driver_ids()

    await asyncio.sleep(0.12)

    assert started == [(driver_id, "光鸭主盘", True)]
    assert any("文件2" in line for line in fake_job.logs)
    assert driver_id not in scan_trigger.pending_driver_ids()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [
        {"enabled": False},
        {"role": "secondary"},
        {"media_cid": ""},
        {"output_dir": ""},
    ],
)
async def test_ineligible_driver_skipped(
    db_engine: object,
    monkeypatch: pytest.MonkeyPatch,
    kwargs: dict[str, object],
) -> None:
    """未启用 / 副盘 / 缺少媒体库或输出目录的存储源静默跳过。"""
    driver_id = await _create_driver(**kwargs)  # type: ignore[arg-type]
    mock_start = MagicMock()
    monkeypatch.setattr(scan_runner, "start_scan_job", mock_start)
    scan_jobs.clear_all()

    scan_trigger.schedule_auto_scan(driver_id, reason="测试", debounce_sec=0.01)
    await asyncio.sleep(0.06)

    mock_start.assert_not_called()


@pytest.mark.asyncio
async def test_waits_for_running_scan_then_triggers_followup(
    db_engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """触发时已有扫描在途：等待在途扫描结束后再补扫一次。"""
    driver_id = await _create_driver(name="光鸭主盘", auto_prune=False)
    scan_jobs.clear_all()

    release = asyncio.Event()

    async def _slow_scan() -> None:
        await release.wait()
        existing.state = scan_jobs.STATE_SUCCESS

    existing = scan_jobs.create_job(driver_id, "光鸭主盘")
    existing.task = asyncio.create_task(_slow_scan())

    started: list[int] = []

    def fake_start(did: int, dname: str, *, prune: bool = False) -> scan_jobs.ScanJob:
        started.append(did)
        return scan_jobs.ScanJob(id="job2", driver_id=did, driver_name=dname)

    monkeypatch.setattr(scan_runner, "start_scan_job", fake_start)

    scan_trigger.schedule_auto_scan(driver_id, reason="聚合归拢完成", debounce_sec=0.01)
    await asyncio.sleep(0.05)
    # 在途扫描尚未结束，不应并发启动第二个
    assert started == []

    # 放行在途扫描
    release.set()
    await asyncio.sleep(0.06)
    assert started == [driver_id]


@pytest.mark.asyncio
async def test_running_scan_failure_still_triggers_followup(
    db_engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """在途扫描以异常结束：补扫仍要启动（异常只记 warning，不阻断）。"""
    driver_id = await _create_driver(name="光鸭主盘", auto_prune=False)
    scan_jobs.clear_all()

    async def _failing_scan() -> None:
        existing.state = scan_jobs.STATE_FAILED
        raise RuntimeError("在途扫描失败")

    existing = scan_jobs.create_job(driver_id, "光鸭主盘")
    existing.task = asyncio.create_task(_failing_scan())
    # 让异常被 task 消费，避免 "Task exception was never retrieved" 噪声
    existing.task.add_done_callback(lambda _t: _t.exception())

    started: list[int] = []

    def fake_start(did: int, dname: str, *, prune: bool = False) -> scan_jobs.ScanJob:
        started.append(did)
        return scan_jobs.ScanJob(id="job3", driver_id=did, driver_name=dname)

    monkeypatch.setattr(scan_runner, "start_scan_job", fake_start)

    scan_trigger.schedule_auto_scan(driver_id, reason="全量同步完成", debounce_sec=0.01)
    await asyncio.sleep(0.08)

    assert started == [driver_id]


@pytest.mark.asyncio
async def test_cancel_all_does_not_cancel_inflight_user_scan(
    db_engine: object,
) -> None:
    """取消防抖任务不得连坐正在运行的扫描任务。"""
    driver_id = await _create_driver()
    scan_jobs.clear_all()

    release = asyncio.Event()

    async def _slow_scan() -> None:
        await release.wait()

    existing = scan_jobs.create_job(driver_id, "主盘")
    existing.task = asyncio.create_task(_slow_scan())

    scan_trigger.schedule_auto_scan(driver_id, reason="测试", debounce_sec=0.01)
    await asyncio.sleep(0.04)

    scan_trigger.cancel_all()
    await asyncio.sleep(0.02)

    assert not existing.task.cancelled()
    assert not existing.task.done()
    release.set()
    await existing.task


def test_watch_manager_schedule_upload_scan_skips_aggregate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """聚合模式上传走副盘缓冲，不直接触发 STRM 扫描；直传模式才触发。"""
    calls: list[tuple[int, str]] = []

    def fake_schedule(did: int, *, reason: str, debounce_sec: float = 0.0) -> bool:
        calls.append((did, reason))
        return True

    monkeypatch.setattr(scan_trigger, "schedule_auto_scan", fake_schedule)

    watch_manager._TARGET_DRIVER_IDS[101] = 7
    watch_manager._TARGET_DRIVER_IDS[102] = 8
    watch_manager._LANDINGS[102] = MagicMock()
    try:
        watch_manager._schedule_upload_scan(101, reason="数据同步上传完成")
        watch_manager._schedule_upload_scan(102, reason="数据同步上传完成")
    finally:
        watch_manager._TARGET_DRIVER_IDS.pop(101, None)
        watch_manager._TARGET_DRIVER_IDS.pop(102, None)
        watch_manager._LANDINGS.pop(102, None)

    assert calls == [(7, "数据同步上传完成")]
