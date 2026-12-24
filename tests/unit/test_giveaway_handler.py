from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

from aiogram import types
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChatMember
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.handlers.user.giveaway import giveaway_join_callback
from bot.keyboards.inline.user_keyboards_menus import get_main_menu_inline_keyboard
from bot.middlewares.i18n import JsonI18n
from bot.services.giveaway_service import (
    get_admin_giveaway_overview,
    get_user_giveaway_status,
    record_giveaway_join,
    render_giveaway_csv,
)
from bot.services.subscription_service_impl.core import SubscriptionService
from config.settings import Settings
from db.base import Base
from db.models import MessageLog, Payment, Subscription, User
from db.partner_models import PartnerClient, PartnerProfile


def _settings(**overrides: Any) -> Settings:
    return Settings(
        _env_file=None,
        BOT_TOKEN="123456789:AA_test_bot_token",
        POSTGRES_USER="test",
        POSTGRES_PASSWORD="test",
        **overrides,
    )


@asynccontextmanager
async def _sqlite_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


def _make_callback(
    *,
    telegram_id: int = 5001,
    username: str = "alice",
    first_name: str = "Alice",
    bot: Any = None,
) -> Any:
    message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
    return SimpleNamespace(
        from_user=SimpleNamespace(id=telegram_id, username=username, first_name=first_name),
        data="giveaway:join",
        message=message,
        bot=bot,
        answer=AsyncMock(),
    )


def test_main_menu_shows_giveaway_button_only_when_enabled() -> None:
    i18n = JsonI18n(str(Path("locales")), default="en")

    disabled_markup = get_main_menu_inline_keyboard("ru", i18n, _settings(GIVEAWAY_ENABLED=False))
    disabled_callbacks = [
        btn.callback_data
        for row in disabled_markup.inline_keyboard
        for btn in row
        if btn.callback_data
    ]
    assert "giveaway:join" not in disabled_callbacks

    enabled_markup = get_main_menu_inline_keyboard("ru", i18n, _settings(GIVEAWAY_ENABLED=True))
    enabled_callbacks = [
        btn.callback_data
        for row in enabled_markup.inline_keyboard
        for btn in row
        if btn.callback_data
    ]
    assert "giveaway:join" in enabled_callbacks


def test_giveaway_join_inactive_returns_alert_without_logging() -> None:
    async def run() -> None:
        i18n = JsonI18n(str(Path("locales")), default="ru")
        callback = _make_callback()
        sub_service = cast(
            SubscriptionService, SimpleNamespace(has_active_subscription=AsyncMock())
        )

        async with _sqlite_session() as session:
            session.add(User(user_id=10, telegram_id=5001, username="alice"))
            await session.commit()

            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                _settings(GIVEAWAY_ENABLED=False),
                {"current_language": "ru", "i18n_instance": i18n},
                sub_service,
                session,
            )

            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert logs == []
            callback.answer.assert_awaited_once_with(
                i18n.gettext("ru", "giveaway_inactive"),
                show_alert=True,
            )

    asyncio.run(run())


def test_giveaway_join_blocks_non_member_and_sends_subscribe_prompt() -> None:
    async def run() -> None:
        i18n = JsonI18n(str(Path("locales")), default="ru")
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="left"))
        )
        callback = _make_callback(bot=bot)
        sub_service = cast(
            SubscriptionService,
            SimpleNamespace(has_active_subscription=AsyncMock(return_value=True)),
        )

        async with _sqlite_session() as session:
            session.add(User(user_id=11, telegram_id=5001, username="alice"))
            await session.commit()

            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                _settings(
                    GIVEAWAY_ENABLED=True,
                    GIVEAWAY_SLUG="giveaway-ym",
                    GIVEAWAY_CHANNEL_CHAT_ID="@mrfreemanvpn",
                    GIVEAWAY_CHANNEL_URL="https://t.me/mrfreemanvpn",
                ),
                {"current_language": "ru", "i18n_instance": i18n},
                sub_service,
                session,
            )

            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert logs == []
            bot.get_chat_member.assert_awaited_once_with("@mrfreemanvpn", 5001)
            callback.message.answer.assert_awaited_once()
            reply_markup = callback.message.answer.await_args.kwargs["reply_markup"]
            urls = [btn.url for row in reply_markup.inline_keyboard for btn in row if btn.url]
            assert urls == ["https://t.me/mrfreemanvpn"]
            callback.answer.assert_awaited_once_with(
                i18n.gettext("ru", "giveaway_channel_required_alert"),
                show_alert=True,
            )

    asyncio.run(run())


