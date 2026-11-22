"""Color space conversions and color difference metrics (CIE76, CIEDE2000).

Pure Python implementation using only the standard library (math).
Compatible with all platforms (Windows, Linux, Raspberry Pi ARM64).
"""

from __future__ import annotations

import math
from typing import Any


def hex_to_rgb(hex_str: str) -> tuple[float, float, float]:
    """Convert hex string (e.g. '#1a2b3c' or '1a2b3c') to normalized RGB (0.0 - 1.0)."""
    h = hex_str.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"Invalid hex color string: {hex_str!r}")
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
    )


def rgb_to_lab(r: float, g: float, b: float) -> tuple[float, float, float]:
    """Convert sRGB (0.0 - 1.0) to CIE L*a*b* under standard D65 illuminant (2° observer)."""

    def pivot_rgb(c: float) -> float:
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92

    r_lin = pivot_rgb(r)
    g_lin = pivot_rgb(g)
    b_lin = pivot_rgb(b)

    # sRGB to XYZ (D65 standard illuminant, 2 deg observer)
    x = r_lin * 0.4124564 + g_lin * 0.3575761 + b_lin * 0.1804375
    y = r_lin * 0.2126729 + g_lin * 0.7151522 + b_lin * 0.0721750
    z = r_lin * 0.0193339 + g_lin * 0.1191920 + b_lin * 0.9503041

    # Normalize by D65 reference white (Xn=0.95047, Yn=1.00000, Zn=1.08883)
    xr = x / 0.95047
    yr = y / 1.00000
    zr = z / 1.08883

    def pivot_xyz(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.00885645 else 7.787037 * t + 16.0 / 116.0

    fx = pivot_xyz(xr)
    fy = pivot_xyz(yr)
    fz = pivot_xyz(zr)

    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_val = 200.0 * (fy - fz)
    return (L, a, b_val)


def hex_to_lab(hex_str: str) -> tuple[float, float, float]:
    """Convert hex string directly to CIE L*a*b*."""
    r, g, b = hex_to_rgb(hex_str)
    return rgb_to_lab(r, g, b)


def delta_e_76(
    lab1: tuple[float, float, float],
    lab2: tuple[float, float, float],
) -> float:
    """Euclidean distance in CIE L*a*b* space (CIE 1976)."""
    return math.sqrt(
        (lab1[0] - lab2[0]) ** 2 + (lab1[1] - lab2[1]) ** 2 + (lab1[2] - lab2[2]) ** 2
    )


def delta_e_cie2000(
    lab1: tuple[float, float, float],
    lab2: tuple[float, float, float],
    k_L: float = 1.0,
    k_C: float = 1.0,
    k_H: float = 1.0,
) -> float:
    """CIEDE2000 color difference formula (CIE standard 142-2001).

    Matches the reference implementation and benchmark data by Sharma et al. (2005).
    """
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2

    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_bar = (c1 + c2) / 2.0

    c_bar7 = c_bar**7
    g = 0.5 * (1.0 - math.sqrt(c_bar7 / (c_bar7 + 25.0**7))) if c_bar > 0 else 0.0

    a1_prime = (1.0 + g) * a1
    a2_prime = (1.0 + g) * a2

    c1_prime = math.hypot(a1_prime, b1)
    c2_prime = math.hypot(a2_prime, b2)
    c_bar_prime = (c1_prime + c2_prime) / 2.0

    h1_prime = math.degrees(math.atan2(b1, a1_prime)) % 360.0
    h2_prime = math.degrees(math.atan2(b2, a2_prime)) % 360.0

    delta_L_prime = L2 - L1
    delta_C_prime = c2_prime - c1_prime

    if c1_prime * c2_prime == 0.0:
        delta_h_prime = 0.0
    elif abs(h2_prime - h1_prime) <= 180.0:
        delta_h_prime = h2_prime - h1_prime
    elif h2_prime - h1_prime > 180.0:
        delta_h_prime = (h2_prime - h1_prime) - 360.0
    else:
        delta_h_prime = (h2_prime - h1_prime) + 360.0

    delta_H_prime = (
        2.0
        * math.sqrt(c1_prime * c2_prime)
        * math.sin(math.radians(delta_h_prime / 2.0))
    )

    L_bar_prime = (L1 + L2) / 2.0

    if c1_prime * c2_prime == 0.0:
        h_bar_prime = h1_prime + h2_prime
    elif abs(h1_prime - h2_prime) <= 180.0:
        h_bar_prime = (h1_prime + h2_prime) / 2.0
    elif h1_prime + h2_prime < 360.0:
        h_bar_prime = (h1_prime + h2_prime + 360.0) / 2.0
    else:
        h_bar_prime = (h1_prime + h2_prime - 360.0) / 2.0

    T = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar_prime - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar_prime))
        + 0.32 * math.cos(math.radians(3.0 * h_bar_prime + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar_prime - 63.0))
    )

    delta_theta = 30.0 * math.exp(-(((h_bar_prime - 275.0) / 25.0) ** 2))
    c_bar_prime7 = c_bar_prime**7
    r_c = (
        2.0 * math.sqrt(c_bar_prime7 / (c_bar_prime7 + 25.0**7))
        if c_bar_prime > 0
        else 0.0
    )
    s_l = 1.0 + (0.015 * (L_bar_prime - 50.0) ** 2) / math.sqrt(
        20.0 + (L_bar_prime - 50.0) ** 2
    )
    s_c = 1.0 + 0.045 * c_bar_prime
    s_h = 1.0 + 0.015 * c_bar_prime * T
    r_t = -math.sin(math.radians(2.0 * delta_theta)) * r_c

    de00 = math.sqrt(
        (delta_L_prime / (k_L * s_l)) ** 2
        + (delta_C_prime / (k_C * s_c)) ** 2
        + (delta_H_prime / (k_H * s_h)) ** 2
        + r_t * (delta_C_prime / (k_C * s_c)) * (delta_H_prime / (k_H * s_h))
    )
    return de00


