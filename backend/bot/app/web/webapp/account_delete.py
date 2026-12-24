"""Self-service account deletion API and public /delete-account web page."""

from __future__ import annotations

import html
import json
import logging

from aiohttp import web
from sqlalchemy.orm import sessionmaker

from bot.app.web.context import (
    get_i18n,
    get_optional_subscription_service,
    get_panel_service,
    get_session_factory,
    get_settings,
)
from bot.services.account_roles import is_admin
from config.settings import Settings
from db.dal import message_log_dal, user_dal

from .assets import _enforce_webapp_rate_limit, _webapp_page_title
from .auth_common import _clear_webapp_auth_cookies
from .common import _invalidate_webapp_user_caches, _json_error, _require_user_id
from .constants import WEBAPP_CSRF_COOKIE_NAME, WEBAPP_CSRF_HEADER_NAME
from .payment_return import _request_language
from .response_helpers import json_response

logger = logging.getLogger(__name__)

ACCOUNT_DELETE_PAGE_PATH = "/delete-account"
ACCOUNT_DELETE_API_PATH = "/api/account/delete"

_DELETE_PAGE_I18N_KEYS: dict[str, str] = {
    "title": "wa_account_delete_page_title",
    "subtitle": "wa_account_delete_page_subtitle",
    "howTitle": "wa_account_delete_page_how_title",
    "howBody": "wa_account_delete_page_how_body",
    "deletedTitle": "wa_account_delete_page_deleted_title",
    "deletedBody": "wa_account_delete_page_deleted_body",
    "retainedTitle": "wa_account_delete_page_retained_title",
    "retainedBody": "wa_account_delete_page_retained_body",
    "signInHint": "wa_account_delete_page_signin_hint",
    "signInButton": "wa_account_delete_page_signin_button",
    "signedInPrefix": "wa_account_delete_page_signed_in_prefix",
    "confirmLabel": "wa_account_delete_page_confirm_label",
    "deleteButton": "wa_account_delete_page_delete_button",
    "deletingText": "wa_account_delete_page_deleting",
    "successTitle": "wa_account_delete_page_success_title",
    "successBody": "wa_account_delete_page_success_body",
    "errorGeneric": "wa_account_delete_page_error_generic",
    "errorAdmin": "wa_account_delete_page_error_admin",
    "supportHint": "wa_account_delete_page_support_hint",
}

_DELETE_PAGE_I18N_FALLBACKS: dict[str, str] = {
    "wa_account_delete_page_title": "Account deletion",
    "wa_account_delete_page_subtitle": (
        "Permanently delete your account and associated personal data."
    ),
    "wa_account_delete_page_how_title": "How to delete your account",
    "wa_account_delete_page_how_body": (
        "You can delete your account immediately in the app under Settings -> Delete account, "
        "or sign in on this website and confirm deletion below."
    ),
    "wa_account_delete_page_deleted_title": "What is deleted immediately",
    "wa_account_delete_page_deleted_body": (
        "Your account profile, linked Email / Google / Telegram sign-in methods, passkeys, "
        "active sessions, push notification tokens, VPN subscriptions, panel keys, and "
        "registered devices are permanently removed."
    ),
    "wa_account_delete_page_retained_title": "Records that may remain",
    "wa_account_delete_page_retained_body": (
        "Payment, accounting, partner and audit records may remain with account links removed "
        "for accounting, security and dispute handling. Transaction references may still be "
        "matched by payment providers; these records are not guaranteed to be anonymous. "
        "Deleting the account does not immediately erase existing backups or records held by "
        "external providers. Contact support for retention periods and deletion requests."
    ),
    "wa_account_delete_page_signin_hint": (
        "Sign in to your account to trigger immediate permanent deletion from this page."
    ),
    "wa_account_delete_page_signin_button": "Sign in to delete account",
    "wa_account_delete_page_signed_in_prefix": "Signed in as",
    "wa_account_delete_page_confirm_label": (
        "I understand that account deletion is permanent and cannot be undone."
    ),
    "wa_account_delete_page_delete_button": "Delete account permanently",
    "wa_account_delete_page_deleting": "Deleting account...",
    "wa_account_delete_page_success_title": "Account deleted",
    "wa_account_delete_page_success_body": (
        "Your active account and VPN access have been deleted. The retention rules above "
        "still apply."
    ),
    "wa_account_delete_page_error_generic": (
        "Could not delete the account right now. Please try again or contact support."
    ),
    "wa_account_delete_page_error_admin": (
        "Administrator accounts cannot be self-deleted from this page."
    ),
    "wa_account_delete_page_support_hint": (
        "If you cannot access your account, contact support for a verified deletion request."
    ),
}


