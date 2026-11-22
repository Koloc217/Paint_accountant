"""Tests for color_math: conversions, CIE76, CIEDE2000, and perception scale."""

import pytest
from paint_accountant.color_math import (
    hex_to_rgb,
    rgb_to_lab,
    hex_to_lab,
    delta_e_76,
    delta_e_cie2000,
    perception_rating,
)


def test_hex_to_rgb():
    assert hex_to_rgb("#ffffff") == (1.0, 1.0, 1.0)
    assert hex_to_rgb("000000") == (0.0, 0.0, 0.0)
    assert hex_to_rgb("#ff0000") == (1.0, 0.0, 0.0)
    with pytest.raises(ValueError):
        hex_to_rgb("xyz")


def test_rgb_to_lab():
    # Pure white D65
    L, a, b = rgb_to_lab(1.0, 1.0, 1.0)
    assert round(L, 1) == 100.0
    assert abs(a) < 0.1
    assert abs(b) < 0.1

    # Pure black
    L, a, b = rgb_to_lab(0.0, 0.0, 0.0)
    assert L == 0.0
    assert a == 0.0
    assert b == 0.0


def test_ciede2000_sharma_benchmarks():
    """Verify CIEDE2000 implementation with official Sharma et al. (2005) test data."""
    # Pair 1: Expected 2.0425
    p1_1 = (50.0, 2.6772, -79.7751)
    p1_2 = (50.0, 0.0000, -82.7485)
    assert round(delta_e_cie2000(p1_1, p1_2), 4) == 2.0425

    # Pair 2: Expected 2.8615
    p2_1 = (50.0, 3.1571, -77.2803)
    p2_2 = (50.0, 0.0000, -82.7485)
    assert round(delta_e_cie2000(p2_1, p2_2), 4) == 2.8615

    # Same color: Delta E is 0
    assert delta_e_cie2000(p1_1, p1_1) == 0.0


def test_delta_e_76():
    lab1 = (50.0, 10.0, 20.0)
    lab2 = (53.0, 14.0, 20.0)
    # sqrt(3^2 + 4^2 + 0^2) = 5.0
    assert delta_e_76(lab1, lab2) == 5.0


def test_perception_rating():
    assert perception_rating(0.5)["key"] == "identical"
    assert perception_rating(1.8)["key"] == "ideal_match"
    assert perception_rating(3.5)["key"] == "very_close"
    assert perception_rating(6.2)["key"] == "similar"
    assert perception_rating(10.5)["key"] == "distant"
    assert perception_rating(25.0)["key"] == "different"


def test_classify_paint_category():
    from paint_accountant.color_math import classify_paint_category

    assert classify_paint_category(["Металлик", "Слой"]) == "metallic"
    assert classify_paint_category(["Metallic"]) == "metallic"
    assert classify_paint_category(["Лак", "Глянец"]) == "technical"
    assert classify_paint_category(["Техническая"]) == "technical"
    assert classify_paint_category(["Масляные"]) == "oil"
    assert classify_paint_category(["Oil", "White"]) == "oil"
    assert classify_paint_category(["Проливка"]) == "wash_contrast_ink"
    assert classify_paint_category(["Контраст"]) == "wash_contrast_ink"
    assert classify_paint_category(["Чернила"]) == "wash_contrast_ink"
    assert classify_paint_category(["Speedpaint"]) == "wash_contrast_ink"
    assert classify_paint_category(["Wash", "Contrast"]) == "wash_contrast_ink"
    assert classify_paint_category(["Основа"]) == "base"
    assert classify_paint_category(["Слой"]) == "base"
    assert classify_paint_category([]) == "base"
    assert classify_paint_category(None) == "base"