def test_giveaway_join_channel_api_error_does_not_record_entry() -> None:
    async def run() -> None:
        i18n = JsonI18n(str(Path("locales")), default="en")
        err = TelegramBadRequest(
            method=GetChatMember(chat_id="@mrfreemanvpn", user_id=5001),
            message="Bad Request: chat not found",
        )
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=err))
        callback = _make_callback(bot=bot)
        sub_service = cast(
            SubscriptionService,
            SimpleNamespace(has_active_subscription=AsyncMock(return_value=True)),
        )

        async with _sqlite_session() as session:
            session.add(User(user_id=12, telegram_id=5001, username="alice"))
            await session.commit()

            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                _settings(
                    GIVEAWAY_ENABLED=True,
                    GIVEAWAY_CHANNEL_CHAT_ID="@mrfreemanvpn",
                ),
                {"current_language": "en", "i18n_instance": i18n},
                sub_service,
                session,
            )

            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert logs == []
            callback.answer.assert_awaited_once_with(
                i18n.gettext("en", "giveaway_channel_check_failed"),
                show_alert=True,
            )

    asyncio.run(run())


def test_giveaway_join_records_entry_once_and_reports_tickets() -> None:
    async def run() -> None:
        i18n = JsonI18n(str(Path("locales")), default="ru")
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member"))
        )
        callback = _make_callback(bot=bot)
        sub_service = cast(
            SubscriptionService,
            SimpleNamespace(has_active_subscription=AsyncMock(return_value=True)),
        )
        cfg = _settings(
            GIVEAWAY_ENABLED=True,
            GIVEAWAY_SLUG="giveaway-ym",
            GIVEAWAY_CHANNEL_CHAT_ID="-1001234567890",
        )

        async with _sqlite_session() as session:
            now = datetime.now(UTC)
            session.add(User(user_id=13, telegram_id=5001, username="alice", first_name="Alice"))
            session.add(
                Subscription(
                    user_id=13,
                    panel_user_uuid="p-13",
                    start_date=now - timedelta(days=1),
                    end_date=now + timedelta(days=29),
                    is_active=True,
                    provider="yookassa",
                    tariff_key="standard",
                )
            )
            await session.commit()

            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                cfg,
                {"current_language": "ru", "i18n_instance": i18n},
                sub_service,
                session,
            )
            # Second tap must be idempotent and report current ticket count.
            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                cfg,
                {"current_language": "ru", "i18n_instance": i18n},
                sub_service,
                session,
            )

            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert len(logs) == 1
            assert logs[0].user_id == 13
            assert logs[0].event_type == "giveaway_join"
            assert logs[0].content == "slug=giveaway-ym telegram_id=5001 channel_verified=true"
            bot.get_chat_member.assert_any_await(-1001234567890, 5001)
            assert callback.answer.await_count == 2
            assert callback.answer.await_args_list[0].args == (
                i18n.gettext(
                    "ru",
                    "giveaway_joined_active_tickets",
                    total=1,
                    base=1,
                    payment=0,
                    referrals=0,
                ),
            )
            assert callback.answer.await_args_list[1].args == (
                i18n.gettext(
                    "ru",
                    "giveaway_already_joined_tickets",
                    total=1,
                    base=1,
                    payment=0,
                    referrals=0,
                ),
            )

    asyncio.run(run())


def test_giveaway_join_without_channel_and_without_active_access() -> None:
    async def run() -> None:
        i18n = JsonI18n(str(Path("locales")), default="en")
        callback = _make_callback(bot=None)
        sub_service = cast(
            SubscriptionService,
            SimpleNamespace(has_active_subscription=AsyncMock(return_value=False)),
        )

        async with _sqlite_session() as session:
            session.add(User(user_id=14, telegram_id=5001, username="alice"))
            await session.commit()

            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                _settings(GIVEAWAY_ENABLED=True, GIVEAWAY_SLUG="stage-sim"),
                {"current_language": "en", "i18n_instance": i18n},
                sub_service,
                session,
            )

            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert len(logs) == 1
            assert (
                logs[0].content == "slug=stage-sim telegram_id=5001 channel_verified=not_configured"
            )
            callback.answer.assert_awaited_once_with(
                i18n.gettext("en", "giveaway_joined_need_access"),
                show_alert=True,
            )

    asyncio.run(run())


