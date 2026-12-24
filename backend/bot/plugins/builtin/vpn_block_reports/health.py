"""Resolve panel control-plane state. Never dial an address from a report."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from aiohttp import web

from bot.utils.ttl_cache import AsyncTTLCache

if TYPE_CHECKING:
    from bot.app.web.context import PanelService

logger = logging.getLogger(__name__)
HEALTH_CACHE = web.AppKey("vpn_node_health", AsyncTTLCache)


async def _snapshot(panel: PanelService) -> dict[tuple[str, int], str]:
    hosts = await panel.get_hosts()
    if not hosts:
        return {}
    # Use explicit host-to-node references only. Inbound membership alone
    # cannot disambiguate a shared profile spread over multiple endpoints.
    states: dict[str, str] = {}
    async for node in panel.iter_node_directory():
        uid = node.get("uuid")
        if not isinstance(uid, str) or not uid:
            continue
        if node.get("isDisabled") is True or node.get("isConnected") is False:
            states[uid] = "offline"
        elif node.get("isConnected") is True and node.get("isConnecting") is not True:
            states[uid] = "online"

    endpoints: dict[tuple[str, int], set[str]] = {}
    for host in hosts:
        address, port = host.get("address"), host.get("port")
        if (
            not isinstance(address, str)
            or not isinstance(port, int)
            or host.get("isDisabled") is True
        ):
            continue
        key = (address.strip().lower(), port)
        statuses = endpoints.setdefault(key, set())
        refs = host.get("nodes")
        if not isinstance(refs, list) or not refs:
            statuses.add("unknown")
            continue
        for ref in refs:
            uid = ref.get("uuid") if isinstance(ref, dict) else ref
            statuses.add(states.get(str(uid), "unknown"))
    return {
        key: next(iter(values)) if len(values) == 1 else "unknown"
        for key, values in endpoints.items()
    }


async def node_status(
    panel: PanelService | None, cache: AsyncTTLCache, address: str, port: int | None
) -> str:
    if panel is None or not address or not port:
        return "unknown"
    try:
        async with asyncio.timeout(2):
            snapshot: dict[tuple[str, int], str] = await cache.get_or_load(
                "nodes", lambda: _snapshot(panel)
            )
            return snapshot.get((address.strip().lower(), port), "unknown")
    except Exception:
        logger.warning("VPN diagnostic node status unavailable")
        return "unknown"
