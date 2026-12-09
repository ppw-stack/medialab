"""站点用户数据刷新服务（FR-1.6 站点用户数据契约·精简版）。

**触发方式（2026-11-22 起）**：**按需**——面板「站点」页打开时自动跑一次
「全部测连」（可达且已登录的站各刷一次），或用户在单站上点「测连」时顺手刷。
原先的 `refresh_user_data` 周期作业（30 分钟一次）**已移除**：数据只在
「有人看」时才刷新，避免无人值守时对一个纯展示数据源做无谓的站点请求。

**代价（必须知道）**：面板关着时 ``site_user_data`` 会变旧——
``push_and_monitor_free`` 选种排序用的时魔档位读的就是这张表，故它最多
滞后「上次打开站点页」到现在。档位只影响「先推哪站」，不影响推不推。

流程：


1. 读取所有 ``Site.enabled = 1`` 的站点
2. 按站拿到对应 :class:`SiteAdapter` 实例
3. 调单方法 :meth:`SiteAdapter.get_user_snapshot`（3 业务字段）
4. 单站失败不阻塞其他站（异常隔离）
5. upsert 到 :class:`~app.db.models.SiteUserData`（``site_id`` UNIQUE）

**网络 IO 在事务外**：先并发抓完所有站点 → 再开短事务批量 upsert。
写锁不能横跨网络往返（与 cron 拉取作业争 SQLite 写锁 →
``database is locked``）。

**失败必须计数**：适配器抛 :class:`~app.adapters.sites.base.SiteFetchError`
时计入 ``failed`` 并在 summary 里点名，**不写库**——保留上一次的快照。
不写 0 兜底：故障被伪装成「上传 0 / 做种 0」时，前端完全看不出哪站挂了
（2026-10-21 prod 事故的教训；签到契约已按同一原则改过一轮）。

**并发**：9 站串行最坏 9×20s；并发（上限 5）后墙钟时间 ≈ 最慢的站。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import cast

from sqlalchemy import case, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.sites.user_data import SiteUserSnapshot
from app.core.logging import get_logger
from app.core.timeutils import bj_now
from app.db.models import Site, SiteUserData, SiteUserDataDaily
from app.db.session import get_session_factory, session_scope
from app.services.factory import AdapterFactory
from app.services.scheduler import JobStep, JobStepItem, build_items

logger = get_logger(__name__)

__all__ = ["refresh_all_sites", "refresh_site_by_id"]

#: 同时抓取的站点数上限
#:
#: 9 站串行最坏 9×20s；并发后墙钟 ≈ 最慢的站。上限 5 是为了不给 PT 站
#: 的连接配额压力太大（每站 1 个连接池）。
_FETCH_CONCURRENCY = 5


@dataclass(frozen=True, slots=True)
class _FetchResult:
    """单站抓取结果（成功 / 跳过 / 失败）。"""

    site_id: int
    site_name: str
    #: 抓到的快照；``None`` = 该站不支持 / 无凭据（跳过）
    snapshot: SiteUserSnapshot | None
    #: 失败原因；``None`` = 没失败
    error: str | None = None
    #: 抓取完成时刻（北京时间），即采样时刻；失败时可为 ``None``
    seen_at: str | None = None


async def _fetch_site(
    factory: AdapterFactory, site_row: Site
) -> _FetchResult:
    """抓一个站点的用户数据（**网络 IO，不在事务内**）。

    失败**不抛**——异常收敛成 :class:`_FetchResult.error`，由调用方统一
    计数与点名（单站失败不阻塞其他站）。
    """
    try:
        adapter = factory.site(site_row)
        snap = await adapter.get_user_snapshot()
    except Exception as exc:
        reason = str(exc) or type(exc).__name__
        logger.warning("站点 %s 拉取用户数据失败：%s", site_row.name, reason)
        return _FetchResult(
            site_row.id,
            site_row.name,
            snapshot=None,
            error=reason,
            seen_at=bj_now(),
        )
    # 采样时刻在这里（抓取完成时）定格：不能等写库时再取 bj_now()。「全部
    # 测连」并发抓取后统一在写循环里写库，若那时才打时间戳，先抓到的旧快照
    # 可能拿到更晚的 seen_at，被当成当日 end，日增量变负钳成 0 并丢当天流量。
    return _FetchResult(
        site_row.id,
        site_row.name,
        snapshot=snap,
        error=None,
        seen_at=bj_now(),
    )


def _snapshot_payload(snap: SiteUserSnapshot, seen_at: str) -> dict[str, object]:
    """把快照转成 upsert 载荷；``seen_at`` 是抓取完成时刻（采样时刻）。"""
    return {
        "upload": snap.upload,
        "download": snap.download,
        "seeding_count": snap.seeding_count,
        "last_seen_at": seen_at,
    }


async def _upsert_daily_snapshot(
    session: AsyncSession,
    site_id: int,
    *,
    upload: int,
    download: int,
    seeding_count: int,
    seen_at: str,
) -> None:
    """同步 upsert 当日（北京时间自然日）汇总行到 ``site_user_data_daily``。

    用 SQLite 的 ``INSERT ... ON CONFLICT DO UPDATE`` 做原子写入：并发刷新
    同一站同一天时由数据库串行化，不会像「先 SELECT 再 INSERT」那样在跨日
    首次采样时撞上 ``(site_id, stat_date)`` 唯一键——那会让共用同一 session
    的整批站点一起回滚。

    **首末值按 ``seen_at`` 而不是落地顺序维护**：两个刷新请求的采样时间可能
    与提交顺序相反（先采样的请求后提交）。若只按「谁先落库」写 start，晚
    采样者先落库时会被当成 start，导致 ``start > end``、日增量变负被钳成 0，
    丢掉该站一天流量。故冲突更新时用时间戳比较：``first_seen_at`` /
    ``upload_start`` / ``download_start`` 取更早的一次采样，``last_seen_at``
    / ``upload_end`` / ``download_end`` / ``seeding_count`` 取更晚的一次。
    """
    stat_date = seen_at[:10]
    stmt = sqlite_insert(SiteUserDataDaily).values(
        site_id=site_id,
        stat_date=stat_date,
        upload_start=upload,
        download_start=download,
        upload_end=upload,
        download_end=download,
        seeding_count=seeding_count,
        sample_count=1,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )
    existing_first = SiteUserDataDaily.first_seen_at
    existing_last = SiteUserDataDaily.last_seen_at
    incoming_is_earlier = stmt.excluded.first_seen_at < existing_first
    incoming_is_later = stmt.excluded.last_seen_at > existing_last
    stmt = stmt.on_conflict_do_update(
        index_elements=["site_id", "stat_date"],
        set_={
            # 更早的采样覆盖 start / first_seen_at，否则保持原值。
            "upload_start": case(
                (incoming_is_earlier, stmt.excluded.upload_start),
                else_=SiteUserDataDaily.upload_start,
            ),
            "download_start": case(
                (incoming_is_earlier, stmt.excluded.download_start),
                else_=SiteUserDataDaily.download_start,
            ),
            "first_seen_at": case(
                (incoming_is_earlier, stmt.excluded.first_seen_at),
                else_=existing_first,
            ),
            # 更晚的采样覆盖 end / seeding_count / last_seen_at，否则保持原值。
            "upload_end": case(
                (incoming_is_later, stmt.excluded.upload_end),
                else_=SiteUserDataDaily.upload_end,
            ),
            "download_end": case(
                (incoming_is_later, stmt.excluded.download_end),
                else_=SiteUserDataDaily.download_end,
            ),
            "seeding_count": case(
                (incoming_is_later, stmt.excluded.seeding_count),
                else_=SiteUserDataDaily.seeding_count,
            ),
            "last_seen_at": case(
                (incoming_is_later, stmt.excluded.last_seen_at),
                else_=existing_last,
            ),
            "sample_count": func.coalesce(SiteUserDataDaily.sample_count, 0) + 1,
        },
    )
    await session.execute(stmt)


async def _upsert_user_data(
    session: AsyncSession, site_id: int, payload: dict[str, object]
) -> None:
    """把载荷 upsert 到 ``site_user_data``（site_id UNIQUE）及每日历史表。

    ``site_user_data`` 与每日表一样按 ``last_seen_at`` 时间戳维护：只有载荷
    的采样时刻**不早于**已存值时才覆盖。批量刷新先并发抓取、后统一进写事务，
    提交可能远晚于采样；若无条件覆盖，旧采样会把期间单站刷新写入的新快照
    顶回去，使累计量与 ``last_seen_at`` 倒退，并与同日 ``site_user_data_daily``
    的 ``upload_end`` / ``last_seen_at`` 分歧。

    用 SQLite 原子 upsert（``DO UPDATE ... WHERE``）而非「先 SELECT 后
    setattr」：既按时间戳过滤旧采样，也避免并发首次插入撞 ``site_id`` 唯一键。
    """
    seen_at = str(payload["last_seen_at"])
    stmt = sqlite_insert(SiteUserData).values(
        site_id=site_id,
        upload=cast(int, payload["upload"]),
        download=cast(int, payload["download"]),
        seeding_count=cast(int, payload["seeding_count"]),
        last_seen_at=seen_at,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["site_id"],
        set_={
            "upload": stmt.excluded.upload,
            "download": stmt.excluded.download,
            "seeding_count": stmt.excluded.seeding_count,
            "last_seen_at": stmt.excluded.last_seen_at,
            "updated_at": func.datetime("now", "+8 hours"),
        },
        where=stmt.excluded.last_seen_at >= SiteUserData.last_seen_at,
    )
    await session.execute(stmt)
    await _upsert_daily_snapshot(
        session,
        site_id,
        upload=cast(int, payload["upload"]),
        download=cast(int, payload["download"]),
        seeding_count=cast(int, payload["seeding_count"]),
        seen_at=seen_at,
    )


async def refresh_site_by_id(
    factory: AdapterFactory,
    site_id: int,
) -> bool:
    """刷新单个站点的 user_data（**网络 IO 在事务外**）。

    先开短事务读出站点行 → 关闭 → 网络拉取 → 再开短事务写入。

    手动刷新走的是 HTTP 请求路径，写锁横跨网络往返会阻塞 cron 与其他
    写（``database is locked``），故这里明确拆成两段事务。

    :returns: 是否成功写入。拉取失败返回 ``False``（不写库，保留旧快照）。
    """
    # 1) 短事务读站点行
    # 注：``expire_on_commit=False`` → session 关闭后已加载的属性仍可读，
    # 故 detached 的 site_row 能安全地交给 factory.site()（与
    # ``site_service.test_site_feed`` 同一模式）。
    async with session_scope() as session:
        site_row = (
            await session.execute(select(Site).where(Site.id == site_id))
        ).scalar_one_or_none()
        if site_row is None:
            return False

    # 2) 网络拉取（无事务）
    result = await _fetch_site(factory, site_row)
    if result.error is not None:
        return False
    if result.snapshot is None:
        # 该站不支持 / 无凭据 → 不写库
        return False

    # 3) 短事务 upsert
    # 成功结果必带采样时刻；兜底取当前时间只影响时间戳精度，不影响写入。
    seen_at = result.seen_at or bj_now()
    async with session_scope() as session:
        await _upsert_user_data(
            session, site_id, _snapshot_payload(result.snapshot, seen_at)
        )
    return True


async def refresh_all_sites(factory: AdapterFactory) -> dict[str, object]:
    """刷新所有启用站点的 user_data。

    Returns: ``{"ok": N, "failed": M, "skipped": K, "total": T,
    "steps": [...]}``。

    三段式：**短事务读站点 → 并发抓取（网络 IO 在事务外）→ 短事务批量写**。
    """
    factory_obj = get_session_factory()
    # 1) 短事务读站点列表（脱离 session 后只读标量字段）
    async with factory_obj() as session:
        site_rows = (
            await session.execute(
                select(Site).where(Site.enabled.is_(True)).order_by(Site.id)
            )
        ).scalars().all()
        # detached 的 ORM 实例仍可读属性（expire_on_commit=False），
        # 供 factory.site() 用
        sites = list(site_rows)
    total = len(sites)

    # 2) 并发抓取（网络 IO 在事务外，不持写锁）
    semaphore = asyncio.Semaphore(_FETCH_CONCURRENCY)

    async def _one(site_row: Site) -> _FetchResult:
        async with semaphore:
            return await _fetch_site(factory, site_row)

    results = await asyncio.gather(*(_one(row) for row in sites))

    # 3) 统计 + 短事务批量 upsert
    ok = 0
    failed = 0
    skipped = 0
    failures: list[tuple[str, str]] = []
    to_write: list[tuple[int, SiteUserSnapshot, str]] = []
    # 逐站明细（前端「步骤卡片」展开后可见）——回答"哪个站没抓到 / 多少"
    site_items: list[JobStepItem] = []
    for res in results:
        if res.error is not None:
            failed += 1
            failures.append((res.site_name, res.error))
            site_items.append(
                JobStepItem(res.site_name, "fail", None, res.error)
            )
            continue
        if res.snapshot is None:
            skipped += 1
            site_items.append(
                JobStepItem(res.site_name, "skip", None, "不支持 / 无凭据")
            )
            continue
        ok += 1
        to_write.append((res.site_id, res.snapshot, res.seen_at or bj_now()))
        detail = (
            f"上传 {res.snapshot.upload}，下载 {res.snapshot.download}，"
            f"做种 {res.snapshot.seeding_count}"
        )
        site_items.append(JobStepItem(res.site_name, "ok", None, detail))

    if to_write:
        async with session_scope() as session:
            for site_id, snap, seen_at in to_write:
                await _upsert_user_data(
                    session, site_id, _snapshot_payload(snap, seen_at)
                )

    logger.info(
        "站点用户数据刷新完成：ok=%d failed=%d skipped=%d total=%d",
        ok, failed, skipped, total,
    )
    items, items_total = build_items(site_items)
    return {
        "ok": ok,
        "failed": failed,
        "skipped": skipped,
        "total": total,
        "summary": _build_summary(total, ok, failed, skipped, failures),
        "steps": _build_steps(
            total, ok, failed, skipped, failures, items, items_total,
        ),
    }


def _build_summary(
    total: int,
    ok: int,
    failed: int,
    skipped: int,
    failures: list[tuple[str, str]],
) -> str:
    """人话摘要（前端直接展示，避免前端硬编码字段名）。"""
    parts = [f"{total} 站，{ok} 成功"]
    if skipped:
        parts.append(f"{skipped} 跳过")
    if failed:
        names = ", ".join(name for name, _ in failures)
        parts.append(f"{failed} 失败（{names}）")
    return "，".join(parts)


def _build_steps(
    total: int,
    ok: int,
    failed: int,
    skipped: int,
    failures: list[tuple[str, str]],
    items: list[JobStepItem] | None = None,
    items_total: int | None = None,
) -> list[JobStep]:
    """步骤卡片（前端「步骤卡片」数据源）。"""
    steps: list[JobStep] = [
        JobStep("查询启用站点", "ok", total, f"{total} 站"),
    ]

    if failed:
        detail = f"{ok} 成功，{skipped} 跳过，{failed} 失败"
        steps.append(
            JobStep("拉取 user_data", "warn", ok, detail, items=items,
                    items_total=items_total)
        )
    elif ok:
        steps.append(
            JobStep("拉取 user_data", "ok", ok, f"{ok} 成功，{skipped} 跳过",
                    items=items, items_total=items_total)
        )
    else:
        steps.append(JobStep("拉取 user_data", "skip", 0, "无可刷新的站点"))

    steps.append(
        JobStep(
            "写入 site_user_data",
            "ok" if ok else "skip",
            ok,
            f"{ok} 行 upsert" + (f"（{skipped} 站保留旧快照）" if skipped else ""),
        )
    )

    if failures:
        steps.append(
            JobStep(
                "失败站点",
                "fail",
                len(failures),
                # 不再硬截断到 200 字——逐站明细已进 ``items``，
                # 这里只给一句人话摘要（完整原因在明细里）。
                "；".join(f"{name}: {reason}" for name, reason in failures),
            )
        )
    return steps
