"""Tests for shipped Central Asian user locales and automatic language detection."""

from __future__ import annotations

import asyncio
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web

from bot.app.web.webapp import auth_email, auth_referral, external_oauth, payment_return
from bot.app.web.webapp.assets import WEBAPP_LANGUAGE_COOKIE, _initial_webapp_language
from bot.middlewares.i18n import (
    LANGUAGE_FLAGS,
    LANGUAGE_LABELS,
    LOCALE_KEY_ALIASES,
    I18nMiddleware,
    JsonI18n,
    parse_accept_language_header,
)
from bot.services.locale_override_service import audience_for_locale_key
from config.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
USER_LOCALES = ("kk", "ky", "tg", "uz")
_PLACEHOLDER_RE = re.compile(r"\{[^{}]+\}")
_SINGLE_BRACE_RE = re.compile(r"(?<!\{)\{(?!\{)|(?<!\})\}(?!\})")
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


class _TagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_names = sorted(name for name, _ in attrs)
        suffix = f":{','.join(attr_names)}" if attr_names else ""
        self.tags.append(f"<{tag}{suffix}>")

    def handle_endtag(self, tag: str) -> None:
        self.tags.append(f"</{tag}>")


def _html_tags(text: str) -> list[str]:
    if "<" not in text:
        return []
    parser = _TagCollector()
    parser.feed(text)
    parser.close()
    return sorted(parser.tags)


def _load_locale(lang: str) -> dict[str, str]:
    raw = json.loads((REPO_ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return {str(k): str(v) for k, v in raw.items()}


@pytest.mark.parametrize("lang", USER_LOCALES)
def test_user_locale_covers_all_user_keys_with_valid_placeholders_and_html(lang: str) -> None:
    ru = _load_locale("ru")
    expected_keys = {key for key in ru if audience_for_locale_key(key) == "user"}
    locale = _load_locale(lang)

    assert set(locale) == expected_keys
    assert sorted(set(locale) & set(LOCALE_KEY_ALIASES)) == []
    assert locale["wa_date_locale"] == lang
    assert locale["wa_language_default"].strip()

    for key in sorted(expected_keys):
        value = locale[key]
        source = ru[key]
        assert value.strip(), f"{lang}:{key} must not be empty"
        stripped = _PLACEHOLDER_RE.sub("", value).replace("{{", "").replace("}}", "")
        assert not _SINGLE_BRACE_RE.search(stripped), f"{lang}:{key} has unmatched brace"
        assert sorted(_PLACEHOLDER_RE.findall(value)) == sorted(_PLACEHOLDER_RE.findall(source)), (
            f"{lang}:{key} placeholder mismatch"
        )
        assert _html_tags(value) == _html_tags(source), f"{lang}:{key} HTML tag mismatch"
        if lang == "uz":
            assert not _CYRILLIC_RE.search(value), f"uz:{key} must use Latin script"


def test_json_i18n_loads_user_locales_with_labels_flags_and_admin_fallback() -> None:
    i18n = JsonI18n(path=str(REPO_ROOT / "locales"), default="ru")
    options = {item["code"]: item for item in i18n.language_options()}

    for lang in USER_LOCALES:
        assert lang in options
        assert options[lang]["label"] == LANGUAGE_LABELS[lang]
        assert options[lang]["flag"] == LANGUAGE_FLAGS[lang]
        assert options[lang]["base"] is True
        # Base locale file stores user-facing keys only, while effective catalog
        # inherits internal/admin keys from the full base locale fallback.
        assert "admin_nav_stats" not in i18n.base_locales_data[lang]
        assert i18n.gettext(lang, "admin_nav_stats") == i18n.gettext("ru", "admin_nav_stats")
        assert i18n.gettext(lang, "welcome", user_name="Ali") != i18n.gettext(
            "ru", "welcome", user_name="Ali"
        )

    # Even when DEFAULT_LANGUAGE is a user-only locale, internal/admin keys fall back cleanly.
    kk_default_i18n = JsonI18n(path=str(REPO_ROOT / "locales"), default="kk")
    assert kk_default_i18n.gettext("kk", "admin_nav_stats") == kk_default_i18n.gettext(
        "en", "admin_nav_stats"
    )


def test_parse_accept_language_header_respects_q_weights_and_exclusions() -> None:
    assert parse_accept_language_header("fr-FR;q=0.4, kk-KZ;q=0.9, ru;q=0.8") == [
        "kk-KZ",
        "ru",
        "fr-FR",
    ]
    assert parse_accept_language_header("kk;q=0, uz-Latn-UZ;q=0.7, ru;q=0.5") == [
        "uz-Latn-UZ",
        "ru",
    ]
    assert parse_accept_language_header("*, tg-TJ;q=0.8, ky-KG;q=0.8") == ["tg-TJ", "ky-KG"]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("kk-KZ,kk;q=0.9,ru;q=0.8", "kk"),
        ("en-US;q=0.5, ky-KG;q=0.9", "ky"),
        ("tg-TJ,tg;q=0.9,ru;q=0.8", "tg"),
        ("uz-Latn-UZ,uz;q=0.9,ru;q=0.8", "uz"),
        ("kk;q=0, tg;q=0.7, ru;q=0.6", "tg"),
        ("ja-JP,fr-FR;q=0.8", "ru"),
    ],
)
def test_initial_webapp_language_autodetects_from_accept_language(
    header: str, expected: str
) -> None:
    locales_data: dict[str, dict[str, str]] = {
        "ru": {},
        "en": {},
        "kk": {},
        "ky": {},
        "tg": {},
        "uz": {},
    }
    request = cast(
        web.Request,
        SimpleNamespace(
            query={},
            cookies={},
            headers={"Accept-Language": header},
        ),
    )

    assert _initial_webapp_language(request, locales_data, "ru") == expected


