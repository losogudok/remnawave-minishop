"""Android application deep-link and direct APK download settings."""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings


class AndroidAppSettings(BaseSettings):
    ANDROID_APP_LINK_PACKAGE_NAME: str = Field(
        default="com.freemanvpn.android",
        description=(
            "Android applicationId used for /.well-known/assetlinks.json and "
            "the /payment-return fallback deep link."
        ),
    )
    ANDROID_APP_LINK_SHA256_CERT_FINGERPRINTS: str = Field(
        default="",
        description=(
            "Comma- or newline-separated SHA-256 signing certificate fingerprints "
            "published in /.well-known/assetlinks.json for Android App Links."
        ),
    )
    ANDROID_PLAY_APP_LINK_PACKAGE_NAME: str = Field(
        default="com.freeman.app",
        description=(
            "Google Play Android applicationId used for /.well-known/assetlinks.json and "
            "the /payment-return fallback deep link when distinct from "
            "ANDROID_APP_LINK_PACKAGE_NAME."
        ),
    )
    ANDROID_PLAY_APP_LINK_SHA256_CERT_FINGERPRINTS: str = Field(
        default="",
        description=(
            "Comma- or newline-separated SHA-256 signing certificate fingerprints "
            "(Play App Signing) published in /.well-known/assetlinks.json for "
            "ANDROID_PLAY_APP_LINK_PACKAGE_NAME."
        ),
    )
    ANDROID_APP_DOWNLOAD_ENABLED: bool = Field(
        default=False,
        description=(
            "Show a direct Android APK download button in the Telegram bot main menu "
            "and on the Mini App home screen for Android users."
        ),
    )
    ANDROID_APP_DOWNLOAD_URL: str | None = Field(
        default=None,
        description=(
            "Direct HTTPS URL to the latest Android APK release shown when "
            "ANDROID_APP_DOWNLOAD_ENABLED is true."
        ),
    )


ANDROID_APP_DOWNLOAD_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "ANDROID_APP_DOWNLOAD_ENABLED",
        "ANDROID_APP_DOWNLOAD_URL",
    }
)


def resolve_android_app_download_url(settings: AndroidAppSettings) -> str | None:
    """Return the validated HTTP(S) APK download URL when the feature is enabled."""
    if not bool(getattr(settings, "ANDROID_APP_DOWNLOAD_ENABLED", False)):
        return None
    raw = str(getattr(settings, "ANDROID_APP_DOWNLOAD_URL", None) or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return raw
