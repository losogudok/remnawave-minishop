"""Append-only migrations for the built-in VPN Block Reports plugin."""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

from db.migrator import Migration


def _upgrade_0001(connection: Connection) -> None:
    from db.vpn_block_report_models import VpnBlockReport

    VpnBlockReport.__table__.create(connection, checkfirst=True)


def _upgrade_0002(connection: Connection) -> None:
    columns = inspect(connection).get_columns("ext_vpn_block_reports")
    if not any(column["name"] == "node_status" for column in columns):
        connection.execute(
            text(
                "ALTER TABLE ext_vpn_block_reports ADD COLUMN node_status VARCHAR(16) "
                "NOT NULL DEFAULT 'unknown'"
            )
        )


VPN_BLOCK_REPORTS_MIGRATIONS: list[Migration] = [
    Migration(
        id="vpn_block_reports.0001_initial",
        description="Automatic VPN block diagnostic reports table",
        upgrade=_upgrade_0001,
    ),
    Migration(
        id="vpn_block_reports.0002_node_status",
        description="Record panel node connectivity when a VPN failure is received",
        upgrade=_upgrade_0002,
    ),
]

__all__ = ["VPN_BLOCK_REPORTS_MIGRATIONS"]
