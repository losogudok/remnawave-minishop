import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    BotCommandScopeUnion,
)

from bot.middlewares.i18n import JsonI18n, get_i18n_instance, sort_locale_language_codes
from config.settings import Settings

logger = logging.getLogger(__name__)

BOT_MENU_SETTING_KEY = "TELEGRAM_BOT_MENU_DISABLED"


def _telegram_command_language_codes(
    settings: Settings, i18n: JsonI18n | None = None
) -> list[str | None]:
    language_codes: list[str | None] = [None]
    candidates: list[str] = [settings.DEFAULT_LANGUAGE, "ru", "en"]
    base_locales = getattr(i18n, "base_locales_data", None) if i18n is not None else None
    if isinstance(base_locales, dict):
        candidates.extend(sort_locale_language_codes(base_locales.keys()))
    for code in candidates:
        normalized = str(code or "").strip().lower()
        if len(normalized) == 2 and normalized.isalpha() and normalized not in language_codes:
            language_codes.append(normalized)
    return language_codes


async def sync_telegram_bot_commands(bot: Bot, settings: Settings) -> None:
    i18n = get_i18n_instance()
    bot_menu_disabled = bool(settings.TELEGRAM_BOT_MENU_DISABLED)
    language_codes = _telegram_command_language_codes(settings, i18n)
    command_scopes_to_clear: list[BotCommandScopeUnion] = [
        BotCommandScopeDefault(),
        BotCommandScopeAllPrivateChats(),
        BotCommandScopeAllGroupChats(),
        BotCommandScopeAllChatAdministrators(),
    ]
    for scope in command_scopes_to_clear:
        for language_code in language_codes:
            await bot.delete_my_commands(scope=scope, language_code=language_code)
    if bot_menu_disabled:
        for admin_id in settings.ADMIN_IDS or []:
            for language_code in language_codes:
                try:
                    await bot.delete_my_commands(
                        scope=BotCommandScopeChat(chat_id=admin_id),
                        language_code=language_code,
                    )
                except TelegramBadRequest as exc:
                    logger.warning(
                        "Could not clear chat-specific bot commands for chat %s: %s",
                        admin_id,
                        exc,
                    )
    for language_code in language_codes:
        language = language_code or settings.DEFAULT_LANGUAGE
        bot_commands = [
            BotCommand(
                command="start",
                description=settings.START_COMMAND_DESCRIPTION
                or i18n.gettext(language, "bot_command_start_description"),
            ),
            BotCommand(
                command="tg",
                description=i18n.gettext(language, "bot_command_tg_description"),
            ),
        ]
        public_bot_commands = [bot_commands[0]] if bot_menu_disabled else bot_commands
        for scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats()):
            await bot.set_my_commands(public_bot_commands, scope=scope, language_code=language_code)


__all__ = ["BOT_MENU_SETTING_KEY", "sync_telegram_bot_commands"]
