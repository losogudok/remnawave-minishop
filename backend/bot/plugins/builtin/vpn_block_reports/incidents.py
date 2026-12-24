"""Group failures in chronological order, keeping panel outages out of ISP signals."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from db.vpn_block_report_models import VpnBlockReport as Report

INCIDENT_GAP = timedelta(hours=1)
CORROBORATION_WINDOW = timedelta(minutes=15)

# Auto Select tags change as members are reordered. Only use a name if no
# address exists, and never conflate two different ports or transports.
address = func.lower(Report.server_address)
fallback_name = case((Report.server_address == "", Report.server_name), else_="")
endpoint_columns = (
    address,
    fallback_name,
    Report.server_port,
    Report.server_protocol,
    Report.server_transport,
    Report.server_security,
)


@dataclass(frozen=True)
class Incident:
    server_address: str
    server_port: int | None
    server_protocol: str
    server_transport: str
    server_security: str
    started_at: datetime
    last_seen_at: datetime
    reports: int
    unique_users: int
    classification: Literal["unverified", "node_offline", "suspected_isp"]
    suspected_asn: str


@dataclass
class IncidentSummary:
    total: int = 0
    suspected: int = 0
    latest: list[Incident] = field(default_factory=list)


@dataclass
class _Episode:
    last: datetime
    offline: bool = False
    started: datetime | None = None
    last_match: datetime | None = None
    users: set[int] = field(default_factory=set)
    reports: int = 0
    handshake_asns: set[str] = field(default_factory=set)
    previous: tuple[datetime, int] | None = None
    corroborated: bool = False

    def observe(
        self,
        at: datetime,
        user: int,
        status: str,
        reason: str,
        direct: bool,
        asn: str,
        matches: bool,
    ) -> None:
        self.last = at
        self.offline |= status == "offline"
        handshake = reason == "vpn_handshake_failed" and direct and status == "online"
        if handshake and asn:
            self.handshake_asns.add(asn)
        if not matches:
            return
        self.started = self.started or at
        self.last_match = at
        self.users.add(user)
        self.reports += 1
        if handshake and asn:
            if self.previous:
                previous_at, previous_user = self.previous
                if user != previous_user and at - previous_at <= CORROBORATION_WINDOW:
                    self.corroborated = True
            self.previous = at, user

    def finish(
        self,
        summary: IncidentSummary,
        endpoint: tuple[str, str, int | None, str, str, str],
        limit: int,
    ) -> None:
        if self.started is None or self.last_match is None:
            return
        host, name, port, protocol, transport, security = endpoint
        suspected = bool(
            host
            and port
            and not self.offline
            and self.corroborated
            and len(self.handshake_asns) == 1
        )
        summary.total += 1
        summary.suspected += int(suspected)
        summary.latest.append(
            Incident(
                host or name,
                port,
                protocol,
                transport,
                security,
                self.started,
                self.last_match,
                self.reports,
                len(self.users),
                "node_offline" if self.offline else "suspected_isp" if suspected else "unverified",
                next(iter(self.handshake_asns)) if suspected else "",
            )
        )
        summary.latest.sort(key=lambda i: i.last_seen_at, reverse=True)
        del summary.latest[limit:]


async def summarize_incidents(
    session: AsyncSession, cutoff: datetime, conditions: list[ColumnElement[bool]], limit: int
) -> IncidentSummary:
    # Filter the displayed counts, but don't let an ASN/trigger filter hide a
    # concurrent outage or failures on other ASNs and create a false suspicion.
    stmt = (
        select(
            *endpoint_columns,
            Report.created_at,
            Report.user_id,
            Report.node_status,
            Report.failure_reason,
            Report.direct_probe_ok,
            Report.client_asn,
            and_(*conditions).label("matches"),
        )
        .where(Report.created_at >= cutoff)
        .order_by(*endpoint_columns, Report.created_at, Report.id)
        .execution_options(yield_per=500)
    )
    summary = IncidentSummary()
    episode: _Episode | None = None
    previous_endpoint: tuple[str, str, int | None, str, str, str] | None = None
    async for row in await session.stream(stmt):
        (
            host,
            name,
            port,
            protocol,
            transport,
            security,
            at,
            user,
            status,
            reason,
            direct,
            asn,
            matches,
        ) = row
        endpoint = host, name, port, protocol, transport, security
        if episode is None or endpoint != previous_endpoint or at - episode.last > INCIDENT_GAP:
            if episode is not None and previous_endpoint is not None:
                episode.finish(summary, previous_endpoint, limit)
            episode = _Episode(at)
            previous_endpoint = endpoint
        episode.observe(at, user, status, reason, direct, asn, matches)
    if episode is not None and previous_endpoint is not None:
        episode.finish(summary, previous_endpoint, limit)
    return summary
