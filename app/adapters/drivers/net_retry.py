"""光鸭驱动的瞬态网络错误判定与重试（驱动 / 上传器共用）。

**为什么需要它**（2026-12-19 生产实测）：容器内嵌 DNS（Docker
``127.0.0.11`` → 上游 ``114.114.114.114 / 8.8.8.8``）偶发解析失败
``[Errno -3] Temporary failure in name resolution``。同一天生产日志
61 条命中：``fs_files`` 扫描失败、``download_url`` 中转失败、OSS 上传
失败（整个文件报废）、附件换直链失败、站点优惠判定失败。

这些错误是**瞬态**的（下一秒重试往往就通），但光鸭的底层通道
（``guangya.py:_call`` / ``guangya_upload.py:_call_oss`` / 直链 httpx
调用）此前只有 401 兜底——网络异常一律直接抛 ``DriverError``，一次
DNS 抖动就让整个文件 / 整轮扫描失败。

**判定范围刻意收窄**：只认「**连接还没建立**」的错误——DNS 解析
失败（``socket.gaierror``）、``httpx.ConnectError`` / ``ConnectTimeout`` /
``PoolTimeout``、以及连接建立阶段的 ``OSError``（``EAI_AGAIN`` /
``ENETUNREACH`` / ``EHOSTUNREACH`` / ``ECONNREFUSED`` / ``ETIMEDOUT``）。

这类错误意味着请求**根本没有发出去**，重试不会造成重复副作用
（``upload_token`` 不会建出第二个任务、``fs_create_dir`` 不会重复建
目录），所以业务接口与 OSS 上传可以共用同一套重试。

**不重试**：``httpx.ReadTimeout`` / ``RemoteProtocolError``（读响应
阶段出错 → 请求可能已被服务端处理，业务接口重试可能重复建任务）、
业务错误码、HTTP 4xx/5xx（响应已经到达）。OSS 的 PUT 本身幂等，
将来若要给 OSS 单独放宽，走同一个判定函数的参数扩展即可。

**退避与次数**：与附件下载（``app/services/attachments.py``）同口径
——4 次尝试（1 次 + 3 次重试），退避 5 / 10 / 15 秒。2026-11-12 生产
实测：1~2 秒的退避跨不过 DNS 抖动窗口，5/10/15 秒后重试大多能成。
"""

from __future__ import annotations

import asyncio
import errno
import socket
from collections.abc import Awaitable, Callable

import httpx

from app.core.logging import get_logger

logger = get_logger(__name__)

#: 瞬态网络错误的重试退避（秒）——长度 = 重试次数（总尝试 = len + 1）
#:
#: 与附件下载的 ``DEFAULT_MAX_RETRIES=4`` / ``RETRY_BACKOFF_SEC=5.0`` 同口径。
TRANSIENT_RETRY_DELAYS: tuple[float, ...] = (5.0, 10.0, 15.0)

#: 视为瞬态（连接建立阶段失败）的 ``OSError`` errno
_TRANSIENT_ERRNOS: frozenset[int] = frozenset(
    code
    for code in (
        getattr(errno, "EAI_AGAIN", None),
        getattr(socket, "EAI_AGAIN", None),
        getattr(errno, "EAI_FAIL", None),
        getattr(socket, "EAI_FAIL", None),
        getattr(errno, "ENETUNREACH", None),
        getattr(errno, "EHOSTUNREACH", None),
        getattr(errno, "ECONNREFUSED", None),
        getattr(errno, "ETIMEDOUT", None),
    )
    if isinstance(code, int)
)

#: 异常文案兜底——有些库会丢掉异常链（cause）只留字符串
_TRANSIENT_MARKERS: tuple[str, ...] = (
    "Temporary failure in name resolution",
    "Name or service not known",
    "nodename nor servname provided",
    "getaddrinfo failed",
)

#: 视为瞬态的 httpx 连接建立类异常
_TRANSIENT_HTTPX_TYPES: tuple[type[BaseException], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)


def is_transient_network_error(exc: BaseException) -> bool:
    """异常及其异常链里是否有「连接尚未建立」类瞬态网络错误。

    沿 ``__cause__`` / ``__context__`` 向下走（``httpx.ConnectError`` 会把
    底层 ``httpcore.ConnectError`` / ``socket.gaierror`` 挂在链上），
    同时兜底匹配异常文案（部分封装会抹掉异常链）。

    Args:
        exc: 捕获到的原始异常（**不要**先包成 :class:`DriverError` 再传——
            包装后类型信息就丢了，虽然文案兜底大多仍能命中）。

    Returns:
        bool: True = 瞬态，可以安全重试。
    """
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if _is_transient_one(current):
            return True
        for linked in (
            getattr(current, "__cause__", None),
            getattr(current, "__context__", None),
        ):
            if isinstance(linked, BaseException) and id(linked) not in seen:
                stack.append(linked)
    return False


def _is_transient_one(exc: BaseException) -> bool:
    """单个异常本身是不是瞬态连接失败。"""
    if isinstance(exc, socket.gaierror):
        return True
    if isinstance(exc, _TRANSIENT_HTTPX_TYPES):
        return True
    if isinstance(exc, OSError) and exc.errno in _TRANSIENT_ERRNOS:
        return True
    text = str(exc)
    return any(marker in text for marker in _TRANSIENT_MARKERS)


async def retry_on_transient_network_error[T](
    call: Callable[[], Awaitable[T]],
    *,
    label: str,
    delays: tuple[float, ...] | None = None,
) -> T:
    """调用 ``call()``，遇瞬态网络错误按 ``delays`` 退避重试。

    Args:
        call: 一次尝试（**每次重试都会重新调用**——调用方把限速、线程池
            调用都放进去，保证重试也走限速）。
        label: 日志标签（如 ``光鸭接口 fs_files`` / ``光鸭 OSS oss_request``）。
        delays: 重试退避序列，长度 = 重试次数；总尝试 = ``len(delays) + 1``。
            默认用模块级 :data:`TRANSIENT_RETRY_DELAYS`（运行时读取，方便
            测试 monkeypatch）。

    Returns:
        ``call()`` 的返回值。

    Raises:
        Exception: 非瞬态错误立即原样抛出；瞬态错误用完重试次数后原样抛出
            最后一次的异常（调用方负责包装成 :class:`DriverError`）。
    """
    retry_delays = TRANSIENT_RETRY_DELAYS if delays is None else delays
    attempt = 0
    while True:
        try:
            return await call()
        except Exception as exc:
            if attempt >= len(retry_delays) or not is_transient_network_error(exc):
                raise
            delay = retry_delays[attempt]
            attempt += 1
            logger.warning(
                "%s 遇瞬态网络错误（第 %d/%d 次尝试），%.0fs 后重试：%s",
                label,
                attempt,
                len(retry_delays) + 1,
                delay,
                exc,
            )
            await asyncio.sleep(delay)


__all__ = [
    "TRANSIENT_RETRY_DELAYS",
    "is_transient_network_error",
    "retry_on_transient_network_error",
]
