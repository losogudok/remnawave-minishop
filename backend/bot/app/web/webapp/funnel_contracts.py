from __future__ import annotations

from bot.app.web.route_contracts import RouteContract, ok_envelope_with

from .contract_schemas import user_contract
from .funnel import WebAppFunnelEventPayload

FUNNEL_ROUTE_CONTRACTS: dict[str, RouteContract] = {
    "funnel_event_route": user_contract(
        request_model=WebAppFunnelEventPayload,
        response_schema=ok_envelope_with({}),
    ),
}
