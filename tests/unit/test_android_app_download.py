from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from bot.app.web.admin_settings_manifest import get_field_by_key
from bot.keyboards.inline.user_keyboards_menus import get_main_menu_inline_keyboard
from bot.middlewares.i18n import JsonI18n
from bot.middlewares.telegram_menu_settings import TelegramMenuSettingsMiddleware
from bot.services.settings_override_service import outbound_runtime_setting_keys
from config.settings import Settings
from config.settings_android_app import (
    ANDROID_APP_DOWNLOAD_SETTING_KEYS,
    resolve_android_app_download_url,
)
from config.telegram_menu import BUILTIN_APPEARANCE_IDS


def _settings(**overrides: Any) -> Settings:
    return Settings(
        _env_file=None,
        BOT_TOKEN="123456789:AA_test_bot_token",
        POSTGRES_USER="test",
        POSTGRES_PASSWORD="test",
        **overrides,
    )


def test_resolve_android_app_download_url_requires_enabled_and_http_url() -> None:
    apk_url = "https://github.com/example/freemanvpn/releases/latest/download/app.apk"

    assert resolve_android_app_download_url(_settings()) is None
    assert (
        resolve_android_app_download_url(
            _settings(ANDROID_APP_DOWNLOAD_ENABLED=False, ANDROID_APP_DOWNLOAD_URL=apk_url)
        )
        is None
    )
    assert (
        resolve_android_app_download_url(
            _settings(ANDROID_APP_DOWNLOAD_ENABLED=True, ANDROID_APP_DOWNLOAD_URL="")
        )
        is None
    )
    assert (
        resolve_android_app_download_url(
            _settings(
                ANDROID_APP_DOWNLOAD_ENABLED=True,
                ANDROID_APP_DOWNLOAD_URL="javascript:alert(1)",
            )
        )
        is None
    )
    assert (
        resolve_android_app_download_url(
            _settings(ANDROID_APP_DOWNLOAD_ENABLED=True, ANDROID_APP_DOWNLOAD_URL=f"  {apk_url}  ")
        )
        == apk_url
    )


def test_main_menu_shows_android_apk_button_only_when_enabled_with_url() -> None:
    i18n = JsonI18n(str(Path("locales")), default="ru")
    apk_url = "https://github.com/example/freemanvpn/releases/latest/download/app.apk"

    disabled_ids: list[list[str]] = []
    disabled_markup = get_main_menu_inline_keyboard(
        "ru",
        i18n,
        _settings(ANDROID_APP_DOWNLOAD_ENABLED=False, ANDROID_APP_DOWNLOAD_URL=apk_url),
        button_ids=disabled_ids,
    )
    assert "android_app_download" not in [btn_id for row in disabled_ids for btn_id in row]
    assert apk_url not in [
        btn.url for row in disabled_markup.inline_keyboard for btn in row if btn.url
    ]

    enabled_ids: list[list[str]] = []
    enabled_markup = get_main_menu_inline_keyboard(
        "ru",
        i18n,
        _settings(ANDROID_APP_DOWNLOAD_ENABLED=True, ANDROID_APP_DOWNLOAD_URL=apk_url),
        button_ids=enabled_ids,
    )
    assert "android_app_download" in [btn_id for row in enabled_ids for btn_id in row]
    matching = [btn for row in enabled_markup.inline_keyboard for btn in row if btn.url == apk_url]
    assert len(matching) == 1
    assert matching[0].text == i18n.gettext("ru", "menu_android_app_download_button")


def test_android_apk_settings_manifest_and_runtime_refresh() -> None:
    assert "android_app_download" in BUILTIN_APPEARANCE_IDS
    assert outbound_runtime_setting_keys() >= ANDROID_APP_DOWNLOAD_SETTING_KEYS

    enabled_field = get_field_by_key("ANDROID_APP_DOWNLOAD_ENABLED")
    url_field = get_field_by_key("ANDROID_APP_DOWNLOAD_URL")
    assert enabled_field is not None and enabled_field.type == "bool"
    assert url_field is not None and url_field.type == "url"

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
        assert refresh.await_args.kwargs["keys"] >= ANDROID_APP_DOWNLOAD_SETTING_KEYS

    asyncio.run(run())
