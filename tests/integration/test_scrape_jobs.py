"""刮削作业边界测试：媒体库挂载卡死时的降级与日志。"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

import pytest
from app.services.env_settings import EnvSettingsManager, set_env_settings


@pytest.fixture
def scrape_env(tmp_path: Path) -> Path:
    """媒体库目录 + TMDB Key（刮削作业的前置条件）。"""
    library = tmp_path / "library"
    library.mkdir()
    set_env_settings(
        EnvSettingsManager(
            {
                "media_library_dir": str(library),
                # 运行时生成占位 Key：避免任何固定字符串被误换成真实凭据后
                # 随提交进入 git 历史（Kody 规则：测试里也不硬编码凭据）。
                "tmdb_api_key": secrets.token_urlsafe(16),
            }
        )
    )
    return library


def _timeout_wait_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 ``asyncio.wait_for`` 立即抛超时（模拟 NAS 挂载卡死）。"""

    # 故意复刻 asyncio.wait_for 的签名，用于替换它
    async def _raise_timeout(
        awaitable: Any, timeout: float | None = None  # noqa: ASYNC109
    ) -> Any:
        close = getattr(awaitable, "close", None)
        if close is not None:
            close()  # 避免未 await 的协程告警
        raise TimeoutError

    import asyncio

    monkeypatch.setattr(asyncio, "wait_for", _raise_timeout)


@pytest.mark.asyncio
async def test_root_probe_timeout_returns_fail_step(
    db: None, scrape_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """目录探测超时 → 返回 fail 步骤，不发起刮削。"""
    from app.services import scrape_jobs

    _timeout_wait_for(monkeypatch)

    result = await scrape_jobs.run_scrape_metadata(ignore_global_switch=True)

    assert "不可访问" in result["summary"]
    step = result["steps"][0]
    assert step.status == "fail"
    assert step.detail is not None and "目录不存在" in step.detail


@pytest.mark.asyncio
async def test_root_probe_timeout_is_logged(
    db: None,
    scrape_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """探测异常要留痕：日志带 root 与异常类型，能与「目录不存在」区分。"""
    from app.services import scrape_jobs

    _timeout_wait_for(monkeypatch)

    with caplog.at_level("WARNING", logger="app.services.scrape_jobs"):
        await scrape_jobs.run_scrape_metadata(ignore_global_switch=True)

    messages = [r.getMessage() for r in caplog.records]
    assert any(
        "媒体库根目录探测失败" in m and "TimeoutError" in m for m in messages
    ), messages