def test_giveaway_service_counts_tickets_for_payments_and_connected_partner_friends() -> None:
    async def run() -> None:
        now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
        cfg = _settings(
            GIVEAWAY_ENABLED=True,
            GIVEAWAY_SLUG="giveaway-ym",
            GIVEAWAY_STARTS_AT="2026-05-01T00:00:00Z",
            GIVEAWAY_ENDS_AT="2026-05-15T23:59:59Z",
            GIVEAWAY_MIN_PAYMENT_RUB=199.0,
            GIVEAWAY_MIN_PAYMENT_XTR=200,
        )

        async with _sqlite_session() as session:
            alice = User(
                user_id=100,
                telegram_id=100001,
                username="alice_vpn",
                registration_date=datetime(2026, 1, 1, tzinfo=UTC),
            )
            friend_connected = User(
                user_id=101,
                telegram_id=100002,
                username="bob_connected",
                registration_date=datetime(2026, 5, 2, tzinfo=UTC),
            )
            friend_no_vpn = User(
                user_id=102,
                telegram_id=100003,
                username="charlie_novpn",
                registration_date=datetime(2026, 5, 3, tzinfo=UTC),
            )
            stars_buyer = User(
                user_id=103,
                telegram_id=100004,
                username=None,
                registration_date=datetime(2026, 5, 4, tzinfo=UTC),
            )
            session.add_all([alice, friend_connected, friend_no_vpn, stars_buyer])
            await session.flush()

            partner = PartnerProfile(
                partner_id=1,
                user_id=100,
                status="active",
                commission_bps=1500,
                partner_code="p_alice",
                display_label_snapshot="Alice",
            )
            session.add(partner)
            await session.flush()

            session.add_all(
                [
                    PartnerClient(
                        partner_id=1,
                        client_user_id=101,
                        public_client_id="cli_101",
                        public_label_snapshot="Bob",
                        source="partner_telegram_link",
                        attributed_at=datetime(2026, 5, 2, 10, 0, tzinfo=UTC),
                    ),
                    PartnerClient(
                        partner_id=1,
                        client_user_id=102,
                        public_client_id="cli_102",
                        public_label_snapshot="Charlie",
                        source="partner_web_link",
                        attributed_at=datetime(2026, 5, 3, 10, 0, tzinfo=UTC),
                    ),
                    Subscription(
                        user_id=100,
                        panel_user_uuid="p-100",
                        start_date=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
                        end_date=datetime(2026, 6, 1, 12, 0, tzinfo=UTC),
                        is_active=True,
                        provider="yookassa",
                        tariff_key="standard",
                        last_connected_at=datetime(2026, 5, 2, 12, 0, tzinfo=UTC),
                    ),
                    Subscription(
                        user_id=101,
                        panel_user_uuid="p-101",
                        start_date=datetime(2026, 5, 2, 10, 5, tzinfo=UTC),
                        end_date=datetime(2026, 5, 12, 10, 5, tzinfo=UTC),
                        is_active=True,
                        provider="trial",
                        status_from_panel="TRIAL",
                        last_connected_at=datetime(2026, 5, 2, 11, 0, tzinfo=UTC),
                    ),
                    Subscription(
                        user_id=102,
                        panel_user_uuid="p-102",
                        start_date=datetime(2026, 5, 3, 10, 5, tzinfo=UTC),
                        end_date=datetime(2026, 5, 13, 10, 5, tzinfo=UTC),
                        is_active=True,
                        provider="trial",
                        status_from_panel="TRIAL",
                    ),
                    Subscription(
                        user_id=103,
                        panel_user_uuid="p-103",
                        start_date=datetime(2026, 5, 4, 10, 5, tzinfo=UTC),
                        end_date=datetime(2026, 6, 4, 10, 5, tzinfo=UTC),
                        is_active=True,
                        provider="stars",
                        tariff_key="standard",
                    ),
                    # Two qualifying RUB payments for Alice -> +3 ONCE.
                    Payment(
                        user_id=100,
                        provider="yookassa",
                        amount=199.0,
                        currency="RUB",
                        status="succeeded",
                        sale_mode="subscription@standard|d30",
                        tariff_key="standard",
                        created_at=datetime(2026, 5, 2, 12, 0, tzinfo=UTC),
                    ),
                    Payment(
                        user_id=100,
                        provider="yookassa",
                        amount=499.0,
                        currency="RUB",
                        status="succeeded",
                        sale_mode="subscription@standard|d90",
                        tariff_key="standard",
                        created_at=datetime(2026, 5, 5, 12, 0, tzinfo=UTC),
                    ),
                    # Gift & topup for Bob -> 0 payment tickets.
                    Payment(
                        user_id=101,
                        provider="yookassa",
                        amount=199.0,
                        currency="RUB",
                        status="succeeded",
                        sale_mode="subscription@standard|gift|d30",
                        tariff_key="standard",
                        created_at=datetime(2026, 5, 3, 12, 0, tzinfo=UTC),
                    ),
                    # Stars payment for user 103 -> +3 tickets.
                    Payment(
                        user_id=103,
                        provider="stars",
                        amount=200.0,
                        currency="XTR",
                        status="succeeded",
                        sale_mode="subscription@standard|d30",
                        tariff_key="standard",
                        created_at=datetime(2026, 5, 4, 12, 0, tzinfo=UTC),
                    ),
                ]
            )
            await session.commit()

            await record_giveaway_join(
                session, alice, slug="giveaway-ym", channel_verified="not_configured"
            )
            await record_giveaway_join(
                session, stars_buyer, slug="giveaway-ym", channel_verified="not_configured"
            )
            # Align join log timestamps inside the giveaway window.
            logs = (await session.execute(select(MessageLog))).scalars().all()
            for idx, log in enumerate(logs):
                log.timestamp = datetime(2026, 5, 5 + idx, 9, 0, tzinfo=UTC)
            await session.commit()

            alice_status = await get_user_giveaway_status(session, cfg, alice, now=now)
            assert alice_status.eligible is True
            assert alice_status.base_tickets == 1
            assert alice_status.payment_tickets == 3
            assert alice_status.qualified_referrals_count == 1
            assert alice_status.referral_tickets == 2
            assert alice_status.total_tickets == 6

            overview = await get_admin_giveaway_overview(session, cfg, now=now)
            assert overview.confirmations_total == 2
            assert overview.eligible_participants == 2
            assert overview.total_tickets == 10
            assert overview.participants[0].ticket_from == 1
            assert overview.participants[0].ticket_to == 6
            assert overview.participants[1].ticket_from == 7
            assert overview.participants[1].ticket_to == 10
            assert overview.participants[1].masked_participant == "ID ***0004"

            public_csv = render_giveaway_csv(overview, kind="public")
            internal_csv = render_giveaway_csv(overview, kind="internal")
            assert "@al***pn" in public_csv
            assert "ID ***0004" in public_csv
            assert "alice_vpn" not in public_csv
            assert "alice_vpn" in internal_csv

    asyncio.run(run())


