"""Unit tests for the built-in vpn_block_reports plugin."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot.app.web import context as web_context
from bot.plugins.builtin.vpn_block_reports import VpnBlockReportsPlugin
from bot.plugins.builtin.vpn_block_reports import routes as block_routes
from bot.plugins.builtin.vpn_block_reports.ip_resolver import (
    IpGeoInfo,
    IpGeoResolver,
    parse_ipwhois_payload,
    parse_public_ip,
    subnet_cache_digest,
)
from bot.plugins.builtin.vpn_block_reports.store import (
    VpnBlockReportInput,
    VpnBlockReportStore,
)
from bot.plugins.spec import WEB_SCOPE_WEBAPP, PluginContext
from bot.services.panel_api_service import PanelApiService
from db.base import Base
from db.models import User
from db.vpn_block_report_models import VpnBlockReport


def _make_settings(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "REDIS_URL": None,
        "trusted_proxies": (),
        "WEBAPP_RATE_LIMIT_MAX_REQUESTS": 60,
        "WEBAPP_RATE_LIMIT_TTL_SECONDS": 60,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class IpGeoResolverTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_and_invalid_ips_never_invoke_fetcher(self) -> None:
        calls: list[str] = []

        async def fetcher(ip: str) -> IpGeoInfo:
            calls.append(ip)
            return IpGeoInfo(asn="AS8359", isp="MTS", country="RU", region="Moscow")

        resolver = IpGeoResolver(fetcher=fetcher)
        for addr in ("", "unknown", "127.0.0.1", "10.0.0.1", "192.168.1.5", "::1", "not-an-ip"):
            info = await resolver.resolve(addr)
            assert info == IpGeoInfo()
        assert calls == []

    async def test_public_ip_resolves_and_caches_by_subnet(self) -> None:
        calls: list[str] = []

        async def fetcher(ip: str) -> IpGeoInfo:
            calls.append(ip)
            return IpGeoInfo(
                asn="AS8359",
                isp="Mobile TeleSystems PJSC",
                country="RU",
                region="Krasnodar Krai",
                city="Krasnodar",
            )

        resolver = IpGeoResolver(fetcher=fetcher)
        first = await resolver.resolve("213.87.131.10")
        second = await resolver.resolve("213.87.131.200")
        assert first.asn == "AS8359"
        assert first.region == "Krasnodar Krai"
        assert second == first
        assert calls == ["213.87.131.10"]

        ip1 = parse_public_ip("213.87.131.10")
        ip2 = parse_public_ip("213.87.131.200")
        assert ip1 is not None and ip2 is not None
        assert subnet_cache_digest(ip1) == subnet_cache_digest(ip2)
        assert "213.87.131" not in subnet_cache_digest(ip1)

    async def test_parse_ipwhois_payload_and_failure_tolerance(self) -> None:
        parsed = parse_ipwhois_payload(
            {
                "success": True,
                "country_code": "ru",
                "region": "Moscow",
                "city": "Moscow",
                "connection": {"asn": 8359, "isp": "MTS PJSC"},
            }
        )
        assert parsed == IpGeoInfo(
            asn="AS8359",
            isp="MTS PJSC",
            country="RU",
            region="Moscow",
            city="Moscow",
        )
        assert parse_ipwhois_payload({"success": False, "message": "reserved"}) == IpGeoInfo()

        async def failing_fetcher(_ip: str) -> IpGeoInfo:
            raise RuntimeError("network down")

        resolver = IpGeoResolver(fetcher=failing_fetcher)
        assert await resolver.resolve("8.8.8.8") == IpGeoInfo()


class _Panel(PanelApiService):
    def __init__(self) -> None:
        self.calls = 0

    async def get_hosts(self) -> list[dict[str, object]]:
        self.calls += 1
        return [
            {"address": "203.0.113.55", "port": 443, "nodes": ["a"]},
            {"address": "other.test", "port": 443, "nodes": ["b"]},
            {"address": "mixed.test", "port": 443, "nodes": ["a", "b"]},
        ]

    async def iter_node_directory(self) -> AsyncIterator[dict[str, object]]:
        yield {"uuid": "a", "isConnected": False}
        yield {"uuid": "b", "isConnected": True}


class VpnBlockReportsPluginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[User.__table__, VpnBlockReport.__table__],
            )
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as session:
            session.add_all(
                [
                    User(user_id=101, username="alice", is_banned=False),
                    User(user_id=102, username="bob", is_banned=False),
                    User(user_id=103, username="banned_user", is_banned=True),
                ]
            )
            await session.commit()
        self.settings = _make_settings()

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    def _build_app(self, resolver: IpGeoResolver) -> web.Application:
        app = web.Application()
        app[web_context.SETTINGS] = self.settings
        app[web_context.SESSION_FACTORY] = self.factory
        app[web_context.WEBAPP_RATE_LIMIT_BUCKETS] = {}
        app[web_context.WEBAPP_RATE_LIMIT_LOCK] = asyncio.Lock()
        app[block_routes.APP_KEY_IP_RESOLVER] = resolver
        VpnBlockReportsPlugin().setup_web(
            PluginContext(settings=self.settings, session_factory=self.factory),
            app,
            scope=WEB_SCOPE_WEBAPP,
        )
        return app

    async def test_store_deduplicates_and_summarizes_server_operator_matrix(self) -> None:
        store = VpnBlockReportStore(self.factory, dedup_window_seconds=600)
        base_time = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

        mts_geo = IpGeoInfo(
            asn="AS8359",
            isp="Mobile TeleSystems PJSC",
            country="RU",
            region="Moscow",
            city="Moscow",
        )
        first_input = VpnBlockReportInput(
            user_id=101,
            platform="android",
            app_version="1.2.0",
            app_flavor="direct",
            server_name="NL-01",
            server_address="198.51.100.10",
            server_port=443,
            server_protocol="vless",
            server_transport="tcp",
            server_security="reality",
            server_sni="www.microsoft.com",
            is_auto_selection=False,
            network_transport="cellular",
            operator_name="MTS RUS",
            mcc_mnc="25001",
            failure_stage="post_connect_probe",
            failure_reason="timeout",
            failure_detail="tunnel probe timed out",
            direct_probe_ok=True,
            probe_latency_ms=8000,
            geo=mts_geo,
        )
        row1, dedup1 = await store.record_report(first_input, now=base_time)
        assert dedup1 is False

        # Same user/server/stage/reason within 10 minutes deduplicates.
        row2, dedup2 = await store.record_report(
            first_input,
            now=base_time + timedelta(minutes=3),
        )
        assert dedup2 is True
        assert row2.id == row1.id

        # Second distinct user on same server & operator creates a new row.
        second_input = VpnBlockReportInput(
            **{
                **first_input.__dict__,
                "user_id": 102,
                "failure_stage": "xray_outbound_errors",
                "failure_reason": "dial_timeout",
            },
        )
        _, dedup3 = await store.record_report(
            second_input,
            now=base_time + timedelta(minutes=5),
        )
        assert dedup3 is False

        summary = await store.summarize_reports(hours=24, now=base_time + timedelta(minutes=10))
        assert summary.total_reports == 2
        assert summary.unique_users == 2
        assert len(summary.by_server) == 1
        assert summary.by_server[0].server_address == "198.51.100.10"
        assert summary.by_server[0].unique_users == 2
        assert len(summary.by_operator) == 1
        assert summary.by_operator[0].mcc_mnc == "25001"
        assert summary.by_operator[0].client_asn == "AS8359"
        assert len(summary.by_server_operator) == 1
        assert summary.by_server_operator[0].operator_name == "MTS RUS"

    async def test_routes_ingest_resolves_ip_without_persisting_it_and_admin_reads(self) -> None:
        seen_ips: list[str] = []

        async def fake_fetcher(ip: str) -> IpGeoInfo:
            seen_ips.append(ip)
            return IpGeoInfo(
                asn="AS31133",
                isp="MegaFon PJSC",
                country="RU",
                region="Saint Petersburg",
                city="Saint Petersburg",
            )

        resolver = IpGeoResolver(fetcher=fake_fetcher)
        app = self._build_app(resolver)
        panel = _Panel()
        app[web_context.PANEL_SERVICE] = panel
        current_user = {"id": 101}

        with (
            patch.object(block_routes, "_require_user_id", lambda _req: current_user["id"]),
            patch.object(block_routes, "client_ip", lambda _req: "85.26.186.42"),
            patch.object(block_routes, "_require_admin_user_id", lambda _req: 1),
        ):
            async with TestClient(TestServer(app)) as client:
                post_resp = await client.post(
                    "/api/diagnostics/vpn-blocks",
                    json={
                        "platform": "android",
                        "app_version": "1.2.3",
                        "app_flavor": "play",
                        "server_name": "DE-02",
                        "server_address": "203.0.113.55",
                        "server_port": 443,
                        "server_protocol": "vless",
                        "server_transport": "tcp",
                        "server_security": "reality",
                        "server_sni": "yahoo.com",
                        "is_auto_selection": False,
                        "network_transport": "cellular",
                        "operator_name": "MegaFon",
                        "mcc_mnc": "25002",
                        "failure_stage": "post_connect_probe",
                        "failure_reason": "timeout",
                        "failure_detail": "both tunnel probes timed out",
                        "direct_probe_ok": True,
                        "probe_latency_ms": 6200,
                    },
                )
                assert post_resp.status == 200
                body = await post_resp.json()
                assert body["ok"] is True
                assert body["deduplicated"] is False
                assert seen_ips == ["85.26.186.42"]

                # Missing server identifier returns 400.
                bad_resp = await client.post(
                    "/api/diagnostics/vpn-blocks",
                    json={"failure_reason": "timeout"},
                )
                assert bad_resp.status == 400

                # Banned user gets 403.
                current_user["id"] = 103
                banned_resp = await client.post(
                    "/api/diagnostics/vpn-blocks",
                    json={
                        "server_name": "DE-02",
                        "server_address": "203.0.113.55",
                        "failure_reason": "timeout",
                    },
                )
                assert banned_resp.status == 403

                # Admin list & summary return resolved ASN/ISP/region and no raw IP.
                list_resp = await client.get(
                    "/api/admin/diagnostics/vpn-blocks?hours=24&client_asn=AS31133"
                )
                assert list_resp.status == 200
                list_body = await list_resp.json()
                assert list_body["ok"] is True
                assert list_body["total"] == 1
                report = list_body["reports"][0]
                assert report["node_status"] == "offline"
                assert report["server_name"] == "DE-02"
                assert report["server_address"] == "203.0.113.55"
                assert report["operator_name"] == "MegaFon"
                assert report["mcc_mnc"] == "25002"
                assert report["client_asn"] == "AS31133"
                assert report["client_isp"] == "MegaFon PJSC"
                assert report["client_region"] == "Saint Petersburg"
                assert "85.26.186.42" not in str(list_body)

                summary_resp = await client.get(
                    "/api/admin/diagnostics/vpn-blocks/summary?hours=24"
                )
                assert summary_resp.status == 200
                summary_body = await summary_resp.json()
                assert summary_body["ok"] is True
                assert summary_body["total_reports"] == 1
                assert summary_body["unique_users"] == 1
                assert summary_body["incidents"][0]["classification"] == "node_offline"
                assert summary_body["suspected_incidents"] == 0
                assert panel.calls == 1
                filtered = await client.get(
                    "/api/admin/diagnostics/vpn-blocks/summary?network_transport=wifi"
                )
                assert (await filtered.json())["total_reports"] == 0
                assert summary_body["by_server_operator"][0]["client_asn"] == "AS31133"

        async with self.factory() as session:
            stored_rows = list((await session.execute(select(VpnBlockReport))).scalars().all())
        assert len(stored_rows) == 1
        assert "85.26.186.42" not in repr(stored_rows[0].__dict__)

    async def test_incidents_group_repeats_and_require_independent_online_handshakes(self) -> None:
        now = datetime.now(UTC)
        store = VpnBlockReportStore(self.factory)
        async with self.factory() as session:
            for i, (minutes, user, status, reason, asn, port) in enumerate(
                [
                    (0, 101, "offline", "vpn_handshake_failed", "AS1", 443),
                    (30, 102, "offline", "vpn_handshake_failed", "AS2", 443),
                    (60, 101, "offline", "vpn_handshake_failed", "AS1", 443),
                    (130, 101, "online", "probe_timeout", "AS1", 443),
                    (135, 102, "online", "timeout", "AS1", 443),
                    (210, 101, "online", "vpn_handshake_failed", "AS1", 443),
                    (220, 102, "online", "vpn_handshake_failed", "AS1", 443),
                    (225, 101, "unknown", "vpn_handshake_failed", "AS1", 8443),
                    (226, 102, "unknown", "vpn_handshake_failed", "AS1", 8443),
                ]
            ):
                session.add(
                    VpnBlockReport(
                        id=str(i),
                        user_id=user,
                        server_name=f"auto-{i}",
                        server_address="vpn.test",
                        server_port=port,
                        created_at=now - timedelta(minutes=230 - minutes),
                        failure_reason=reason,
                        node_status=status,
                        client_asn=asn,
                        direct_probe_ok=True,
                    )
                )
            await session.commit()
        summary = await store.summarize_reports(now=now)
        assert summary.total_reports == 9
        assert summary.unique_servers == 2
        assert summary.unique_asns == 2
        assert len(summary.by_server) == 2
        assert len(summary.by_server_operator) == 3
        assert summary.total_incidents == 4
        assert summary.suspected_incidents == 1
        assert [i.classification for i in summary.incidents] == [
            "unverified",
            "suspected_isp",
            "unverified",
            "node_offline",
        ]
        assert summary.incidents[-1].reports == 3
        assert summary.incidents[-1].unique_users == 2
        assert summary.incidents[1].suspected_asn == "AS1"
        subset = await store.summarize_reports(client_asn="as2", now=now)
        assert subset.total_reports == subset.total_incidents == 1
        assert subset.suspected_incidents == 0
        limited = await store.summarize_reports(now=now, limit=1)
        assert len(limited.incidents) == len(limited.by_server) == 1
        assert limited.total_incidents == 4 and limited.unique_servers == 2

    async def test_health_is_server_side_cached_and_fails_closed(self) -> None:
        from bot.plugins.builtin.vpn_block_reports.health import node_status
        from bot.utils.ttl_cache import AsyncTTLCache

        cache = AsyncTTLCache(ttl_seconds=30)
        panel = _Panel()
        assert await node_status(panel, cache, "other.test", 443) == "online"
        assert await node_status(panel, cache, "other.test", 80) == "unknown"
        assert await node_status(panel, cache, "mixed.test", 443) == "unknown"
        assert await node_status(panel, cache, "unknown.test", 443) == "unknown"
        assert await node_status(None, cache, "other.test", 443) == "unknown"
        assert panel.calls == 1
        with patch.object(panel, "get_hosts", side_effect=TimeoutError):
            assert await node_status(panel, AsyncTTLCache(30), "other.test", 443) == "unknown"

    async def test_filters_cannot_turn_an_outage_into_an_isp_signal(self) -> None:
        now = datetime.now(UTC)
        store = VpnBlockReportStore(self.factory)
        async with self.factory() as session:
            for i, (user, minutes, asn, status, direct) in enumerate(
                [
                    (101, 0, "AS1", "online", True),
                    (102, 2, "AS1", "online", True),
                    (103, 4, "AS2", "offline", True),
                    (101, 90, "AS1", "online", True),
                    (102, 94, "AS1", "online", True),
                    (103, 95, "AS2", "online", True),
                    (101, 180, "AS1", "online", True),
                    (101, 185, "AS1", "online", True),
                    (102, 190, "AS1", "online", False),
                    (102, 202, "AS1", "online", True),
                ]
            ):
                session.add(
                    VpnBlockReport(
                        id=str(i),
                        user_id=user,
                        server_address="vpn.test",
                        server_port=443,
                        created_at=now - timedelta(minutes=205 - minutes),
                        failure_reason="vpn_handshake_failed",
                        node_status=status,
                        client_asn=asn,
                        direct_probe_ok=direct,
                    )
                )
            await session.commit()
        summary = await store.summarize_reports(now=now, client_asn="AS1")
        assert summary.total_reports == 8
        assert summary.total_incidents == 3
        assert summary.suspected_incidents == 0
        assert summary.incidents[-1].classification == "node_offline"
