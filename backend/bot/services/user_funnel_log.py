"""User profile funnel and stage event logging into ``message_logs``.

Writes concise, throttled/deduplicated stage events to the user's existing
profile log stream (``message_logs``) so administrators can inspect where a
specific user stopped across registration, authentication, trial activation,
VPN setup/install, first connection, plans/checkout, and retention.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.infra.redis import get_redis
from config.settings import Settings
from db.dal import message_log_dal, user_dal
from db.models import Subscription, User

logger = logging.getLogger(__name__)

FUNNEL_REGISTERED = "funnel:registered"
FUNNEL_AUTH_LOGIN = "funnel:auth_login"
FUNNEL_TRIAL_OFFER_VIEWED = "funnel:trial_offer_viewed"
FUNNEL_TRIAL_CLICKED = "funnel:trial_clicked"
FUNNEL_TRIAL_FAILED = "funnel:trial_failed"
FUNNEL_TRIAL_ACTIVATED = "funnel:trial_activated"
FUNNEL_SETUP_STARTED = "funnel:setup_started"
FUNNEL_CONNECT_OPENED = "funnel:connect_opened"
FUNNEL_APP_DOWNLOAD_CLICK = "funnel:app_download_click"
FUNNEL_SUBSCRIPTION_IMPORT_CLICK = "funnel:subscription_import_click"
FUNNEL_SUBSCRIPTION_LINK_COPY = "funnel:subscription_link_copy"
FUNNEL_INSTALL_GUIDE_SHARE = "funnel:install_guide_share"
FUNNEL_SUBSCRIPTION_CONFIG_FETCHED = "funnel:subscription_config_fetched"
FUNNEL_VPN_FIRST_CONNECTED = "funnel:vpn_first_connected"
FUNNEL_DEVICE_CONNECTED = "funnel:device_connected"
FUNNEL_DEVICE_LIMIT_REACHED = "funnel:device_limit_reached"
FUNNEL_PLANS_VIEWED = "funnel:plans_viewed"
FUNNEL_PAYMENT_CANCELED = "funnel:payment_canceled"
FUNNEL_SUBSCRIPTION_EXPIRED = "funnel:subscription_expired"
FUNNEL_SUBSCRIPTION_LAPSED = "funnel:subscription_lapsed"
FUNNEL_AUTO_RENEW_FAILED = "funnel:auto_renew_failed"

WebAppFunnelAction = Literal[
    "trial_offer_viewed",
    "trial_clicked",
    "setup_started",
    "connect_opened",
    "app_download_click",
    "subscription_import_click",
    "subscription_link_copy",
    "install_guide_share",
]

WebAppFunnelScreen = Literal[
    "home",
    "install",
    "trial",
    "invite",
    "partner",
    "devices",
    "support",
    "settings",
    "notifications",
    "payment_history",
    "security",
    "status",
    "extensions",
]

_WEBAPP_CLIENT_EVENT_SPEC: dict[WebAppFunnelAction, tuple[str, int]] = {
    "trial_offer_viewed": (FUNNEL_TRIAL_OFFER_VIEWED, 15 * 60),
    "trial_clicked": (FUNNEL_TRIAL_CLICKED, 60),
    "setup_started": (FUNNEL_SETUP_STARTED, 15 * 60),
    "connect_opened": (FUNNEL_CONNECT_OPENED, 5 * 60),
    "app_download_click": (FUNNEL_APP_DOWNLOAD_CLICK, 60),
    "subscription_import_click": (FUNNEL_SUBSCRIPTION_IMPORT_CLICK, 60),
    "subscription_link_copy": (FUNNEL_SUBSCRIPTION_LINK_COPY, 60),
    "install_guide_share": (FUNNEL_INSTALL_GUIDE_SHARE, 60),
}

AUTH_LOGIN_THROTTLE_SECONDS = 5 * 60
TRIAL_FAILED_THROTTLE_SECONDS = 30
SUBSCRIPTION_CONFIG_FETCHED_THROTTLE_SECONDS = 6 * 60 * 60
DEVICE_LIMIT_REACHED_THROTTLE_SECONDS = 15 * 60
PAYMENT_CANCELED_THROTTLE_SECONDS = 24 * 60 * 60

_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_.:/@+-]+")
_LOCAL_THROTTLES: dict[str, float] = {}


def reset_funnel_log_throttles() -> None:
    """Clear in-process throttle state for tests."""
    _LOCAL_THROTTLES.clear()


def _clean_value(value: object | None, *, max_len: int = 120) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) > max_len:
        return text[:max_len]
    return text


def _safe_token(value: object | None, *, default: str = "unknown", max_len: int = 64) -> str:
    cleaned = _SAFE_TOKEN_RE.sub("_", str(value or "").strip()).strip("_")
    if not cleaned:
        return default
    return cleaned[:max_len]


def format_funnel_content(**fields: object) -> str:
    parts: list[str] = []
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, bool):
            formatted = "true" if value else "false"
        else:
            formatted = _clean_value(value)
        if formatted:
            parts.append(f"{key}={formatted}")
    return "; ".join(parts)[:1000]


def _redis_prefix(settings: Settings | None) -> str:
    if settings is None:
        return "remnawave-tg-shop"
    try:
        prefix_value = settings.REDIS_KEY_PREFIX
    except AttributeError:
        prefix_value = None
    return str(prefix_value or "remnawave-tg-shop").strip(":")


def _redis_url_configured(settings: Settings | None) -> bool:
    if settings is None:
        return False
    try:
        return bool(settings.REDIS_URL)
    except AttributeError:
        return False


def _funnel_throttle_storage_key(settings: Settings | None, throttle_key: str) -> str:
    return ":".join([_redis_prefix(settings), "user-funnel-log", throttle_key])


async def _claim_funnel_throttle(
    settings: Settings | None,
    throttle_key: str,
    *,
    ttl_seconds: int,
) -> bool:
    ttl = max(0, int(ttl_seconds or 0))
    if ttl <= 0:
        return True

    key = _funnel_throttle_storage_key(settings, throttle_key)
    if settings is not None and _redis_url_configured(settings):
        redis = await get_redis(settings)
        if redis is not None:
            try:
                return bool(await redis.set(key, "1", nx=True, ex=ttl))
            except Exception as exc:
                logger.warning("Redis funnel log throttle failed for %s: %s", throttle_key, exc)

    now = time.monotonic()
    expires_at = _LOCAL_THROTTLES.get(key)
    if expires_at is not None and expires_at > now:
        return False
    _LOCAL_THROTTLES[key] = now + ttl
    if len(_LOCAL_THROTTLES) > 4096:
        expired_keys = [item_key for item_key, expiry in _LOCAL_THROTTLES.items() if expiry <= now]
        for item_key in expired_keys:
            _LOCAL_THROTTLES.pop(item_key, None)
    return True


async def _release_funnel_throttle(
    settings: Settings | None,
    throttle_key: str,
) -> None:
    key = _funnel_throttle_storage_key(settings, throttle_key)
    _LOCAL_THROTTLES.pop(key, None)
    if settings is not None and _redis_url_configured(settings):
        redis = await get_redis(settings)
        if redis is not None:
            try:
                await redis.delete(key)
            except Exception as exc:
                logger.warning(
                    "Redis funnel log throttle release failed for %s: %s",
                    throttle_key,
                    exc,
                )


def _session_supports_orm_write(session: object) -> bool:
    return (
        callable(getattr(session, "add", None))
        and callable(getattr(session, "execute", None))
        and callable(getattr(session, "refresh", None))
    )


async def resolve_panel_event_user_id(
    session: AsyncSession,
    *,
    panel_user_uuid: str | None = None,
    telegram_id: int | str | None = None,
) -> int | None:
    """Resolve an internal ``user_id`` from Remnawave webhook identifiers."""
    clean_uuid = str(panel_user_uuid or "").strip()
    if clean_uuid:
        user = await user_dal.get_user_by_panel_uuid(session, clean_uuid)
        if user is not None:
            return int(user.user_id)
        sub_user_id = await session.scalar(
            select(Subscription.user_id)
            .where(Subscription.panel_user_uuid == clean_uuid)
            .order_by(Subscription.is_active.desc(), Subscription.subscription_id.desc())
            .limit(1)
        )
        if sub_user_id is not None:
            return int(sub_user_id)

    if not isinstance(telegram_id, bool) and isinstance(telegram_id, (int, str)):
        raw_tg = str(telegram_id).strip()
        if raw_tg:
            try:
                parsed_tg = int(raw_tg)
            except ValueError:
                parsed_tg = None
            if parsed_tg is not None:
                user = await user_dal.get_user_by_telegram_id(session, parsed_tg)
                if user is not None:
                    return int(user.user_id)
    return None


async def record_user_funnel_event(
    session_factory: Callable[[], Any] | None,
    settings: Settings | None,
    *,
    user_id: int,
    event_type: str,
    content: str,
    throttle_key: str | None = None,
    throttle_seconds: int = 0,
    once_per_user: bool = False,
    timestamp: datetime | None = None,
    user: User | None = None,
) -> bool:
    """Best-effort write of a funnel stage event into ``message_logs``."""
    if session_factory is None:
        return False

    try:
        normalized_user_id = int(user_id)
    except (TypeError, ValueError):
        return False

    claimed_throttle_key: str | None = None
    if throttle_seconds > 0:
        effective_throttle_key = throttle_key or f"{event_type}:{normalized_user_id}"
        if not await _claim_funnel_throttle(
            settings,
            effective_throttle_key,
            ttl_seconds=throttle_seconds,
        ):
            return False
        claimed_throttle_key = effective_throttle_key

    try:
        async with session_factory() as session:
            if not _session_supports_orm_write(session):
                if claimed_throttle_key is not None:
                    await _release_funnel_throttle(settings, claimed_throttle_key)
                return False
            if once_per_user and await message_log_dal.has_user_event(
                session,
                user_id=normalized_user_id,
                event_type=event_type,
            ):
                return False

            db_user = user
            if db_user is None:
                db_user = await user_dal.get_user_by_id(session, normalized_user_id)
                if db_user is None:
                    return False

            entry = await message_log_dal.create_message_log(
                session,
                {
                    "user_id": normalized_user_id,
                    "telegram_username": getattr(db_user, "username", None),
                    "telegram_first_name": getattr(db_user, "first_name", None),
                    "event_type": event_type,
                    "content": (content or event_type)[:1000],
                    "is_admin_event": False,
                    "target_user_id": None,
                    "timestamp": timestamp or datetime.now(UTC),
                },
            )
            if entry is None:
                if claimed_throttle_key is not None:
                    await _release_funnel_throttle(settings, claimed_throttle_key)
                return False
            return True
    except Exception:
        logger.exception(
            "Failed to record user funnel event %s for user %s",
            event_type,
            normalized_user_id,
        )
        if claimed_throttle_key is not None:
            await _release_funnel_throttle(settings, claimed_throttle_key)
        return False


async def record_user_funnel_event_in_session(
    session: AsyncSession,
    settings: Settings | None,
    *,
    user_id: int,
    event_type: str,
    content: str,
    throttle_key: str | None = None,
    throttle_seconds: int = 0,
    user: User | None = None,
) -> bool:
    """Add a funnel stage event inside an existing session without committing."""
    if not _session_supports_orm_write(session):
        return False
    try:
        normalized_user_id = int(user_id)
    except (TypeError, ValueError):
        return False

    claimed_throttle_key: str | None = None
    if throttle_seconds > 0:
        effective_throttle_key = throttle_key or f"{event_type}:{normalized_user_id}"
        if not await _claim_funnel_throttle(
            settings,
            effective_throttle_key,
            ttl_seconds=throttle_seconds,
        ):
            return False
        claimed_throttle_key = effective_throttle_key

    try:
        db_user = user
        if db_user is None:
            db_user = await user_dal.get_user_by_id(session, normalized_user_id)
            if db_user is None:
                return False
        await message_log_dal.create_message_log_no_commit(
            session,
            {
                "user_id": normalized_user_id,
                "telegram_username": getattr(db_user, "username", None),
                "telegram_first_name": getattr(db_user, "first_name", None),
                "event_type": event_type,
                "content": (content or event_type)[:1000],
                "is_admin_event": False,
                "target_user_id": None,
                "timestamp": datetime.now(UTC),
            },
        )
        return True
    except Exception:
        logger.exception(
            "Failed to enqueue user funnel event %s for user %s",
            event_type,
            normalized_user_id,
        )
        if claimed_throttle_key is not None:
            await _release_funnel_throttle(settings, claimed_throttle_key)
        return False


async def log_registered_in_session(
    session: AsyncSession,
    *,
    user: User,
    registered_via: str,
    referred_by_id: int | None = None,
    partner_user_id: int | None = None,
) -> bool:
    """Enqueue ``funnel:registered`` inside the user-creation transaction.

    ``user_dal.create_user`` emits ``USER_REGISTERED`` before the caller commits,
    so writing inside the same session ensures the row commits atomically with
    the new ``users`` record and rolls back if registration is aborted.
    """
    if registered_via == "panel_sync":
        return False
    written = await record_user_funnel_event_in_session(
        session,
        None,
        user_id=int(user.user_id),
        event_type=FUNNEL_REGISTERED,
        content=format_funnel_content(
            via=registered_via,
            referred_by=referred_by_id,
            partner_user_id=partner_user_id,
        ),
        user=user,
    )
    if written and isinstance(session, AsyncSession):
        await session.flush()
    return written


async def log_auth_login(
    session_factory: Callable[[], Any] | None,
    settings: Settings | None,
    *,
    user_id: int,
    method: str,
) -> bool:
    clean_method = _safe_token(method, default="other", max_len=32).lower()
    return await record_user_funnel_event(
        session_factory,
        settings,
        user_id=user_id,
        event_type=FUNNEL_AUTH_LOGIN,
        content=format_funnel_content(method=clean_method),
        throttle_key=f"{FUNNEL_AUTH_LOGIN}:{int(user_id)}:{clean_method}",
        throttle_seconds=AUTH_LOGIN_THROTTLE_SECONDS,
    )


async def log_trial_failed(
    session_factory: Callable[[], Any] | None,
    settings: Settings | None,
    *,
    user_id: int,
    source: Literal["webapp", "bot"],
    reason: str,
) -> bool:
    clean_reason = _safe_token(reason, default="trial_activation_failed", max_len=96)
    return await record_user_funnel_event(
        session_factory,
        settings,
        user_id=user_id,
        event_type=FUNNEL_TRIAL_FAILED,
        content=format_funnel_content(source=source, reason=clean_reason),
        throttle_key=f"{FUNNEL_TRIAL_FAILED}:{int(user_id)}:{source}:{clean_reason}",
        throttle_seconds=TRIAL_FAILED_THROTTLE_SECONDS,
    )


async def log_trial_failed_in_session(
    session: AsyncSession,
    settings: Settings | None,
    *,
    user_id: int,
    source: Literal["webapp", "bot"],
    reason: str,
) -> bool:
    clean_reason = _safe_token(reason, default="trial_activation_failed", max_len=96)
    return await record_user_funnel_event_in_session(
        session,
        settings,
        user_id=user_id,
        event_type=FUNNEL_TRIAL_FAILED,
        content=format_funnel_content(source=source, reason=clean_reason),
        throttle_key=f"{FUNNEL_TRIAL_FAILED}:{int(user_id)}:{source}:{clean_reason}",
        throttle_seconds=TRIAL_FAILED_THROTTLE_SECONDS,
    )


async def log_subscription_config_fetched(
    session_factory: Callable[[], Any] | None,
    settings: Settings | None,
    *,
    user_id: int,
    client: str,
) -> bool:
    clean_client = _safe_token(client, default="unknown", max_len=48).lower()
    return await record_user_funnel_event(
        session_factory,
        settings,
        user_id=user_id,
        event_type=FUNNEL_SUBSCRIPTION_CONFIG_FETCHED,
        content=format_funnel_content(client=clean_client),
        throttle_key=f"{FUNNEL_SUBSCRIPTION_CONFIG_FETCHED}:{int(user_id)}",
        throttle_seconds=SUBSCRIPTION_CONFIG_FETCHED_THROTTLE_SECONDS,
        once_per_user=True,
    )


async def log_webapp_client_funnel_event(
    session_factory: Callable[[], Any] | None,
    settings: Settings | None,
    *,
    user_id: int,
    action: WebAppFunnelAction,
    screen: WebAppFunnelScreen,
) -> bool:
    event_type, throttle_seconds = _WEBAPP_CLIENT_EVENT_SPEC[action]
    return await record_user_funnel_event(
        session_factory,
        settings,
        user_id=user_id,
        event_type=event_type,
        content=format_funnel_content(screen=screen),
        throttle_key=f"{event_type}:{int(user_id)}:{screen}",
        throttle_seconds=throttle_seconds,
    )
