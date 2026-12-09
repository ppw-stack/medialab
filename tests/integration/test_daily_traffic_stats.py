"""站点每日上传/下载量变化趋势统计集成测试。

覆盖：
- ``_upsert_user_data`` 同一天多次写入更新 ``upload_end`` / ``sample_count``，不覆盖 ``start``
- 并发首次写入同一 ``(site_id, stat_date)`` 不撞唯一键（原子 upsert 回归保护）
- 跨午夜连续日期增量口径（``当日 end - 前一日 end``）
- 首日与停机断采恢复日增量口径（``当日 end - 当日 start``，避免首日为 0 或巨型尖峰）
- 站点数值回退时增量钳位到 0（不出现负数）
- ``backfill_site_user_data_daily`` 幂等回填
- ``GET /api/v1/user-data/daily-stats`` HTTP 契约与 400 / 404 / 422 校验
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app.core.config import AppSettings
from app.db.migrations import backfill_site_user_data_daily
from app.db.models import Site, SiteUserData, SiteUserDataDaily
from app.db.session import dispose_db, session_scope
from app.main import create_app
from app.services import user_data, user_data_query
from app.services.errors import ServiceError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError


@pytest_asyncio.fixture
async def api_client(
    app_settings: AppSettings, db: None
) -> AsyncIterator[httpx.AsyncClient]:
    """已登录的完整应用 API 客户端。"""
    # 凭据来自测试配置（conftest 的 ``app_settings`` fixture），不在代码里
    # 重复口令字面量。**必须在 lifespan 前读取**：启动流程会把明文
    # ``web_password`` 就地升级为 PBKDF2 哈希。
    username = app_settings.web_username
    password = (
        app_settings.web_password.get_secret_value()
        if app_settings.web_password is not None
        else ""
    )
    app = create_app(app_settings)
    await dispose_db()
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as c,
        app.router.lifespan_context(app),
    ):
        resp = await c.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
        )
        assert resp.status_code == 200, resp.text
        yield c


async def _add_site(name: str) -> int:
    async with session_scope() as session:
        site = Site(
            name=name,
            domain=f"{name}.example.com",
            adapter="generic",
            enabled=True,
        )
        session.add(site)
        await session.flush()
        return site.id


async def test_daily_table_unique_site_date(db: None) -> None:
    """site_user_data_daily 对 (site_id, stat_date) 施加唯一约束。"""
    site_id = await _add_site("s-uniq")
    async with session_scope() as session:
        session.add(SiteUserDataDaily(site_id=site_id, stat_date="2026-12-09"))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            session.add(SiteUserDataDaily(site_id=site_id, stat_date="2026-12-09"))
            await session.flush()


async def test_upsert_user_data_tracks_daily_start_and_end(db: None) -> None:
    """同日多次刷新：start 保持首次值，end 与 sample_count 持续更新。"""
    site_id = await _add_site("s-daily")
    async with session_scope() as session:
        await user_data._upsert_user_data(
            session,
            site_id,
            {
                "upload": 1000,
                "download": 200,
                "seeding_count": 5,
                "last_seen_at": "2026-12-09 08:00:00",
            },
        )
    async with session_scope() as session:
        await user_data._upsert_user_data(
            session,
            site_id,
            {
                "upload": 1500,
                "download": 350,
                "seeding_count": 7,
                "last_seen_at": "2026-12-09 18:30:00",
            },
        )

    async with session_scope() as session:
        daily = (
            await session.execute(
                select(SiteUserDataDaily).where(
                    SiteUserDataDaily.site_id == site_id,
                    SiteUserDataDaily.stat_date == "2026-12-09",
                )
            )
        ).scalar_one()

    assert daily.upload_start == 1000
    assert daily.upload_end == 1500
    assert daily.download_start == 200
    assert daily.download_end == 350
    assert daily.seeding_count == 7
    assert daily.sample_count == 2
    assert daily.first_seen_at == "2026-12-09 08:00:00"
    assert daily.last_seen_at == "2026-12-09 18:30:00"


async def test_daily_upsert_concurrent_first_insert(db: None) -> None:
    """并发首次写入同一 (site_id, stat_date) 不抛 IntegrityError。

    回归保护：旧实现「先 SELECT 再 INSERT」在两个请求同时跨日首次采样时，
    两边都可能 SELECT 不到行、随后都 INSERT，后到者撞
    ``uq_site_user_data_daily_site_date`` 并把共用 session 的整批站点回滚。
    原子 upsert 下由数据库串行化：先到者插入基线，后到者走 DO UPDATE。
    提交顺序可能与采样时间相反，因此首末值必须按 ``seen_at`` 维护：
    08:00 的采样无论先落库还是后落库，都应是 ``start`` / ``first_seen_at``；
    09:00 的采样都应是 ``end`` / ``last_seen_at``。

    注意：SQLite 单写者下两次写入实际串行落地，本用例保护的是「后到者走
    DO UPDATE」这条路径，不代表锁竞争下的重试行为已全面验证。
    """
    site_id = await _add_site("s-race")
    # 预置 site_user_data，隔离 ``site_user_data.site_id`` 唯一键的竞争；
    # 本用例只验证每日表的并发首次写入。
    async with session_scope() as session:
        session.add(
            SiteUserData(
                site_id=site_id,
                upload=1000,
                download=100,
                seeding_count=1,
                last_seen_at="2026-12-09 08:00:00",
            )
        )

    async def write(upload: int, seeding_count: int, seen_at: str) -> None:
        async with session_scope() as session:
            await user_data._upsert_daily_snapshot(
                session,
                site_id,
                upload=upload,
                download=upload // 10,
                seeding_count=seeding_count,
                seen_at=seen_at,
            )

    # 两个 session 同时争抢同一 (site_id, stat_date) 的首次插入。
    await asyncio.gather(
        write(1000, 1, "2026-12-09 08:00:00"),
        write(2000, 2, "2026-12-09 09:00:00"),
    )

    async with session_scope() as session:
        daily = (
            await session.execute(
                select(SiteUserDataDaily).where(
                    SiteUserDataDaily.site_id == site_id,
                    SiteUserDataDaily.stat_date == "2026-12-09",
                )
            )
        ).scalar_one()

    # 首末值必须由 seen_at 决定，而不是由哪次写入先落库决定。
    assert daily.sample_count == 2
    assert daily.upload_start == 1000
    assert daily.upload_end == 2000
    assert daily.download_start == 100
    assert daily.download_end == 200
    assert daily.first_seen_at == "2026-12-09 08:00:00"
    assert daily.last_seen_at == "2026-12-09 09:00:00"
    assert daily.seeding_count == 2
    # 日增量口径不会出现负数（start 必须早于 end）。
    assert daily.upload_end - daily.upload_start == 1000


async def test_daily_upsert_out_of_order_samples(db: None) -> None:
    """晚采样先落库、早采样后落库：start / end 仍按 seen_at 归位。"""
    site_id = await _add_site("s-out-of-order")

    async def write(upload: int, seeding_count: int, seen_at: str) -> None:
        async with session_scope() as session:
            await user_data._upsert_daily_snapshot(
                session,
                site_id,
                upload=upload,
                download=upload // 10,
                seeding_count=seeding_count,
                seen_at=seen_at,
            )

    # 09:00 的采样先落库，08:00 的采样后落库（提交顺序与采样时间相反）。
    await write(2000, 2, "2026-12-09 09:00:00")
    await write(1000, 1, "2026-12-09 08:00:00")

    async with session_scope() as session:
        daily = (
            await session.execute(
                select(SiteUserDataDaily).where(
                    SiteUserDataDaily.site_id == site_id,
                    SiteUserDataDaily.stat_date == "2026-12-09",
                )
            )
        ).scalar_one()

    assert daily.sample_count == 2
    assert daily.upload_start == 1000
    assert daily.upload_end == 2000
    assert daily.download_start == 100
    assert daily.download_end == 200
    assert daily.first_seen_at == "2026-12-09 08:00:00"
    assert daily.last_seen_at == "2026-12-09 09:00:00"
    assert daily.seeding_count == 2


async def test_daily_traffic_stats_delta_rules(db: None) -> None:
    """验证跨午夜基线、窗口首日、断采恢复日以及数值回退的增量计算。"""
    site_id = await _add_site("hdwing")
    async with session_scope() as session:
        # 窗口前一日（2026-12-05）：作为 12-06 的跨午夜基线
        session.add_all(
            [
                SiteUserDataDaily(
                    site_id=site_id,
                    stat_date="2026-12-05",
                    upload_start=100,
                    upload_end=120,
                    download_start=50,
                    download_end=60,
                    seeding_count=10,
                ),
                # 12-06：紧邻 12-05，包含跨午夜增量 (150 - 120 = 30, 80 - 60 = 20)
                SiteUserDataDaily(
                    site_id=site_id,
                    stat_date="2026-12-06",
                    upload_start=130,
                    upload_end=150,
                    download_start=65,
                    download_end=80,
                    seeding_count=11,
                ),
                # 12-07 缺席（模拟停机断采）
                # 12-08：断采恢复日，按当日 end - start 计算 (310 - 300 = 10, 95 - 90 = 5)
                SiteUserDataDaily(
                    site_id=site_id,
                    stat_date="2026-12-08",
                    upload_start=300,
                    upload_end=310,
                    download_start=90,
                    download_end=95,
                    seeding_count=12,
                ),
                # 12-09：紧邻 12-08，模拟下载回退（90 < 95 → 钳位 0），上传正常增 40
                SiteUserDataDaily(
                    site_id=site_id,
                    stat_date="2026-12-09",
                    upload_start=315,
                    upload_end=350,
                    download_start=90,
                    download_end=90,
                    seeding_count=13,
                ),
                SiteUserData(
                    site_id=site_id,
                    upload=350,
                    download=90,
                    seeding_count=13,
                    last_seen_at="2026-12-09 20:00:00",
                ),
            ]
        )

    res = await user_data_query.get_daily_traffic_stats(
        days=4, end_date="2026-12-09"
    )
    assert res.dates == ["2026-12-06", "2026-12-07", "2026-12-08", "2026-12-09"]
    assert len(res.sites) == 1
    pts = {p.date: p for p in res.sites[0].points}

    assert pts["2026-12-06"].has_data is True
    assert pts["2026-12-06"].upload_delta == 30
    assert pts["2026-12-06"].download_delta == 20
    assert pts["2026-12-06"].upload_total == 150

    assert pts["2026-12-07"].has_data is False
    assert pts["2026-12-07"].upload_delta == 0
    assert pts["2026-12-07"].upload_total is None

    assert pts["2026-12-08"].has_data is True
    assert pts["2026-12-08"].upload_delta == 10
    assert pts["2026-12-08"].download_delta == 5

    assert pts["2026-12-09"].has_data is True
    assert pts["2026-12-09"].upload_delta == 40
    assert pts["2026-12-09"].download_delta == 0

    assert res.summary.total_upload_delta == 30 + 10 + 40
    assert res.summary.total_download_delta == 20 + 5 + 0
    assert res.summary.today_upload_delta == 40
    assert res.summary.today_download_delta == 0
    assert res.summary.total_upload == 350
    assert res.summary.total_download == 90
    assert res.summary.site_count == 1


async def test_backfill_site_user_data_daily_is_idempotent(db: None) -> None:
    """幂等回填：首次从 site_user_data 写入基线，二次运行不重复插入也不覆盖。"""
    site_id = await _add_site("mteam")
    async with session_scope() as session:
        session.add(
            SiteUserData(
                site_id=site_id,
                upload=5000,
                download=1000,
                seeding_count=42,
                last_seen_at="2026-12-09 09:00:00",
            )
        )

    assert await backfill_site_user_data_daily() == 1
    assert await backfill_site_user_data_daily() == 0

    async with session_scope() as session:
        row = (
            await session.execute(
                select(SiteUserDataDaily).where(SiteUserDataDaily.site_id == site_id)
            )
        ).scalar_one()
    assert row.stat_date == "2026-12-09"
    assert row.upload_start == 5000
    assert row.upload_end == 5000
    assert row.download_start == 1000
    assert row.download_end == 1000
    assert row.seeding_count == 42


async def test_daily_traffic_stats_validation(db: None) -> None:
    """参数越界返回 400，站点不存在返回 404。"""
    with pytest.raises(ServiceError) as exc_days:
        await user_data_query.get_daily_traffic_stats(days=0)
    assert exc_days.value.status == 400

    with pytest.raises(ServiceError) as exc_site:
        await user_data_query.get_daily_traffic_stats(days=7, site_id=999999)
    assert exc_site.value.status == 404


async def test_daily_stats_api_endpoint(api_client: httpx.AsyncClient) -> None:
    """验证 GET /api/v1/user-data/daily-stats 的 HTTP 响应与参数过滤。"""
    s1 = await _add_site("site-a")
    s2 = await _add_site("site-b")
    async with session_scope() as session:
        await user_data._upsert_user_data(
            session,
            s1,
            {
                "upload": 2048,
                "download": 1024,
                "seeding_count": 3,
                "last_seen_at": "2026-12-09 08:00:00",
            },
        )
        await user_data._upsert_user_data(
            session,
            s2,
            {
                "upload": 4096,
                "download": 512,
                "seeding_count": 6,
                "last_seen_at": "2026-12-09 08:00:00",
            },
        )

    resp = await api_client.get("/api/v1/user-data/daily-stats", params={"days": 7})
    assert resp.status_code == 200
    body = resp.json()
    assert body["days"] == 7
    assert len(body["dates"]) == 7
    assert body["summary"]["site_count"] == 2
    assert len(body["sites"]) == 2

    # 按单站过滤
    resp_one = await api_client.get(
        "/api/v1/user-data/daily-stats", params={"days": 7, "site_id": s1}
    )
    assert resp_one.status_code == 200
    body_one = resp_one.json()
    assert body_one["summary"]["site_count"] == 1
    assert body_one["sites"][0]["site_name"] == "site-a"

    # 不存在的站点 → 404
    resp_404 = await api_client.get(
        "/api/v1/user-data/daily-stats", params={"days": 7, "site_id": 999999}
    )
    assert resp_404.status_code == 404

    # days 越界 → FastAPI Query 校验 422
    resp_422 = await api_client.get("/api/v1/user-data/daily-stats", params={"days": 999})
    assert resp_422.status_code == 422
