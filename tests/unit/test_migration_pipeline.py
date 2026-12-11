"""云端中转管道（migration_pipeline）核心原语单元测试。

``aggregate_sync`` 复用本模块的 ``SubmitGate`` / ``TargetIndex`` /
``landed_name_from_url`` 等原语，这里保留对应单元测试。
"""

from __future__ import annotations

import pytest
from app.adapters.drivers.base import CloudFile
from app.services.migration_pipeline import (
    SubmitGate,
    TargetIndex,
    landed_name_from_url,
)


class _FakeDriver:
    def __init__(self) -> None:
        self._dirs: dict[tuple[str, str], str] = {}
        self._files: dict[str, dict[str, int]] = {}
        self._next_id = 1

    async def create_dir(self, name: str, parent_id: str) -> tuple[str, bool]:
        key = (parent_id, name)
        if key not in self._dirs:
            self._dirs[key] = f"dir-{self._next_id}"
            self._next_id += 1
            return self._dirs[key], True
        return self._dirs[key], False

    async def list_dir(self, dir_id: str) -> list[CloudFile]:
        files = self._files.get(dir_id, {})
        return [
            CloudFile(
                file_id=f"{dir_id}:{name}",
                name=name,
                path=f"/{name}",
                size=size,
                mtime=0,
            )
            for name, size in files.items()
        ]


@pytest.mark.asyncio
async def test_submit_gate_zero_interval_does_not_wait() -> None:
    """间隔设为 0 时不等待（保留「不限速」的能力）。"""
    gate = SubmitGate(0.0)
    assert await gate.wait() == 0.0
    assert await gate.wait() == 0.0


@pytest.mark.asyncio
async def test_target_index_returns_copy() -> None:
    """``resolve`` 返回缓存的**副本**——调用方改了不会污染缓存。"""
    index = TargetIndex(_FakeDriver(), "root")

    _, files = await index.resolve("Show")
    files["injected"] = 999

    _, again = await index.resolve("Show")
    assert "injected" not in again


@pytest.mark.asyncio
async def test_target_index_note_submitted_updates_cache() -> None:
    """提交后必须更新缓存——否则同目录的后续预检看不到刚提交的文件。"""
    index = TargetIndex(_FakeDriver(), "root")

    _, files = await index.resolve("Show")
    assert "A.mkv" not in files

    await index.note_submitted("Show", "A.mkv", 100)

    _, after = await index.resolve("Show")
    assert after.get("A.mkv") == 100


def test_landed_name_from_url() -> None:
    """落盘名 = URL 末段（光鸭 CDN 直链末段是 ``download``）。"""
    assert (
        landed_name_from_url("https://sh01-httpdown.guangyacdn.com/download/?fid=abc")
        == "download"
    )
    assert (
        landed_name_from_url("https://cdn.example.com/影视/A.mkv?x=1")
        == "A.mkv"
    )
    assert landed_name_from_url("") == ""
