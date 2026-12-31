"""WebDAV 作为「数据同步上传目标」的集成测试。

覆盖：保存凭据（先测连再加密落盘）→ capabilities 暴露 → 工厂构造 →
``CloudDirIndex`` 建目录列目录 → 上传 / 覆盖（保留大的）/ 删旧 全链路。
"""

from __future__ import annotations

import secrets
from typing import Any

import httpx
import pytest
import respx
from app.adapters.drivers.base import DriverError
from app.adapters.drivers.upload_base import UploadDriver
from app.db.models import Driver
from app.db.session import session_scope
from app.services import driver_auth
from app.services.upload_driver_factory import build_upload_clients

ENV = "CREDENTIAL_ENCRYPTION_SECRET"


@pytest.fixture(autouse=True)
def _secret(monkeypatch: pytest.MonkeyPatch) -> None:
    # 运行时随机生成加密密钥（不落任何密钥字面量到仓库）
    monkeypatch.setenv(ENV, secrets.token_urlsafe(32))


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """测连前的 DNS 校验：把 ``nas.example.com`` 解析成公网地址。

    ``example.com`` 是保留域名（在部分环境解析到 127.x 或直接 NXDOMAIN），
    而 :func:`driver_auth._validate_webdav_url` 会拒绝非全局地址——这里
    只替 DNS 解析兜底（不绕过内网校验；真正的请求仍由 respx 拦截）。
    """
    import asyncio
    import socket

    async def _fake_getaddrinfo(
        self: asyncio.AbstractEventLoop,
        host: str,
        port: Any,
        *args: Any,
        **kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", _fake_getaddrinfo)


async def _add_driver() -> int:
    async with session_scope() as session:
        row = Driver(name="dav", type="webdav")
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id


def _ms(*entries: tuple[str, bool, int]) -> bytes:
    parts = []
    for href, is_dir, size in entries:
        rt = "<D:resourcetype><D:collection/></D:resourcetype>" if is_dir else "<D:resourcetype/>"
        cl = "" if is_dir else f"<D:getcontentlength>{size}</D:getcontentlength>"
        parts.append(
            f"<D:response><D:href>{href}</D:href><D:propstat><D:prop>{rt}{cl}</D:prop>"
            "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        )
    return (
        '<?xml version="1.0"?><D:multistatus xmlns:D="DAV:">' + "".join(parts) + "</D:multistatus>"
    ).encode()


async def test_保存凭据先测连再加密落盘(db: None) -> None:
    did = await _add_driver()
    with respx.mock(assert_all_called=True) as mock:
        route = mock.request("PROPFIND", "https://nas.example.com/dav/").mock(
            return_value=httpx.Response(207, content=_ms(("/dav/", True, 0)))
        )
        await driver_auth.set_webdav_credential(
            did, url="https://nas.example.com/dav/", username="u", password="p"
        )
        assert route.called
        auth = route.calls[0].request.headers["Authorization"]
        assert auth == "Basic dTpw"

    async with session_scope() as session:
        row = await session.get(Driver, did)
        assert row is not None and row.credential
        assert row.credential.startswith("wdcipher:v2:")

    # 工厂能用密文构造出可上传的驱动
    async with session_scope() as session:
        row = await session.get(Driver, did)
        assert row is not None
        cred = row.credential
    from app.services.driver_factory import _webdav_decoder

    assert _webdav_decoder(cred).startswith('{"url"')
    driver, uploader = await build_upload_clients("webdav", credential=cred)
    assert isinstance(uploader, UploadDriver)
    assert driver is uploader


async def test_密码错误_400_不落盘(db: None) -> None:
    did = await _add_driver()
    with respx.mock() as mock:
        mock.request("PROPFIND", "https://nas.example.com/dav/").mock(
            return_value=httpx.Response(401)
        )
        with pytest.raises(driver_auth.DriverAuthError) as ei:
            await driver_auth.set_webdav_credential(
                did, url="https://nas.example.com/dav", username="u", password="bad"
            )
    assert ei.value.status_code == 400
    async with session_scope() as session:
        row = await session.get(Driver, did)
        assert row is not None and row.credential is None


async def test_光鸭不能设webdav凭据(db: None) -> None:
    async with session_scope() as session:
        row = Driver(name="gy", type="guangya")
        session.add(row)
        await session.commit()
        await session.refresh(row)
        did = row.id
    with pytest.raises(driver_auth.DriverAuthError) as ei:
        await driver_auth.set_webdav_credential(
            did, url="https://nas.example.com/dav", username="", password=""
        )
    assert ei.value.status_code == 400


async def test_capabilities_暴露webdav(db: None) -> None:
    from app.services.upload_tasks import upload_capabilities

    caps = await upload_capabilities()
    assert "webdav" in caps["uploadable_types"]


async def test_上传与删除走_upload_driver_协议(db: None, tmp_path: object) -> None:
    from pathlib import Path

    did = await _add_driver()
    with respx.mock() as mock:
        mock.request("PROPFIND", "https://nas.example.com/dav/").mock(
            return_value=httpx.Response(207, content=_ms(("/dav/", True, 0)))
        )
        await driver_auth.set_webdav_credential(
            did, url="https://nas.example.com/dav", username="u", password="p"
        )
    async with session_scope() as session:
        row = await session.get(Driver, did)
        assert row is not None
        cred = row.credential
    _driver, uploader = await build_upload_clients("webdav", credential=cred)
    assert isinstance(tmp_path, Path)
    f = tmp_path / "a.bin"
    f.write_bytes(b"xyz")
    with respx.mock(assert_all_called=True) as mock:
        mock.request("MKCOL", "https://nas.example.com/dav/电影").mock(
            return_value=httpx.Response(201)
        )
        mock.request("PUT", "https://nas.example.com/dav/电影/a.bin").mock(
            return_value=httpx.Response(201)
        )
        mock.request("DELETE", "https://nas.example.com/dav/电影/a.bin").mock(
            return_value=httpx.Response(204)
        )
        dir_id, created = await uploader.create_dir("电影", "")
        assert created and dir_id == "/电影"
        res = await uploader.upload_file(f, dir_id)
        assert res.file_id == "/电影/a.bin" and res.size == 3
        await uploader.delete_file(res.file_id)


async def test_未配置凭据_工厂抛DriverError(db: None) -> None:
    with pytest.raises(DriverError):
        await build_upload_clients("webdav", credential=None)
