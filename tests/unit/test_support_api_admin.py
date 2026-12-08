import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from bot.app.web.admin_api_impl import support as support_admin_module
from bot.app.web.admin_api_impl.support import AdminTicketPatchPayload, AdminTicketReplyPayload


def test_admin_patch_payload_accepts_closed_status_and_urgent_priority():
    payload = AdminTicketPatchPayload.model_validate(
        {"status": "closed", "priority": "urgent", "category": "billing"}
    )

    assert payload.status == "closed"
    assert payload.priority == "urgent"


def test_admin_reply_payload_supports_internal_note():
    payload = AdminTicketReplyPayload.model_validate({"body": " note ", "is_internal_note": True})

    assert payload.body == "note"
    assert payload.is_internal_note is True
    assert payload.body_format == "text"
    assert payload.buttons == []


def test_admin_reply_payload_accepts_markup_and_buttons():
    payload = AdminTicketReplyPayload.model_validate(
        {
            "body": "<b>hi</b>",
            "body_format": "html",
            "buttons": [{"kind": "promo_webapp", "label": "Take it", "promo_code": "SAVE"}],
        }
    )

    assert payload.body_format == "html"
    assert payload.buttons[0].promo_code == "SAVE"


def test_admin_reply_payload_rejects_an_unknown_body_format():
    with pytest.raises(ValidationError):
        AdminTicketReplyPayload.model_validate({"body": "hi", "body_format": "markdown"})


def test_admin_reply_payload_caps_the_number_of_buttons():
    with pytest.raises(ValidationError):
        AdminTicketReplyPayload.model_validate(
            {
                "body": "hi",
                "buttons": [
                    {"kind": "url", "label": str(index), "url": "https://x.dev"}
                    for index in range(5)
                ],
            }
        )


def test_admin_support_reply_route_rejects_giveaway_join_button() -> None:
    @asynccontextmanager
    async def session_factory() -> Any:
        yield SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(user_id=77)))

    class _Request:
        content_type = "application/json"

        def __init__(self) -> None:
            self.match_info = {"id": "12"}
            self.app: dict[str, Any] = {
                "async_session_factory": session_factory,
            }

        async def json(self) -> dict[str, Any]:
            return {
                "body": "Hello",
                "buttons": [{"kind": "giveaway_join", "label": "Join"}],
            }

    async def run() -> None:
        with (
            patch.object(support_admin_module, "_require_admin_user_id", return_value=1),
            patch.object(
                support_admin_module,
                "_personalize_reply_body",
                AsyncMock(return_value=("Hello", "ru")),
            ),
        ):
            response = await support_admin_module.admin_support_ticket_reply_route(
                cast(Any, _Request())
            )
        assert response.status == 400
        assert json.loads(response.body) == {
            "ok": False,
            "error": "button_kind_invalid",
            "message": "giveaway_join",
        }

    asyncio.run(run())
