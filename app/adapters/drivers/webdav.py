"""WebDAV 存储源驱动（读能力 + 写能力）。

**定位**：用作「数据同步（本地 → 网盘）」的上传目标——满足
:class:`app.adapters.drivers.upload_base.UploadDriver` 写协议与
:class:`app.adapters.drivers.base.CloudDriver` 读协议的最小子集。

设计要点：

- **目录 id 就是服务端绝对路径**（``""`` = 账号根，``"/影视"`` = 子目录）。
  与光鸭的 19 位 fileId 不同，WebDAV 原生按路径寻址——目录浏览 / 建目录 /
  列目录全部直接走路径，不需要任何映射缓存。
- **``remote_id`` / ``file_id`` 也是路径**（``"/影视/a.mkv"``）：
  ``delete_file`` 与 ``get_direct_link`` 拿到路径即可定位，无需列目录反查。
- **认证**：Basic（用户名 + 密码，可空 = 匿名）。凭据由
  :func:`app.adapters.drivers.webdav_credential.decode_webdav_credential`
  解密；本模块不碰 DB、不碰 services（adapters 层约束）。
- **不支持的能力**刻意不实现（``is_probeable("webdav") is False``）：
  测连 / 直链探测 / Token 刷新 / 聚合 / 迁移。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET

import httpx

from app.adapters.drivers.base import CloudDriver, CloudFile, DirectLink, DriverError
from app.adapters.drivers.upload_base import UploadDriver, UploadResult
from app.core.logging import get_logger

logger = get_logger(__name__)

#: WebDAV 多状态（207）响应的根元素
_MULTISTATUS = "{DAV:}multistatus"
_RESPONSE = "{DAV:}response"
_HREF = "{DAV:}href"
_PROPSTAT = "{DAV:}propstat"
_PROP = "{DAV:}prop"
_STATUS = "{DAV:}status"

#: 单次 HTTP 请求超时（秒）。大文件上传走流式，不受它限制。
DEFAULT_TIMEOUT = 30.0


class WebdavCredential:
    """WebDAV 凭据：服务地址 + 用户名 + 密码。"""

    __slots__ = ("password", "url", "username")

    def __init__(self, url: str = "", username: str = "", password: str = "") -> None:
        self.url = url
        self.username = username
        self.password = password

    def auth_header(self) -> str | None:
        """生成 Basic Authorization 头；匿名（用户名与密码均为空）返回 None。

        与保存测连路径（``driver_auth.set_webdav_credential``）同口径：
        只要用户名或密码任一非空就带 Basic 头（只填密码 / 只用 token 登录
        是 WebDAV 的常见写法）。
        """
        if not self.username and not self.password:
            return None
        raw = f"{self.username}:{self.password}".encode()
        return "Basic " + base64.b64encode(raw).decode("ascii")


def decode_webdav_credential(credential: str | None) -> WebdavCredential:
    """解密 WebDAV 凭据（凭据本身是 JSON：``{"url","username","password"}``）。

    与光鸭一致：明文（无前缀）按 JSON 解析（兼容手工导入 / 测试 fixture）。
    ``encrypt_with_scheme`` 的密文由 service 层（``store_credential``）生成，
    这里只负责还原成对象——密文解密在 service 层做（adapters 不碰环境密钥）。

    Args:
        credential: 已解密后的明文 JSON，或原始 JSON。

    Raises:
        DriverError: 凭据为空 / 非法 / 缺少 url。
    """
    if not credential:
        raise DriverError("WebDAV 存储源未配置凭据（缺少地址与账号）", kind="auth")
    try:
        data = json.loads(credential)
    except json.JSONDecodeError as exc:
        raise DriverError("WebDAV 凭据不是合法 JSON", kind="auth") from exc
    if not isinstance(data, dict):
        raise DriverError("WebDAV 凭据格式错误", kind="auth")
    url = str(data.get("url") or "").strip()
    if not url:
        raise DriverError("WebDAV 凭据缺少地址", kind="auth")
    return WebdavCredential(
        url=url,
        username=str(data.get("username") or ""),
        password=str(data.get("password") or ""),
    )


def _normalize_dir(path: str | None) -> str:
    """规范化目录路径：空 = 根；保证以 ``/`` 开头、不以 ``/`` 结尾。"""
    text = str(path or "").strip()
    if not text or text == "/":
        return ""
    parts = [p for p in text.split("/") if p]
    return "/" + "/".join(parts)


async def _file_stream(path: Path, progress: Callable[[int], Any] | None = None) -> Any:
    """把本地文件切成异步字节流（大文件不整体读进内存）。

    文件打开与每次 ``read`` 都放进 ``asyncio.to_thread``——监听根常挂
    CIFS，同步 IO 卡死会拖住整个事件循环（见 AGENTS.md「事件循环里
    绝不出现同步 CIFS IO」）。

    ``progress`` 按已产出字节数递增回调（与 ``UploadDriver`` 的
    「已传字节数」契约一致；大文件上传期间进度条不会停在 0）。

    Raises:
        DriverError: 本地文件打不开 / 读失败（带路径上下文）。
    """
    try:
        fh = await asyncio.to_thread(path.open, "rb")
    except OSError as exc:
        raise DriverError(f"读取本地文件失败：{path}（{exc}）") from exc
    sent = 0
    try:
        while chunk := await asyncio.to_thread(fh.read, 1024 * 1024):
            sent += len(chunk)
            if progress is not None:
                progress(sent)
            yield chunk
    except OSError as exc:
        raise DriverError(f"读取本地文件失败：{path}（{exc}）") from exc
    finally:
        with contextlib.suppress(OSError):
            await asyncio.to_thread(fh.close)


def _join_url(base: str, path: str) -> str:
    """拼出完整请求 URL。base 可带路径前缀（如 ``https://nas/dav``）。"""
    base = base.rstrip("/")
    if not path:
        return base + "/"
    return base + path