def test_giveaway_classifies_referral_and_gift_providers_as_bonus() -> None:
    async def run() -> None:
        now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
        cfg = _settings(GIVEAWAY_ENABLED=True, GIVEAWAY_SLUG="giveaway-ym")

        async with _sqlite_session() as session:
            for offset, provider in enumerate(("referral", "admin_gift", "gift"), start=1):
                uid = 200 + offset
                user = User(
                    user_id=uid,
                    telegram_id=200000 + offset,
                    username=f"bonus_user_{offset}",
                    registration_date=now,
                )
                session.add(user)
                await session.flush()
                session.add(
                    Subscription(
                        user_id=uid,
                        panel_user_uuid=f"p-{uid}",
                        start_date=now,
                        end_date=now + timedelta(days=3),
                        is_active=True,
                        provider=provider,
                        status_from_panel="ACTIVE",
                    )
                )
                await record_giveaway_join(
                    session,
                    user,
                    slug="giveaway-ym",
                    channel_verified="not_configured",
                    telegram_username=user.username,
                )
                status = await get_user_giveaway_status(session, cfg, user, now=now)
                assert status.eligible is True
                assert status.active_access_status == "bonus"
                assert status.base_tickets == 1
                assert status.total_tickets == 1

    asyncio.run(run())


def test_admin_overview_includes_participants_confirmed_outside_payment_window() -> None:
    async def run() -> None:
        now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
        cfg = _settings(
            GIVEAWAY_ENABLED=True,
            GIVEAWAY_SLUG="giveaway",
            GIVEAWAY_STARTS_AT="2026-05-01T00:00:00Z",
            GIVEAWAY_ENDS_AT="2026-05-15",
            GIVEAWAY_MIN_PAYMENT_RUB=199.0,
        )

        async with _sqlite_session() as session:
            early_user = User(
                user_id=301,
                telegram_id=300001,
                username="early_bird",
                registration_date=datetime(2026, 4, 20, tzinfo=UTC),
            )
            other_slug_user = User(
                user_id=302,
                telegram_id=300002,
                username="other_campaign",
                registration_date=datetime(2026, 5, 2, tzinfo=UTC),
            )
            session.add_all([early_user, other_slug_user])
            await session.flush()
            session.add_all(
                [
                    Subscription(
                        user_id=301,
                        panel_user_uuid="p-301",
                        start_date=datetime(2026, 4, 20, tzinfo=UTC),
                        end_date=datetime(2026, 6, 20, tzinfo=UTC),
                        is_active=True,
                        provider="yookassa",
                        tariff_key="standard",
                    ),
                    # Payment made on the date-only GIVEAWAY_ENDS_AT day must still qualify.
                    Payment(
                        user_id=301,
                        provider="yookassa",
                        amount=199.0,
                        currency="RUB",
                        status="succeeded",
                        sale_mode="subscription@standard|d30",
                        tariff_key="standard",
                        created_at=datetime(2026, 5, 15, 18, 30, tzinfo=UTC),
                    ),
                ]
            )
            await session.commit()

            await record_giveaway_join(
                session, early_user, slug="giveaway", channel_verified="not_configured"
            )
            await record_giveaway_join(
                session, other_slug_user, slug="giveaway-2", channel_verified="not_configured"
            )
            logs = (await session.execute(select(MessageLog))).scalars().all()
            # Simulate confirmation recorded before GIVEAWAY_STARTS_AT.
            for log in logs:
                log.timestamp = datetime(2026, 4, 25, 10, 0, tzinfo=UTC)
            await session.commit()

            user_status = await get_user_giveaway_status(session, cfg, early_user, now=now)
            assert user_status.joined is True
            assert user_status.eligible is True
            assert user_status.payment_tickets == 3
            assert user_status.total_tickets == 4

            overview = await get_admin_giveaway_overview(session, cfg, now=now)
            assert overview.confirmations_total == 1
            assert overview.eligible_participants == 1
            assert [p.user_id for p in overview.participants] == [301]
            assert overview.participants[0].total_tickets == 4

    asyncio.run(run())


