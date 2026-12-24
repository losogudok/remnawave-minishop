"""Theme-aware color palette resolution for branded HTML emails.

Kept free of third-party top-level imports so ``python -S`` email preview
generators can import email templates without site-packages installed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from config.settings import Settings

_BG = "#05070a"
_CARD_BG = "#0e1116"
_BORDER = "#1a1f27"
_BORDER_STRONG = "#303844"
_TEXT = "#e6e9ef"
_HEADING = "#ffffff"
_TEXT_MUTED = "#9aa3b2"
_TEXT_DIM = "#5d6573"
_CODE_BG = "#141923"
_DEFAULT_ACCENT = "#00fe7a"

_LIGHT_BG = "#f4f5f7"
_LIGHT_CARD_BG = "#ffffff"
_LIGHT_BORDER = "#e2e5ea"
_LIGHT_BORDER_STRONG = "#cbd2dc"
_LIGHT_TEXT = "#0f1015"
_LIGHT_TEXT_MUTED = "#4b5563"
_LIGHT_TEXT_DIM = "#64748b"
_LIGHT_CODE_BG = "#eaecef"

_MIN_BUTTON_CONTRAST_RATIO = 4.5
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGBA_RE = re.compile(
    r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9]*\.?[0-9]+))?\s*\)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _EmailPalette:
    color_scheme: str
    bg: str
    card_bg: str
    surface_bg: str
    border: str
    border_strong: str
    text: str
    heading: str
    text_muted: str
    text_dim: str
    accent: str
    accent_contrast: str
    code_bg: str


def _parse_hex_rgba(value: str | None) -> tuple[int, int, int, float] | None:
    if not value:
        return None
    candidate = value.strip()
    if not _HEX_RE.match(candidate):
        return None
    digits = candidate[1:]
    if len(digits) in (3, 4):
        digits = "".join(ch * 2 for ch in digits)
    red = int(digits[0:2], 16)
    green = int(digits[2:4], 16)
    blue = int(digits[4:6], 16)
    alpha = int(digits[6:8], 16) / 255.0 if len(digits) == 8 else 1.0
    return (red, green, blue, alpha)


def _normalize_opaque_hex(value: str | None) -> str | None:
    parsed = _parse_hex_rgba(value)
    if parsed is None or parsed[3] < 1.0:
        return None
    return _rgb_to_hex(parsed[0], parsed[1], parsed[2])


def _hex_to_rgb(value: str | None) -> tuple[int, int, int]:
    parsed = _parse_hex_rgba(value)
    if parsed is None:
        return (0, 0, 0)
    return (parsed[0], parsed[1], parsed[2])


def _hex_to_rgba(value: str | None) -> tuple[int, int, int, int]:
    return (*_hex_to_rgb(value), 255)


def _rgb_to_hex(red: int, green: int, blue: int) -> str:
    r = max(0, min(255, red))
    g = max(0, min(255, green))
    b = max(0, min(255, blue))
    return f"#{r:02x}{g:02x}{b:02x}"


def _composite_over(
    red: int,
    green: int,
    blue: int,
    alpha: float,
    *,
    base_bg: str,
) -> str:
    clamped_alpha = max(0.0, min(1.0, alpha))
    bg_r, bg_g, bg_b = _hex_to_rgb(base_bg)
    return _rgb_to_hex(
        round(red * clamped_alpha + bg_r * (1.0 - clamped_alpha)),
        round(green * clamped_alpha + bg_g * (1.0 - clamped_alpha)),
        round(blue * clamped_alpha + bg_b * (1.0 - clamped_alpha)),
    )


def _resolve_email_hex(value: str | None, *, base_bg: str, fallback: str) -> str:
    """Resolve #RGB/#RGBA/#RRGGBB/#RRGGBBAA or rgb(a) into a solid email-safe hex color."""
    parsed_hex = _parse_hex_rgba(value)
    if parsed_hex is not None:
        r, g, b, alpha = parsed_hex
        if alpha >= 1.0:
            return _rgb_to_hex(r, g, b)
        return _composite_over(r, g, b, alpha, base_bg=base_bg)

    raw = str(value or "").strip()
    match = _RGBA_RE.match(raw)
    if not match:
        return fallback
    r, g, b = (min(255, int(match.group(i))) for i in (1, 2, 3))
    alpha_raw = match.group(4)
    alpha = 1.0 if alpha_raw is None else float(alpha_raw)
    return _composite_over(r, g, b, alpha, base_bg=base_bg)


def _safe_color(value: str | None, *, base_bg: str = _BG) -> str:
    return _resolve_email_hex(value, base_bg=base_bg, fallback=_DEFAULT_ACCENT)