class WebdavDriver(CloudDriver, UploadDriver):
    """WebDAV 驱动（数据同步上传目标）。"""

    name = "webdav"

    def __init__(
        self,
        credential: WebdavCredential,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._cred = credential
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    # -- HTTP 基础设施 --

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = {"Accept": "application/xml, */*"}
            auth = self._cred.auth_header()
            if auth:
                headers["Authorization"] = auth
            self._client = httpx.AsyncClient(
                headers=headers,
                timeout=httpx.Timeout(DEFAULT_TIMEOUT),
                follow_redirects=True,
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        """关闭底层 HTTP 客户端并释放连接池（可重复调用）。"""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _require_status(self, resp: httpx.Response, action: str, ok: tuple[int, ...]) -> None:
        if resp.status_code in ok:
            return
        if resp.status_code == 401:
            raise DriverError(
                f"WebDAV {action}失败：认证失败（401），请检查用户名与密码",
                kind="auth",
            )
        if resp.status_code == 403:
            raise DriverError(f"WebDAV {action}失败：无权限（403）", kind="auth")
        if resp.status_code == 404:
            raise DriverError(f"WebDAV {action}失败：路径不存在（404）", kind="not_found")
        raise DriverError(f"WebDAV {action}失败：HTTP {resp.status_code}", kind="unknown")

    def _path_of(self, href: str) -> str:
        """把响应里的 href 转成相对 base 的目录路径。"""
        parsed = urlparse(href)
        base_path = urlparse(self._cred.url).path.rstrip("/")
        raw: str = unquote(parsed.path or "")
        if base_path and raw.startswith(base_path):
            raw = raw[len(base_path) :]
        return _normalize_dir(raw)

    # -- CloudDriver 读能力 --

    async def check_login(self) -> bool:
        """用 PROPFIND 根目录探测是否可达且认证通过。"""
        try:
            resp = await self._get_client().request(
                "PROPFIND",
                _join_url(self._cred.url, ""),
                headers={"Depth": "0"},
            )
        except httpx.HTTPError:
            return False
        return resp.status_code in (200, 207)

    async def list_dir(self, path: str) -> list[CloudFile]:
        """列目录（按路径）。"""
        return await self.list_dir_by_cid(_normalize_dir(path))

    async def get_direct_link(self, remote_id: str, user_agent: str) -> DirectLink:
        """返回文件 URL（带 Basic 认证头）。

        ⚠️ 302 播放**不适用** WebDAV（浏览器跟随重定向时不会带上
        ``Authorization``）。WebDAV 当前只作为「数据同步上传目标」。
        """
        path = _normalize_dir(remote_id)
        url = _join_url(self._cred.url, path)
        extra: dict[str, str] = {}
        auth = self._cred.auth_header()
        if auth:
            extra["Authorization"] = auth
        return DirectLink(url=url, expires_at=None, extra_headers=extra)

    async def list_dir_by_cid(self, dir_id: str, parent_path: str = "") -> list[CloudFile]:
        """列出子项（目录与文件）。``dir_id`` 是绝对路径。"""
        return await self._list_entries(_normalize_dir(dir_id), parent_path)

    async def _list_entries(self, path: str, parent_path: str = "") -> list[CloudFile]:
        client = self._get_client()
        try:
            resp = await client.request(
                "PROPFIND",
                _join_url(self._cred.url, path),
                headers={"Depth": "1"},
                content=b'<?xml version="1.0" encoding="utf-8"?>'
                b'<D:propfind xmlns:D="DAV:"><D:allprop/></D:propfind>',
            )
        except httpx.HTTPError as exc:
            raise DriverError(f"WebDAV 列目录失败：{exc}", kind="network") from exc
        if resp.status_code not in (200, 207):
            self._require_status(resp, "列目录", (200, 207))
        results: list[CloudFile] = []
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise DriverError("WebDAV 列目录响应不是合法 XML", kind="unknown") from exc
        for item in root.iter(_RESPONSE):
            href_el = item.find(_HREF)
            href = str(href_el.text or "").strip() if href_el is not None else ""
            entry_path = self._path_of(href)
            if entry_path == path:
                continue  # 自身
            name = entry_path.rsplit("/", 1)[-1]
            if not name:
                continue
            is_dir = False
            size = 0
            has_ok_propstat = False
            for propstat in item.findall(_PROPSTAT):
                status = propstat.findtext(_STATUS) or ""
                if " 200 " not in status:
                    # 非 200 的 propstat（404 缺失 / 403 无权限 / 500）不参与
                    # 解析——否则条目缺 resourcetype 与 getcontentlength
                    continue
                prop = propstat.find(_PROP)
                if prop is None:
                    continue
                has_ok_propstat = True
                if prop.find("{DAV:}resourcetype/{DAV:}collection") is not None:
                    is_dir = True
                size_el = prop.find("{DAV:}getcontentlength")
                if size_el is not None:
                    size_text = str(size_el.text or "").strip()
                    if size_text.isdigit():
                        size = int(size_text)
            if not has_ok_propstat:
                # 没有任何 200 propstat 的条目（如 403 无权限）属性全不可信 →
                # 不列出来（否则落成 is_dir=False、size=0 的幽灵文件，影响
                # uploader 的「保留大的」远端大小判断）
                continue
            rel_dir = parent_path.rstrip("/")
            results.append(
                CloudFile(
                    remote_id=entry_path,
                    path=entry_path,
                    name=name,
                    size=size,
                    is_dir=is_dir,
                    relative_dir=rel_dir or None,
                )
            )
        return results

    # -- UploadDriver 写能力 --

    async def upload_file(
        self,
        path: Path,
        parent_id: str,
        *,
        name: str | None = None,
        progress: Any = None,
    ) -> UploadResult:
        """PUT 上传文件到 ``parent_id`` 目录。

        先尝试 ``PUT``（PUT 天然幂等，覆盖同名文件）；若服务端拒绝（405），
        回退「DELETE + PUT」。

        ``progress`` 在流式发送的每一块产出时按已发出字节数递增回调
        （与 ``UploadDriver`` 契约一致）；传完后补一次 ``size`` 收尾。

        Raises:
            DriverError: 本地文件读取失败 / 网络错误 / 非 2xx 响应
                （401/403 → kind="auth"，404 → kind="not_found"）。
        """
        try:
            stat = path.stat()
        except OSError as exc:
            raise DriverError(f"读取本地文件失败：{path}（{exc}）") from exc

        size = stat.st_size
        file_name = name or path.name
        target = _normalize_dir(parent_id) + "/" + file_name
        url = _join_url(self._cred.url, target)

        try:
            resp = await self._get_client().put(url, content=_file_stream(path, progress))
        except httpx.HTTPError as exc:
            raise DriverError(f"WebDAV 上传失败：{exc}", kind="network") from exc

        if resp.status_code == 405:
            # 部分服务端不允许 PUT 覆盖——先删再传
            try:
                await self._get_client().delete(url)
            except httpx.HTTPError as exc:
                logger.debug("WebDAV 覆盖前 DELETE 失败（忽略）：%s", exc)
            try:
                resp = await self._get_client().put(url, content=_file_stream(path, progress))
            except httpx.HTTPError as exc:
                raise DriverError(f"WebDAV 上传失败：{exc}", kind="network") from exc

        self._require_status(resp, "上传", (200, 201, 204))
        if progress is not None:
            progress(size)

        return UploadResult(
            file_id=target,
            name=file_name,
            size=size,
            size_uploaded=size,
        )

    async def delete_file(self, file_id: str) -> None:
        """DELETE 云端文件（``file_id`` 是路径）。

        Raises:
            DriverError: 网络错误 / 非 2xx 响应（404 视为已删除，幂等成功）。
        """
        path = _normalize_dir(file_id)
        try:
            resp = await self._get_client().delete(_join_url(self._cred.url, path))
        except httpx.HTTPError as exc:
            raise DriverError(f"WebDAV 删除失败：{exc}", kind="network") from exc
        if resp.status_code == 404:
            return  # 已不存在 = 幂等成功
        self._require_status(resp, "删除", (200, 202, 204))

    async def create_dir(self, name: str, parent_id: str = "") -> tuple[str, bool]:
        """建一层目录（已存在则复用）。返回 ``(路径, 是否新建)``。

        ``name`` 只允许**一层目录名**：不能为空、不能含路径分隔符、
        不能是 ``.`` / ``..``（否则 MKCOL 会打到父目录本身或越出预期目录）。

        Raises:
            DriverError: 目录名非法（``kind="invalid"``）/ 网络错误 /
                非 2xx 响应（405 例外：目录已存在 → 复用）。
        """
        if not name or "/" in name or "\\" in name or name in (".", "..") or "\x00" in name:
            raise DriverError(f"WebDAV 目录名非法：{name!r}", kind="invalid")
        parent = _normalize_dir(parent_id)
        target = parent + "/" + name
        url = _join_url(self._cred.url, target)
        try:
            resp = await self._get_client().request("MKCOL", url)
        except httpx.HTTPError as exc:
            raise DriverError(f"WebDAV 建目录失败：{exc}", kind="network") from exc
        if resp.status_code in (200, 201, 204):
            return target, True
        if resp.status_code == 405:
            # RFC 4918：MKCOL 对已存在资源返回 405 → 复用
            return target, False
        self._require_status(resp, "建目录", (200, 201, 204, 405))
        return target, False

    async def list_entries(self, dir_id: str) -> dict[str, tuple[int, str]]:
        """列出目录里的**文件**（不含子目录）→ ``{名称: (大小, 路径)}``。"""
        entries: dict[str, tuple[int, str]] = {}
        for item in await self._list_entries(_normalize_dir(dir_id)):
            if not item.is_dir:
                entries[item.name] = (item.size, item.remote_id)
        return entries

    async def list_subdirs(self, dir_id: str) -> list[CloudFile]:
        """列出目录里的**子目录**（同名冲突检测用）。"""
        return [item for item in await self._list_entries(_normalize_dir(dir_id)) if item.is_dir]


def build_webdav_driver(
    credential: str | None, *, transport: httpx.AsyncBaseTransport | None = None
) -> WebdavDriver:
    """工厂函数：解密凭据并构造 WebDAV 驱动。"""
    cred = decode_webdav_credential(credential)
    return WebdavDriver(cred, transport=transport)
