"""光鸭盘登录（扫码 + 短信验证码）。

**用的不是官方 OpenAPI**，而是光鸭 Web 端自己的接口
（``account.guangyapan.com``）。原因（实测 2026-10-27）：

- 官方 OpenAPI 要求 ``client_id`` / ``project_id`` / ``sign_secret``
  三件套，还要报备服务器出口 IP（否则 ``code=111``）
- 而 Web 端用的 ``client_id`` 是光鸭**官方自己**的固定值
  （``aMe-8VSlkrbQXpUR``），实测可直接拿到 device_code
- 官方那套域名对未注册的 client_id 返回 ``client_id not registered``

两种登录方式：

1. **Device Code 扫码**（:func:`start_qr_session`）。
   服务端直接给 ``verification_uri_complete``，本地渲染二维码即可
   （不需要自己拼 canonical URL）。
2. **短信验证码**（:func:`send_sms_code` / :func:`verify_sms_code`）——
   四步：``captcha/init`` → ``verification`` → ``verification/verify``
   → ``signin``。

两种方式最终都拿到 ``access_token`` + ``refresh_token``，落盘格式一致。
"""

from __future__ import annotations

import asyncio
import base64
import contextvars
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from app.adapters.drivers.guangya_credential import (
    CLIENT_ID_MAC,
    CLIENT_ID_WEB,
    CLIENT_SCOPE,
)
from app.adapters.drivers.qr_render import render_qr_png
from app.core.logging import get_logger

logger = get_logger(__name__)

#: 账号域名（登录 / 刷新 Token）
DEFAULT_ACCOUNT_BASE_URL = "https://account.guangyapan.com"

#: 光鸭 Web 端的 client_id（官方固定值，不是用户申请的）
DEFAULT_CLIENT_ID = CLIENT_ID_WEB

#: Web 登录用的 scope（不含 ``offline``）
WEB_SCOPE = "user"

#: 轮询间隔（秒）——服务端返回的 interval 优先
POLL_INTERVAL_SEC = 2
#: 扫码会话超时（秒）
POLL_TIMEOUT_SEC = 180
#: 轮询期间允许的连续瞬态网络错误次数（DNS 抖动 / 超时 / 5xx）
#: 达到此上限才把会话判为终态 ``error``，单次抖动不杀会话。
POLL_MAX_CONSECUTIVE_TRANSIENT_ERRORS = 5

#: 扫码成功后结果保留时长（秒）
#:
#: 前端扫码结束（成功 / 过期 / 失败）后还会再轮询一次才能拿到终态——
#: 若此时会话已被清理，前端会拿到 404，把真实结果误显示成「二维码过期」。
RESULT_TTL_SEC = 120

#: 短信验证码会话保留时长（秒）——保存 ``verification_id`` 与 ``device_id``，
#: 供第二步校验复用（绝不在校验阶段重复调用 ``login_sms_send``）。
SMS_SESSION_TTL_SEC = 600

#: 同一短信会话允许的失败校验次数上限（达到后销毁会话，要求重新发送验证码）。
SMS_MAX_FAILED_ATTEMPTS = 5

QRSessionKind = Literal["waiting", "scanned", "confirmed", "expired", "error"]
QRErrorKind = Literal["rate_limit", "captcha_required", "unknown"]


class GuangyaAuthError(RuntimeError):
    """光鸭授权失败。

    Attributes:
        kind: 错误分类（``rate_limit`` / ``captcha_required`` / ``unknown``）。
        transient: 是否为瞬态网络/网关错误（如 DNS 抖动、超时、5xx），
            轮询场景下可容错重试。
    """

    def __init__(
        self, message: str, *, kind: str = "unknown", transient: bool = False
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.transient = transient


@dataclass
class QRSession:
    """一个扫码会话。"""

    session_id: str
    device_id: str
    device_code: str
    qr_image_b64: str
    kind: QRSessionKind = "waiting"
    error_kind: QRErrorKind | None = None
    error_msg: str | None = None
    #: 本次会话用的 client_id（决定签发 token 的 ``aud``）
    client_id: str = DEFAULT_CLIENT_ID
    #: 本次会话用的 scope
    scope: str = WEB_SCOPE
    #: 是否「客户端身份」登录（``aud = CLIENT_ID_MAC``）
    client_mode: bool = False
    #: 服务端声明的二维码有效期（秒）；超时后标记为 ``expired``
    expires_in: int = POLL_TIMEOUT_SEC
    #: 授权成功后拿到的凭据
    credential: dict[str, Any] | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)


