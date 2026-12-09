"""站点用户数据查询服务（FR-1.6 站点用户数据契约·精简版）。

此前 :mod:`app.api.routes.user_data` 的路由层直接写 SQL（3 处
``session_scope``）。本模块把查询下沉，路由只做结果转换。

``SiteUserData`` 是**当前快照**（UNIQUE site_id），不做历史——如需时间
序列需先建 ``site_user_data_history`` 表再迁（见
:mod:`app.services.user_data`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select

from app.core.timeutils import bj_now
from app.db.models import Site, SiteUserData, SiteUserDataDaily
from app.db.session import session_scope
from app.services.errors import ServiceError

__all__ = [
    "DailyTrafficPoint",
    "DailyTrafficStatsResponse",
    "DailyTrafficSummary",
    "SiteDailyTrafficSeries",
    "UserDataRow",
    "UserDataTrendRow",
    "get_daily_traffic_stats",
    "list_user_data",
    "list_user_data_trends",
]


@dataclass(frozen=True, slots=True)
class UserDataRow:
    """某站最近一次用户数据（含 adapter 名）。"""

    site_id: int
    site_name: str
    adapter: str
    upload: int
    download: int
    seeding_count: int
    #: 是否已达该站的获取上限（None = 该站无法判断）
    #: 站点进度百分比
    last_seen_at: str | None


@dataclass(frozen=True, slots=True)
class UserDataTrendRow:
    """趋势行（当前只有最近一次快照）。"""

    site_id: int
    site_name: str
    upload: int
    download: int
    seeding_count: int
    last_seen_at: str | None


async def list_user_data() -> list[UserDataRow]:
    """所有站最近的用户数据（按 site 排序）。"""
    async with session_scope() as session:
        rows = (await session.execute(
            select(SiteUserData, Site.name, Site.adapter)
            .join(Site, Site.id == SiteUserData.site_id)
            .order_by(Site.id.asc())
        )).all()
    return [
        UserDataRow(
            site_id=ud.site_id,
            site_name=site_name,
            adapter=adapter,
            upload=ud.upload,
            download=ud.download,
            seeding_count=ud.seeding_count,
            last_seen_at=ud.last_seen_at,
        )
        for ud, site_name, adapter in rows
    ]


async def list_user_data_trends() -> list[UserDataTrendRow]:
    """各站 user_data 趋势（当前只有最近一次快照）。

    ORM 只存最新一行（UNIQUE site_id），趋势功能需要后续改成 history 表
    （``site_user_data_history``）。本函数先返最近一次。
    """
    async with session_scope() as session:
        rows = (await session.execute(
            select(SiteUserData, Site.name)
            .join(Site, Site.id == SiteUserData.site_id)
            .order_by(Site.id.asc())
        )).all()
    return [
        UserDataTrendRow(
            site_id=ud.site_id,
            site_name=site_name,
            upload=ud.upload,
            download=ud.download,
            seeding_count=ud.seeding_count,
            last_seen_at=ud.last_seen_at,
        )
        for ud, site_name in rows
    ]


@dataclass(frozen=True, slots=True)
class DailyTrafficPoint:
    """单个站点在某自然日的流量数据点。"""

    date: str
    upload_delta: int
    download_delta: int
    upload_total: int | None
    download_total: int | None
    seeding_count: int | None
    has_data: bool


@dataclass(frozen=True, slots=True)
class SiteDailyTrafficSeries:
    """单个站点在统计窗口内的每日流量序列与汇总。"""

    site_id: int
    site_name: str
    period_upload_delta: int
    period_download_delta: int
    latest_upload: int
    latest_download: int
    latest_seeding_count: int
    points: list[DailyTrafficPoint]


@dataclass(frozen=True, slots=True)
class DailyTrafficSummary:
    """全站（或所选站）在统计窗口内的汇总指标。"""

    total_upload_delta: int
    total_download_delta: int
    today_upload_delta: int
    today_download_delta: int
    total_upload: int
    total_download: int
    site_count: int


@dataclass(frozen=True, slots=True)
class DailyTrafficStatsResponse:
    """每日上传/下载量趋势查询响应。"""

    days: int
    start_date: str
    end_date: str
    dates: list[str]
    summary: DailyTrafficSummary
    sites: list[SiteDailyTrafficSeries]


async def get_daily_traffic_stats(
    days: int = 30,
    site_id: int | None = None,
    *,
    end_date: str | None = None,
) -> DailyTrafficStatsResponse:
    """按北京时间自然日聚合各站上传/下载增量与总量趋势。

    增量计算口径：
    - 若该站在紧邻前一日（``d - 1``）有记录：
      ``delta = max(0, 当日 end - 前一日 end)``（无缝包含跨午夜增量）
    - 若该站为首日或前一日缺失（停机恢复首日）：
      ``delta = max(0, 当日 end - 当日 start)``（避免首日全 0 或恢复日尖峰）

    :raises ServiceError: ``days`` 不在 1~365 之间（400）、``end_date`` 不是
        合法的 ``YYYY-MM-DD`` 日期（400），或指定的 ``site_id`` 站点不存在
        （404）时抛出。
    """
    if days < 1 or days > 365:
        raise ServiceError("days 必须在 1 到 365 之间", status=400)

    end_date_str = end_date or bj_now()[:10]
    try:
        end_dt = date.fromisoformat(end_date_str)
    except ValueError as exc:
        raise ServiceError("end_date 格式非法，应为 YYYY-MM-DD", status=400) from exc

    start_dt = end_dt - timedelta(days=days - 1)
    query_start_str = (start_dt - timedelta(days=1)).isoformat()
    start_date_str = start_dt.isoformat()
    dates = [(start_dt + timedelta(days=i)).isoformat() for i in range(days)]

    async with session_scope() as session:
        site_stmt = select(Site).order_by(Site.id.asc())
        if site_id is not None:
            site_stmt = site_stmt.where(Site.id == site_id)
        site_rows = list((await session.execute(site_stmt)).scalars().all())
        if site_id is not None and not site_rows:
            raise ServiceError("站点不存在", status=404)

        site_ids = [s.id for s in site_rows]
        daily_rows: list[SiteUserDataDaily] = []
        latest_map: dict[int, SiteUserData] = {}
        if site_ids:
            daily_rows = list(
                (
                    await session.execute(
                        select(SiteUserDataDaily)
                        .where(
                            SiteUserDataDaily.site_id.in_(site_ids),
                            SiteUserDataDaily.stat_date >= query_start_str,
                            SiteUserDataDaily.stat_date <= end_date_str,
                        )
                        .order_by(
                            SiteUserDataDaily.site_id.asc(),
                            SiteUserDataDaily.stat_date.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            latest_rows = (
                await session.execute(
                    select(SiteUserData).where(SiteUserData.site_id.in_(site_ids))
                )
            ).scalars().all()
            latest_map = {row.site_id: row for row in latest_rows}

    by_site: dict[int, dict[str, SiteUserDataDaily]] = {sid: {} for sid in site_ids}
    for row in daily_rows:
        by_site[row.site_id][row.stat_date] = row

    series_list: list[SiteDailyTrafficSeries] = []
    total_upload_delta = 0
    total_download_delta = 0
    today_upload_delta = 0
    today_download_delta = 0
    total_upload = 0
    total_download = 0

    for site in site_rows:
        daily_by_date = by_site[site.id]
        points: list[DailyTrafficPoint] = []
        period_u = 0
        period_d = 0
        last_daily: SiteUserDataDaily | None = None

        for idx, d_str in enumerate(dates):
            daily_row = daily_by_date.get(d_str)
            if daily_row is None:
                points.append(
                    DailyTrafficPoint(
                        date=d_str,
                        upload_delta=0,
                        download_delta=0,
                        upload_total=None,
                        download_total=None,
                        seeding_count=None,
                        has_data=False,
                    )
                )
                continue

            prev_str = (
                query_start_str
                if idx == 0
                else dates[idx - 1]
            )
            prev_row = daily_by_date.get(prev_str)
            if prev_row is not None:
                u_delta = max(0, daily_row.upload_end - prev_row.upload_end)
                d_delta = max(0, daily_row.download_end - prev_row.download_end)
            else:
                u_delta = max(0, daily_row.upload_end - daily_row.upload_start)
                d_delta = max(0, daily_row.download_end - daily_row.download_start)

            period_u += u_delta
            period_d += d_delta
            last_daily = daily_row
            points.append(
                DailyTrafficPoint(
                    date=d_str,
                    upload_delta=u_delta,
                    download_delta=d_delta,
                    upload_total=daily_row.upload_end,
                    download_total=daily_row.download_end,
                    seeding_count=daily_row.seeding_count,
                    has_data=True,
                )
            )

        snap = latest_map.get(site.id)
        latest_u = (
            snap.upload
            if snap is not None
            else (last_daily.upload_end if last_daily else 0)
        )
        latest_d = (
            snap.download
            if snap is not None
            else (last_daily.download_end if last_daily else 0)
        )
        latest_seed = (
            snap.seeding_count
            if snap is not None
            else (last_daily.seeding_count if last_daily else 0)
        )

        total_upload_delta += period_u
        total_download_delta += period_d
        today_upload_delta += points[-1].upload_delta
        today_download_delta += points[-1].download_delta
        total_upload += latest_u
        total_download += latest_d

        series_list.append(
            SiteDailyTrafficSeries(
                site_id=site.id,
                site_name=site.name,
                period_upload_delta=period_u,
                period_download_delta=period_d,
                latest_upload=latest_u,
                latest_download=latest_d,
                latest_seeding_count=latest_seed,
                points=points,
            )
        )

    return DailyTrafficStatsResponse(
        days=days,
        start_date=start_date_str,
        end_date=end_date_str,
        dates=dates,
        summary=DailyTrafficSummary(
            total_upload_delta=total_upload_delta,
            total_download_delta=total_download_delta,
            today_upload_delta=today_upload_delta,
            today_download_delta=today_download_delta,
            total_upload=total_upload,
            total_download=total_download,
            site_count=len(series_list),
        ),
        sites=series_list,
    )