def test_giveaway_join_upgrades_channel_verification_on_recheck() -> None:
    async def run() -> None:
        now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
        cfg = _settings(
            GIVEAWAY_ENABLED=True,
            GIVEAWAY_SLUG="giveaway-ym",
            GIVEAWAY_CHANNEL_CHAT_ID="@mrfreemanvpn",
        )

        async with _sqlite_session() as session:
            user = User(user_id=401, telegram_id=400001, username="recheck_user")
            session.add(user)
            await session.flush()
            session.add(
                Subscription(
                    user_id=401,
                    panel_user_uuid="p-401",
                    start_date=now - timedelta(days=1),
                    end_date=now + timedelta(days=10),
                    is_active=True,
                    provider="yookassa",
                    tariff_key="standard",
                )
            )
            await session.commit()

            await record_giveaway_join(
                session, user, slug="giveaway-ym", channel_verified="not_configured"
            )
            before = await get_admin_giveaway_overview(session, cfg, now=now)
            assert before.participants[0].eligible is False
            assert before.participants[0].disqualification_reason == "channel_not_verified"

            _, already_joined = await record_giveaway_join(
                session, user, slug="giveaway-ym", channel_verified="true"
            )
            assert already_joined is True
            after = await get_admin_giveaway_overview(session, cfg, now=now)
            assert after.participants[0].eligible is True
            assert after.participants[0].channel_verified is True

    asyncio.run(run())