@dataclass
class _SmsSession:
    """一次短信发送会话（供校验阶段复用 ``verification_id`` 与 ``device_id``）。"""

    phone_number: str
    captcha_token: str
    verification_id: str
    device_id: str
    expires_at: float
    #: 当前会话累计的校验失败次数（达到 :data:`SMS_MAX_FAILED_ATTEMPTS` 即销毁）
    failed_attempts: int = 0


@dataclass
class QRStartResult:
    """扫码启动结果。"""

    qr_image_b64: str
    session_id: str
    #: 用户码（部分平台需要手动输入）
    user_code: str = ""


@dataclass
class QRStatusResult:
    """扫码状态查询结果。"""

    kind: QRSessionKind
    #: 本次会话是否客户端身份登录（决定凭据落哪一层）
    client_mode: bool = False
    credential: dict[str, Any] | None = None
    error_kind: QRErrorKind | None = None
    error_msg: str | None = None


_SESSIONS: dict[str, QRSession] = {}
_FINISHED_SESSIONS: dict[str, QRSession] = {}
_FINISHED_EXPIRY: dict[str, float] = {}
_SMS_SESSIONS: dict[str, _SmsSession] = {}
_LOCK = asyncio.Lock()
#: 扫码轮询协程内复用的 HTTP 客户端（保活连接，避免每 2s 重复 DNS 解析）
_POLL_HTTP_CLIENT: contextvars.ContextVar[httpx.Client | None] = contextvars.ContextVar(
    "_POLL_HTTP_CLIENT", default=None
)


def _client_id() -> str:
    """取 client_id（配置优先，兜底为光鸭 Web 端的固定值）。"""
    from app.core.config import get_settings

    return get_settings().guangya_client_id.strip() or DEFAULT_CLIENT_ID


def _account_base_url() -> str:
    """取账号域名（配置优先）。"""
    from app.core.config import get_settings

    return (
        get_settings().guangya_account_base_url.strip().rstrip("/")
        or DEFAULT_ACCOUNT_BASE_URL
    )


def _account_headers(device_id: str, *, client_id: str | None = None) -> dict[str, str]:
    """账号域名的请求头。

    实测只需要 ``X-Client-Id`` + ``X-Device-Id``（服务端不校验其余头）。
    客户端模式下 ``X-Client-Id`` 需与请求体 ``client_id`` 一致。
    """
    return {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "X-Client-Id": client_id or _client_id(),
        "X-Device-Id": device_id,
    }


def _map_error(payload: dict[str, Any]) -> tuple[QRErrorKind, str]:
    """把服务端的错误响应归类（兼容 ``code/msg`` 与 ``error_code/error_description``）。"""
    code = payload.get("code")
    if code is None:
        code = payload.get("error_code")
    msg = str(
        payload.get("msg")
        or payload.get("error_description")
        or payload.get("message")
        or payload.get("error")
        or ""
    )
    text = f"{code}: {msg}" if code is not None else msg
    low = msg.lower()
    if (
        code in (10, 429, 4050)
        or "频繁" in msg
        or "too many" in low
        or "too frequent" in low
    ):
        return "rate_limit", text[:200]
    if "captcha" in str(payload).lower() or "验证" in msg:
        return "captcha_required", text[:200]
    return "unknown", text[:200]


