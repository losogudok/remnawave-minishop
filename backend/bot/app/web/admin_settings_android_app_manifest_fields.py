"""Admin-editable direct Android APK download settings."""

from bot.app.web.admin_settings_manifest_types import SettingField

ANDROID_APP_SETTINGS_FIELDS: list[SettingField] = [
    SettingField(
        "ANDROID_APP_DOWNLOAD_ENABLED",
        "bool",
        "general",
        "Android APK download button",
        (
            "Show a direct APK download button in the Telegram bot start menu and on the "
            "Mini App home screen for Android users."
        ),
        optional=False,
        i18n_label_key="admin_settings_field_android_app_download_enabled_label",
        i18n_description_key="admin_settings_field_android_app_download_enabled_description",
    ),
    SettingField(
        "ANDROID_APP_DOWNLOAD_URL",
        "url",
        "general",
        "Direct APK URL (latest release)",
        "Direct HTTPS link to download the latest Android APK release.",
        placeholder="https://example.com/releases/latest/download/app.apk",
        allow_empty=True,
        i18n_label_key="admin_settings_field_android_app_download_url_label",
        i18n_description_key="admin_settings_field_android_app_download_url_description",
    ),
]
