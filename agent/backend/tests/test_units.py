"""Unit normalization and quantity parsing used by the engineering tools."""

from __future__ import annotations

from app.engineering.units import find_number, normalize_number


def test_normalizes_mass_speed_and_duration():
    assert normalize_number("10", "kg").normalized_value == 10
    assert round(normalize_number("22", "lb").normalized_value, 3) == 9.979
    assert round(normalize_number("50", "km/h").normalized_value, 4) == 13.8889
    assert normalize_number("2", "h").normalized_value == 7200
    assert normalize_number("30", "min").normalized_value == 1800


def test_thousands_separators_and_decimal_commas():
    assert normalize_number("1,200", "m").normalized_value == 1200
    assert normalize_number("1,200.5", "m").normalized_value == 1200.5
    assert normalize_number("12,5", "m").normalized_value == 12.5


def test_unknown_unit_is_rejected():
    assert normalize_number("3", "furlong") is None


def test_find_number_prefers_the_requested_family():
    text = "总重 10 kg，翼展 3 m，巡航 50 km/h，续航 2 h"
    assert find_number(text, "kg").value == 10
    assert find_number(text, "m").value == 3
    assert round(find_number(text, "km/h").normalized_value, 3) == 13.889