def _as_error_kind(kind: str) -> QRErrorKind:
    """把任意字符串收敛成合法的 :data:`QRErrorKind`。"""
    if kind in ("rate_limit", "captcha_required", "unknown"):
        return kind  # type: ignore[return-value]
    return "unknown"


def _post(url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    """POST 一个 JSON 接口，返回解析后的 dict。

    Raises:
        GuangyaAuthError: 网络错误（``transient=True``）/ 响应不是 JSON。
    """
    client = _POLL_HTTP_CLIENT.get()
    try:
        if client is not None:
            response = client.post(url, json=payload, headers=headers, timeout=20.0)
        else:
            response = httpx.post(url, json=payload, headers=headers, timeout=20.0)
    except httpx.HTTPError as exc:
        raise GuangyaAuthError(f"请求失败：{exc}", transient=True) from exc

    try:
        data = response.json()
    except ValueError as exc:
        raise GuangyaAuthError(
            f"响应不是 JSON（HTTP {response.status_code}）：{response.text[:200]}",
            transient=response.status_code >= 500 or response.status_code == 429,
        ) from exc
    if not isinstance(data, dict):
        raise GuangyaAuthError("响应格式异常")
    return data


def _extract_tokens(payload: dict[str, Any]) -> dict[str, Any] | None:
    """从 token 响应里抽出凭据字段（没有就返回 None）。"""
    access = payload.get("access_token")
    if not access:
        return None
    expires_in = payload.get("expires_in")
    expires_at = int(time.time()) + int(expires_in) if expires_in else 0
    return {
        "access_token": str(access),
        "refresh_token": str(payload.get("refresh_token") or ""),
        "expires_at": expires_at,
        "sub": str(payload.get("sub") or ""),
    }


async def start_qr_session(
    device_id: str | None = None,
    *,
    client_mode: bool = False,
    client_id: str = "",
) -> QRStartResult:
    """启动扫码会话。

    Args:
        device_id: 设备标识。不传则新生成一个（32 位 hex）。
        client_mode: ``True`` = 用**客户端 client_id** 申领，签发出的
            token ``aud = CLIENT_ID_MAC``（能取非会员大文件直链），
            scope 带 ``offline``（因此有 ``refresh_token`` 可自续期）。
        client_id: 覆盖 client_id（默认按 ``client_mode`` 取值）。

    Returns:
        二维码（base64 PNG）与会话 id。

    Raises:
        GuangyaAuthError: 取码失败（限流 / 其它）。
    """
    device = device_id or secrets.token_hex(16)
    cid = client_id or (CLIENT_ID_MAC if client_mode else _client_id())
    scope = CLIENT_SCOPE if client_mode else WEB_SCOPE
    url = f"{_account_base_url()}/v1/auth/device/code"
    payload = {"scope": scope, "client_id": cid}

    data = await asyncio.to_thread(
        _post, url, payload, _account_headers(device, client_id=cid)
    )
    if data.get("error") or (data.get("code") not in (None, 0)):
        kind, msg = _map_error(data)
        raise GuangyaAuthError(f"获取二维码失败：{msg}", kind=kind)

    device_code = str(data.get("device_code") or "")
    scan_url = str(data.get("verification_uri_complete") or "")
    if not device_code or not scan_url:
        raise GuangyaAuthError("光鸭返回的扫码信息不完整")

    raw_expires = data.get("expires_in")
    expires_in = (
        min(int(raw_expires), POLL_TIMEOUT_SEC)
        if isinstance(raw_expires, int | float) and raw_expires > 0
        else POLL_TIMEOUT_SEC
    )

    png = await asyncio.to_thread(render_qr_png, scan_url)
    qr_b64 = base64.b64encode(png).decode("ascii")

    session = QRSession(
        session_id=secrets.token_urlsafe(16),
        device_id=device,
        device_code=device_code,
        qr_image_b64=qr_b64,
        client_id=cid,
        scope=scope,
        client_mode=client_mode,
        expires_in=expires_in,
    )
    async with _LOCK:
        _SESSIONS[session.session_id] = session

    session.task = asyncio.create_task(_run_qr_session(session))
    logger.info("光鸭扫码会话已启动：%s device_id=%s", session.session_id, device)
    return QRStartResult(
        qr_image_b64=qr_b64,
        session_id=session.session_id,
        user_code=str(data.get("user_code") or ""),
    )


async def _run_qr_session(session: QRSession) -> None:
    """后台轮询扫码状态。"""
    elapsed: float = 0.0
    timeout = float(session.expires_in)
    consecutive_transient_errors = 0
    client = httpx.Client(timeout=20.0)
    client_token = _POLL_HTTP_CLIENT.set(client)
    try:
        while elapsed < timeout:
            await asyncio.sleep(POLL_INTERVAL_SEC)
            elapsed += POLL_INTERVAL_SEC
            try:
                payload = await asyncio.to_thread(_poll_token, session)
            except GuangyaAuthError as exc:
                if exc.transient:
                    consecutive_transient_errors += 1
                    if consecutive_transient_errors < POLL_MAX_CONSECUTIVE_TRANSIENT_ERRORS:
                        logger.warning(
                            "光鸭扫码轮询瞬态失败（%d/%d），继续重试：%s",
                            consecutive_transient_errors,
                            POLL_MAX_CONSECUTIVE_TRANSIENT_ERRORS,
                            exc,
                        )
                        continue
                session.kind = "error"
                session.error_kind = _as_error_kind(exc.kind)
                session.error_msg = str(exc)
                logger.warning("光鸭扫码轮询失败：%s", exc)
                return

            consecutive_transient_errors = 0
            error = str(payload.get("error") or "")
            if error in ("authorization_pending", "slow_down"):
                continue
            if error == "expired_token":
                session.kind = "expired"
                session.error_msg = "二维码已过期，请重新获取"
                logger.info("光鸭扫码二维码已过期：%s", session.session_id)
                return
            if error:
                kind, msg = _map_error(payload)
                session.kind = "error"
                session.error_kind = kind
                session.error_msg = msg
                logger.warning("光鸭扫码失败：%s", msg)
                return
            cred = _extract_tokens(payload)
            if cred is None:
                continue
            cred["device_id"] = session.device_id
            cred["client_id"] = session.client_id
            cred["client_mode"] = session.client_mode
            session.credential = cred
            session.kind = "confirmed"
            logger.info("光鸭扫码成功：%s", session.session_id)
            return

        session.kind = "expired"
        session.error_msg = "二维码已过期，请重新获取"
        logger.info("光鸭扫码超时过期：%s", session.session_id)
    except asyncio.CancelledError:
        raise
    finally:
        _POLL_HTTP_CLIENT.reset(client_token)
        # 终态（成功 / 过期 / 失败）都要移出活跃表并短暂保留在
        # ``_FINISHED_SESSIONS`` 里，供前端下一次轮询拿到真实状态与错误信息。
        # 先退役会话再关客户端：关闭失败不能跳过退役，否则前端永远拿不到终态。
        try:
            await _retire_session(session)
        finally:
            try:
                await asyncio.to_thread(client.close)
            except Exception:
                logger.warning("关闭光鸭轮询 HTTP 客户端失败", exc_info=True)


def _poll_token(session: QRSession) -> dict[str, Any]:
    """轮询一次 token（同步）。

    ``client_id`` 必须与取码时一致——服务端按它决定 token 的 ``aud``。
    """
    url = f"{_account_base_url()}/v1/auth/token"
    payload = {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "device_code": session.device_code,
        "client_id": session.client_id,
    }
    return _post(
        url,
        payload,
        _account_headers(session.device_id, client_id=session.client_id),
    )


async def get_qr_status(session_id: str) -> QRStatusResult | None:
    """查询扫码状态。"""
    session = await _get_session(session_id)
    if session is None:
        return None
    return QRStatusResult(
        kind=session.kind,
        client_mode=session.client_mode,
        credential=session.credential,
        error_kind=session.error_kind,
        error_msg=session.error_msg,
    )


async def _get_session(session_id: str) -> QRSession | None:
    """取会话（含已完成会话的保留期处理）。"""
    async with _LOCK:
        session = _SESSIONS.get(session_id)
        if session is not None:
            return session
        session = _FINISHED_SESSIONS.get(session_id)
        if session is None:
            return None
        expiry = _FINISHED_EXPIRY.get(session_id, 0.0)
        if time.monotonic() > expiry:
            _FINISHED_SESSIONS.pop(session_id, None)
            _FINISHED_EXPIRY.pop(session_id, None)
            return None
        return session


async def _retire_session(session: QRSession) -> None:
    """把会话移出活跃表，终态保留一段时间（见 :data:`RESULT_TTL_SEC`）。

    前端在会话结束（成功 / 过期 / 失败）后还会再轮询一次才能拿到终态；
    立刻删掉会让它拿到 404，既可能把「登录成功」误显示成「二维码过期」，
    也会把真实失败原因吞掉。
    """
    async with _LOCK:
        now = time.monotonic()
        # 清理已过保留期的终态会话：前端拿到终态后不再轮询，惰性删除
        # 永远等不到下一个查询，长期运行会无界增长。
        stale = [k for k, exp in _FINISHED_EXPIRY.items() if now > exp]
        for k in stale:
            _FINISHED_SESSIONS.pop(k, None)
            _FINISHED_EXPIRY.pop(k, None)
        _SESSIONS.pop(session.session_id, None)
        if session.kind in ("confirmed", "expired", "error"):
            _FINISHED_SESSIONS[session.session_id] = session
            _FINISHED_EXPIRY[session.session_id] = now + RESULT_TTL_SEC


# -- 短信登录 --


@dataclass
class SmsInitResult:
    """短信登录初始化结果。"""

    #: 人机验证 URL（服务端要求先过人机验证时返回）
    captcha_url: str = ""
    #: 人机验证 token（后续两步要用）
    captcha_token: str = ""


def _prune_expired_sms_sessions(now: float) -> None:
    """清理过期的短信会话（需在 ``_LOCK`` 内调用）。"""
    expired = [k for k, s in _SMS_SESSIONS.items() if now > s.expires_at]
    for k in expired:
        _SMS_SESSIONS.pop(k, None)


async def _record_sms_failure(captcha_token: str) -> None:
    """累计一次短信校验失败；达到上限后销毁会话，要求重新发送验证码。"""
    async with _LOCK:
        session = _SMS_SESSIONS.get(captcha_token)
        if session is None:
            return
        session.failed_attempts += 1
        if session.failed_attempts >= SMS_MAX_FAILED_ATTEMPTS:
            _SMS_SESSIONS.pop(captcha_token, None)


async def send_sms_code(phone_number: str) -> SmsInitResult:
    """第一步：初始化并**发送**短信验证码。

    实测调用即发送短信（返回 ``verification_id``）。本函数会将
    ``verification_id`` 与本次 ``device_id`` 缓存在进程内，供
    :func:`verify_sms_code` 直接校验——绝不重复发短信。

    Args:
        phone_number: 手机号，含国际区号（如 ``+86 13800138000``）。

    Returns:
        ``captcha_token``（或需要人机验证时返回 ``captcha_url``）。

    Raises:
        GuangyaAuthError: 上游接口失败 / 限流。
    """
    from guangyaclient import GuangyaClient

    client = GuangyaClient()
    device_id = str(client.device_id)
    try:
        init = await asyncio.to_thread(client.login_sms_init, phone_number)
        if not isinstance(init, dict):
            raise GuangyaAuthError("初始化短信登录失败：响应格式异常")
        captcha_token = str(init.get("captcha_token") or "")
        if not captcha_token:
            # 服务端要求先过人机验证：透传给前端展示链接，不再当作 502 故障
            url = str(init.get("url") or "")
            if url:
                return SmsInitResult(captcha_url=url, captcha_token="")
            kind, msg = _map_error(init)
            detail = msg or "未返回 captcha_token"
            raise GuangyaAuthError(f"初始化短信登录失败：{detail}", kind=kind)

        sent = await asyncio.to_thread(
            client.login_sms_send, phone_number, captcha_token
        )
        if not isinstance(sent, dict):
            raise GuangyaAuthError("发送短信验证码失败：响应格式异常")
        verification_id = str(sent.get("verification_id") or "")
        if not verification_id or sent.get("error"):
            kind, msg = _map_error(sent)
            detail = msg or "未返回 verification_id"
            raise GuangyaAuthError(f"发送短信验证码失败：{detail}", kind=kind)
    except GuangyaAuthError:
        raise
    except Exception as exc:
        raise GuangyaAuthError(f"发送短信失败：{exc}") from exc
    finally:
        await asyncio.to_thread(client.close)

    now = time.monotonic()
    async with _LOCK:
        _prune_expired_sms_sessions(now)
        _SMS_SESSIONS[captcha_token] = _SmsSession(
            phone_number=phone_number,
            captcha_token=captcha_token,
            verification_id=verification_id,
            device_id=device_id,
            expires_at=now + SMS_SESSION_TTL_SEC,
        )

    return SmsInitResult(captcha_token=captcha_token)


async def verify_sms_code(
    phone_number: str, code: str, captcha_token: str
) -> dict[str, Any]:
    """第二、三步：用已发送短信的 ``verification_id`` 校验验证码 → 换登录态。

    Args:
        phone_number: 手机号。
        code: 用户收到的验证码。
        captcha_token: :func:`send_sms_code` 返回的 token。

    Returns:
        凭据 dict（``access_token`` / ``refresh_token`` / ``expires_at`` / ``device_id``）。

    Raises:
        GuangyaAuthError: 会话过期 / 验证码错误 / 其它失败。
    """
    from guangyaclient import GuangyaClient

    now = time.monotonic()
    async with _LOCK:
        _prune_expired_sms_sessions(now)
        sms_session = _SMS_SESSIONS.get(captcha_token)

    if sms_session is None or sms_session.phone_number != phone_number:
        raise GuangyaAuthError("短信验证码会话已过期，请重新发送验证码")

    client = GuangyaClient(device_id=sms_session.device_id)
    try:
        verified = await asyncio.to_thread(
            client.login_sms_verify, sms_session.verification_id, code
        )
        if not isinstance(verified, dict):
            raise GuangyaAuthError("验证码校验失败：响应格式异常")
        verification_token = str(verified.get("verification_token") or "")
        if not verification_token or verified.get("error"):
            kind, msg = _map_error(verified)
            detail = msg or "验证码错误或已过期"
            raise GuangyaAuthError(f"验证码校验失败：{detail}", kind=kind)

        signed = await asyncio.to_thread(
            client.login_sms_signin,
            code,
            verification_token,
            phone_number,
            captcha_token,
        )
        if not isinstance(signed, dict):
            raise GuangyaAuthError("登录失败：响应格式异常")
        if signed.get("error"):
            kind, msg = _map_error(signed)
            raise GuangyaAuthError(f"登录失败：{msg}", kind=kind)
    except GuangyaAuthError:
        await _record_sms_failure(captcha_token)
        raise
    except Exception as exc:
        await _record_sms_failure(captcha_token)
        raise GuangyaAuthError(f"登录失败：{exc}") from exc
    finally:
        await asyncio.to_thread(client.close)

    cred = _extract_tokens(signed)
    if cred is None:
        raise GuangyaAuthError("登录失败：未拿到 access_token")
    cred["device_id"] = sms_session.device_id

    async with _LOCK:
        _SMS_SESSIONS.pop(captcha_token, None)
    return cred


def clear_all() -> None:
    """清空会话表（测试用）。"""
    _SESSIONS.clear()
    _FINISHED_SESSIONS.clear()
    _FINISHED_EXPIRY.clear()
    _SMS_SESSIONS.clear()
