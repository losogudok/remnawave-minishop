"""Maskable PWA icon rendering and theme-aware background color resolution."""

from __future__ import annotations

import hashlib
import io
import re
from collections import OrderedDict

from PIL import Image, ImageOps, UnidentifiedImageError

from config.settings import Settings
from config.webapp_themes_config import (
    effective_webapp_theme_tokens,
    resolve_webapp_theme_selection,
)

PWA_DEFAULT_BACKGROUND_COLOR = "#03070b"
PWA_FALLBACK_PRIMARY_COLOR = "#00fe7a"
# W3C maskable safe circle is 80% of the canvas diameter; 72% keeps circular
# and square logos cleanly inside the safe area on Android adaptive launchers.
_TRANSPARENT_ARTWORK_SCALE = 0.72
_UNIFORM_OPAQUE_ARTWORK_SCALE = 0.80
_OPAQUE_ALPHA_THRESHOLD = 240
_UNIFORM_CORNER_MAX_SPREAD = 24
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_MASKABLE_CACHE_MAX_ENTRIES = 32
_MASKABLE_ICON_CACHE: OrderedDict[tuple[str, int, str], bytes] = OrderedDict()


def _normalize_hex_color(raw: str | None) -> str | None:
    text = str(raw or "").strip()
    if not _HEX_COLOR_RE.fullmatch(text):
        return None
    if len(text) == 4:
        r, g, b = text[1], text[2], text[3]
        return f"#{r}{r}{g}{g}{b}{b}".lower()
    return text.lower()


def _hex_to_rgb(color_hex: str) -> tuple[int, int, int]:
    normalized = _normalize_hex_color(color_hex) or PWA_DEFAULT_BACKGROUND_COLOR
    return (
        int(normalized[1:3], 16),
        int(normalized[3:5], 16),
        int(normalized[5:7], 16),
    )


def pwa_background_color(settings: Settings) -> str:
    """Resolve the opaque background color for the PWA manifest and maskable icons."""
    try:
        catalog = settings.webapp_themes_catalog
        theme = resolve_webapp_theme_selection(catalog, settings.WEBAPP_DEFAULT_THEME)
        if theme is not None:
            primary = str(settings.WEBAPP_PRIMARY_COLOR or "").strip() or PWA_FALLBACK_PRIMARY_COLOR
            tokens = effective_webapp_theme_tokens(theme, primary)
            normalized = _normalize_hex_color(getattr(tokens, "bg", None))
            if normalized is not None:
                return normalized
    except Exception:
        pass
    return PWA_DEFAULT_BACKGROUND_COLOR


def _fit_artwork(artwork: Image.Image, max_side: int) -> Image.Image:
    width, height = artwork.size
    if width < 1 or height < 1:
        return artwork
    scale = max_side / max(width, height)
    target_w = max(1, round(width * scale))
    target_h = max(1, round(height * scale))
    if (target_w, target_h) == (width, height):
        return artwork
    return artwork.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _uniform_corner_rgb(corners: list[tuple[int, int, int, int]]) -> tuple[int, int, int] | None:
    if any(pixel[3] < _OPAQUE_ALPHA_THRESHOLD for pixel in corners):
        return None
    for channel in range(3):
        values = [pixel[channel] for pixel in corners]
        if max(values) - min(values) > _UNIFORM_CORNER_MAX_SPREAD:
            return None
    return (
        round(sum(pixel[0] for pixel in corners) / len(corners)),
        round(sum(pixel[1] for pixel in corners) / len(corners)),
        round(sum(pixel[2] for pixel in corners) / len(corners)),
    )


def render_maskable_icon_png(
    source_bytes: bytes,
    size: int,
    *,
    background_hex: str = PWA_DEFAULT_BACKGROUND_COLOR,
) -> bytes:
    """Render an opaque, safe-zone-padded PNG suitable for ``purpose: 'maskable'``."""
    normalized_bg = _normalize_hex_color(background_hex) or PWA_DEFAULT_BACKGROUND_COLOR
    cache_key = (hashlib.sha256(source_bytes).hexdigest(), size, normalized_bg)
    cached = _MASKABLE_ICON_CACHE.get(cache_key)
    if cached is not None:
        _MASKABLE_ICON_CACHE.move_to_end(cache_key)
        return cached

    try:
        with Image.open(io.BytesIO(source_bytes)) as opened:
            opened.seek(0)
            source = ImageOps.exif_transpose(opened).convert("RGBA")
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise ValueError("maskable icon source must be a valid raster image") from exc

    width, height = source.size
    corners = [
        source.getpixel((0, 0)),
        source.getpixel((width - 1, 0)),
        source.getpixel((0, height - 1)),
        source.getpixel((width - 1, height - 1)),
    ]
    corner_tuples: list[tuple[int, int, int, int]] = [
        (int(p[0]), int(p[1]), int(p[2]), int(p[3]))
        for p in corners
        if isinstance(p, tuple) and len(p) == 4
    ]
    has_transparency = any(pixel[3] < _OPAQUE_ALPHA_THRESHOLD for pixel in corner_tuples)

    if has_transparency:
        bbox = source.getbbox()
        artwork = source.crop(bbox) if bbox is not None else source
        bg_rgb = _hex_to_rgb(normalized_bg)
        fitted = _fit_artwork(artwork, max(1, round(size * _TRANSPARENT_ARTWORK_SCALE)))
        canvas = Image.new("RGBA", (size, size), (*bg_rgb, 255))
        left = (size - fitted.width) // 2
        top = (size - fitted.height) // 2
        canvas.alpha_composite(fitted, (left, top))
        output_image = canvas.convert("RGB")
    else:
        uniform_rgb = _uniform_corner_rgb(corner_tuples)
        if uniform_rgb is not None:
            fitted = _fit_artwork(source, max(1, round(size * _UNIFORM_OPAQUE_ARTWORK_SCALE)))
            canvas = Image.new("RGBA", (size, size), (*uniform_rgb, 255))
            left = (size - fitted.width) // 2
            top = (size - fitted.height) // 2
            canvas.alpha_composite(fitted, (left, top))
            output_image = canvas.convert("RGB")
        else:
            output_image = ImageOps.fit(
                source, (size, size), method=Image.Resampling.LANCZOS
            ).convert("RGB")

    buffer = io.BytesIO()
    output_image.save(buffer, format="PNG", optimize=True)
    rendered = buffer.getvalue()

    _MASKABLE_ICON_CACHE[cache_key] = rendered
    while len(_MASKABLE_ICON_CACHE) > _MASKABLE_CACHE_MAX_ENTRIES:
        _MASKABLE_ICON_CACHE.popitem(last=False)
    return rendered