async def _is_panel_user_confirmed_absent(panel_service: object, panel_uuid: str) -> bool:
    lookup = getattr(panel_service, "get_user_by_uuid_lookup", None)
    if not callable(lookup):
        return False
    try:
        result = await lookup(panel_uuid, log_response=False)
    except Exception:
        logger.warning(
            "Self-service delete could not verify whether panel user %s is absent.",
            panel_uuid,
            exc_info=True,
        )
        return False
    return isinstance(result, dict) and result.get("not_found") is True


def _delete_page_i18n_payload(request: web.Request, lang: str) -> dict[str, str]:
    i18n_instance: object | None = get_i18n(request) if hasattr(request, "app") else None
    gettext = getattr(i18n_instance, "gettext", None)
    payload: dict[str, str] = {}
    for payload_key, i18n_key in _DELETE_PAGE_I18N_KEYS.items():
        fallback = _DELETE_PAGE_I18N_FALLBACKS[i18n_key]
        value = ""
        if callable(gettext):
            try:
                value = str(gettext(lang, i18n_key) or "")
            except Exception:
                value = ""
        payload[payload_key] = value if value and value != i18n_key else fallback
    return payload


async def account_delete_route(request: web.Request) -> web.Response:
    """Permanently delete the authenticated user's account and VPN panel identities."""
    user_id = _require_user_id(request)
    settings: Settings = get_settings(request)

    rate_limit_response = await _enforce_webapp_rate_limit(
        request,
        user_id=user_id,
        action="account_delete",
    )
    if rate_limit_response is not None:
        return rate_limit_response

    panel_service = get_panel_service(request)
    if panel_service is None:
        subscription_service = get_optional_subscription_service(request)
        panel_service = getattr(subscription_service, "panel_service", None)

    async_session_factory: sessionmaker = get_session_factory(request)
    async with async_session_factory() as session:
        user = await user_dal.get_user_by_id(session, user_id)
        if not user:
            return _json_error(404, "not_found", "Account not found")

        if await is_admin(session, user_id):
            await session.rollback()
            return _json_error(
                403,
                "admin_account_delete_forbidden",
                "Administrator accounts cannot be self-deleted.",
            )

        panel_user_uuids = await user_dal.get_panel_user_uuids_for_user(
            session,
            user_id,
            user=user,
        )
        if panel_user_uuids and panel_service is None:
            await session.rollback()
            return _json_error(
                503,
                "panel_service_unavailable",
                "VPN panel service is temporarily unavailable.",
            )

        for panel_uuid in panel_user_uuids:
            try:
                panel_deleted = await panel_service.delete_user_from_panel(
                    panel_uuid,
                    log_response=False,
                )
            except Exception as exc:
                logger.warning(
                    "Self-service delete failed to delete panel user %s for user %s: %s",
                    panel_uuid,
                    user_id,
                    exc,
                )
                await session.rollback()
                return _json_error(
                    502,
                    "panel_delete_failed",
                    "Failed to delete VPN panel access; please try again.",
                )

            if not panel_deleted:
                panel_deleted = await _is_panel_user_confirmed_absent(panel_service, panel_uuid)
                if panel_deleted:
                    logger.info(
                        "Panel user %s is already absent; continuing account deletion.",
                        panel_uuid,
                    )

            if not panel_deleted:
                await session.rollback()
                return _json_error(
                    502,
                    "panel_delete_failed",
                    "Failed to delete VPN panel access; please try again.",
                )

        try:
            deleted = await user_dal.delete_user_and_relations(session, user_id)
        except ValueError as exc:
            if str(exc) == "extension_operation_in_progress":
                await session.rollback()
                return _json_error(
                    409,
                    "extension_operation_in_progress",
                    "Another account operation is still in progress; please try again shortly.",
                )
            raise
        if not deleted:
            await session.rollback()
            return _json_error(404, "not_found", "Account not found")

        await message_log_dal.create_message_log_no_commit(
            session,
            {
                "user_id": None,
                "event_type": "user_self_delete_account",
                "content": f"Self-deleted account; panel_uuids_removed={len(panel_user_uuids)}",
                "is_admin_event": False,
            },
        )
        await session.commit()

    try:
        await _invalidate_webapp_user_caches(settings, user_id, include_devices=True)
    except Exception:
        logger.warning(
            "Self-service delete committed but cache invalidation failed for user %s",
            user_id,
            exc_info=True,
        )

    response = json_response({"ok": True, "deleted": True})
    _clear_webapp_auth_cookies(response)
    response.headers["Cache-Control"] = "no-store"
    return response