def test_initial_webapp_language_prefers_query_and_cookie_over_accept_language() -> None:
    locales_data: dict[str, dict[str, str]] = {
        "ru": {},
        "en": {},
        "kk": {},
        "ky": {},
        "tg": {},
        "uz": {},
    }
    cookie_request = cast(
        web.Request,
        SimpleNamespace(
            query={},
            cookies={WEBAPP_LANGUAGE_COOKIE: "uz"},
            headers={"Accept-Language": "kk-KZ,kk;q=0.9"},
        ),
    )
    assert _initial_webapp_language(cookie_request, locales_data, "ru") == "uz"

    query_request = cast(
        web.Request,
        SimpleNamespace(
            query={"lang": "tg"},
            cookies={WEBAPP_LANGUAGE_COOKIE: "uz"},
            headers={"Accept-Language": "kk-KZ,kk;q=0.9"},
        ),
    )
    assert _initial_webapp_language(query_request, locales_data, "ru") == "tg"


@pytest.mark.parametrize(
    ("telegram_lang", "expected"),
    [
        ("kk", "kk"),
        ("kk-KZ", "kk"),
        ("ky", "ky"),
        ("tg", "tg"),
        ("uz", "uz"),
        ("uz_UZ", "uz"),
        ("ja", "ru"),
    ],
)
def test_i18n_middleware_autodetects_telegram_user_language(
    telegram_lang: str, expected: str
) -> None:
    i18n = JsonI18n(path=str(REPO_ROOT / "locales"), default="ru")
    middleware = I18nMiddleware(i18n, cast(Settings, SimpleNamespace(DEFAULT_LANGUAGE="ru")))
    captured: dict[str, Any] = {}

    async def handler(_event: Any, data: dict[str, Any]) -> str:
        captured.update(data["i18n_data"])
        return "ok"

    event_user = SimpleNamespace(id=1001, language_code=telegram_lang)
    data: dict[str, Any] = {"session": SimpleNamespace(), "event_from_user": event_user}

    async def run() -> None:
        with patch(
            "bot.middlewares.i18n.user_dal.get_user_by_telegram_id",
            AsyncMock(return_value=None),
        ):
            await middleware(handler, cast(Any, SimpleNamespace()), data)

    asyncio.run(run())
    assert captured["current_language"] == expected


def test_payment_return_request_language_autodetects_new_locales() -> None:
    i18n = JsonI18n(path=str(REPO_ROOT / "locales"), default="ru")
    settings = cast(Settings, SimpleNamespace(DEFAULT_LANGUAGE="ru"))
    request = cast(
        web.Request,
        SimpleNamespace(
            app={"i18n": i18n},
            query={},
            cookies={},
            headers={"Accept-Language": "uz-Latn-UZ,uz;q=0.9,ru;q=0.8"},
        ),
    )

    assert payment_return._request_language(request, settings) == "uz"


