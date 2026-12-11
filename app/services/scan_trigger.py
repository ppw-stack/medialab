"""媒体入库流水线 → STRM 自动扫描触发器（防抖 + 去重）。

把上游入库动作与下游 STRM 生成串成闭环（见 ``docs/product-blueprint.md``）：

- ``watch_manager`` / ``watch_sync``（本地 → 主盘上传完成）
- ``aggregate_sync``（副盘缓冲 → 主盘归拢完成）

**防抖与去重**：

- 同一 ``driver_id`` 在防抖窗口内多次触发会合并为一次扫描（重置计时器），
  避免连传 20 个文件拉起 20 次全库扫描。
- 若触发时该存储源已有扫描任务在跑，等待当前扫描结束后再补扫一次
  （用 ``asyncio.shield`` 保护在途扫描不被外部取消连坐）。
- **资格门禁**：仅对「存在 + 已启用 + 非副盘（``role != "secondary"``）+
  已配置 ``media_cid`` 与 ``output_dir``」的存储源触发，不满足则静默跳过。
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.logging import get_logger
from app.db.models import Driver
from app.db.session import session_scope
from app.services import scan_jobs, scan_runner

logger = get_logger(__name__)

#: 流式单文件上传的默认防抖窗口（秒）
DEFAULT_DEBOUNCE_SEC = 30.0
#: 批处理作业（全量同步 / 聚合归拢 / 迁移）结束后的防抖窗口（秒）
BATCH_DEBOUNCE_SEC = 5.0

class _ScanDebouncer:
    """按 ``driver_id`` 维护防抖计时任务。

    状态封装在实例里（而不是模块级可变字典），多个任务并发时互不干扰，
    测试也可以各自持有实例、无需手工清理全局状态。
    """

    def __init__(self) -> None:
        self._pending: dict[int, asyncio.Task[None]] = {}

    def schedule(
        self,
        driver_id: int,
        *,
        reason: str,
        debounce_sec: float,
    ) -> bool:
        """为指定存储源预约一次防抖扫描；重复调用会重置计时器。"""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False

        existing = self._pending.pop(driver_id, None)
        if existing is not None and not existing.done():
            existing.cancel()

        delay = max(0.0, float(debounce_sec))
        task = asyncio.create_task(
            self._fire(driver_id, reason=reason, debounce_sec=delay),
            name=f"auto-scan-{driver_id}",
        )
        self._pending[driver_id] = task
        logger.debug(
            "预约 STRM 自动扫描：driver_id=%d delay=%.1fs reason=%s",
            driver_id,
            delay,
            reason,
        )
        return True

    def pending_driver_ids(self) -> set[int]:
        """处于防抖等待中的 driver_id 集合（测试 / 诊断用）。"""
        return {did for did, task in self._pending.items() if not task.done()}

    def cancel_all(self) -> None:
        """取消所有待触发的自动扫描任务（停机 / 测试清理用）。"""
        tasks = list(self._pending.values())
        self._pending.clear()
        for task in tasks:
            if not task.done():
                task.cancel()

    async def _fire(
        self,
        driver_id: int,
        *,
        reason: str,
        debounce_sec: float,
    ) -> None:
        """等待防抖窗口结束，校验资格并启动扫描任务。"""
        current = asyncio.current_task()
        try:
            if debounce_sec > 0:
                await asyncio.sleep(debounce_sec)

            # 若当前已有扫描在跑，等待它结束后再补扫一次（避免漏掉扫描期间新落盘的文件）
            running = await scan_jobs.find_running(driver_id)
            if (
                running is not None
                and running.task is not None
                and not running.task.done()
            ):
                try:
                    await asyncio.shield(running.task)
                except asyncio.CancelledError:
                    # 本防抖任务自身被取消 → 向上抛；在途扫描被用户取消 → 继续补扫
                    if current is not None and current.cancelling():
                        raise
                except Exception as exc:
                    # 等待在途扫描失败不应阻断补扫，但必须留痕，别静默吞异常
                    logger.warning(
                        "等待在途扫描结束失败，继续补扫（driver_id=%d）：%s",
                        driver_id,
                        exc,
                    )

            # 二次确认：若此时又有新的扫描占住了（例如用户刚手动点了一次），不再重叠启动
            if await scan_jobs.find_running(driver_id) is not None:
                logger.debug("driver_id=%d 已有扫描在途，跳过本次自动触发", driver_id)
                return

            async with session_scope() as db:
                row = (
                    await db.execute(select(Driver).where(Driver.id == driver_id))
                ).scalar_one_or_none()
                if row is None:
                    logger.debug("跳过自动扫描：存储源 %d 不存在", driver_id)
                    return
                if not row.enabled:
                    logger.debug("跳过自动扫描：存储源 %s(%d) 未启用", row.name, row.id)
                    return
                if row.role == "secondary":
                    logger.debug(
                        "跳过自动扫描：存储源 %s(%d) 为副盘缓冲", row.name, row.id
                    )
                    return
                if not row.media_cid or not row.output_dir:
                    logger.debug(
                        "跳过自动扫描：存储源 %s(%d) 未配置媒体库目录或输出目录",
                        row.name,
                        row.id,
                    )
                    return
                driver_name = row.name
                auto_prune = bool(row.auto_prune)

            job = scan_runner.start_scan_job(driver_id, driver_name, prune=auto_prune)
            job.log(f"流水线自动触发：{reason}")
            logger.info(
                "流水线自动触发 STRM 扫描：driver=%s(%d) job=%s reason=%s",
                driver_name,
                driver_id,
                job.id,
                reason,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "流水线自动触发 STRM 扫描失败（driver_id=%d reason=%s）：%s",
                driver_id,
                reason,
                exc,
            )
        finally:
            if current is not None and self._pending.get(driver_id) is current:
                self._pending.pop(driver_id, None)


#: 进程内唯一的防抖器；外部只通过下面的模块级函数使用它。
_DEBOUNCER = _ScanDebouncer()


def schedule_auto_scan(
    driver_id: int,
    *,
    reason: str,
    debounce_sec: float = DEFAULT_DEBOUNCE_SEC,
) -> bool:
    """为指定存储源预约一次防抖的 STRM 自动扫描。

    重复调用会重置该 ``driver_id`` 的防抖计时器。无运行中事件循环时
    直接返回 ``False``（不抛错）。
    """
    return _DEBOUNCER.schedule(driver_id, reason=reason, debounce_sec=debounce_sec)


def pending_driver_ids() -> set[int]:
    """返回当前处于防抖等待中的 driver_id 集合（测试 / 诊断用）。"""
    return _DEBOUNCER.pending_driver_ids()


def cancel_all() -> None:
    """取消所有待触发的自动扫描任务（停机 / 测试清理用）。"""
    _DEBOUNCER.cancel_all()


__all__ = [
    "BATCH_DEBOUNCE_SEC",
    "DEFAULT_DEBOUNCE_SEC",
    "cancel_all",
    "pending_driver_ids",
    "schedule_auto_scan",
]
