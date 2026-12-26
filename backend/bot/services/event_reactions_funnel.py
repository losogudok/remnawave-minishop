"""Domain event reactions that record user funnel stages in ``message_logs``."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from bot.services.user_funnel_log import (
    DEVICE_LIMIT_REACHED_THROTTLE_SECONDS,
    FUNNEL_AUTO_RENEW_FAILED,
    FUNNEL_DEVICE_CONNECTED,
    FUNNEL_DEVICE_LIMIT_REACHED,
    FUNNEL_PAYMENT_CANCELED,
    FUNNEL_PLANS_VIEWED,
    FUNNEL_REGISTERED,
    FUNNEL_SUBSCRIPTION_EXPIRED,
    FUNNEL_SUBSCRIPTION_LAPSED,
    FUNNEL_TRIAL_ACTIVATED,
    FUNNEL_VPN_FIRST_CONNECTED,
    PAYMENT_CANCELED_THROTTLE_SECONDS,
    format_funnel_content,
    record_user_funnel_event,
    resolve_panel_event_user_id,
)

if TYPE_CHECKING:
    from bot.plugins import PluginContext

logger = logging.getLogger(__name__)


def _parse_iso_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _date_text(value: object) -> str | None:
    parsed = _parse_iso_datetime(value)
    return parsed.strftime("%Y-%m-%d") if parsed is not None else None


def _int_value(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


class FunnelEventReactionsMixin:
    if TYPE_CHECKING:
        ctx: PluginContext

    async def _log_registered_funnel(self, payload: dict[str, Any]) -> None:
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        registered_via = str(payload.get("registered_via") or "unknown")
        if registered_via == "panel_sync":
            return
        content = format_funnel_content(
            via=registered_via,
            referred_by=_int_value(payload.get("referred_by_id")),
            partner_user_id=_int_value(payload.get("partner_user_id")),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_REGISTERED,
            content=content,
            once_per_user=True,
        )

    async def _log_trial_activated_funnel(self, payload: dict[str, Any]) -> None:
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        content = format_funnel_content(
            days=_int_value(payload.get("days")),
            traffic_gb=payload.get("traffic_gb"),
            end_date=_date_text(payload.get("end_date")),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_TRIAL_ACTIVATED,
            content=content,
        )

    async def _log_payment_canceled_funnel(self, payload: dict[str, Any]) -> None:
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        payment_id = _int_value(payload.get("payment_db_id"))
        reason = payload.get("cancellation_reason") or payload.get("message_key")
        content = format_funnel_content(
            payment_id=payment_id,
            provider=payload.get("provider"),
            status=payload.get("status"),
            reason=reason,
        )
        provider_payment_id = str(payload.get("provider_payment_id") or "").strip()
        if payment_id is not None:
            throttle_key: str | None = f"{FUNNEL_PAYMENT_CANCELED}:{user_id}:{payment_id}"
            throttle_seconds = PAYMENT_CANCELED_THROTTLE_SECONDS
        elif provider_payment_id:
            throttle_key = f"{FUNNEL_PAYMENT_CANCELED}:{user_id}:{provider_payment_id}"
            throttle_seconds = PAYMENT_CANCELED_THROTTLE_SECONDS
        else:
            throttle_key = None
            throttle_seconds = 0
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_PAYMENT_CANCELED,
            content=content,
            throttle_key=throttle_key,
            throttle_seconds=throttle_seconds,
        )

    async def on_plans_viewed(self, event_name: str, payload: dict[str, Any]) -> None:
        del event_name
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        content = format_funnel_content(
            source=payload.get("source"),
            plans_count=_int_value(payload.get("plans_count")),
            tariff=payload.get("tariff_key"),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_PLANS_VIEWED,
            content=content,
        )

    async def on_panel_webhook_received(self, event_name: str, payload: dict[str, Any]) -> None:
        del event_name
        if str(payload.get("event") or "") != "user.first_connected":
            return
        if self.ctx.session_factory is None:
            return
        panel_user_uuid = str(payload.get("panel_user_uuid") or "").strip() or None
        telegram_id = payload.get("telegram_id")
        try:
            async with self.ctx.session_factory() as session:
                if not callable(getattr(session, "execute", None)):
                    return
                user_id = await resolve_panel_event_user_id(
                    session,
                    panel_user_uuid=panel_user_uuid,
                    telegram_id=telegram_id,
                )
        except Exception:
            logger.exception("Failed to resolve user for panel first-connected webhook")
            return
        if user_id is None:
            return
        occurred_at = _parse_iso_datetime(payload.get("occurred_at"))
        content = format_funnel_content(
            connected_at=occurred_at.isoformat() if occurred_at is not None else None,
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_VPN_FIRST_CONNECTED,
            content=content,
            once_per_user=True,
            timestamp=occurred_at,
        )

    async def on_device_connected(self, event_name: str, payload: dict[str, Any]) -> None:
        del event_name
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        current = _int_value(payload.get("current_devices"))
        limit = _int_value(payload.get("device_limit"))
        devices_summary = (
            f"{current}/{limit}" if current is not None and limit is not None else None
        )
        content = format_funnel_content(
            device=payload.get("device_label"),
            platform=payload.get("platform"),
            os_version=payload.get("os_version"),
            devices=devices_summary,
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_DEVICE_CONNECTED,
            content=content,
            timestamp=_parse_iso_datetime(payload.get("occurred_at")),
        )

    async def on_device_limit_reached(self, event_name: str, payload: dict[str, Any]) -> None:
        del event_name
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        current = _int_value(payload.get("current_devices"))
        limit = _int_value(payload.get("device_limit"))
        devices_summary = (
            f"{current}/{limit}" if current is not None and limit is not None else None
        )
        content = format_funnel_content(
            devices=devices_summary,
            tariff=payload.get("tariff_key"),
            topup_available=payload.get("device_topup_available"),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_DEVICE_LIMIT_REACHED,
            content=content,
            throttle_key=f"{FUNNEL_DEVICE_LIMIT_REACHED}:{user_id}",
            throttle_seconds=DEVICE_LIMIT_REACHED_THROTTLE_SECONDS,
            timestamp=_parse_iso_datetime(payload.get("occurred_at")),
        )

    async def on_subscription_expired(self, event_name: str, payload: dict[str, Any]) -> None:
        del event_name
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        content = format_funnel_content(
            subscription_id=_int_value(payload.get("subscription_id")),
            tariff=payload.get("tariff_key"),
            end_date=_date_text(payload.get("end_date")),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_SUBSCRIPTION_EXPIRED,
            content=content,
        )

    async def on_subscription_lapsed(self, event_name: str, payload: dict[str, Any]) -> None:
        del event_name
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        content = format_funnel_content(
            subscription_id=_int_value(payload.get("subscription_id")),
            tariff=payload.get("tariff_key"),
            end_date=_date_text(payload.get("end_date")),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_SUBSCRIPTION_LAPSED,
            content=content,
        )

    async def on_subscription_auto_renew_failed(
        self, event_name: str, payload: dict[str, Any]
    ) -> None:
        del event_name
        user_id = _int_value(payload.get("user_id"))
        if user_id is None:
            return
        content = format_funnel_content(
            subscription_id=_int_value(payload.get("subscription_id")),
            provider=payload.get("provider"),
            reason=payload.get("reason_code"),
            retryable=payload.get("retryable"),
            payment_id=_int_value(payload.get("payment_db_id")),
        )
        await record_user_funnel_event(
            self.ctx.session_factory,
            self.ctx.settings,
            user_id=user_id,
            event_type=FUNNEL_AUTO_RENEW_FAILED,
            content=content,
            timestamp=_parse_iso_datetime(payload.get("occurred_at")),
        )
