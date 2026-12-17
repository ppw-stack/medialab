"""光鸭盘授权模块的测试（不联网）。

覆盖点：

- Device Code 扫码：取码 → 轮询 → 成功拿到凭据
- 轮询期间的 ``authorization_pending`` 不算失败
- 二维码是本地渲染的（内容 = ``verification_uri_complete``）
- 会话过期后仍能在保留期内读到结果（前端会多轮询一次）
"""

from __future__ import annotations

import secrets
import time
from typing import Any

import pytest
from app.adapters.drivers import guangya_auth as auth_module


@pytest.fixture(autouse=True)
def clear_sessions() -> None:
    auth_module.clear_all()
    yield
    auth_module.clear_all()


class TestStartSession:
    async def test_returns_qr_and_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            calls.append(url)
            return (
                {
                    "device_code": "DC-123",
                    "user_code": "UC-456",
                    "expires_in": 120,
                    "interval": 2,
                    "verification_uri_complete": "https://account.test/verify?x=1",
                }
            )

        monkeypatch.setattr(auth_module, "_post", _post)

        result = await auth_module.start_qr_session(device_id="dev-1")

        assert result.session_id
        assert result.qr_image_b64
        assert result.user_code == "UC-456"
        assert calls == ["https://account.guangyapan.com/v1/auth/device/code"]

    async def test_failure_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            return ({"code": 429, "msg": "请求过于频繁"})

        monkeypatch.setattr(auth_module, "_post", _post)

        with pytest.raises(auth_module.GuangyaAuthError) as exc:
            await auth_module.start_qr_session()
        assert exc.value.kind == "rate_limit"

    async def test_incomplete_response_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            return ({"device_code": "", "verification_uri_complete": ""})

        monkeypatch.setattr(auth_module, "_post", _post)

        with pytest.raises(auth_module.GuangyaAuthError):
            await auth_module.start_qr_session()