def test_worker_runtime_settings_refresh_includes_giveaway_keys() -> None:
    from unittest.mock import patch

    from bot.app.web.admin_settings_manifest import coerce_value, get_field_by_key
    from bot.middlewares.telegram_menu_settings import TelegramMenuSettingsMiddleware
    from bot.services.giveaway_service import parse_giveaway_window
    from bot.services.settings_override_service import outbound_runtime_setting_keys
    from config.settings_giveaway import GIVEAWAY_SETTING_KEYS

    assert outbound_runtime_setting_keys() >= GIVEAWAY_SETTING_KEYS

    starts_at, ends_at = parse_giveaway_window(
        _settings(
            GIVEAWAY_STARTS_AT="2026-05-01T03:00:00+03:00",
            GIVEAWAY_ENDS_AT="2026-05-15",
        )
    )
    assert starts_at == datetime(2026, 5, 1, 0, 0, tzinfo=UTC)
    assert ends_at == datetime(2026, 5, 15, 20, 59, 59, 999999, tzinfo=UTC)

    naive_start, _ = parse_giveaway_window(_settings(GIVEAWAY_STARTS_AT="2026-05-01T12:30"))
    assert naive_start == datetime(2026, 5, 1, 9, 30, tzinfo=UTC)

    berlin_start, _ = parse_giveaway_window(
        _settings(APP_TIMEZONE="Europe/Berlin", GIVEAWAY_STARTS_AT="2026-05-01T12:30")
    )
    assert berlin_start == datetime(2026, 5, 1, 10, 30, tzinfo=UTC)

    start_field = get_field_by_key("GIVEAWAY_STARTS_AT")
    assert start_field is not None
    assert start_field.type == "datetime"
    assert coerce_value(start_field, "2026-05-01T12:30") == "2026-05-01T12:30:00+03:00"
    assert coerce_value(start_field, "2026-05-01T09:30:00Z") == "2026-05-01T12:30:00+03:00"
    assert coerce_value(start_field, "") == ""

    from zoneinfo import ZoneInfo

    assert (
        coerce_value(start_field, "2026-05-01T12:30", tz=ZoneInfo("Europe/Berlin"))
        == "2026-05-01T12:30:00+02:00"
    )

    async def run() -> None:
        cfg = _settings()
        handler = AsyncMock(return_value="ok")
        with patch(
            "bot.middlewares.telegram_menu_settings.refresh_overrides_from_db",
            AsyncMock(),
        ) as refresh:
            await TelegramMenuSettingsMiddleware(cfg, cast(Any, object()))(
                handler, cast(Any, object()), {}
            )
        assert refresh.await_args is not None
        assert refresh.await_args.kwargs["keys"] >= GIVEAWAY_SETTING_KEYS

    asyncio.run(run())