@pytest.mark.parametrize(
    ("raw_telegram_lang", "expected"),
    [
        ("kk-KZ", "kk"),
        ("uz-Latn", "uz"),
        ("ky", "ky"),
        ("tg", "tg"),
        ("ja", "ru"),
    ],
)
def test_ensure_user_from_telegram_normalizes_detected_language(
    raw_telegram_lang: str, expected: str
) -> None:
    i18n = JsonI18n(path=str(REPO_ROOT / "locales"), default="ru")
    created_payloads: list[dict[str, Any]] = []

    async def fake_create_user(_session: Any, payload: dict[str, Any], **_kwargs: Any) -> Any:
        created_payloads.append(dict(payload))
        return SimpleNamespace(user_id=1, language_code=payload["language_code"]), True

    invite_ok = SimpleNamespace(
        requires_invite=False,
        status="ok",
        referrer_user_id=None,
        partner_user_id=None,
        partner_code=None,
    )

    async def run() -> None:
        with (
            patch.object(auth_referral, "get_i18n_instance", return_value=i18n),
            patch.object(
                auth_referral.user_dal, "get_user_by_telegram_id", AsyncMock(return_value=None)
            ),
            patch.object(
                auth_referral, "evaluate_registration_invite", AsyncMock(return_value=invite_ok)
            ),
            patch.object(
                auth_referral.user_dal, "create_user", AsyncMock(side_effect=fake_create_user)
            ),
        ):
            await auth_referral._ensure_user_from_telegram(
                cast(Any, SimpleNamespace()),
                {"id": 9001, "first_name": "A", "language_code": raw_telegram_lang},
                cast(Settings, SimpleNamespace(DEFAULT_LANGUAGE="ru")),
            )

    asyncio.run(run())
    assert created_payloads[0]["language_code"] == expected


def test_email_auth_and_external_oauth_preserve_detected_browser_language() -> None:
    i18n = JsonI18n(path=str(REPO_ROOT / "locales"), default="ru")
    created_langs: list[str] = []

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    async def fake_create_email_user(_session: Any, **kwargs: Any) -> Any:
        created_langs.append(str(kwargs["language_code"]))
        return (
            SimpleNamespace(
                user_id=77,
                telegram_id=None,
                email=kwargs["email"],
                language_code=kwargs["language_code"],
                email_verified_at=kwargs["email_verified_at"],
                is_banned=False,
            ),
            True,
        )

    settings = cast(Settings, SimpleNamespace(DEFAULT_LANGUAGE="ru"))
    email_service = SimpleNamespace(
        verify_code=AsyncMock(
            return_value=SimpleNamespace(ok=True, error=None, retry_after=None, operation_key="op1")
        )
    )
    request = cast(
        web.Request,
        SimpleNamespace(
            app={
                "settings": settings,
                "email_auth_service": email_service,
                "async_session_factory": _Session,
                "i18n": i18n,
            },
            query={},
            cookies={},
            headers={"Accept-Language": "ky-KG,ky;q=0.9,ru;q=0.8"},
        ),
    )
    invite_ok = SimpleNamespace(
        requires_invite=False,
        referrer_user_id=None,
        partner_user_id=None,
        partner_code=None,
    )

    async def run_email() -> Any:
        with (
            patch.object(
                auth_email,
                "_parse_model_payload",
                AsyncMock(
                    return_value=SimpleNamespace(
                        email="user@example.com",
                        code="123456",
                        referral_code=None,
                        start_param=None,
                    )
                ),
            ),
            patch.object(auth_email.user_dal, "get_user_by_email", AsyncMock(return_value=None)),
            patch.object(
                auth_email.user_email_dal,
                "get_user_by_verified_email_address",
                AsyncMock(return_value=None),
            ),
            patch.object(
                auth_email, "evaluate_registration_invite", AsyncMock(return_value=invite_ok)
            ),
            patch.object(
                auth_email.user_dal,
                "create_email_user",
                AsyncMock(side_effect=fake_create_email_user),
            ),
            patch.object(
                auth_email.user_email_dal,
                "ensure_primary_user_email_address",
                AsyncMock(),
            ),
            patch.object(
                auth_email, "_apply_referral_to_existing_user", AsyncMock(return_value=False)
            ),
            patch.object(auth_email, "_apply_referral_welcome_bonus_if_needed", AsyncMock()),
            patch("bot.services.advertising.capture.claim_auth_context", AsyncMock()),
            patch.object(auth_email, "_invalidate_webapp_user_caches", AsyncMock()),
            patch.object(auth_email, "create_webapp_session_token", return_value="tok"),
            patch.object(
                auth_email,
                "_build_webapp_auth_response",
                return_value=web.Response(text="ok"),
            ),
        ):
            return await auth_email.email_auth_verify_route(request)

    asyncio.run(run_email())
    assert created_langs == ["ky"]

    # Also verify external_oauth start uses detected language when ?lang= is omitted.
    assert external_oauth._initial_webapp_language(request, i18n.locales_data, "ru") == "ky"