def _relative_luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb(hex_color)
    channels = [
        channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in (r / 255.0, g / 255.0, b / 255.0)
    ]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(first_hex: str, second_hex: str) -> float:
    l1 = _relative_luminance(first_hex)
    l2 = _relative_luminance(second_hex)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def _contrast_text_for_bg(hex_color: str) -> str:
    dark_ratio = _contrast_ratio(_BG, hex_color)
    light_ratio = _contrast_ratio(_HEADING, hex_color)
    return _BG if dark_ratio >= light_ratio else _HEADING


def _default_dark_palette(accent: str | None = None) -> _EmailPalette:
    resolved_accent = _safe_color(accent, base_bg=_CARD_BG)
    return _EmailPalette(
        color_scheme="dark",
        bg=_BG,
        card_bg=_CARD_BG,
        surface_bg=_BG,
        border=_BORDER,
        border_strong=_BORDER_STRONG,
        text=_TEXT,
        heading=_HEADING,
        text_muted=_TEXT_MUTED,
        text_dim=_TEXT_DIM,
        accent=resolved_accent,
        accent_contrast=_contrast_text_for_bg(resolved_accent),
        code_bg=_CODE_BG,
    )


def _theme_palette(settings: Settings) -> _EmailPalette:
    try:
        raw_primary = settings.WEBAPP_PRIMARY_COLOR
    except AttributeError:
        raw_primary = None
    primary = _safe_color(raw_primary, base_bg=_CARD_BG)
    primary_for_theme = (
        str(raw_primary).strip() if _parse_hex_rgba(raw_primary) is not None else primary
    )

    try:
        catalog = settings.webapp_themes_catalog
    except AttributeError:
        catalog = None
    if catalog is None:
        return _default_dark_palette(primary)

    try:
        from config.webapp_themes_config import (
            effective_webapp_theme_tokens,
            resolve_webapp_theme_selection,
        )

        theme = resolve_webapp_theme_selection(catalog)
        if theme is None:
            return _default_dark_palette(primary)
        tokens = effective_webapp_theme_tokens(theme, primary_for_theme)
    except Exception:
        return _default_dark_palette(primary)

    is_light = str(tokens.color_scheme or "dark").strip().lower() == "light"
    default_bg = _LIGHT_BG if is_light else _BG
    default_card = _LIGHT_CARD_BG if is_light else _CARD_BG
    default_border = _LIGHT_BORDER if is_light else _BORDER
    default_border_strong = _LIGHT_BORDER_STRONG if is_light else _BORDER_STRONG
    default_text = _LIGHT_TEXT if is_light else _TEXT
    default_muted = _LIGHT_TEXT_MUTED if is_light else _TEXT_MUTED
    default_dim = _LIGHT_TEXT_DIM if is_light else _TEXT_DIM
    default_code_bg = _LIGHT_CODE_BG if is_light else _CODE_BG

    bg = _resolve_email_hex(tokens.bg, base_bg=default_bg, fallback=default_bg)
    card_bg = _resolve_email_hex(tokens.panel, base_bg=bg, fallback=default_card)
    surface_bg = bg if is_light else _resolve_email_hex(tokens.bg, base_bg=card_bg, fallback=bg)
    border = _resolve_email_hex(tokens.border, base_bg=card_bg, fallback=default_border)
    border_strong = _resolve_email_hex(
        tokens.border_strong,
        base_bg=card_bg,
        fallback=default_border_strong,
    )
    text = _resolve_email_hex(tokens.text, base_bg=card_bg, fallback=default_text)
    heading = text if is_light else (_normalize_opaque_hex(tokens.text) or _HEADING)
    text_muted = _resolve_email_hex(tokens.muted, base_bg=card_bg, fallback=default_muted)
    text_dim = _resolve_email_hex(tokens.dim, base_bg=card_bg, fallback=default_dim)
    accent = _resolve_email_hex(
        tokens.accent or raw_primary,
        base_bg=card_bg,
        fallback=_DEFAULT_ACCENT,
    )

    explicit_contrast = (
        _resolve_email_hex(tokens.accent_contrast, base_bg=accent, fallback="")
        if tokens.accent_contrast
        else ""
    )
    if (
        explicit_contrast
        and _contrast_ratio(explicit_contrast, accent) >= _MIN_BUTTON_CONTRAST_RATIO
    ):
        accent_contrast = explicit_contrast
    else:
        accent_contrast = _contrast_text_for_bg(accent)

    code_bg = _resolve_email_hex(tokens.panel_2, base_bg=surface_bg, fallback=default_code_bg)

    return _EmailPalette(
        color_scheme="light" if is_light else "dark",
        bg=bg,
        card_bg=card_bg,
        surface_bg=surface_bg,
        border=border,
        border_strong=border_strong,
        text=text,
        heading=heading,
        text_muted=text_muted,
        text_dim=text_dim,
        accent=accent,
        accent_contrast=accent_contrast,
        code_bg=code_bg,
    )
