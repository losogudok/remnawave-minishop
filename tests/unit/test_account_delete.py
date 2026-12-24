"""Unit tests for self-service account deletion API and public /delete-account page."""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

from aiohttp import web
from sqlalchemy.ext.asyncio import AsyncSession

from bot.app.web.webapp import account_delete
from bot.app.web.webapp.constants import WEBAPP_CSRF_COOKIE_NAME, WEBAPP_SESSION_COOKIE_NAME
from db.dal import user_dal
from db.fiscal_archive_models import DeletedPaymentFiscalRecord


class FakeSession:
    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
        return False

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True


class AccountDeleteRouteTests(unittest.IsolatedAsyncioTestCase):
    def _request(
        self,
        session: FakeSession,
        app_overrides: dict[str, object] | None = None,
    ) -> SimpleNamespace:
        settings = SimpleNamespace(
            WEBAPP_ENABLED=True,
            DEFAULT_LANGUAGE="en",
            WEBAPP_TITLE="FreemanVPN",
            support_settings=SimpleNamespace(link="https://t.me/support"),
        )
        app: dict[str, object] = {
            "settings": settings,
            "async_session_factory": lambda: session,
        }
        if app_overrides:
            app.update(app_overrides)
        return SimpleNamespace(
            app=app,
            headers={},
            cookies={},
            query={},
            get=lambda key, default="": "nonce-123" if key == "csp_nonce" else default,
        )

    async def test_deletes_panel_users_local_account_and_clears_cookies(self) -> None:
        session = FakeSession()
        calls: list[tuple[object, ...]] = []

        async def delete_panel_user(panel_uuid: str, log_response: bool = False) -> bool:
            calls.append(("panel", panel_uuid, log_response))
            return True

        async def delete_db_user(_session: object, user_id: int) -> bool:
            calls.append(("db", user_id))
            return True

        panel_service = SimpleNamespace(
            delete_user_from_panel=AsyncMock(side_effect=delete_panel_user),
        )
        request = self._request(session, {"panel_service": panel_service})
        user = SimpleNamespace(user_id=77, panel_user_uuid="panel-1")

        with (
            patch.object(account_delete, "_require_user_id", return_value=77),
            patch.object(
                account_delete, "_enforce_webapp_rate_limit", AsyncMock(return_value=None)
            ),
            patch.object(account_delete, "is_admin", AsyncMock(return_value=False)),
            patch.object(account_delete.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(
                account_delete.user_dal,
                "get_panel_user_uuids_for_user",
                AsyncMock(return_value=["panel-1"]),
            ),
            patch.object(
                account_delete.user_dal,
                "delete_user_and_relations",
                AsyncMock(side_effect=delete_db_user),
            ),
            patch.object(
                account_delete.message_log_dal,
                "create_message_log_no_commit",
                AsyncMock(),
            ) as log_mock,
            patch.object(account_delete, "_invalidate_webapp_user_caches", AsyncMock()) as inv_mock,
        ):
            response = await account_delete.account_delete_route(cast(web.Request, request))

        self.assertEqual(response.status, 200)
        body = json.loads(response.text or "{}")
        self.assertEqual(body, {"ok": True, "deleted": True})
        self.assertEqual(calls, [("panel", "panel-1", False), ("db", 77)])
        self.assertTrue(session.committed)
        self.assertFalse(session.rolled_back)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.cookies[WEBAPP_SESSION_COOKIE_NAME].value, "")
        self.assertEqual(response.cookies[WEBAPP_CSRF_COOKIE_NAME].value, "")
        inv_mock.assert_awaited_once()
        assert log_mock.await_args is not None
        log_payload = log_mock.await_args.args[1]
        self.assertIsNone(log_payload["user_id"])
        self.assertEqual(log_payload["event_type"], "user_self_delete_account")

    async def test_treats_already_absent_panel_user_as_deleted(self) -> None:
        session = FakeSession()
        panel_service = SimpleNamespace(
            delete_user_from_panel=AsyncMock(return_value=False),
            get_user_by_uuid_lookup=AsyncMock(return_value={"not_found": True}),
        )
        request = self._request(session, {"panel_service": panel_service})
        user = SimpleNamespace(user_id=77, panel_user_uuid="panel-gone")

        with (
            patch.object(account_delete, "_require_user_id", return_value=77),
            patch.object(
                account_delete, "_enforce_webapp_rate_limit", AsyncMock(return_value=None)
            ),
            patch.object(account_delete, "is_admin", AsyncMock(return_value=False)),
            patch.object(account_delete.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(
                account_delete.user_dal,
                "get_panel_user_uuids_for_user",
                AsyncMock(return_value=["panel-gone"]),
            ),
            patch.object(
                account_delete.user_dal,
                "delete_user_and_relations",
                AsyncMock(return_value=True),
            ),
            patch.object(
                account_delete.message_log_dal,
                "create_message_log_no_commit",
                AsyncMock(),
            ),
            patch.object(account_delete, "_invalidate_webapp_user_caches", AsyncMock()),
        ):
            response = await account_delete.account_delete_route(cast(web.Request, request))

        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.text or "{}"), {"ok": True, "deleted": True})
        self.assertTrue(session.committed)

    async def test_rejects_admin_self_deletion(self) -> None:
        session = FakeSession()
        request = self._request(session)
        user = SimpleNamespace(user_id=1, panel_user_uuid="panel-admin")

        with (
            patch.object(account_delete, "_require_user_id", return_value=1),
            patch.object(
                account_delete, "_enforce_webapp_rate_limit", AsyncMock(return_value=None)
            ),
            patch.object(account_delete, "is_admin", AsyncMock(return_value=True)),
            patch.object(account_delete.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(
                account_delete.user_dal,
                "delete_user_and_relations",
                AsyncMock(),
            ) as delete_mock,
        ):
            response = await account_delete.account_delete_route(cast(web.Request, request))

        self.assertEqual(response.status, 403)
        self.assertEqual(
            json.loads(response.text or "{}")["error"],
            "admin_account_delete_forbidden",
        )
        delete_mock.assert_not_awaited()
        self.assertTrue(session.rolled_back)
        self.assertFalse(session.committed)

    async def test_rejects_unauthenticated_request(self) -> None:
        session = FakeSession()
        request = self._request(session)
        with (
            patch.object(
                account_delete,
                "_require_user_id",
                side_effect=web.HTTPUnauthorized(text="unauthorized"),
            ),
            self.assertRaises(web.HTTPUnauthorized),
        ):
            await account_delete.account_delete_route(cast(web.Request, request))

    async def test_public_delete_account_page_renders_without_login(self) -> None:
        session = FakeSession()
        request = self._request(session)
        response = await account_delete.account_delete_page_route(cast(web.Request, request))

        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "text/html")
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        html_body = response.text or ""
        self.assertIn("nonce-123", html_body)
        self.assertIn("/api/account/delete", html_body)
        self.assertIn("<h1>FreemanVPN - Account deletion</h1>", html_body)
        self.assertIn("Transaction references", html_body)
        self.assertNotIn("up to 5 years", html_body)
        self.assertIn("https://t.me/support", html_body)

    async def test_delete_user_archives_succeeded_payments_without_pii(self) -> None:
        payment = SimpleNamespace(
            payment_id=501,
            provider="platega",
            provider_payment_id="pg-501",
            provider_method="sbp",
            amount=399.0,
            currency="RUB",
            status="succeeded",
            sale_mode="subscription",
            tariff_key="standard",
            created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        )
        added: list[object] = []

        class _FakeResult:
            def __init__(self, items: list[object] | None = None) -> None:
                self._items = items or []

            def scalars(self) -> _FakeResult:
                return self

            def all(self) -> list[object]:
                return self._items

            def scalar_one_or_none(self) -> object | None:
                return self._items[0] if self._items else None

        async def _execute(stmt: object) -> _FakeResult:
            sql = str(stmt)
            if "FROM payments" in sql and "payments.status" in sql:
                return _FakeResult([payment])
            return _FakeResult([])

        user = SimpleNamespace(user_id=77)
        session = SimpleNamespace(
            get=AsyncMock(return_value=None),
            execute=AsyncMock(side_effect=_execute),
            add=added.append,
            delete=AsyncMock(),
            flush=AsyncMock(),
        )
        with patch("db.dal.user_delete_dal.get_user_by_id", AsyncMock(return_value=user)):
            ok = await user_dal.delete_user_and_relations(cast(AsyncSession, session), 77)

        self.assertTrue(ok)
        self.assertEqual(len(added), 1)
        record = added[0]
        self.assertIsInstance(record, DeletedPaymentFiscalRecord)
        assert isinstance(record, DeletedPaymentFiscalRecord)
        self.assertEqual(record.original_payment_id, 501)
        self.assertEqual(record.provider, "platega")
        self.assertEqual(record.provider_payment_id, "pg-501")
        self.assertEqual(record.amount, 399.0)
        self.assertEqual(record.currency, "RUB")
        self.assertFalse(hasattr(record, "user_id"))

    async def test_returns_409_when_extension_operation_is_in_progress(self) -> None:
        session = FakeSession()
        request = self._request(session)
        user = SimpleNamespace(user_id=77, panel_user_uuid=None)

        with (
            patch.object(account_delete, "_require_user_id", return_value=77),
            patch.object(
                account_delete, "_enforce_webapp_rate_limit", AsyncMock(return_value=None)
            ),
            patch.object(account_delete, "is_admin", AsyncMock(return_value=False)),
            patch.object(account_delete.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(
                account_delete.user_dal,
                "get_panel_user_uuids_for_user",
                AsyncMock(return_value=[]),
            ),
            patch.object(
                account_delete.user_dal,
                "delete_user_and_relations",
                AsyncMock(side_effect=ValueError("extension_operation_in_progress")),
            ),
        ):
            response = await account_delete.account_delete_route(cast(web.Request, request))

        self.assertEqual(response.status, 409)
        self.assertEqual(
            json.loads(response.text or "{}")["error"],
            "extension_operation_in_progress",
        )
        self.assertTrue(session.rolled_back)
        self.assertFalse(session.committed)