async def account_delete_page_route(request: web.Request) -> web.Response:
    """Public web page explaining account deletion and allowing immediate self-deletion."""
    settings: Settings = get_settings(request)
    if not settings.WEBAPP_ENABLED:
        raise web.HTTPNotFound(text="webapp_disabled")

    nonce = html.escape(str(request.get("csp_nonce", "")), quote=True)
    lang = _request_language(request, settings)
    messages = _delete_page_i18n_payload(request, lang)
    page_title = _webapp_page_title(settings, messages["title"])
    support_link = str(getattr(settings.support_settings, "link", "") or "").strip()
    support_href = (
        support_link if support_link.startswith(("https://", "http://", "mailto:")) else ""
    )

    def esc(text: str) -> str:
        return html.escape(text, quote=False)

    support_block = (
        f'<p class="sub">{esc(messages["supportHint"])} '
        f'<a class="inline-link" href="{html.escape(support_href, quote=True)}" '
        f'rel="noopener noreferrer">{esc(support_href)}</a></p>'
        if support_href
        else f'<p class="sub">{esc(messages["supportHint"])}</p>'
    )

    js_config = json.dumps(
        {
            "csrfCookieName": WEBAPP_CSRF_COOKIE_NAME,
            "csrfHeaderName": WEBAPP_CSRF_HEADER_NAME,
            "deleteApiPath": ACCOUNT_DELETE_API_PATH,
            "signedInPrefix": messages["signedInPrefix"],
            "deletingText": messages["deletingText"],
            "deleteButton": messages["deleteButton"],
            "successTitle": messages["successTitle"],
            "successBody": messages["successBody"],
            "errorGeneric": messages["errorGeneric"],
            "errorAdmin": messages["errorAdmin"],
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    html_text = f"""<!doctype html>
<html lang="{html.escape(lang, quote=True)}">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="referrer" content="no-referrer">
    <link rel="icon" href="data:," sizes="any">
    <title>{esc(page_title)}</title>
    <style nonce="{nonce}">
      :root {{
        color-scheme: dark;
        --bg: #191a1c;
        --card: #222428;
        --border: rgba(255, 255, 255, 0.08);
        --accent: #ff6b1e;
        --accent-contrast: #191a1c;
        --danger: #e5484d;
        --danger-contrast: #ffffff;
        --text: #f5f5f7;
        --muted: #a1a7b3;
        font-family:
          Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI",
          sans-serif;
        background: var(--bg);
        color: var(--text);
      }}
      body {{
        min-height: 100dvh;
        margin: 0;
        display: grid;
        place-items: center;
        padding: 24px 16px;
        box-sizing: border-box;
      }}
      main {{
        width: min(100%, 560px);
        background: var(--card);
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 28px 24px;
        box-sizing: border-box;
        display: grid;
        gap: 18px;
      }}
      h1 {{
        margin: 0;
        font-size: 24px;
        line-height: 1.25;
      }}
      h2 {{
        margin: 0 0 6px 0;
        font-size: 16px;
        line-height: 1.3;
      }}
      p {{
        margin: 0;
        color: var(--muted);
        font-size: 14px;
        line-height: 1.55;
      }}
      section {{
        border-top: 1px solid var(--border);
        padding-top: 16px;
      }}
      .action-box {{
        background: rgba(255, 255, 255, 0.03);
        border: 1px solid var(--border);
        border-radius: 12px;
        padding: 16px;
        display: grid;
        gap: 12px;
      }}
      .button {{
        display: inline-flex;
        min-height: 48px;
        align-items: center;
        justify-content: center;
        border: 0;
        border-radius: 12px;
        background: var(--accent);
        color: var(--accent-contrast);
        padding: 0 20px;
        font: inherit;
        font-weight: 700;
        text-decoration: none;
        cursor: pointer;
      }}
      .button-danger {{
        background: var(--danger);
        color: var(--danger-contrast);
      }}
      .button:disabled {{
        opacity: 0.55;
        cursor: not-allowed;
      }}
      .checkbox-row {{
        display: flex;
        align-items: flex-start;
        gap: 10px;
        font-size: 14px;
        line-height: 1.45;
        color: var(--text);
        cursor: pointer;
      }}
      .checkbox-row input {{
        margin-top: 3px;
        width: 18px;
        height: 18px;
      }}
      .status-error {{
        color: #ffb4ab;
        font-size: 14px;
      }}
      .status-ok {{
        color: #7ee787;
        font-size: 14px;
      }}
      .inline-link {{
        color: var(--accent);
      }}
      .sub {{
        font-size: 13px;
      }}
      .hidden {{
        display: none;
      }}
    </style>
  </head>
  <body>
    <main>
      <header>
        <h1>{esc(page_title)}</h1>
        <p style="margin-top:8px">{esc(messages["subtitle"])}</p>
      </header>
      <section>
        <h2>{esc(messages["howTitle"])}</h2>
        <p>{esc(messages["howBody"])}</p>
      </section>
      <section>
        <h2>{esc(messages["deletedTitle"])}</h2>
        <p>{esc(messages["deletedBody"])}</p>
      </section>
      <section>
        <h2>{esc(messages["retainedTitle"])}</h2>
        <p>{esc(messages["retainedBody"])}</p>
      </section>
      <section>
        <div id="signed-out-box" class="action-box">
          <p>{esc(messages["signInHint"])}</p>
          <a class="button" href="/">{esc(messages["signInButton"])}</a>
        </div>
        <div id="signed-in-box" class="action-box hidden">
          <p id="signed-in-identity"></p>
          <label class="checkbox-row">
            <input id="confirm-delete" type="checkbox">
            <span>{esc(messages["confirmLabel"])}</span>
          </label>
          <button id="delete-btn" type="button" class="button button-danger" disabled>
            {esc(messages["deleteButton"])}
          </button>
          <p id="delete-error" class="status-error hidden" role="alert"></p>
        </div>
        <div id="deleted-box" class="action-box hidden" role="status">
          <h2 id="deleted-title" class="status-ok"></h2>
          <p id="deleted-body"></p>
        </div>
      </section>
      {support_block}
    </main>
    <script nonce="{nonce}">
      (() => {{
        const cfg = {js_config};
        const signedOutBox = document.getElementById("signed-out-box");
        const signedInBox = document.getElementById("signed-in-box");
        const deletedBox = document.getElementById("deleted-box");
        const identityEl = document.getElementById("signed-in-identity");
        const confirmInput = document.getElementById("confirm-delete");
        const deleteBtn = document.getElementById("delete-btn");
        const errorEl = document.getElementById("delete-error");
        const deletedTitle = document.getElementById("deleted-title");
        const deletedBody = document.getElementById("deleted-body");

        function readCookie(name) {{
          const parts = (document.cookie || "").split(";");
          for (const part of parts) {{
            const idx = part.indexOf("=");
            if (idx < 0) continue;
            if (part.slice(0, idx).trim() === name) {{
              return decodeURIComponent(part.slice(idx + 1).trim());
            }}
          }}
          return "";
        }}

        if (confirmInput && deleteBtn) {{
          confirmInput.addEventListener("change", () => {{
            deleteBtn.disabled = !confirmInput.checked;
          }});
          deleteBtn.addEventListener("click", async () => {{
            if (!confirmInput.checked) return;
            deleteBtn.disabled = true;
            deleteBtn.textContent = cfg.deletingText;
            if (errorEl) {{
              errorEl.classList.add("hidden");
              errorEl.textContent = "";
            }}
            try {{
              const headers = {{ "Content-Type": "application/json" }};
              const csrf = readCookie(cfg.csrfCookieName);
              if (csrf) headers[cfg.csrfHeaderName] = csrf;
              const resp = await fetch(cfg.deleteApiPath, {{
                method: "POST",
                credentials: "same-origin",
                headers,
                body: "{{}}",
              }});
              const data = await resp.json().catch(() => ({{}}));
              if (resp.ok && data && data.ok) {{
                signedInBox.classList.add("hidden");
                signedOutBox.classList.add("hidden");
                deletedTitle.textContent = cfg.successTitle;
                deletedBody.textContent = cfg.successBody;
                deletedBox.classList.remove("hidden");
                return;
              }}
              const msg =
                data && data.error === "admin_account_delete_forbidden"
                  ? cfg.errorAdmin
                  : cfg.errorGeneric;
              if (errorEl) {{
                errorEl.textContent = msg;
                errorEl.classList.remove("hidden");
              }}
            }} catch (_err) {{
              if (errorEl) {{
                errorEl.textContent = cfg.errorGeneric;
                errorEl.classList.remove("hidden");
              }}
            }}
            deleteBtn.textContent = cfg.deleteButton;
            deleteBtn.disabled = !confirmInput.checked;
          }});
        }}

        fetch("/api/auth/session", {{ credentials: "same-origin" }})
          .then((r) => r.json())
          .then((data) => {{
            if (data && data.authenticated) {{
              const label =
                (data.user && (data.user.email || data.user.username || data.user.first_name)) ||
                (data.user && data.user.user_id ? "#" + data.user.user_id : "");
              if (identityEl) {{
                identityEl.textContent = label
                  ? cfg.signedInPrefix + ": " + label
                  : cfg.signedInPrefix;
              }}
              signedOutBox.classList.add("hidden");
              signedInBox.classList.remove("hidden");
            }}
          }})
          .catch(() => {{}});
      }})();
    </script>
  </body>
</html>
"""
    response = web.Response(text=html_text, content_type="text/html", charset="utf-8")
    response.headers["Cache-Control"] = "no-store"
    return response
