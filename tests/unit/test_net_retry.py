"""光鸭瞬态网络错误判定与重试的单元测试。

覆盖 2026-12-19 生产实测的 DNS 抖动场景：``[Errno -3] Temporary failure
in name resolution``（容器内嵌 DNS ``127.0.0.11`` 偶发解析失败）。
"""

from __future__ import annotations

import socket

import httpx
import pytest
from app.adapters.drivers import net_retry


def _gaierror() -> socket.gaierror:
    """造一个 Linux 形态的 DNS 解析失败（容器里看到的那个）。"""
    return socket.gaierror(-3, "Temporary failure in name resolution")


class TestIsTransientNetworkError:
    def test_gaierror_is_transient(self) -> None:
        assert net_retry.is_transient_network_error(_gaierror()) is True

    def test_httpx_connect_error_is_transient(self) -> None:
        exc = httpx.ConnectError("[Errno -3] Temporary failure in name resolution")
        assert net_retry.is_transient_network_error(exc) is True

    def test_httpx_connect_timeout_is_transient(self) -> None:
        assert net_retry.is_transient_network_error(httpx.ConnectTimeout("t")) is True

    def test_httpx_pool_timeout_is_transient(self) -> None:
        assert net_retry.is_transient_network_error(httpx.PoolTimeout("t")) is True

    def test_connect_error_with_gaierror_cause(self) -> None:
        """httpx 把底层 gaierror 挂在 exception 链上（__cause__/__context__）。"""
        top = httpx.ConnectError("ConnectError")
        top.__cause__ = _gaierror()
        assert net_retry.is_transient_network_error(top) is True

    def test_wrapped_in_plain_exception(self) -> None:
        """即使被其它异常包了一层，沿链也能认出来。"""
        wrapped = RuntimeError("boom")
        wrapped.__cause__ = _gaierror()
        assert net_retry.is_transient_network_error(wrapped) is True

    def test_marker_fallback_when_chain_lost(self) -> None:
        """异常链被抹掉、只剩文案时也能识别。"""
        exc = RuntimeError("[Errno -3] Temporary failure in name resolution")
        assert net_retry.is_transient_network_error(exc) is True

    def test_macos_gaierror_message_marker(self) -> None:
        exc = RuntimeError(
            "[Errno 8] nodename nor servname provided, or not known"
        )
        assert net_retry.is_transient_network_error(exc) is True

    def test_http_status_error_is_not_transient(self) -> None:
        request = httpx.Request("POST", "https://api.test/x")
        response = httpx.Response(401, request=request)
        exc = httpx.HTTPStatusError("401", request=request, response=response)
        assert net_retry.is_transient_network_error(exc) is False

    def test_read_timeout_is_not_transient(self) -> None:
        """读超时 = 请求已发出，业务接口重试可能重复副作用 → 不重试。"""
        assert net_retry.is_transient_network_error(httpx.ReadTimeout("t")) is False

    def test_remote_protocol_error_is_not_transient(self) -> None:
        assert (
            net_retry.is_transient_network_error(
                httpx.RemoteProtocolError("Server disconnected")
            )
            is False
        )

    def test_plain_business_error_is_not_transient(self) -> None:
        assert net_retry.is_transient_network_error(RuntimeError("boom")) is False

    def test_os_error_connection_reset_is_not_transient(self) -> None:
        import errno

        exc = OSError(errno.ECONNRESET, "Connection reset by peer")
        assert net_retry.is_transient_network_error(exc) is False

    def test_os_error_network_unreachable_is_transient(self) -> None:
        import errno

        exc = OSError(errno.ENETUNREACH, "Network is unreachable")
        assert net_retry.is_transient_network_error(exc) is True

    def test_self_referencing_chain_does_not_loop(self) -> None:
        exc = RuntimeError("boom")
        exc.__cause__ = exc
        assert net_retry.is_transient_network_error(exc) is False


class TestRetryOnTransientNetworkError:
    async def test_retries_then_succeeds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(net_retry, "TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0))
        calls = 0

        async def call() -> str:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise _gaierror()
            return "ok"

        assert await net_retry.retry_on_transient_network_error(call, label="t") == "ok"
        assert calls == 3

    async def test_gives_up_after_delays(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(net_retry, "TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0))
        calls = 0

        async def call() -> str:
            nonlocal calls
            calls += 1
            raise _gaierror()

        with pytest.raises(socket.gaierror):
            await net_retry.retry_on_transient_network_error(call, label="t")
        assert calls == 4  # 1 次 + 3 次重试

    async def test_non_transient_error_is_raised_immediately(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(net_retry, "TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0))
        calls = 0

        async def call() -> str:
            nonlocal calls
            calls += 1
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            await net_retry.retry_on_transient_network_error(call, label="t")
        assert calls == 1

    async def test_sleeps_with_configured_delays(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        slept: list[float] = []

        async def fake_sleep(delay: float) -> None:
            slept.append(delay)

        # 给 net_retry 一个代理 asyncio 对象——直接改 asyncio.sleep 是改全局
        import types

        proxy = types.ModuleType("asyncio")
        proxy.__dict__.update(vars(net_retry.asyncio))
        proxy.sleep = fake_sleep  # type: ignore[attr-defined]
        monkeypatch.setattr(net_retry, "asyncio", proxy)
        monkeypatch.setattr(net_retry, "TRANSIENT_RETRY_DELAYS", (5.0, 10.0))

        async def call() -> str:
            raise _gaierror()

        with pytest.raises(socket.gaierror):
            await net_retry.retry_on_transient_network_error(call, label="t")
        assert slept == [5.0, 10.0]

    async def test_default_delays_have_three_retries(self) -> None:
        """默认重试 3 次（conftest 把数值压成 0，但次数不变）。"""
        assert len(net_retry.TRANSIENT_RETRY_DELAYS) == 3
