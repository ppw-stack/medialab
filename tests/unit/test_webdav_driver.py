"""WebDAV 驱动（数据同步上传目标）单测。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from app.adapters.drivers.base import DriverError
from app.adapters.drivers.upload_base import UploadDriver
from app.adapters.drivers.webdav import (
    WebdavCredential,
    WebdavDriver,
    build_webdav_driver,
)

BASE = "https://nas.example.com/dav"


def _driver(transport: httpx.AsyncBaseTransport) -> WebdavDriver:
    return WebdavDriver(WebdavCredential(url=BASE, username="u", password="p"), transport=transport)


def _multistatus(*entries: tuple[str, bool, int]) -> bytes:
    parts = []
    for href, is_dir, size in entries:
        rt = "<D:resourcetype><D:collection/></D:resourcetype>" if is_dir else "<D:resourcetype/>"
        cl = "" if is_dir else f"<D:getcontentlength>{size}</D:getcontentlength>"
        parts.append(
            f"<D:response><D:href>{href}</D:href>"
            f"<D:propstat><D:prop>{rt}{cl}</D:prop>"
            "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        )
    return (
        '<?xml version="1.0"?><D:multistatus xmlns:D="DAV:">' + "".join(parts) + "</D:multistatus>"
    ).encode()


def test_满足读与写协议() -> None:
    assert isinstance(_driver(httpx.MockTransport(lambda r: httpx.Response(200))), UploadDriver)


def test_build_解析凭据与认证头() -> None:
    d = build_webdav_driver('{"url":"https://nas/dav/","username":"a","password":"b"}')
    assert d._cred.url == "https://nas/dav/"
    assert d._cred.auth_header() == "Basic YTpi"


def test_只填密码也生成_basic_头() -> None:
    """匿名口径与保存测连路径一致：用户名或密码任一非空即带 Basic 头。"""
    assert WebdavCredential(url="https://nas", username="", password="tok").auth_header() == (
        "Basic OnRvaw=="
    )
    assert WebdavCredential(url="https://nas", username="u", password="").auth_header() == (
        "Basic dTo="
    )
    assert WebdavCredential(url="https://nas", username="", password="").auth_header() is None


def test_只填密码时驱动请求带_basic_头() -> None:
    """回归：仅填密码时列目录 / 上传必须带上 Authorization（否则 401）。"""
    d = WebdavDriver(WebdavCredential(url=BASE, username="", password="tok"))
    assert d._cred.auth_header() is not None


@pytest.mark.asyncio
async def test_propstat_非200状态被跳过() -> None:
    """403 的 propstat 不能落成 0 字节幽灵文件。"""
    xml = (
        b'<?xml version="1.0"?><D:multistatus xmlns:D="DAV:">'
        b"<D:response><D:href>/dav/secret.bin</D:href>"
        b"<D:propstat><D:prop><D:getcontentlength>9</D:getcontentlength></D:prop>"
        b"<D:status>HTTP/1.1 403 Forbidden</D:status></D:propstat>"
        b"</D:response>"
        b"<D:response><D:href>/dav/ok.bin</D:href>"
        b"<D:propstat><D:prop><D:resourcetype/><D:getcontentlength>7</D:getcontentlength></D:prop>"
        b"<D:status>HTTP/1.1 200 OK</D:status></D:propstat>"
        b"</D:response>"
        b"</D:multistatus>"
    )
    d = _driver(httpx.MockTransport(lambda r: httpx.Response(207, content=xml)))
    entries = await d.list_dir_by_cid("")
    assert [e.name for e in entries] == ["ok.bin"]
    assert entries[0].size == 7 and entries[0].is_dir is False


@pytest.mark.asyncio
async def test_upload_按块递增回调进度(tmp_path: Path) -> None:
    f = tmp_path / "big.bin"
    # 2.5 MiB → 3 块（1MB + 1MB + 0.5MB）
    f.write_bytes(b"x" * (2 * 1024 * 1024 + 512 * 1024))
    seen: list[int] = []
    d = _driver(httpx.MockTransport(lambda r: httpx.Response(201)))
    res = await d.upload_file(f, "/电影", progress=seen.append)
    assert res.size == f.stat().st_size
    assert seen[0] == 1024 * 1024
    assert seen[-1] == f.stat().st_size
    assert seen == sorted(seen)


@pytest.mark.asyncio
async def test_upload_文件读失败转带路径的_DriverError(tmp_path: Path) -> None:
    missing = tmp_path / "gone.bin"
    d = _driver(httpx.MockTransport(lambda r: httpx.Response(201)))
    with pytest.raises(DriverError) as ei:
        await d.upload_file(missing, "")
    assert str(missing) in str(ei.value)


@pytest.mark.asyncio
async def test_create_dir_非法目录名被拒() -> None:
    called: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        called.append(req.method)
        return httpx.Response(201)

    d = _driver(httpx.MockTransport(handler))
    for bad in ("", "/", "a/b", "..", ".", "a\\b"):
        with pytest.raises(DriverError) as ei:
            await d.create_dir(bad, "/电影")
        assert ei.value.kind == "invalid"
    assert called == []  # 非法名不发 MKCOL


@pytest.mark.asyncio
async def test_列目录解析_propfind_并跳过自身() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"].startswith("Basic ")
        if req.url.path == "/dav/":
            return httpx.Response(
                207,
                content=_multistatus(
                    ("/dav/", True, 0),
                    ("/dav/%E7%94%B5%E5%BD%B1/", True, 0),
                    ("/dav/a.mkv", False, 123),
                ),
            )
        return httpx.Response(404)

    d = _driver(httpx.MockTransport(handler))
    entries = await d.list_dir_by_cid("", parent_path="")
    assert [(e.name, e.is_dir, e.size) for e in entries] == [
        ("电影", True, 0),
        ("a.mkv", False, 123),
    ]
    assert entries[1].remote_id == "/a.mkv"
    # list_entries 只含文件
    assert await d.list_entries("") == {"a.mkv": (123, "/a.mkv")}
    assert [e.name for e in await d.list_subdirs("")] == ["电影"]
    await d.aclose()


@pytest.mark.asyncio
async def test_上传_put_到目录路径且带认证(tmp_path: Path) -> None:
    f = tmp_path / "x.bin"
    f.write_bytes(b"hello")
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["method"] = req.method
        seen["path"] = req.url.raw_path.decode()
        seen["auth"] = req.headers.get("Authorization")
        return httpx.Response(201)

    d = _driver(httpx.MockTransport(handler))
    res = await d.upload_file(f, "/电影", name="y.bin")
    assert seen["method"] == "PUT"
    assert seen["path"] == "/dav/%E7%94%B5%E5%BD%B1/y.bin"
    assert seen["auth"] == "Basic dTpw"
    assert res.file_id == "/电影/y.bin"
    assert res.name == "y.bin" and res.size == 5 and res.size_uploaded == 5


@pytest.mark.asyncio
async def test_上传_405_回退删后重传(tmp_path: Path) -> None:
    f = tmp_path / "x.bin"
    f.write_bytes(b"hello")
    methods: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        methods.append(req.method)
        if methods == ["PUT"]:
            return httpx.Response(405)
        return httpx.Response(201)

    d = _driver(httpx.MockTransport(handler))
    await d.upload_file(f, "")
    assert methods == ["PUT", "DELETE", "PUT"]


@pytest.mark.asyncio
async def test_上传_401_报认证错(tmp_path: Path) -> None:
    f = tmp_path / "x.bin"
    f.write_bytes(b"hello")
    d = _driver(httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(DriverError) as ei:
        await d.upload_file(f, "")
    assert ei.value.kind == "auth"


@pytest.mark.asyncio
async def test_建目录_新建与已存在复用() -> None:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.method == "MKCOL"
        calls.append(req.url.raw_path.decode())
        return httpx.Response(201) if len(calls) == 1 else httpx.Response(405)

    d = _driver(httpx.MockTransport(handler))
    assert await d.create_dir("A") == ("/A", True)
    assert await d.create_dir("B", "/A") == ("/A/B", False)


@pytest.mark.asyncio
async def test_删除_404_幂等() -> None:
    d = _driver(httpx.MockTransport(lambda r: httpx.Response(404)))
    await d.delete_file("/x")  # 不抛
    d2 = _driver(httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(DriverError):
        await d2.delete_file("/x")


@pytest.mark.asyncio
async def test_check_login() -> None:
    ok = _driver(httpx.MockTransport(lambda r: httpx.Response(207)))
    bad = _driver(httpx.MockTransport(lambda r: httpx.Response(401)))
    assert await ok.check_login() is True
    assert await bad.check_login() is False


def test_凭据非法_抛DriverError() -> None:
    with pytest.raises(DriverError):
        build_webdav_driver(None)
    with pytest.raises(DriverError):
        build_webdav_driver("not json")
    with pytest.raises(DriverError):
        build_webdav_driver("{}")


def test_登记表含webdav且不参与测连() -> None:
    from app.adapters.drivers.upload_base import UPLOADABLE_DRIVER_TYPES
    from app.domain.driver_types import ROOT_DIR_IDS, is_probeable, root_dir_id

    assert "webdav" in UPLOADABLE_DRIVER_TYPES
    assert root_dir_id("webdav") == ""
    assert "webdav" in ROOT_DIR_IDS
    assert is_probeable("webdav") is False
