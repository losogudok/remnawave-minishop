"""Single backend source of truth for the application display and scheduling timezone."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:
    from config.settings import Settings

DEFAULT_APP_TIMEZONE = "Europe/Moscow"


def resolve_app_timezone(tz_name: str | None) -> ZoneInfo:
    """Resolve an IANA timezone name, falling back to ``DEFAULT_APP_TIMEZONE`` if blank."""
    name = (tz_name or "").strip() or DEFAULT_APP_TIMEZONE
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid IANA timezone: {name!r}") from exc


def app_timezone_name(settings: Settings | None = None) -> str:
    """Return the validated IANA timezone name configured in ``settings.APP_TIMEZONE``."""
    raw: str | None = None
    if settings is not None:
        try:
            raw = settings.APP_TIMEZONE
        except AttributeError:
            raw = None
    name = str(raw or "").strip() or DEFAULT_APP_TIMEZONE
    resolve_app_timezone(name)
    return name


def app_timezone(settings: Settings | None = None) -> ZoneInfo:
    """Return the ``ZoneInfo`` configured in ``settings.APP_TIMEZONE``."""
    return resolve_app_timezone(app_timezone_name(settings))


def parse_app_datetime(
    raw: str | None,
    tz: ZoneInfo,
    *,
    end_of_day: bool = False,
) -> datetime | None:
    """Parse an ISO-8601 date or datetime string into UTC using ``tz`` for naive values."""
    text = (raw or "").strip()
    if not text:
        return None
    is_date_only = len(text) == 10 and "T" not in text and "t" not in text and " " not in text
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    if end_of_day and is_date_only:
        parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    return parsed.astimezone(UTC)


def normalize_app_datetime_iso(raw: str, tz: ZoneInfo) -> str:
    """Validate an ISO-8601 datetime and serialize it with ``tz``'s explicit offset."""
    text = raw.strip()
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    normalized = parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed.astimezone(tz)
    return normalized.isoformat()
