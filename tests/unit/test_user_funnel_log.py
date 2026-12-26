from __future__ import annotations

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp.test_utils import make_mocked_request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot.app.web.webapp import billing_subscription, funnel, subscription_gateway
from bot.app.web.webapp.subscription_access import SubscriptionAccess
from bot.infra import events
from bot.plugins import PluginContext
from bot.services import event_reactions_funnel, user_funnel_log
from bot.services.event_reactions import register_core_reactions
from db.models import MessageLog, User
from tests.support.settings_stub import settings_stub


class _OrmSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, item: object) -> None:
        self.added.append(item)

    async def execute(self, _stmt: object) -> SimpleNamespace:
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    async def scalar(self, _stmt: object) -> object:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def refresh(self, _item: object) -> None:
        return None


class _SessionFactory:
    def __init__(self, session: _OrmSession | None = None) -> None:
        self.session = session or _OrmSession()

    def __call__(self) -> _SessionFactory:
        return self

    async def __aenter__(self) -> _OrmSession:
        return self.session

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
        return False


def _context(session_factory: object) -> PluginContext:
    return PluginContext(
        settings=settings_stub(
            DEFAULT_LANGUAGE="en",
            DEFAULT_CURRENCY="RUB",
            SUBSCRIPTION_MINI_APP_URL="https://mini.example.test",
            REDIS_URL="",
        ),
        session_factory=session_factory,
        bot=SimpleNamespace(send_message=AsyncMock()),
        i18n=SimpleNamespace(gettext=lambda _lang, key, **_kw: key),
        services={
            "notification_service": SimpleNamespace(
                notify_trial_activation=AsyncMock(),
                notify_new_user_registration=AsyncMock(),
                notify_new_email_user_registration=AsyncMock(),
                notify_new_external_user_registration=AsyncMock(),
            ),
        },
    )


class UserFunnelLogTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        events.reset_subscribers()
        user_funnel_log.reset_funnel_log_throttles()

    def tearDown(self) -> None:
        events.reset_subscribers()
        user_funnel_log.reset_funnel_log_throttles()

    async def test_record_user_funnel_event_writes_message_log_and_throttles(self) -> None:
        factory = _SessionFactory()
        settings = settings_stub(REDIS_URL="")
        user = SimpleNamespace(user_id=42, username="alice", first_name="Alice")
        create_log = AsyncMock(return_value=SimpleNamespace(log_id=1))

        with (
            patch.object(user_funnel_log.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(user_funnel_log.message_log_dal, "create_message_log", create_log),
        ):
            first = await user_funnel_log.log_auth_login(
                factory, settings, user_id=42, method="email"
            )
            second = await user_funnel_log.log_auth_login(
                factory, settings, user_id=42, method="email"
            )

        self.assertTrue(first)
        self.assertFalse(second)
        create_log.assert_awaited_once()
        assert create_log.await_args is not None
        payload = create_log.await_args.args[1]
        self.assertEqual(payload["user_id"], 42)
        self.assertEqual(payload["telegram_username"], "alice")
        self.assertEqual(payload["telegram_first_name"], "Alice")
        self.assertEqual(payload["event_type"], user_funnel_log.FUNNEL_AUTH_LOGIN)
        self.assertEqual(payload["content"], "method=email")
        self.assertFalse(payload["is_admin_event"])

    async def test_once_per_user_skips_when_already_logged_in_db(self) -> None:
        factory = _SessionFactory()
        settings = settings_stub(REDIS_URL="")
        create_log = AsyncMock()

        with (
            patch.object(
                user_funnel_log.message_log_dal,
                "has_user_event",
                AsyncMock(return_value=True),
            ),
            patch.object(user_funnel_log.message_log_dal, "create_message_log", create_log),
        ):
            recorded = await user_funnel_log.record_user_funnel_event(
                factory,
                settings,
                user_id=42,
                event_type=user_funnel_log.FUNNEL_VPN_FIRST_CONNECTED,
                content="connected_at=2026-12-26T00:00:00+00:00",
                once_per_user=True,
            )

        self.assertFalse(recorded)
        create_log.assert_not_awaited()

    async def test_domain_events_write_funnel_entries_to_user_profile(self) -> None:
        factory = _SessionFactory()
        ctx = _context(factory)
        user = SimpleNamespace(
            user_id=42,
            username="alice",
            first_name="Alice",
            email="alice@example.test",
            telegram_id=10042,
        )
        recorded: list[dict[str, object]] = []

        async def _capture_log(_session: object, payload: dict[str, object]) -> SimpleNamespace:
            recorded.append(payload)
            return SimpleNamespace(log_id=len(recorded))

        with (
            patch.object(user_funnel_log.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(
                user_funnel_log.message_log_dal,
                "has_user_event",
                AsyncMock(return_value=False),
            ),
            patch.object(
                user_funnel_log.message_log_dal,
                "create_message_log",
                AsyncMock(side_effect=_capture_log),
            ),
            patch.object(
                event_reactions_funnel,
                "resolve_panel_event_user_id",
                AsyncMock(return_value=42),
            ),
            patch(
                "bot.services.event_reactions.user_dal.get_user_by_id", AsyncMock(return_value=user)
            ),
            patch(
                "bot.services.event_reactions.invalidate_webapp_user_caches",
                AsyncMock(),
            ),
            patch(
                "bot.services.event_reactions.payment_dal.get_payment_by_db_id",
                AsyncMock(return_value=None),
            ),
        ):
            register_core_reactions(ctx)
            await events.emit(
                events.USER_REGISTERED,
                {"user_id": 42, "registered_via": "email", "email": "alice@example.test"},
            )
            await events.emit(
                events.USER_REGISTERED,
                {"user_id": 42, "registered_via": "panel_sync"},
            )
            await events.emit(
                events.TRIAL_ACTIVATED,
                {
                    "user_id": 42,
                    "days": 7,
                    "traffic_gb": 10,
                    "end_date": datetime(2026, 12, 31, tzinfo=UTC).isoformat(),
                },
            )
            await events.emit(
                events.PANEL_WEBHOOK_RECEIVED,
                {
                    "event": "user.first_connected",
                    "panel_user_uuid": "uuid-1",
                    "occurred_at": "2026-12-26T09:00:00+00:00",
                },
            )
            await events.emit(
                events.PANEL_WEBHOOK_RECEIVED,
                {"event": "user.modified", "panel_user_uuid": "uuid-1"},
            )
            await events.emit(
                events.DEVICE_CONNECTED,
                {
                    "user_id": 42,
                    "subscription_id": 1,
                    "device_label": "iPhone",
                    "platform": "iOS",
                    "current_devices": 1,
                    "device_limit": 3,
                    "occurred_at": "2026-12-26T09:05:00+00:00",
                },
            )
            await events.emit(
                events.DEVICE_LIMIT_REACHED,
                {
                    "user_id": 42,
                    "subscription_id": 1,
                    "tariff_key": "standard",
                    "current_devices": 3,
                    "device_limit": 3,
                    "device_topup_available": True,
                    "occurred_at": "2026-12-26T09:06:00+00:00",
                },
            )
            await events.emit(
                events.PLANS_VIEWED,
                {"user_id": 42, "source": "webapp", "plans_count": 4, "tariff_key": "standard"},
            )
            await events.emit(
                events.PAYMENT_CANCELED,
                {
                    "user_id": 42,
                    "payment_db_id": 99,
                    "provider": "yookassa",
                    "status": "canceled",
                    "cancellation_reason": "expired_on_confirmation",
                },
            )
            await events.emit(
                events.SUBSCRIPTION_EXPIRED,
                {
                    "user_id": 42,
                    "subscription_id": 7,
                    "tariff_key": "standard",
                    "end_date": "2026-12-31T00:00:00+00:00",
                },
            )
            await events.emit(
                events.SUBSCRIPTION_LAPSED,
                {
                    "user_id": 42,
                    "subscription_id": 7,
                    "tariff_key": "standard",
                    "end_date": "2026-12-31T00:00:00+00:00",
                },
            )
            await events.emit(
                events.SUBSCRIPTION_AUTO_RENEW_FAILED,
                {
                    "user_id": 42,
                    "subscription_id": 7,
                    "provider": "yookassa",
                    "reason_code": "provider_rejected",
                    "retryable": False,
                    "occurred_at": "2026-12-26T09:10:00+00:00",
                },
            )

        event_types = [entry["event_type"] for entry in recorded]
        self.assertEqual(
            event_types,
            [
                user_funnel_log.FUNNEL_REGISTERED,
                user_funnel_log.FUNNEL_TRIAL_ACTIVATED,
                user_funnel_log.FUNNEL_VPN_FIRST_CONNECTED,
                user_funnel_log.FUNNEL_DEVICE_CONNECTED,
                user_funnel_log.FUNNEL_DEVICE_LIMIT_REACHED,
                user_funnel_log.FUNNEL_PLANS_VIEWED,
                user_funnel_log.FUNNEL_PAYMENT_CANCELED,
                user_funnel_log.FUNNEL_SUBSCRIPTION_EXPIRED,
                user_funnel_log.FUNNEL_SUBSCRIPTION_LAPSED,
                user_funnel_log.FUNNEL_AUTO_RENEW_FAILED,
            ],
        )
        self.assertEqual(recorded[0]["content"], "via=email")
        self.assertIn("days=7", str(recorded[1]["content"]))
        self.assertIn("connected_at=2026-12-26T09:00:00+00:00", str(recorded[2]["content"]))
        self.assertIn("device=iPhone", str(recorded[3]["content"]))
        self.assertIn("devices=3/3", str(recorded[4]["content"]))
        self.assertIn("plans_count=4", str(recorded[5]["content"]))
        self.assertIn("reason=expired_on_confirmation", str(recorded[6]["content"]))

    async def test_funnel_event_route_accepts_allowlisted_action_and_rejects_unknown(self) -> None:
        factory = _SessionFactory()
        settings = settings_stub(REDIS_URL="")
        user = SimpleNamespace(user_id=42, username="alice", first_name="Alice")
        create_log = AsyncMock(return_value=SimpleNamespace(log_id=1))

        request = make_mocked_request(
            "POST",
            "/api/funnel/events",
            app={"settings": settings, "async_session_factory": factory},
        )
        request._read_bytes = json.dumps(
            {"action": "app_download_click", "screen": "install"}
        ).encode("utf-8")

        with (
            patch.object(funnel, "_require_user_id", return_value=42),
            patch.object(funnel, "check_request_limits", AsyncMock(return_value=None)),
            patch.object(user_funnel_log.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(user_funnel_log.message_log_dal, "create_message_log", create_log),
        ):
            response = await funnel.funnel_event_route(request)

        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.text), {"ok": True})
        create_log.assert_awaited_once()
        assert create_log.await_args is not None
        payload = create_log.await_args.args[1]
        self.assertEqual(payload["event_type"], user_funnel_log.FUNNEL_APP_DOWNLOAD_CLICK)
        self.assertEqual(payload["content"], "screen=install")

        bad_request = make_mocked_request(
            "POST",
            "/api/funnel/events",
            app={"settings": settings, "async_session_factory": factory},
        )
        bad_request._read_bytes = json.dumps(
            {"action": "arbitrary_unknown_event", "screen": "install"}
        ).encode("utf-8")
        with (
            patch.object(funnel, "_require_user_id", return_value=42),
            patch.object(funnel, "check_request_limits", AsyncMock(return_value=None)),
        ):
            with self.assertRaises(Exception) as exc_ctx:
                await funnel.funnel_event_route(bad_request)
            self.assertEqual(getattr(exc_ctx.exception, "status", None), 400)

    async def test_subscription_gateway_logs_config_fetched_for_vpn_client(self) -> None:
        factory = _SessionFactory()
        settings = settings_stub(
            SUBSCRIPTION_GATEWAY_ENABLED=True,
            SUBSCRIPTION_GATEWAY_REWRITE_PROFILE_PAGE_URL=False,
            trusted_proxies=(),
            REDIS_URL="",
        )
        request = make_mocked_request(
            "GET",
            "/s/0123456789abcdef0123456789abcdef",
            headers={"User-Agent": "Happ/2.1.0"},
            match_info={"share_token": "0123456789abcdef0123456789abcdef"},
            app={"settings": settings, "async_session_factory": factory},
        )
        access = SubscriptionAccess(
            token="0123456789abcdef0123456789abcdef",
            panel_user_uuid="uuid-1",
            panel_short_uuid="short-1",
            panel_url="https://panel.example/sub/short-1",
            username="alice",
            user_id=42,
        )
        delivered = SimpleNamespace(status=200, body=b"vless://config", headers={})
        log_fetch = AsyncMock(return_value=True)

        with (
            patch.object(subscription_gateway, "_rate_limited", AsyncMock(return_value=None)),
            patch.object(
                subscription_gateway,
                "resolve_subscription_access",
                AsyncMock(return_value=access),
            ),
            patch.object(
                subscription_gateway.SubscriptionDeliveryService,
                "deliver",
                AsyncMock(return_value=delivered),
            ),
            patch.object(subscription_gateway, "log_subscription_config_fetched", log_fetch),
        ):
            response = await subscription_gateway.subscription_gateway_route(request)

        self.assertEqual(response.status, 200)
        log_fetch.assert_awaited_once_with(factory, settings, user_id=42, client="happ")

    async def test_webapp_trial_failure_logs_trial_failed_reason(self) -> None:
        factory = _SessionFactory()
        settings = settings_stub(
            TRIAL_ENABLED=True,
            TRIAL_DURATION_DAYS=7,
            TRIAL_PAYMENT_ENABLED=False,
            TRIAL_WITHOUT_OAUTH_ENABLED=True,
            DEFAULT_LANGUAGE="en",
            REDIS_URL="",
        )
        db_user = SimpleNamespace(user_id=42, is_banned=False, language_code="en")
        subscription_service = SimpleNamespace(
            activate_trial_subscription=AsyncMock(
                return_value={"activated": False, "message_key": "trial_captcha_required"}
            )
        )
        request = SimpleNamespace(
            app={
                "settings": settings,
                "async_session_factory": factory,
                "subscription_service": subscription_service,
            }
        )
        log_failed = AsyncMock(return_value=True)

        with (
            patch.object(billing_subscription, "_require_user_id", return_value=42),
            patch.object(
                billing_subscription,
                "_enforce_webapp_rate_limit",
                AsyncMock(return_value=None),
            ),
            patch.object(
                billing_subscription.user_dal,
                "get_user_by_id",
                AsyncMock(return_value=db_user),
            ),
            patch.object(
                billing_subscription,
                "_trial_oauth_required_reason_for_user",
                AsyncMock(return_value=None),
            ),
            patch.object(billing_subscription, "_localized_webapp_message", return_value="Captcha"),
            patch.object(billing_subscription, "log_trial_failed", log_failed),
        ):
            response = await billing_subscription.activate_trial_route(request)

        self.assertEqual(response.status, 403)
        log_failed.assert_awaited_once_with(
            factory,
            settings,
            user_id=42,
            source="webapp",
            reason="trial_captcha_required",
        )

    async def test_webapp_trial_failure_closes_outer_session_before_logging(self) -> None:
        session_open = False
        log_saw_open_session: list[bool] = []

        class _TrackingFactory:
            def __call__(self) -> _TrackingFactory:
                return self

            async def __aenter__(self) -> _OrmSession:
                nonlocal session_open
                session_open = True
                return _OrmSession()

            async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
                nonlocal session_open
                session_open = False
                return False

        async def _fake_log_trial_failed(*_args: object, **_kwargs: object) -> bool:
            log_saw_open_session.append(session_open)
            return True

        settings = settings_stub(
            TRIAL_ENABLED=True,
            TRIAL_DURATION_DAYS=7,
            TRIAL_PAYMENT_ENABLED=False,
            TRIAL_WITHOUT_OAUTH_ENABLED=True,
            DEFAULT_LANGUAGE="en",
            REDIS_URL="",
        )
        db_user = SimpleNamespace(user_id=42, is_banned=False, language_code="en")
        subscription_service = SimpleNamespace(
            activate_trial_subscription=AsyncMock(
                return_value={"activated": False, "message_key": "trial_captcha_required"}
            )
        )
        request = SimpleNamespace(
            app={
                "settings": settings,
                "async_session_factory": _TrackingFactory(),
                "subscription_service": subscription_service,
            }
        )

        with (
            patch.object(billing_subscription, "_require_user_id", return_value=42),
            patch.object(
                billing_subscription,
                "_enforce_webapp_rate_limit",
                AsyncMock(return_value=None),
            ),
            patch.object(
                billing_subscription.user_dal,
                "get_user_by_id",
                AsyncMock(return_value=db_user),
            ),
            patch.object(
                billing_subscription,
                "_trial_oauth_required_reason_for_user",
                AsyncMock(return_value=None),
            ),
            patch.object(billing_subscription, "_localized_webapp_message", return_value="Captcha"),
            patch.object(billing_subscription, "log_trial_failed", _fake_log_trial_failed),
        ):
            response = await billing_subscription.activate_trial_route(request)

        self.assertEqual(response.status, 403)
        self.assertEqual(log_saw_open_session, [False])

    async def test_registered_funnel_persists_with_uncommitted_user_and_reverts_on_rollback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "funnel_test.sqlite3"
            engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
            async with engine.begin() as conn:
                await conn.run_sync(
                    lambda sync_conn: User.metadata.create_all(
                        sync_conn,
                        tables=[User.__table__, MessageLog.__table__],
                    )
                )
            factory = async_sessionmaker(engine, expire_on_commit=False)
            ctx = _context(factory)

            try:
                register_core_reactions(ctx)

                # 1. Committed registration: log_registered_in_session writes inside the same
                # transaction while USER_REGISTERED fires before commit (matching
                # user_dal.create_user). Separate connections cannot see uncommitted rows.
                async with factory() as session:
                    user = User(
                        user_id=101,
                        email="new@example.test",
                        username="newuser",
                        first_name="New",
                        referral_code="REF101",
                    )
                    session.add(user)
                    await session.flush()
                    written = await user_funnel_log.log_registered_in_session(
                        session,
                        user=user,
                        registered_via="email",
                    )
                    self.assertTrue(written)
                    await events.emit(
                        events.USER_REGISTERED,
                        {"user_id": 101, "registered_via": "email", "email": "new@example.test"},
                    )
                    await session.commit()

                # A late/duplicate post-commit USER_REGISTERED event must not duplicate the log.
                await events.emit(
                    events.USER_REGISTERED,
                    {"user_id": 101, "registered_via": "email", "email": "new@example.test"},
                )

                async with factory() as verify_session:
                    rows = (
                        (
                            await verify_session.execute(
                                select(MessageLog).where(
                                    MessageLog.user_id == 101,
                                    MessageLog.event_type == user_funnel_log.FUNNEL_REGISTERED,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].content, "via=email")

                # 2. Aborted registration: rolling back leaves zero funnel:registered rows.
                async with factory() as session:
                    aborted = User(
                        user_id=102,
                        email="aborted@example.test",
                        referral_code="REF102",
                    )
                    session.add(aborted)
                    await session.flush()
                    await user_funnel_log.log_registered_in_session(
                        session,
                        user=aborted,
                        registered_via="email",
                    )
                    await session.rollback()

                async with factory() as verify_session:
                    aborted_rows = (
                        (
                            await verify_session.execute(
                                select(MessageLog).where(MessageLog.user_id == 102)
                            )
                        )
                        .scalars()
                        .all()
                    )
                self.assertEqual(aborted_rows, [])

                # 3. Subscription config fetched is recorded at most once per user even after
                # in-process throttle clears.
                first_fetch = await user_funnel_log.log_subscription_config_fetched(
                    factory,
                    ctx.settings,
                    user_id=101,
                    client="happ",
                )
                user_funnel_log.reset_funnel_log_throttles()
                second_fetch = await user_funnel_log.log_subscription_config_fetched(
                    factory,
                    ctx.settings,
                    user_id=101,
                    client="happ",
                )
                self.assertTrue(first_fetch)
                self.assertFalse(second_fetch)
            finally:
                await engine.dispose()

    async def test_payment_canceled_throttles_by_provider_payment_id_when_db_id_missing(
        self,
    ) -> None:
        factory = _SessionFactory()
        ctx = _context(factory)
        user = SimpleNamespace(user_id=42, username="alice", first_name="Alice")
        create_log = AsyncMock(return_value=SimpleNamespace(log_id=1))

        with (
            patch.object(user_funnel_log.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(user_funnel_log.message_log_dal, "create_message_log", create_log),
            patch(
                "bot.services.event_reactions.invalidate_webapp_user_caches",
                AsyncMock(),
            ),
        ):
            register_core_reactions(ctx)
            payload = {
                "user_id": 42,
                "provider": "yookassa",
                "provider_payment_id": "prov-123",
                "status": "canceled",
            }
            await events.emit(events.PAYMENT_CANCELED, payload)
            await events.emit(events.PAYMENT_CANCELED, payload)

        create_log.assert_awaited_once()

    def test_detected_client_label_distinguishes_v2rayn_from_v2ray(self) -> None:
        request = make_mocked_request(
            "GET",
            "/s/token",
            headers={"User-Agent": "v2rayN/6.50"},
        )
        self.assertEqual(subscription_gateway._detected_client_label(request), "v2rayn")

    async def test_create_user_enqueues_registered_funnel_in_same_session(self) -> None:
        from db.dal import user_dal

        fake_user = SimpleNamespace(
            user_id=505,
            username="bob",
            first_name="Bob",
            referred_by_id=None,
        )
        insert_result = MagicMock()
        insert_result.first.return_value = (505,)
        session = MagicMock()
        session.execute = AsyncMock(return_value=insert_result)

        with (
            patch.object(user_dal, "get_user_by_id", AsyncMock(return_value=fake_user)),
            patch.object(
                user_funnel_log,
                "log_registered_in_session",
                AsyncMock(return_value=True),
            ) as log_reg,
        ):
            _user, created = await user_dal.create_user(
                session,
                {
                    "user_id": 505,
                    "telegram_id": 505,
                    "language_code": "en",
                    "referral_code": "REF505",
                },
            )

        self.assertTrue(created)
        log_reg.assert_awaited_once_with(
            session,
            user=fake_user,
            registered_via="telegram",
            referred_by_id=None,
            partner_user_id=None,
        )

    async def test_bot_trial_captcha_preserves_actual_error_code(self) -> None:
        from bot.handlers.user import trial_captcha_handler, trial_handler
        from bot.services.trial_captcha import TrialCaptchaError

        callback = SimpleNamespace(
            from_user=SimpleNamespace(id=10042),
            data="main_action:request_trial",
            message=SimpleNamespace(),
            answer=AsyncMock(),
        )
        i18n = SimpleNamespace(gettext=lambda _lang, key, **_kw: key)
        settings = settings_stub(
            TRIAL_ENABLED=True,
            TRIAL_PAYMENT_ENABLED=False,
            TRIAL_CAPTCHA_ENABLED=True,
            DEFAULT_LANGUAGE="en",
            REDIS_URL="",
        )
        subscription_service = SimpleNamespace(
            has_trial_blocking_subscription=AsyncMock(return_value=False),
            activate_trial_subscription=AsyncMock(),
        )
        session = _OrmSession()
        log_failed = AsyncMock(return_value=True)

        with (
            patch.object(
                trial_handler,
                "require_telegram_account_id",
                AsyncMock(return_value=42),
            ),
            patch.object(
                trial_captcha_handler,
                "captcha_verified",
                AsyncMock(side_effect=TrialCaptchaError("trial_captcha_unavailable", 503)),
            ),
            patch.object(trial_handler, "log_trial_failed_in_session", log_failed),
        ):
            await trial_handler.request_trial_confirmation_handler(
                cast(Any, callback),
                cast(Any, settings),
                {"current_language": "en", "i18n_instance": i18n},
                cast(Any, subscription_service),
                cast(Any, session),
                state=None,
            )

        log_failed.assert_awaited_once_with(
            session,
            settings,
            user_id=42,
            source="bot",
            reason="trial_captcha_unavailable",
        )
        subscription_service.activate_trial_subscription.assert_not_awaited()

    async def test_malformed_integer_strings_do_not_raise(self) -> None:
        self.assertIsNone(event_reactions_funnel._int_value("--5"))
        self.assertIsNone(event_reactions_funnel._int_value("²"))
        self.assertIsNone(event_reactions_funnel._int_value(True))
        self.assertEqual(event_reactions_funnel._int_value("-7"), -7)

        session = _OrmSession()
        get_by_tg = AsyncMock()
        with patch.object(user_funnel_log.user_dal, "get_user_by_telegram_id", get_by_tg):
            for bad in ("--5", "²", True, ""):
                resolved = await user_funnel_log.resolve_panel_event_user_id(
                    cast(Any, session),
                    telegram_id=cast(Any, bad),
                )
                self.assertIsNone(resolved)
        get_by_tg.assert_not_awaited()

    async def test_transient_db_failure_releases_throttle_for_retry(self) -> None:
        factory = _SessionFactory()
        settings = settings_stub(REDIS_URL="")
        user = SimpleNamespace(user_id=42, username="alice", first_name="Alice")
        create_log = AsyncMock(
            side_effect=[None, RuntimeError("db timeout"), SimpleNamespace(log_id=1)]
        )

        with (
            patch.object(user_funnel_log.user_dal, "get_user_by_id", AsyncMock(return_value=user)),
            patch.object(user_funnel_log.message_log_dal, "create_message_log", create_log),
        ):
            first = await user_funnel_log.log_auth_login(
                factory, settings, user_id=42, method="email"
            )
            second = await user_funnel_log.log_auth_login(
                factory, settings, user_id=42, method="email"
            )
            third = await user_funnel_log.log_auth_login(
                factory, settings, user_id=42, method="email"
            )
            fourth = await user_funnel_log.log_auth_login(
                factory, settings, user_id=42, method="email"
            )

        self.assertFalse(first)
        self.assertFalse(second)
        self.assertTrue(third)
        self.assertFalse(fourth)
        self.assertEqual(create_log.await_count, 3)
