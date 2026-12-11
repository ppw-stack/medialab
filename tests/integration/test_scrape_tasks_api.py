"""整理与刮削定时任务（多任务模式）API 与调度集成测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from app.api.errors import install_exception_handlers
from app.services import scrape_tasks
from app.services.scheduler import JobStep, scheduler_center
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

# 与 tests/conftest.py 的 web_token 测试夹具一致，不是真实凭据。
TOKEN = "test-token-32-chars-abcdefgh"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _cleanup_dynamic_jobs() -> Any:
    prev_accepting = scheduler_center.accepting_new_work
    scheduler_center.accepting_new_work = True
    yield
    scheduler_center.accepting_new_work = prev_accepting
    for job in list(scheduler_center.list_jobs()):
        name = str(job["name"])
        if name.startswith("scrape_task_"):
            scheduler_center.unregister(name)


@pytest.fixture
async def client(db_engine: Any) -> AsyncIterator[AsyncClient]:
    """挂了 scrape 路由 + 全局 ServiceError 异常处理的测试客户端。"""
    from app.api.routes import scrape

    app = FastAPI()
    install_exception_handlers(app)
    app.include_router(scrape.router)
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=HEADERS
    ) as ac:
        yield ac


@pytest.mark.asyncio
async def test_scrape_tasks_crud_and_scheduler_sync(
    client: AsyncClient, tmp_path: Path
) -> None:
    """新建 / 列表 / 更新 / 启停 / 删除均实时同步调度中心。"""
    src = tmp_path / "incoming"
    dst = tmp_path / "library"
    src.mkdir()
    dst.mkdir()

    # 1. 新建整理任务
    res = await client.post(
        "/api/scrape/tasks",
        json={
            "name": "电影入库",
            "mode": "organize",
            "source_dir": str(src),
            "target_dir": str(dst),
            "organize_action": 0,
            "conflict_policy": 1,
            "scrape_enabled": True,
            "scrape_policy": 0,
            "cron": "15 * * * *",
            "enabled": True,
        },
    )
    assert res.status_code == 201, res.text
    task = res.json()
    task_id = task["id"]
    job_name = task["job_name"]
    assert job_name == f"scrape_task_{task_id}"
    assert task["cron"] == "15 * * * *"
    assert scheduler_center.list_job_cron(job_name) == "15 * * * *"

    # 2. 列表可见
    list_res = await client.get("/api/scrape/tasks")
    assert list_res.status_code == 200
    assert any(item["id"] == task_id for item in list_res.json())

    # 3. 更新 cron 与模式（改成仅刮削）
    upd_res = await client.put(
        f"/api/scrape/tasks/{task_id}",
        json={
            "name": "电影补刮",
            "mode": "scrape",
            "cron": "30 4 * * *",
            "scrape_policy": 1,
        },
    )
    assert upd_res.status_code == 200, upd_res.text
    updated = upd_res.json()
    assert updated["name"] == "电影补刮"
    assert updated["mode"] == "scrape"
    assert updated["source_dir"] == ""
    assert updated["cron"] == "30 4 * * *"
    assert scheduler_center.list_job_cron(job_name) == "30 4 * * *"

    # 4. 停用
    tog_res = await client.post(
        f"/api/scrape/tasks/{task_id}/toggle",
        json={"enabled": False},
    )
    assert tog_res.status_code == 200
    assert tog_res.json()["enabled"] is False

    # 5. 删除 → 从调度中心注销
    del_res = await client.delete(f"/api/scrape/tasks/{task_id}")
    assert del_res.status_code == 200
    assert del_res.json() == {"deleted": True}
    assert scheduler_center.list_job_cron(job_name) is None


@pytest.mark.asyncio
async def test_scrape_tasks_validation_errors(client: AsyncClient) -> None:
    """非法 cron / 整理模式缺源目录 / 不支持的模式 → 400。"""
    bad_cron = await client.post(
        "/api/scrape/tasks",
        json={
            "name": "坏cron",
            "mode": "scrape",
            "target_dir": "/media/lib",
            "cron": "not-a-cron",
        },
    )
    assert bad_cron.status_code == 400

    missing_src = await client.post(
        "/api/scrape/tasks",
        json={
            "name": "缺源目录",
            "mode": "organize",
            "source_dir": "",
            "target_dir": "/media/lib",
        },
    )
    assert missing_src.status_code == 400

    bad_mode = await client.post(
        "/api/scrape/tasks",
        json={
            "name": "非法模式",
            "mode": "unknown",
            "target_dir": "/media/lib",
        },
    )
    assert bad_mode.status_code == 400


@pytest.mark.asyncio
async def test_run_scrape_task_updates_last_status(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """立即执行任务：走单任务覆盖参数并写回 last_run_at / last_status / last_summary。"""
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()

    captured: dict[str, Any] = {}

    async def fake_run_organize(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {
            "summary": "2 整理 / 0 跳过 / 0 失败",
            "steps": [JobStep("整理", "ok", 2, "2 整理 / 0 跳过 / 0 失败")],
        }

    monkeypatch.setattr(scrape_tasks, "run_organize", fake_run_organize)

    created = (
        await client.post(
            "/api/scrape/tasks",
            json={
                "name": "剧集整理",
                "mode": "organize",
                "source_dir": str(src),
                "target_dir": str(dst),
                "organize_action": 1,
                "conflict_policy": 1,
                "scrape_enabled": False,
                "scrape_policy": 1,
                "cron": "0 * * * *",
            },
        )
    ).json()

    run_res = await client.post(f"/api/scrape/tasks/{created['id']}/run")
    assert run_res.status_code == 200, run_res.text
    body = run_res.json()
    assert body["last_status"] == "ok"
    assert body["last_summary"] == "2 整理 / 0 跳过 / 0 失败"
    assert body["last_run_at"] is not None
    assert captured["source_dirs"] == [src]
    assert captured["library_root"] == dst
    assert captured["action"] == "move"
    assert captured["conflict_policy"] == "disambiguate"
    assert captured["scrape_enabled"] is False
    assert captured["ignore_global_switch"] is True