# Perception scale thresholds: (max_de, rating_key, ru_label, en_label, ru_desc, en_desc)
PERCEPTION_SCALE: list[tuple[float, str, str, str, str, str]] = [
    (
        1.0,
        "identical",
        "Идентично",
        "Identical",
        "Неразличимо человеческим глазом",
        "Imperceptible to the human eye",
    ),
    (
        2.5,
        "ideal_match",
        "Идеальная замена",
        "Ideal match",
        "Практически незаметная разница на миниатюре",
        "Imperceptible difference on a miniature",
    ),
    (
        5.0,
        "very_close",
        "Очень близко",
        "Very close",
        "Отличный визуальный аналог",
        "Very close alternative shade",
    ),
    (
        8.0,
        "similar",
        "Похожий оттенок",
        "Similar shade",
        "Один тон, небольшое отличие по светлоте или насыщенности",
        "Same color family, slight difference in lightness or saturation",
    ),
    (
        12.0,
        "distant",
        "Далекий оттенок",
        "Distant shade",
        "Заметно отличается, но близкая цветовая гамма",
        "Noticeable difference, neighboring color hue",
    ),
]


def perception_rating(delta_e: float, lang: str = "ru") -> dict[str, Any]:
    """Return perception scale info for a given Delta E value."""
    for max_de, key, ru_lbl, en_lbl, ru_desc, en_desc in PERCEPTION_SCALE:
        if delta_e < max_de:
            return {
                "key": key,
                "label": en_lbl if lang == "en" else ru_lbl,
                "label_ru": ru_lbl,
                "label_en": en_lbl,
                "desc": en_desc if lang == "en" else ru_desc,
                "desc_ru": ru_desc,
                "desc_en": en_desc,
                "delta_e": round(delta_e, 2),
            }
    return {
        "key": "different",
        "label": "Different color" if lang == "en" else "Другой цвет",
        "label_ru": "Другой цвет",
        "label_en": "Different color",
        "desc": (
            "Too different for direct replacement"
            if lang == "en"
            else "Слишком большая разница для прямой замены"
        ),
        "desc_ru": "Слишком большая разница для прямой замены",
        "desc_en": "Too different for direct replacement",
        "delta_e": round(delta_e, 2),
    }


PAINT_CATEGORIES: dict[str, dict[str, str]] = {
    "metallic": {"ru": "Металлик", "en": "Metallic"},
    "oil": {"ru": "Масляная", "en": "Oil"},
    "wash_contrast_ink": {"ru": "Проливка / Контраст / Чернила", "en": "Wash / Contrast / Ink"},
    "technical": {"ru": "Техническая / Лак", "en": "Technical / Varnish"},
    "base": {"ru": "Базовая", "en": "Base / Layer"},
    # legacy / specific aliases
    "wash": {"ru": "Проливка", "en": "Wash / Shade"},
    "contrast": {"ru": "Контраст", "en": "Contrast / Speedpaint"},
    "ink": {"ru": "Чернила", "en": "Ink"},
}


def classify_paint_category(tag_names: Any) -> str:
    """Classify miniature paint into a category based on its tags.

    Categories:
    - 'technical': varnishes, thinners, mediums, special effect textures (non-color auxiliaries).
    - 'metallic': metallic flake paints (gold, silver, bronze, copper).
    - 'oil': artist oils, oil washes, oilbrushers (oil-based / solvent-thinned).
    - 'wash_contrast_ink': washes/shades, contrasts/speedpaints/xpress, and inks (translucent / flow acrylics).
    - 'base': standard opaque base, layer, primer and acrylic colors.
    """
    if not tag_names:
        return "base"
    if isinstance(tag_names, str):
        raw_tags = tag_names.split(",")
    else:
        raw_tags = list(tag_names)

    lower_tags = {t.lower().strip() for t in raw_tags if t and t.strip()}

    if any(
        t in lower_tags
        for t in (
            "varnish",
            "лак",
            "technical",
            "техническая",
            "special effect",
            "спецэффект",
        )
    ):
        return "technical"

    if any(t in lower_tags for t in ("metallic", "metal", "металлик")):
        return "metallic"

    oil_keywords = ("oil", "oils", "oilbrusher", "масло", "масляная", "масляные")
    if any(
        t in oil_keywords or "масл" in t or t.startswith("oil")
        for t in lower_tags
    ):
        return "oil"

    if any(
        t in lower_tags
        for t in (
            "wash",
            "проливка",
            "shade",
            "accent",
            "contrast",
            "контраст",
            "speedpaint",
            "xpress",
            "ink",
            "inks",
            "чернила",
        )
    ):
        return "wash_contrast_ink"

    return "base"

