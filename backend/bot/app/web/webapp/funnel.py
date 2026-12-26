"""Authenticated WebApp endpoint for recording user funnel stage actions."""

from __future__ import annotations

from aiohttp import web
from pydantic import ConfigDict

from bot.app.web.context import get_session_factory, get_settings
from bot.app.web.http_contracts import HttpBodyModel
from bot.services.user_funnel_log import (
    WebAppFunnelAction,
    WebAppFunnelScreen,
    log_webapp_client_funnel_event,
)
from config.settings import Settings

from .auth import _require_user_id
from .common import _parse_model_payload
from .rate_limits import check_request_limits
from .response_helpers import json_response

_FUNNEL_EVENTS_LIMIT_PER_WINDOW = 60
_FUNNEL_EVENTS_WINDOW_SECONDS = 60


class WebAppFunnelEventPayload(HttpBodyModel):
    model_config = ConfigDict(extra="forbid")

    action: WebAppFunnelAction
    screen: WebAppFunnelScreen


async def funnel_event_route(request: web.Request) -> web.Response:
    user_id = _require_user_id(request)
    limited = await check_request_limits(
        request,
        ((f"funnel_events:{user_id}", _FUNNEL_EVENTS_LIMIT_PER_WINDOW),),
        window_seconds=_FUNNEL_EVENTS_WINDOW_SECONDS,
    )
    if limited is not None:
        return limited

    payload = await _parse_model_payload(request, WebAppFunnelEventPayload)
    settings: Settings = get_settings(request)
    await log_webapp_client_funnel_event(
        get_session_factory(request),
        settings,
        user_id=user_id,
        action=payload.action,
        screen=payload.screen,
    )
    return json_response({"ok": True})
