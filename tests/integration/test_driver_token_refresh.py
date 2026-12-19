"""存储源定时续期作业：筛选、按需刷新、失败隔离与历史明细。"""

from __future__ import annotations

from typing import Any

import pytest
from app.db.models import Driver
from app.db.session import session_scope
from app.services import driver_service, job_registry


class _RefreshableDriver:
    def __init__(self, label: str, *, refreshed: bool = False, error: str = "") -> None:
        self.label = label
        self.refreshed = refreshed
        self.error = error
        self.calls = 0

    async def refresh_token_if_needed(self) -> bool:
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        return self.refreshed


@pytest.mark.usefixtures("db")
async def test_refresh_enabled_driver_tokens_isolates_and_reports_each_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_scope() as db:
        db.add_all(
            [
                Driver(id=1, type="fake", name="仍有效", credential="fresh"),
                Driver(id=2, type="fake", name="需续期", credential="refresh"),
                Driver(id=3, type="fake", name="续期失败", credential="failure"),
                Driver(id=4, type="fake", name="不支持", credential="unsupported"),
                Driver(
                    id=5,
                    type="fake",
                    name="已停用",
                    credential="disabled",
                    enabled=False,
                ),
                Driver(id=6, type="fake", name="无凭据", credential=None),
            ]
        )
        await db.commit()

    drivers = {
        "fresh": _RefreshableDriver("fresh"),
        "refresh": _RefreshableDriver("refresh", refreshed=True),
        "failure": _RefreshableDriver("failure", error="DNS 解析失败"),
        "unsupported": object(),
    }
    callbacks: dict[str, Any] = {}

    def _build(driver_type: str, credential: str | None, **kwargs: Any) -> object:
        assert driver_type == "fake"
        assert credential is not None
        callbacks[credential] = kwargs.get("on_token_refresh")
        return drivers[credential]

    monkeypatch.setattr(driver_service, "build_driver", _build)

    result = await driver_service.refresh_enabled_driver_tokens()

    assert result["scanned"] == 4
    assert result["refreshed"] == 1
    assert result["unchanged"] == 1
    assert result["skipped"] == 1
    assert result["failed"] == 1
    assert result["errors"] == ["续期失败（#3）: RuntimeError: DNS 解析失败"]
    assert drivers["fresh"].calls == 1
    assert drivers["refresh"].calls == 1
    assert drivers["failure"].calls == 1
    assert "disabled" not in callbacks
    # 所有实际构造的驱动都必须拿到刷新写回回调，不能只续内存里的 Token。
    assert all(callable(callbacks[key]) for key in ("fresh", "refresh", "failure"))

    steps = result["steps"]
    assert isinstance(steps, list) and len(steps) == 1
    step = steps[0]
    assert step.status == "warn"
    assert step.items is not None
    assert [(item.name, item.status) for item in step.items] == [
        ("仍有效（#1）", "skip"),
        ("需续期（#2）", "ok"),
        ("续期失败（#3）", "fail"),
        ("不支持（#4）", "skip"),
    ]


@pytest.mark.usefixtures("db")
async def test_refresh_enabled_driver_tokens_handles_no_eligible_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_scope() as db:
        db.add(Driver(id=1, type="fake", name="未登录", credential=None))
        await db.commit()

    def _unexpected_build(*args: Any, **kwargs: Any) -> object:
        raise AssertionError("没有凭据的存储源不应构造驱动")

    monkeypatch.setattr(driver_service, "build_driver", _unexpected_build)

    result = await driver_service.refresh_enabled_driver_tokens()

    assert result["scanned"] == 0
    assert result["failed"] == 0
    assert result["summary"] == "没有启用且已配置凭据的存储源"
    steps = result["steps"]
    assert isinstance(steps, list) and steps[0].status == "skip"


def test_refresh_driver_tokens_job_registered() -> None:
    meta = next(m for m in job_registry.JOB_META if m.name == "refresh_driver_tokens")
    assert meta.title == "存储源自动续期"
    assert meta.module == "media"
    assert job_registry.DEFAULT_CRON[meta.name] == "13,43 * * * *"


async def test_refresh_driver_tokens_job_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = {"scanned": 2, "refreshed": 1, "failed": 0}

    async def _refresh() -> dict[str, object]:
        return expected

    monkeypatch.setattr(
        driver_service, "refresh_enabled_driver_tokens", _refresh
    )
    assert await job_registry._run_refresh_driver_tokens() == expected