class TestPolling:
    async def test_pending_then_confirmed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """先 pending 再确认——最终拿到凭据。"""
        polls: list[int] = []

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            if url.endswith("/device/code"):
                return (
                    {
                        "device_code": "DC-1",
                        "user_code": "UC-1",
                        "verification_uri_complete": "https://account.test/v",
                    }
                )
            polls.append(1)
            if len(polls) < 2:
                return ({"error": "authorization_pending"})
            return (
                {
                    "access_token": "AT",
                    "refresh_token": "RT",
                    "expires_in": 7200,
                    "sub": "u-1",
                }
            )

        monkeypatch.setattr(auth_module, "_post", _post)
        # 缩短轮询间隔，测试跑得快
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None
        assert session.task is not None
        await session.task

        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "confirmed"
        assert status.credential is not None
        assert status.credential["access_token"] == "AT"
        assert status.credential["device_id"] == session.device_id
        assert status.credential["expires_at"] > 0

    async def test_result_survives_retirement(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """扫码成功后结果保留一段时间——前端会再轮询一次拿凭据。"""
        monkeypatch.setattr(auth_module, "_post", _post_confirmed)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None
        assert session.task is not None
        await session.task

        # 会话已从活跃表移出，但结果还在
        async with auth_module._LOCK:
            assert result.session_id not in auth_module._SESSIONS
            assert result.session_id in auth_module._FINISHED_SESSIONS

        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "confirmed"

    async def test_unknown_session_returns_none(self) -> None:
        assert await auth_module.get_qr_status("nope") is None

    async def test_stale_finished_sessions_pruned_on_retire(self) -> None:
        """终态会话过期后应在新会话结束时一并清理，避免无界增长。"""
        old = auth_module.QRSession(
            session_id="old",
            device_id="dev-1",
            device_code="dc-old",
            qr_image_b64="",
            kind="expired",
        )
        await auth_module._retire_session(old)
        async with auth_module._LOCK:
            auth_module._FINISHED_EXPIRY[old.session_id] = time.monotonic() - 1

        fresh = auth_module.QRSession(
            session_id="fresh",
            device_id="dev-2",
            device_code="dc-fresh",
            qr_image_b64="",
            kind="expired",
        )
        await auth_module._retire_session(fresh)

        async with auth_module._LOCK:
            assert old.session_id not in auth_module._FINISHED_SESSIONS
            assert old.session_id not in auth_module._FINISHED_EXPIRY
            assert fresh.session_id in auth_module._FINISHED_SESSIONS
            assert fresh.session_id in auth_module._FINISHED_EXPIRY


def _post_confirmed(url: str, payload: dict, headers: dict) -> dict[str, Any]:
    """立即确认的假响应。"""
    if url.endswith("/device/code"):
        return (
            {
                "device_code": "DC-1",
                "user_code": "UC-1",
                "verification_uri_complete": "https://account.test/v",
            }
        )
    return (
        {
            "access_token": "AT",
            "refresh_token": "RT",
            "expires_in": 7200,
        }
    )


class TestErrorMapping:
    def test_maps_rate_limit(self) -> None:
        kind, msg = auth_module._map_error({"code": 429, "msg": "频繁"})
        assert kind == "rate_limit"
        assert "429" in msg

    def test_maps_captcha(self) -> None:
        kind, _ = auth_module._map_error({"msg": "需要人机验证 captcha"})
        assert kind == "captcha_required"

    def test_maps_unknown(self) -> None:
        kind, _ = auth_module._map_error({"code": 101, "msg": "内部错误"})
        assert kind == "unknown"

    def test_maps_guangya_error_code_and_description(self) -> None:
        kind, msg = auth_module._map_error(
            {
                "error": "aborted",
                "error_code": 10,
                "error_description": "Your operation is too frequent, please try again later",
            }
        )
        assert kind == "rate_limit"
        assert "10" in msg
        assert "too frequent" in msg


class TestQrFixes:
    async def test_client_mode_uses_mac_client_id_header(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """客户端模式下 X-Client-Id 请求头必须与 body 的 CLIENT_ID_MAC 一致。"""
        from app.adapters.drivers.guangya_credential import CLIENT_ID_MAC

        seen_headers: list[dict[str, str]] = []

        def _post(url: str, payload: dict, headers: dict[str, str]) -> dict[str, Any]:
            seen_headers.append(dict(headers))
            if url.endswith("/device/code"):
                assert payload["client_id"] == CLIENT_ID_MAC
                return {
                    "device_code": "DC-MAC",
                    "user_code": "UC-MAC",
                    "expires_in": 120,
                    "verification_uri_complete": "https://account.test/v",
                }
            assert payload["client_id"] == CLIENT_ID_MAC
            return {
                "access_token": "AT-MAC",
                "refresh_token": "RT-MAC",
                "expires_in": 7200,
            }

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)

        result = await auth_module.start_qr_session(client_mode=True)
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        assert len(seen_headers) == 2
        assert all(h["X-Client-Id"] == CLIENT_ID_MAC for h in seen_headers)

    async def test_error_survives_retirement(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """扫码轮询出错后，终态应短暂保留供前端读到真实错误（不再 404）。"""

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-ERR",
                    "verification_uri_complete": "https://account.test/v",
                }
            return {
                "error": "access_denied",
                "error_code": 403,
                "error_description": "User denied authorization",
            }

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "error"
        assert status.error_kind == "unknown"
        assert status.error_msg is not None
        assert "User denied authorization" in status.error_msg

    async def test_expired_token_marks_expired_and_survives(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """服务端返回 expired_token 时标记为 expired 并保留结果。"""

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-EXP",
                    "verification_uri_complete": "https://account.test/v",
                }
            return {"error": "expired_token", "error_description": "Device code expired"}

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "expired"

    async def test_poll_timeout_marks_expired_and_survives(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """轮询超过 expires_in 自然超时时应标记 expired 并保留给前端读取。"""

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-TO",
                    "expires_in": 1,
                    "verification_uri_complete": "https://account.test/v",
                }
            return {"error": "authorization_pending"}

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.6)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "expired"

    async def test_transient_network_errors_retried_until_confirmed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """轮询遇到偶发瞬态错误（如 DNS 抖动）不应终止会话，且成功后重置连续计数。"""
        poll_seq: list[dict[str, Any] | Exception] = [
            auth_module.GuangyaAuthError(
                "请求失败：[Errno -3] Temporary failure in name resolution",
                transient=True,
            ),
            auth_module.GuangyaAuthError("请求失败：timed out", transient=True),
            {"error": "authorization_pending"},
            auth_module.GuangyaAuthError("请求失败：DNS jitter again", transient=True),
            auth_module.GuangyaAuthError("请求失败：DNS jitter 2", transient=True),
            {
                "access_token": "AT-RECOVERED",
                "refresh_token": "RT-RECOVERED",
                "expires_in": 7200,
                "sub": "u-ok",
            },
        ]
        idx = 0

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            nonlocal idx
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-TRANSIENT",
                    "verification_uri_complete": "https://account.test/v",
                }
            item = poll_seq[idx]
            idx += 1
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)
        monkeypatch.setattr(auth_module, "POLL_MAX_CONSECUTIVE_TRANSIENT_ERRORS", 3)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "confirmed"
        assert status.credential is not None
        assert status.credential["access_token"] == "AT-RECOVERED"
        assert idx == len(poll_seq)

    async def test_consecutive_transient_errors_reach_limit_marks_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """连续瞬态错误达到上限后应判终态 error，避免会话一直空转。"""
        poll_count = 0

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            nonlocal poll_count
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-FAIL-LIMIT",
                    "verification_uri_complete": "https://account.test/v",
                }
            poll_count += 1
            raise auth_module.GuangyaAuthError(
                "请求失败：[Errno -3] Temporary failure in name resolution",
                transient=True,
            )

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)
        monkeypatch.setattr(auth_module, "POLL_MAX_CONSECUTIVE_TRANSIENT_ERRORS", 3)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        assert poll_count == 3
        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "error"
        assert status.error_msg is not None
        assert "Temporary failure in name resolution" in status.error_msg

    async def test_non_transient_auth_error_fails_immediately(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """非瞬态异常不重试，立刻置为 error。"""
        poll_count = 0

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            nonlocal poll_count
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-NON-TRANSIENT",
                    "verification_uri_complete": "https://account.test/v",
                }
            poll_count += 1
            raise auth_module.GuangyaAuthError("响应格式异常", transient=False)

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)
        monkeypatch.setattr(auth_module, "POLL_MAX_CONSECUTIVE_TRANSIENT_ERRORS", 5)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        assert poll_count == 1
        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "error"
        assert status.error_msg == "响应格式异常"

    async def test_close_failure_still_retires_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """客户端关闭异常不能跳过会话退役，否则前端永远拿不到终态。"""

        def _post(url: str, payload: dict, headers: dict) -> dict[str, Any]:
            if url.endswith("/device/code"):
                return {
                    "device_code": "DC-CLOSE-FAIL",
                    "verification_uri_complete": "https://account.test/v",
                }
            return {
                "access_token": secrets.token_urlsafe(16),
                "refresh_token": secrets.token_urlsafe(16),
                "expires_in": 7200,
                "sub": "u-close",
            }

        class _CloseFailingClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def close(self) -> None:
                raise RuntimeError("close failed")

        monkeypatch.setattr(auth_module, "_post", _post)
        monkeypatch.setattr(auth_module, "POLL_INTERVAL_SEC", 0.01)
        monkeypatch.setattr(auth_module.httpx, "Client", _CloseFailingClient)

        result = await auth_module.start_qr_session()
        session = await auth_module._get_session(result.session_id)
        assert session is not None and session.task is not None
        await session.task

        assert result.session_id not in auth_module._SESSIONS
        status = await auth_module.get_qr_status(result.session_id)
        assert status is not None
        assert status.kind == "confirmed"

    def test_post_marks_network_and_5xx_as_transient(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """_post 遇到 httpx.HTTPError 和 5xx 非 JSON 响应应标记 transient=True，4xx 非 JSON 标记 False。"""
        import httpx

        def _raise_connect(*args: Any, **kwargs: Any) -> Any:
            raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")

        monkeypatch.setattr(httpx, "post", _raise_connect)
        with pytest.raises(auth_module.GuangyaAuthError) as exc_net:
            auth_module._post("https://account.test/v1/auth/token", {}, {})
        assert exc_net.value.transient is True

        req = httpx.Request("POST", "https://account.test/v1/auth/token")
        monkeypatch.setattr(
            httpx,
            "post",
            lambda *a, **kw: httpx.Response(502, text="Bad Gateway", request=req),
        )
        with pytest.raises(auth_module.GuangyaAuthError) as exc_502:
            auth_module._post("https://account.test/v1/auth/token", {}, {})
        assert exc_502.value.transient is True

        monkeypatch.setattr(
            httpx,
            "post",
            lambda *a, **kw: httpx.Response(400, text="Bad Request", request=req),
        )
        with pytest.raises(auth_module.GuangyaAuthError) as exc_400:
            auth_module._post("https://account.test/v1/auth/token", {}, {})
        assert exc_400.value.transient is False


class TestSmsAuth:
    async def test_send_then_verify_reuses_verification_id_and_device_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """短信登录：verify 阶段不得重复发短信，且必须复用同一次 device_id 与 verification_id。"""
        import sys
        import types

        events: list[tuple[str, Any]] = []

        class _FakeClient:
            def __init__(self, device_id: str | None = None) -> None:
                self.device_id = device_id or "fixed-dev-001"
                events.append(("init_client", self.device_id))

            def login_sms_init(self, phone: str) -> dict[str, Any]:
                events.append(("sms_init", phone))
                return {"captcha_token": "cap-tok-1"}

            def login_sms_send(self, phone: str, captcha_token: str) -> dict[str, Any]:
                events.append(("sms_send", (phone, captcha_token)))
                return {"verification_id": "ver-id-999"}

            def login_sms_verify(self, verification_id: str, code: str) -> dict[str, Any]:
                events.append(("sms_verify", (verification_id, code)))
                if code != "123456":
                    return {"error": "invalid_code", "error_description": "验证码错误"}
                return {"verification_token": "ver-tok-777"}

            def login_sms_signin(
                self, code: str, verification_token: str, phone: str, captcha_token: str
            ) -> dict[str, Any]:
                events.append(("sms_signin", (code, verification_token, phone, captcha_token)))
                return {
                    "access_token": "AT-SMS",
                    "refresh_token": "RT-SMS",
                    "expires_in": 7200,
                    "sub": "u-sms",
                }

            def close(self) -> None:
                pass

        fake_mod = types.ModuleType("guangyaclient")
        fake_mod.GuangyaClient = _FakeClient  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "guangyaclient", fake_mod)

        sent = await auth_module.send_sms_code("+86 13800138000")
        assert sent.captcha_token == "cap-tok-1"
        assert sent.captcha_url == ""

        # 验证码输错：报错但不销毁会话，允许重试
        with pytest.raises(auth_module.GuangyaAuthError, match="验证码错误"):
            await auth_module.verify_sms_code("+86 13800138000", "000000", "cap-tok-1")

        # 重试正确验证码：成功且只发过一次短信
        cred = await auth_module.verify_sms_code("+86 13800138000", "123456", "cap-tok-1")
        assert cred["access_token"] == "AT-SMS"
        assert cred["refresh_token"] == "RT-SMS"
        assert cred["device_id"] == "fixed-dev-001"

        send_calls = [e for e in events if e[0] == "sms_send"]
        assert len(send_calls) == 1
        client_devices = [e[1] for e in events if e[0] == "init_client"]
        assert client_devices == ["fixed-dev-001", "fixed-dev-001", "fixed-dev-001"]

        # 成功后会话已消费，二次调用应提示过期
        with pytest.raises(auth_module.GuangyaAuthError, match="已过期"):
            await auth_module.verify_sms_code("+86 13800138000", "123456", "cap-tok-1")

    async def test_sms_session_destroyed_after_max_failed_attempts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """同一短信会话失败达到上限后销毁，后续校验不再打上游，要求重新发送验证码。"""
        import sys
        import types

        verify_calls: list[str] = []

        class _FakeClient:
            def __init__(self, device_id: str | None = None) -> None:
                self.device_id = device_id or "fixed-dev-002"

            def login_sms_init(self, phone: str) -> dict[str, Any]:
                return {"captcha_token": "cap-fail"}

            def login_sms_send(self, phone: str, captcha_token: str) -> dict[str, Any]:
                return {"verification_id": "ver-fail"}

            def login_sms_verify(self, verification_id: str, code: str) -> dict[str, Any]:
                verify_calls.append(code)
                return {"error": "invalid_code", "error_description": "验证码错误"}

            def close(self) -> None:
                pass

        fake_mod = types.ModuleType("guangyaclient")
        fake_mod.GuangyaClient = _FakeClient  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "guangyaclient", fake_mod)

        sent = await auth_module.send_sms_code("+86 13800138000")

        for _ in range(auth_module.SMS_MAX_FAILED_ATTEMPTS):
            with pytest.raises(auth_module.GuangyaAuthError, match="验证码错误"):
                await auth_module.verify_sms_code("+86 13800138000", "000000", sent.captcha_token)

        assert len(verify_calls) == auth_module.SMS_MAX_FAILED_ATTEMPTS
        async with auth_module._LOCK:
            assert sent.captcha_token not in auth_module._SMS_SESSIONS

        with pytest.raises(auth_module.GuangyaAuthError, match="重新发送验证码"):
            await auth_module.verify_sms_code("+86 13800138000", "123456", sent.captcha_token)
        assert len(verify_calls) == auth_module.SMS_MAX_FAILED_ATTEMPTS

    async def test_send_sms_returns_captcha_url_without_raising(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """服务端要求人机验证时返回 captcha_url，不再抛 502。"""
        import sys
        import types

        class _FakeClient:
            def __init__(self, device_id: str | None = None) -> None:
                self.device_id = device_id or "dev-cap"

            def login_sms_init(self, phone: str) -> dict[str, Any]:
                return {"url": "https://account.guangyapan.com/captcha?id=1"}

            def close(self) -> None:
                pass

        fake_mod = types.ModuleType("guangyaclient")
        fake_mod.GuangyaClient = _FakeClient  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "guangyaclient", fake_mod)

        res = await auth_module.send_sms_code("+86 13800138000")
        assert res.captcha_url == "https://account.guangyapan.com/captcha?id=1"
        assert res.captcha_token == ""

    async def test_send_sms_surfaces_upstream_rate_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """上游返回频控错误时透传 error_description。"""
        import sys
        import types

        class _FakeClient:
            def __init__(self, device_id: str | None = None) -> None:
                self.device_id = device_id or "dev-rl"

            def login_sms_init(self, phone: str) -> dict[str, Any]:
                return {
                    "error": "aborted",
                    "error_code": 10,
                    "error_description": "Your operation is too frequent, please try again later",
                }

            def close(self) -> None:
                pass

        fake_mod = types.ModuleType("guangyaclient")
        fake_mod.GuangyaClient = _FakeClient  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "guangyaclient", fake_mod)

        with pytest.raises(auth_module.GuangyaAuthError) as exc:
            await auth_module.send_sms_code("+86 13800138000")
        assert exc.value.kind == "rate_limit"
        assert "too frequent" in str(exc.value)
