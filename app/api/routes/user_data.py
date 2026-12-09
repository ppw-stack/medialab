"""站点用户数据 API（FR-1.6 站点用户数据契约·精简版）。

- ``GET /api/v1/user-data`` — 所有站最近 4 字段 user_data 列表
- ``GET /api/v1/user-data/trends`` — 趋势数据（保留向后兼容）
- ``GET /api/v1/user-data/daily-stats`` — 各站每日上传/下载量变化趋势

查询逻辑在 :mod:`app.services.user_data_query`，路由只做结果转换。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.auth import require_session
from app.services import user_data_query

router = APIRouter(prefix="/user-data", dependencies=[Depends(require_session)])


class DailyTrafficPointOut(BaseModel):
    """单个自然日的上传/下载变化数据点。"""

    date: str
    upload_delta: int
    download_delta: int
    upload_total: int | None
    download_total: int | None
    seeding_count: int | None
    has_data: bool


class SiteDailyTrafficSeriesOut(BaseModel):
    """单个站点在统计窗口内的每日流量序列与周期汇总。"""

    site_id: int
    site_name: str
    period_upload_delta: int
    period_download_delta: int
    latest_upload: int
    latest_download: int
    latest_seeding_count: int
    points: list[DailyTrafficPointOut]


class DailyTrafficSummaryOut(BaseModel):
    """统计窗口内的全站汇总指标（周期/今日增量与当前累计总量）。"""

    total_upload_delta: int
    total_download_delta: int
    today_upload_delta: int
    today_download_delta: int
    total_upload: int
    total_download: int
    site_count: int


class DailyTrafficStatsOut(BaseModel):
    """``GET /user-data/daily-stats`` 的响应体：日期序列、汇总与各站数据。"""

    days: int
    start_date: str
    end_date: str
    dates: list[str]
    summary: DailyTrafficSummaryOut
    sites: list[SiteDailyTrafficSeriesOut]


@router.get("", summary="所有站最近用户数据")
async def list_user_data() -> list[dict[str, Any]]:
    """取所有 site_user_data 行（按 site 排序），前端 /user-data 页面用。

    Returns: ``[{site_id, site_name, adapter, upload, download,
    seeding_count, last_seen_at}, ...]``
    """
    return [asdict(row) for row in await user_data_query.list_user_data()]


@router.get("/trends", summary="所有站 user_data 趋势（最近 N 周期）")
async def list_user_data_trends() -> list[dict[str, Any]]:
    """占位端点：保留向后兼容，每日趋势请使用 ``GET /api/v1/user-data/daily-stats``。"""
    return [asdict(row) for row in await user_data_query.list_user_data_trends()]


@router.get(
    "/daily-stats",
    response_model=DailyTrafficStatsOut,
    summary="各站每日上传/下载量变化趋势",
)
async def get_daily_traffic_stats(
    days: int = Query(30, ge=1, le=365, description="统计天数（1~365）"),
    site_id: int | None = Query(None, description="可选，仅查询单个站点"),
) -> DailyTrafficStatsOut:
    """按北京时间自然日返回各站点的每日上传/下载增量与累计总量趋势。"""
    result = await user_data_query.get_daily_traffic_stats(
        days=days, site_id=site_id
    )
    return DailyTrafficStatsOut.model_validate(asdict(result))