def test_giveaway_closes_automatically_after_ends_at_across_menu_bot_and_service() -> None:
    i18n = JsonI18n(str(Path("locales")), default="ru")
    past_end = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    future_end = (datetime.now(UTC) + timedelta(hours=2)).isoformat()

    ended_settings = _settings(GIVEAWAY_ENABLED=True, GIVEAWAY_ENDS_AT=past_end)
    active_settings = _settings(GIVEAWAY_ENABLED=True, GIVEAWAY_ENDS_AT=future_end)

    ended_markup = get_main_menu_inline_keyboard("ru", i18n, ended_settings)
    ended_callbacks = [
        btn.callback_data
        for row in ended_markup.inline_keyboard
        for btn in row
        if btn.callback_data
    ]
    assert "giveaway:join" not in ended_callbacks

    active_markup = get_main_menu_inline_keyboard("ru", i18n, active_settings)
    active_callbacks = [
        btn.callback_data
        for row in active_markup.inline_keyboard
        for btn in row
        if btn.callback_data
    ]
    assert "giveaway:join" in active_callbacks

    async def run() -> None:
        callback = _make_callback()
        sub_service = cast(
            SubscriptionService,
            SimpleNamespace(has_active_subscription=AsyncMock(return_value=True)),
        )

        async with _sqlite_session() as session:
            user = User(user_id=501, telegram_id=5001, username="alice")
            session.add(user)
            await session.flush()
            session.add(
                Subscription(
                    user_id=501,
                    panel_user_uuid="p-501",
                    start_date=datetime(2026, 5, 1, tzinfo=UTC),
                    end_date=datetime(2026, 6, 1, tzinfo=UTC),
                    is_active=True,
                    provider="yookassa",
                    tariff_key="standard",
                )
            )
            await session.commit()

            await giveaway_join_callback(
                cast(types.CallbackQuery, callback),
                ended_settings,
                {"current_language": "ru", "i18n_instance": i18n},
                sub_service,
                session,
            )

            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert logs == []
            callback.answer.assert_awaited_once_with(
                i18n.gettext("ru", "giveaway_ended"),
                show_alert=True,
            )

            cfg = _settings(
                GIVEAWAY_ENABLED=True,
                GIVEAWAY_SLUG="giveaway-ym",
                GIVEAWAY_STARTS_AT="2026-05-01T00:00:00Z",
                GIVEAWAY_ENDS_AT="2026-05-15T23:59:59Z",
            )
            late_user = User(user_id=502, telegram_id=5002, username="late_bob")
            session.add(late_user)
            await session.flush()
            session.add(
                Subscription(
                    user_id=502,
                    panel_user_uuid="p-502",
                    start_date=datetime(2026, 5, 1, tzinfo=UTC),
                    end_date=datetime(2026, 6, 1, tzinfo=UTC),
                    is_active=True,
                    provider="yookassa",
                    tariff_key="standard",
                )
            )
            await session.commit()

            await record_giveaway_join(
                session, user, slug="giveaway-ym", channel_verified="not_configured"
            )
            await record_giveaway_join(
                session, late_user, slug="giveaway-ym", channel_verified="not_configured"
            )
            saved_logs = list(
                (await session.execute(select(MessageLog).order_by(MessageLog.log_id.asc())))
                .scalars()
                .all()
            )
            saved_logs[0].timestamp = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
            saved_logs[1].timestamp = datetime(2026, 5, 16, 0, 1, tzinfo=UTC)
            await session.commit()

            after_end = datetime(2026, 5, 16, 10, 0, tzinfo=UTC)
            before_end = datetime(2026, 5, 15, 23, 59, 59, tzinfo=UTC)

            status_before = await get_user_giveaway_status(session, cfg, user, now=before_end)
            assert status_before.enabled is True
            assert status_before.eligible is True

            status_after = await get_user_giveaway_status(session, cfg, user, now=after_end)
            assert status_after.enabled is False
            assert status_after.eligible is True

            late_status = await get_user_giveaway_status(session, cfg, late_user, now=after_end)
            assert late_status.enabled is False
            assert late_status.eligible is False
            assert late_status.total_tickets == 0

            overview_before = await get_admin_giveaway_overview(session, cfg, now=before_end)
            assert overview_before.ended is False

            overview_after = await get_admin_giveaway_overview(session, cfg, now=after_end)
            assert overview_after.enabled is True
            assert overview_after.ended is True
            by_uid = {item.user_id: item for item in overview_after.participants}
            assert by_uid[501].eligible is True
            assert by_uid[501].total_tickets == 1
            assert by_uid[502].eligible is False
            assert by_uid[502].disqualification_reason == "joined_after_end"
            assert by_uid[502].total_tickets == 0

    asyncio.run(run())


def test_giveaway_webapp_join_route_rejects_after_ends_at() -> None:
    import json

    from bot.app.web.webapp.giveaway import giveaway_join_route, giveaway_status_route
    from bot.app.web.webapp_auth import create_webapp_session_token

    past_end = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    cfg = _settings(GIVEAWAY_ENABLED=True, GIVEAWAY_ENDS_AT=past_end, REDIS_URL=None)
    token = create_webapp_session_token(cfg, 601)

    async def run() -> None:
        async with _sqlite_session() as session:
            session.add(User(user_id=601, telegram_id=6001, username="web_user"))
            await session.commit()

            @asynccontextmanager
            async def _factory() -> AsyncIterator[AsyncSession]:
                yield session

            request = SimpleNamespace(
                app={
                    "settings": cfg,
                    "async_session_factory": _factory,
                    "bot": None,
                    "webapp_rate_limit_buckets": {},
                    "webapp_rate_limit_lock": asyncio.Lock(),
                },
                headers={"Authorization": f"Bearer {token}"},
                cookies={},
                remote="127.0.0.1",
            )
            status_resp = await giveaway_status_route(cast(Any, request))
            assert status_resp.status == 200
            status_body = json.loads(status_resp.text or "{}")
            assert status_body["ok"] is True
            assert status_body["giveaway"]["enabled"] is False

            response = await giveaway_join_route(cast(Any, request))
            assert response.status == 403
            body = json.loads(response.text or "{}")
            assert body["ok"] is False
            assert body["error"] == "giveaway_ended"
            logs = (await session.execute(select(MessageLog))).scalars().all()
            assert logs == []

    asyncio.run(run())
